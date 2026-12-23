# -*- coding: utf-8 -*-
"""
网课控制台 —— 本地 Web 后端（纯标准库，不装任何三方包）
======================================================
设计取舍
--------
1. **不 import 上游源码**。上游 `api/*` 一 import 就会开日志、读 cookies、抢
   `chaoxing.log`；正在跑的时候两个进程抢同一个文件必然出事。所以这里全部
   走「读文件 + 起子进程」，与 exe 完全隔离。
2. **数据来源都是既有的落盘文件**：`监视/progress.json`（分数）、
   `chaoxing.log`（答题流水）、`工具脚本/ai-failover.log`（线路健康）、
   `answer_key.json`（答案库）、`配置/config.ini`（参数）。
3. **动作只有两种**：起 exe（参数与 启动网课.bat 完全一致）、杀 exe（按 PID）。
   界面不制造新的运行路径，出问题还能用老 bat 兜底。

启动：
    python ui/server.py            # 默认 127.0.0.1:7865
    python ui/server.py --port 7866
"""
from __future__ import annotations

import json
import os
import re
import socket
import subprocess
import sys
import threading
import time
from collections import Counter, deque
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse, parse_qs

ROOT = Path(__file__).resolve().parent.parent          # …\网课
UI = Path(__file__).resolve().parent
STATIC = UI / "static"
CFG = ROOT / "配置" / "config.ini"
EXE = ROOT / "chaoxing-3.1.4-fixed.exe"
LOG = ROOT / "chaoxing.log"
RELAY_LOG = ROOT / "工具脚本" / "ai-failover.log"
RELAY_MODE = ROOT / "工具脚本" / "relay-mode.txt"
PROGRESS = ROOT / "监视" / "progress.json"
EXAM_RESULTS = ROOT / "监视" / "exam_results.json"
QBANK = ROOT / "监视" / "qbank.json"
ANSWER_KEY = ROOT / "answer_key.json"
RUN_STATE = UI / ".run.json"
TMPDIR = ROOT / "tmp"

EXE_NAME = "chaoxing-3.1.4-fixed.exe"
DEFAULT_PORT = 7865
DETACHED_PROCESS = 0x00000008
CREATE_NEW_PROCESS_GROUP = 0x00000200

# 日志统计口径：键是界面上的名字，值是日志里出现过的原文片段
LOG_RULES = {
    "答案库命中": "从「正确答案库」命中",
    "题库链命中": "从题库链获取答案",
    "AI作答": "从AI大模型",
    "随机兜底": "随机选择答案",
    "未匹配": "答案未能匹配",
    "映射跳过": "映射不到选项",
    "章节测验提交": "提交答题",
}
ERR_MARKS = ("| ERROR", "| CRITICAL", "Traceback (most recent call last)")


# ───────────────────────────── 小工具 ─────────────────────────────
def _now() -> str:
    return datetime.now().strftime("%H:%M:%S")


def _read_json(path: Path, default=None):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def _write_json(path: Path, obj) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def _ps(script: str, timeout: float = 20.0) -> str:
    """跑一段 PowerShell，返回 stdout（失败返回空串）。"""
    try:
        p = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=timeout, creationflags=0x08000000,  # CREATE_NO_WINDOW
        )
        return (p.stdout or "").strip()
    except Exception:
        return ""


def _port_alive(port: int, host: str = "127.0.0.1", timeout: float = 0.6) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


# ───────────────────────────── 日志跟随 ─────────────────────────────
class LogTail:
    """增量读 chaoxing.log：环形缓冲 + 计数，2 秒轮询也不重扫全文件。"""

    def __init__(self, path: Path, keep: int = 600):
        self.path = path
        self.lines: deque = deque(maxlen=keep)
        self.counts: Counter = Counter()
        self.total = 0
        self.errors = 0
        self.offset = 0
        self._buf = ""
        self._lock = threading.Lock()
        self._stop = False
        self._reset_to_tail()

    def _reset_to_tail(self) -> None:
        """首次只吃最后 256KB，避免把 4MB 历史全算进「本次」。"""
        try:
            size = self.path.stat().st_size
            with open(self.path, "rb") as f:
                if size > 262144:
                    f.seek(size - 262144)
                    f.readline()
                raw = f.read()
            self.offset = size
            self._feed(raw.decode("utf-8", "replace"))
        except OSError:
            pass

    def _feed(self, text: str) -> None:
        self._buf += text
        *done, rest = self._buf.split("\n")
        self._buf = rest
        for ln in done:
            ln = ln.rstrip("\r")
            if not ln:
                continue
            self.total += 1
            self.lines.append(ln)
            for name, mark in LOG_RULES.items():
                if mark in ln:
                    self.counts[name] += 1
            if any(m in ln for m in ERR_MARKS):
                self.errors += 1

    def poll(self) -> None:
        try:
            size = self.path.stat().st_size
        except OSError:
            return
        if size < self.offset:          # 日志被轮转/截断
            self.offset = 0
            self._buf = ""
        if size == self.offset:
            return
        try:
            with open(self.path, "rb") as f:
                f.seek(self.offset)
                raw = f.read()
            self.offset += len(raw)
        except OSError:
            return
        with self._lock:
            self._feed(raw.decode("utf-8", "replace"))

    def loop(self, interval: float = 1.5) -> None:
        while not self._stop:
            self.poll()
            time.sleep(interval)

    def snapshot(self, n: int = 200) -> dict:
        with self._lock:
            return {
                "total": self.total,
                "errors": self.errors,
                "counts": dict(self.counts),
                "lines": list(self.lines)[-n:],
            }


LOGTAIL = LogTail(LOG)


