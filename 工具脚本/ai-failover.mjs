#!/usr/bin/env node
/**
 * ai-failover.mjs —— 网课脚本的本地 AI 中转（零依赖，Node >= 18）
 *
 * 干什么：
 *   config.ini 的 [tiku] 段只有一个 endpoint，换供应商要手改还得重打包。
 *   这个进程在 127.0.0.1 上开一个 OpenAI 兼容入口，按顺序打真正的上游，
 *   谁挂了自动换下一个。config.ini 里 endpoint 写成它即可，模型名由它映射。
 *
 * 为什么不能直接填免费厂商的地址（三个坑，都见过真事）：
 *   1) 致命错误熔断：chaoxing 的 api/answer.py 把 401/402/403 以及含
 *      quota/额度/insufficient 字样的报错判为致命，一次就熔断整个 AI 兜底。
 *      Google 免费层的 429 正文是 "You exceeded your current quota" —— 直接踩中。
 *      所以本进程**从不透传上游错误正文**，只回自己的干净话术。
 *   2) 参数不认：脚本会带 reasoning_effort + extra_body.thinking + response_format，
 *      很多免费端点对未知参数直接 400。400 不熔断、但每题都失败 —— 静默失效，最难查。
 *      所以遇到 400 会自动剥掉这几个键重试一次。
 *   3) opencode 的 Go 端点强制要 x-opencode-session，而 endpoint 指向本地时
 *      脚本不会自己加（它只认 'opencode.ai' 字样的 endpoint）。这里补。
 *
 * 用法：
 *   node ai-failover.mjs            启动
 *   node ai-failover.mjs --check    只校验配置并打印顺序
 *   node ai-failover.mjs --probe    对每个上游真发一次 1-token 请求（冒烟）
 *
 * 配置：同目录 ai-failover.json（见 ai-failover.example.json）
 */

import http from 'node:http';
import fs from 'node:fs';
import path from 'node:path';
import crypto from 'node:crypto';
import { fileURLToPath } from 'node:url';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const CFG_PATH = process.env.AI_FAILOVER_CFG || path.join(HERE, 'ai-failover.json');

// ---- 运行模式：free（免费但不稳定）/ paid（付费且稳定）----
// 由 启动网课.bat 的菜单写 relay-mode.txt，进程不用重启，下一次请求即生效。
const MODE_PATH = process.env.AI_FAILOVER_MODE || path.join(path.dirname(CFG_PATH), 'relay-mode.txt');
let _modeCache = { t: 0, v: 'free' };
function currentMode() {
  try {
    const st = fs.statSync(MODE_PATH);
    if (st.mtimeMs !== _modeCache.t) {
      const m = String(fs.readFileSync(MODE_PATH, 'utf8') || '').trim().toLowerCase();
      _modeCache = { t: st.mtimeMs, v: (m === 'paid' || m === 'free' || m === 'vote') ? m : 'free' };
      log(`模式切换 -> ${_modeCache.v}（${MODE_PATH}）`);
    }
  } catch { /* 没有模式文件就按 free 走 */ }
  return _modeCache.v;
}
// upstream.mode 缺省 = any（两种模式都用）
function modeOk(u, mode) {
  const m = String(u.mode || 'any').toLowerCase();
  return m === 'any' || m === mode;
}
const LOG_PATH = path.join(HERE, 'ai-failover.log');

// 命中这些词 = 脚本判致命 = 熔断。永远不要让它们出现在回给脚本的正文里。
const FATAL_WORDS = ['insufficient', 'quota', 'balance', 'authentication',
  'invalid api key', 'unauthorized', '余额', '额度', '欠费', '无效'];

// 400 时该剥掉的键（上游不认的“扩展参数”）
const STRIPPABLE = ['thinking', 'reasoning_effort', 'response_format', 'top_p'];

function log(line) {
  const s = `[${new Date().toISOString()}] ${line}`;
  console.log(s);
  try { fs.appendFileSync(LOG_PATH, s + '\n'); } catch { /* 日志失败不影响主流程 */ }
}

