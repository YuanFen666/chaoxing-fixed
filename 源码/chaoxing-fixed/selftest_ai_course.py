# -*- coding: utf-8 -*-
"""
课程语境自测（离线，假大模型响应）
==================================
【为什么加】
同一道题放在不同课程里，正确答案经常不同（"形神合一"在中医养生学是考点，在马原里
根本不是概念）。实测（《中医养生学》真卷 84 题，4 模型共识金标）：只在题面开头加一行
「课程：中医养生学」，严格计分 78/84 = 92.9% → 81/84 = 96.4%，**没有一题变差**；
换成错误课程名（高等数学）只有 79/84 = 94.0%，说明不是"多打一行字"的心理作用。

本自测验证的是**机制**（准确率证据见 .workbuddy/tmp/bench2/exam2.result.txt）：
  1. q_info 带 course 时，user 消息以「课程：xxx」开头，再是「题目：…」；
  2. 不带 course 时，prompt 与旧版逐字一致（向后兼容）；
  3. 单选/多选/判断/填空四条分支都带；
  4. 多选「逐项判断」那条路，每一次调用的题面都带；
  5. 课程名两端空白会被去掉；course 是 None/空白 → 当没有；
  6. ExamQuestion.to_qinfo(course=...) 会写进 course 字段，不传则不写；
  7. 课程名里的换行不会破坏「题目：」这一行的起头（净化掉）。
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import api.answer as A  # noqa: E402
from api.answer import TikuChain  # noqa: E402
import api.exam_take as ET  # noqa: E402

OPTIONS = "A. 调节饮食\nB. 调节作息\nC. 调摄情志\nD. 防病治病"
COURSE = "中医养生学"
CHAP = "7.4 共振现象"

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
    "ai_answer_style": "letter",
    "thinking": "disabled",
    "self_consistency": "1",
    "multi_choice_mode": "all",
}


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


def build(reply='{"Answer": ["A"]}', conf_extra=None, keep=()):
    A.CacheDAO = NoCache
    chain = TikuChain()
    cfg = dict(BASE_CONF)
    cfg.update(conf_extra or {})
    chain.config_set(cfg)
    chain.init_tiku()
    ai = chain.providers[0]
    seen = {"all": []}

    def fake_chat(model=None, messages=None, **kw):
        seen["all"].append(messages)
        seen["messages"] = messages
        return StubCompletion(reply)

    for name in keep:
        pass
    ai._chat = fake_chat
    return chain, ai, seen


def users(seen):
    return [next((m["content"] for m in msgs if m["role"] == "user"), "")
            for msgs in seen.get("all") or []]


RESULTS = []


def report(name, ok, extra=""):
    RESULTS.append(ok)
    print(" [{}] {}{}".format("PASS" if ok else "FAIL", name, extra))


def main():
    print("=" * 96)
    print(" 课程语境自测（离线，假大模型响应）")
    print("=" * 96)

    # 1. 单选题带课程名
    chain, ai, seen = build()
    chain.query({"title": "«兰室秘藏»中提出护理脾胃要（）。", "options": OPTIONS,
                 "type": "single", "course": COURSE})
    u = users(seen)[0]
    report("单选：题面以「课程：xxx」开头",
           u.startswith("课程：{}\n题目：".format(COURSE)), repr(u[:34]))

    # 2. 不带课程名 → 与旧版一致
    chain, ai, seen = build()
    chain.query({"title": "题干", "options": OPTIONS, "type": "single"})
    u = users(seen)[0]
    report("单选：没课程名时不加前缀", u.startswith("题目：") and "课程：" not in u, repr(u[:24]))

    # 3. 判断题
    chain, ai, seen = build(reply='{"Answer": ["正确"]}')
    chain.query({"title": "形神合一是中医养生学的核心。", "options": "A. 正确\nB. 错误",
                 "type": "judgement", "course": COURSE})
    u = users(seen)[0]
    report("判断：也带课程名", u.startswith("课程：{}\n题目：".format(COURSE)), repr(u[:30]))

    # 4. 多选题（一次性问法）
    chain, ai, seen = build(reply='{"Answer": ["A", "C"]}')
    chain.query({"title": "以下属于灸法功效的是（）。", "options": OPTIONS,
                 "type": "multiple", "course": COURSE})
    u = users(seen)[0]
    report("多选：带课程名", u.startswith("课程：{}\n题目：".format(COURSE)), repr(u[:30]))

    # 5. 多选逐项判断：每一次调用都带
    chain, ai, seen = build(reply='{"Answer": ["对"]}', conf_extra={"multi_choice_mode": "per_option"})
    chain.query({"title": "以下属于灸法功效的是（）。", "options": OPTIONS,
                 "type": "multiple", "course": COURSE})
    us = users(seen)
    ok = len(us) >= 2 and all(x.startswith("课程：{}\n题目：".format(COURSE)) for x in us)
    report("多选逐项：{} 次调用全带课程名".format(len(us)), ok,
           "" if ok else repr(us[:1]))

    # 6. 填空题
    chain, ai, seen = build(reply='{"Answer": ["气血"]}')
    chain.query({"title": "中医认为人体的基本物质是____。", "options": "", "type": "completion",
                 "course": COURSE})
    u = users(seen)[0]
    report("填空：也带课程名", u.startswith("课程：{}\n题目：".format(COURSE)), repr(u[:28]))

    # 7. 空白 / None / 缺键 一律不加
    for val, tag in (("   ", "空白"), (None, "None"), ("", "空串")):
        chain, ai, seen = build()
        chain.query({"title": "题干", "options": OPTIONS, "type": "single", "course": val})
        u = users(seen)[0]
        report("课程名{}：不加前缀".format(tag), u.startswith("题目：") and "课程：" not in u)

    # 8. 课程名首尾空白被去掉
    chain, ai, seen = build()
    chain.query({"title": "题干", "options": OPTIONS, "type": "single", "course": "  " + COURSE + "  "})
    u = users(seen)[0]
    report("课程名首尾空白被去掉", u.startswith("课程：{}\n".format(COURSE)), repr(u[:16]))

    # 9. 课程名里带换行也不会把「题目：」那行顶掉
    chain, ai, seen = build()
    chain.query({"title": "题干", "options": OPTIONS, "type": "single",
                 "course": "中医养生学\n第二行"})
    u = users(seen)[0]
    report("课程名里的换行被净化", "\n题目：" in u, repr(u[:30]))

    # 10. ExamQuestion.to_qinfo 的 course 透传
    class Q:
        type = ET.QT_SINGLE
        title = "题干"
        options = []

        def options_text(self):
            return OPTIONS

        def to_qinfo(self, course=""):
            return ET.ExamQuestion.to_qinfo(self, course)

    info = ET.ExamQuestion.to_qinfo(Q(), "中医养生学")
    report("to_qinfo 写入 course", info.get("course") == "中医养生学", repr(info))
    info2 = ET.ExamQuestion.to_qinfo(Q())
    report("to_qinfo 不传 course 时不写该键", "course" not in info2, repr(info2))

    # 11. ExamTaker.ask 真的把课程名传下去
    class FakeTiku:
        def __init__(self):
            self.got = None

        def query(self, q_info):
            self.got = q_info
            return "答案"

    class Taker(ET.ExamTaker):
        tiku = FakeTiku()
        course = {"title": "中医养生学"}

    taker = object.__new__(Taker)
    taker.tiku = Taker.tiku
    taker.course = Taker.course

    got = ET.ExamTaker.ask(taker, Q())
    report("ExamTaker.ask 把课程名传给题库",
           got == "答案" and (taker.tiku.got or {}).get("course") == "中医养生学",
           repr(taker.tiku.got))

    # ---- 章节名（2026-11-11 新增）----
    # 实测：文科物理 74 道真卷题，题面多一行「章节：7.4 共振现象」→ 93.2% vs 90.5%。
    chain, _, seen = build()
    chain.query({"title": "题干", "options": OPTIONS, "type": "single",
                 "course": COURSE, "chapter": CHAP})
    u = users(seen)[0]
    report("章节：课程名和章节名两行都在",
           u.startswith("课程：{}\n章节：{}\n题目：".format(COURSE, CHAP)), repr(u[:44]))

    chain, _, seen = build()
    chain.query({"title": "题干", "options": OPTIONS, "type": "single", "chapter": CHAP})
    u = users(seen)[0]
    report("只有章节名时也能单独成行", u.startswith("章节：{}\n题目：".format(CHAP)), repr(u[:34]))
    report("只有章节名时不出现空的「课程：」行", "课程：" not in u, repr(u[:20]))

    for val in (None, "", "   "):
        chain, _, seen = build()
        chain.query({"title": "题干", "options": OPTIONS, "type": "single",
                     "course": COURSE, "chapter": val})
        u = users(seen)[0]
        report("章节名是 {!r} 时不加这一行".format(val),
               u.startswith("课程：{}\n题目：".format(COURSE)) and "章节：" not in u, repr(u[:30]))

    chain, _, seen = build()
    chain.query({"title": "题干", "options": OPTIONS, "type": "single", "chapter": "  " + CHAP + "  "})
    u = users(seen)[0]
    report("章节名首尾空白被去掉", u.startswith("章节：{}\n".format(CHAP)), repr(u[:24]))

    chain, _, seen = build(reply='{"Answer": ["对"]}', conf_extra={"multi_choice_mode": "per_option"})
    chain.query({"title": "题干", "options": OPTIONS, "type": "multiple", "chapter": CHAP})
    us = users(seen)
    report("多选逐项：{} 次调用都带章节名".format(len(us)),
           len(us) >= 2 and all("章节：{}\n".format(CHAP) in x for x in us), repr(us[0][:26] if us else ""))

    passed = sum(1 for r in RESULTS if r)
    print("-" * 96)
    print(" {}/{} 通过".format(passed, len(RESULTS)))
    return 0 if passed == len(RESULTS) else 1


if __name__ == "__main__":
    sys.exit(main())