# ───────────────────────────── 中继健康 ─────────────────────────────
def _primary_model() -> tuple:
    """读 ai-failover.json，返回（显示名, 实测备注, 原始 id）——界面线路卡直接用它，别再写死。"""
    try:
        cfg = json.loads((ROOT / "工具脚本" / "ai-failover.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ("?", "", "")
    for u in cfg.get("upstreams") or []:
        if u.get("disabled"):
            continue
        raw = str(u.get("model") or "")
        disp = raw.split(":")[-1] if raw else "?"
        return (disp, str(u.get("_bench") or ""), raw)
    return ("?", "", "")


def relay_status() -> dict:
    mode = "?"
    try:
        mode = RELAY_MODE.read_text(encoding="utf-8").strip() or "?"
    except OSError:
        pass
    out = {"port": 8787, "alive": _port_alive(8787), "mode": mode,
           "owned": RELAY.get("owned"), "msg": RELAY.get("lastMsg") or "",
           "models": [], "fails": 0, "avg_ms": 0, "window": "30 分钟"}
    pm = _primary_model()
    out["primary"] = pm[0]
    out["primary_note"] = pm[1]
    out["primary_raw"] = pm[2]
    try:
        with open(RELAY_LOG, "r", encoding="utf-8", errors="replace") as f:
            size = os.fstat(f.fileno()).st_size
            f.seek(max(0, size - 200_000))
            f.readline()
            lines = f.readlines()
    except OSError:
        return out
    cut = time.time() - 30 * 60
    models, fails, mss = Counter(), 0, []
    recent = []
    for ln in lines:
        m = re.match(r"\[(\d{4}-\d\d-\d\dT[\d:.]+)Z?\]\s+(.*)", ln.strip())
        if not m:
            continue
        try:
            ts = datetime.strptime(m.group(1)[:19], "%Y-%m-%dT%H:%M:%S")
            ts = ts.replace(tzinfo=timezone.utc).timestamp()
        except ValueError:
            continue
        body = m.group(2)
        ok = re.search(r"(\S+) OK (\d+)ms model=(\S+)", body)
        if ok:
            recent.append({"t": m.group(1)[11:19], "up": ok.group(1),
                           "model": ok.group(3), "ms": int(ok.group(2))})
            if ts < cut:
                continue
            models[ok.group(3)] += 1
            mss.append(int(ok.group(2)))
        elif ts >= cut and ("失败" in body or "timeout" in body.lower()
                            or "403" in body or "402" in body):
            fails += 1
    out["models"] = [{"model": k, "n": v} for k, v in models.most_common()]
    out["fails"] = fails
    out["avg_ms"] = int(sum(mss) / len(mss)) if mss else 0
    out["recent"] = recent[-12:]          # 不限窗口：让界面总能显示最近用的是谁
    out["last"] = recent[-1] if recent else None
    return out


# ───────────────────────────── 进程 ─────────────────────────────
def proc_info() -> dict:
    """查 exe 是否在跑（不依赖我们自己的记忆，重启本服务也能认出来）。"""
    script = ("Get-CimInstance Win32_Process -Filter \"Name='%s'\" | "
              "Select-Object ProcessId,CreationDate,CommandLine | ConvertTo-Json -Compress"
              % EXE_NAME)
    raw = _ps(script)
    info = {"running": False, "pid": 0, "started": "", "args": ""}
    if not raw:
        return info
    try:
        data = json.loads(raw)
    except ValueError:
        return info
    if isinstance(data, dict):
        data = [data]
    if not data:
        return info
    d = data[0]
    info["running"] = True
    info["pid"] = int(d.get("ProcessId") or 0)
    info["args"] = d.get("CommandLine") or ""
    cd = d.get("CreationDate") or ""
    m = re.search(r"/Date\((\d+)", cd) or re.search(r"(\d{4})-(\d\d)-(\d\d)T", cd)
    if m and m.re is re.search(r"(\d{4})", cd):
        info["started"] = cd[:19].replace("T", " ")
    elif m:
        info["started"] = datetime.fromtimestamp(int(m.group(1)) / 1000).strftime("%m-%d %H:%M")
    return info


def _kill_tree(pid: int) -> None:
    if pid:
        subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"],
                       capture_output=True, creationflags=0x08000000)


# ───────────────────────────── 启动 exe ─────────────────────────────
QUEUE = {"items": [], "cur": 0, "running": False, "abort": False,
         "started": "", "log": []}


def _spawn(opt: dict, check: bool = True) -> dict:
    info = proc_info()
    if check and info["running"]:
        return {"ok": False, "msg": "已经在跑（PID %d），先停止" % info["pid"]}
    if not EXE.exists():
        return {"ok": False, "msg": "找不到 %s" % EXE.name}

    # 线路：写 relay-mode.txt，中继下一次请求即生效，不用重启
    src = (opt.get("source") or "").strip()
    if src in ("paid", "free"):
        if not _write_plain(RELAY_MODE, src):
            return {"ok": False, "msg": "写线路文件失败：%s" % RELAY_MODE}

    # cookies.txt 有删除权限问题（[Errno 13]），必须先删掉让它自己重建
    try:
        (ROOT / "cookies.txt").unlink()
    except OSError:
        pass

    args = [str(EXE), "-c", str(CFG)]
    # 并发 / 倍速：界面上填的值必须传给 exe，否则 exe 只读 config.ini（jobs=10）
    try:
        _jobs = int(opt.get("jobs") or 0)
    except (TypeError, ValueError):
        _jobs = 0
    if _jobs > 0:
        args += ["-j", str(_jobs)]
    try:
        _spd = float(opt.get("speed") or 0)
    except (TypeError, ValueError):
        _spd = 0.0
    if _spd > 0:
        args += ["-s", ("%g" % _spd)]
    acc = opt.get("account")
    if acc not in (None, "", "0"):
        args += ["--account-index", str(acc)]
    mode = opt.get("mode") or "study"
    if mode == "video":
        # 只刷视频：不碰章节测验、不进考试
        args += ["--video-only"]
    elif mode == "exam":
        args += ["--exam-only", "--exam-take"]
        if opt.get("submit"):
            args.append("--exam-submit")
    elif mode == "study+exam":
        args += ["--exam-take"]
        if opt.get("submit"):
            args.append("--exam-submit")
    ids = [str(x).strip() for x in (opt.get("ids") or []) if str(x).strip()]
    if ids:
        args += ["-l", ",".join(ids)]

    TMPDIR.mkdir(exist_ok=True)
    env = dict(os.environ, TMP=str(TMPDIR), TEMP=str(TMPDIR), PYTHONIOENCODING="utf-8")

    out_path = UI / "exe.out.log"
    try:
        fh = open(out_path, "ab", buffering=0)
        p = subprocess.Popen(args, cwd=str(ROOT), env=env, stdout=fh, stderr=fh,
                             stdin=subprocess.DEVNULL, creationflags=0x08000000)
    except OSError as e:
        return {"ok": False, "msg": "启动失败：%s" % e}

    _write_json(RUN_STATE, {"pid": p.pid, "started": _now(),
                            "args": " ".join(args[1:]), "opt": opt})
    return {"ok": True, "msg": "已启动（PID %d）" % p.pid, "pid": p.pid,
            "cmd": " ".join(a if " " not in a else '"%s"' % a for a in args)}


def _queue_runner(base: dict, accs: list) -> None:
    """一个账号跑完自动跑下一个；点停止会立刻杀掉当前并清空队列。"""
    try:
        for i, a in enumerate(accs):
            if QUEUE["abort"]:
                break
            QUEUE["cur"] = i
            r = _spawn(dict(base, account=a), check=False)
            QUEUE["log"].append({"acc": a, "at": _now(), "msg": r.get("msg", "")})
            if not r.get("ok"):
                continue
            t0 = time.time()
            while not QUEUE["abort"] and time.time() - t0 < 8 * 3600:
                if not proc_info()["running"]:
                    break
                time.sleep(5)
            if QUEUE["abort"]:
                info = proc_info()
                if info["running"]:
                    _kill_tree(info["pid"])
                break
    finally:
        QUEUE["running"] = False
        QUEUE["items"] = []


def start_run(opt: dict) -> dict:
    """单账号直接起；多账号排队，一个跑完接着跑下一个。"""
    accs = [str(x).strip() for x in (opt.get("accounts") or []) if str(x).strip()]
    one = opt.get("account")
    if one not in (None, "", "0") and str(one) not in accs:
        accs = [str(one)] + accs
    if not accs:
        accs = [""]
    if len(accs) == 1:
        return _spawn(dict(opt, account=accs[0]))
    info = proc_info()
    if info["running"] or QUEUE["running"]:
        return {"ok": False, "msg": "已经在跑（PID %d），先停止" % info["pid"]}
    QUEUE.update(items=list(accs), cur=0, running=True, abort=False,
                 started=_now(), log=[])
    threading.Thread(target=_queue_runner, args=(dict(opt), list(accs)),
                     daemon=True).start()
    return {"ok": True, "msg": "已排队 %d 个账号：%s" % (len(accs), " → ".join(accs))}


# ───────────────────────────── 通用小工具 ─────────────────────────────
def _write_plain(path: Path, text: str) -> bool:
    """写单行纯文本。本机有些文件 python 直接 open('w') 会 Errno 13，
    但先删再建、或交给 cmd 重定向都能成，所以按这三步退让。"""
    try:                              # 1) 直写
        path.write_text(text, encoding="utf-8")
        return True
    except OSError:
        pass
    try:                              # 2) 先删后建
        path.unlink()
        path.write_text(text, encoding="utf-8")
        return True
    except OSError:
        pass
    try:                              # 3) 交给 cmd 的 echo 重定向
        subprocess.run('echo %s>"%s"' % (text.replace('"', ''), path),
                       shell=True, capture_output=True, timeout=20,
                       creationflags=0x08000000)
        return path.read_text(encoding="utf-8").strip() == text.strip()
    except (OSError, subprocess.SubprocessError):
        return False


# ───────────────────────────── 课程 / 账号 ─────────────────────────────
_CACHE = {"courses": (0, None), "accounts": (0, None)}
_ANSI = re.compile(r"\x1b\[[0-9;]*m")


def _env() -> dict:
    """exe 依赖可写的 TEMP；本机 %TEMP% 会失败，必须指到 网课\\tmp。"""
    e = os.environ.copy()
    tmp = str(ROOT / "tmp")
    try:
        Path(tmp).mkdir(exist_ok=True)
    except OSError:
        pass
    e["TMP"] = tmp
    e["TEMP"] = tmp
    e["PYTHONIOENCODING"] = "utf-8"
    return e


def _dec(b: bytes) -> str:
    """exe 在管道里按 GBK(cp936) 输出，先试 UTF-8 再退 GBK。"""
    for enc in ("utf-8", "gbk"):
        try:
            return b.decode(enc)
        except UnicodeDecodeError:
            continue
    return b.decode("gbk", "replace")


def _run_exe(args: list, timeout: int = 120) -> tuple:
    """跑一次 exe，返回 (stdout 去色, stderr 尾巴)。"""
    try:
        p = subprocess.run([str(EXE), "-c", str(CFG)] + list(args),
                           capture_output=True, cwd=str(ROOT), timeout=timeout,
                           env=_env(), creationflags=0x08000000)
    except (OSError, subprocess.SubprocessError) as e:
        return "", repr(e)
    return (_ANSI.sub("", _dec(p.stdout or b"")),
            _ANSI.sub("", _dec(p.stderr or b""))[-400:])


def list_accounts(force: bool = False) -> dict:
    """exe 的 --list-accounts 要真登录一次，慢（20~90 秒），所以默认不阻塞：
    只在内存有缓存时返回；要最新名单得显式 force。账号页用 config 的 [accounts] 就够了。"""
    ts, cached = _CACHE["accounts"]
    if cached and (force or time.time() - ts < 600):
        if not force:
            return cached
    if not force and not cached:
        return {"ok": False, "rows": [], "msg": "未探测（点「探测昵称」才会登录平台）"}
    raw, err = _run_exe(["--list-accounts"], timeout=90)
    rows = []
    for ln in raw.splitlines():
        m = re.match(r"^\s*(\d+)\s*\|(.+)$", ln)
        if m:
            rows.append({"index": m.group(1), "name": m.group(2).strip()})
    data = {"ok": bool(rows), "rows": rows, "raw": (raw or err)[-500:]}
    _CACHE["accounts"] = (time.time(), data)
    return data


# ───────────────────── 账号表（config.ini 的 [accounts] 段） ─────────────────────
ACC_HDR = "[accounts]"


def read_accounts_cfg() -> dict:
    """读 config.ini 的 [accounts]：一行一组「手机号 = 密码」。
    index 就是 exe 的 --account-index 序号（从 1 起，按出现顺序）。"""
    try:
        txt = CFG.read_text(encoding="utf-8", errors="replace")
    except OSError as e:
        return {"ok": False, "msg": "读配置失败：%s" % e, "rows": []}
    rows, inside = [], False
    for ln in txt.splitlines():
        s = ln.strip()
        if s.lower() == ACC_HDR:
            inside = True
            continue
        if inside and s.startswith("["):
            break
        if not inside or not s or s.startswith(";") or s.startswith("#"):
            continue
        if "=" in s:
            k, v = s.split("=", 1)
            rows.append({"index": len(rows) + 1, "phone": k.strip(), "pwd": v.strip()})
    return {"ok": True, "rows": rows}


def save_accounts_cfg(rows: list) -> dict:
    """整段重写 [accounts]，段外内容（含注释、顺序）原样保留。改前先备份。"""
    clean = []
    for r in rows or []:
        ph = str(r.get("phone") or "").strip()
        pw = str(r.get("pwd") or "").strip()
        if not ph:
            continue
        if "=" in ph or ph.startswith((";", "#", "[")):
            return {"ok": False, "msg": "手机号里不能有 = ; # [ ：%s" % ph}
        clean.append((ph, pw))
    if not clean:
        return {"ok": False, "msg": "至少要留一组账号"}
    try:
        txt = CFG.read_text(encoding="utf-8", errors="replace")
    except OSError as e:
        return {"ok": False, "msg": "读配置失败：%s" % e}
    bak = CFG.with_name("config.ini.bak-ui-%s" % datetime.now().strftime("%Y%m%d-%H%M%S"))
    try:
        bak.write_bytes(CFG.read_bytes())
    except OSError:
        pass
    out, inside, seen, blanks = [], False, False, 0
    for ln in txt.splitlines():
        s = ln.strip()
        if s.lower() == ACC_HDR:
            inside, seen = True, True
            out.append(ACC_HDR)
            for ph, pw in clean:
                out.append("%s = %s" % (ph, pw))
            continue
        if inside and s.startswith("["):
            inside = False
        if inside:
            if not s:
                blanks += 1             # 段内原有空行保留下来
            continue                     # 丢掉这一段的旧账号行
        out.append(ln)
    if blanks:                           # 把空行补回 [accounts] 末尾
        i = out.index(ACC_HDR) if ACC_HDR in out else len(out)
        j = i + 1
        while j < len(out) and not out[j].startswith("["):
            j += 1
        out[j:j] = [""] * min(blanks, 2)
    if not seen:                         # 没有这一段就补在 [tiku] 前面
        pos = next((i for i, l in enumerate(out) if l.strip().lower() == "[tiku]"), len(out))
        out[pos:pos] = [ACC_HDR] + ["%s = %s" % (p, w) for p, w in clean] + [""]
    try:
        CFG.write_text("\n".join(out) + "\n", encoding="utf-8")
    except OSError as e:
        return {"ok": False, "msg": "写配置失败：%s" % e}
    _CACHE["accounts"] = (0, None)
    return {"ok": True, "msg": "已保存 %d 组账号（备份 %s）" % (len(clean), bak.name)}


def list_courses(account: str = "0", force: bool = False) -> dict:
    # 缓存必须按账号分开：原来只有一个槽位，换账号后 180 秒内照样返回上一个账号的课程，
    # 界面上就成了「点了拉取没反应」。
    if not isinstance(_CACHE.get("courses"), dict):
        _CACHE["courses"] = {}
    slot = _CACHE["courses"].get(str(account) or "0")
    if not force and slot and time.time() - slot[0] < 180:
        data = dict(slot[1])
        data["cached"] = True
        return data
    args = []
    if account not in ("", None, "0"):
        args += ["--account-index", str(account)]
    args += ["--list-courses"]
    raw, err = _run_exe(args, timeout=180)
    rows = []
    for ln in raw.splitlines():
        # 1|文艺复兴史|266218637|已完成100% 78.22分
        m = re.match(r"^\s*\d+\s*\|\s*([^|]*)\|\s*(\d{5,})\s*(?:\|\s*(.*))?$", ln)
        if m:
            note = (m.group(3) or "").strip()
            pm = re.search(r"(\d{1,3})\s*%", note)
            sm = re.search(r"([\d]+(?:\.\d+)?)\s*分", note)
            rows.append({"title": m.group(1).strip(), "courseId": m.group(2), "note": note,
                         "percent": int(pm.group(1)) if pm else None,
                         "score": float(sm.group(1)) if sm else None})
    # 平台没给分（或还没读过）时，用本机最近的进度快照补上
    try:
        snap = {}
        pf = MON / ("progress_%s.json" % (str(account) or "0"))
        if not pf.exists():
            pf = MON / "progress.json"
        if pf.exists():
            for r in json.loads(pf.read_text(encoding="utf-8")).get("rows", []):
                snap[str(r.get("courseId"))] = r
        for r in rows:
            s = snap.get(str(r["courseId"]))
            if not s:
                continue
            if r.get("percent") is None and s.get("percent") is not None:
                r["percent"] = s.get("percent")
            if r.get("score") is None and s.get("score") is not None:
                r["score"] = s.get("score")
            if not r.get("note"):
                r["note"] = s.get("note") or ""
    except Exception:
        pass
    data = {"ok": bool(rows), "rows": rows, "raw": (raw or err)[-600:],
            "account": str(account), "at": time.strftime("%H:%M:%S")}
    _CACHE["courses"][str(account) or "0"] = (time.time(), data)
    return data


# ───────────────────────────── 配置读写（保注释） ─────────────────────────────
EDITABLE = ["jobs", "speed", "cover_rate", "submit", "provider", "provider_order",
            "endpoint", "model", "thinking", "reasoning_effort", "multi_choice_mode",
            "ai_answer_style", "min_interval_seconds", "exam_gate_wait",
            "exam_take_max", "video_speed"]


def read_config() -> dict:
    vals, order = {}, []
    try:
        text = CFG.read_text(encoding="utf-8", errors="replace")
    except OSError as e:
        return {"ok": False, "msg": str(e), "values": {}, "editable": EDITABLE}
    for ln in text.splitlines():
        s = ln.strip()
        if not s or s.startswith(("#", ";", "[")):
            continue
        m = re.match(r"^([A-Za-z_][\w]*)\s*=\s*(.*)$", s)
        if m:
            k, v = m.group(1), m.group(2)
            # 只认第一次出现：config.ini 里 [notification] 也有 provider，别把它当主配置
            if k not in vals:
                order.append(k)
                vals[k] = v
    return {"ok": True, "values": vals, "keys": order, "editable": EDITABLE}


def write_config(pairs: dict) -> dict:
    """逐行替换 key = value，注释与顺序原样保留。"""
    try:
        text = CFG.read_text(encoding="utf-8", errors="replace")
    except OSError as e:
        return {"ok": False, "msg": str(e)}
    bak = CFG.with_name(CFG.name + ".bak-ui-" + datetime.now().strftime("%Y%m%d-%H%M%S"))
    try:
        bak.write_text(text, encoding="utf-8")
    except OSError:
        pass
    lines = text.splitlines(keepends=True)
    changed = []
    for k, v in pairs.items():
        if k not in EDITABLE:
            continue
        pat = re.compile(r"^(\s*%s\s*=\s*).*?(\r?\n)?$" % re.escape(k))
        hit = False
        for i, ln in enumerate(lines):
            if pat.match(ln):
                nl = "\r\n" if ln.endswith("\r\n") else ("\n" if ln.endswith("\n") else "")
                lines[i] = "%s%s%s" % (pat.match(ln).group(1), v, nl)
                hit = True
                changed.append(k)
                break
        if not hit:
            lines.append("%s = %s\n" % (k, v))
            changed.append(k + "(新增)")
    try:
        CFG.write_text("".join(lines), encoding="utf-8", newline="")
    except OSError as e:
        return {"ok": False, "msg": "写回失败：%s" % e}
    return {"ok": True, "msg": "已保存：" + "、".join(changed), "changed": changed,
            "backup": bak.name}


# ───────────────────────────── 题库 ─────────────────────────────
def bank_search(q: str = "", limit: int = 40) -> dict:
    data = _read_json(ANSWER_KEY, {}) or {}
    q = (q or "").strip()
    groups = {}
    for k, v in data.items():
        title, _, _opts = k.partition("||")   # 同一个题干会写多种选项渲染形式的键
        if q and q not in title and q not in k:
            continue
        it = groups.setdefault(title, {"title": title, "answer": v, "variants": 0})
        it["variants"] += 1
        if not it["answer"]:
            it["answer"] = v
    items = list(groups.values())[:limit]
    return {"ok": True, "total": len(data), "questions": len(groups),
            "shown": len(items), "items": items}


def bank_add(title: str, answer: str) -> dict:
    title, answer = (title or "").strip(), (answer or "").strip()
    if not title or not answer:
        return {"ok": False, "msg": "题目和答案都不能空"}
    data = _read_json(ANSWER_KEY, {}) or {}
    bak = ANSWER_KEY.with_name(ANSWER_KEY.name + ".bak-ui-" + datetime.now().strftime("%Y%m%d-%H%M%S"))
    try:
        bak.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass
    old = data.get(title)
    data[title] = answer
    _write_json(ANSWER_KEY, data)
    return {"ok": True, "msg": ("已覆盖" if old else "已新增") + "：%s → %s" % (title[:30], answer[:30]),
            "total": len(data)}


# ───────────────────────────── 状态聚合 ─────────────────────────────
def _phone_of(index) -> str:
    """把 [accounts] 的位置索引换成手机号（索引会因增删账号而漂移，手机号不会）。"""
    try:
        i = int(index)
    except (TypeError, ValueError):
        return ""
    cfg = read_accounts_cfg() or {}
    for row in cfg.get("rows") or []:
        try:
            if int(row.get("index")) == i:
                return str(row.get("phone") or "")
        except (TypeError, ValueError):
            continue
    return ""


def _account_snapshot(acc):
    """读一个账号自己的进度快照，返回 (path, rows)；没有或归属不符返回 (None, [])。

    优先 progress_<手机号>.json；退而用 progress_<索引>.json，但索引会随账号
    增删漂移，所以文件里的 phone 与当前账号对不上时一律当没读过——宁空勿错。
    """
    wanted = _phone_of(acc)
    mon = ROOT / "监视"
    by_phone = mon / ("progress_%s.json" % wanted) if wanted else None
    by_index = mon / ("progress_%s.json" % acc)
    if by_phone is not None and by_phone.exists():
        path = by_phone
    elif by_index.exists():
        try:
            _probe = json.loads(by_index.read_text(encoding="utf-8")) or []
        except (OSError, ValueError):
            _probe = []
        _ph = ""
        if isinstance(_probe, list) and _probe and isinstance(_probe[0], dict):
            _ph = str(_probe[0].get("phone") or "")
        if _ph and wanted and _ph != wanted:
            return None, []             # 这份是别人的数据，别拿来顶
        path = by_index
    else:
        return None, []
    rows = _read_json(path, [])
    return path, rows if isinstance(rows, list) else []


def progress_rows(account=None):
    """按账号读分数。

    指定账号时只读该账号自己的快照。account 为空或 "0"（界面上的「最近一次
    读取」）时，在所有配置账号里挑修改时间最新的有效快照，而不是永远读
    旧的全局 progress.json——后者是早期默认账号跑出来的，没有手机号归属，
    会给别的账号顶数。只有一份账号快照都没有时才退回全局文件。
    """
    acc = str(account or "").strip()
    path, rows = None, []
    if acc and acc != "0":
        path, rows = _account_snapshot(acc)
        if path is None:
            return [], "", ""
    else:
        newest = None
        cfg = read_accounts_cfg() or {}
        for row in cfg.get("rows") or []:
            idx = str(row.get("index") or "").strip()
            if not idx:
                continue
            p, rs = _account_snapshot(idx)
            if p is None:
                continue
            try:
                stamp = p.stat().st_mtime
            except OSError:
                continue
            if newest is None or stamp > newest[0]:
                newest = (stamp, p, rs)
        if newest is not None:
            _, path, rows = newest
        else:
            path = PROGRESS
            rows = _read_json(path, []) or []
    out = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        pr = row.get("progress") or {}
        out.append({
            "title": row.get("title"), "courseId": row.get("courseId"),
            "percent": pr.get("percent"), "score": pr.get("score"),
            "video": pr.get("video"), "quiz": pr.get("quiz"), "exam": pr.get("exam"),
            "anomaly": pr.get("anomaly") or "",
        })
    try:
        at = datetime.fromtimestamp(path.stat().st_mtime).strftime("%Y-%m-%d %H:%M:%S")
    except OSError:
        at = ""
    return out, path.name, at


def state() -> dict:
    proc = proc_info()
    cfg = read_config()
    courses, prog_file, prog_at = progress_rows()
    _ = (prog_file, prog_at)
    logs = LOGTAIL.snapshot(60)
    return {
        "ok": True,
        "now": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "proc": proc,
        "queue": {"running": QUEUE["running"], "items": QUEUE["items"],
                  "cur": QUEUE["cur"], "started": QUEUE["started"],
                  "log": QUEUE["log"][-8:]},
        "relay": relay_status(),
        "tray": {"on": TRAY["on"], "err": TRAY["err"]},
        "idle_exit": bool(IDLE.get("on")),
        "config": {k: cfg["values"].get(k) for k in
                   ("jobs", "speed", "cover_rate", "endpoint", "model",
                    "provider_order", "submit")},
        "courses": courses,
        "log": {"total": logs["total"], "errors": logs["errors"],
                "counts": logs["counts"]},
        "qbank": _qbank_stats(),
        "sync": sync_status(),
        "exams": _exam_history(),
    }


def _qbank_stats() -> dict:
    d = _read_json(QBANK, None)
    if not d:
        return {"ok": False}
    qs = d.get("questions") if isinstance(d, dict) else d
    if not isinstance(qs, list):
        return {"ok": False}
    g = Counter((q.get("grade") or "未判") for q in qs if isinstance(q, dict))
    return {"ok": True, "total": len(qs), "grades": dict(g)}


def _exam_history() -> list:
    d = _read_json(EXAM_RESULTS, None)
    if isinstance(d, list):
        return d[-6:]
    if isinstance(d, dict):
        for v in d.values():
            if isinstance(v, list):
                return v[-6:]
    return []


# ─────────────────── 中继随控制台启停 ───────────────────
RELAY = {"owned": False, "startedAt": None, "lastMsg": ""}
IDLE = {"on": False, "grace": 90, "armed": False, "lastHit": time.time()}


def _relay_bat():
    try:
        for d in ROOT.iterdir():
            if d.is_dir() and (d / "relay-loop.bat").exists():
                return d / "relay-loop.bat"
    except OSError:
        pass
    return None


def relay_start(wait: int = 20) -> dict:
    """8787 没起来就拉一个（脱离本进程作业对象），成功后记 ownership。"""
    if _port_alive(8787):
        return {"ok": True, "started": False, "msg": "中继已在运行"}
    bat = _relay_bat()
    if bat is None:
        return {"ok": False, "msg": "没找到 relay-loop.bat"}
    hidden = bat.parent / "relay_hidden.vbs"
    wscript = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"),
                           "System32", "wscript.exe")
    flags = 0
    for name in ("DETACHED_PROCESS", "CREATE_NEW_PROCESS_GROUP", "CREATE_NO_WINDOW"):
        flags |= int(getattr(subprocess, name, 0))
    try:
        if hidden.exists():
            # 隐藏版守护：wscript 用窗口样式 0 起 node，任务栏不会多一个黑窗
            subprocess.Popen([wscript, str(hidden)], cwd=str(bat.parent),
                             creationflags=flags, stdin=subprocess.DEVNULL,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        else:
            subprocess.Popen(["cmd", "/c", "call", str(bat)], cwd=str(bat.parent),
                             creationflags=flags, stdin=subprocess.DEVNULL,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError as e:
        return {"ok": False, "msg": "起不来：%r" % (e,)}
    for _ in range(max(3, int(wait))):
        time.sleep(1)
        if _port_alive(8787):
            RELAY["owned"] = True
            RELAY["startedAt"] = time.strftime("%H:%M:%S")
            RELAY["lastMsg"] = "已由控制台拉起"
            return {"ok": True, "started": True, "msg": "中继已启动"}
    RELAY["lastMsg"] = "起来了但端口没开"
    return {"ok": False, "msg": "中继没在 %d 秒内监听 8787" % wait}


def _relay_pids() -> list:
    """relay-loop.bat 的 cmd 与 ai-failover.mjs 的 node 都要收掉，否则它会自动重生。"""
    ps = (
        "$me = $PID; Get-CimInstance Win32_Process | Where-Object { "
        "$_.ProcessId -ne $me -and $_.CommandLine -ne $null -and "
        "($_.CommandLine -like '*ai-failover.mjs*' -or $_.CommandLine -like '*relay-loop.bat*' "
        "-or $_.CommandLine -like '*relay_hidden.vbs*') "
        "-and $_.Name -notlike 'powershell*' } | ForEach-Object { $_.ProcessId }"
    )
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-Command", ps],
                           capture_output=True, timeout=30)
        txt = _dec(r.stdout or b"")
    except (OSError, subprocess.SubprocessError):
        return []
    out = []
    for tok in txt.split():
        if tok.strip().isdigit():
            out.append(int(tok))
    return out


def relay_kill() -> dict:
    pids = _relay_pids()
    if not pids:
        RELAY["owned"] = False
        return {"ok": True, "killed": 0, "msg": "没找到中继进程"}
    for pid in pids:
        try:
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(pid)],
                           capture_output=True, timeout=15)
        except (OSError, subprocess.SubprocessError):
            pass
    time.sleep(1)
    RELAY["owned"] = False
    RELAY["lastMsg"] = "已停掉中继（pid %s）" % ",".join(str(x) for x in pids)
    return {"ok": True, "killed": len(pids), "msg": RELAY["lastMsg"]}


