// 答题质量 A/B 实测：用本地 916 道已缓存题目，比对两个上游的作答一致性
// 用法：node quality-ab.mjs [题数] [--verbose]
// 不写死任何 key，全部从 ai-failover.json 读
import fs from 'node:fs';
import path from 'node:path';

const DIR = path.resolve('E:/system/Desktop/网课');
const N = Number(process.argv[2] || 30);
const VERBOSE = process.argv.includes('--verbose');

const cache = JSON.parse(fs.readFileSync(path.join(DIR, 'cache.json'), 'utf8'));
const _cfg = JSON.parse(fs.readFileSync(path.join(DIR, '工具脚本', 'ai-failover.json'), 'utf8'));
const upstreams = Array.isArray(_cfg) ? _cfg : (_cfg.upstreams || []);
const byName = Object.fromEntries(upstreams.map(u => [u.name, u]));

// 与 answer.py letter 模式完全一致的 system 提示词（单选）
const SYS_SINGLE =
  '本题为单选题，你只能选择一个选项。请根据题目和选项回答问题，' +
  '只填写正确选项前面的那个大写字母，以json格式输出，' +
  '示例回答：{"Answer": ["A"]}。' +
  '除此之外不要输出任何多余的内容，也不要使用MD语法。';

const LETTERS = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ';

/** cache 的键是 "题干||选项文本"，值是 "A选项内容" */
function parseEntry(key, value) {
  const [title, optBlock = ''] = key.split('||');
  const opts = optBlock.split('\n').map(s => s.trim()).filter(Boolean);
  const letter = String(value || '').trim().charAt(0).toUpperCase();
  return { title: title.trim(), opts, gold: LETTERS.includes(letter) ? letter : null };
}

/** 均匀抽样，可复现 */
function sample(arr, n) {
  const step = Math.max(1, Math.floor(arr.length / n));
  const out = [];
  for (let i = 0; i < arr.length && out.length < n; i += step) out.push(arr[i]);
  return out;
}

function parseAnswer(text) {
  const t = String(text || '');
  const m = t.match(/"Answer"\s*:\s*\[([^\]]*)\]/i);
  const zone = m ? m[1] : t;
  const letters = (zone.toUpperCase().match(/[A-Z]/g) || []);
  return letters.length ? letters[0] : null;
}

async function callOnce(up, sys, user, signal) {
  const url = up.base.replace(/\/$/, '') + '/chat/completions';
  const headers = { 'Content-Type': 'application/json' };
  if (up.name === 'opencode-go') headers['x-opencode-session'] = 'quality-ab-' + Date.now();
  if (up.key) headers['Authorization'] = 'Bearer ' + up.key;
  const t0 = Date.now();
  const res = await fetch(url, {
    method: 'POST',
    headers,
    body: JSON.stringify({
      model: up.model,
      messages: [{ role: 'system', content: sys }, { role: 'user', content: user }],
      max_tokens: 1024,
      temperature: 0.3,
    }),
    signal,
  });
  const ms = Date.now() - t0;
  const body = await res.text();
  if (!res.ok) return { ok: false, status: res.status, ms, err: body.slice(0, 120) };
  const j = JSON.parse(body);
  const content = j.choices?.[0]?.message?.content ?? '';
  return { ok: true, status: res.status, ms, content, letter: parseAnswer(content), usage: j.usage };
}

const items = sample(Object.entries(cache), N).map(([k, v]) => parseEntry(k, v)).filter(x => x.opts.length >= 2);

const A = byName['zhipu-flash'] || { name: 'zhipu-flash', base: 'https://open.bigmodel.cn/api/paas/v4', model: 'glm-4-flash-250414', key: byName.zhipu?.key };
const B = byName['opencode-go'];

console.log(`样本 ${items.length} 题  A=${A.model}  B=${B.model}\n`);

const rows = [];
for (const [i, it] of items.entries()) {
  const optBlock = it.opts.map((o, k) => `${LETTERS[k]}. ${o}`).join('\n');
  const user = `题目：${it.title}\n选项：${optBlock}`;
  const [ra, rb] = await Promise.all([
    callOnce(A, SYS_SINGLE, user, AbortSignal.timeout(30000)).catch(e => ({ ok: false, err: String(e).slice(0, 80), ms: 0 })),
    callOnce(B, SYS_SINGLE, user, AbortSignal.timeout(90000)).catch(e => ({ ok: false, err: String(e).slice(0, 80), ms: 0 })),
  ]);
  const row = { i: i + 1, gold: it.gold, a: ra.letter || null, b: rb.letter || null, msA: ra.ms, msB: rb.ms, okA: !!ra.ok, okB: !!rb.ok };
  rows.push(row);
  if (VERBOSE) {
    console.log(`#${String(row.i).padStart(2)} 金标=${row.gold}  A=${row.a ?? (ra.err || 'X')}(${row.msA}ms)  B=${row.b ?? (rb.err || 'X')}(${row.msB}ms)  ${row.a === row.b ? '同' : '★分歧'}`);
  }
  await new Promise(r => setTimeout(r, 200));
}

const both = rows.filter(r => r.a && r.b);
const agree = both.filter(r => r.a === r.b).length;
const withGold = rows.filter(r => r.gold);
const accA = withGold.filter(r => r.a === r.gold).length;
const accB = withGold.filter(r => r.b === r.gold).length;
const med = a => { const s = [...a].sort((x, y) => x - y); return s.length ? s[Math.floor(s.length / 2)] : 0; };

console.log('\n===== 汇总 =====');
console.log(`两边都答出：${both.length}/${rows.length}`);
console.log(`一致率：${agree}/${both.length} = ${(agree / both.length * 100).toFixed(1)}%`);
if (withGold.length) {
  console.log(`对缓存金标准确率：A ${accA}/${withGold.length} = ${(accA / withGold.length * 100).toFixed(1)}%  |  B ${accB}/${withGold.length} = ${(accB / withGold.length * 100).toFixed(1)}%`);
}
console.log(`耗时中位数：A ${med(rows.map(r => r.msA))}ms  |  B ${med(rows.map(r => r.msB))}ms`);
console.log(`失败：A ${rows.filter(r => !r.okA).length}  B ${rows.filter(r => !r.okB).length}`);

const diff = both.filter(r => r.a !== r.b);
if (diff.length) {
  console.log(`\n分歧 ${diff.length} 题：`);
  for (const r of diff) console.log(`  #${r.i}  金标=${r.gold}  A=${r.a}  B=${r.b}`);
}
