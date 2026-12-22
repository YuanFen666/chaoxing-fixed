# -*- coding: utf-8 -*-
"""探明阿里云百炼（业务空间专属域名）可用模型。

安全约定：只从 config.ini 读 endpoint/key —— **绝不把密钥写进脚本本身**。
（工具脚本/ 整个目录会被 工具脚本\\publish_to_github.ps1 拷贝进公开仓库。）

用法：
    python 工具脚本\\probe_bailian.py                 # 列模型 + 测试前 6 个
    python 工具脚本\\probe_bailian.py qwen-plus qwen-turbo   # 只测指定的
"""
import configparser
import json
import os
import sys
import time
import urllib.error
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CFG = os.path.join(ROOT, "config.ini")

PROMPT = (
    "单选题：1+1 等于多少？\nA. 1\nB. 2\nC. 3\n"
    '请只输出 JSON：{"answer":"选项字母"}'
)


def load_cfg():
    cp = configparser.ConfigParser()
    cp.read(CFG, encoding="utf-8-sig")
    sec = cp["tiku"] if cp.has_section("tiku") else cp[cp.sections()[0]]
    return sec.get("endpoint", "").strip(), sec.get("key", "").strip()


def mask(k):
    if len(k) <= 20:
        return "***"
    return k[:14] + "…" + k[-4:]


def call(url, key, payload=None, timeout=90):
    headers = {"Authorization": "Bearer " + key, "Content-Type": "application/json"}
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(
        url, data=data, headers=headers, method="POST" if payload is not None else "GET"
    )
    t0 = time.time()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, resp.read().decode("utf-8", "replace"), time.time() - t0
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode("utf-8", "replace"), time.time() - t0
    except Exception as exc:  # noqa: BLE001
        return None, repr(exc), time.time() - t0


def main():
    endpoint, key = load_cfg()

    argv = list(sys.argv[1:])
    override = None
    remaining = []
    for arg in argv:
        if arg.startswith("--endpoint="):
            override = arg.split("=", 1)[1]
        else:
            remaining.append(arg)
    if override:
        endpoint = override

    base = endpoint.rstrip("/")
    print("endpoint = %s" % endpoint)
    print("key      = %s (len=%d)" % (mask(key), len(key)))

    status, raw, elapsed = call(base + "/models", key)
    print("\n--- GET %s/models  ->  %s  (%.2fs)" % (base, status, elapsed))

    ids = []
    if status == 200:
        try:
            payload = json.loads(raw)
            ids = [str(m.get("id", "")) for m in payload.get("data", [])]
        except Exception as exc:  # noqa: BLE001
            print("解析失败: %r" % (exc,))
    if ids:
        print("可用模型 %d 个" % len(ids))
        if not remaining:
            for mid in ids:
                print("    %s" % mid)
    else:
        print("原始返回（前 1000 字符）：\n%s" % raw[:1000])

    candidates = remaining
    if not candidates:
        candidates = ids[:6]
    if not candidates:
        print("\n（拿不到模型列表，跳过连通性测试）")
        return

    print("\n--- 逐个测试 chat/completions ---")
    for mid in candidates:
        body = {
            "model": mid,
            "messages": [{"role": "user", "content": PROMPT}],
            "temperature": 0,
        }
        status, raw, elapsed = call(base + "/chat/completions", key, body)
        text = ""
        usage = ""
        if status == 200:
            try:
                payload = json.loads(raw)
                text = payload["choices"][0]["message"].get("content") or ""
                text = text.replace("\n", " ")[:120]
                usage = json.dumps(payload.get("usage", {}), ensure_ascii=False)
            except Exception as exc:  # noqa: BLE001
                text = "解析失败 %r / %s" % (exc, raw[:200])
        else:
            text = raw.replace("\n", " ")[:200]
        print("  [%s] %-28s %s  %.2fs  %s" % (status, mid, usage, elapsed, text))


if __name__ == "__main__":
    main()