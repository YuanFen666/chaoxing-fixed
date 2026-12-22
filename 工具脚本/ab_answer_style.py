# -*- coding: utf-8 -*-
"""
ai_answer_style 的 A/B 实测 + ANEVOL 同题对打（真调 API）
========================================================
【要回答的问题】
  1. 我们问选择题的方式是"洗掉 A./B. 标号 → 要模型复述选项原文 → 再靠框架
     做子序列匹配找回字母"。而 ANEVOL（官方文档
     工具脚本\\anevol_docs_search.html）是"**带标号进去 → 只回字母**"，
     没有"内容→选项"的反向匹配环节。这两条路差多少？
  2. 换模型（flash / v4-pro）能不能补上？
  3. **同一批题，ANEVOL 官方接口 vs 我们本地的 AI 问法，谁更准、差在哪些题上？**
     （题 3 才是"为什么它的分比我高"的直接答案。）

【标尺与它的坑】（v2 修复）
  标尺 = cache.json 里"题库命中过"的真题（题库实考 100%，可当标尺）。
  v1 用 `re.match(r'^\\s*([A-Za-z])', v)` 取首字母，**把多选答案 "AB" 截成了 "A"**，
  于是「…包括：」这种多选题全变成假错例。v2 的取标尺规则：
    * 4 个选项；
    * 形如「一个字母 + 非字母内容」，且**内容里不能再出现任何 ASCII 字母**
      （因此 "AB" / "A甲；B乙" 这类多选被排除）；
    * 内容去标点后长度 >= 2，且**必须是该字母对应那条选项的子序列**
      （证明缓存的字母与内容自洽，顺便挡掉"字母和内容对不上"的脏数据）。

【判定器】复刻 api/base.py:820-828 的单选逻辑：clean_res(res) 后取第一个
  is_subsequence(答案, 选项) 命中的选项，取其首字母。AI 与 ANEVOL 两个类都带
  _AnswerNormalizeMixin，query() 返回的都已经是**选项内容**，所以同一套判定对两者都公平。

【用法】
  python 工具脚本\\ab_answer_style.py [题量，默认 40]
"""
import collections
import configparser
import json
import os
import re
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(ROOT, "源码", "chaoxing-fixed")
sys.path.insert(0, SRC)

import openai  # noqa: E402  真客户端，只为拿到 usage

import api.answer as A  # noqa: E402
from api.answer import TikuChain  # noqa: E402
from api.answer_check import cut  # noqa: E402


# ---------------------------------------------------------------- 框架逻辑复刻
def clean_res(res):
    if isinstance(res, str):
        res = [res]
    return [re.sub(r"^[A-Za-z]|[.,!?;:，。！？；：]", "", c).strip() for c in res]


def is_subsequence(a, o):
    it = iter(o)
    return all(c in it for c in a)


def resolve_single(options_str, res):
    """复刻 base.py study_work 里「题库答案 → 提交字母」的单选逻辑。"""
    options_list = cut(options_str)
    if options_list is None or not res:
        return ""
    t_res = clean_res(res)
    if not t_res:
        return ""
    for o in options_list:
        if is_subsequence(t_res[0], o):
            return o[:1].upper()
    return ""


class NoCache:
    def __init__(self, *a, **kw):
        pass

    def get_cache(self, q):
        return None

    def add_cache(self, q, a):
        pass


# ---------------------------------------------------------------- 记账用外壳
class REC:
    calls = 0
    tin = 0
    tout = 0
    errs = 0
    secs = 0.0


class _WrapCompletions:
    def __init__(self, inner):
        self._inner = inner

    def create(self, **kw):
        t0 = time.time()
        try:
            r = self._inner.create(**kw)
        except Exception:
            REC.errs += 1
            raise
        finally:
            REC.secs += time.time() - t0
        REC.calls += 1
        u = getattr(r, "usage", None)
        if u is not None:
            REC.tin += getattr(u, "prompt_tokens", 0) or 0
            REC.tout += getattr(u, "completion_tokens", 0) or 0
        return r


