'use strict';
/* 网课控制台 前端：原生 JS，无构建、无 CDN（离线可用） */

const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => [...r.querySelectorAll(s)];
const api = async (p, opt) => {
  const r = await fetch(p, opt);
  try { return await r.json(); } catch { return { ok: false, msg: 'HTTP ' + r.status }; }
};
const esc = (s) => String(s ?? '').replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
const pct = (v, base) => Math.max(0, Math.min(100, base ? (v / base) * 100 : 0));
const num = (v, d = 1) => (v === null || v === undefined || v === '' ? '—' : Number(v).toFixed(d));

function toast(msg, kind = '') {
  const d = document.createElement('div');
  d.className = kind;
  d.textContent = msg;
  $('#toast').appendChild(d);
  setTimeout(() => { d.style.opacity = '0'; d.style.transition = 'opacity .3s'; }, 4200);
  setTimeout(() => d.remove(), 4700);
}

/* ── 路由 ── */
let page = 'dash';
const TITLES = { dash: '概览', courses: '课程与分数', log: '运行日志', videos: '视频进度', bank: '答案库', accounts: '账号', config: '参数配置', diag: '体检' };
function go(p) {
  page = p;
  $$('#nav a').forEach((a) => a.classList.toggle('on', a.dataset.page === p));
  $$('.page').forEach((s) => s.classList.toggle('on', s.id === 'p-' + p));
  $('#h-title').textContent = TITLES[p] || p;
  location.hash = p;
  if (p === 'log') renderLog(true);
  if (p === 'videos') renderVideos(true);
  if (p === 'bank') loadBank();
  if (p === 'accounts') loadAccounts().then(renderAccPage);
  if (p === 'config') loadConfig();
  if (p === 'diag') loadDiag();
  if (p === 'courses') loadAccounts().then(() => loadProgress(false));
}
$$('#nav a').forEach((a) => a.addEventListener('click', (e) => { e.preventDefault(); go(a.dataset.page); }));

/* ── 概览 ── */
let S = null;

function ring(value, label) {
  const r = 30, c = 2 * Math.PI * r, p = pct(value, 100);
  const color = p >= 90 ? 'var(--ok)' : p >= 60 ? 'var(--warn)' : 'var(--bad)';
  return `<div class="ring">
    <svg width="74" height="74"><circle cx="37" cy="37" r="${r}" fill="none" stroke="#1c212c" stroke-width="6"></circle>
      <circle cx="37" cy="37" r="${r}" fill="none" stroke="${color}" stroke-width="6" stroke-linecap="round"
        stroke-dasharray="${c}" stroke-dashoffset="${c * (1 - p / 100)}"></circle></svg>
    <div class="val">${num(value, 0)}<small>${label}</small></div></div>`;
}

function courseCard(c) {
  const total = c.score != null ? c.score : (c.percent || 0);
  const sub = `视频 ${num(c.video)} / 测验 ${num(c.quiz)} / 考试 ${num(c.exam)}`;
  const anomaly = c.anomaly ? `<div class="chip bad" style="margin-top:6px"><i></i><span>进度被清空，需网页复核</span></div>` : '';
  return `<div class="card">
    <div class="course">
      ${ring(c.percent || 0, '进度')}
      <div class="meta">
        <div class="name" title="${esc(c.title)}">${esc(c.title)}</div>
        <div class="sub">总分 <b style="color:var(--ink)">${num(total, 2)}</b> · ${sub}</div>
        <div class="bars">
          <div class="bar-row"><span>视频</span><div class="bar v"><i style="width:${pct(c.video, 30)}%"></i></div><b>${num(c.video, 1)}/30</b></div>
          <div class="bar-row"><span>测验</span><div class="bar q"><i style="width:${pct(c.quiz, 30)}%"></i></div><b>${num(c.quiz, 1)}/30</b></div>
          <div class="bar-row"><span>考试</span><div class="bar e"><i style="width:${pct(c.exam, 40)}%"></i></div><b>${num(c.exam, 1)}/40</b></div>
        </div>
        ${anomaly}
      </div>
    </div></div>`;
}

