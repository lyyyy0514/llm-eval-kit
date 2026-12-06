/* 核验台前端逻辑：无框架、无外链，全部本地渲染 */
'use strict';

const S = { mats: [], payload: null, tab: 'overview', statutes: [] };
const $ = (s) => document.querySelector(s);
const el = (t, c, h) => { const n = document.createElement(t); if (c) n.className = c; if (h != null) n.innerHTML = h; return n; };
const esc = (s) => String(s == null ? '' : s).replace(/[&<>"']/g, (m) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[m]));
const pct = (n) => Math.max(0, Math.min(100, n));
const col = (n) => n >= 85 ? 'var(--pass)' : n >= 70 ? 'var(--warn)' : 'var(--fail)';

function toast(t, ms) {
  const n = $('#toast'); n.textContent = t; n.classList.add('on');
  clearTimeout(n._t); n._t = setTimeout(() => n.classList.remove('on'), ms || 2600);
}
function today() {
  const d = new Date(), p = (x) => String(x).padStart(2, '0');
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}`;
}

/* ---------------------------------------------------------------- 初始化 */
async function init() {
  $('#baseline').value = today();
  const st = await (await fetch('/api/state')).json();
  $('#corpusChip').innerHTML = `法规库 <b>${st.docs}</b> 部 · <b>${st.articles}</b> 条`;
  const l = st.llm;
  $('#llmChip').innerHTML = l.configured
    ? `<span class="dot" style="background:#4ade80"></span>${esc(l.model)} · 预算 ${l.remaining}`
    : `<span class="dot" style="background:#fbbf24"></span>未配置密钥`;
  $('#llmHint').textContent = l.configured
    ? `大模型语义复核：可用 · 密钥已配置 · 剩余 ${l.remaining} tokens。默认关闭，只在争议引文上花少量 token。`
    : '大模型语义复核：未配置密钥，纯规则模式。';
  $('#uselm').disabled = !l.configured;
  $('#budgetTxt').textContent = Math.min(5000, l.remaining || 0);

  const pre = $('#presets');
  st.presets.forEach((p) => {
    const b = el('button', 'btn ghost', esc(p.label));
    b.onclick = () => addMat(p.path);
    pre.appendChild(b);
  });
  renderMats();

  // 事件
  $('#dropbox').onclick = () => $('#file').click();
  $('#file').onchange = (e) => e.target.files[0] && upload(e.target.files[0]);
  ['dragenter', 'dragover'].forEach((ev) => $('#dropbox').addEventListener(ev, (e) => {
    e.preventDefault(); $('#dropbox').classList.add('drag');
  }));
  ['dragleave', 'drop'].forEach((ev) => $('#dropbox').addEventListener(ev, (e) => {
    e.preventDefault(); $('#dropbox').classList.remove('drag');
  }));
  $('#dropbox').addEventListener('drop', (e) => {
    const f = e.dataTransfer.files[0]; if (f) upload(f);
  });
  $('#path').oninput = () => { $('#fname').textContent = $('#path').value || '未选择'; };
  $('#matAdd').onkeydown = (e) => {
    if (e.key === 'Enter' && e.target.value.trim()) { addMat(e.target.value.trim()); e.target.value = ''; }
  };
  document.querySelectorAll('[data-demo]').forEach((b) => {
    b.onclick = async () => {
      const which = b.dataset.demo;
      const st2 = await (await fetch('/api/state')).json();
      const name = which === 'A' ? '候选A_含错样本.docx' : '候选B_规范样本.docx';
      $('#path').value = `${st2.samples || 'samples'}/${name}`;
      $('#fname').textContent = name;
      if (!S.mats.length && st2.presets.length) addMat(st2.presets[0].path);
      toast('已载入样本，点「开始核验」');
    };
  });
  $('#run').onclick = run;

  // 支持把一次核验的参数做成链接：/?candidate=..&materials=..&baseline=..&auto=1
  const q = new URLSearchParams(location.search);
  if (q.get('candidate')) {
    $('#path').value = q.get('candidate');
    $('#fname').textContent = q.get('candidate').split(/[\\/]/).pop();
  }
  if (q.get('materials')) q.get('materials').split(';').filter(Boolean).forEach(addMat);
  if (q.get('baseline')) $('#baseline').value = q.get('baseline');
  if (q.get('fact_date')) $('#factdate').value = q.get('fact_date');
  if (q.get('elements')) $('#elements').value = q.get('elements').split(';').join('\n');
  if (q.get('auto') && $('#path').value) run();
}

async function upload(file) {
  $('#fname').textContent = '上传中…';
  const r = await fetch('/api/upload', {
    method: 'PUT', headers: { 'X-Filename': encodeURIComponent(file.name) }, body: file
  });
  const j = await r.json();
  if (j.ok) { $('#path').value = j.path; $('#fname').textContent = file.name; toast('已载入 ' + file.name); }
  else toast('上传失败');
}

function addMat(p) {
  if (!p || S.mats.includes(p)) return;
  S.mats.push(p); renderMats();
}
function renderMats() {
  const box = $('#matList'); box.innerHTML = '';
  if (!S.mats.length) { box.innerHTML = '<span class="muted">尚未选择 —— 真实性核验将跳过</span>'; return; }
  S.mats.forEach((p, i) => {
    const t = el('span', 'tag', `<span title="${esc(p)}">${esc(p.split(/[\\/]/).slice(-2).join('/'))}</span><i>×</i>`);
    t.querySelector('i').onclick = () => { S.mats.splice(i, 1); renderMats(); };
    box.appendChild(t);
  });
}

/* ---------------------------------------------------------------- 执行 */
async function run() {
  const cand = $('#path').value.trim();
  if (!cand) { $('#err').style.display = 'block'; $('#err').textContent = '请先选择候选文书'; return; }
  $('#err').style.display = 'none';
  const btn = $('#run'); btn.disabled = true; btn.classList.add('busy');
  $('#runTxt').textContent = '核验中…';
  const t0 = Date.now();
  const timer = setInterval(() => { $('#runTxt').textContent = `核验中… ${((Date.now() - t0) / 1000).toFixed(0)}s`; }, 400);
  try {
    const r = await fetch('/api/eval', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        candidate: cand, materials: S.mats,
        baseline: $('#baseline').value, fact_date: $('#factdate').value,
        elements: $('#elements').value.split('\n').filter((x) => x.trim()),
        llm: !!$('#uselm').checked,
        llm_budget: 5000
      })
    });
    const j = await r.json();
    if (!j.ok) throw new Error(j.error || '核验失败');
    S.payload = j.payload; S.reportUrl = j.report_url;
    render();
    toast(`完成，用时 ${(Date.now() - t0) / 1000 | 0}s`);
  } catch (e) {
    $('#err').style.display = 'block';
    $('#err').textContent = '出错：' + e.message;
  } finally {
    clearInterval(timer); btn.disabled = false; btn.classList.remove('busy');
    $('#runTxt').textContent = '开始核验';
  }
}

/* ---------------------------------------------------------------- 渲染 */
function render() {
  const p = S.payload;
  $('#empty').style.display = 'none';
  $('#result').style.display = 'block';
  renderHero(p);
  renderTabs(p);
  renderBody();
}

function ring(score) {
  const r = 46, c = 2 * Math.PI * r, off = c * (1 - score / 100), k = col(score);
  return `<svg width="112" height="112" viewBox="0 0 112 112">
    <circle cx="56" cy="56" r="${r}" fill="none" stroke="#e9edf3" stroke-width="9"/>
    <circle cx="56" cy="56" r="${r}" fill="none" stroke="${k}" stroke-width="9" stroke-linecap="round"
      stroke-dasharray="${c.toFixed(1)}" stroke-dashoffset="${off.toFixed(1)}" transform="rotate(-90 56 56)"/>
    <text x="56" y="53" text-anchor="middle" font-size="27" font-weight="750" fill="${k}">${score.toFixed(0)}</text>
    <text x="56" y="72" text-anchor="middle" font-size="11" fill="#67707f">/100</text></svg>`;
}

function renderHero(p) {
  const f = p.results.reduce((a, r) => a + r.summary.fail, 0);
  const w = p.results.reduce((a, r) => a + r.summary.warn, 0);
  const dims = p.results.map((r) => {
    const s = r.summary.score;
    return `<div class="dim">
      <div class="nm">${esc(r.label)}</div>
      <div class="track"><i style="width:${pct(s)}%;background:${col(s)}"></i></div>
      <div class="sc" style="color:${col(s)}">${s.toFixed(0)}<small>${esc(r.summary.grade)}</small></div>
      <div class="meta">硬伤${r.summary.fail} 提示${r.summary.warn}</div></div>`;
  }).join('');
  $('#hero').innerHTML = `
    ${ring(p.total.score)}
    <div class="vbox">
      <h1>${esc(p.title)}</h1>
      <div class="verdict">${esc(p.verdict)}</div>
      <div class="metaline">
        基准日 ${esc(p.baseline)} · 材料 ${p.materials.files || 0} 文件 · 法条引用 ${p.stats.statute_cites} 处 ·
        耗时 ${p.elapsed}s ${S.reportUrl ? `· <a href="${S.reportUrl}" target="_blank">打开存档报告 ↗</a>` : ''}
        ${p.mode === 'statute' ? '<br>形态：<b>法规原文</b> · 逐条与库内版本比对文字，不做材料落地与论证结构核验' : ''}
      </div>
      <div class="kpis">
        <div class="kpi"><b style="color:var(--fail)">${f}</b><span>硬伤</span></div>
        <div class="kpi"><b style="color:var(--warn)">${w}</b><span>待复核</span></div>
        <div class="kpi"><b>${p.stats.chars}</b><span>字数</span></div>
        <div class="kpi"><b>${esc(p.total.grade)}</b><span>等级</span></div>
      </div>
      <div style="margin-top:14px">${dims}</div>
    </div>`;
}

function renderTabs(p) {
  const tabs = [
    { id: 'overview', name: '总览' },
    ...p.results.map((r) => ({ id: r.check, name: r.label, r })),
    ...(p.mode === 'statute' ? [] : [{ id: 'logic2', name: '论证结构图' }]),
    { id: 'cites', name: '引用清单' },
    { id: 'lib', name: '法规库' }
  ];
  const box = $('#tabs'); box.innerHTML = '';
  tabs.forEach((t) => {
    const b = el('button', 'tab' + (S.tab === t.id ? ' on' : ''));
    let cnt = '';
    if (t.r) {
      const n = t.r.summary.fail + t.r.summary.warn;
      cnt = `<span class="cnt ${t.r.summary.fail ? 'bad' : ''}">${n}</span>`;
    }
    b.innerHTML = esc(t.name) + cnt;
    b.onclick = () => { S.tab = t.id; renderTabs(S.payload); renderBody(); };
    box.appendChild(b);
  });
}

function evBlock(ev) {
  if (!ev) return '';
  let h = '<div class="ev">';
  if (ev.source_path) h += `<div>源文件：<code>${esc(ev.source_path)}</code></div>`;
  if (ev.path && !ev.source_path) h += `<div>命中：<code>${esc(ev.path)}${ev.locator ? ' · ' + esc(ev.locator) : ''}</code></div>`;
  if (ev.quote) h += `<div class="q">引文：${esc(ev.quote)}</div>`;
  if (ev.source_text) h += `<div class="q">原文：${esc(ev.source_text)}</div>`;
  if (!ev.source_text && ev.article_text) h += `<div class="q">原文：${esc(ev.article_text)}</div>`;
  if (ev.md5_quote) {
    const same = ev.md5_loose_match;
    h += `<div class="hash">MD5 引文 <b>${esc(ev.md5_quote)}</b><br>MD5 原文 <b>${esc(ev.md5_statute)}</b>
      <span class="${same ? 'ok' : 'no'}">${same ? '一致' : '不一致'}</span>
      ${ev.similarity != null ? ` · 相似度 ${Number(ev.similarity).toFixed(3)}` : ''}
      ${ev.containment != null ? ` · 覆盖率 ${Number(ev.containment).toFixed(3)}` : ''}</div>`;
  }
  (ev.diff || []).slice(0, 5).forEach((d) => {
    const q = d.quoted_delta || '∅', s = d.source_delta || '∅';
    h += `<div class="df">差异：引文 <span class="del">${esc(q)}</span> ↔ 原文 <span class="ins">${esc(s)}</span></div>`;
  });
  if (ev.nearest && ev.nearest.length) {
    h += `<div>相似条文：${ev.nearest.map((n) => `${esc(n.label)}（${Number(n.sim).toFixed(2)}）`).join('、')}</div>`;
  }
  if (ev.samples && ev.samples.length) {
    h += `<div>示例：${ev.samples.slice(0, 5).map(esc).join('；')}</div>`;
  }
  return h + '</div>';
}

function itemCard(it) {
  const sev = { pass: '通过', warn: '待复核', fail: '硬伤', info: '说明' }[it.severity] || it.severity;
  return `<div class="item ${it.severity}">
    <div class="item-head"><span class="pill">${sev}</span>
      <div style="flex:1">
        <div class="item-title">${esc(it.title)}${it.locator ? `<span class="item-loc">${esc(it.locator)}</span>` : ''}</div>
        ${it.detail ? `<div class="item-detail">${esc(it.detail)}</div>` : ''}
        ${evBlock(it.evidence)}
        ${it.suggestion ? `<div class="sug">改法：${esc(it.suggestion)}</div>` : ''}
      </div></div></div>`;
}

function renderBody() {
  const p = S.payload, box = $('#tabbody');
  const order = { fail: 0, warn: 1, info: 2, pass: 3 };
  const sortItems = (items) => items.slice().sort((a, b) => (order[a.severity] ?? 9) - (order[b.severity] ?? 9));

  if (S.tab === 'overview') {
    const fails = [], warns = [];
    p.results.forEach((r) => r.items.forEach((i) => {
      if (i.severity === 'fail') fails.push({ ...i, _dim: r.label });
      if (i.severity === 'warn') warns.push({ ...i, _dim: r.label });
    }));
    let h = '';
    h += `<div class="muted" style="margin-bottom:8px">按严重程度排序。硬伤先改，待复核逐条看证据。</div>`;
    h += fails.length ? `<h3 style="font-size:14px;margin:6px 0 2px;color:var(--fail)">硬伤 ${fails.length} 处</h3>`
      + fails.map((i) => itemCard({ ...i, title: `【${i._dim}】` + i.title })).join('') : '';
    h += warns.length ? `<h3 style="font-size:14px;margin:16px 0 2px;color:var(--warn)">待复核 ${warns.length} 处</h3>`
      + warns.map((i) => itemCard({ ...i, title: `【${i._dim}】` + i.title })).join('') : '';
    if (!fails.length && !warns.length) h += `<div class="item pass">${itemCard({ severity: 'pass', title: '四项核验均无异常', detail: '仍需人工判断论证是否成立、策略是否得当。' }).replace('class="item pass"', '')}</div>`;
    box.innerHTML = h;
    return;
  }

  if (S.tab === 'logic2') {
    box.innerHTML = renderGraph(p.graph) + renderIssues(p.graph.issues);
    return;
  }

  if (S.tab === 'cites') {
    const rows = p.citations.map((c) => `<tr>
      <td>${esc(c.locator)}</td><td>${esc(c.doc_title || c.doc_name || '未识别')}</td>
      <td class="mono">${esc(c.articles.join('、'))}</td>
      <td class="txt">${esc((c.quote || '—').slice(0, 110))}</td></tr>`).join('');
    box.innerHTML = `<table class="t"><thead><tr><th style="width:110px">位置</th><th style="width:34%">法规</th>
      <th style="width:96px">条号</th><th>引文</th></tr></thead><tbody>${rows || '<tr><td colspan="4" class="muted">未识别到法条引用</td></tr>'}</tbody></table>`;
    return;
  }

  if (S.tab === 'lib') { renderLib(); return; }

  const r = p.results.find((x) => x.check === S.tab);
  if (!r) { box.innerHTML = ''; return; }
  box.innerHTML = `<div class="muted" style="margin-bottom:6px">
      通过 ${r.summary.pass} · 待复核 ${r.summary.warn} · 硬伤 ${r.summary.fail} ${r.summary.info ? '· 说明 ' + r.summary.info : ''}
    </div>` + sortItems(r.items).map(itemCard).join('');
}

function renderIssues(issues) {
  if (!issues || !issues.length) return '';
  return `<h3 style="font-size:13.5px;margin:16px 0 4px">结构诊断</h3><ul class="issues">` +
    issues.map((i) => `<li><b>${esc(i.type)}</b>${i.count ? `（${i.count}）` : ''}：${esc(i.detail)}</li>`).join('') + `</ul>`;
}

/* -------------------------------------------------------------- 论证结构图 */
const KIND = {
  norm: ['规范', '#2f5d8a'], fact: ['事实', '#0f7b57'], infer: ['推论', '#7a5aa8'],
  claim: ['结论', '#b3261e'], defense: ['抗辩', '#a86a00'], note: ['叙述', '#6b7280']
};

function renderGraph(g) {
  if (!g || !g.nodes.length) return '<p class="muted">未提取到论证节点。</p>';
  const W = 1000, CW = 206, NH = 44, GAP = 12;
  const layer = {}; g.nodes.forEach((n) => layer[n.id] = 0);
  for (let k = 0; k < 60; k++) {
    let ch = false;
    g.edges.forEach((e) => {
      if (layer[e.from] != null && layer[e.to] != null && layer[e.to] < layer[e.from] + 1) {
        layer[e.to] = layer[e.from] + 1; ch = true;
      }
    });
    if (!ch) break;
  }
  const cols = {};
  g.nodes.forEach((n) => (cols[layer[n.id]] = cols[layer[n.id]] || []).push(n));
  const maxL = Math.max(...Object.keys(cols).map(Number));
  const scaleW = Math.min(CW * (maxL + 1) + 40, W);
  const colW = (scaleW - 40) / (maxL + 1);
  const pos = {}; let H = 0;
  Object.keys(cols).forEach((l) => {
    cols[l].forEach((n, i) => { pos[n.id] = [20 + l * colW, 18 + i * (NH + GAP)]; });
    H = Math.max(H, 18 + cols[l].length * (NH + GAP));
  });
  H = Math.max(H + 10, 160);
  const nw = Math.min(178, colW - 16);
  let s = `<svg class="graph" viewBox="0 0 ${scaleW} ${H}" style="max-height:640px">
    <defs><marker id="ar" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6" markerHeight="6" orient="auto">
      <path d="M0,0 L10,5 L0,10 z" fill="#9aa4b2"/></marker></defs>`;
  g.edges.forEach((e) => {
    const a = pos[e.from], b = pos[e.to]; if (!a || !b) return;
    const x1 = a[0] + nw, y1 = a[1] + NH / 2, x2 = b[0], y2 = b[1] + NH / 2, mx = (x1 + x2) / 2;
    const st = e.rel === 'attacks' ? 'stroke="#b3261e" stroke-dasharray="4 3"' : 'stroke="#9aa4b2"';
    s += `<path d="M${x1},${y1} C${mx},${y1} ${mx},${y2} ${x2},${y2}" fill="none" ${st} stroke-width="1.2" marker-end="url(#ar)"/>`;
  });
  g.nodes.forEach((n) => {
    const [x, y] = pos[n.id], k = KIND[n.kind] || KIND.note;
    const t = (n.label || '').length > 18 ? (n.label || '').slice(0, 18) + '…' : (n.label || '');
    s += `<g><title>${esc((n.text || n.label || '').slice(0, 400))}</title>
      <rect x="${x}" y="${y}" width="${nw}" height="${NH}" rx="7" fill="#fff" stroke="${k[1]}" stroke-width="1.2"/>
      <rect x="${x}" y="${y}" width="3.5" height="${NH}" rx="2" fill="${k[1]}"/>
      <text x="${x + 10}" y="${y + 14}" font-size="9.5" fill="${k[1]}" font-weight="700">${k[0]}</text>
      <text x="${x + 10}" y="${y + 30}" font-size="10.4" fill="#1f2733">${esc(t)}</text></g>`;
  });
  s += '</svg>';
  s += `<div class="legend">${Object.values(KIND).map((k) => `<span><i style="background:${k[1]}"></i>${k[0]}</span>`).join('')}
    <span>箭头＝支撑关系；鼠标悬停看原文；红虚线＝反驳</span></div>`;
  return s;
}

/* -------------------------------------------------------------- 法规库 */
async function renderLib() {
  const box = $('#tabbody');
  if (!S.statutes.length) {
    S.statutes = (await (await fetch('/api/statutes')).json()).items;
  }
  box.innerHTML = `<div class="srch"><input type="text" id="q" placeholder="搜索法规名称，或直接搜条文内容（如：连带赔偿责任）">
    <button class="btn ghost" id="go">搜索</button></div>
    <div class="doclist" id="docs"></div><div id="reader"></div>`;
  const list = (kw) => {
    const d = $('#docs'); d.innerHTML = '';
    S.statutes.filter((x) => !kw || x.title.includes(kw)).forEach((x) => {
      const st = x.status === '已废止' ? '<span class="badge dead">已废止</span>'
        : x.status === '未生效' ? '<span class="badge soon">未生效</span>' : '<span class="badge ok">现行</span>';
      const div = el('div', 'doc', `<b>${esc(x.title)}</b>
        <span>${x.n} 条 · 施行 ${esc(x.effective_date || '—')} ${st}</span>`);
      div.onclick = () => openDoc(x);
      d.appendChild(div);
    });
  };
  const openDoc = async (x) => {
    const r = await (await fetch(`/api/article?doc=${encodeURIComponent(x.doc_id)}&no=1`)).json();
    $('#reader').innerHTML = `<b>${esc(x.title)}</b><div class="muted" style="margin-bottom:6px">
      共 ${x.n} 条 · ${esc(x.status)} · 施行 ${esc(x.effective_date || '—')}${x.expire_date ? ' · 废止 ' + esc(x.expire_date) : ''}</div>
      <div class="mono">第一条 MD5：${esc(r.md5_loose || '—')}</div>
      <div class="q" style="margin-top:8px">${esc(r.text || '（无内容）')}</div>`;
  };
  list('');
  $('#go').onclick = async () => {
    const kw = $('#q').value.trim();
    if (!kw) return list('');
    const j = await (await fetch('/api/search?q=' + encodeURIComponent(kw))).json();
    if (!j.items.length) return list(kw);
    $('#docs').innerHTML = '';
    $('#reader').innerHTML = `<div class="muted">命中 ${j.items.length} 条</div>` + j.items.map((it) => `
      <div class="item" style="padding:9px 12px"><div class="item-title">${esc(it.title)} ${esc(it.label)}</div>
      <div class="item-detail">${esc(it.text.slice(0, 260))}</div></div>`).join('');
  };
  $('#q').onkeydown = (e) => { if (e.key === 'Enter') $('#go').click(); };
}

init();
