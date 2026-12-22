# -*- coding: utf-8 -*-
"""
「刷完复核进度」自测（离线，全程不发一个真实请求）
==================================================
背景：2026-10-13 发现有一门课刷完当天服务器逐个回了 isPassed:true，第二天记录却
全变成 0%（分项 video/quiz/exam 全是 0、任务点重回未完成）。所以刷完必须自己
复核一次进度，被清空 / 不升反降就当场报警。

验证：
  1. _progress_recheck 的判定：取不到(skip) / 0%(warn) / 不升反降(warn) /
     没有变化(note) / 有涨(ok) / 已满(ok) / before 取不到(ok)；
  2. warn 的文案能指出"被清空"和前后百分比；
  3. _report_progress_recheck：warn 打醒目框并带建议与日志提示、note 打提示框、
     skip 不打框；
  4. process_course 的接线顺序：先读 before -> 跑 JobProcessor -> 刷完再复核一次；
  5. 复核自己出问题时，绝不影响刷课主流程（process_course 照常返回）。
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import main as main_mod
from main import _progress_recheck, _report_progress_recheck


def report(name, ok, extra=""):
    print(" [{}] {}{}".format("PASS" if ok else "FAIL", name, extra))
    return ok


COURSE = {"title": "智慧海洋", "courseId": "266218728", "clazzId": "152328978", "cpi": "1"}
POINTS = {"points": [{"id": "1", "name": "1.1 测试章节"}]}


class FakeChaoxing:
    def __init__(self):
        self.points_called = 0

    def get_course_point(self, course_id, clazz_id, cpi):
        self.points_called += 1
        return POINTS


class FakeJobProcessor:
    """记录自己有没有被 run 过。"""

    instances = []

    def __init__(self, chaoxing, course, tasks, config):
        self.course = course
        self.tasks = tasks
        FakeJobProcessor.instances.append(self)

    def run(self):
        self.ran = True
        EVENTS.append("jobprocessor.run")


EVENTS = []


def main():
    results = []
    print("=" * 90)
    print(" 刷完复核进度 自测")
    print("=" * 90)

    # ---- 1) 判定表 ----
    CASES = [
        ("取不到（error）", {}, {"error": "拿不到 enc"}, "skip"),
        ("取不到（percent 空）", {}, {"percent": None, "score": None}, "skip"),
        ("after 不是字典", {}, None, "skip"),
        ("刷完还是 0%", {"percent": 0}, {"percent": 0, "score": 0.0}, "warn"),
        ("刷完 0%（before 取不到）", {}, {"percent": 0, "score": 0.0}, "warn"),
        ("不升反降", {"percent": 80}, {"percent": 30, "score": 1.0}, "warn"),
        ("没有变化", {"percent": 50}, {"percent": 50, "score": 2.0}, "note"),
        ("有涨", {"percent": 50}, {"percent": 88, "score": 3.0}, "ok"),
        ("已经满了保持满", {"percent": 100}, {"percent": 100, "score": 9.0}, "ok"),
        ("before 取不到、after 正常", {}, {"percent": 77, "score": 1.0}, "ok"),
        ("before 报错、after 正常", {"error": "x"}, {"percent": 12, "score": 0.0}, "ok"),
    ]
    for name, before, after, want in CASES:
        got, msg = _progress_recheck(before, after)
        ok = got == want
        results.append(report("判定 {} -> {}".format(name, want), ok,
                              "  -> {} {!r}".format(got, msg)))

    # ---- 2) warn 文案 ----
    _, msg = _progress_recheck({"percent": 60}, {"percent": 0, "score": 0.0})
    results.append(report("warn 文案里带 0%", "0%" in msg, "  -> {!r}".format(msg)))

    _, msg = _progress_recheck({"percent": 80}, {"percent": 30, "score": 1.0})
    results.append(report("不升反降文案里带前后两个百分比",
                          "80%" in msg and "30%" in msg, "  -> {!r}".format(msg)))

    # ---- 3) 打框 / 不打框 ----
    real_print_box = main_mod._print_recheck_box
    real_read = main_mod._read_course_progress
    boxes = []
    try:
        main_mod._print_recheck_box = lambda lines: boxes.append(list(lines))

        main_mod._read_course_progress = lambda course: {"percent": 0, "score": 0.0}
        lvl = _report_progress_recheck(COURSE, {"percent": 90})
        _joined = " ".join(str(x) for x in (boxes[0] if boxes else []))
        ok = (lvl == "warn" and len(boxes) == 1
              and "建议" in _joined and "chaoxing.log" in _joined and "智慧海洋" in _joined)
        results.append(report("warn 时打醒目框（含课程名/建议/日志提示）", ok,
                              "  -> {} 框行数={}".format(lvl, len(boxes[0]) if boxes else 0)))

        boxes = []
        main_mod._read_course_progress = lambda course: {"percent": None, "error": "拿不到 enc"}
        lvl = _report_progress_recheck(COURSE, {"percent": 90})
        results.append(report("取不到进度时跳过、不打框", lvl == "skip" and boxes == [],
                              "  -> {} 框数={}".format(lvl, len(boxes))))

        boxes = []
        main_mod._read_course_progress = lambda course: {"percent": 50, "score": 1.0}
        lvl = _report_progress_recheck(COURSE, {"percent": 50})
        results.append(report("进度没动时给提示框", lvl == "note" and len(boxes) == 1,
                              "  -> {} 框数={}".format(lvl, len(boxes))))

        boxes = []
        main_mod._read_course_progress = lambda course: {"percent": 100, "score": 9.0}
        lvl = _report_progress_recheck(COURSE, {"percent": 90})
        results.append(report("正常上涨时只记日志、不打框", lvl == "ok" and boxes == [],
                              "  -> {} 框数={}".format(lvl, len(boxes))))
    finally:
        main_mod._print_recheck_box = real_print_box
        main_mod._read_course_progress = real_read

    # ---- 4) process_course 接线顺序 ----
    real_read = main_mod._read_course_progress
    real_jp = main_mod.JobProcessor
    real_recheck = main_mod._report_progress_recheck
    seen = {}
    try:
        EVENTS.clear()
        FakeJobProcessor.instances = []

        def _fake_read(course):
            EVENTS.append("read")
            return {"percent": 10, "score": 0.0}

        def _fake_recheck(course, before):
            EVENTS.append("recheck")
            seen["before"] = before
            seen["course"] = course
            return "ok"

        main_mod._read_course_progress = _fake_read
        main_mod.JobProcessor = FakeJobProcessor
        main_mod._report_progress_recheck = _fake_recheck

        cx = FakeChaoxing()
        main_mod.process_course(cx, dict(COURSE), {})
    finally:
        main_mod._read_course_progress = real_read
        main_mod.JobProcessor = real_jp
        main_mod._report_progress_recheck = real_recheck

    ok = EVENTS == ["read", "jobprocessor.run", "recheck"]
    results.append(report("顺序：先读 before -> 刷课 -> 再复核", ok, "  -> {}".format(EVENTS)))

    ok = seen.get("before") == {"percent": 10, "score": 0.0}
    results.append(report("复核拿到的是「刷之前」那份进度", ok, "  -> {}".format(seen.get("before"))))

    ok = (seen.get("course") or {}).get("courseId") == "266218728"
    results.append(report("复核的是同一门课", ok))

    ok = len(FakeJobProcessor.instances) == 1 and getattr(FakeJobProcessor.instances[0], "ran", False)
    results.append(report("章节任务确实被跑了（JobProcessor.run）", ok,
                          "  -> {} 个实例".format(len(FakeJobProcessor.instances))))

    ok = cx.points_called == 1
    results.append(report("章节列表只取了一次", ok, "  -> {}".format(cx.points_called)))

    # ---- 5) 复核自己炸了也不能影响刷课 ----
    try:
        EVENTS.clear()

        def _boom_recheck(course, before):
            raise RuntimeError("模拟复核炸了")

        main_mod._read_course_progress = lambda course: {"percent": 10, "score": 0.0}
        main_mod.JobProcessor = FakeJobProcessor
        main_mod._report_progress_recheck = _boom_recheck
        main_mod.process_course(FakeChaoxing(), dict(COURSE), {})
        ok, extra = True, ""
    except BaseException as e:  # noqa: BLE001
        ok, extra = False, "  -> 异常漏出来了: {}: {}".format(type(e).__name__, e)
    finally:
        main_mod._read_course_progress = real_read
        main_mod.JobProcessor = real_jp
        main_mod._report_progress_recheck = real_recheck

    results.append(report("复核异常被吞掉，不影响刷课主流程", ok, extra))

    print("-" * 90)
    print(" 结果: {} passed, {} failed".format(sum(results), len(results) - sum(results)))
    print("=" * 90)
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main())