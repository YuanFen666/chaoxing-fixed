# -*- coding: utf-8 -*-
"""
多选题「问法」专项 A/B（真调 API，同批题逐题对照）
==================================================
【为什么做这个】
  2026-10-08 的多选实测（工具脚本\\ab_multi_choice_100.out.txt，100 题）：
      AI per_option 82%  >  ANEVOL 80%  >  AI all 79%  >  per_option+v4-pro 69%
  两边都不比对方准，残错的形态是**多选/少选**（标准=BD 交=BCD 这类"选多了"占多数）。
  所以下一步不是换模型（已证伪），而是改**怎么问**。

【本脚本测什么】每道多选、每个选项单独问一次是非题，但换三种问法；
  外加两种一次性问法；再外加"逐项判断 + 自洽性投票"（生产代码自带的能力）。
  最后把所有逐项问法的**选项级判定**交叉组合（取交集/多数派），
  这些组合是**零额外调用**从已有判定里算出来的。

  逐项三种问法：
    now      生产现用：「请只判断这一个选项的说法是否正确」
    must     必须选中：「只有确信它一定属于本题答案才回'对'，有一点怀疑就回'错'」
    devil    找错：「先主动找出这个选项可能错在哪里，找不到任何问题才回'对'」
  一次性两种问法：
    all_now      生产现用（要求两个以上，回选项内容）
    all_strict   宁少勿多：「只输出必然正确的选项，不确定的不要输出」

【标尺与判定】与 ab_multi_choice.py 完全一致（复用其实现）：
  标尺 = cache.json 里"每个选中项一行、字母+该选项原文"且内容能对上该选项的缓存值；
  判定 = 复刻 api/base.py:806-819（内容->子序列匹配->选项首字母）。

【用法】
  python 工具脚本\\ab_multi_prompt.py [题量，默认 100]
输出：工具脚本\\ab_multi_prompt.out.txt（报告，UTF-8）
      工具脚本\\ab_multi_prompt.json（每题的选项级判定，便于后续再算）
"""
import collections
import json
import os
import re
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "源码", "chaoxing-fixed"))
sys.path.insert(0, os.path.join(ROOT, "工具脚本"))

import openai  # noqa: E402

import api.answer as A  # noqa: E402
from ab_multi_choice import (  # noqa: E402
    REC, build_chain, clean_res, is_subsequence, load_conf, multi_gold_of,
    resolve_multi,
)

OUT_TXT = os.path.join(ROOT, "工具脚本", "ab_multi_prompt.out.txt")
OUT_JSON = os.path.join(ROOT, "工具脚本", "ab_multi_prompt.json")

LETTERS = "ABCDEFGH"

# ---------------------------------------------------------------- 问法定义
SYS_PO = {
    "now": ("下面给出【一道多选题】和它的【其中一个选项】。"
            "请只判断这一个选项的说法是否正确，不要考虑其它选项。"
            "以json格式输出：{\"Answer\": [\"对\"]} 或 {\"Answer\": [\"错\"]}。"
            "除此之外不要输出任何多余的内容，也不要使用MD语法。"),
    "must": ("下面给出【一道多选题】和它的【其中一个选项】。本题的正确选项可能不止一个。"
             "请判断：这个选项是否**一定属于**本题的正确答案（即答案里必须有它、不选它就丢分）。"
             "只有在你确信这一点时才回答「对」；"
             "只要它有一点不准确、不完整、说法太绝对、或与题干不相关，就回答「错」。"
             "以json格式输出：{\"Answer\": [\"对\"]} 或 {\"Answer\": [\"错\"]}。"
             "除此之外不要输出任何多余的内容，也不要使用MD语法。"),
    "devil": ("下面给出【一道多选题】和它的【其中一个选项】。"
              "请你站在**质疑者**的立场，先主动寻找这个选项**可能错在哪里**"
              "（概念不符、以偏概全、表述绝对化、与题干无关等）。"
              "只要确实能找到这类问题，就回答「错」；"
              "只有在你完全找不到问题时，才回答「对」。"
              "以json格式输出：{\"Answer\": [\"对\"]} 或 {\"Answer\": [\"错\"]}。"
              "除此之外不要输出任何多余的内容，也不要使用MD语法。"),
}

