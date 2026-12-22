# -*- coding: utf-8 -*-
"""
「所有账号进度总览」自测（离线，全程不发一个真实请求）
======================================================
验证：
  1. _display_width 的宽度计算（中文算 2 格）；
  2. 遍历所有账号：每个账号都登录一次，账号之间互不影响；
  3. 某个账号登录失败 / 抛异常时，后面的账号照常跑完（不中断）；
  4. 已完成 / 进行中 / 取不到 三种进度的计数正确；
  5. 全程不调用 input()（无人值守）；
  6. cookies.txt 跑完被还原成原样（"只读"承诺）；
  7. 会另存一份 UTF-8 文本，路径里带时间戳。
"""
import io
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import api.base as api_base
import api.progress as api_progress
import main as main_mod
from main import _display_width, show_all_accounts_status


def report(name, ok, extra=""):
    print(" [{}] {}{}".format("PASS" if ok else "FAIL", name, extra))
    return ok


class _Out(io.StringIO):
    """StringIO 没有 reconfigure —— 正是我们要的：函数里的兜底必须扛住。"""
    pass


COURSES = {
    "13800000000": [{"title": "人工智能与科学之美", "courseId": "266218554"},
                    {"title": "教育心理学", "courseId": "111"}],
    "13900000000": [{"title": "信号与系统", "courseId": "222"}],
    "13700000000": [{"title": "体育保健学", "courseId": "333"}],
}

PROGRESS = {
    "266218554": {"percent": 100, "score": 92.03},
    "111": {"percent": 63, "score": 71.5},
    "222": {"percent": 100, "score": 88.0},
    "333": {"percent": None, "score": None, "error": "拿不到 enc"},
}


class FakeChaoxing:
    """按账号返回课程列表；13900000000 模拟「登录失败」。"""

    logins = []

    def __init__(self, account=None, tiku=None, **kwargs):
        self.username = account.username

    def login(self, login_with_cookies=False):
        FakeChaoxing.logins.append(self.username)
        if self.username == "13900000000":
            return {"status": False, "msg": "密码错误(测试)"}
        return {"status": True, "msg": "登录成功"}

    def get_course_list(self):
        return COURSES.get(self.username, [])


class FakeAccount:
    def __init__(self, u, p):
        self.username = u
        self.password = p


class FakeSessionManager:
    def __init__(self):
        self.calls = 0

    def get_session(self):
        self.calls += 1
        return object()


def main():
    results = []
    print("=" * 90)
    print(" 所有账号进度总览 自测")
    print("=" * 90)

    # ---- 1) 宽度 ----
    got = (_display_width("中文"), _display_width("ab"), _display_width("a中"), _display_width(""))
    ok = got == (4, 2, 3, 0)
    results.append(report("_display_width：中文算 2 格、空串算 0", ok, "  -> {}".format(got)))

    # ---- 2~7) 整体流程 ----
    real_cwd = os.getcwd()
    real_stdout = sys.stdout
    real_input = __builtins__["input"] if isinstance(__builtins__, dict) else __builtins__.input
    tmp = tempfile.mkdtemp(prefix="cxst_")
    out = _Out()
    try:
        os.chdir(tmp)
        with open("cookies.txt", "w", encoding="utf-8") as f:
            f.write("UID=OLD;fid=1")

        sys.stdout = out

        def _no_input(*_a, **_k):
            raise AssertionError("总览模式下不该调用 input()")

        if isinstance(__builtins__, dict):
            __builtins__["input"] = _no_input
        else:
            __builtins__.input = _no_input

        FakeChaoxing.logins = []
        fake_sm = FakeSessionManager()
        api_base.SessionManager = fake_sm
        api_progress.get_course_progress = lambda session, course: dict(
            PROGRESS.get(course.get("courseId"), {"percent": None, "score": None, "error": "没有数据"}))
        main_mod.Chaoxing = FakeChaoxing
        main_mod.Account = FakeAccount

        cfg = {"accounts": [("13800000000", "pw1"), ("13900000000", "pw2"), ("13700000000", "pw3")]}
        rc = show_all_accounts_status(cfg, {})
    finally:
        if isinstance(__builtins__, dict):
            __builtins__["input"] = real_input
        else:
            __builtins__.input = real_input
        sys.stdout = real_stdout
        text = out.getvalue()
        cookies_after = ""
        try:
            with open(os.path.join(tmp, "cookies.txt"), "r", encoding="utf-8") as f:
                cookies_after = f.read()
        except Exception:
            cookies_after = "<读不到>"
        saved = [n for n in os.listdir(tmp) if n.startswith("进度总览_") and n.endswith(".txt")]
        saved_text = ""
        if saved:
            with open(os.path.join(tmp, saved[0]), "r", encoding="utf-8") as f:
                saved_text = f.read()
        os.chdir(real_cwd)

    ok = rc == 0
    results.append(report("返回码 0", ok, "  -> {}".format(rc)))

    ok = FakeChaoxing.logins == ["13800000000", "13900000000", "13700000000"]
    results.append(report("三个账号各登录一次、顺序正确", ok, "  -> {}".format(FakeChaoxing.logins)))

    ok = all(t in text for t in ("账号 [1/3]", "账号 [2/3]", "账号 [3/3]"))
    results.append(report("三个账号都出现在输出里", ok))

    # 账号 3（13700000000）那门课的进度故意取不到（PROGRESS["333"] 是 error），
    # 所以这里应当看到「共 1 门课：已完成 0，进行中 0，未取到 1」——
    # 重点是账号 3 的这段汇总出现了，说明账号 2 登录失败没把整个流程打断。
    ok = ("登录失败" in text and "共 1 门课：已完成 0，进行中 0，未取到 1" in text)
    results.append(report("账号 2 登录失败后，账号 3 仍跑完（不中断）", ok))

    ok = ("共 2 门课：已完成 1，进行中 1" in text)
    results.append(report("已完成 / 进行中 计数正确", ok,
                          "  含 '共 2 门课：已完成 1，进行中 1' = {}".format(
                              "共 2 门课：已完成 1，进行中 1" in text)))

    ok = ("未取到 1" in text and "拿不到 enc" in text)
    results.append(report("取不到进度的那门被标出来（不计入已完成/进行中）", ok))

    ok = ("汇总（按账号）" in text and "已完成 1 / 2 门" in text)
    results.append(report("末尾有按账号的汇总", ok))

    ok = cookies_after == "UID=OLD;fid=1"
    results.append(report("cookies.txt 跑完被还原成原样", ok, "  -> {!r}".format(cookies_after)))

    ok = len(saved) == 1 and "全账号课程完成情况总览" in saved_text and "汇总（按账号）" in saved_text
    results.append(report("另存了一份带时间戳的 UTF-8 文本", ok, "  -> {}".format(saved)))

    print("-" * 90)
    print(" 结果: {} passed, {} failed".format(sum(results), len(results) - sum(results)))
    print("=" * 90)
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main())