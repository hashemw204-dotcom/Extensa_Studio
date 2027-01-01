import { $, $$, esc, icon, api, toast, copy, int, dec, secs, when, NA } from './ui.js';
import { markdown } from './markdown.js';

// Streams keep running while you look at another chat or page.
export const live = new Map();
let conv = null;
let hooks = {};
const estimate = s => Math.ceil(s.length / 4);

export async function showChat(main, id, h) {
  hooks = h;
  conv = id ? await api('/conversations/' + id) : null;
  main.innerHTML = `
  <header><button class="ghost menu" data-menu aria-label="Menu">${icon('menu')}</button>
    <h1>${esc(conv?.title || 'New chat')}</h1><span class="small mut mono">${esc(hooks.model() || 'no model')}</span>
    ${conv ? `<button class="ghost" id="sys" title="System prompt for this chat">${icon('settings')}</button>
    <button class="ghost" id="clear" title="Clear messages">${icon('eraser')}</button>` : ''}
    <button class="ghost" id="tele" title="Live telemetry">${icon('panel-right')}</button></header>
  <div id="sysbox" class="composer" hidden><div class="wrap row">
    <textarea id="systext" rows="3" style="flex:1" placeholder="System prompt for this chat only">${esc(conv?.system_prompt || '')}</textarea>
    <button id="syssave">Save</button></div></div>
  <div id="log"><div class="wrap" id="msgs"></div></div>
  <div class="composer"><div class="wrap">
    <div class="box"><textarea id="input" rows="1" placeholder="Message the model. Enter sends, Shift+Enter adds a line."></textarea>
      <button id="send" class="primary">${icon('send')} Send</button>
      <button id="stop" class="danger" hidden>${icon('square')} Stop</button></div>
    <div class="small mut" id="count">&nbsp;</div></div></div>`;

  const input = $('#input');
  input.value = sessionStorage.getItem('draft:' + (id || '')) || '';
  const grow = () => {
    input.style.height = 'auto';
    input.style.height = input.scrollHeight + 'px';
    $('#count').textContent = input.value ? `${input.value.length} characters, about ${estimate(input.value)} tokens (estimate)` : '\u00a0';
    sessionStorage.setItem('draft:' + (id || ''), input.value);
  };
  input.oninput = grow;
  input.onkeydown = e => { if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) { e.preventDefault(); submit(); } };
  $('#send').onclick = submit;
  $('#stop').onclick = () => api(`/conversations/${conv.id}/stop`, { method: 'POST' }).catch(e => toast(e.message, true));
  $('#tele').onclick = () => hooks.togglePanel();
  if (conv) {
    $('#sys').onclick = () => $('#sysbox').hidden = !$('#sysbox').hidden;
    $('#syssave').onclick = async () => {
      await api('/conversations/' + conv.id, { method: 'PATCH', json: { system_prompt: $('#systext').value } });
      conv.system_prompt = $('#systext').value;
      toast('System prompt saved');
    };
    $('#clear').onclick = async () => {
      if (!confirm('Delete all messages in this chat? Usage statistics are kept.')) return;
      try { await api(`/conversations/${conv.id}/clear`, { method: 'POST' }); hooks.reload(); }
      catch (e) { toast(e.message, true); }
    };
  }
  $('#msgs').onclick = onAction;
  grow();
  draw();
  input.focus();
  $('#log').scrollTop = $('#log').scrollHeight;
}

function draw() {
  const box = $('#msgs');
  if (!box) return;
  const state = conv && live.get(conv.id);
  let msgs = conv?.messages || [];
  if (state) msgs = msgs.filter(m => m.id !== state.messageId);
  box.innerHTML = msgs.length || state ? '' : `<div class="empty"><h2>What are we working on?</h2>
    <p>Everything stays on this computer. Each response is measured and saved automatically.</p></div>`;
  for (const m of msgs) box.append(bubble(m, m === msgs.at(-1)));
  if (state) {
    if (state.userText && msgs.at(-1)?.content !== state.userText) box.append(bubble({ role: 'user', content: state.userText }));
    box.append(state.el);
  } else if (conv?.generating) {
    box.insertAdjacentHTML('beforeend', '<p class="mut">A response is still being generated. It appears here when finished.</p>');
  }
  const busy = !!(state || conv?.generating);
  $('#send').hidden = busy;
  $('#stop').hidden = !busy;
}