function loadCfg() {
  if (!fs.existsSync(CFG_PATH)) {
    console.error(`找不到配置：${CFG_PATH}\n先复制 ai-failover.example.json 成 ai-failover.json 再填 key。`);
    process.exit(2);
  }
  const cfg = JSON.parse(fs.readFileSync(CFG_PATH, 'utf8'));
  cfg.port = Number(cfg.port || 8787);
  cfg.upstreams = (cfg.upstreams || []).filter(u => u && u.base && !u.disabled);
  if (!cfg.upstreams.length) { console.error('upstreams 是空的'); process.exit(2); }
  // 缺省值
  for (const u of cfg.upstreams) {
    u.name = u.name || u.base;
    u.timeoutMs = Number(u.timeoutMs || cfg.timeoutMs || 9000);
    u.base = String(u.base).replace(/\/+$/, '');
  }
  return cfg;
}

const cfg = loadCfg();
const health = new Map(cfg.upstreams.map(u => [u.name, { coolUntil: 0, ok: 0, fail: 0 }]));

function sanitize(msg) {
  let s = String(msg || 'upstream error');
  for (const w of FATAL_WORDS) {
    // 只做字符级替换，保证判据永远不成立（不能出现 quota/额度 等）
    s = s.replace(new RegExp(w, 'gi'), '***');
  }
  return s.slice(0, 200);
}

function buildHeaders(u, incoming) {
  const h = {
    'content-type': 'application/json',
    'authorization': `Bearer ${u.key || ''}`,
  };
  // 透传少量可能有用的头，别把 host/content-length 带过去
  for (const k of ['user-agent', 'accept-language']) {
    if (incoming[k]) h[k] = incoming[k];
  }
  for (const [k, v] of Object.entries(u.headers || {})) {
    if (String(v).toLowerCase() === 'auto' && k.toLowerCase() === 'x-opencode-session') {
      h[k] = crypto.randomUUID();
    } else {
      h[k] = v;
    }
  }
  // opencode Go 端点强制要这个路由标签（不是鉴权）
  if (u.base.includes('opencode.ai') && !Object.keys(h).some(k => k.toLowerCase() === 'x-opencode-session')) {
    h['x-opencode-session'] = crypto.randomUUID();
  }
  return h;
}

// ---------- 每上游并发闸 ----------
// WorkBuddy 本地网关（127.0.0.1:7863）扛不住高并发：实测 6 并发时开始出现空答案/超时，
// 而脚本本身 jobs=10，投票一次又要打 3 臂 → 峰值 30 路同时压过去，必然大面积失败。
// 这里给带 maxConcurrent 的上游加一个简单信号量，排队而不是打爆。
const _sem = new Map();
function withLimit(u, fn) {
  const lim = Number(u.maxConcurrent || 0);
  if (!lim) return fn();
  let st = _sem.get(u.name);
  if (!st) { st = { active: 0, q: [] }; _sem.set(u.name, st); }
  return new Promise((resolve, reject) => {
    const run = () => {
      st.active += 1;
      Promise.resolve().then(fn).then(
        (v) => { st.active -= 1; next(); resolve(v); },
        (e) => { st.active -= 1; next(); reject(e); });
    };
    const next = () => {
      if (st.q.length && st.active < lim) st.q.shift()();
    };
    if (st.active < lim) run();
    else st.q.push(run);
  });
}

async function callUpstreamInner(u, body, incomingHeaders, strip) {
  const payload = { ...body };
  if (u.model) payload.model = u.model;
  if (strip) for (const k of STRIPPABLE) delete payload[k];
  // 每个上游认的参数不一样：智谱不认 reasoning_effort / response_format:"text"，
  // 不主动剥掉的话每题都会先吃一个 400、再剥一次重试，白白多打一倍请求。
  if (Array.isArray(u.stripParams)) for (const k of u.stripParams) delete payload[k];

  const t0 = Date.now();
  let res;
  try {
    res = await fetch(`${u.base}/chat/completions`, {
      method: 'POST',
      headers: buildHeaders(u, incomingHeaders),
      body: JSON.stringify(payload),
      signal: AbortSignal.timeout(u.timeoutMs),
    });
  } catch (e) {
    const ms = Date.now() - t0;
    return { ok: false, status: 0, ms, kind: e.name === 'TimeoutError' ? 'timeout' : 'network', text: String(e.message || e) };
  }

  const ms = Date.now() - t0;
  const text = await res.text();
  if (res.status === 200) {
    try {
      const json = JSON.parse(text);
      if (json && json.choices && json.choices[0]) return { ok: true, status: 200, ms, json };
      return { ok: false, status: 200, ms, kind: 'shape', text: text.slice(0, 200) };
    } catch {
      return { ok: false, status: 200, ms, kind: 'json', text: text.slice(0, 200) };
    }
  }
  return { ok: false, status: res.status, ms, kind: 'http', text: text.slice(0, 300) };
}