function renderDash() {
  if (!S) return;
  // 概览卡片跟随当前所选账号的进度，不再固定显示旧的全局 progress.json
  const cards = PROG ? (PROG.rows || []) : (S.courses || []);
  $('#course-cards').innerHTML = cards.length
    ? cards.map(courseCard).join('')
    : (PROG && PROG.loading
      ? `<div class="card empty">正在读取账号 ${esc(PROG.acc)} 的进度与分数…</div>`
      : '<div class="card empty">这个账号还没有分数数据，去「课程与分数」点一次「刷新分数」</div>');

  // 答题流水
  const c = S.log.counts || {};
  const rows = [
    ['答案库命中', c['答案库命中'] || 0, 'ok'],
    ['AI 作答', c['AI作答'] || 0, ''],
    ['题库链命中', c['题库链命中'] || 0, ''],
    ['随机兜底', c['随机兜底'] || 0, 'bad'],
    ['未匹配', c['未匹配'] || 0, 'warn'],
    ['测验提交', c['章节测验提交'] || 0, ''],
  ];
  const maxN = Math.max(1, ...rows.map((r) => r[1]));
  $('#d-answer').innerHTML = rows.map(([k, v, cls]) =>
    `<div class="row"><span class="k">${k}</span><div class="fill ${cls}"><i style="width:${(v / maxN) * 100}%"></i></div><span class="v">${v}</span></div>`).join('')
    + `<div class="row"><span class="k">日志行数</span><span class="v">${S.log.total}</span>
       <span class="k" style="margin-left:8px">错误</span><span class="v" style="color:${S.log.errors ? 'var(--bad)' : 'var(--ink-3)'}">${S.log.errors}</span></div>`;
  $('#d-log-sub').textContent = '本次服务启动以来';

  // 线路
  const rl = S.relay || {};
  const ms = rl.models || [];
  const total = ms.reduce((a, b) => a + b.n, 0) || 1;
  $('#d-relay').innerHTML = (ms.length ? ms.map((m) =>
    `<div class="row"><span class="k mono" style="font-size:11px">${esc(m.model)}</span>
      <div class="fill ok"><i style="width:${(m.n / total) * 100}%"></i></div><span class="v">${m.n}</span></div>`).join('')
    : '<div class="empty">近 30 分钟没有请求</div>')
    + `<div class="row"><span class="k">平均耗时</span><span class="v">${rl.avg_ms || 0} ms</span>
       <span class="k" style="margin-left:8px">失败</span><span class="v" style="color:${rl.fails ? 'var(--bad)' : 'var(--ink-3)'}">${rl.fails || 0}</span></div>`;
  $('#d-relay-hint').innerHTML = rl.alive
    ? `中继在线 · 模式 <b class="mono">${esc(rl.mode)}</b> · 端口 ${rl.port}。切线路走「开始刷课」，不用重启。`
    : `<span style="color:var(--bad)">中继 8787 没在监听</span> —— 答题会全部失败。双击 配置\\start-proxy.vbs 拉起。`;

  // 题库
  const qb = S.qbank || {};
  if (qb.ok) {
    const g = qb.grades || {};
    const order = [['correct', '已判对', 'ok'], ['wrong', '已判错', 'bad'], ['no-gold', '无金标', 'warn'], ['unreliable', '不可靠', 'warn'], ['未判', '待判分', '']];
    const tot = qb.total || 1;
    $('#d-qbank').innerHTML = `<div class="row"><span class="k">题目总数</span><span class="v">${qb.total}</span></div>`
      + order.filter(([k]) => g[k]).map(([k, label, cls]) =>
        `<div class="row"><span class="k">${label}</span><div class="fill ${cls}"><i style="width:${(g[k] / tot) * 100}%"></i></div><span class="v">${g[k]}</span></div>`).join('');
  } else {
    $('#d-qbank').innerHTML = '<div class="empty">读不到 监视/qbank.json</div>';
  }

  // 考试
  const ex = S.exams || [];
  $('#d-exam-sub').textContent = ex.length ? '最近 ' + ex.length + ' 场' : '';
  $('#d-exams').innerHTML = ex.length ? `<table><thead><tr><th>时间</th><th>课程</th><th>题数</th><th>命中</th><th>覆盖率</th></tr></thead><tbody>`
    + ex.map((e) => `<tr><td class="mono">${esc((e.time || e.start || '').slice(5, 16))}</td>
      <td>${esc((e.course || e.title || '').slice(0, 18))}</td>
      <td class="mono">${e.total ?? e.questions ?? '—'}</td>
      <td class="mono">${e.hit ?? e.hits ?? '—'}</td>
      <td class="mono">${e.cover ?? e.coverage ?? '—'}</td></tr>`).join('') + '</tbody></table>'
    : '<div class="empty">还没有考试记录</div>';

  // 顶栏
  const p = S.proc || {};
  $('#c-proc').className = 'chip ' + (p.running ? 'ok' : '');
  const q = S.queue || {};
  $('#c-proc').lastElementChild.textContent = p.running
    ? (q.running ? `排队 ${q.cur + 1}/${(q.items || []).length} · PID ${p.pid}` : `运行中 PID ${p.pid}`)
    : (q.running ? '切换账号中…' : '空闲');
  $('#c-relay').className = 'chip ' + (rl.alive ? 'ok' : 'bad');
  $('#c-relay').lastElementChild.textContent = rl.alive ? '中继在线' : '中继掉线';
  const modeName = { paid: '付费 ' + (rl.primary || '?'), free: '免费线路' }[rl.mode] || rl.mode || '?';
  // 线路卡上的模型名跟着中继配置走，别再写死
  const pb = document.querySelector('button[data-v="paid"]');
  if (pb && rl.primary && pb.dataset.model !== rl.primary) {
    pb.dataset.model = rl.primary;
    pb.innerHTML = '<b>付费 ' + rl.primary + '</b>' + (rl.primary_note || '');
  }
  $('#c-mode').className = 'chip ' + (rl.mode === 'paid' ? 'ok' : 'warn');
  $('#c-mode').lastElementChild.textContent = modeName;
  $('#btn-stop').disabled = !(p.running || q.running);
  $('#btn-quit').onclick = async () => {
  if (!confirm('停掉中继并关闭控制台？')) return;
  await post('/api/relay', { action: 'exit' });
  document.body.innerHTML = '<div style="padding:40px;font:16px system-ui;color:#a8b0c2">已退出，可以关掉这个窗口了。</div>';
};

$('#btn-start').textContent = (p.running || q.running) ? '运行中…' : '开始刷课';
  $('#f-tick').textContent = (S.now || '').slice(11);
  $('#nav-log').textContent = S.log.total;

  // 课程页表格
  renderScoreTable();
}

