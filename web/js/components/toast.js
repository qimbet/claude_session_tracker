import { h } from '../dom.js';
export function toast(msg, opts = {}) {
  const box = document.getElementById('toasts');
  const t = h('div', { class: 'toast' + (opts.error ? ' err' : ''), role: opts.error ? 'alert' : null }, h('span', { text: msg }));
  const close = () => t.remove();
  if (opts.undo) {
    const b = h('button', { type: 'button', onclick: async () => { close(); try { await opts.undo(); } catch (e) { toast('Undo failed: ' + e.message, { error: true }); } } }, 'Undo');
    t.append(b);
  }
  box.append(t);
  setTimeout(close, opts.undo ? 8000 : 4000);
  return t;
}