def close_window() -> int:
    """关掉我们自己的 Edge 应用窗口（--app=http://127.0.0.1:7865 或 ChaoxingUI 独立配置目录）。

    只认这两个标记，绝不碰用户自己的 Edge 窗口。
    """
    ps = (
        "Get-CimInstance Win32_Process -Filter \"Name='msedge.exe'\" | "
        "Where-Object { $_.CommandLine -match 'ChaoxingUI|127\\.0\\.0\\.1:7865' } | "
        "ForEach-Object { $_.ProcessId }"
    )
    killed = 0
    try:
        out = subprocess.run(["powershell", "-NoProfile", "-Command", ps],
                             capture_output=True, text=True, timeout=25).stdout
        for line in out.split():
            if line.strip().isdigit():
                try:
                    subprocess.run(["taskkill", "/F", "/T", "/PID", line.strip()],
                                   capture_output=True, timeout=10)
                    killed += 1
                except (OSError, subprocess.SubprocessError):
                    pass
    except (OSError, subprocess.SubprocessError):
        pass
    return killed


def _shutdown(reason: str) -> None:
    """控制台退出：自己拉起的中继一并停掉，再退出进程。"""
    try:
        # 无条件收掉中继：控制台是它唯一的使用者；真正在刷课时 busy=True，走不到这里。
        try:
            if TRAY.get("obj") is not None:
                TRAY["obj"].stop()
        except Exception:  # noqa: BLE001
            pass
        relay_kill()
        _n = close_window()
        with (UI / "last_exit.log").open("a", encoding="utf-8") as f:
            f.write("%s  %s（关窗口 %d 个）\n"
                    % (time.strftime("%Y-%m-%d %H:%M:%S"), reason, _n))
    finally:
        os._exit(0)