/* 状态轮询 */
async function pollState() {
  const s = await api('/api/state');
  if (s && s.ok) { S = s; renderDash(); renderSync(s.sync); }
}
setInterval(pollState, 3000);
pollState();

/* ── 日志 ── */
let logFilter = '';
function renderLog(force) {
  if (page !== 'log' && !force) return;
  api('/api/log?n=250').then((d) => {
    const box = $('#lg-box');
    if (!d.ok || !d.lines) return;
    const f = logFilter.trim();
    const quiet = $('#lg-quiet') && $('#lg-quiet').checked;
    // 「只看要点」：把每 2 秒刷一次的进度上报细节（Got rt / isPassed / 解码任务点）收起来
    const NOISE = /Got rt|isPassed|开始读取章节所有任务点|开始解码任务点列表|原始任务点列表/;
    let lines = quiet ? d.lines.filter((l) => !NOISE.test(l)) : d.lines;
    if (f) lines = lines.filter((l) => l.includes(f));
    const atBottom = box.scrollHeight - box.scrollTop - box.clientHeight < 60;
    box.innerHTML = lines.map((l) => {
      const cls = /ERROR|CRITICAL|Traceback/.test(l) ? 'err'
        : /命中|提交答题/.test(l) ? 'hit'
        : /AI大模型|题库链/.test(l) ? 'ai' : '';
      const m = l.match(/^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d\.\d+)/);
      const t = m ? `<span class="t">${m[1].slice(11, 19)}</span> ` : '';
      return `<div class="${cls}">${t}${esc(m ? l.slice(m[0].length).replace(/^\s*\|\s*\w+\s*\|/, '') : l)}</div>`;
    }).join('') || '<div class="empty">（无匹配行）</div>';
    if (force || atBottom) box.scrollTop = box.scrollHeight;
    $('#lg-sub').textContent = `chaoxing.log · 共 ${d.total} 行 · 错误 ${d.errors}`;
  });
}
setInterval(() => { if (page === 'log') renderLog(false); }, 2000);
$('#lg-filter').addEventListener('input', (e) => { logFilter = e.target.value; renderLog(true); });
$('#lg-quiet').addEventListener('change', () => renderLog(true));
$('#btn-lg-clear').addEventListener('click', () => { $('#lg-box').innerHTML = ''; });

/* ── 视频进度 ── */
function mmss(sec) {
  sec = Math.max(0, Math.round(sec || 0));
  const m = Math.floor(sec / 60), s2 = sec % 60;
  return m + ':' + String(s2).padStart(2, '0');
}

let VD = null;
function renderVideos(force) {
  if (page !== 'videos' && !force) return;
  api('/api/videos').then((d) => {
    if (!d || !d.ok) return;
    VD = d;
    const box = $('#vd-list');
    const rows = d.rows || [];
    if (!rows.length) {
      box.innerHTML = '<div class="empty">还没有视频记录（日志里没看到「开始任务」）</div>';
      $('#vd-sub').textContent = 'chaoxing.log · 0 个视频';
      $('#vd-pill').textContent = '空闲';
      return;
    }
    box.innerHTML = rows.map((r) => {
      const cls = r.state === '完成' ? 'done' : 'live';
      const tail = r.state === '完成'
        ? `已完成 · ${mmss(r.dur)}`
        : `剩 ${mmss(r.left)} · ${mmss(r.cur)}/${mmss(r.dur)}`;
      return `<div class="vrow ${cls}">
        <div class="vname" title="${esc(r.name)}">${esc(r.name)}</div>
        <div class="vbar"><i style="width:${Math.min(100, r.pct)}%"></i></div>
        <div class="vpct">${r.pct.toFixed(0)}%</div>
        <div class="vtail">${tail}</div>
      </div>`;
    }).join('');
    $('#vd-sub').textContent = `chaoxing.log · 完成 ${d.done}/${d.total} · 倍率 ${d.speed}x`;
    const pill = $('#vd-pill');
    pill.textContent = d.running ? `在刷 · ${d.done}/${d.total} 完成` : `未运行 · ${d.done}/${d.total} 完成`;
    pill.className = 'pill' + (d.running ? ' on' : '');
  });
}
setInterval(() => { if (page === 'videos') renderVideos(false); }, 2000);
$('#nav-videos');

/* ── 账号 / 课程 ── */
let ACCS = [];          // config [accounts] 每行：{index, phone, pwd}
let EXE_NAMES = {};     // 探测到的平台昵称 {index: "184****89"}
let ACC_SHOW = false;   // 账号页是否显示明文密码
const ACC_KEY = 'chaoxing_console_account_v2';

