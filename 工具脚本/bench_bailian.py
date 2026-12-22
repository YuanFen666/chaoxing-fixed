# -*- coding: utf-8 -*-
"""百炼换 Key 后的模型正确率实测（不依赖 requests，只用标准库）。

方法沿用 工具脚本\\compare_models.py：
    标尺 = cache.json 里**题库命中过**的判断题（题库在实考中 100% 正确）。
**按生产参数测**：temperature=0 + thinking={"type":"disabled"}，
因为实测这个组合最省又最准（输出只有个位数 token）。

用法：
    python 工具脚本\\bench_bailian.py 40 --models=deepseek-v4.1-flash,qwen3.8-flash
"""
import json
import os
import statistics
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from probe_bailian import call, load_cfg  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CACHE = os.path.join(ROOT, "cache.json")

DEFAULT_MODELS = [
    "deepseek-v4.1-flash",
    "deepseek-v4-flash",
    "deepseek-v4-pro",
    "qwen3.8-flash",
]

PROMPT = (
    "下面是一道判断题，请判断正误。\n"
    "只输出两个字：正确 或 错误。不要解释。\n\n"
    "题目：{}\n"
)


def norm(text):
    """取**最后一次**出现的判断词（推理模型会说一堆，只有最后那句是结论）。"""
    text = (text or "").strip()
    if not text:
        return "?"
    best_pos, best_val = -1, "?"
    for word, val in (("正确", "正确"), ("错误", "错误"), ("不对", "错误"),
                      ("对", "正确"), ("错", "错误"), ("√", "正确"), ("×", "错误")):
        pos = text.rfind(word)
        if pos > best_pos:
            best_pos, best_val = pos, val
    return best_val


def main():
    args = sys.argv[1:]
    n = 40
    models = list(DEFAULT_MODELS)
    cache_path = CACHE
    for arg in args:
        if arg.isdigit():
            n = int(arg)
        elif arg.startswith("--models="):
            models = [m.strip() for m in arg.split("=", 1)[1].split(",") if m.strip()]
        elif arg.startswith("--cache="):
            cache_path = arg.split("=", 1)[1]
            if not os.path.isabs(cache_path):
                cache_path = os.path.join(ROOT, cache_path)

    endpoint, key = load_cfg()
    base = endpoint.rstrip("/")
    print("endpoint = %s" % endpoint)
    print("标尺 = cache.json 里题库命中过的判断题；生产参数 temperature=0 + 关思考\n")

    with open(cache_path, encoding="utf-8") as fh:
        data = json.load(fh)
    items = [(k, v) for k, v in data.items() if "判断题" in k and v in ("正确", "错误")]
    if not items:
        print("cache.json 里没有可用的判断题，无法评测")
        return 1
    step = max(1, len(items) // n)
    sample = items[::step][:n]
    print("题库可用判断题 %d 条，本次抽 %d 条\n" % (len(items), len(sample)))

    results = []
    for model in models:
        ok = bad = err = 0
        tin = tout = 0
        times = []
        for title, gold in sample:
            body = {
                "model": model,
                "messages": [{"role": "user", "content": PROMPT.format(title)}],
                "temperature": 0,
                "thinking": {"type": "disabled"},
                "max_tokens": 1024,
            }
            status, raw, elapsed = call(base + "/chat/completions", key, body)
            times.append(elapsed)
            if status != 200:
                err += 1
                if err == 1:
                    print("    (%s 首个错误: %s %s)" % (model, status, raw[:120]))
                continue
            payload = json.loads(raw)
            usage = payload.get("usage", {}) or {}
            tin += usage.get("prompt_tokens", 0)
            tout += usage.get("completion_tokens", 0)
            msg = (payload["choices"][0].get("message") or {})
            got = msg.get("content") or msg.get("reasoning_content") or ""
            if norm(got) == gold:
                ok += 1
            else:
                bad += 1
        total = ok + bad
        acc = (ok / total * 100) if total else 0.0
        results.append((model, ok, total, err, acc, tin, tout, statistics.median(times)))
        print("%-22s 正确 %3d/%3d = %5.1f%%   异常 %d   token 入 %6d 出 %5d   中位 %.2fs/题"
              % (model, ok, total, acc, err, tin, tout, statistics.median(times)))

    print("\n--- 排名 ---")
    for model, ok, total, err, acc, tin, tout, med in sorted(results, key=lambda r: -r[4]):
        print("   %-22s %.1f%%   %.2fs/题   %d 输出token" % (model, acc, med, tout))
    return 0


if __name__ == "__main__":
    sys.exit(main())