TRAY = {"on": False, "err": "", "obj": None}


def _edge_exe() -> str:
    for p in (r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
              r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"):
        if os.path.isfile(p):
            return p
    return ""


def open_window() -> dict:
    """把界面窗口叫回来（托盘双击 / 菜单「打开控制台」都走这里）。"""
    url = "http://127.0.0.1:%d/" % DEFAULT_PORT
    edge = _edge_exe()
    prof = os.path.join(os.environ.get("LOCALAPPDATA", ROOT), "ChaoxingUI")
    try:
        if edge:
            subprocess.Popen([edge, "--app=" + url, "--user-data-dir=" + prof,
                              "--window-size=1320,1140", "--force-dark-mode"],
                             creationflags=DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP,
                             close_fds=True)
            return {"ok": True, "how": "edge"}
        os.startfile(url)  # noqa: S606
        return {"ok": True, "how": "browser"}
    except OSError as e:
        return {"ok": False, "msg": "%r" % (e,)}



def _visible_window(title: str) -> int:
    """找我们自己的控制台 Edge 应用窗口。

    必须同时满足：顶层窗口可见、标题与 title 完全相同、所属进程是 msedge.exe。
    以前用「标题包含 title」做子串匹配，结果 DeepSeekRuntime 的窗口标题只要带
    「网课控制台」就会被当成控制台已经开着，启动器于是只去 AppActivate 而不再开窗。
    Edge 会留一个同名的隐藏窗口，所以 IsWindowVisible 也不能省。
    """
    try:
        import ctypes
        from ctypes import wintypes
        u = ctypes.windll.user32
        k = ctypes.windll.kernel32
        k.OpenProcess.restype = wintypes.HANDLE
        k.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        k.QueryFullProcessImageNameW.restype = wintypes.BOOL
        k.QueryFullProcessImageNameW.argtypes = [
            wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
            ctypes.POINTER(wintypes.DWORD),
        ]
        k.CloseHandle.restype = wintypes.BOOL
        k.CloseHandle.argtypes = [wintypes.HANDLE]
        u.GetWindowThreadProcessId.restype = wintypes.DWORD
        u.GetWindowThreadProcessId.argtypes = [
            wintypes.HWND, ctypes.POINTER(wintypes.DWORD),
        ]
        u.GetWindowTextW.restype = ctypes.c_int
        u.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        u.IsWindowVisible.restype = wintypes.BOOL
        u.IsWindowVisible.argtypes = [wintypes.HWND]
        out = []
        want = title.strip()

        def _is_msedge(hwnd) -> bool:
            pid = wintypes.DWORD(0)
            u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if not pid.value:
                return False
            h = k.OpenProcess(0x1000, False, pid.value)  # PROCESS_QUERY_LIMITED_INFORMATION
            if not h:
                return False
            try:
                buf = ctypes.create_unicode_buffer(1024)
                size = wintypes.DWORD(len(buf))
                if not k.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
                    return False
                return os.path.basename(buf.value).lower() == "msedge.exe"
            finally:
                k.CloseHandle(h)

        @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        def _cb(hwnd, _lparam):
            if not u.IsWindowVisible(hwnd):
                return True
            buf = ctypes.create_unicode_buffer(512)
            u.GetWindowTextW(hwnd, buf, 512)
            if buf.value.strip() != want:
                return True
            if not _is_msedge(hwnd):
                return True
            out.append(hwnd)
            return False

        u.EnumWindows(_cb, 0)
        return int(out[0]) if out else 0
    except Exception:  # noqa: BLE001
        return 0


def _window_pid(hwnd: int) -> int:
    """取窗口所属进程 PID（给托盘精确激活用）。"""
    try:
        import ctypes
        from ctypes import wintypes
        u = ctypes.windll.user32
        u.GetWindowThreadProcessId.argtypes = [
            wintypes.HWND, ctypes.POINTER(wintypes.DWORD),
        ]
        pid = wintypes.DWORD(0)
        u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        return int(pid.value)
    except Exception:  # noqa: BLE001
        return 0


def focus_window() -> dict:
    """把已存在的控制台窗口唤到前台；不递归调用启动器。"""
    hwnd = _visible_window("网课控制台")
    if not hwnd:
        return {"ok": False, "exists": False, "msg": "没有找到控制台窗口"}
    try:
        import ctypes
        u = ctypes.windll.user32
        u.ShowWindow(hwnd, 9)          # SW_RESTORE
        u.SetForegroundWindow(hwnd)
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "exists": True, "msg": repr(e)}
    return {"ok": True, "exists": True, "how": "focus", "pid": _window_pid(hwnd)}


