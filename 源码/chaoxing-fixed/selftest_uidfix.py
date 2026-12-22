# -*- coding: utf-8 -*-
"""会话失效修复的回归测试：跑 python selftest_uidfix.py"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from types import SimpleNamespace

import api.base as base
import main as app

fails = []


def ck(name, cond, extra=""):
    print(("  [OK] " if cond else "  [FAIL] ") + name + ("" if cond else "  " + str(extra)))
    if not cond:
        fails.append(name)


print("1) is_session_dead 判定")
ck("Cannot get uid", app.is_session_dead(ValueError("Cannot get uid !")))
ck("被踢到登录页", app.is_session_dead(RuntimeError("redirect https://passport2.chaoxing.com/login")))
ck("普通超时不算会话失效", not app.is_session_dead(TimeoutError("read timed out")))
ck("HTTP 500 不算会话失效", not app.is_session_dead(RuntimeError("chapter cards HTTP 500")))

print("2) session_alive 只看 uid")
class FakeCookies(dict):
    pass


class FakeSession:
    def __init__(self, cookies):
        self.cookies = FakeCookies(cookies)


_orig_get = base.SessionManager.get_session
try:
    base.SessionManager.get_session = classmethod(lambda cls: FakeSession({}))
    ch = base.Chaoxing.__new__(base.Chaoxing)
    ck("没有 _uid 时判死", ch.session_alive() is False)
    base.SessionManager.get_session = classmethod(lambda cls: FakeSession({"_uid": "123"}))
    ck("有 _uid 时判活", ch.session_alive() is True)
    base.SessionManager.get_session = classmethod(lambda cls: FakeSession({"UID": "456"}))
    ck("UID 也算", ch.session_alive() is True)

    print("3) 空页面任务：登录页不算完成")
    class Resp:
        def __init__(self, code, url, text):
            self.status_code, self.url, self.text = code, url, text

    base.SessionManager.get_session = classmethod(lambda cls: FakeSession({"_uid": "1"}))
    ch2 = base.Chaoxing.__new__(base.Chaoxing)
    ch2.get = None
    course = {"courseId": "1", "clazzId": "2", "cpi": "3"}
    point = {"id": "9", "title": "测试章节"}

    class Sess(FakeSession):
        def __init__(self, cookies, resp):
            super().__init__(cookies)
            self._resp = resp

        def get(self, **kw):
            return self._resp

    # 会话活着、正常 200 → 成功
    base.SessionManager.get_session = classmethod(
        lambda cls: Sess({"_uid": "1"}, Resp(200, "https://mooc1.chaoxing.com/x", "<html>ok</html>")))
    ck("正常空页面判成功", ch2.study_emptypage(course, point) == base.StudyResult.SUCCESS)
    # 200 但被踢到登录页 → 失败
    base.SessionManager.get_session = classmethod(
        lambda cls: Sess({"_uid": "1"}, Resp(200, "https://passport2.chaoxing.com/login?x=1", "<html>login</html>")))
    ck("跳到登录页判失败", ch2.study_emptypage(course, point) == base.StudyResult.ERROR)
    # 200 但 uid 已消失 → 失败
    base.SessionManager.get_session = classmethod(
        lambda cls: Sess({}, Resp(200, "https://mooc1.chaoxing.com/x", "<html>ok</html>")))
    ck("uid 丢了判失败", ch2.study_emptypage(course, point) == base.StudyResult.ERROR)

    print("4) 任务点读取 500 必须抛异常（不再静默返回空）")
    class Sess500(FakeSession):
        def get(self, **kw):
            return Resp(500, "https://mooc1.chaoxing.com/knowledge/cards", "err")

    base.SessionManager.get_session = classmethod(lambda cls: Sess500({"_uid": "1"}))
    ch2.rate_limiter = SimpleNamespace(limit_rate=lambda **kw: None)
    try:
        ch2.get_job_list(course, point)
        ck("HTTP 500 抛异常", False, "居然没抛")
    except Exception as e:
        ck("HTTP 500 抛异常", "card" in str(e).lower() or "500" in str(e), e)
finally:
    base.SessionManager.get_session = _orig_get

print("\n%d passed, %d failed" % (12 - len(fails) if fails else 12, len(fails)))
sys.exit(1 if fails else 0)
