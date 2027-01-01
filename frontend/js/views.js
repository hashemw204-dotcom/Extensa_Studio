import { $, $$, esc, icon, api, toast, int, dec, secs, when, NA } from './ui.js';
import { chart, destroyCharts, C } from './charts.js';

const header = (title, extra = '') => `<header><button class="ghost menu" data-menu aria-label="Menu">${icon('menu')}</button><h1>${title}</h1>${extra}</header>`;
const kpi = (label, value) => `<div class="kpi"><b>${value}</b><span>${label}</span></div>`;
const card = (title, body) => `<div class="card"><h3>${title}</h3>${body}</div>`;
const canvas = id => `<div class="chart"><canvas id="${id}"></canvas></div>`;
const mib = v => v == null ? NA : (v / 1024).toFixed(1) + ' GiB';

function page(main, title, html, extra) {
  const top = $('.page', main)?.scrollTop || 0;
  destroyCharts();
  main.innerHTML = header(title, extra) + `<div class="page"><div>${html}</div></div>`;
  $('.page', main).scrollTop = top;
}

export async function overview(main, stale) {
  const [o, p] = await Promise.all([api('/overview'), api('/performance')]);
  if (stale()) return;
  const rows = p.rows;
  page(main, 'Overview', `
    <div class="kpis">
      ${kpi('Total tokens, measured', int(o.total_tokens))}${kpi('Prompt tokens', int(o.prompt_tokens))}
      ${kpi('Completion tokens', int(o.completion_tokens))}${kpi('Reasoning tokens (within completion)', int(o.reasoning_tokens))}
      ${kpi('Average tok/s, end to end', dec(o.avg_tps))}${kpi('Median tok/s (P50)', dec(o.p50_tps))}
      ${kpi('P95 tok/s', dec(o.p95_tps))}${kpi('Median decode tok/s', dec(o.p50_decode_tps))}
      ${kpi('Median response time', secs(o.median_ms))}${kpi('Mean response time', secs(o.mean_ms))}
      ${kpi('Total generation time', secs(o.total_ms))}${kpi('Chats', int(o.chats))}
      ${kpi('Completed responses', int(o.turns))}${kpi('Current streak, days', int(o.current_streak))}
      ${kpi('Longest streak, days', int(o.longest_streak))}${kpi('Estimated tokens, not in totals', '≈' + int(o.estimated_tokens))}
    </div>
    <div class="mut small">${int(o.unmeasured_turns)} of ${int(o.all_turns)} responses have no measured token count (stopped, failed or imported estimates).</div>
    ${card('Performance and hardware', `<div class="mut small">GPU and RAM values are read from nvidia-smi and Windows while a response is generating. ${p.with_gpu} of ${rows.length} completed responses have GPU readings. Throughput and latency come from Extensa usage and Studio timing. A shared pattern does not show a cause.</div>`)}
    <div class="cols">
      ${card('Decode tok/s by response', canvas('c1'))}${card('Prompt size vs decode tok/s', canvas('c2'))}
      ${card('GPU utilisation vs decode tok/s', canvas('c3'))}${card('VRAM peak (GiB) and GPU temperature (°C)', canvas('c4'))}
      ${card('System RAM peak (GiB)', canvas('c5'))}${card('Generation duration (s)', canvas('c6'))}
    </div>`);
  const labels = rows.map((_, i) => i + 1);
  const line = (label, key, color, f = v => v) => ({ label, data: rows.map(r => r[key] == null ? null : f(r[key])), borderColor: color, backgroundColor: color, pointRadius: 2, borderWidth: 1.5 });
  const scatter = (xk) => ({ datasets: [{ label: 'response', backgroundColor: C.cyan, data: rows.filter(r => r[xk] != null && r.decode_tok_per_sec != null).map(r => ({ x: r[xk], y: r.decode_tok_per_sec })) }] });
  chart($('#c1'), 'line', { labels, datasets: [line('tok/s', 'decode_tok_per_sec', C.cyan)] }, { x: 'response, oldest first' });
  chart($('#c2'), 'scatter', scatter('prompt_tokens'), { x: 'prompt tokens', y: 'tok/s', linear: true });
  chart($('#c3'), 'scatter', scatter('gpu_util_avg'), { x: 'average GPU %', y: 'tok/s', linear: true });
  chart($('#c4'), 'line', { labels, datasets: [line('VRAM GiB', 'gpu_mem_used_max', C.blue, v => v / 1024), line('°C', 'gpu_temp_max', C.violet)] });
  chart($('#c5'), 'line', { labels, datasets: [line('RAM GiB', 'ram_used_max', C.blue, v => v / 1024)] });
  chart($('#c6'), 'bar', { labels, datasets: [{ label: 'seconds', backgroundColor: C.blue, data: rows.map(r => r.duration_ms / 1000) }] });
}