def focus_or_open() -> dict:
    """窗口还在就唤到前台；被关了就让启动器再开一个（走 VBS 这条路才开得出来）。"""
    r = focus_window()
    if r.get("ok"):
        return r
    vbs = ROOT / "配置" / "启动网课UI.vbs"
    try:
        os.startfile(str(vbs))   # 走 ShellExecute，等同双击，子进程不受本进程 job 牵连
        return {"ok": True, "how": "launcher"}
    except OSError as e:
        return {"ok": False, "msg": repr(e)}


def _menu_running() -> bool:
    """右键菜单是常驻 WPF 进程，掉了就没人接 menu.cmd。"""
    try:
        q = ("Get-CimInstance Win32_Process -Filter \"Name='powershell.exe'\" | "
             "Where-Object { $_.CommandLine -like '*menu_wpf.ps1*' } | Measure-Object | "
             "Select-Object -ExpandProperty Count")
        out = _ps(q, timeout=25)
        return int(str(out).strip().splitlines()[-1] or "0") > 0
    except Exception:
        return True


def _menu_ensure() -> None:
    if _menu_running():
        return
    try:
        subprocess.Popen(["powershell.exe", "-NoProfile", "-STA", "-ExecutionPolicy", "Bypass",
                          "-WindowStyle", "Hidden", "-File", str(UI / "menu_wpf.ps1")],
                         cwd=str(UI), stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         creationflags=0x00000008 | 0x00000200 | 0x08000000)
    except Exception:
        pass


