import { $, $$, esc, icon, api, toast, int, dec, NA } from './ui.js';
import { showChat, refreshChat } from './chat.js';
import { destroyCharts } from './charts.js';
import * as views from './views.js';

let status = { connected: false, models: [] };
let search = '';
let seq = 0;
const route = () => { const [, page = 'chat', id] = location.hash.split('/'); return { page, id }; };
const NAV = [['chat', 'message-square', 'Chat'], ['overview', 'layout-dashboard', 'Overview'], ['chats', 'list', 'Chats'],
  ['monthly', 'calendar-days', 'Monthly Analytics'], ['gamification', 'trophy', 'Gamification'], ['settings', 'database', 'Settings & Data']];

const hooks = {
  model: () => status.selected || status.models[0]?.id,
  sidebar: () => conversations(),
  reload: () => render(),
  status: () => checkStatus(),
  togglePanel: () => { $('#panel').hidden = !$('#panel').hidden; panel(); },
};

function shell() {
  $('#sidebar').innerHTML = `
    <div class="brand"><span class="mark">${icon('layers', 18)}</span><div>EXTENSA STUDIO<small>Local AI inference workspace</small></div></div>
    <button class="primary" id="new">${icon('plus')} New chat</button>
    <nav>${NAV.map(([p, i, n]) => `<a href="#/${p}" data-p="${p}">${icon(i)} ${n}</a>`).join('')}</nav>
    <input id="search" type="search" placeholder="Search conversations" aria-label="Search conversations">
    <div id="convs"></div>
    <select id="model" aria-label="Model"></select>
    <div class="status"><span class="dot" id="dot"></span><span id="stext">Checking Extensa…</span></div>`;
  $('#new').onclick = () => { if (location.hash === '#/chat') render(); else location.hash = '#/chat'; };
  $('#search').oninput = e => { search = e.target.value; conversations(); };
  $('#model').onchange = async e => {
    await api('/settings', { method: 'PUT', json: { model: e.target.value } }).catch(err => toast(err.message, true));
    await checkStatus();
  };
  $('#convs').onclick = async e => {
    const b = e.target.closest('button');
    if (!b) return;
    const { id, act, title, pinned } = b.closest('.conv').dataset.id ? { ...b.closest('.conv').dataset, act: b.dataset.act } : {};
    try {
      if (act === 'pin') await api('/conversations/' + id, { method: 'PATCH', json: { pinned: pinned !== '1' } });
      if (act === 'rename') {
        const name = prompt('Rename conversation', title);
        if (!name?.trim()) return;
        await api('/conversations/' + id, { method: 'PATCH', json: { title: name } });
        if (route().id === id) $('header h1').textContent = name.trim();
      }
      if (act === 'delete') {
        if (!confirm(`Delete "${title}"? Its messages are removed. Usage statistics are kept.`)) return;
        await api('/conversations/' + id, { method: 'DELETE' });
        if (route().id === id) location.hash = '#/chat';
      }
      conversations();
    } catch (err) { toast(err.message, true); }
  };
}

async function conversations() {
  const mine = ++conversations.n;
  const list = await api('/conversations?q=' + encodeURIComponent(search)).catch(() => null);
  if (!list || mine !== conversations.n) return;
  const item = c => `<div class="conv ${route().id === c.id ? 'on' : ''}" data-id="${c.id}" data-title="${esc(c.title)}" data-pinned="${c.pinned}">
    <a href="#/chat/${c.id}" title="${esc(c.title)}">${esc(c.title)}</a>
    <button class="ghost" data-act="pin" title="${c.pinned ? 'Unpin' : 'Pin'}">${icon(c.pinned ? 'pin-off' : 'pin', 13)}</button>
    <button class="ghost" data-act="rename" title="Rename">${icon('pencil', 13)}</button>
    <button class="ghost" data-act="delete" title="Delete">${icon('trash-2', 13)}</button></div>`;
  const group = (name, items) => items.length ? `<div class="group">${name}</div>${items.map(item).join('')}` : '';
  $('#convs').innerHTML = group('Pinned', list.filter(c => c.pinned)) + group('Recent', list.filter(c => !c.pinned))
    || `<div class="group">${search ? 'No matches' : 'No conversations yet'}</div>`;
}
conversations.n = 0;

