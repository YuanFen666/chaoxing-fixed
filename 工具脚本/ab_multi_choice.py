# -*- coding: utf-8 -*-
"""
多选题专项 A/B + ANEVOL 同题对打（真调 API）
==========================================
【为什么要单独测多选】
  项目自己 85 题实考的分题型数据（config.ini:198-201）：
      单选 35/40 = 87.5%   判断 26/30 = 86.7%   **多选 22/30 = 73.3%**
  多选是唯一明显的短板。而单选那一轮实测（工具脚本\\ab_answer_v2.out.txt）
  我们自己的管道 97.5% 、ANEVOL 85% —— 说明"AI 不如题库"在单选上不成立。
  那差距到底在哪？就在多选。

【标尺】cache.json 里的多选缓存值形如：
      "A工业机器人\nD特种机器人"          （每个选中项一行，"字母+该选项原文"）
  取标尺规则：>=2 行；每行形如「字母 + 内容」，内容里不含 ASCII 字母；
  每行内容必须是**该字母对应那条选项**的子序列（自洽校验）；字母互不相同。

【判定】复刻 api/base.py:806-819 的多选逻辑：
      options_list = cut(q["options"]); res_list = cut(res)
      for _a in clean_res(res_list):
          for o in options_list:
              if is_subsequence(_a, o): answer += o[:1]
      answer = "".join(sorted(answer))
  （multi_cut() 的实现就是调用 answer_check.cut()，见 base.py:696。）

【用法】
  python 工具脚本\\ab_multi_choice.py [题量，默认 30]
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

import openai  # noqa: E402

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


def resolve_multi(options_str, res):
    """复刻 base.py 多选：每个答案片段去匹配选项，命中就收集该选项首字母，最后排序。"""
    options_list = cut(options_str)
    if options_list is None or not res:
        return ""
    res_list = cut(res)
    if res_list is None:
        return ""
    answer = ""
    for _a in clean_res(res_list):
        for o in options_list:
            if is_subsequence(_a, o):
                answer += o[:1]
    return "".join(sorted(set(answer)))


class NoCache:
    def __init__(self, *a, **kw):
        pass

    def get_cache(self, q):
        return None

    def add_cache(self, q, a):
        pass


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
    _real = openai.OpenAI

    def __init__(self, **kw):
        self._inner = _WrapOpenAI._real(**kw)
        self.chat = _WrapChat(self._inner.chat)


# ---------------------------------------------------------------- 取标尺
def multi_gold_of(v, lines):
    """从缓存值里取出可信的多选字母（如 'AD'）；取不到返回 None。"""
    v = str(v).strip()
    parts = [x.strip() for x in v.split("\n") if x.strip()]
    if len(parts) < 2:
        return None
    letters = []
    for p in parts:
        m = re.match(r"^([A-Za-z])\s*[.、．，,：:]?\s*(.+)$", p)
        if not m:
            return None
        letter, content = m.group(1).upper(), m.group(2)
        if re.search(r"[A-Za-z]", content):
            return None                       # 内容里还有字母：不可信
        clean = re.sub(r"[.,!?;:，。！？；：\s]", "", content)
        if len(clean) < 2:
            return None
        idx = "ABCDEFGH".find(letter)
        if idx < 0 or idx >= len(lines):
            return None
        if not is_subsequence(clean, lines[idx]):
            return None                       # 字母与内容对不上：脏数据
        letters.append(letter)
    if len(set(letters)) != len(letters):
        return None                           # 同一个字母重复
    return "".join(sorted(set(letters)))


def load_conf():
    c = configparser.ConfigParser()
    c.read(os.path.join(ROOT, "config.ini"), encoding="utf-8-sig")
    return dict(c["tiku"])


def build_chain(conf, provider, mode=None, model=None):
    A.CacheDAO = NoCache
    A.OpenAI = _WrapOpenAI
    chain = TikuChain()
    cfg = dict(conf)
    cfg["provider"] = provider
    if model:
        cfg["model"] = model
    if mode:
        cfg["multi_choice_mode"] = mode
    cfg["min_interval_seconds"] = "0.3"
    cfg["anevol_min_interval"] = "0.3"
    chain.config_set(cfg)
    chain.init_tiku()
    return chain


def main():
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 30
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
        g = multi_gold_of(v, lines)
        if not g:
            drops["标尺不可信"] += 1
            continue
        items.append((title, opts, g))
    step = max(1, len(items) // n)
    sample = items[::step][:n]

    print("=" * 100)
    print(" 多选题专项 A/B + ANEVOL 同题对打（真调 API）")
    print("=" * 100)
    print("  可信多选题样本 : {} 条".format(len(items)))
    print("  丢弃原因       : {}".format(dict(drops)))
    print("  本次抽样       : {} 条".format(len(sample)))
    print("  答案字母分布   : {}".format(dict(collections.Counter(g for _, _, g in sample))))
    print()

    arms = [
        ("AI::per_option::flash", "AI", "per_option", "deepseek-flash", "逐项判断（当前默认）"),
        ("AI::all::flash", "AI", "all", "deepseek-flash", "一次性问"),
        ("AI::per_option::v4-pro", "AI", "per_option", "deepseek-v4-pro", "逐项判断 + 强模型"),
        ("ANEVOL::官方接口", "TikuAnevol", None, None, "ANEVOL /api/search（type=multiple）"),
    ]

    results, raw_ans, summary = {}, {}, []
    for key, provider, mode, model, desc in arms:
        try:
            chain = build_chain(conf, provider, mode, model)
        except Exception as e:  # noqa: BLE001
            print("  !! 初始化失败 {}: {} {}".format(key, type(e).__name__, e))
            continue
        REC.calls = REC.tin = REC.tout = REC.errs = 0
        REC.secs = 0.0
        got_list, raw_list, wrong = [], [], []
        for title, opts, gold in sample:
            ans = None
            try:
                ans = chain.query({"title": title, "options": opts, "type": "multiple"})
            except Exception as e:  # noqa: BLE001
                print("     异常 {}: {} {}".format(key, type(e).__name__, str(e)[:60]))
            got = resolve_multi(opts, ans) if ans else ""
            got_list.append(got)
            raw_list.append(str(ans)[:30])
            if got != gold:
                wrong.append((title[:34], gold, got or "?", str(ans)[:34]))
        results[key] = got_list
        raw_ans[key] = raw_list
        ok = sum(1 for g, (_, _, gold) in zip(got_list, sample) if g == gold)
        total = len(sample)
        acc = ok / total * 100 if total else 0.0
        summary.append((key, desc, ok, total, acc, REC.calls, REC.tin, REC.tout))
        print("  --- {:<24} | {} ---".format(key, desc))
        print("      正确 {}/{} = {:.1f}%   调用 {} 次   token 入 {} 出 {}"
              .format(ok, total, acc, REC.calls, REC.tin, REC.tout))
        for w in wrong[:3]:
            print("      错例: {!r} 标准={} 交={} 原始={!r}".format(*w))
        print()

    print("-" * 100)
    print(" 结论（按正确率排序）")
    for key, desc, ok, total, acc, calls, tin, tout in sorted(summary, key=lambda x: -x[4]):
        print("    {:<24} {:5.1f}%   ({}/{})   调用 {} 次".format(key, acc, ok, total, calls))
    print()

    ours_key, theirs_key = "AI::per_option::flash", "ANEVOL::官方接口"
    if ours_key in results and theirs_key in results:
        ours, theirs = results[ours_key], results[theirs_key]
        only_theirs = [(i, t, g) for i, (t, _, g) in enumerate(sample)
                       if ours[i] != g and theirs[i] == g]
        only_ours = [(i, t, g) for i, (t, _, g) in enumerate(sample)
                     if ours[i] == g and theirs[i] != g]
        print("-" * 100)
        print(" ★ 差距定位（同一批 {} 题）".format(len(sample)))
        print("   我们错 / ANEVOL 对 : {} 题".format(len(only_theirs)))
        print("   我们对 / ANEVOL 错 : {} 题".format(len(only_ours)))
        print()
        for i, title, gold in only_theirs:
            print("   [{}] {!r}  标准={} 我们={}({!r}) ANEVOL={}({!r})"
                  .format(i, title, gold, ours[i] or "?", raw_ans[ours_key][i],
                          theirs[i] or "?", raw_ans[theirs_key][i]))
        print()
        for i, title, gold in only_ours:
            print("   [{}] {!r}  标准={} 我们={} ANEVOL={}".format(i, title, gold, ours[i], theirs[i] or "?"))
    print("=" * 100)
    return 0


if __name__ == "__main__":
    sys.exit(main())