def _tray_start() -> bool:
    """准备托盘脚本并等托盘上线（托盘由启动器 VBS 拉起；没有启动器时自己兜底拉起）。"""
    try:
        import importlib.util
        spec = importlib.util.spec_from_file_location("ui_tray_mod", UI / "tray.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        Tray = mod.Tray
    except Exception as e:  # noqa: BLE001
        TRAY["err"] = "导入失败 %r" % (e,)
        return False
    try:
        t = Tray(str(UI / "static" / "icon.ico"), "网课控制台（双击打开）", port=DEFAULT_PORT,
                 on_open=lambda: None,
                 on_exit=lambda: _shutdown("托盘菜单退出"))
        TRAY["obj"] = t
    except Exception as e:  # noqa: BLE001
        TRAY["err"] = "初始化失败 %r" % (e,)
        return False

    if not t.prepare():
        TRAY["err"] = t.err
        return False

    def _boot():
        ok = t.wait_ready(45)
        if not ok:
            # 启动器没拉起（比如命令行直接跑的），自己兜底
            t.spawn_fallback()
            ok = t.wait_ready(30)
        TRAY["on"] = bool(ok)
        TRAY["err"] = "" if ok else (t.err or "托盘没有回报 ready")
        TRAY["info"] = t.info
        if ok:
            IDLE["on"] = False
            threading.Thread(target=t.watch, daemon=True, name="tray-watch").start()
        else:
            print("托盘未上线：%s（仍按空闲自动退出）" % TRAY["err"], flush=True)

    threading.Thread(target=_boot, daemon=True, name="tray-boot").start()
    return True



# ───────────────────────── 视频进度（从日志还原，不改 exe） ─────────────────────────
_VID_START = re.compile(r"开始任务: (?P<name>.+?), 总时长: (?P<dur>\d+)s, 已进行: (?P<pos>\d+)s")
_VID_DONE = re.compile(r"任务完成: (?P<name>.+?)\s*$")
_VID_TS = re.compile(r"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)")


def _speed_of() -> float:
    """播放倍速（config 的 speed），用于把墙上时间换算成观看时长。"""
    try:
        import configparser
        cp = configparser.ConfigParser()
        cp.read(str(ROOT / "配置" / "config.ini"), encoding="utf-8")
        for sec in cp.sections():
            if cp.has_option(sec, "speed"):
                return float(cp.get(sec, "speed") or 1) or 1.0
    except Exception:  # noqa: BLE001
        pass
    return 1.0


def videos_info(limit: int = 20) -> dict:
    """把 chaoxing.log 里的「开始任务 / 任务完成」还原成进度条数据。

    视频是按真实时长走秒的（倍率 = config 的 speed），所以
    当前进度 ≈ 已进行 + (现在 - 开始时间) * speed，够画进度条。
    """
    from datetime import datetime as _dt

    speed = _speed_of()
    path = ROOT / "chaoxing.log"
    marks = {}
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fp:
            for line in fp:
                if "开始任务" not in line and "任务完成" not in line:
                    continue
                m = _VID_TS.match(line)
                if not m:
                    continue
                try:
                    when = _dt.strptime(m.group(1), "%Y-%m-%d %H:%M:%S")
                except ValueError:
                    continue
                hit = _VID_START.search(line)
                if hit:
                    marks[hit.group("name").strip()] = {
                        "name": hit.group("name").strip(),
                        "dur": int(hit.group("dur")),
                        "pos": int(hit.group("pos")),
                        "start": when,
                        "done_at": None,
                    }
                    continue
                hit = _VID_DONE.search(line)
                if hit:
                    _n = hit.group("name").strip()
                    rec = marks.get(_n)
                    if rec is None:                     # 没见到开始行（日志滚动过）
                        rec = {"name": _n, "dur": 0, "pos": 0, "start": when}
                        marks[_n] = rec
                    rec["done_at"] = when

    except OSError:
        return {"ok": True, "running": False, "speed": speed, "rows": [],
                "done": 0, "total": 0, "note": "还没有 chaoxing.log"}

    now = _dt.now()
    rows = []
    for rec in marks.values():
        dur = rec.get("dur") or 0
        if rec.get("done_at"):
            pct = 100.0
            cur = dur
            left = 0.0
            state = "完成"
        else:
            elapsed = max(0.0, (now - rec["start"]).total_seconds()) * speed
            cur = min(float(dur), rec["pos"] + elapsed) if dur else 0.0
            pct = (cur / dur * 100.0) if dur else 0.0
            left = ((dur - cur) / speed) if dur else 0.0
            state = "在学"
        rows.append({
            "name": rec["name"], "state": state,
            "dur": dur, "cur": round(cur, 1),
            "pct": round(pct, 1), "left": round(left, 1),
            "at": rec["start"].strftime("%H:%M:%S"),
        })
    rows.sort(key=lambda r: (r["state"] == "完成", -r["pct"]))
    running = [r for r in rows if r["state"] == "在学"]
    _info = proc_info() or {}
    return {
        "ok": True,
        "running": bool(running) and bool(_info.get("running")),
        "pid": _info.get("pid") or None,
        "speed": speed,
        "rows": rows[:limit],
        "done": sum(1 for r in rows if r["state"] == "完成"),
        "total": len(rows),
        "run_pct": round(sum(r["pct"] for r in rows) / len(rows), 1) if rows else 0.0,
    }


# ─────────────────────────── 自动录库（判分 → 写库） ───────────────────────────
DONE_STATES = ("correct", "wrong", "unreliable", "no-gold")
SYNC = {"on": True, "interval": 1200, "limit": 40, "running": False,
        "lastAt": None, "msg": "还没跑过", "nextAt": 0.0, "cycles": 0,
        "graded": 0, "written": 0}


def _pending_count() -> int:
    d = _read_json(QBANK, None) or {}
    qs = d.get("questions") if isinstance(d, dict) else None
    if not isinstance(qs, list):
        return 0
    return sum(1 for q in qs if isinstance(q, dict) and q.get("grade") not in DONE_STATES)


def _py(script: str, args: list, timeout: int = 1800) -> tuple:
    """用项目自带的 3.13 跑监视脚本，返回 (rc, stdout, stderr)。"""
    exe = ROOT / ".build-py313" / "python.exe"
    if not exe.exists():
        exe = Path(sys.executable)
    cmd = [str(exe), str(ROOT / "监视" / script)] + [str(a) for a in args]
    # 必须强制子进程走 UTF-8：管道下 Python 默认用系统代码页(GBK)输出，
    # 中文题面一撞上 GBK 编码不了的字就 UnicodeEncodeError、rc=1，写库会悄悄不落地。
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    p = subprocess.run(cmd, cwd=str(ROOT / "监视"), capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=timeout, env=env,
                       creationflags=0x08000000)
    return p.returncode, (p.stdout or ""), (p.stderr or "")


def bank_sync(limit: int = 40, why: str = "手动") -> dict:
    if SYNC["running"]:
        return {"ok": False, "msg": "已经在判分了，等这轮跑完"}
    SYNC["running"] = True
    SYNC["msg"] = "%s：判分中（上限 %d 题）…" % (why, max(1, int(limit)))

    def work():
        graded = written = 0
        notes = []
        try:
            rc, out, err = _py("grade_inc.py", ["--limit", max(1, int(limit)), "--timeout", 90])
            tail = [ln for ln in out.strip().splitlines() if ln.strip()]
            for ln in tail:
                if ln.startswith("done ") or ln.startswith('{"n"'):
                    notes.append(ln[:200])
            m = re.search(r"done\s+(\d+)\s+in", out)
            graded = int(m.group(1)) if m else 0
            if rc != 0:
                notes.append("判分退出码 %d：%s" % (rc, (err or out).strip()[-160:]))
            rc2, out2, err2 = _py("sync_key.py", ["--write"], timeout=600)
            m2 = re.search(r"SYNC_ADDED=(\d+)", out2) or re.search(r"新增/更新\s*(\d+)", out2)
            written = int(m2.group(1)) if m2 else 0
            for ln in out2.strip().splitlines()[-3:]:
                if ln.strip():
                    notes.append(ln.strip()[:200])
            if rc2 != 0:
                notes.append("写库退出码 %d：%s" % (rc2, (err2 or out2).strip()[-160:]))
            SYNC["graded"] = graded
            SYNC["written"] = written
            SYNC["msg"] = " | ".join(notes) if notes else "这轮没有可判的题"
        except Exception as e:  # noqa: BLE001
            SYNC["msg"] = "%s 失败：%s: %s" % (why, type(e).__name__, str(e)[:120])
        finally:
            SYNC["running"] = False
            SYNC["cycles"] += 1
            SYNC["lastAt"] = time.strftime("%H:%M:%S")
            SYNC["nextAt"] = time.time() + max(120, int(SYNC["interval"]))
            try:
                SYNC["pending"] = _pending_count()
            except Exception:  # noqa: BLE001
                pass

    threading.Thread(target=work, daemon=True).start()
    return {"ok": True, "msg": "已开始：判分最多 %d 题 → 通过后写进 answer_key.json" % limit}


def sync_status() -> dict:
    pend = _pending_count()
    left = max(0, int(SYNC["nextAt"] - time.time())) if SYNC.get("nextAt") else 0
    return {"on": SYNC["on"], "running": SYNC["running"], "pending": pend,
            "interval": SYNC["interval"], "limit": SYNC["limit"],
            "lastAt": SYNC["lastAt"], "msg": SYNC["msg"],
            "cycles": SYNC["cycles"], "graded": SYNC["graded"],
            "written": SYNC["written"], "nextIn": left}


def _auto_loop():
    """刷课期间也不用管：只要库里有没判的题，就分批判分写库。"""
    time.sleep(20)
    while True:
        try:
            if SYNC["on"] and not SYNC["running"] and time.time() >= SYNC["nextAt"]:
                if _pending_count() > 0:
                    bank_sync(SYNC["limit"], why="自动")
                else:
                    SYNC["nextAt"] = time.time() + 300
        except Exception:  # noqa: BLE001
            SYNC["nextAt"] = time.time() + 300
        time.sleep(20)


# ───────────────────────────── 诊断 ─────────────────────────────
def diag() -> dict:
    checks = []

    def add(name, ok, detail):
        checks.append({"name": name, "ok": bool(ok), "detail": detail})

    add("程序文件", EXE.exists(), EXE.name + ("" if EXE.exists() else "（缺失）"))
    add("配置文件", CFG.exists(), CFG.name)
    add("中继 8787", _port_alive(8787), "线路见上")
    add("临时目录", os.access(TMPDIR if TMPDIR.exists() else ROOT, os.W_OK),
        str(TMPDIR))
    font = ROOT / "源码" / "chaoxing-fixed" / "resource" / "font_map_table.json"
    add("字体表", font.exists(), font.name if font.exists() else "缺失（加密字体解不开）")
    ak = _read_json(ANSWER_KEY, None)
    add("答案库", isinstance(ak, dict) and len(ak) > 0,
        "%d 条" % len(ak) if isinstance(ak, dict) else "读不到")
    try:
        size = LOG.stat().st_size
        age = time.time() - LOG.stat().st_mtime
        add("运行日志", True, "%.1f MB，%.0f 分钟前更新" % (size / 1048576, age / 60))
    except OSError:
        add("运行日志", False, "读不到")
    return {"ok": True, "checks": checks, "relay": relay_status(),
            "now": datetime.now().strftime("%H:%M:%S")}


# ───────────────────────────── HTTP ─────────────────────────────
MIME = {".html": "text/html; charset=utf-8", ".css": "text/css; charset=utf-8",
        ".js": "application/javascript; charset=utf-8", ".svg": "image/svg+xml",
        ".png": "image/png", ".ico": "image/x-icon", ".woff2": "font/woff2"}


class Handler(BaseHTTPRequestHandler):
    server_version = "ChaoxingUI/1.0"
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *a):        # 静音，别把控制台刷满
        pass

    # ---- 输出 ----
    def _send(self, code, body: bytes, ctype="application/json; charset=utf-8"):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, obj, code=200):
        self._send(code, json.dumps(obj, ensure_ascii=False).encode("utf-8"))

    def _body(self) -> dict:
        n = int(self.headers.get("Content-Length") or 0)
        if not n:
            return {}
        try:
            return json.loads(self.rfile.read(n).decode("utf-8") or "{}")
        except ValueError:
            return {}

    # ---- 路由 ----
    UI_PATHS = ("/api/state", "/api/log")

    def _hit(self, kind: str):
        # 只有界面自己在轮询的接口才算「窗口还开着」；
        # 别的程序探测本机端口（比如 ds-harness-remote 的 /ds-harness-remote/status）
        # 不能把空闲计时刷新掉，否则关窗后控制台永远不退出。
        if self.path.split("?")[0] in self.UI_PATHS:
            IDLE["armed"] = True
            IDLE["lastHit"] = time.time()
        try:
            rq = UI / "req.log"
            if rq.exists() and rq.stat().st_size > 200000:
                rq.unlink()
            with rq.open("a", encoding="utf-8") as f:
                f.write("%s %s %s %s\n" % (time.strftime("%H:%M:%S"), kind,
                                           self.client_address[0], self.path[:60]))
        except OSError:
            pass

    def do_GET(self):
        self._hit("GET")
        u = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        try:
            if u.path.startswith("/api/"):
                return self._api_get(u.path, q)
            return self._static(u.path)
        except Exception as e:  # noqa: BLE001
            self._json({"ok": False, "msg": "%s: %s" % (type(e).__name__, e)}, 500)

    def do_POST(self):
        self._hit("POST")
        u = urlparse(self.path)
        try:
            return self._api_post(u.path, self._body())
        except Exception as e:  # noqa: BLE001
            self._json({"ok": False, "msg": "%s: %s" % (type(e).__name__, e)}, 500)

    def _static(self, path: str):
        if path in ("/", ""):
            path = "/index.html"
        rel = path.lstrip("/")
        for base in (STATIC, UI):          # 先找 ui/static，再找 ui/
            fp = (base / rel).resolve()
            try:
                inside = str(fp).startswith(str(base.resolve()))
            except OSError:
                inside = False
            if (inside and fp.is_file() and fp.suffix.lower() in MIME
                    and not fp.name.startswith(".")):
                return self._send(200, fp.read_bytes(), MIME[fp.suffix.lower()])
        return self._send(404, b"not found", "text/plain; charset=utf-8")

    def _api_get(self, path, q):
        if path == "/api/state":
            return self._json(state())
        if path == "/api/log":
            n = int(q.get("n") or 200)
            snap = LOGTAIL.snapshot(n)
            snap["ok"] = True
            return self._json(snap)
        if path == "/api/videos":
            return self._json(videos_info())
        if path == "/api/busy":
            # 正在刷哪个账号？界面切账号时用它决定「要不要去平台读分数」——
            # 同一个账号再登录一次会把刷课进程的会话顶掉（Cannot get uid）。
            _info = proc_info() or {}
            _args = str(_info.get("args") or "")
            _m = re.search(r"--account-index\s+(\d+)", _args)
            return self._json({"ok": True, "running": bool(_info.get("running")),
                               "pid": _info.get("pid") or 0,
                               "account": (_m.group(1) if _m else None)})
        if path == "/api/progress":
            rows, fname, at = progress_rows(q.get("account"))
            return self._json({"ok": True, "rows": rows, "file": fname, "at": at})
        if path == "/api/config":
            return self._json(read_config())
        if path == "/api/bank":
            return self._json(bank_search(q.get("q", ""), int(q.get("limit") or 40)))
        if path == "/api/courses":
            return self._json(list_courses(q.get("account") or "0",
                                           force=(q.get("force") in ("1", "true", "yes"))))
        if path == "/api/accounts":
            out = dict(list_accounts(force=(q.get("probe") in ("1", "true", "yes"))))
            out["cfg"] = read_accounts_cfg()
            out["ok"] = True
            return self._json(out)
        if path == "/api/haswin":
            hwnd = _visible_window("网课控制台")
            return self._json({"ok": True, "exists": bool(hwnd),
                               "pid": _window_pid(hwnd) if hwnd else 0})
        if path == "/api/quit":
            threading.Thread(target=lambda: (time.sleep(0.4),
                                             _shutdown("页面点了退出")),
                             daemon=True).start()
            return self._json({"ok": True, "msg": "正在退出"})
        if path == "/api/relay":
            return self._json({"ok": True, "relay": relay_status()})
        if path == "/api/diag":
            return self._json(diag())
        return self._json({"ok": False, "msg": "未知接口 " + path}, 404)

    def _api_post(self, path, body):
        if path == "/api/start":
            return self._json(start_run(body or {}))
        if path == "/api/stop":
            QUEUE["abort"] = True
            info = proc_info()
            if not info["running"]:
                QUEUE["running"] = False
                QUEUE["items"] = []
                return self._json({"ok": True, "msg": "当前没在跑（队列已清空）"})
            _kill_tree(info["pid"])
            time.sleep(1.0)
            return self._json({"ok": not proc_info()["running"],
                               "msg": "已结束（PID %d）" % info["pid"]})
        if path == "/api/accounts":
            body = body or {}
            if body.get("op") == "save":
                return self._json(save_accounts_cfg(body.get("rows") or []))
            return self._json({"ok": False, "msg": "未知账号操作"})
        if path == "/api/config":
            return self._json(write_config(body or {}))
        if path == "/api/bank":
            return self._json(bank_add(body.get("title"), body.get("answer")))
        if path == "/api/bank/sync":
            body = body or {}
            lim = int(body.get("limit") or SYNC["limit"])
            if body.get("limit"):
                SYNC["limit"] = lim
            return self._json(bank_sync(lim, why="手动"))
        if path == "/api/bank/auto":
            body = body or {}
            if "on" in body:
                SYNC["on"] = bool(body["on"])
            if body.get("interval"):
                SYNC["interval"] = max(120, int(body["interval"]))
            if body.get("limit"):
                SYNC["limit"] = max(1, int(body["limit"]))
            SYNC["nextAt"] = 0.0 if SYNC["on"] else SYNC["nextAt"]
            return self._json({"ok": True, "msg": "自动录库已%s" % ("开启" if SYNC["on"] else "关闭"),
                               "sync": sync_status()})
        if path == "/api/open":
            return self._json({"ok": True, "msg": "窗口由托盘负责唤回"})
        if path == "/api/focus":
            return self._json(focus_window())
        if path == "/api/relay":
            act = (body or {}).get("action") or "status"
            if act == "start":
                return self._json(relay_start())
            if act == "stop":
                return self._json(relay_kill())
            if act == "exit":
                threading.Thread(target=_shutdown,
                                 args=("界面点了退出",), daemon=True).start()
                return self._json({"ok": True, "msg": "正在退出"})
            return self._json({"ok": True, "relay": relay_status()})
        if path == "/api/refresh":
            what = (body or {}).get("what") or "progress"
            if what == "progress":
                script = ROOT / "监视" / "progress_check.py"
                args = [sys.executable, str(script)]
                acc = str((body or {}).get("account") or "").strip()
                if acc and acc != "0":
                    args += ["--account-index", acc]
                p = subprocess.run(args, cwd=str(ROOT),
                                   capture_output=True, text=True, encoding="utf-8",
                                   errors="replace", timeout=180,
                                   creationflags=0x08000000)
                tail = "\n".join((p.stdout or "").strip().splitlines()[-14:])
                return self._json({"ok": p.returncode == 0, "msg": tail or "(无输出)"})
            if what == "qbank":
                script = ROOT / "监视" / "collect.py"
                p = subprocess.run([sys.executable, str(script)], cwd=str(ROOT),
                                   capture_output=True, text=True, encoding="utf-8",
                                   errors="replace", timeout=300,
                                   creationflags=0x08000000)
                return self._json({"ok": p.returncode == 0,
                                   "msg": (p.stdout or "").strip()[-500:]})
            return self._json({"ok": False, "msg": "未知刷新目标"})
        return self._json({"ok": False, "msg": "未知接口 " + path}, 404)