// 对外统一入口：带上游并发闸
function callUpstream(u, body, incomingHeaders, strip) {
  return withLimit(u, () => callUpstreamInner(u, body, incomingHeaders, strip));
}

// ---------- 答题字母守卫 ----------
// GLM 偶尔会答出超出选项范围的字母（选项只有 A-D 却答 E）。
// 脚本 answer.py:519 的 _parse_letters 遇到越界直接 return None，该题静默留空。
// 这里在返回给脚本之前拦一次：越界就重问，仍越界才放行原答案。
function countOptions(text) {
  // 2026-11-11 修：原来只认「行首字母+.」，而程序把第一个选项拼在「选项：A. xxx」同一行，
  // 导致少算一个选项（4 个选项算成 3 个）→ letterGuard 误判「答了 D 越界」→ 逼模型重答、
  // 把第 4 个选项丢掉。实测第三张卷（食品安全）多选 10/11 都少选最后一个选项。
  const re = /(?:^|\n|选项\s*[:：])\s*([A-H])\s*[.、．:：)）]/gm;
  const seen = new Set();
  let m;
  while ((m = re.exec(text)) !== null) seen.add(m[1]);
  return seen.size;
}

function extractLetters(content) {
  const s = String(content || '');
  const out = [];
  try {
    const j = JSON.parse(s);
    const v = j && (j.Answer || j.answer);
    if (Array.isArray(v)) {
      for (const x of v) {
        const c = String(x).trim().toUpperCase();
        if (/^[A-H]$/.test(c)) out.push(c.charCodeAt(0) - 65);
      }
      return out;
    }
    if (typeof v === 'string' && /^[A-H]$/i.test(v.trim())) {
      return [v.trim().toUpperCase().charCodeAt(0) - 65];
    }
  } catch { /* 不是 JSON，落到下面的裸字母分支 */ }
  for (const tok of s.replace(/[^A-Za-z]+/g, ' ').trim().split(/\s+/)) {
    if (/^[A-H]$/i.test(tok)) out.push(tok.toUpperCase().charCodeAt(0) - 65);
  }
  return out;
}

async function letterGuard(u, body, incomingHeaders, json) {
  const msgs = body.messages || [];
  const hint = msgs.map(m => String(m.content || '')).join('\n');
  if (!/大写字母|Answer|选项前面/.test(hint)) return null;
  const userMsg = [...msgs].reverse().find(m => m.role === 'user');
  const n = countOptions(String((userMsg && userMsg.content) || ''));
  if (n < 2) return null;
  const content = (json.choices && json.choices[0] && json.choices[0].message && json.choices[0].message.content) || '';
  const got = extractLetters(content);
  if (!got.length) return null;
  if (got.every(i => i >= 0 && i < n)) return null;

  const maxLetter = String.fromCharCode(64 + n);
  log(`${u.name} 字母越界（选项 A-${maxLetter}，答了 ${got.map(i => String.fromCharCode(65 + i)).join('')}），重问一次`);
  const retryBody = {
    ...body,
    messages: [
      ...msgs,
      { role: 'assistant', content },
      { role: 'user', content: `你的回答超出了选项范围。本题只有 A 到 ${maxLetter} 这些选项，请重新作答，只输出正确选项的大写字母。` },
    ],
  };
  const r2 = await callUpstream(u, retryBody, incomingHeaders, false);
  if (!r2.ok) return null;
  const got2 = extractLetters((r2.json.choices && r2.json.choices[0] && r2.json.choices[0].message && r2.json.choices[0].message.content) || '');
  if (got2.length && got2.every(i => i >= 0 && i < n)) {
    log(`${u.name} 重问成功 -> ${got2.map(i => String.fromCharCode(65 + i)).join('')}`);
    return r2.json;
  }
  log(`${u.name} 重问仍越界，保留原回答`);
  return null;
}