class _WrapChat:
    def __init__(self, inner):
        self.completions = _WrapCompletions(inner.completions)


class _WrapOpenAI:
    """转发给真客户端，只做个记账。"""
    _real = openai.OpenAI

    def __init__(self, **kw):
        self._inner = _WrapOpenAI._real(**kw)
        self.chat = _WrapChat(self._inner.chat)


# ---------------------------------------------------------------- 取标尺
def gold_of(v, lines):
    """
    从缓存值里取出可信的单选标尺字母；取不到（多选/判断题/不自洽）返回 None。
    """
    v = str(v).strip()
    m = re.match(r"^([A-Za-z])\s*[.、．，,：:]?\s*(.+)$", v)
    if not m:
        return None                                     # 纯字母 / 判断题 / 纯内容
    letter, content = m.group(1).upper(), m.group(2)
    if re.search(r"[A-Za-z]", content):
        return None                                     # "AB" / "A甲；B乙"：多选题，排除
    clean = re.sub(r"[.,!?;:，。！？；：\s]", "", content)
    if len(clean) < 2:
        return None
    idx = "ABCDEFGH".find(letter)
    if idx < 0 or idx >= len(lines):
        return None
    if not is_subsequence(clean, lines[idx]):
        return None                                     # 字母和内容对不上：脏数据
    return letter


# ---------------------------------------------------------------- 主流程
def load_conf():
    c = configparser.ConfigParser()
    c.read(os.path.join(ROOT, "config.ini"), encoding="utf-8-sig")
    return dict(c["tiku"])


def build_chain(conf, provider, style=None, model=None, thinking=None, effort=None):
    A.CacheDAO = NoCache
    A.OpenAI = _WrapOpenAI
    chain = TikuChain()
    cfg = dict(conf)
    cfg["provider"] = provider                       # 每个臂只留一个来源，题题都真的问
    if model:
        cfg["model"] = model
    if style:
        cfg["ai_answer_style"] = style
    if thinking:
        cfg["thinking"] = thinking
    if effort:
        cfg["reasoning_effort"] = effort
    cfg["min_interval_seconds"] = "0.3"
    cfg["anevol_min_interval"] = "0.3"
    chain.config_set(cfg)
    chain.init_tiku()
    return chain