function bubble(m, last) {
  const el = document.createElement('div');
  el.className = 'msg ' + m.role;
  el.dataset.id = m.id || '';
  if (m.role === 'user') {
    el.innerHTML = `<div class="body"></div><div class="meta">${m.id ? `<span>${when(m.created_at)}</span>
      <button class="ghost" data-act="edit">${icon('pencil', 13)} Edit</button>
      <button class="ghost" data-act="copy">${icon('copy', 13)} Copy</button>` : ''}</div>`;
    $('.body', el).textContent = m.content;
    return el;
  }
  const t = m.turn || {};
  const state = m.status === 'complete' ? (t.finish_reason === 'length' ? '<span class="badge warn">hit token limit</span>' : '')
    : `<span class="badge ${m.status === 'error' ? 'bad' : 'warn'}">${esc(m.status)}</span>`;
  const tokens = t.completion_tokens != null ? `<span class="num">${int(t.completion_tokens)}</span> tokens`
    : t.estimated_completion_tokens != null ? `<span class="num">≈${int(t.estimated_completion_tokens)}</span> tokens (estimate)` : 'tokens N/A';
  el.innerHTML = `${m.reasoning ? '<details class="think"><summary>Reasoning</summary><div></div></details>' : ''}
    <div class="body"></div>${t.error ? `<p class="error">${esc(t.error)}</p>` : ''}
    <div class="meta">${state}<span>${when(m.created_at)}</span><span class="num">${secs(t.duration_ms)}</span><span>${tokens}</span>
      <span class="num">${t.tok_per_sec == null ? 'tok/s N/A' : dec(t.tok_per_sec) + ' tok/s'}</span>
      <button class="ghost" data-act="copy">${icon('copy', 13)} Copy</button>
      <button class="ghost" data-act="regenerate">${icon('refresh-cw', 13)} Regenerate</button>
      ${last ? '<button class="ghost" data-act="continue">Continue</button>' : ''}
      <button class="ghost" data-act="info">${icon('info', 13)} Response info</button></div>
    <div class="tele" hidden>${details(t)}</div>`;
  if (m.reasoning) $('.think div', el).textContent = m.reasoning;
  markdown($('.body', el), m.content);
  return el;
}

function details(t) {
  const source = JSON.parse(t.provenance || '{}');
  const rows = [['Model', t.model || NA], ['Time to first token', secs(t.ttft_ms)], ['Prefill', secs(t.prefill_ms)],
    ['Duration', secs(t.duration_ms)], ['Prompt tokens', int(t.prompt_tokens)], ['of which cached', int(t.cached_tokens)],
    ['Completion tokens', int(t.completion_tokens)], ['of which reasoning', int(t.reasoning_tokens)],
    ['Total tokens', int(t.total_tokens)], ['End-to-end tok/s', dec(t.tok_per_sec)], ['Decode tok/s', dec(t.decode_tok_per_sec)],
    ['Context limit', int(t.context_limit)], ['Model woke from sleep', t.cold_start == null ? NA : t.cold_start ? 'yes' : 'no'],
    ['GPU utilisation avg', t.gpu_util_avg == null ? NA : dec(t.gpu_util_avg, 0) + ' %'],
    ['VRAM peak', t.gpu_mem_used_max == null ? NA : int(t.gpu_mem_used_max) + ' MiB'],
    ['Token source', source.tokens || NA], ['Status', t.status || NA]];
  return rows.map(([k, v]) => `<div><span class="mut">${k}</span><span class="num">${esc(v)}</span></div>`).join('');
}

function onAction(e) {
  const codeButton = e.target.closest('[data-copycode]');
  if (codeButton) return copy(codeButton.closest('.code').querySelector('code').textContent);
  const button = e.target.closest('[data-act]');
  if (!button) return;
  const el = button.closest('.msg');
  const m = conv.messages.find(x => x.id === el.dataset.id);
  const act = button.dataset.act;
  if (act === 'copy') return copy(m.content);
  if (act === 'info') { const d = $('.tele', el); d.hidden = !d.hidden; return; }
  if (live.has(conv.id) || conv.generating) return toast('Wait for the current response, or stop it', true);
  if (act === 'continue') return run({ mode: 'continue' });
  if (act === 'regenerate') {
    conv.messages = conv.messages.slice(0, conv.messages.indexOf(m));
    return run({ mode: 'regenerate', message_id: m.id });
  }
  if (act === 'edit') {
    el.innerHTML = `<textarea rows="4" style="width:100%"></textarea><div class="meta">
      <span>Later messages are replaced.</span><button data-cancel>Cancel</button><button class="primary" data-save>Send edited message</button></div>`;
    const ta = $('textarea', el);
    ta.value = m.content;
    ta.focus();
    $('[data-cancel]', el).onclick = draw;
    $('[data-save]', el).onclick = () => {
      if (!ta.value.trim()) return;
      conv.messages = conv.messages.slice(0, conv.messages.indexOf(m));
      run({ mode: 'edit', message_id: m.id, content: ta.value }, ta.value);
    };
  }
}