// 401/402/403 = 对方账户问题，冷却一段时间再来，别每题都白打一次
function msToNextMidnightCST() {
  const now = Date.now();
  const cst = new Date(now + 8 * 3600e3);
  const next = Date.UTC(cst.getUTCFullYear(), cst.getUTCMonth(), cst.getUTCDate() + 1);
  return next - 8 * 3600e3 - now;
}

function markFail(u, status) {
  const name = u.name;
  const h = health.get(name);
  h.fail += 1;
  // 免费额度按天发的东西（魔搭魔粒）：429 就是今天没了，冷却到次日 0 点，别每题都去白打一次
  if (u.quotaCool === "midnight" && status === Number(u.quotaStatus || 429)) {
    const ms = msToNextMidnightCST() + 60e3;
    h.coolUntil = Date.now() + ms;
    log(name + " 额度耗尽（HTTP " + status + "），冷却到次日 0 点（" + Math.round(ms / 60000) + " 分钟后重试）");
    return;
  }
  if ([401, 402, 403, 404].includes(status)) {
    const sec = cfg.cooldownSec ?? 600;
    h.coolUntil = Date.now() + sec * 1000;
    log(`${name} 冷却 ${sec}s（HTTP ${status}）`);
  }
}

// ---------- 多模型投票：同一个问题让 3 个上游各答一次，取多数 ----------
// 实测（81 题，单选/多选/判断各 27）：单模型 flash 86.1%、workbuddy 93.9%、
// 三票多数 **96.3%**。所以考试/测验这种"一错就丢分"的场景值得多花两次调用。
function answerSig(content) {
  const s = String(content || '');
  let body = s;
  try {
    const j = JSON.parse(s);
    const v = (j && (j.Answer || j.answer));
    if (Array.isArray(v)) body = v.join('');
    else if (typeof v === 'string') body = v;
  } catch { /* 不是 JSON，直接看原文 */ }
  const up = body.toUpperCase();
  // 判断题：先认错误词（"不正确"里含"正确"），再认正确词
  if (/错误|不正确|不对|错|FALSE|×|✗/.test(up.slice(0, 20))) return 'F';
  if (/正确|对|TRUE|√|✓/.test(up.slice(0, 20))) return 'T';
  const ls = [...new Set((up.match(/[A-H]/g) || []))].sort().join('');
  return ls;
}

function byName(name) {
  return cfg.upstreams.find(u => u.name === name) || null;
}

