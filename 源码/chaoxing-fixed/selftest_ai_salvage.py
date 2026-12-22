# -*- coding: utf-8 -*-
"""
AI 输出兜底解析自测（离线，不联网）
====================================
生产里的解析只有一条路：json.loads(remove_md_json_wrapper(content))['Answer']。
模型只要多打一句"答案是A"、把 Answer 写成小写、或者干脆只回裸字母，
整道题就直接返回 None —— 不提交也不重试，等于白问一次（丢题 = 0% 正确率）。

_salvage_answer 就是为这条路兜底。本自测用假文本验证：
  · 合法 JSON / 大小写不同的键 / 字符串形态的 Answer -> 能取到
  · JSON 前后夹着解释文字 -> 能抠出来
  · 只回了裸字母、"答案是 A" -> 能认（letter 模式）
  · 一整句英文 -> 不认（避免把句子里的字母当答案）
  · 空白 / 乱码 -> 返回 None（宁可丢，也不硬编）
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import api.answer as A


def report(name, ok, extra=""):
    print(" [{}] {}{}".format("PASS" if ok else "FAIL", name, extra))
    return ok


CASES = [
    # (原始输出, letters_only, 期望)
    ('{"Answer": ["A"]}', True, "A"),
    ('答案是 A。', True, "A"),
    ('好的，答案是 A。\n{"Answer": ["A"]}', True, "A"),
    ('{"answer": ["c"]}', True, "c"),
    ('{"Answer": "B"}', True, "B"),
    ('A', True, "A"),
    ('A、C', True, "A\nC"),
    ('I think the best answer is B because of the theory explained above.', True, None),
    ('完全看不懂的乱码 %%%', True, None),
    ('{"Answer": ["实事求是"]}', False, "实事求是"),
    ('答案是实事求是', False, None),
    ('', True, None),
]


def main():
    ai = A.AI.__new__(A.AI)  # 不跑 __init__，这些方法不用实例状态
    results = []
    for raw, letters_only, want in CASES:
        got = ai._salvage_answer(raw, letters_only=letters_only)
        results.append(report(
            "salvage({!r}, letters={}) -> {!r}".format(raw[:28], letters_only, want),
            got == want, "  实得={!r}".format(got)))

    print("-" * 92)
    print(" 结果: {} passed, {} failed".format(sum(results), len(results) - sum(results)))
    print("=" * 92)
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main())