let sort = { key: 'updated_at', dir: -1 }, filter = '';
export async function explorer(main, stale) {
  const rows = await api('/explorer');
  if (stale()) return;
  const cols = [['title', 'Conversation', esc], ['model', 'Model', v => esc(v || NA)], ['created_at', 'Created', when], ['updated_at', 'Last activity', when],
    ['message_count', 'Messages', int], ['response_count', 'Responses', int], ['total_tokens', 'Tokens', int], ['avg_tps', 'Avg tok/s', dec], ['total_ms', 'Generation time', secs]];
  page(main, 'Chats', `<input id="q" placeholder="Filter by title or model" value="${esc(filter)}">
    <div class="card scroll"><table class="grid"><thead><tr>${cols.map(c => `<th data-k="${c[0]}">${c[1]}${sort.key === c[0] ? (sort.dir > 0 ? ' ▲' : ' ▼') : ''}</th>`).join('')}</tr></thead><tbody></tbody></table></div>`);
  const body = () => {
    const shown = rows.filter(r => `${r.title} ${r.model || ''}`.toLowerCase().includes(filter.toLowerCase()))
      .sort((a, b) => sort.dir * ((a[sort.key] ?? -1) > (b[sort.key] ?? -1) ? 1 : -1));
    $('tbody', main).innerHTML = shown.map(r => `<tr data-id="${esc(r.id)}" tabindex="0">${cols.map(([k, , f]) => `<td class="${k === 'title' ? '' : 'num'}">${f(r[k])}</td>`).join('')}</tr>`).join('') || '<tr><td class="mut" colspan="9">No conversations yet.</td></tr>';
  };
  body();
  $('#q').oninput = e => { filter = e.target.value; body(); };
  $$('th', main).forEach(th => th.onclick = () => { sort = { key: th.dataset.k, dir: sort.key === th.dataset.k ? -sort.dir : -1 }; explorer(main, stale); });
  $('tbody', main).onclick = e => { const tr = e.target.closest('tr[data-id]'); if (tr) location.hash = '#/chats/' + tr.dataset.id; };
  $('tbody', main).onkeydown = e => { if (e.key === 'Enter') e.target.click(); };
}

export async function inspector(main, stale, id) {
  const d = await api('/explorer/' + id);
  if (stale()) return;
  const t = d.turns, c = d.context;
  const note = c.enough
    ? `Across ${c.n} responses, decode speed changes by <b class="num">${dec(c.slope_per_1k, 2)} tok/s per 1,000 prompt tokens</b> (correlation r = ${dec(c.r, 2)}). This is an association only; it does not show why.`
    : `Needs at least 5 measured responses with 3 different prompt sizes. There are ${c.n} now.`;
  page(main, esc(t.at(-1)?.conversation_title || 'Conversation'), `
    <div class="row"><a href="#/chats">${icon('arrow-left', 13)} All chats</a><a href="#/chat/${esc(id)}">Open chat</a></div>
    <div class="cols">${card('Decode tok/s per turn', canvas('s1'))}${card('Context growth and throughput', `<p class="small">${note}</p>${canvas('s2')}`)}</div>
    <div class="card scroll"><table class="grid"><thead><tr>${['Turn', 'Time', 'Prompt', 'Completion', 'Reasoning', 'TTFT', 'Duration', 'tok/s', 'Decode tok/s', 'Status', 'Source'].map(h => `<th>${h}</th>`).join('')}</tr></thead>
    <tbody>${t.map((r, i) => `<tr><td>${i + 1}</td><td>${when(r.started_at)}</td><td class="num">${int(r.prompt_tokens)}</td><td class="num">${int(r.completion_tokens)}${r.completion_tokens == null && r.estimated_completion_tokens != null ? ` (≈${int(r.estimated_completion_tokens)})` : ''}</td>
      <td class="num">${int(r.reasoning_tokens)}</td><td class="num">${secs(r.ttft_ms)}</td><td class="num">${secs(r.duration_ms)}</td><td class="num">${dec(r.tok_per_sec)}</td><td class="num">${dec(r.decode_tok_per_sec)}</td>
      <td title="${esc(r.error)}">${esc(r.status)}</td><td>${esc(JSON.parse(r.provenance).tokens)}</td></tr>`).join('')}</tbody></table></div>`);
  chart($('#s1'), 'line', { labels: t.map((_, i) => i + 1), datasets: [{ label: 'tok/s', data: t.map(r => r.decode_tok_per_sec), borderColor: C.cyan, borderWidth: 1.5, pointRadius: 2 }] });
  chart($('#s2'), 'scatter', { datasets: [{ label: 'turn', backgroundColor: C.blue, data: c.points.map(([x, y]) => ({ x, y })) }] }, { x: 'prompt tokens', y: 'tok/s', linear: true });
}

