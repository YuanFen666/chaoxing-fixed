# -*- coding: utf-8 -*-
"""
特殊任务点（live/read/vote）修复回归自测 —— 全程离线，不碰网络
================================================================
覆盖 2026-10-05 修掉的 4 个问题（依据：E:\\system\\Desktop\\网课\\特殊任务点-接口调查结论.md）：

  B1  api/decode.py `_process_read_task` 旧条件是
          `not card["property"]["read"]`
      而实测新版阅读卡（module=insertreadV2）恒为 `property.read = true`
      → 阅读任务被**整张丢弃**（7MB 真实日志里"识别到阅读任务"命中 0 次）。
  B2  同一张卡**没有顶层 jobid**，真实 id 在 `property._jobid`（`read-244422496`），
      旧代码取 `card.get("jobid","")` 拿到空串 → 调接口必被拒。
  B3  live / vote 卡片同样没有 job 对象，旧代码在
      `if card.get("job") is None:` 这一支里只试 read 然后**无条件 continue**
      → 被静默丢弃，连 "Unknown card type" 都不会打。
  B4  阅读/文档接口路径过期：旧代码打 `/ananas/job/*`，当前前端 `finishJob()` 打
      `/mooc-ans/job/*`。现在新路径优先、老路径兜底。

下面用的卡片 JSON 全部是**真实抓下来的原样数据**。
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import api.base as B
import api.decode as D
import main as M


def report(name, ok, extra=""):
    print(" [{}] {}{}".format("PASS" if ok else "FAIL", name, extra))
    return ok


# ---------------- 真实卡片（原样，来自 GET /mooc-ans/knowledge/cards 的 mArg.attachments） ----------------
CARD_READ = {
    "begins": 0, "otherInfo": "nodeId_1223948923-cpi_500668516", "ends": 0,
    "jtoken": "33116810b3300af9de1ec9cf7b88c836",
    "property": {
        "coverurl": "http://p.ananas.chaoxing.com/star3/258_153c/db4e23e1878945f3591b3dab1501a074.jpg?rw=570&rh=800",
        "read": True, "module": "insertreadV2", "mid": "1280833631621720607457229",
        "id": "244422496", "title": "重塑：人工智能与智能生活",
        "_jobid": "read-244422496",
    },
    "mid": "1280833631621720607457229",
    "enc": "58416cce54d8b9e8c6b1ec4529d6cfbc", "type": "read", "aid": 2377065059,
}
CARD_LIVE = {
    "otherInfo": "nodeId_1223948928-cpi_500668516",
    "authEnc": "5cac9e399c5edfefbf369b98ad61a3a6",
    "mid": "16661025440321725124905958", "type": "live", "begins": 0, "ends": 0,
    "property": {
        "module": "insertlive", "mid": "16661025440321725124905958",
        "title": "24秋开学第一课：周彦", "userId": "270910318",
        "liveId": 4000267481978555, "liveStatus": "未开始",
        "_jobid": "live-4000267481978555",
    },
    "enc": "1c7d4219c6666550a08d9c4776ea42f6", "aid": 2377065065,
}
CARD_VOTE = {
    "begins": 0, "otherInfo": "nodeId_1223948926-cpi_500668516", "ends": 0,
    "jtoken": "42356a220b0f802a5232b84818ac7c07",
    "property": {
        "module": "insertvote", "description": "07-11 18:33",
        "mid": "2318084337331720694035343", "id": "1000097856513",
        "title": "调查问卷", "_jobid": "1720694035421937",
    },
    "mid": "2318084337331720694035343",
    "enc": "fe516b3a8f6d82cf7576694478218fe5", "type": "vote", "aid": 2377065063,
}
# 一个正常视频卡（有顶层 jobid / job 对象），用来确保新逻辑没把老路径搞坏
CARD_VIDEO = {
    "jobid": "video-123", "mid": "midvideo", "type": "video",
    "objectId": "obj1", "aid": 1, "job": {"id": "j1"},
    "otherInfo": "nodeId_999-cpi_1",
    "property": {"name": "某某视频", "rt": "1", "objectid": "obj1"},
    "playTime": 0, "attDuration": "600", "attDurationEnc": "x",
    "videoFaceCaptureEnc": "",
}


def main():
    res = []
    print("=" * 96)
    print(" 特殊任务点（live / read / vote）修复回归")
    print("=" * 96)

    # ---------------- B1 + B2：阅读卡必须被解析出来，且拿到真实的 jobid ----------------
    job = D._process_read_task(CARD_READ)
    res.append(report("B1 阅读卡（property.read=true）不再被丢弃", job is not None))
    if job:
        res.append(report("B2 阅读任务 jobid 取到 property._jobid", job["jobid"] == "read-244422496",
                          "  实际 {!r}".format(job["jobid"])))
        res.append(report("B2b 阅读任务 jtoken 正确", job["jtoken"] == "33116810b3300af9de1ec9cf7b88c836"))
        res.append(report("B2c 阅读任务带上 microTopicId 字段（前端会带）", "microTopicId" in job))
    # 反向对照：旧条件在这张卡上必然为假 —— 证明 B1 是真 bug 而不是臆想
    old_cond = (CARD_READ.get("type") == "read" and not CARD_READ["property"].get("read", False))
    res.append(report("B1 反向对照：旧条件在本卡上为假（旧代码确实会丢弃它）", old_cond is False))
    res.append(report("非 read 类型不归 _process_read_task 管",
                      D._process_read_task(CARD_LIVE) is None and D._process_read_task(CARD_VOTE) is None))

    # ---------------- B3：live / vote 要能被识别 ----------------
    jl = D._process_other_task(CARD_LIVE)
    jv = D._process_other_task(CARD_VOTE)
    res.append(report("B3 live 卡被识别", jl is not None and jl["type"] == "live"))
    if jl:
        res.append(report("B3a live 拿到 liveStatus（用于解释为什么做不了）",
                          jl.get("liveStatus") == "未开始", "  实际 {!r}".format(jl.get("liveStatus"))))
        res.append(report("B3b live jobid 取到 property._jobid", jl["jobid"] == "live-4000267481978555"))
    res.append(report("B3 vote 卡被识别", jv is not None and jv["type"] == "vote"))
    if jv:
        res.append(report("B3c vote jobid 取到 property._jobid", jv["jobid"] == "1720694035421937"))
    res.append(report("B3d 未知类型仍然返回 None（不瞎认）", D._process_other_task({"type": "xxx"}) is None))
    res.append(report("B3e read 卡不会被 _process_other_task 抢走",
                      D._process_other_task(CARD_READ) is None))

    # ---------------- B3 端到端：一整章的四张卡都不许被静默丢弃 ----------------
    jobs = D._process_attachment_cards([CARD_READ, CARD_LIVE, CARD_VOTE, CARD_VIDEO])
    got_types = sorted(j["type"] for j in jobs)
    res.append(report("端到端：read/live/vote/video 全部被解析出来",
                      got_types == ["live", "read", "video", "vote"], "  实际 {}".format(got_types)))
    # isPassed=True 的仍然要被跳过（老行为不能坏）
    passed = dict(CARD_VOTE, isPassed=True)
    res.append(report("端到端：isPassed=True 的卡仍然被跳过（老行为不变）",
                      [j["type"] for j in D._process_attachment_cards([passed])] == []))

    # ---------------- 路由：main.process_job 认识 live / vote ----------------
    class FakeChaoxing:
        def __init__(self):
            self.called = []
        def study_read(self, *a):
            self.called.append("read"); return B.StudyResult.SUCCESS
        def study_document(self, *a):
            self.called.append("document"); return B.StudyResult.SUCCESS
        def study_work(self, *a):
            self.called.append("workid"); return B.StudyResult.SUCCESS

    course = {"title": "测试课程"}
    fc = FakeChaoxing()
    r_read = M.process_job(fc, course, job, {}, 1.0)
    res.append(report("路由：read 走到 study_read", fc.called == ["read"] and r_read == B.StudyResult.SUCCESS,
                      "  调用 {}".format(fc.called)))
    fc2 = FakeChaoxing()
    r_live = M.process_job(fc2, course, jl, {}, 1.0)
    r_vote = M.process_job(fc2, course, jv, {}, 1.0)
    res.append(report("路由：live/vote 返回 SUCCESS（按'不做'处理，不刷异常、不重试）",
                      r_live == B.StudyResult.SUCCESS and r_vote == B.StudyResult.SUCCESS
                      and fc2.called == [], "  调用 {}".format(fc2.called)))
    fc3 = FakeChaoxing()
    r_unknown = M.process_job(fc3, course, {"type": "zzz"}, {}, 1.0)
    res.append(report("路由：真正未知的类型仍然报 ERROR（没被含糊放过）",
                      r_unknown == B.StudyResult.ERROR))

    # ---------------- B4：接口路径新优先、老兜底 ----------------
    class FakeResp:
        def __init__(self, code=200, payload=None, text=""):
            self.status_code, self._p, self.text = code, payload, text
        def json(self):
            if self._p is None:
                raise ValueError("not json")
            return self._p

    class FakeSession:
        def __init__(self, table):
            self.table, self.calls = table, []
        def get(self, url=None, params=None, **kw):
            self.calls.append((url, dict(params or {})))
            for key, resp in self.table:
                if key in (url or ""):
                    return resp
            return FakeResp(404, None, "404")

    orig_get = B.SessionManager.get_session
    try:
        # 情形1：新路径成功 → 只请求一次，且带 checkMicroTopic=true
        fs = FakeSession([("mooc-ans/job/readv2", FakeResp(200, {"status": True, "msg": "成功"})),
                          ("ananas/job/readv2", FakeResp(200, {"status": True, "msg": "老路径"}))])
        B.SessionManager.get_session = classmethod(lambda cls: fs)
        r = B.Chaoxing.study_read(object(), {"courseId": "c", "clazzId": "z"},
                                  job, {"knowledgeid": "k"})
        res.append(report("B4 阅读：新路径( /mooc-ans/job/readv2 )优先且一发即中",
                          r == B.StudyResult.SUCCESS and len(fs.calls) == 1
                          and "mooc-ans/job/readv2" in fs.calls[0][0], "  调用 {}".format(
                              [c[0].split(".com")[-1] for c in fs.calls])))
        res.append(report("B4a 阅读带上 checkMicroTopic=true（前端就传 true）",
                          fs.calls[0][1].get("checkMicroTopic") == "true"))
        res.append(report("B4b 阅读参数齐全（jobid/knowledgeid/jtoken/courseid/clazzid/microTopicId）",
                          {"jobid", "knowledgeid", "jtoken", "courseid",
                           "clazzid", "checkMicroTopic", "microTopicId"}
                          <= set(fs.calls[0][1]),
                          "  实际 {}".format(sorted(fs.calls[0][1]))))
        res.append(report("B4b2 任务卡带 enc/aid 时会补进参数（前端 finishJob 也会带）",
                          fs.calls[0][1].get("enc") == "58416cce54d8b9e8c6b1ec4529d6cfbc"
                          and fs.calls[0][1].get("aid") == "2377065059",
                          "  实际 enc={!r} aid={!r}".format(fs.calls[0][1].get("enc"),
                                                            fs.calls[0][1].get("aid"))))

        # 情形2：新路径回 status=false → 落到老路径兜底，且最终成功
        fs2 = FakeSession([("mooc-ans/job/readv2", FakeResp(200, {"status": False, "msg": "illegal params"})),
                           ("ananas/job/readv2", FakeResp(200, {"status": True, "msg": "老路径成功"}))])
        B.SessionManager.get_session = classmethod(lambda cls: fs2)
        r2 = B.Chaoxing.study_read(object(), {"courseId": "c", "clazzId": "z"},
                                   job, {"knowledgeid": "k"})
        res.append(report("B4c 新路径失败会兜底到老路径，兜底成功算成功",
                          r2 == B.StudyResult.SUCCESS and len(fs2.calls) == 2,
                          "  调用 {}".format([c[0].split(".com")[-1] for c in fs2.calls])))

        # 情形3：两条都失败 → ERROR（不会假装成功）
        fs3 = FakeSession([("mooc-ans/job/readv2", FakeResp(200, {"status": False, "msg": "illegal params"})),
                           ("ananas/job/readv2", FakeResp(200, {"status": False, "msg": "无效的请求参数"}))])
        B.SessionManager.get_session = classmethod(lambda cls: fs3)
        r3 = B.Chaoxing.study_read(object(), {"courseId": "c", "clazzId": "z"},
                                   job, {"knowledgeid": "k"})
        res.append(report("B4d 两条路径都失败 -> ERROR（绝不假报成功）", r3 == B.StudyResult.ERROR))

        # 文档：同样新优先、老兜底
        fs4 = FakeSession([("mooc-ans/job/document", FakeResp(200, None, "ok")),
                           ("ananas/job/document", FakeResp(200, None, "ok"))])
        B.SessionManager.get_session = classmethod(lambda cls: fs4)
        rd = B.Chaoxing.study_document(object(), {"courseId": "c", "clazzId": "z"},
                                       {"jobid": "doc-1", "jtoken": "t",
                                        "otherinfo": "nodeId_555-cpi_1"})
        res.append(report("B4e 文档：新路径( /mooc-ans/job/document )优先",
                          rd == B.StudyResult.SUCCESS and len(fs4.calls) == 1
                          and "mooc-ans/job/document" in fs4.calls[0][0],
                          "  调用 {}".format([c[0].split(".com")[-1] for c in fs4.calls])))
        res.append(report("B4f 文档 URL 里 knowledgeid 仍是从 otherinfo 里抠出来的 nodeId",
                          "knowledgeid=555" in fs4.calls[0][0]))
    finally:
        B.SessionManager.get_session = orig_get

    print("-" * 96)
    print(" 结果: {} passed, {} failed".format(sum(res), len(res) - sum(res)))
    print("=" * 96)
    return 0 if all(res) else 1


if __name__ == "__main__":
    sys.exit(main())