function maskPhone(p) {
  p = String(p || '');
  return p.length >= 7 ? p.slice(0, 3) + '****' + p.slice(-2) : p;
}

async function loadAccounts(probe) {
  const d = await api('/api/accounts' + (probe ? '?probe=1' : ''));
  ACCS = (d.cfg && d.cfg.rows) || [];
  EXE_NAMES = {};
  (d.rows || []).forEach((r) => { EXE_NAMES[r.index] = r.name; });
  // 没探测昵称时用 config 里的手机号（打码）建下拉，别空着
  const list = (d.rows || []).length ? d.rows
    : ((d.cfg && d.cfg.rows) || []).map((r) => ({ index: r.index, name: maskPhone(r.phone) }));
  const opts = '<option value="0">最近一次读取的分数</option>'
    + list.map((r) => `<option value="${r.index}">[${r.index}] ${esc(r.name)}</option>`).join('');
  // 先记住原来选的账号，再重建下拉。以前先 innerHTML 再读 value，值永远被重置成
  // 第一项「0 / 最近一次读取」，于是每次进页面都变成看旧的全局快照。
  const sel = $('#acc');
  const before = sel ? sel.value : '';
  let saved = '';
  try { saved = localStorage.getItem(ACC_KEY) || ''; } catch { saved = ''; }
  $('#acc').innerHTML = opts;
  const prefer = before || saved;
  const has = (v) => v && $$('#acc option').some((o) => o.value === v);
  // 没有用户主动选过的账号时，默认看「最近一次读取的分数」；
  // 后端会从各账号快照里挑最新的，而不是退回旧的全局 progress.json。
  const keep = has(prefer) ? prefer : (has(saved) ? saved : '0');
  $('#acc').value = keep;
  renderModalAccounts();
  if (page === 'accounts') renderAccPage();
}

function accSelected() {
  return $$('#m-accs input:checked').map((i) => Number(i.value));
}

function renderModalAccounts() {
  const box = $('#m-accs');
  if (!box) return;
  if (!ACCS.length) {
    box.innerHTML = '<div class="empty">账号表是空的，去「账号」页加一组</div>';
    return;
  }
  const keep = accSelected().filter((v) => ACCS.some((r) => r.index === v));
  if (!box.dataset.bound) {
    box.dataset.bound = '1';
    box.addEventListener('change', (e) => { if (e.target && e.target.type === 'checkbox') loadModalCourses(true); });
  }
  // 第一次打开弹窗时跟随分数页当前选的账号；不再写死默认勾 4 号。
  const cur = $('#acc') ? $('#acc').value : '';
  const fallback = (cur && cur !== '0' && ACCS.some((r) => String(r.index) === cur))
    ? Number(cur) : ACCS[0].index;
  box.innerHTML = ACCS.map((r) => {
    const on = keep.length ? keep.includes(r.index) : r.index === fallback;
    return `<label><input type="checkbox" value="${r.index}"${on ? ' checked' : ''}>
      <span>[${r.index}] ${esc(r.phone)}</span>
      <span class="mono" style="margin-left:auto;color:var(--ink-3);font-size:10.5px">${r.pwd ? r.pwd.length + ' 位密码' : '空密码'}</span></label>`;
  }).join('');
}

function reloadCoursesForAcc() {
  loadModalCourses(true);
}

/* 账号页 */
function renderAccPage() {
  const box = $('#acc-list');
  if (!box) return;
  if (!ACCS.length) {
    box.innerHTML = '<div class="empty">还没有账号</div>';
    return;
  }
  const hasName = Object.keys(EXE_NAMES).length > 0;
  box.innerHTML = `<table><thead><tr><th style="width:52px">序号</th><th>手机号</th><th>密码</th>`
    + (hasName ? '<th>平台昵称</th>' : '')
    + `<th style="width:110px"></th></tr></thead><tbody>`
    + ACCS.map((r, i) => `<tr>
      <td class="mono" style="color:var(--ink-3)">${r.index}</td>
      <td><input type="text" class="acc-ph" data-i="${i}" value="${esc(r.phone)}"></td>
      <td><input type="${ACC_SHOW ? 'text' : 'password'}" class="acc-pw" data-i="${i}" data-orig="${esc(r.pwd)}" value="${ACC_SHOW ? esc(r.pwd) : ''}" placeholder="${ACC_SHOW ? '' : (r.pwd ? '已保存，点「显示密码」查看' : '（空密码）')}"></td>`
      + (hasName ? `<td style="color:var(--ink-2)">${esc(EXE_NAMES[r.index] || '—')}</td>` : '')
      + `<td><button class="btn sm" data-del="${i}">删除</button></td></tr>`).join('')
    + '</tbody></table>';
  $$('#acc-list button[data-del]').forEach((b) => b.addEventListener('click', () => {
    ACCS.splice(Number(b.dataset.del), 1);
    ACCS.forEach((r, i) => { r.index = i + 1; });
    renderAccPage();
  }));
  $$('#acc-list input').forEach((i) => i.addEventListener('input', () => {
    const idx = Number(i.dataset.i);
    if (!ACCS[idx]) return;
    if (i.classList.contains('acc-ph')) ACCS[idx].phone = i.value.trim();
    else {
      i.dataset.dirty = '1';
      ACCS[idx].pwd = i.value;
    }
  }));
  const eye = $('#btn-acc-eye');
  if (eye) eye.textContent = ACC_SHOW ? '隐藏密码' : '显示密码';
}