let month = '';
export async function monthly(main, stale) {
  const d = await api('/monthly' + (month ? '?month=' + month : ''));
  if (stale()) return;
  const max = Math.max(1, ...d.heatmap.flat());
  const days = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'];
  const heat = `<div class="heat"><span></span>${[...Array(24).keys()].map(h => `<span>${h % 3 ? '' : h}</span>`).join('')}
    ${d.heatmap.map((row, i) => `<span>${days[i]}</span>` + row.map((n, h) => `<i title="${days[i]} ${h}:00: ${n} responses" ${n ? `data-a="${0.2 + 0.8 * n / max}"` : ''}></i>`).join('')).join('')}</div>`;
  page(main, 'Monthly analytics', `
    <div class="cols">${card(month ? 'Daily tokens in ' + esc(month) : 'Daily tokens, all months', canvas('m1'))}${card('Monthly comparison, all months', canvas('m2'))}
    ${card('Median end-to-end tok/s', canvas('m3'))}${card('Response time distribution', canvas('m4'))}
    ${card('Completion tokens vs duration', canvas('m5'))}${card('Activity by hour of day', canvas('m6'))}</div>
    ${card('Activity heatmap, weekday and hour (this computer’s local time)', `<div class="scroll">${heat}</div>`)}`,
    `<select id="month" aria-label="Month"><option value="">All months</option>${d.months.map(m => `<option ${m === month ? 'selected' : ''}>${m}</option>`).join('')}</select>`);
  $$('.heat i[data-a]', main).forEach(i => { i.style.background = `rgba(34,211,238,${i.dataset.a})`; });
  $('#month').onchange = e => { month = e.target.value; monthly(main, stale); };
  const stack = rows => ({ labels: rows.map(r => r.key), datasets: [['Input', 'input', C.blue], ['Output', 'output', C.cyan], ['Reasoning', 'reasoning', C.violet]].map(([label, k, color]) => ({ label, backgroundColor: color, data: rows.map(r => r[k]) })) });
  chart($('#m1'), 'bar', stack(d.daily), { stacked: true, y: 'tokens' });
  chart($('#m2'), 'bar', stack(d.monthly), { stacked: true, y: 'tokens' });
  chart($('#m3'), 'line', { labels: d.daily.map(r => r.key), datasets: [{ label: 'tok/s', data: d.daily.map(r => r.median_tps), borderColor: C.cyan, pointRadius: 3 }] });
  chart($('#m4'), 'bar', { labels: d.latency.labels, datasets: [{ label: 'responses', backgroundColor: C.blue, data: d.latency.counts }] });
  chart($('#m5'), 'scatter', { datasets: [{ label: 'response', backgroundColor: C.cyan, data: d.scatter.map(([x, y]) => ({ x, y })) }] }, { x: 'completion tokens', y: 'seconds', linear: true });
  chart($('#m6'), 'bar', { labels: [...Array(24).keys()], datasets: [{ label: 'responses', backgroundColor: C.blue, data: d.hours }] });
}