SYS_ALL = {
    "all_now": ("本题为多选题，你必须选择两个或以上选项，请根据题目和选项回答问题，"
                "以json格式输出正确的选项内容，示例回答："
                "{\"Answer\": [\"答案1\",\n\"答案2\",\n\"答案3\"]}。"
                "除此之外不要输出任何多余的内容，也不要使用MD语法。"
                "如果你使用了互联网搜索，也请不要返回搜索的结果和参考资料"),
    "all_strict": ("本题为多选题，正确选项可能有两个或更多。请根据题目和选项回答问题。"
                   "**只输出你有充分把握、必然正确的选项内容**；"
                   "只要有任何不确定、或说法有瑕疵的选项，都不要输出（宁可少选，不要多选）。"
                   "以json格式输出，示例回答：{\"Answer\": [\"答案1\",\n\"答案2\"]}。"
                   "除此之外不要输出任何多余的内容，也不要使用MD语法。"),
}


class REP:
    """报告累加器：既能直接 print，也能落盘（UTF-8）。"""
    lines = []

    @classmethod
    def w(cls, s=""):
        cls.lines.append(s)
        try:
            print(s, flush=True)
        except Exception:  # noqa: BLE001
            pass

    @classmethod
    def save(cls):
        with open(OUT_TXT, "w", encoding="utf-8") as f:
            f.write("\n".join(cls.lines) + "\n")


def parse_answer_list(text):
    """从模型输出里取出 Answer 数组（复刻 api/answer.py 的 md/json 清洗思路）。"""
    t = str(text or "")
    m = re.search(r"```(?:json)?\s*(.*?)\s*```", t, re.DOTALL)
    if m:
        t = m.group(1)
    m = re.search(r'"Answer"\s*:\s*\[(.*?)\]', t, re.DOTALL)
    if not m:
        return []
    inner = m.group(1)
    items = re.findall(r'"([^"]*)"', inner)
    if not items:
        items = [x.strip().strip('"\'') for x in inner.split(",") if x.strip()]
    return [x for x in items if x.strip()]


def contents_to_letters(items, options_list):
    """复刻 base.py 多选：答案片段 -> 子序列匹配 -> 选项首字母（收全、去重、排序）。"""
    got = set()
    for it in clean_res(items):
        if not it:
            continue
        for idx, o in enumerate(options_list):
            if is_subsequence(it, o):
                got.add(LETTERS[idx])
    return "".join(sorted(got))


class TOT:
    """跨臂累计的调用统计（REC 会被逐臂重置，这里留总数）。"""
    calls = 0
    tin = 0
    tout = 0
    secs = 0.0
    fails = collections.Counter()

    @classmethod
    def take(cls):
        cls.calls += REC.calls
        cls.tin += REC.tin
        cls.tout += REC.tout
        cls.secs += REC.secs