async function checkStatus() {
  try { status = await api('/status'); }
  catch (e) { status = { connected: false, models: [], error: e.message }; }
  const sleeping = status.health?.sleeping;
  $('#dot').className = 'dot' + (status.connected ? (status.model_ok === false || sleeping ? ' warn' : ' ok') : '');
  $('#stext').textContent = !status.connected ? 'Extensa offline' : status.model_ok === false ? 'Selected model not served'
    : sleeping ? 'Model asleep, wakes on send' : 'Extensa connected';
  $('#stext').title = status.error || status.url || '';
  const ids = status.models.map(m => m.id);
  $('#model').innerHTML = ids.length ? ids.map(m => `<option ${m === hooks.model() ? 'selected' : ''}>${esc(m)}</option>`).join('') : '<option value="">No model</option>';
  const label = $('header .mono');
  if (label) label.textContent = hooks.model() || 'no model';
}

async function panel() {
  if ($('#panel').hidden || document.hidden) return;
  const [hw] = await Promise.all([api('/hardware').catch(() => ({})), checkStatus()]);
  const m = status.metrics || {};
  const dl = rows => `<dl>${rows.map(([k, v]) => `<dt>${k}</dt><dd>${esc(v ?? NA)}</dd>`).join('')}</dl>`;
  const gib = v => v == null ? null : (v / 1024).toFixed(1) + ' GiB';
  $('#panel').innerHTML = `<div class="row"><b style="flex:1">Live telemetry</b><button class="ghost" id="pclose" aria-label="Close">${icon('x', 14)}</button></div>
    ${status.error ? `<p class="error">${esc(status.error)}</p>` : ''}
    <h3>Extensa</h3>${dl([['State', m.status], ['Context limit', m.max_ctx], ['Context position', m.current_pos], ['Requests', m.requests_total],
    ['Prefix cache hit', m.prefix_cache_hit_ratio == null ? null : (m.prefix_cache_hit_ratio * 100).toFixed(0) + ' %'],
    ['Expert cache hit', m.expert_cache ? m.expert_cache.decode_hit_rate_pct + ' %' : null],
    ['Speculative decoding', m.speculative ? (m.speculative.enabled ? 'on' : 'off') : null], ['Tokens per round', m.speculative?.avg_tokens_per_round]])}
    <h3>GPU (nvidia-smi)</h3>${dl([['Device', hw.gpu_name], ['Utilisation', hw.gpu_util == null ? null : hw.gpu_util + ' %'],
    ['VRAM', hw.gpu_mem_used == null ? null : `${gib(hw.gpu_mem_used)} / ${gib(hw.gpu_mem_total)}`],
    ['Temperature', hw.gpu_temp == null ? null : hw.gpu_temp + ' °C'], ['Power', hw.gpu_power == null ? null : hw.gpu_power + ' W']])}
    <h3>System</h3>${dl([['RAM', hw.ram_used == null ? null : `${gib(hw.ram_used)} / ${gib(hw.ram_total)}`]])}`;
  $('#pclose').onclick = hooks.togglePanel;
}

async function render() {
  const mine = ++seq;
  const stale = () => mine !== seq;
  const { page, id } = route();
  document.body.classList.remove('nav');
  $$('nav a').forEach(a => a.classList.toggle('on', a.dataset.p === page));
  const main = $('#main');
  try {
    if (page === 'chat') { destroyCharts(); await showChat(main, id, hooks); }
    else if (page === 'chats' && id) await views.inspector(main, stale, id);
    else await (views[page === 'chats' ? 'explorer' : page] || views.overview)(main, stale, id, hooks);
  } catch (e) {
    toast(e.message, true);
    if (page === 'chat' && id) location.hash = '#/chat';
  }
  conversations();
}

function listen() {
  let timer;
  new EventSource('/api/events').onmessage = () => {
    clearTimeout(timer);
    timer = setTimeout(() => {
      conversations();
      refreshChat().catch(() => {});
      const { page } = route();
      // Do not redraw a form while it is being typed in.
      if (!['chat', 'settings'].includes(page) && document.activeElement?.tagName !== 'INPUT') render();
    }, 300);
  };
}

document.addEventListener('click', e => {
  if (e.target.closest('[data-menu]')) document.body.classList.toggle('nav');
});
addEventListener('hashchange', render);
shell();
checkStatus().then(render);
listen();
setInterval(panel, 3000);
setInterval(() => { if (!document.hidden && $('#panel').hidden) checkStatus(); }, 15000);
