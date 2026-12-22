# -*- coding: utf-8 -*-
"""
缓存键必须区分「同标题不同选项」的题 —— 回归自测（离线）
========================================================
实测踩到的坑（2026-09-30）：一次章节测验里有 4 道题
    题目 id 各不相同、选项各不相同，但题干一模一样：
        1【多选题】下列描述正确的是( )。
原来缓存/答案库只按**归一化标题**做键，于是第 1 道的答案被第 2/3/4 道全部命中，
答案被串在一起，而且一旦写进缓存就永远串下去 —— 这是"部分题答不上、分数上不去"的主因。

修法：键 = 归一化标题 + **排序后的选项集合**（顺序无关）。
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from api.answer import Tiku, CacheDAO

TITLE = "下列描述正确的是( )。"
OPTS_A = "A 在白垩纪末,全球气候越来越干旱\nB 小行星掉进大海时…\nC 地球被小行星撞击后…"
OPTS_B = "A 肉食恐龙…\nB 植食恐龙…\nC 杂食恐龙…"
OPTS_C = "A 恐龙…\nB 鱼龙…\nC 翼龙…"


def report(name, ok, extra=""):
    print(" [{}] {}{}".format("PASS" if ok else "FAIL", name, extra))
    return ok


def main():
    res = []
    print("=" * 92)
    print(" 缓存键 = 标题 + 选项（同标题不同选项不得串答案）")
    print("=" * 92)

    k = Tiku._cache_key
    # 1) 同标题 + 不同选项 -> 键必须不同
    ka, kb, kc = k(TITLE, OPTS_A), k(TITLE, OPTS_B), k(TITLE, OPTS_C)
    res.append(report("同标题、不同选项 -> 三个不同的键",
                      len({ka, kb, kc}) == 3, "  {} / {} / {}".format(ka[:22], kb[:22], kc[:22])))

    # 2) 选项顺序无关（自洽性投票会打乱顺序）
    shuffled = "\n".join(reversed(OPTS_A.split("\n")))
    res.append(report("选项顺序打乱 -> 键不变（投票打乱顺序也能命中）",
                      k(TITLE, OPTS_A) == k(TITLE, shuffled)))
    res.append(report("选项前后空格/空行不影响",
                      k(TITLE, "  " + OPTS_A.replace("\n", "\n\n") + " ") == ka))

    # 3) 没有选项的题（判断题）退化成纯标题键，和以前一致
    res.append(report("无选项时退化为纯标题键（判断题行为不变）",
                      k(TITLE, "") == TITLE and k(TITLE, None) == TITLE))

    # 4) 真正跑一遍：四道同标题不同选项的题，缓存不得互相污染
    import tempfile
    tmp = os.path.join(tempfile.gettempdir(), "_selftest_cachekey.json")
    if os.path.exists(tmp):
        os.remove(tmp)

    class FakeTiku(Tiku):
        """_query 按选项返回不同答案，模拟四道不同的题"""
        def __init__(self):
            super().__init__()
            self.calls = []
        def _query(self, q):
            self.calls.append(q.get("options", ""))
            return "答案-" + str(len(self.calls))

    dao = CacheDAO(tmp)
    t = FakeTiku()
    t.name = "假题库"
    outs = []
    for opts in (OPTS_A, OPTS_B, OPTS_C, OPTS_A):
        # 直接手动走"查缓存→查不到→写入"的等价路径（避开网络）
        key = Tiku._cache_key(TITLE, opts)
        hit = dao.get_cache(key)
        if hit is None:
            hit = t._query({"title": TITLE, "options": opts})
            dao.add_cache(key, hit)
        outs.append(hit)
    res.append(report("四道题各自拿到不同答案（同标题不串）",
                      len(set(outs[:3])) == 3, "  {}".format(outs)))
    res.append(report("第四道与第一道选项相同 -> 正确命中同一条缓存",
                      outs[3] == outs[0], "  {} vs {}".format(outs[3], outs[0])))
    res.append(report("只真正问了 3 次（第四次命中缓存，不重复问）",
                      len(t.calls) == 3, "  实际 {} 次".format(len(t.calls))))

    # 5) 旧行为对照：只按标题做键会串成 1 条（说明这个修复确实必要）
    if os.path.exists(tmp):
        os.remove(tmp)
    dao2 = CacheDAO(tmp)
    for _ in range(3):
        hit = dao2.get_cache(TITLE)
        if hit is None:
            hit = "只有标题做键"
            dao2.add_cache(TITLE, hit)
    res.append(report("对照：只按标题做键时三题共用一条（旧 bug 复现）",
                      dao2.get_cache(TITLE) == "只有标题做键"))
    if os.path.exists(tmp):
        os.remove(tmp)

    print("-" * 92)
    print(" 结果: {} passed, {} failed".format(sum(res), len(res) - sum(res)))
    print("=" * 92)
    return 0 if all(res) else 1


if __name__ == "__main__":
    sys.exit(main())