export async function gamification(main, stale) {
  const g = await api('/gamification');
  if (stale()) return;
  const m = g.milestones, l = g.level;
  const bar = p => `<div class="meter"><i data-w="${Math.min(100, p * 100)}"></i></div>`;
  page(main, 'Gamification', `
    <div class="cols">
      ${card(`Level ${l.level}`, `<div class="num">${int(l.xp)} XP</div>${bar(l.progress)}<div class="mut small">${int(l.next_level - l.xp)} XP to level ${l.level + 1}. Current streak ${g.streak.current}, longest ${g.streak.longest}.</div>`)}
      ${card(`Token tier: ${m.tier}`, `<div class="num">${int(m.total)} measured tokens</div>${bar(m.progress)}<div class="mut small">${m.next_tier ? `${int(m.remaining)} to ${m.next_tier} (${(m.progress * 100).toFixed(1)}%)` : 'Highest tier reached'}</div>
        <div class="row small">${m.tiers.map(t => `<span class="badge ${t.reached ? '' : 'mut'}">${t.reached ? '✓ ' : ''}${t.name} ${t.at >= 1e6 ? t.at / 1e6 + 'M' : t.at / 1e3 + 'K'}</span>`).join('')}</div>`)}
    </div>
    <div class="kpis">${g.achievements.map(a => `<div class="card ${a.unlocked_at ? 'done' : 'locked'}"><h3 class="row">${icon(a.unlocked_at ? 'unlock' : 'lock', 14)} ${a.name}</h3><div class="small">${a.condition}</div>${bar(a.value / a.target)}
      <div class="small mut">${a.unlocked_at ? 'Unlocked ' + when(a.unlocked_at) : `Locked: ${int(a.value)} of ${int(a.target)}`}</div></div>`).join('')}</div>
    ${card('Monthly quests', `<div class="form">${g.quests.map(q => `<label>${q.name}: ${int(q.value)} of ${int(q.target)}${bar(q.progress)}<input type="number" min="1" data-q="${q.id}" value="${q.target}"></label>`).join('')}</div><p><button id="saveq">Save goals</button></p>`)}
    ${card('How XP is calculated', '<div class="small mut">Per completed response 10 XP. Per active day 25 XP plus 5 × streak length (capped at 30). A month with 100 or more responses 200 XP. A response of 100+ tokens at a measured 40+ tok/s end to end 2 XP. Level L starts at 100 × (L−1)² XP. Stopped and failed responses earn nothing.</div>')}`);
  $$('[data-w]', main).forEach(i => { i.style.width = i.dataset.w + '%'; });
  $('#saveq').onclick = async () => {
    try {
      await api('/quests', { method: 'PUT', json: Object.fromEntries($$('[data-q]').map(i => [i.dataset.q, Number(i.value)])) });
      toast('Goals saved');
    } catch (e) { toast(e.message, true); }
  };
}