let PROG = null;   // 当前展示的分数（按账号）
let PROG_SEQ = 0;  // 换账号时丢弃上一账号的慢回包，避免串号
let MODAL_SEQ = 0; // 拉取课程同理：快速切账号时丢弃旧账号的慢回包

async function loadProgress(force) {
  const acc = $('#acc') ? ($('#acc').value || '0') : '0';
  const seq = ++PROG_SEQ;
  const sel = $('#acc');
  const btn = $('#btn-refresh');
  if (force && acc === '0') {
    // 「最近一次读取」不是一个真账号，去平台登录会登成默认账号，只读本地快照
    const d0 = await api('/api/progress?account=0');
    if (seq === PROG_SEQ && d0 && d0.ok) {
      PROG = { rows: d0.rows || [], file: d0.file || '', at: d0.at || '', acc: '0' };
      renderScoreTable();
    }
    toast('先在下拉里选一个账号，再刷新分数');
    return;
  }
  if (force) {
    // 正在刷的账号不能再去平台登录一次，否则会把刷课进程的会话顶掉（Cannot get uid）
    const b = await api('/api/busy').catch(() => null);
    if (b && b.ok && b.running && b.account && String(b.account) === String(acc)) {
      toast(`账号 ${acc} 正在刷课，先读本地快照（手动点「刷新分数」可以强制去平台读）`, 'bad');
      const dd = await api('/api/progress?account=' + encodeURIComponent(acc));
      if (seq === PROG_SEQ && dd && dd.ok) {
        PROG = { rows: dd.rows || [], file: dd.file || '', at: dd.at || '', acc: acc };
        renderScoreTable();
      }
      return;
    }
    // 切换账号/点刷新都会走这里：先占位，再真去平台读
    if (sel) sel.disabled = true;
    if (btn) { btn.disabled = true; btn.dataset.old = btn.textContent; btn.textContent = '读取中…'; }
    // 先清掉上一个账号的表格，避免读取期间把别人的分数当成当前账号
    PROG = { rows: [], file: '', at: '', acc: acc, loading: true };
    renderScoreTable();
    if (S) renderDash();
    toast('正在登录平台读分数，约 5~20 秒…');
    let refreshErr = '';
    try {
      const r = await api('/api/refresh', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ what: 'progress', account: acc }),
      });
      if (seq !== PROG_SEQ) return;            // 期间又换了账号，这次结果作废
      if (!r.ok) refreshErr = (r.msg || '平台读取失败').slice(0, 120);
    } catch (e) {
      if (seq !== PROG_SEQ) return;
      refreshErr = '请求失败：' + String((e && e.message) || e).slice(0, 100);
    } finally {
      if (seq === PROG_SEQ) {
        if (sel) sel.disabled = false;
        if (btn) { btn.disabled = false; btn.textContent = btn.dataset.old || '刷新分数'; }
      }
    }
    if (refreshErr) toast('刷新失败：' + refreshErr + '（显示本地旧快照）', 'bad');
    loadProgress.staleMsg = refreshErr;
  }
  let d = null;
  try { d = await api('/api/progress?account=' + encodeURIComponent(acc)); } catch { d = null; }
  if (seq !== PROG_SEQ) return;
  if (!d || !d.ok) {
    PROG = { rows: [], file: '', at: '', acc: acc, error: '读取本地快照失败' };
    renderScoreTable();
    if (S) renderDash();
    toast('读分数失败', 'bad');
    return;
  }
  PROG = { rows: d.rows || [], file: d.file || '', at: d.at || '', acc: acc, staleMsg: loadProgress.staleMsg || '' };
  loadProgress.staleMsg = '';
  renderScoreTable();
  if (S) renderDash();
}

