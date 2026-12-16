import { h } from '../dom.js';
import { render as row } from './row.js';
export function render(sessions, collapsed, cb) {
  const toggle = h('button', { type: 'button', class: 'icon-btn', 'aria-expanded': String(!collapsed),
    'aria-label': collapsed ? 'Expand unsorted sidebar' : 'Collapse unsorted sidebar', title: collapsed ? 'Show the unsorted sessions list' : 'Collapse this list to save space', onclick: cb.toggle }, collapsed ? '»' : '«');
  const badge = h('span', { class: 'badge', 'aria-label': sessions.length + ' unsorted', title: 'Running sessions not yet placed in a card: drag them into one' }, sessions.length);
  if (collapsed) return [toggle, h('div', { style: 'margin-top:8px' }, badge)];
  const list = h('ul', { class: 'rows', 'data-drop': 'unsorted', 'aria-label': 'Unsorted sessions' });
  if (!sessions.length) list.append(h('li', { class: 'empty' }, 'All sessions sorted'));
  sessions.forEach((s) => list.append(row(s, cb)));
  const add = h('button', { type: 'button', class: 'primary', title: 'Open a new terminal running claude (unsorted until you drag it into a card)', onclick: cb.newSession }, '+ New claude session');
  return [h('div', { class: 'side-head' }, h('span', {}, 'Unsorted ', badge), toggle), add, list];
}