async function voteChat(body, incomingHeaders) {
  const vcfg = cfg.vote || {};
  const arms = (vcfg.arms && vcfg.arms.length ? vcfg.arms : ['deepseek-paid', 'workbuddy-flash', 'deepseek-paid-pro'])
    .map(byName).filter(Boolean);
  const tb = byName(vcfg.tiebreak || 'deepseek-paid-pro');
  const t0 = Date.now();

  // 【关键】谁先到两票就立刻返回，不等慢的那一臂。
  // 实测 workbuddy 本地代理偶尔要 30~34 秒（timeoutMs 30s 会被硬切），
  // 而 deepseek 两臂都在 1~2 秒内答完 —— 干等第三票会让考试来不及。
  const got = [];
  const why = {};
  const decided = await new Promise((resolve) => {
    let settled = 0;
    let done = false;
    arms.forEach((u) => {
      callUpstream(u, body, incomingHeaders, false).catch(e => ({ ok: false, text: String(e) })).then((r) => {
        if (done) return;
        settled += 1;
        let sig = '';
        if (r && r.ok) {
          sig = answerSig((r.json.choices[0].message || {}).content || '');
          if (sig) got.push({ name: u.name, sig, json: r.json });
          else why[u.name] = 'empty';
        } else {
          why[u.name] = (r && (r.status || r.kind)) || 'err';
        }
        const tally = {};
        for (const v of got) tally[v.sig] = (tally[v.sig] || 0) + 1;
        const top = Object.entries(tally).sort((a, b) => b[1] - a[1])[0];
        if (top && top[1] >= 2) { done = true; resolve({ win: got.find(v => v.sig === top[0]), early: true }); return; }
        if (settled === arms.length) { done = true; resolve({ win: null, early: false }); }
      });
    });
  });

  let win = decided.win;
  let how = decided.early ? '两票一致' : '需裁决';

  if (!win && tb) {
    // 三票各不相同（或只有一票可用）：让最强的那个模型裁决
    const r = await callUpstream(tb, body, incomingHeaders, false);
    if (r.ok) {
      const sig = answerSig((r.json.choices[0].message || {}).content || '');
      if (sig) win = { name: tb.name, sig, json: r.json };
    }
  }
  if (!win && got.length) { win = got[0]; how = '单票兜底'; }

  const detail = arms.map(u => {
    const v = got.find(x => x.name === u.name);
    return `${u.name}=${v ? v.sig : 'FAIL(' + (why[u.name] || '?') + ')'}`;
  }).join(' ');
  if (!win) {
    log(`投票：三臂全失败（${detail}），回落到普通链路`);
    return null;
  }
  log(`投票 [${detail}] -> ${win.name}:${win.sig} ${how} ${Date.now() - t0}ms`);
  return { status: 200, json: win.json };
}

// ---------- 选项格式归一 ----------
// 考试卷把选项渲染成 "A. 文本"（带点），章节测验是 "A 文本"（不带点）。
// 同一模型、同一批题实测：带点 51/60=85%，不带点 54/60=90% —— 点号会吃掉 5 个点。
// 程序拼好的请求没法改，但中继可以：把行首的 "A." 改回 "A "。
function normalizeOptions(body) {
  let hit = 0;
  const msgs = (body.messages || []).map((m) => {
    if (m.role === 'system' || typeof m.content !== 'string') return m;
    if (!/选项/.test(m.content)) return m;
    const fixed = m.content.replace(/(^|\n)\s*([A-H])\s*[.、．)）]\s*(?=\S)/g, (s0, pre, L) => { hit += 1; return pre + L + ' '; });
    return fixed === m.content ? m : { ...m, content: fixed };
  });
  if (!hit) return body;
  return { ...body, messages: msgs };
}

async function handleChat(body, incomingHeaders) {
  const tried = [];
  const mode = currentMode();
  const origBody = body;
  if (cfg.normalizeOptions !== false) body = normalizeOptions(body);

  // vote 模式：只对「答题请求」投票（system 里带题型标记才算），别的一律走普通链路
  if (mode === 'vote') {
    const sys = ((body.messages || []).find(m => m.role === 'system') || {}).content || '';
    if (/单选题|多选题|判断题/.test(sys)) {
      const v = await voteChat(body, incomingHeaders);
      if (v) return v;
    }
  }

  for (const u of cfg.upstreams) {
    if (!modeOk(u, mode)) { tried.push(`${u.name}:模式不符(${u.mode})`); continue; }
    const h = health.get(u.name);
    if (h.coolUntil > Date.now()) { tried.push(`${u.name}:冷却中`); continue; }

    let r = await callUpstream(u, body, incomingHeaders, false);
    // 400 = 参数不认，剥掉扩展参数再试一次同一个上游
    if (!r.ok && r.status === 400) {
      log(`${u.name} 400，剥掉 ${STRIPPABLE.join('/')} 重试 -> ${sanitize(r.text)}`);
      r = await callUpstream(u, body, incomingHeaders, true);
    }

    if (r.ok) {
      if (cfg.letterGuard) {
        const fixed = await letterGuard(u, body, incomingHeaders, r.json);
        if (fixed) r.json = fixed;
      }
      h.ok += 1;
      // usage 也记下来：以后算钱、算单题 token 成本不用再靠均值反推
      const us = (r.json && r.json.usage) || {};
      const tk = us.prompt_tokens || us.input_tokens || us.completion_tokens || us.output_tokens
        ? ` tok=${us.prompt_tokens || us.input_tokens || 0}+${us.completion_tokens || us.output_tokens || 0}`
        : '';
      log(`${u.name} OK ${r.ms}ms model=${r.json.model || u.model || body.model}${tk}`);
      return { status: 200, json: r.json };
    }

    markFail(u, r.status);
    tried.push(`${u.name}:${r.status || r.kind}`);
    log(`${u.name} 失败 ${r.status || r.kind} ${r.ms}ms -> ${sanitize(r.text)}`);
    // 本地超时说明上游慢，继续下一个；不用重试同一个
  }
  log(`全部上游失败：${tried.join(' | ')}`);
  // 503 不在 (401,402,403) 里、正文也没有禁用词 -> 脚本只 warn，不会熔断
  return {
    status: 503,
    json: { error: { message: 'all upstreams failed', type: 'upstream_unavailable', detail: sanitize(tried.join(' | ')) } },
  };
}