function renderScoreTable() {
  if (!S) return;
  const src = PROG ? (PROG.rows || []) : [];
  const cs = src || [];
  if (PROG && PROG.loading) {
    $('#s-table').innerHTML = `<div class="empty">正在从平台读取账号 ${esc(PROG.acc)} 的进度与分数，请稍候…</div>`;
    $('#s-sub').textContent = `账号 ${PROG.acc} · 正在读取…`;
    return;
  }
  $('#s-table').innerHTML = cs.length ? `<table><thead><tr>
    <th>课程</th><th>进度</th><th>总分</th><th>视频</th><th>测验</th><th>考试</th><th>缺口</th><th></th></tr></thead><tbody>`
    + cs.map((c) => {
      const hasScore = c.score !== null && c.score !== undefined && c.score !== '';
      const sc = hasScore ? Number(c.score) : null;
      const gap = sc == null ? null : 90 - sc;
      const scoreColor = sc == null ? 'var(--ink-3)' : sc >= 90 ? 'var(--ok)' : sc >= 80 ? 'var(--warn)' : 'var(--bad)';
      return `<tr><td title="${esc(c.title)}">${esc((c.title || '').slice(0, 24))}</td>
        <td class="mono">${num(c.percent, 0)}%</td>
        <td class="mono" style="color:${scoreColor};font-weight:600">${num(sc, 2)}</td>
        <td class="mono">${num(c.video)}</td><td class="mono">${num(c.quiz)}</td><td class="mono">${num(c.exam)}</td>
        <td class="mono" style="color:var(--ink-3)">${gap == null ? '—' : (gap > 0 ? '-' + gap.toFixed(2) : '达标')}</td>
        <td>${c.courseId ? `<button class="btn sm" data-cid="${esc(c.courseId)}">刷这门</button>` : ''}</td></tr>`;
    }).join('') + '</tbody></table>' : '<div class="empty">这个账号还没有分数记录，点「刷新分数」读一次</div>';
  const who = PROG && PROG.acc && PROG.acc !== '0' ? `账号 ${PROG.acc}` : '最近一次读取';
  const from = PROG ? PROG.file : 'progress.json';
  const stale = PROG && PROG.staleMsg ? ` · 刷新失败，显示本地旧快照（${PROG.staleMsg}）` : '';
  $('#s-sub').textContent = (PROG && PROG.error)
    ? `账号 ${PROG.acc} · ${PROG.error}`
    : `来自 监视/${from || '—'} · ${who} · 最近更新 ${(PROG ? PROG.at : S.now) || '—'}${stale}`.trim();
  $$('#s-table button[data-cid]').forEach((b) => b.addEventListener('click', () => {
    openStart();
    setTimeout(() => {
      const cb = $$('#m-courses input').find((x) => x.value === b.dataset.cid);
      if (cb) cb.checked = true;
    }, 400);
  }));
}

// 换账号 → 自动去平台读这个账号的最新分数（progress_<N>.json 各存一份，互不覆盖）
  if ($('#acc')) $('#acc').addEventListener('change', () => {
    // 只有用户手动切换才记住选择，程序初始化不要覆盖上一次的真实选择。
    try { localStorage.setItem(ACC_KEY, $('#acc').value || '0'); } catch { /* 隐私模式忽略 */ }
    loadProgress(true);
  });
$('#btn-refresh').addEventListener('click', () => loadProgress(true));

/* ── 答案库 ── */
function renderSync(sy) {
  const box = $('#bk-sync-state');
  if (!box || !sy) return;
  box.textContent = `${sy.pending} 题待判 · ${sy.on ? '自动开' : '自动关'}`
    + (sy.running ? ' · 正在跑' : (sy.nextIn ? ` · 下次 ${Math.ceil(sy.nextIn / 60)} 分钟后` : ''));
  $('#bk-sync-msg').textContent = (sy.lastAt ? `上次 ${sy.lastAt}：` : '') + (sy.msg || '');
  const on = $('#bk-auto-on');
  if (on && document.activeElement !== on) on.checked = !!sy.on;
}
$('#btn-bk-sync').addEventListener('click', async () => {
  const d = await api('/api/bank/sync', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ limit: 40 }) });
  toast(d.msg || '已开始', d.ok ? 'ok' : 'warn');
  pollState();
});
$('#bk-auto-on').addEventListener('change', async (e) => {
  const d = await api('/api/bank/auto', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ on: e.target.checked }) });
  toast(d.msg || '已更新', d.ok ? 'ok' : 'bad');
  renderSync(d.sync);
});

async function loadBank() {
  const q = $('#bk-q').value.trim();
  const d = await api('/api/bank?limit=60&q=' + encodeURIComponent(q));
  $('#bk-total').textContent = `库内 ${d.questions || 0} 道题 / ${d.total || 0} 条键`;
  $('#bk-list').innerHTML = (d.items || []).length
    ? `<table><thead><tr><th>题干</th><th style="width:30%">答案</th><th style="width:56px">写法</th></tr></thead><tbody>`
      + d.items.map((i) => `<tr><td title="${esc(i.title)}">${esc(i.title.slice(0, 46))}</td>
        <td class="mono" style="color:var(--ok);white-space:pre-wrap">${esc(i.answer)}</td>
        <td class="mono" style="color:var(--ink-3);text-align:center">${i.variants || 1}</td></tr>`).join('')
      + '</tbody></table><div class="hint" style="margin-top:8px">只显示前 60 道题（同一题干可能有多条键，第三列是写了几种说法）。</div>'
    : '<div class="empty">没有匹配的题</div>';
}
$('#btn-bk').addEventListener('click', loadBank);
$('#bk-q').addEventListener('keydown', (e) => { if (e.key === 'Enter') loadBank(); });
$('#btn-bk-add').addEventListener('click', async () => {
  const title = $('#bk-title').value.trim(), answer = $('#bk-answer').value.trim();
  const d = await api('/api/bank', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ title, answer }) });
  toast(d.msg || '已保存', d.ok ? 'ok' : 'bad');
  if (d.ok) { $('#bk-title').value = ''; $('#bk-answer').value = ''; loadBank(); }
});