def main():
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 100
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
        items.append((title, opts, lines, g))
    step = max(1, len(items) // n)
    qs = items[::step][:n]

    REP.w("=" * 100)
    REP.w(" 多选题「问法」专项 A/B（真调 API）")
    REP.w("=" * 100)
    REP.w("  可信多选题样本 : {} 条".format(len(items)))
    REP.w("  丢弃原因       : {}".format(dict(drops)))
    REP.w("  本次抽样       : {} 条".format(len(qs)))
    REP.w("  答案字母分布   : {}".format(dict(collections.Counter(g for _, _, _, g in qs))))
    REP.w()

    client = openai.OpenAI(base_url=(conf.get("endpoint") or "").strip(),
                           api_key=(conf.get("key") or "").strip())
    model = (conf.get("model") or "deepseek-flash").strip()
    REP.w("  模型           : {}".format(model))

    last = [0.0]

    def ask(system, user, tag):
        wait = 0.3 - (time.time() - last[0])
        if wait > 0:
            time.sleep(wait)
        last[0] = time.time()
        for attempt in (1, 2):
            t0 = time.time()
            try:
                r = client.chat.completions.create(
                    model=model,
                    messages=[{"role": "system", "content": system},
                              {"role": "user", "content": user}],
                    temperature=0,
                    extra_body={"thinking": {"type": "disabled"}},
                )
                REC.calls += 1
                REC.secs += time.time() - t0
                u = getattr(r, "usage", None)
                if u is not None:
                    REC.tin += getattr(u, "prompt_tokens", 0) or 0
                    REC.tout += getattr(u, "completion_tokens", 0) or 0
                return r.choices[0].message.content
            except Exception as e:  # noqa: BLE001
                if attempt == 2:
                    TOT.fails["{}:{}".format(tag, type(e).__name__)] += 1
                    REP.w("     调用失败 {} -> {}: {}".format(tag, type(e).__name__, str(e)[:80]))
                    return None
                time.sleep(1.0)
        return None

    # ------------------------------------------------------------ 逐项三种问法
    po_verdicts = {}
    for name, system in SYS_PO.items():
        REC.calls = REC.tin = REC.tout = 0
        REC.secs = 0.0
        REP.w("  --- 逐项问法 [{}] 开跑（{} 题 x 4 选项）...".format(name, len(qs)))
        rows = []
        for qi, (title, opts_s, opts_l, gold) in enumerate(qs, 1):
            row = {}
            for idx, opt in enumerate(opts_l):
                raw = ask(system, "题目：{}\n待判断的选项：{}".format(title, opt), name)
                v = A.AI._parse_yes_no(raw) if raw is not None else None
                row[LETTERS[idx]] = v or "?"
            rows.append(row)
            if qi % 20 == 0:
                REP.w("        ... {}/{}".format(qi, len(qs)))
        po_verdicts[name] = rows
        TOT.take()
        REP.w("        [{}] 完成：调用 {} 次  token 入 {} 出 {}".format(
            name, REC.calls, REC.tin, REC.tout))

    # ------------------------------------------------------------ 一次性两种问法
    all_picks = {}
    for name, system in SYS_ALL.items():
        REC.calls = REC.tin = REC.tout = 0
        REC.secs = 0.0
        REP.w("  --- 一次性问法 [{}] 开跑（{} 题）...".format(name, len(qs)))
        picks = []
        for qi, (title, opts_s, opts_l, gold) in enumerate(qs, 1):
            raw = ask(system, "题目：{}\n选项：{}".format(title, opts_s), name)
            picks.append(contents_to_letters(parse_answer_list(raw), opts_l) if raw else "")
            if qi % 20 == 0:
                REP.w("        ... {}/{}".format(qi, len(qs)))
        all_picks[name] = picks
        TOT.take()

    # ------------------------------------------------------------ 生产链自带的自洽性投票
    sc_picks, sc_meta = [""] * len(qs), "未跑"
    try:
        REC.calls = REC.tin = REC.tout = 0
        REC.secs = 0.0
        chain_sc = build_chain(conf, "AI", "per_option", model)
        # config_set 存的是同一个 dict 的引用（answer.py:300-301），
        # 所以改链的 _conf 就等于改它下面每个题库实例的 _conf。
        chain_sc._conf["self_consistency"] = "2"
        chain_sc._conf["min_interval_seconds"] = "0.3"
        REP.w("  --- 逐项 + 自洽性投票（self_consistency=2，第2次打乱选项）...")
        picks = []
        for qi, (title, opts_s, opts_l, gold) in enumerate(qs, 1):
            ans = chain_sc.query({"title": title, "options": opts_s, "type": "multiple"})
            picks.append(resolve_multi(opts_s, ans) if ans else "")
            if qi % 20 == 0:
                REP.w("        ... {}/{}".format(qi, len(qs)))
        sc_picks = picks
        TOT.take()
        sc_meta = "self_consistency=2"
    except Exception as e:  # noqa: BLE001
        sc_meta = "失败 {}: {}".format(type(e).__name__, str(e)[:60])
        REP.w("     自洽性投票臂" + sc_meta)

    # ------------------------------------------------------------ ANEVOL 参照
    anevol_picks = [""] * len(qs)
    try:
        REC.calls = REC.tin = REC.tout = 0
        REC.secs = 0.0
        chain_an = build_chain(conf, "TikuAnevol", None, None)
        REP.w("  --- ANEVOL 官方接口（参照）...")
        for qi, (title, opts_s, opts_l, gold) in enumerate(qs, 1):
            ans = chain_an.query({"title": title, "options": opts_s, "type": "multiple"})
            anevol_picks[qi - 1] = resolve_multi(opts_s, ans) if ans else ""
            if qi % 20 == 0:
                REP.w("        ... {}/{}".format(qi, len(qs)))
        TOT.take()
    except Exception as e:  # noqa: BLE001
        REP.w("     ANEVOL 臂失败 -> {}: {}".format(type(e).__name__, str(e)[:60]))

    # ------------------------------------------------------------ 评估
    def po_picks(name, min_pick=0):
        """逐项问法 -> 字母串；少于 min_pick 个（默认 1）则视为不可靠、返回 None。"""
        out = []
        for row in po_verdicts[name]:
            got = "".join(sorted(k for k, v in row.items() if v == "yes"))
            out.append(got if len(got) >= max(1, min_pick) else None)
        return out

    def acc_of(picks, fallback=None):
        ok = 0
        for i, (_, _, _, gold) in enumerate(qs):
            p = picks[i]
            if not p and fallback is not None:
                p = fallback[i]
            if p and p == gold:
                ok += 1
        return ok

    def inter(a, b, min_pick=0, fallback=None):
        """交集：两个问法都判 yes 的选项才算选中（零额外调用）。"""
        out = []
        for i in range(len(qs)):
            ra, rb = po_verdicts[a][i], po_verdicts[b][i]
            got = "".join(sorted(k for k in ra if ra[k] == "yes" and rb.get(k) == "yes"))
            if len(got) < max(1, min_pick):
                out.append(None)
            else:
                out.append(got)
        return out

    def vote(a, b, c):
        """多数派：三个问法里至少两个判 yes 才算选中（零额外调用）。"""
        out = []
        for i in range(len(qs)):
            got = ""
            for k in LETTERS[:4]:
                yes = sum(1 for nm in (a, b, c) if po_verdicts[nm][i].get(k) == "yes")
                if yes >= 2:
                    got += k
            out.append("".join(sorted(got)))
        return out

    table = []
    for name in SYS_PO:
        table.append(("逐项::" + name, acc_of(po_picks(name)), ""))
        table.append(("逐项::" + name + " (>=2)", acc_of(po_picks(name, 2), all_picks["all_now"]),
                      "判别不出2个就退回一次性问法"))
    for name in SYS_ALL:
        table.append(("一次性::" + name, acc_of(all_picks[name]), ""))
    for a, b in (("now", "must"), ("now", "devil"), ("must", "devil")):
        table.append(("交集::{}&{}".format(a, b), acc_of(inter(a, b)), "零额外调用"))
        table.append(("交集::{}&{} (>=2)".format(a, b),
                      acc_of(inter(a, b, 2), all_picks["all_now"]), "不足2个退回一次性"))
    table.append(("多数派::now/must/devil", acc_of(vote("now", "must", "devil")), "零额外调用"))
    table.append(("多数派::now/must/devil (>=2)",
                  acc_of(vote("now", "must", "devil"), all_picks["all_now"]),
                  "不足2个退回一次性"))
    table.append(("逐项+投票::self_consistency=2", acc_of(sc_picks), sc_meta))
    table.append(("ANEVOL::官方接口", acc_of(anevol_picks), "参照"))

    REP.w()
    REP.w("-" * 100)
    REP.w(" 结论（按正确率排序，共 {} 题）".format(len(qs)))
    REP.w()
    REP.w("   {:<34} {:>8}   {:<8} {}".format("臂", "正确率", "对/总", "说明"))
    base = None
    for label, ok, desc in sorted(table, key=lambda x: -x[1]):
        REP.w("   {:<34} {:7.1f}%   {:>3}/{:<4} {}".format(label, ok / len(qs) * 100,
                                                           ok, len(qs), desc))
        if label == "逐项::now":
            base = ok
    if base is not None:
        REP.w()
        REP.w("   基线 逐项::now = {:.1f}%（{} 题）".format(base / len(qs) * 100, len(qs)))

    REP.w()
    REP.w("   累计调用 {} 次  token 入 {} 出 {}  净耗时 {:.1f}s".format(
        TOT.calls, TOT.tin, TOT.tout, TOT.secs))
    if TOT.fails:
        REP.w("   调用失败统计：{}".format(dict(TOT.fails)))

    REP.w()
    REP.w("-" * 100)
    REP.w(" 逐题明细（标准 / now / must / devil / all_now / all_strict / 投票 / ANEVOL）")
    for i, (title, opts_s, opts_l, gold) in enumerate(qs):
        def pk(name):
            return "".join(sorted(k for k, v in po_verdicts[name][i].items() if v == "yes"))
        now, must, devil = pk("now"), pk("must"), pk("devil")
        mark = " " if (now == gold and must == gold and devil == gold) else "*"
        REP.w("  {}[{:>3}] {!r:<46} 标准={:<4} now={:<4} must={:<4} devil={:<4} "
              "all={:<4} strict={:<4} 投票={:<4} ANEVOL={}"
              .format(mark, i, title[:44], gold, now or "-", must or "-", devil or "-",
                      all_picks["all_now"][i] or "-", all_picks["all_strict"][i] or "-",
                      sc_picks[i] or "-", anevol_picks[i] or "-"))
    REP.w("=" * 100)
    REP.save()

    with open(OUT_JSON, "w", encoding="utf-8") as f:
        json.dump({
            "sample": [{"title": t, "options": o, "gold": g} for t, o, _, g in qs],
            "verdicts": po_verdicts,
            "all_picks": all_picks,
            "sc_picks": sc_picks,
            "anevol_picks": anevol_picks,
        }, f, ensure_ascii=False, indent=1)
    print("报告已写入：{}".format(OUT_TXT))
    print("判定明细已写入：{}".format(OUT_JSON))
    return 0


if __name__ == "__main__":
    sys.exit(main())