# ─────────────────── 成绩归档 + 进度清零告警 ───────────────────
MON = ROOT / "监视"
ALERT_LOG = MON / "alerts.log"
ALERT_SEEN = MON / "alerts_seen.json"
SNAP = MON / "score_snapshot.json"
EXAM_CSV = MON / "exam_history.csv"
WATCH = {"on": True, "interval": 300, "lastAt": None, "msg": "还没跑过", "alerts": 0,
         "lastScan": 0.0}


def _notify_url() -> str:
    """从 config.ini 的 [notification] 段取 url（Server酱 的 .send 地址）。"""
    try:
        txt = CFG.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return ""
    sec = ""
    for line in txt.splitlines():
        t = line.strip()
        if t.startswith("[") and t.endswith("]"):
            sec = t.strip("[]").strip().lower()
            continue
        if sec == "notification" and t.lower().startswith("url"):
            return t.partition("=")[2].strip()
    return ""


def _seen() -> dict:
    d = _read_json(ALERT_SEEN, {})
    return d if isinstance(d, dict) else {}


def _save_seen(d: dict) -> None:
    tmp = ALERT_SEEN.with_suffix(".tmp")
    try:
        tmp.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
        tmp.replace(ALERT_SEEN)
    except OSError:
        pass


def alert(title: str, body: str, key: str = "", once_per_day: bool = True) -> bool:
    """写 alerts.log；配了推送地址就发手机；同 key 一天只发一次。"""
    import urllib.request

    today = time.strftime("%Y-%m-%d")
    seen = _seen()
    if key and once_per_day and seen.get(key) == today:
        return False
    line = "[%s] %s  %s" % (time.strftime("%Y-%m-%d %H:%M:%S"), title, body.replace("\n", " / "))
    try:
        with ALERT_LOG.open("a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
        pass
    url = _notify_url()
    if url:
        def _push():
            try:
                data = json.dumps({"title": title, "text": title, "desp": body}).encode()
                req = urllib.request.Request(
                    url, data=data,
                    headers={"Content-Type": "application/json;charset=utf-8"})
                urllib.request.urlopen(req, timeout=10).read()
            except Exception:  # noqa: BLE001
                pass
        threading.Thread(target=_push, daemon=True).start()
    if key:
        seen[key] = today
        _save_seen(seen)
    return True


def _score_files() -> list:
    files = [PROGRESS]
    try:
        files += sorted(MON.glob("progress_*.json"))
    except OSError:
        pass
    return [f for f in files if f.exists()]


def _read_scores() -> dict:
    """{账号文件: {courseId: 数据}}"""
    out = {}
    for f in _score_files():
        d = _read_json(f, None)
        if not isinstance(d, list):
            continue
        rows = {}
        for r in d:
            if not isinstance(r, dict):
                continue
            p = r.get("progress") or {}
            cid = str(r.get("courseId") or "")
            if not cid:
                continue
            rows[cid] = {"title": r.get("title") or cid,
                         "percent": p.get("percent"), "score": p.get("score"),
                         "video": p.get("video"), "quiz": p.get("quiz"),
                         "exam": p.get("exam")}
        out[f.name] = rows
    return out


def check_scores() -> list:
    """对比上一份快照：进度归零或总分掉 5 分以上就告警。返回新告警标题。"""
    cur = _read_scores()
    old = _read_json(SNAP, {})
    if not isinstance(old, dict):
        old = {}
    fired = []
    for fname, rows in cur.items():
        prev = old.get(fname) or {}
        for cid, r in rows.items():
            p = prev.get(cid) or {}
            pct0, pct1 = p.get("percent"), r.get("percent")
            sc0, sc1 = p.get("score"), r.get("score")
            why = ""
            num = lambda v: isinstance(v, (int, float)) and not isinstance(v, bool)
            if num(pct0) and pct0 > 0 and pct1 == 0 and num(r.get("exam")) and r["exam"] > 0:
                why = "进度 %g%% → 0%%，考试分 %s 还在，视频任务点被平台作废" % (pct0, r.get("exam"))
            elif num(sc0) and num(sc1) and sc0 - sc1 >= 5:
                why = "总分 %.2f → %.2f，掉了 %.2f" % (sc0, sc1, sc0 - sc1)
            if not why:
                continue
            title = "网课掉分：%s" % r.get("title")
            body = ("%s\n账号文件：%s\n视频 %s / 测验 %s / 考试 %s\n"
                    "视频段：%s → %s\n现在：%s%% %s 分"
                    % (why, fname, r.get("video"), r.get("quiz"), r.get("exam"),
                       p.get("video"), r.get("video"), pct1, sc1))
            if alert(title, body, key="rollback:%s:%s" % (fname, cid)):
                fired.append(title)
    merged = {}
    for fname in set(list(old.keys()) + list(cur.keys())):
        m = dict(old.get(fname) or {})
        m.update(cur.get(fname) or {})
        merged[fname] = m
    tmp = SNAP.with_suffix(".tmp")
    try:
        tmp.write_text(json.dumps(merged, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(SNAP)
    except OSError:
        pass
    return fired


def archive_exams() -> int:
    """把日志里的考试记录追加进 exam_history.csv，返回新增场次。"""
    rc, _o, _e = _py("exam_report.py", ["--all"], timeout=240)
    if rc != 0:
        return 0
    d = _read_json(EXAM_RESULTS, None)
    exams = []
    if isinstance(d, dict):
        exams = d.get("exams") or []
    elif isinstance(d, list):
        exams = d
    if not exams:
        return 0
    scores = {}
    for _fname, rows in _read_scores().items():
        for _cid, r in rows.items():
            scores[(r.get("title") or "").strip()] = r.get("score")
    head = ["交卷时间", "课程", "paperId", "题数", "答案库命中", "命中率",
            "AI作答", "覆盖率", "跳过", "未答", "总分"]
    exists = EXAM_CSV.exists()
    done = set()
    if exists:
        try:
            for line in EXAM_CSV.read_text(encoding="utf-8", errors="ignore").splitlines()[1:]:
                parts = line.split(",")
                if len(parts) >= 3:
                    done.add((parts[0], parts[2]))
        except OSError:
            pass
    new = 0
    try:
        with EXAM_CSV.open("a", encoding="utf-8", newline="") as f:
            if not exists:
                f.write(",".join(head) + "\n")
            for e in exams:
                sub = (e.get("submit") or "").strip()
                pid = str(e.get("paperId") or "")
                if not sub or (sub, pid) in done:
                    continue
                q = e.get("questions") or 0
                hit = e.get("hit_key") or 0
                course = (e.get("course") or "").strip()
                row = [sub, course, pid, str(q), str(hit),
                       ("%.0f%%" % (100.0 * hit / q) if q else ""),
                       str(e.get("by_ai") or 0),
                       ("" if e.get("coverage") is None else "%g%%" % e["coverage"]),
                       str(e.get("skip") or 0), str(e.get("unanswered") or 0),
                       str(scores.get(course) or "")]
                f.write(",".join(x.replace(",", " ") for x in row) + "\n")
                new += 1
    except OSError:
        return 0
    return new


def _beat(stage: str) -> None:
    try:
        (UI / "watch.beat").write_text(
            "%s  armed=%s quiet=%.0fs busy=%s stage=%s"
            % (time.strftime("%H:%M:%S"), IDLE.get("armed"),
               time.time() - IDLE.get("lastHit", 0), WATCH.get("busy"), stage),
            encoding="utf-8")
    except OSError:
        pass


def _watch_loop() -> None:
    time.sleep(8)
    while True:
        try:
            _beat("loop")
            busy = (proc_info().get("running") or QUEUE.get("running")
                    or SYNC.get("running"))
            WATCH["busy"] = bool(busy)
            _beat("checked")
            if (IDLE.get("on") and IDLE.get("armed") and not busy
                    and time.time() - IDLE.get("lastHit", 0) > IDLE.get("grace", 90)):
                _shutdown("界面已关闭（静默 %d 秒）" % int(time.time() - IDLE["lastHit"]))
            if time.time() - WATCH.get("lastMenu", 0) > 30:
                WATCH["lastMenu"] = time.time()
                try:
                    _menu_ensure()
                except Exception:
                    pass
            if WATCH.get("on") and time.time() - WATCH.get("lastScan", 0) > 600:
                WATCH["lastScan"] = time.time()
                fired = check_scores()
                n = archive_exams()
                bits = []
                if fired:
                    bits.append("告警 %d 条" % len(fired))
                if n:
                    bits.append("归档 %d 场" % n)
                WATCH["msg"] = "、".join(bits) or "分数正常"
                WATCH["alerts"] = WATCH.get("alerts", 0) + len(fired)
                WATCH["lastAt"] = time.strftime("%Y-%m-%d %H:%M:%S")
        except Exception as e:  # noqa: BLE001
            WATCH["msg"] = "出错：%r" % (e,)
            _beat("ERR %r" % (e,))
        time.sleep(20)


def _hide_console() -> None:
    """把自己那个控制台窗口藏起来（后台运行不该留黑窗）。"""
    try:
        import ctypes
        h = ctypes.windll.kernel32.GetConsoleWindow()
        if h:
            ctypes.windll.user32.ShowWindow(h, 0)
    except Exception:  # noqa: BLE001
        pass


def main() -> int:
    _hide_console()
    try:
        (UI / "server.pid").write_text(str(os.getpid()), encoding="utf-8")
    except OSError:
        pass
    port = DEFAULT_PORT
    args = sys.argv[1:]
    for i, a in enumerate(args):
        if a == "--port" and i + 1 < len(args):
            port = int(args[i + 1])
    import atexit
    atexit.register(lambda: relay_kill() if RELAY.get("owned") else None)
    relay_start()
    # 托盘：关窗口不退出，只有托盘菜单「退出」才真退出。
    # 托盘起不来（极少见）就退回旧行为：界面静默 90 秒自动收工。
    _tray_start()
    try:
        _menu_ensure()
    except Exception:
        pass
    threading.Thread(target=LOGTAIL.loop, daemon=True).start()
    threading.Thread(target=_auto_loop, daemon=True).start()
    threading.Thread(target=_watch_loop, daemon=True).start()
    srv = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    srv.daemon_threads = True
    print("网课控制台  http://127.0.0.1:%d" % port, flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
