# -*- coding: utf-8 -*-
"""测百炼（DashScope 兼容模式）上哪种参数能真正关掉思考。

背景：本机实测 DeepSeek 官方 API 的 `thinking={"type":"disabled"}` 能把输出压到 1/100、
准确率还更高（99% vs 91%）。换到百炼后必须重新确认：
  a) 参数被接受（不是 400）；
  b) reasoning_tokens 真的归零（**静默忽略是最危险的**，账单会悄悄涨）。
安全：密钥只从 config.ini 读。
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from probe_bailian import PROMPT, call, load_cfg, mask  # noqa: E402

ENDPOINT = "https://dashscope.aliyuncs.com/compatible-mode/v1"

VARIANTS = [
    ("baseline（什么都不传）", {}),
    ("thinking={type:disabled}（DeepSeek 写法）", {"thinking": {"type": "disabled"}}),
    ("enable_thinking=false（Qwen3 写法）", {"enable_thinking": False}),
    ("thinking.enabled=false", {"thinking": {"enabled": False}}),
    ("两者都传（最保险）", {"thinking": {"type": "disabled"}, "enable_thinking": False}),
]

MODELS = ["deepseek-v4-flash", "qwen3.8-flash"]


def main():
    _, key = load_cfg()
    print("key = %s" % mask(key))
    for model in MODELS:
        print("\n================ %s ================" % model)
        for label, extra in VARIANTS:
            body = {
                "model": model,
                "messages": [{"role": "user", "content": PROMPT}],
                "temperature": 0,
            }
            body.update(extra)
            status, raw, elapsed = call(ENDPOINT + "/chat/completions", key, body)
            if status == 200:
                try:
                    payload = json.loads(raw)
                    usage = payload.get("usage", {})
                    detail = usage.get("completion_tokens_details", {}) or {}
                    content = (
                        (payload["choices"][0]["message"].get("content") or "")
                        .replace("\n", " ")[:60]
                    )
                    print(
                        "  %-38s OK   %.2fs  出=%3s 思考=%3s  内容=%s"
                        % (
                            label,
                            elapsed,
                            usage.get("completion_tokens", "-"),
                            detail.get("reasoning_tokens", 0),
                            content,
                        )
                    )
                except Exception as exc:  # noqa: BLE001
                    print("  %-38s 解析失败 %r %s" % (label, exc, raw[:200]))
            else:
                print("  %-38s FAIL %s  %s" % (label, status, raw.replace("\n", " ")[:200]))


if __name__ == "__main__":
    main()