/* ── 配置 ── */
const CFG_LABEL = {
  jobs: '并发线程 jobs', speed: '倍速 speed', cover_rate: '提交覆盖率 cover_rate',
  endpoint: 'AI 接口 endpoint', model: '模型名 model', provider_order: '取答案顺序',
  submit: '提交答案 submit', thinking: '思考模式 thinking',
  reasoning_effort: '思考强度', multi_choice_mode: '多选策略',
  ai_answer_style: '答案风格', min_interval_seconds: '最小间隔(秒)',
  exam_gate_wait: '等交卷门(秒)', exam_take_max: '考试次数上限', video_speed: '视频倍速',
};
async function loadConfig() {
  const d = await api('/api/config');
  if (!d.ok) return toast('读配置失败：' + d.msg, 'bad');
  const keys = d.editable.filter((k) => d.values[k] !== undefined);
  $('#cfg-form').innerHTML = keys.map((k) => `<label class="field">
    <span>${CFG_LABEL[k] || k}</span>
    <input type="text" data-k="${k}" value="${esc(d.values[k])}"></label>`).join('');
}
$('#btn-cfg-save').addEventListener('click', async () => {
  const pairs = {};
  $$('#cfg-form input').forEach((i) => { pairs[i.dataset.k] = i.value.trim(); });
  const d = await api('/api/config', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(pairs) });
  toast(d.msg || '已保存', d.ok ? 'ok' : 'bad');
});

/* ── 体检 ── */
async function loadDiag() {
  const d = await api('/api/diag');
  $('#dg-list').innerHTML = (d.checks || []).map((c) =>
    `<div class="row"><span class="k" style="width:96px">${esc(c.name)}</span>
      <span class="chip ${c.ok ? 'ok' : 'bad'}" style="padding:2px 8px"><i></i><span>${c.ok ? 'OK' : '异常'}</span></span>
      <span class="v" style="margin-left:auto;color:var(--ink-2);font-size:11px">${esc(c.detail)}</span></div>`).join('');
  const r = d.relay || {};
  $('#dg-relay').innerHTML = `<span>端口</span><b>${r.port} ${r.alive ? '在线' : '离线'}</b>
    <span>模式</span><b>${esc(r.mode)}</b>
    <span>近 30 分钟</span><b>${(r.models || []).map((m) => m.model + '×' + m.n).join(' · ') || '无请求'}</b>
    <span>平均耗时</span><b>${r.avg_ms || 0} ms</b>
    <span>失败</span><b>${r.fails || 0}</b>`;
}
$('#btn-diag').addEventListener('click', loadDiag);

/* ── 开始弹窗 ── */
let mMode = 'study', mSrc = 'paid';
function syncSubmitOpt() {
  const exam = mMode === 'exam' || mMode === 'study+exam';
  const cb = $('#m-submit');
  cb.disabled = !exam;
  $('#m-submit-wrap').style.opacity = exam ? '1' : '.5';
  $('#m-submit-wrap').style.cursor = exam ? 'pointer' : 'default';
}
syncSubmitOpt();
function openStart() {
  $('#mask').classList.add('on');
  if (!ACCS.length) loadAccounts().then(() => loadModalCourses());
  else { renderModalAccounts(); loadModalCourses(); }
}
$('#btn-m-acc-all').addEventListener('click', () => {
  const all = $$('#m-accs input');
  const on = !all.every((i) => i.checked);
  all.forEach((i) => { i.checked = on; });
  loadModalCourses(true);
});
$('#btn-start').addEventListener('click', openStart);
$('#m-cancel').addEventListener('click', () => $('#mask').classList.remove('on'));
$('#mask').addEventListener('click', (e) => { if (e.target.id === 'mask') $('#mask').classList.remove('on'); });
$$('#seg-mode button').forEach((b) => b.addEventListener('click', () => {
  mMode = b.dataset.v;
  $$('#seg-mode button').forEach((x) => x.classList.toggle('on', x === b));
  syncSubmitOpt();
}));
$$('#seg-src button').forEach((b) => b.addEventListener('click', () => {
  mSrc = b.dataset.v;
  $$('#seg-src button').forEach((x) => x.classList.toggle('on', x === b));
}));
async function loadModalCourses(force) {
  const seq = ++MODAL_SEQ;
  const sel = accSelected();
  if (!sel.length) {
    $('#m-courses').innerHTML = '<div class="empty">先勾选至少一个账号，再拉取课程</div>';
    return;
  }
  const acc = String(sel[0]);
  $('#m-courses').innerHTML = '<div class="empty">正在读取…</div>';
  const d = await api(`/api/courses?account=${encodeURIComponent(acc)}${force ? '&force=1' : ''}`);
  if (seq !== MODAL_SEQ) return;   // 期间又换了账号，旧回包不能覆盖新列表
  const rows = d.rows || [];
  $('#m-courses').innerHTML = rows.length
    ? rows.map((r) => {
        const pct = (r.percent === null || r.percent === undefined) ? '—' : r.percent + '%';
        const sc = (r.score === null || r.score === undefined) ? '—' : Number(r.score).toFixed(2);
        const pc = (typeof r.percent === 'number' && r.percent >= 100) ? 'var(--ok)'
                 : (typeof r.percent === 'number' && r.percent > 0) ? 'var(--warn)' : 'var(--ink-3)';
        const scol = (typeof r.score === 'number' && r.score >= 90) ? 'var(--ok)'
                 : (typeof r.score === 'number' && r.score > 0) ? 'var(--warn)' : 'var(--ink-3)';
        return `<label><input type="checkbox" value="${esc(r.courseId)}">
          <span style="flex:1">${esc(r.title)}</span>
          <span class="mono" style="color:${pc};font-size:11px;min-width:44px;text-align:right">${pct}</span>
          <span class="mono" style="color:${scol};font-size:11px;min-width:52px;text-align:right">${sc}</span>
          <span class="mono" style="color:var(--ink-3);font-size:10px;min-width:74px;text-align:right">${esc(r.courseId)}</span></label>`;
      }).join('')
    : `<div class="empty">没读到课程<br><span class="mono" style="font-size:10px">${esc((d.raw || '').slice(-300))}</span></div>`;
}