def main():
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 40
    conf = load_conf()

    data = json.load(open(os.path.join(ROOT, "cache.json"), encoding="utf8"))
    items, drops = [], collections.Counter()
    for k, v in data.items():
        if "||" not in k:
            drops["无选项"] += 1
            continue
        title, opts = k.split("||", 1)
        lines = [x.strip() for x in opts.split("\n") if x.strip()]
        if len(lines) != 4:
            drops["非4选项"] += 1
            continue
        g = gold_of(v, lines)
        if not g:
            drops["标尺不可信(多选/判断/不自洽)"] += 1
            continue
        items.append((title, opts, g))
    step = max(1, len(items) // n)
    sample = items[::step][:n]

    print("=" * 100)
    print(" ai_answer_style A/B + ANEVOL 同题对打（真调 API）")
    print("=" * 100)
    print("  配置里的模型   : {!r}".format(conf.get("model")))
    print("  标尺筛选       : 可信单选题 {} 条 / 全部 {} 条".format(len(items), len(data)))
    print("  丢弃原因       : {}".format(dict(drops)))
    print("  本次抽样       : {} 条".format(len(sample)))
    print()

    arms = [
        ("AI::flash::think-off", "AI", "content", "deepseek-flash", "flash + 关思考（当前 config，基线）", "disabled", "low"),
        ("AI::v4pro::think-high", "AI", "content", "deepseek-v4-pro", "v4-pro + 开思考(high)：验证'推理模型被我们关掉了思考'", "enabled", "high"),
        ("ANEVOL::官方接口", "TikuAnevol", None, None, "ANEVOL 官方 /api/search（对照组）", None, None),
    ]

    results = {}          # arm_key -> [got, ...]
    raw_ans = {}          # arm_key -> [原始答案, ...]
    summary = []
    for key, provider, style, model, desc, thinking, effort in arms:
        try:
            chain = build_chain(conf, provider, style, model, thinking, effort)
        except Exception as e:  # noqa: BLE001
            print("  !! 初始化失败 {}: {} {}".format(key, type(e).__name__, e))
            continue
        REC.calls = REC.tin = REC.tout = REC.errs = 0
        REC.secs = 0.0
        got_list, raw_list, wrong = [], [], []
        for i, (title, opts, gold) in enumerate(sample):
            ans = None
            try:
                ans = chain.query({"title": title, "options": opts, "type": "single"})
            except Exception as e:  # noqa: BLE001
                print("     异常 {}: {} {}".format(key, type(e).__name__, str(e)[:60]))
            got = resolve_single(opts, ans) if ans else ""
            got_list.append(got)
            raw_list.append(str(ans)[:26])
            if got != gold:
                wrong.append((title[:38], gold, got or "?", str(ans)[:26]))
        results[key] = got_list
        raw_ans[key] = raw_list
        ok = sum(1 for g, (_, _, gold) in zip(got_list, sample) if g == gold)
        total = len(sample)
        acc = ok / total * 100 if total else 0.0
        summary.append((key, desc, ok, total, acc, REC.tin, REC.tout, REC.secs))
        print("  --- {:<28} | {} ---".format(key, desc))
        print("      正确 {}/{} = {:.1f}%   均 {:.2f}s/题   token 入 {} 出 {}"
              .format(ok, total, acc, REC.secs / max(1, total), REC.tin, REC.tout))
        for w in wrong[:3]:
            print("      错例: {!r} 标准={} 交={} 原始={!r}".format(*w))
        print()

    print("-" * 100)
    print(" 结论（按正确率排序）")
    for key, desc, ok, total, acc, tin, tout, secs in sorted(summary, key=lambda x: -x[4]):
        print("    {:<28} {:5.1f}%   ({}/{})".format(key, acc, ok, total))
    print()

    # ---------------- 真实差距：同一批题，我们 vs ANEVOL ----------------
    ours_key = "AI::flash::think-off"
    theirs_key = "ANEVOL::官方接口"
    if ours_key in results and theirs_key in results:
        ours, theirs = results[ours_key], results[theirs_key]
        only_theirs, only_ours = [], []
        for i, (title, opts, gold) in enumerate(sample):
            if ours[i] != gold and theirs[i] == gold:
                only_theirs.append((i, title, gold, ours[i], theirs[i], raw_ans[ours_key][i], raw_ans[theirs_key][i]))
            elif ours[i] == gold and theirs[i] != gold:
                only_ours.append((i, title, gold, ours[i], theirs[i]))
        print("-" * 100)
        print(" ★ 差距定位（同一批 {} 题）".format(len(sample)))
        print("   我们错 / ANEVOL 对 : {} 题".format(len(only_theirs)))
        print("   我们对 / ANEVOL 错 : {} 题".format(len(only_ours)))
        print()
        print("   —— 我们错、ANEVOL 对的题（如果这里很多，说明差距是真的）——")
        for i, title, gold, og, tg, oraw, traw in only_theirs:
            print("   [{}] {!r}".format(i, title))
            print("        标准={}  我们={}({!r})  ANEVOL={}({!r})".format(gold, og or "?", oraw, tg or "?", traw))
        print()
        print("   —— 我们对、ANEVOL 错的题 ——")
        for i, title, gold, og, tg in only_ours:
            print("   [{}] {!r}  标准={}  我们={} ANEVOL={}".format(i, title, gold, og, tg or "?"))
    print("=" * 100)
    return 0


if __name__ == "__main__":
    sys.exit(main())
