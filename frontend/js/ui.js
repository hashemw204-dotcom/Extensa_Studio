import { icon } from './icons.js';
export { icon };
export const $ = (s, el = document) => el.querySelector(s);
export const $$ = (s, el = document) => [...el.querySelectorAll(s)];
export const esc = v => String(v ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
export const NA = 'N/A';
export const int = v => v == null ? NA : Math.round(v).toLocaleString('en-US');
export const dec = (v, d = 1) => v == null ? NA : Number(v).toFixed(d);
export const secs = ms => ms == null ? NA : ms < 1000 ? `${Math.round(ms)} ms` : ms < 120000 ? `${(ms / 1000).toFixed(1)} s` : ms < 7200000 ? `${(ms / 60000).toFixed(1)} min` : `${(ms / 3600000).toFixed(1)} h`;
export const when = ts => ts ? new Date(ts * 1000).toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' }) : NA;

let timer;
export function toast(text, bad = false) {
  const t = $('#toast');
  t.textContent = text;
  t.className = 'show' + (bad ? ' bad' : '');
  clearTimeout(timer);
  timer = setTimeout(() => t.className = '', bad ? 9000 : 3000);
}

export async function api(path, opts = {}) {
  if (opts.json !== undefined) {
    opts.body = JSON.stringify(opts.json);
    opts.headers = { 'Content-Type': 'application/json' };
  }
  let res;
  try { res = await fetch('/api' + path, opts); }
  catch { throw new Error('EXTENSA STUDIO is not running. Start it again with START_EXTENSA_STUDIO.bat.'); }
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.error || `Request failed (${res.status})`);
  return data;
}

export async function copy(text) {
  try { await navigator.clipboard.writeText(text); toast('Copied'); }
  catch { toast('The browser blocked clipboard access', true); }
}
