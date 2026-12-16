import { h } from '../dom.js';
import { render as row, openMenu } from './row.js';

// cb: row callbacks + {newSession, renameCard, menu, collapse}
export function render(card, sessions, cb) {
  const list = h('ul', { class: 'rows', 'data-drop': String(card.card_id), 'aria-label': `Sessions in ${card.title}` });
  if (card.collapsed) {
    const n = (card.sessions || sessions).length;
    if (n) list.append(h('li', { class: 'stripes', title: n + (n === 1 ? ' session' : ' sessions') + ' in this card (open and closed). Click the header to expand.', 'aria-label': n + ' sessions' },
      Array.from({ length: Math.min(n, 40) }, () => h('i'))));
  } else {
    if (!sessions.length) list.append(h('li', { class: 'empty' }, 'Drag sessions here or start a new one'));
    sessions.forEach((s) => list.append(row(s, cb)));
  }
  const title = h('h2', { text: card.title, title: 'Card: a group of related sessions. ' + (card.default_cwd ? 'New sessions start in ' + card.default_cwd : 'No default folder set (use ⋯).') });
  const head = h('div', { class: 'card-head', title: 'Click to ' + (card.collapsed ? 'expand' : 'collapse') + ' this card. Right-click for more.' }, title,
      h('button', { type: 'button', class: 'primary', title: 'Open a new terminal running claude, placed in this card' + (card.default_cwd ? ' (in ' + card.default_cwd + ')' : ''), onclick: () => cb.newSession(card) }, '+ New claude session'),
      h('button', { type: 'button', title: 'Change this card\'s title', onclick: () => cb.renameCard(card) }, 'Rename card'),
      h('button', { type: 'button', class: 'icon-btn', 'aria-label': 'More card actions for ' + card.title, 'aria-haspopup': 'dialog', title: 'More: set default folder, collapse, or delete this card', onclick: () => cb.menu(card) }, '⋯'));
  head.addEventListener('click', (e) => { if (!e.target.closest('button,input')) cb.toggleCollapse(card); });
  head.addEventListener('contextmenu', (e) => {
    if (e.target.closest('input')) return;
    e.preventDefault();
    openMenu(e.clientX, e.clientY, [[card.collapsed ? 'Expand' : 'Collapse', () => cb.toggleCollapse(card)], ['Rename card…', () => cb.renameCard(card)], ['More…', () => cb.menu(card)]]);
  });
  return h('section', { class: 'card' + (card.collapsed ? ' collapsed' : ''), 'data-card': String(card.card_id), 'aria-label': 'Card ' + card.title }, head, list);
}