async function submit() {
  const input = $('#input');
  const text = input.value;
  if (!text.trim() || (conv && (live.has(conv.id) || conv.generating))) return;
  input.value = '';
  sessionStorage.removeItem('draft:' + (conv?.id || ''));
  input.oninput();
  if (!conv) {
    const { id } = await api('/conversations', { method: 'POST' });
    conv = { id, title: 'New chat', messages: [], system_prompt: '' };
    history.replaceState(null, '', '#/chat/' + id);
  }
  run({ mode: 'send', content: text }, text);
}

async function run(request, userText) {
  const cid = conv.id;
  const el = document.createElement('div');
  el.className = 'msg assistant';
  el.innerHTML = `<details class="think" open hidden><summary>Reasoning</summary><div></div></details><div class="body"></div>
    <span class="cursor"></span><div class="meta"><span class="phase">Waiting for Extensa…</span></div>`;
  const state = { el, userText, text: '', reasoning: '', started: performance.now(), phase: 'Processing the prompt' };
  live.set(cid, state);
  draw();
  let pending = false, finished = false;
  const stick = () => { const log = $('#log'); if (log && log.scrollHeight - log.scrollTop - log.clientHeight < 90) log.scrollTop = log.scrollHeight; };
  const paint = () => {
    pending = false;
    if (finished) return;
    const think = $('.think', el);
    think.hidden = !state.reasoning;
    $('div', think).textContent = state.reasoning;
    if (state.text) markdown($('.body', el), state.text, true);
    stick();
  };
  const clock = setInterval(() => {
    const n = estimate(state.text + state.reasoning);
    $('.phase', el).textContent = `${state.phase}, ${secs(performance.now() - state.started)}${n ? `, ≈${n} tokens (estimate)` : ''}`;
  }, 250);
  setTimeout(stick, 0);
  const log = $('#log');
  if (log) log.scrollTop = log.scrollHeight;
  try {
    const res = await fetch(`/api/conversations/${cid}/chat`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(request) });
    if (!res.ok) throw new Error((await res.json().catch(() => ({}))).error || 'Request failed');
    hooks.sidebar();
    const reader = res.body.pipeThrough(new TextDecoderStream()).getReader();
    let buffer = '';
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += value;
      const events = buffer.split('\n\n');
      buffer = events.pop();
      for (const raw of events) {
        const ev = JSON.parse(raw.slice(6));
        if (ev.type === 'start') state.messageId = ev.message_id;
        if (ev.type === 'prefill') state.phase = 'Generating';
        if (ev.type === 'content') { state.text += ev.text; state.phase = 'Writing'; }
        if (ev.type === 'reasoning') { state.reasoning += ev.text; state.phase = 'Reasoning'; }
        if (ev.type === 'done' && ev.error) toast(ev.error, true);
        if (!pending) { pending = true; setTimeout(paint, 80); }
      }
    }
  } catch (e) {
    toast(e.message, true);
    if (request.mode === 'send' && !state.messageId && $('#input')) $('#input').value = userText;
  } finally {
    finished = true;
    clearInterval(clock);
    live.delete(cid);
    hooks.sidebar();
    // Show the saved version, only if the user is still on this chat.
    if (conv?.id === cid && $('#msgs')) {
      try {
        conv = await api('/conversations/' + cid);
        $('header h1').textContent = conv.title;
        draw();
        stick();
      } catch (e) { toast(e.message, true); }
    }
  }
}

export async function refreshChat() {
  if (!conv?.generating || live.has(conv.id) || !$('#msgs')) return;
  conv = await api('/conversations/' + conv.id);
  draw();
}
