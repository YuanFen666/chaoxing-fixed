# -*- coding: utf-8 -*-
"""单选题正确率实测（换百炼后对比模型用）。

标尺 = cache.json 里**题库命中过**的答案（只有可信来源才会写缓存，AI 的答案不写）。
注意：cache 新版键就是 `题干||选项`，所以选项是齐的，能真正考"从选项里挑答案"。

⚠️ 这个复刻提示词**只用于模型之间的横向对比**，不能和之前"真链 99%"那个数直接相减
（真链的 _split_options 会先洗掉选项标号，这里保留标号，任务更简单）。

用法：
    python 工具脚本\\bench_bailian_choice.py 60 --models=deepseek-v4.1-flash,qwen3.8-flash
"""
import json
import os
import re
import statistics
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from probe_bailian import call, load_cfg  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CACHE = os.path.join(ROOT, "cache.json")

DEFAULT_MODELS = ["deepseek-v4.1-flash", "deepseek-v4-flash", "deepseek-v4-pro", "qwen3.8-flash"]

PROMPT = (
    "这是一道单选题，请从选项中选出唯一正确答案。\n\n"
    "题目：{title}\n"
    "选项：\n{options}\n\n"
    '只输出 JSON：{{"answer":"正确选项的字母"}}'
)


def pick_letter(text, options_text):
    """从模型输出里取选项字母。

    【踩过的坑】第一版写成 `re.search(r'[A-D]', text.upper())` —— 结果四个模型全是
    28/60 = 46.7%、错例一模一样，因为 `{"answer":"孕育发展"}` 里 **"ANSWER" 的 A**
    被当成了选项字母，永远返回 A。凡是"多个模型给出完全相同的分数"，先怀疑解析而不是模型。
    """
    text = (text or "").strip()
    value = ""
    block = re.search(r"\{.*\}", text, re.S)
    if block:
        try:
            obj = json.loads(block.group())
            if isinstance(obj, dict):
                for key in ("answer", "Answer", "ANSWER", "答案"):
                    if key in obj:
                        raw = obj[key]
                        if isinstance(raw, list) and raw:
                            raw = raw[0]
                        value = raw if isinstance(raw, str) else ""
                        break
        except Exception:  # noqa: BLE001
            value = ""
    if not value:
        quoted = re.search(r"[\"\u201c']([^\"\u201d']{1,60})[\"\u201d']", text)
        value = quoted.group(1) if quoted else text
    value = value.strip()

    if len(value) == 1 and value.upper() in "ABCD":
        return value.upper()
    prefixed = re.match(r"^([A-D])[\s.、,，:：)）]", value.upper())
    if prefixed:
        return prefixed.group(1)
    for line in options_text.split("\n"):
        line = line.strip()
        if len(line) > 2 and line[0].upper() in "ABCD":
            body = re.sub(r"^[A-D][\s.、,，:：)）]*", "", line).strip()
            if body and body in value:
                return line[0].upper()
    # 最后才裸找字母，且先删掉 answer 这个单词里的 A
    cleaned = re.sub(r"(?i)answer", "", text)
    bare = re.search(r"[A-D]", cleaned.upper())
    return bare.group() if bare else "?"


def main():
    args = sys.argv[1:]
    n = 60
    models = list(DEFAULT_MODELS)
    for arg in args:
        if arg.isdigit():
            n = int(arg)
        elif arg.startswith("--models="):
            models = [m.strip() for m in arg.split("=", 1)[1].split(",") if m.strip()]

    endpoint, key = load_cfg()
    base = endpoint.rstrip("/")
    print("endpoint = %s" % endpoint)

    with open(CACHE, encoding="utf-8") as fh:
        data = json.load(fh)
    items = []
    for k, v in data.items():
        if "||" not in k:
            continue
        title, options = k.split("||", 1)
        gold = (v or "").strip()
        if gold[:1].upper() in "ABCD" and len(options.strip()) > 4:
            items.append((title, options, gold[0].upper()))
    if not items:
        print("cache.json 里没有可用的单选题")
        return 1
    step = max(1, len(items) // n)
    sample = items[::step][:n]
    print("题库可用单选题 %d 条，本次抽 %d 条\n" % (len(items), len(sample)))

    results = []
    for model in models:
        ok = bad = err = 0
        times = []
        examples = []
        for title, options, gold in sample:
            body = {
                "model": model,
                "messages": [{"role": "user", "content": PROMPT.format(title=title, options=options)}],
                "temperature": 0,
                "thinking": {"type": "disabled"},
                "max_tokens": 1024,
            }
            status, raw, elapsed = call(base + "/chat/completions", key, body)
            times.append(elapsed)
            if status != 200:
                err += 1
                if err == 1:
                    print("    (%s 首个错误: %s %s)" % (model, status, raw[:110]))
                continue
            payload = json.loads(raw)
            msg = payload["choices"][0].get("message") or {}
            got = msg.get("content") or msg.get("reasoning_content") or ""
            letter = pick_letter(got, options)
            if letter == gold:
                ok += 1
            else:
                bad += 1
                if len(examples) < 2:
                    examples.append((title[:34], gold, letter, got.replace("\n", " ")[:40]))
        total = ok + bad
        acc = (ok / total * 100) if total else 0.0
        results.append((model, ok, total, err, acc, statistics.median(times)))
        print("%-22s 正确 %3d/%3d = %5.1f%%   异常 %d   中位 %.2fs/题"
              % (model, ok, total, acc, err, statistics.median(times)))
        for title, gold, got, raw_out in examples:
            print("      错例: %s | 标准=%s 模型=%s | 原始输出=%s" % (title, gold, got, raw_out))

    print("\n--- 排名（同一提示词、同一批题）---")
    for model, ok, total, err, acc, med in sorted(results, key=lambda r: -r[4]):
        print("   %-22s %.1f%%   %.2fs/题" % (model, acc, med))
    return 0


if __name__ == "__main__":
    sys.exit(main())