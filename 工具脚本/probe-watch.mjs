// probe-watch.mjs —— 盯住 GLM-4.7-Flash 的过载状态，通了自动放回链路
//
// 用法：
//   node probe-watch.mjs            每 30 分钟探一次
//   node probe-watch.mjs 10         每 10 分钟
//
// 规则：常驻循环，每轮打一次极小的请求。
//   当前是 disabled + 探活成功  -> 删掉 disabled，日志记一行「已启用」
//   当前是启用  + 连续 FAIL_LIMIT 次失败 -> 写回 disabled，日志记一行「已下线」
// 只动 ai-failover.json 里 model 等于 TARGET_MODEL 的那条，别的一概不碰。

import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const DIR = path.dirname(fileURLToPath(import.meta.url));
const CFG_PATH = path.join(DIR, 'ai-failover.json');
const LOG_PATH = path.join(DIR, 'probe-watch.log');

const INTERVAL_MIN = Number(process.argv[2] || 30);
const TARGET_MODEL = process.env.WATCH_MODEL || 'glm-4.7-flash';
const PROBE_TIMEOUT = 25_000;
const FAIL_LIMIT = 3;

let consecutiveFails = 0;

function log(line) {
  const t = new Date().toLocaleString('zh-CN', { hour12: false });
  const out = `[${t}] ${line}`;
  console.log(out);
  try { fs.appendFileSync(LOG_PATH, out + '\n'); } catch { /* 日志写不进去不影响主流程 */ }
}

function readCfg() {
  return JSON.parse(fs.readFileSync(CFG_PATH, 'utf8'));
}

function setDisabled(disabled) {
  const cfg = readCfg();
  const u = (cfg.upstreams || []).find(x => x.model === TARGET_MODEL);
  if (!u) { log(`配置里找不到 model=${TARGET_MODEL} 的上游，跳过`); return false; }
  const before = !!u.disabled;
  if (before === disabled) return false;           // 状态本来就对，不用写盘
  if (disabled) u.disabled = true; else delete u.disabled;
  fs.writeFileSync(CFG_PATH, JSON.stringify(cfg, null, 2) + '\n');
  return true;
}

async function probe() {
  const cfg = readCfg();
  const u = (cfg.upstreams || []).find(x => x.model === TARGET_MODEL);
  if (!u) return { ok: false, err: 'config 里没有这条模型' };
  const t0 = Date.now();
  try {
    const res = await fetch(`${String(u.base).replace(/\/+$/, '')}/chat/completions`, {
      method: 'POST',
      headers: { 'content-type': 'application/json', authorization: `Bearer ${u.key}` },
      body: JSON.stringify({
        model: u.model,
        messages: [{ role: 'user', content: '回一个字：好' }],
        max_tokens: 8,
        // 别开 thinking，探活只看通不通，越省越好
      }),
      signal: AbortSignal.timeout(PROBE_TIMEOUT),
    });
    const ms = Date.now() - t0;
    const text = await res.text();
    if (res.status !== 200) {
      let code = '';
      try { const j = JSON.parse(text); code = (j.error && j.error.code) || ''; } catch { /* 非 JSON */ }
      return { ok: false, status: res.status, ms, err: `${res.status}${code ? ' code=' + code : ''} ${text.slice(0, 120)}` };
    }
    let content = '';
    try { const j = JSON.parse(text); content = (j.choices && j.choices[0] && j.choices[0].message && j.choices[0].message.content) || ''; } catch { /* 空 */ }
    return { ok: true, status: 200, ms, content: String(content).slice(0, 40) };
  } catch (e) {
    return { ok: false, err: (e && e.name === 'TimeoutError') ? `超时 ${PROBE_TIMEOUT}ms` : String(e && e.message || e) };
  }
}

async function round() {
  const cfg = readCfg();
  const u = (cfg.upstreams || []).find(x => x.model === TARGET_MODEL);
  const isOff = !!(u && u.disabled);
  const r = await probe();

  if (r.ok) {
    consecutiveFails = 0;
    if (isOff) {
      if (setDisabled(false)) log(`${TARGET_MODEL} 探活通过 ${r.ms}ms -> 已解除 disabled，回到链路`);
      else log(`${TARGET_MODEL} 探活通过 ${r.ms}ms（本来就是启用状态）`);
    } else {
      log(`${TARGET_MODEL} 探活通过 ${r.ms}ms`);
    }
    return;
  }

  consecutiveFails += 1;
  log(`${TARGET_MODEL} 探活失败（第 ${consecutiveFails} 次）-> ${r.err}`);
  if (!isOff && consecutiveFails >= FAIL_LIMIT) {
    if (setDisabled(true)) log(`${TARGET_MODEL} 连续 ${FAIL_LIMIT} 次失败 -> 已标记 disabled，链路跳过它`);
    consecutiveFails = 0;
  }
}

log(`启动：每 ${INTERVAL_MIN} 分钟探一次 ${TARGET_MODEL}（连续 ${FAIL_LIMIT} 次失败才下线）`);
await round();
setInterval(() => { round().catch(e => log('本轮异常：' + (e && e.message || e))); }, INTERVAL_MIN * 60_000);