$('#btn-m-load').addEventListener('click', () => loadModalCourses(true));
$('#m-go').addEventListener('click', async () => {
  const ids = $$('#m-courses input:checked').map((i) => i.value);
  const accounts = accSelected();
  if (!accounts.length) { toast('至少勾一个账号', 'bad'); return; }
  const body = {
    mode: mMode, source: mSrc, submit: $('#m-submit').checked,
    ids, accounts, jobs: Number($('#m-jobs').value) || 4,
  };
  $('#m-go').disabled = true;
  const d = await api('/api/start', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
  $('#m-go').disabled = false;
  if (d.ok) {
    $('#mask').classList.remove('on');
    toast(d.cmd ? d.msg + ' — ' + d.cmd : (d.msg || '已开始'), 'ok');
    setTimeout(pollState, 1500);
  } else toast(d.msg || '启动失败', 'bad');
});
$('#btn-stop').addEventListener('click', async () => {
  const d = await api('/api/stop', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' });
  toast(d.msg || '已停止', d.ok ? 'ok' : 'bad');
  pollState();
});

/* 账号页操作 */
$('#btn-acc-reload').addEventListener('click', () => loadAccounts().then(() => toast('已重新读取', 'ok')));
$('#btn-acc-probe').addEventListener('click', async () => {
  const b = $('#btn-acc-probe');
  const txt = b.textContent;
  b.disabled = true;
  b.textContent = '登录探测中（约 30~90 秒）…';
  await loadAccounts(true);
  b.disabled = false;
  b.textContent = txt;
  toast(Object.keys(EXE_NAMES).length ? '已拿到平台昵称' : '没探测到（可能登录失败）',
        Object.keys(EXE_NAMES).length ? 'ok' : 'warn');
});
$('#btn-acc-eye').addEventListener('click', () => {
  collectAccInputs();
  ACC_SHOW = !ACC_SHOW;
  renderAccPage();
});
function collectAccInputs() {
  $$('#acc-list input').forEach((i) => {
    const idx = Number(i.dataset.i);
    if (!ACCS[idx]) return;
    if (i.classList.contains('acc-ph')) ACCS[idx].phone = i.value.trim();
    else if (i.dataset.dirty === '1') ACCS[idx].pwd = i.value;
    else if (ACC_SHOW && i.value !== i.dataset.orig) ACCS[idx].pwd = i.value;
  });
}
$('#btn-acc-add').addEventListener('click', () => {
  const ph = $('#acc-new-phone').value.trim();
  const pw = $('#acc-new-pwd').value;
  if (!/^\d{6,15}$/.test(ph)) { toast('手机号格式不对', 'bad'); return; }
  if (ACCS.some((r) => r.phone === ph)) { toast('这组账号已经在表里了', 'bad'); return; }
  ACCS.push({ index: ACCS.length + 1, phone: ph, pwd: pw });
  $('#acc-new-phone').value = '';
  $('#acc-new-pwd').value = '';
  renderAccPage();
  toast('已加进列表，记得点「保存」', 'ok');
});
$('#btn-acc-save').addEventListener('click', async () => {
  collectAccInputs();
  if (!ACCS.length) { toast('至少要留一组', 'bad'); return; }
  $('#btn-acc-save').disabled = true;
  const d = await api('/api/accounts', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ op: 'save', rows: ACCS.map((r) => ({ phone: r.phone, pwd: r.pwd })) }),
  });
  $('#btn-acc-save').disabled = false;
  toast(d.msg || (d.ok ? '已保存' : '保存失败'), d.ok ? 'ok' : 'bad');
  if (d.ok) loadAccounts().then(() => loadProgress(false));
});

/* 启动时按 hash 定位；?start=1 直接弹出「开始刷课」 */
loadAccounts().then(() => {
  if (location.hash) go(location.hash.slice(1));
  loadProgress(false);
  if (/[?&]start=1/.test(location.search)) openStart();
});
