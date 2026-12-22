# -*- coding: utf-8 -*-
"""
ai_answer_style（选择题答案形态）自测 —— 离线，假大模型响应
============================================================
【背景】2026-10-08 看了自己调用的题库 ANEVOL 的官方文档
（https://tiku.anevol.cn/docs/search ，本地留档 工具脚本\\anevol_docs_search.html）：
它的 /api/search 其实**不是题库检索，而是 AI 答题**（响应里会回 model / using_backup）。
它的做法是「**带标号选项进去 → 只回字母**」，全程**没有**"内容 → 选项"的反向匹配。

我们一直相反：把 "A."/"A、" 标号洗掉，要模型**复述选项原文**（"以json格式输出正确的
选项内容"），再靠框架在 api/base.py:820-828 做**子序列匹配**去找是哪个选项。
于是多出一个**我们独有的**易错环节：模型只要把选项改写了（换个词、少一个字、
漏个标点），子序列就断了 —— 这一题要么落到**别的选项**上，要么根本匹配不到、
只能随机作答。

本自测验证的是**机制**（真实准确率差异见 工具脚本\\ab_answer_style.py 的 A/B 实测）：
  1. 开关默认关（content），行为与改动前完全一致；
  2. 开成 letter 后：选项**带标号**发出、话术变成"只填字母"；
  3. 单选/多选字母都能按**我们自己发出去的那个列表**映射回选项原文；
  4. ★关键对照：模型改写选项原文时，content 路会匹配失败甚至落到错选项，
     而 letter 路拿到的字母不受影响；
  5. 判断题/填空题**完全不受这个开关影响**；
  6. 5 个选项时编号正确（不会只认到 D）；
  7. 模型不听话、仍回内容 → 退回原路，不崩、不误判；
  8. 取值异常（_conf 为空/写错）一律退回旧行为，绝不抛；
  9. ANEVOL 新增的 model / using_backup 日志**不改变返回的答案**。
"""
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import api.answer as A  # noqa: E402
from api.answer import AI, TikuAnevol, TikuChain  # noqa: E402

OPTIONS = "A. 孕育发展\nB. 成熟发展\nC. 深入发展\nD. 探索发展"
OPTIONS5 = "A. 孕育发展\nB. 成熟发展\nC. 深入发展\nD. 探索发展\nE. 跨越发展"

BASE_CONF = {
    "provider": "AI",
    "submit": "true",
    "cover_rate": "0.8",
    "true_list": "正确,对,√,是",
    "false_list": "错误,错,×,否,不对,不正确",
    "endpoint": "https://api.deepseek.com/v1",
    "key": "sk-test-key",
    "model": "deepseek-flash",
    "http_proxy": "",
    "min_interval_seconds": "0",
}


# ------------------------------------------------- 框架侧匹配逻辑复刻（同 base.py:820-828）
def clean_res(res):
    if isinstance(res, str):
        res = [res]
    return [re.sub(r"^[A-Za-z]|[.,!?;:，。！？；：]", "", c).strip() for c in res]


def is_subsequence(a, o):
    it = iter(o)
    return all(c in it for c in a)


def resolve_single(options_str, res):
    """复刻 base.py study_work：题库答案 → 提交字母。空串=匹配不到，只能随机。"""
    from api.answer_check import cut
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


# ---------------------------------------------------------------- 假框架件
class NoCache:
    def __init__(self, *a, **kw):
        pass

    def get_cache(self, q):
        return None

    def add_cache(self, q, a):
        pass


class _Msg:
    def __init__(self, c):
        self.content = c


class _Choice:
    def __init__(self, c):
        self.message = _Msg(c)


class StubCompletion:
    def __init__(self, content):
        self.choices = [_Choice(content)]


def build(style=None, reply=None, conf_extra=None):
    """建一条只有 AI 的题库链，并把 _chat 换成假的（记录收到的 prompt）。"""
    A.CacheDAO = NoCache
    chain = TikuChain()
    cfg = dict(BASE_CONF)
    if style is not None:
        cfg["ai_answer_style"] = style
    cfg.update(conf_extra or {})
    chain.config_set(cfg)
    chain.init_tiku()
    ai = chain.providers[0]
    seen = {}

    def fake_chat(model=None, messages=None, **kw):
        seen["messages"] = messages
        return StubCompletion(reply)

    ai._chat = fake_chat
    return chain, ai, seen


def prompts(seen):
    msgs = seen.get("messages") or []
    sys_txt = next((m["content"] for m in msgs if m["role"] == "system"), "")
    usr_txt = next((m["content"] for m in msgs if m["role"] == "user"), "")
    return sys_txt, usr_txt


RESULTS = []


def report(name, ok, extra=""):
    RESULTS.append(ok)
    print(" [{}] {}{}".format("PASS" if ok else "FAIL", name, extra))
    return ok


