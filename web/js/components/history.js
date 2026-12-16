import { h, short } from '../dom.js';
import { copyBtn } from './row.js';
// props: {items,total,offset,query}; cb: {copy,restore,more,snaps,page}
const HEAD_HELP = { Name: 'Session name', 'Session id': 'Unique id; copy it to resume with claude --resume', Project: 'Project the session ran in',
  Folder: 'Working folder when it started', Closed: 'When the session ended', Snapshots: 'Number of saved summaries of this session', Actions: 'Restore it or read its snapshots' };
export function render(p, cb) {
  if (!p.items.length) return h('div', { class: 'empty' }, p.query ? 'No matching sessions' : 'No closed sessions in the last 60 days');
  const fmt = (ms) => (ms ? new Date(ms).toLocaleString() : '');
  const body = p.items.map((s) => {
    const snapBox = h('div', { class: 'snapbox' });
    const exp = h('button', { type: 'button', 'aria-expanded': 'false', title: 'Show the summaries saved from this session (what it built)', onclick: async () => {
      const open = exp.getAttribute('aria-expanded') === 'true';
      exp.setAttribute('aria-expanded', String(!open));
      snapBox.replaceChildren();
      if (!open) snapBox.append(await cb.snaps(s));
    } }, 'View snapshots');
    return h('tr', { 'data-sid': s.session_id },
      h('td', {}, s.name), h('td', {}, h('span', { class: 'sid', title: s.session_id }, short(s.session_id)), ' ', copyBtn(s.session_id, cb.copy)),
      h('td', {}, s.project_key || ''), h('td', { class: 'cwd' }, s.cwd || ''), h('td', {}, fmt(s.closed_at)), h('td', {}, String(s.snapshot_count || 0)),
      h('td', {}, h('button', { type: 'button', class: 'primary', title: 'Resume this session in a new terminal and put it back on a card', onclick: () => cb.restore(s) }, 'Restore Session'), ' ', exp, snapBox));
  });
  const from = p.offset + 1, to = p.offset + p.items.length;
  return h('div', {}, h('table', { class: 'hist' },
    h('thead', {}, h('tr', {}, ['Name', 'Session id', 'Project', 'Folder', 'Closed', 'Snapshots', 'Actions'].map((t) => h('th', { scope: 'col', title: HEAD_HELP[t] }, t)))),
    h('tbody', {}, body)),
    h('div', { class: 'pager' },
      h('button', { type: 'button', title: 'Show newer sessions', disabled: p.offset <= 0, onclick: () => cb.page(-1) }, 'Previous'),
      h('span', {}, `${from}–${to} of ${p.total}`),
      h('button', { type: 'button', title: 'Show older sessions', disabled: to >= p.total, onclick: () => cb.page(1) }, 'Next')));
}