const server = http.createServer((req, res) => {
  const send = (code, obj) => {
    const buf = Buffer.from(JSON.stringify(obj));
    res.writeHead(code, { 'content-type': 'application/json', 'content-length': buf.length });
    res.end(buf);
  };

  if (req.method === 'GET' && (req.url === '/health' || req.url === '/')) {
    const now = Date.now();
    return send(200, {
      ok: true,
      upstreams: cfg.upstreams.map(u => {
        const h = health.get(u.name);
        return { name: u.name, model: u.model || null, ok: h.ok, fail: h.fail, coolingSec: Math.max(0, Math.round((h.coolUntil - now) / 1000)) };
      }),
    });
  }

  if (req.method !== 'POST' || !req.url.startsWith('/v1/chat/completions')) {
    return send(404, { error: { message: 'not found' } });
  }

  const chunks = [];
  req.on('data', c => chunks.push(c));
  req.on('end', async () => {
    let body;
    try { body = JSON.parse(Buffer.concat(chunks).toString('utf8') || '{}'); }
    catch { return send(400, { error: { message: 'bad json body' } }); }

    try {
      const out = await handleChat(body, req.headers);
      send(out.status, out.json);
    } catch (e) {
      log(`未捕获异常：${e && e.message}`);
      send(503, { error: { message: 'proxy error', detail: sanitize(e && e.message) } });
    }
  });
});

// ---- CLI ----
if (process.argv.includes('--check')) {
  console.log(`配置：${CFG_PATH}`);
  cfg.upstreams.forEach((u, i) => {
    const k = u.key ? `key=${String(u.key).slice(0, 6)}…(${String(u.key).length}位)` : 'key=缺失';
    console.log(`  ${i + 1}. ${u.name.padEnd(14)} ${u.base}  model=${u.model || '(沿用请求里的)'} ${k} timeout=${u.timeoutMs}ms`);
  });
  console.log(`\n监听端口 ${cfg.port}；config.ini 应写 endpoint = http://127.0.0.1:${cfg.port}/v1`);
  process.exit(0);
}

if (process.argv.includes('--probe')) {
  const probe = { model: 'x', max_tokens: 1, messages: [{ role: 'user', content: 'hi' }] };
  for (const u of cfg.upstreams) {
    const r = await callUpstream(u, probe, {}, false);
    const tag = r.ok ? 'OK ' : 'FAIL';
    console.log(`${tag} ${u.name.padEnd(14)} ${r.status || r.kind} ${r.ms}ms ${r.ok ? '' : sanitize(r.text).slice(0, 120)}`);
  }
  process.exit(0);
}

server.listen(cfg.port, '127.0.0.1', () => {
  log(`ai-failover 已启动 http://127.0.0.1:${cfg.port}/v1  上游 ${cfg.upstreams.length} 个：` +
    cfg.upstreams.map(u => u.name).join(' -> '));
  log(`config.ini: endpoint = http://127.0.0.1:${cfg.port}/v1`);
});
