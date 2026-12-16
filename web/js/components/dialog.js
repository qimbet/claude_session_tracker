import { h } from '../dom.js';
function open(build) {
  return new Promise((resolve) => {
    const dlg = h('dialog', { 'aria-modal': 'true' });
    const done = (v) => { resolve(v); dlg.close(); dlg.remove(); };
    build(dlg, done);
    dlg.addEventListener('cancel', (e) => { e.preventDefault(); done(null); });
    document.body.append(dlg);
    dlg.showModal();
  });
}
export function prompt(title, value = '', label = title) {
  return open((dlg, done) => {
    const input = h('input', { type: 'text', value, 'aria-label': label });
    const form = h('form', { onsubmit: (e) => { e.preventDefault(); done(input.value.trim()); } },
      h('h3', { text: title }), input,
      h('div', { class: 'btns' }, h('button', { type: 'button', onclick: () => done(null) }, 'Cancel'), h('button', { class: 'primary', type: 'submit' }, 'OK')));
    dlg.append(form); setTimeout(() => { input.focus(); input.select(); });
  });
}
export function confirmDlg(title, text) {
  return open((dlg, done) => {
    const ok = h('button', { class: 'primary', type: 'button', onclick: () => done(true) }, 'Confirm');
    dlg.append(h('h3', { text: title }), h('p', { text }),
      h('div', { class: 'btns' }, h('button', { type: 'button', onclick: () => done(false) }, 'Cancel'), ok));
    setTimeout(() => ok.focus());
  }).then((v) => !!v);
}
// options: [{label, value}] -> chosen value or null
export function choose(title, options) {
  return open((dlg, done) => {
    const list = h('div', { class: 'opts' }, options.map((o) => h('button', { type: 'button', onclick: () => done({ v: o.value }) }, o.label)));
    dlg.append(h('h3', { text: title }), list,
      h('div', { class: 'btns' }, h('button', { type: 'button', onclick: () => done(null) }, 'Cancel')));
    setTimeout(() => list.querySelector('button').focus());
  }).then((r) => (r ? r.v : undefined));
}
export function info(title, node) {
  return open((dlg, done) => {
    dlg.append(h('h3', { text: title }), node, h('div', { class: 'btns' }, h('button', { class: 'primary', type: 'button', onclick: () => done(true) }, 'Close')));
  });
}
