import { esc, icon } from './ui.js';

export function markdown(el, text, streaming = false) {
  // While streaming, close an open code fence so half a block is not rendered as prose.
  if (streaming && (text.match(/^\s*```/gm) || []).length % 2) text += '\n```';
  el.innerHTML = DOMPurify.sanitize(marked.parse(text, { gfm: true, breaks: true }),
    { FORBID_TAGS: ['img', 'style', 'form', 'input', 'button'], FORBID_ATTR: ['style'] });
  el.querySelectorAll('a').forEach(a => { a.target = '_blank'; a.rel = 'noopener noreferrer'; });
  el.querySelectorAll('pre > code').forEach(code => {
    const lang = (code.className.match(/language-([\w+#-]+)/) || [])[1] || '';
    if (!streaming) hljs.highlightElement(code);
    const box = document.createElement('div');
    box.className = 'code';
    box.innerHTML = `<div class="bar"><span>${esc(lang || 'text')}</span><button class="ghost" data-copycode>${icon('copy', 13)} Copy code</button></div>`;
    code.parentElement.replaceWith(box);
    const pre = document.createElement('pre');
    pre.append(code);
    box.append(pre);
  });
}