export async function settings(main, stale, _, hooks) {
  const [{ settings: s, data_dir }, st] = await Promise.all([api('/settings'), api('/status')]);
  if (stale()) return;
  const num = (k, label, hint, step = 'any') => `<label>${label}<input type="number" step="${step}" data-s="${k}" value="${s[k] ?? ''}" placeholder="${hint}"></label>`;
  const models = [...new Set([...st.models.map(m => m.id), s.model].filter(Boolean))];
  page(main, 'Settings & Data', `
    ${card('Extensa connection', `<div class="form">
      <label>Base URL<input data-s="extensa_url" value="${esc(s.extensa_url)}"></label>
      <label>Model identifier<select data-s="model"><option value="">Automatic (only served model)</option>${models.map(m => `<option ${m === s.model ? 'selected' : ''}>${esc(m)}</option>`).join('')}</select></label>
      ${num('connect_timeout', 'Connection timeout (s)', '')}${num('request_timeout', 'Request timeout, longest silence (s)', '')}
      <label>Context length (set when Extensa starts, read only)<input readonly value="${st.models[0]?.max_model_len ?? NA}"></label></div>
      <div class="row"><button id="test">${icon('plug')} Test connection</button><button id="models">${icon('refresh-cw')} Refresh models</button><span id="testout" class="small"></span></div>`)}
    ${card('Generation (empty means Extensa’s own default)', `<div class="form">
      ${num('temperature', 'Temperature (0 or higher)', 'server default')}${num('top_p', 'Top P (above 0, up to 1)', 'server default')}
      ${num('top_k', 'Top K', 'server default', 1)}${num('max_tokens', 'Maximum generation tokens', 'server default', 1)}
      ${num('repetition_penalty', 'Repetition penalty', '1.0')}${num('max_thinking_tokens', 'Maximum reasoning tokens', 'server default', 1)}
      <label>Reasoning effort<select data-s="reasoning_effort">${[['', 'server default'], ['off', 'off'], ['minimal', 'minimal'], ['low', 'low'], ['medium', 'medium'], ['high', 'high'], ['xhigh', 'xhigh']].map(([v, n]) => `<option value="${v}" ${v === s.reasoning_effort ? 'selected' : ''}>${n}</option>`).join('')}</select></label></div>
      <p><label class="small mut">Default system prompt<textarea data-s="system_prompt" rows="3" style="display:block;width:100%">${esc(s.system_prompt)}</textarea></label></p>`)}
    <div><button class="primary" id="save">${icon('check')} Save settings</button></div>
    ${card('Your data', `<p class="small mut">Stored in <span class="mono">${esc(data_dir)}</span> (studio.db).</p>
      <div class="row"><a href="/api/backup"><button>${icon('download')} Full backup</button></a><a href="/api/export.json"><button>Export JSON</button></a><a href="/api/export.csv"><button>Export CSV (telemetry)</button></a></div>
      <p class="small">Import a Studio export or data from your previous dashboard (.json). You see a preview first, and existing records are never overwritten.</p>
      <input type="file" id="imp" accept=".json">
      <p class="small">Restore a full backup (.db). This replaces current data; a safety copy is saved first.</p>
      <input type="file" id="res" accept=".db">
      <p class="row"><button class="danger" id="wipe">${icon('trash-2')} Clear all data</button></p>`)}
    ${card('Application', `<p class="small mut">Closes EXTENSA STUDIO only. Extensa keeps running.</p><button id="quit">${icon('power')} Shut down Studio</button>`)}`);
  const collect = () => Object.fromEntries($$('[data-s]').map(i => [i.dataset.s, i.value]));
  const test = async () => {
    const out = $('#testout');
    out.textContent = 'Testing…';
    try {
      const r = await api('/status?url=' + encodeURIComponent($('[data-s=extensa_url]').value));
      out.textContent = r.connected ? `Connected. Models: ${r.models.map(m => m.id).join(', ')}` : r.error;
      out.className = 'small ' + (r.connected ? '' : 'error');
      return r;
    } catch (e) { out.textContent = e.message; out.className = 'small error'; }
  };
  $('#test').onclick = test;
  $('#models').onclick = async () => {
    const r = await test();
    if (!r?.connected) return;
    const sel = $('[data-s=model]'), now = sel.value;
    sel.innerHTML = '<option value="">Automatic (only served model)</option>' + r.models.map(m => `<option ${m.id === now ? 'selected' : ''}>${esc(m.id)}</option>`).join('');
  };
  $('#save').onclick = async () => {
    try { await api('/settings', { method: 'PUT', json: collect() }); toast('Settings saved'); hooks.status(); }
    catch (e) { toast(e.message, true); }
  };
  $('#imp').onchange = async e => {
    const file = e.target.files[0];
    if (!file) return;
    try {
      const r = await api('/import?dry_run=1', { method: 'POST', body: file });
      const summary = r.format === 'studio' ? `New: ${r.conversations} chats, ${r.messages} messages, ${r.turns} responses.`
        : `Recognised ${r.found} responses: ${r.new} new, ${r.duplicates} already present, ${r.skipped} entries skipped.`;
      if (confirm(summary + '\n\nImport now?')) { await api('/import', { method: 'POST', body: file }); toast('Import finished'); }
    } catch (err) { toast(err.message, true); }
    e.target.value = '';
  };
  $('#res').onchange = async e => {
    const file = e.target.files[0];
    if (!file || !confirm('Replace all current data with this backup? A safety copy is saved first.')) return void (e.target.value = '');
    try { await api('/restore', { method: 'POST', body: file }); toast('Backup restored'); hooks.reload(); }
    catch (err) { toast(err.message, true); }
  };
  $('#wipe').onclick = async () => {
    const answer = prompt('This removes every chat and statistic. A safety copy is saved first. Type DELETE to confirm.');
    if (answer === null) return;
    try { const r = await api('/clear', { method: 'POST', json: { confirm: answer } }); toast('Cleared. Safety copy: ' + r.safety_copy); hooks.reload(); }
    catch (e) { toast(e.message, true); }
  };
  $('#quit').onclick = async () => {
    if (!confirm('Shut down EXTENSA STUDIO?')) return;
    await api('/shutdown', { method: 'POST' }).catch(() => {});
    document.body.innerHTML = '<p style="margin:40px">EXTENSA STUDIO has stopped. You can close this tab.</p>';
  };
}