def main():
    print("=" * 100)
    print(" ai_answer_style 自测（离线，假大模型响应）")
    print("=" * 100)

    T = {"title": "我国人工智能产业已从初步发展阶段进入到（）时期。", "options": OPTIONS, "type": "single"}

    # ---- 1) 默认行为必须与改动前一致 ----
    chain, ai, seen = build(style=None, reply='{"Answer": ["深入发展"]}')
    ans = chain.query(dict(T))
    sys_txt, usr_txt = prompts(seen)
    ok = (ai._letter_mode() is False
          and "A. " not in usr_txt and "孕育发展" in usr_txt
          and "正确的选项内容" in sys_txt
          and ans == "深入发展")
    report("默认(content)：不写配置时行为与改动前一致（去标号 + 要选项内容）", ok,
           "  选项串={!r} 答案={!r}".format(usr_txt.split("选项：")[-1][:34], ans))

    # ---- 2) 显式 content ----
    chain, ai, seen = build(style="content", reply='{"Answer": ["深入发展"]}')
    chain.query(dict(T))
    _, usr_txt = prompts(seen)
    report("content 显式写出：同样是去标号的老路", "A. " not in usr_txt and "孕育发展" in usr_txt,
           "  选项串={!r}".format(usr_txt.split("选项：")[-1][:34]))

    # ---- 3) letter：选项带标号 + 话术改成只要字母 ----
    chain, ai, seen = build(style="letter", reply='{"Answer": ["C"]}')
    chain.query(dict(T))
    sys_txt, usr_txt = prompts(seen)
    opts_in_prompt = usr_txt.split("选项：")[-1]
    ok = (ai._letter_mode() is True
          and "A. 孕育发展" in opts_in_prompt and "D. 探索发展" in opts_in_prompt
          and "只填写正确选项前面的那个大写字母" in sys_txt)
    report("letter：选项**带标号**发出，且话术要求只回字母", ok,
           "  选项串={!r}".format(opts_in_prompt[:40]))

    # ---- 4) letter：字母按我们发出去的那个列表映射回选项原文 ----
    chain, ai, seen = build(style="letter", reply='{"Answer": ["C"]}')
    ans = chain.query(dict(T))
    report("letter：回 'C' → 映射成选项原文 '深入发展'（交给框架提交的是内容）",
           ans == "深入发展", "  答案={!r}".format(ans))

    # ---- 5) ★核心对照：模型改写选项原文时两条路的差别 ----
    #   模型把"深入发展"写成了"深度发展"（换个字，很常见的改写）
    PARAPHRASE = '{"Answer": ["深度发展"]}'
    ch_a, ai_a, _ = build(style="content", reply=PARAPHRASE)
    ans_a = ch_a.query(dict(T))
    got_a = resolve_single(OPTIONS, ans_a)
    # letter 路：模型只回字母，压根不存在"改写选项原文"这件事
    ch_b, ai_b, _ = build(style="letter", reply='{"Answer": ["C"]}')
    ans_b = ch_b.query(dict(T))
    got_b = resolve_single(OPTIONS, ans_b)
    # letter 路如果模型不听话、还回改写过的内容 → 退回原路，结果与 content 一致（不更差）
    ch_c, ai_c, _ = build(style="letter", reply=PARAPHRASE)
    ans_c = ch_c.query(dict(T))
    got_c = resolve_single(OPTIONS, ans_c)
    report("★content：模型把'深入发展'改写成'深度发展' → 子序列匹配失败，交不出答案",
           got_a == "" and ans_a == "深度发展",
           "  匹配结果={!r}（空=会被上层当搜不到，随机作答）".format(got_a))
    report("★letter：同样这道题走字母路 → 稳定落到 C 深入发展",
           ans_b == "深入发展" and got_b == "C",
           "  答案={!r} 匹配结果={!r}".format(ans_b, got_b))
    report("letter 的兜底：模型不听话仍回改写过的内容时，退化成 content 的行为、**不更差**",
           got_c == got_a, "  兜底匹配结果={!r}".format(got_c))

    # ---- 6) 多选 ----
    ch, ai, seen = build(style="letter", reply='{"Answer": ["A", "C"]}')
    ans = ch.query({"title": "多选题", "options": OPTIONS, "type": "multiple"})
    report("letter 多选：'A','C' → '孕育发展\\n深入发展'",
           ans == "孕育发展\n深入发展", "  答案={!r}".format(ans))

    # ---- 7) 五个选项（编号要到 E） ----
    ch, ai, seen = build(style="letter", reply='{"Answer": ["E"]}')
    ans = ch.query({"title": "五选项", "options": OPTIONS5, "type": "single"})
    _, usr_txt = prompts(seen)
    ok = ("E. 跨越发展" in usr_txt and ans == "跨越发展")
    report("letter：5 个选项编号正确（认到 E，不只到 D）", ok, "  答案={!r}".format(ans))

    # ---- 8) 判断题不受影响 ----
    ch, ai, seen = build(style="letter", reply='{"Answer": ["正确"]}')
    ans = ch.query({"title": "判断题", "options": "A. 正确\nB. 错误", "type": "judgement"})
    sys_txt, usr_txt = prompts(seen)
    ok = ("只能回答正确或者错误" in sys_txt and "只填写" not in sys_txt and ans == "正确")
    report("letter 不影响判断题：话术与选项都保持原样", ok, "  答案={!r}".format(ans))

    # ---- 9) 填空题不受影响 ----
    ch, ai, seen = build(style="letter", reply='{"Answer": ["光合作用"]}')
    ans = ch.query({"title": "填空", "options": "", "type": "completion"})
    sys_txt, _ = prompts(seen)
    ok = ("填空题" in sys_txt and ans == "光合作用")
    report("letter 不影响填空题", ok, "  答案={!r}".format(ans))

    # ---- 10) 只有 1 个选项时不开字母模式（没得选，别乱套） ----
    ch, ai, seen = build(style="letter", reply='{"Answer": ["甲"]}')
    ch.query({"title": "单选项", "options": "A. 甲", "type": "single"})
    _, usr_txt = prompts(seen)
    report("letter：只有一个选项时不启用（退回原路）", "A. " not in usr_txt,
           "  选项串={!r}".format(usr_txt.split("选项：")[-1][:20]))

    # ---- 11) 模型输出带 markdown json 包裹 ----
    ch, ai, seen = build(style="letter", reply='```json\n{"Answer": ["B"]}\n```')
    ans = ch.query(dict(T))
    report("letter：输出被 ```json 包住也能解析", ans == "成熟发展", "  答案={!r}".format(ans))

    # ---- 12) 模型把 Answer 写成字符串而非列表 ----
    ch, ai, seen = build(style="letter", reply='{"Answer": "C"}')
    ans = ch.query(dict(T))
    report("letter：Answer 写成字符串（非列表）不会被拆成单字", ans == "深入发展", "  答案={!r}".format(ans))

    # ---- 13) 配置取值异常 → 一律退回旧行为，绝不抛 ----
    ok = True
    detail = []
    for bad in ("", "LETTER ", "letter", "字母", None):
        try:
            ch, ai, seen = build(style=bad, reply='{"Answer": ["深入发展"]}')
            v = ai._letter_mode()
            want = (str(bad).strip().lower() == "letter")
            ok = ok and (v == want)
            detail.append("{!r}->{}".format(bad, v))
        except Exception as e:  # noqa: BLE001
            ok = False
            detail.append("{!r} 抛异常 {}: {}".format(bad, type(e).__name__, e))
    report("配置取值异常/大小写/空值：正确判定且从不抛异常", ok, "  " + "  ".join(detail))

    # _conf 整个没有的情况
    class Bare(AI):
        pass

    try:
        obj = Bare.__new__(Bare)
        v = obj._letter_mode()
        report("实例上还没有 _conf（单测直接 new）：_letter_mode() 返回 False 不抛", v is False, "  值={!r}".format(v))
    except Exception as e:  # noqa: BLE001
        report("实例上还没有 _conf（单测直接 new）：_letter_mode() 返回 False 不抛", False,
               "  抛了 {}: {}".format(type(e).__name__, e))

    # ---- 14) ANEVOL：新增 model / using_backup 日志不改变答案 ----
    logs = []

    class CapLogger:
        def __getattr__(self, name):
            def _f(msg, *a, **kw):
                logs.append((name, str(msg)))
            return _f

    real_logger = A.logger
    A.logger = CapLogger()
    try:
        t = TikuAnevol()
        t.config_set({"url": "https://tiku.anevol.cn/api/search", "tokens": "T",
                      "submit": "true", "cover_rate": "0.8",
                      "anevol_min_interval": "0", "true_list": "正确,对", "false_list": "错误,错"})
        t.init_tiku()

        class Resp:
            status_code = 200
            text = ""

            def __init__(self):
                self._b = {"code": 1, "answer": "B", "model": "deepseek-chat", "using_backup": True}

            def json(self):
                return self._b

        A.requests.post = lambda *a, **kw: Resp()
        ans = t._ask("题目", "A. 甲\nB. 乙", "single")
        hit = any("备用模型" in m and "deepseek-chat" in m for _n, m in logs)
        report("ANEVOL：把实际模型/备用模型记进日志，且答案原样返回 'B'",
               ans == "B" and hit, "  答案={!r} 见到模型日志={}".format(ans, hit))
    except Exception as e:  # noqa: BLE001
        report("ANEVOL：把实际模型/备用模型记进日志，且答案原样返回 'B'", False,
               "  抛了 {}: {}".format(type(e).__name__, e))
    finally:
        A.logger = real_logger

    print("-" * 100)
    bad = RESULTS.count(False)
    print(" 结果：{} 项通过 / {} 项失败（共 {} 项）".format(len(RESULTS) - bad, bad, len(RESULTS)))
    print("=" * 100)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
