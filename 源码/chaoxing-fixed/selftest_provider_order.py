# -*- coding: utf-8 -*-
"""
「AI 优先 / 题库优先」开关 —— 回归自测（离线，不碰网络）
========================================================
用户需求：不要每次都去改 config.ini，给个选项能直接切换 AI 优先 / 题库优先。

设计（刻意做小）：
  * 重排逻辑只有一处 —— 模块级 `_apply_provider_order(names, order)`（纯函数，好测）。
  * **只搬 AI 的位置，绝不增删来源**：写别的题库名、写错名字的行为完全不变。
  * 顺序来源两处，命令行覆盖配置文件：
        config.ini 的 [tiku] provider_order = ai | tiku | auto
        启动脚本传的  --provider-order ai|tiku|auto
  * auto / 空 / 乱写 = 完全按 `provider` 里写的顺序来（和以前一模一样，不做任何猜测）。

为什么默认值是「配置原序」而不是硬猜一个优先：老用户配置里 provider 的顺序是他自己
定的，静默改掉会让人对不上日志。
"""
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import api.answer as A


def report(name, ok, extra=""):
    print(" [{}] {}{}".format("PASS" if ok else "FAIL", name, extra))
    return ok


def main():
    res = []
    print("=" * 92)
    print(" AI 优先 / 题库优先（provider_order）")
    print("=" * 92)

    f = A._apply_provider_order

    # ---- 1) 纯函数：四种常见组合 ----
    cases = [
        ("AI 已在最前 + ai      -> 不变", ["AI", "TikuAnevol"], "ai", ["AI", "TikuAnevol"]),
        ("AI 在最后   + ai      -> 提到最前", ["TikuAnevol", "AI"], "ai", ["AI", "TikuAnevol"]),
        ("AI 已在最前 + tiku    -> 压到最后", ["AI", "TikuAnevol"], "tiku", ["TikuAnevol", "AI"]),
        ("AI 在最后   + tiku    -> 不变", ["TikuAnevol", "AI"], "tiku", ["TikuAnevol", "AI"]),
        ("三来源 + ai           -> 只动 AI", ["TikuIcodef", "AI", "TikuAnevol"], "ai",
         ["AI", "TikuIcodef", "TikuAnevol"]),
        ("三来源 + tiku         -> 只动 AI", ["TikuIcodef", "AI", "TikuAnevol"], "tiku",
         ["TikuIcodef", "TikuAnevol", "AI"]),
    ]
    for name, src, order, want in cases:
        got = f(src, order)
        res.append(report(name, got == want, "  {}".format(" -> ".join(got))))

    # ---- 2) 绝不能增删来源（用户配了什么就还得是什么）----
    sets = [
        (["TikuAnevol", "AI", "TikuIcodef"], "ai"),
        (["TikuAnevol", "AI", "TikuIcodef"], "tiku"),
        (["AI", "AI"], "ai"),          # 重复写 AI：两个都得在
        (["AI", "AI"], "tiku"),
        (["ai", "TikuAnevol"], "tiku"),  # 小写 ai 也要认得
    ]
    ok = all(sorted(f(s, o)) == sorted(s) and len(f(s, o)) == len(s) for s, o in sets)
    res.append(report("任何情况下元素个数与多重集都不变（只换位置）", ok))

    # ---- 3) 没有 AI / 空值 / 乱写 -> 原样返回 ----
    res.append(report("配置里没有 AI -> 原样返回",
                      f(["TikuAnevol"], "ai") == ["TikuAnevol"]))
    res.append(report("顺序值缺失/空/auto/乱写 -> 完全按配置原序",
                      f(["TikuAnevol", "AI"], "") == ["TikuAnevol", "AI"]
                      and f(["TikuAnevol", "AI"], "auto") == ["TikuAnevol", "AI"]
                      and f(["TikuAnevol", "AI"], "AI优先") == ["TikuAnevol", "AI"]))
    res.append(report("空名单不炸", f([], "ai") == [] and f([], "tiku") == []))

    # ---- 4) 集成：真的把 TikuChain 建起来（用假的 AI / TikuAnevol 顶掉真类）----
    #    只验证「链上实际的加载顺序」，所以把两个真类换成不碰网络的假类。
    order_log = []

    def _make_fake(cls_name):
        class _Fake(A.Tiku):
            def _init_tiku(self):
                order_log.append(cls_name)
                self.name = cls_name
            def _query(self, q):
                return None
        _Fake.__name__ = cls_name
        return _Fake

    saved = {"AI": A.AI, "TikuAnevol": A.TikuAnevol}
    A.AI = _make_fake("AI")
    A.TikuAnevol = _make_fake("TikuAnevol")
    # 基类 Tiku.init_tiku() 还会读这几个键（见 api\answer.py:289-292），少了会 KeyError。
    base_conf = {"submit": "false", "cover_rate": 0.8,
                 "true_list": "正确,对", "false_list": "错误,错"}
    try:
        got_names = {}
        for order in ("ai", "tiku", None):
            order_log[:] = []
            conf = dict(base_conf, provider="TikuAnevol,AI", provider_order=order)
            chain = A.TikuChain()
            chain.config_set(conf)
            chain.init_tiku()
            got_names[order] = (list(chain.provider_names), list(order_log))
    finally:
        A.AI = saved["AI"]
        A.TikuAnevol = saved["TikuAnevol"]

    res.append(report("集成：provider_order=ai   -> 链上顺序 AI -> TikuAnevol",
                      got_names["ai"][0] == ["AI", "TikuAnevol"]))
    res.append(report("集成：provider_order=tiku -> 链上顺序 TikuAnevol -> AI",
                      got_names["tiku"][0] == ["TikuAnevol", "AI"]))
    res.append(report("集成：不传 provider_order  -> 完全按 provider 原序",
                      got_names[None][0] == ["TikuAnevol", "AI"]))
    res.append(report("集成：声明的顺序 == 实际初始化的顺序（没有偷偷乱序）",
                      all(n == o for n, o in got_names.values())))

    # ---- 5) 命令行 -> tiku_config 的接线（-c 走配置文件时也要生效）----
    from main import init_config
    cfg = os.path.join(tempfile.gettempdir(), "_selftest_provider_order.ini")
    with open(cfg, "w", encoding="utf-8") as fh:
        fh.write("[common]\nusername = 13800000000\npassword = x\n"
                 "[tiku]\nprovider = TikuAnevol,AI\n")
    saved_argv = list(sys.argv)
    try:
        sys.argv = ["main.py", "-c", cfg, "--provider-order", "ai"]
        _c, tiku_conf, _n = init_config()
        got_cli = tiku_conf.get("provider_order")
        sys.argv = ["main.py", "-c", cfg]
        _c2, tiku_conf2, _n2 = init_config()
        got_none = tiku_conf2.get("provider_order")
    finally:
        sys.argv = saved_argv
        if os.path.exists(cfg):
            os.remove(cfg)

    res.append(report("--provider-order ai 会写进 tiku_config（传给题库链）",
                      got_cli == "ai", "  实际 {}".format(got_cli)))
    res.append(report("不传参数时不写这个键（配置文件里的值得以保留）",
                      got_none is None, "  实际 {}".format(got_none)))

    print("-" * 92)
    print(" 结果: {} passed, {} failed".format(sum(res), len(res) - sum(res)))
    print("=" * 92)
    return 0 if all(res) else 1


if __name__ == "__main__":
    sys.exit(main())
