import { h, ago, short } from '../dom.js';
import { render as meter } from './meter.js';

export const STATUS = {
  working: ['Working', '↻'], needs_input: ['Needs input', '🔔'], recently_completed: ['Recently completed', '✓'],
  idle: ['Ready', '❯'], stalled: ['Stalled', '⚠'], rate_limited: ['Rate limited', '⏱'],
  closed: ['Closed', '○'], unknown: ['Unknown', '?'],
};
const STATUS_HELP = {
  working: 'Claude is generating or running tools right now.',
  needs_input: 'Claude is waiting for you: a question or a permission prompt. Go answer it.',
  recently_completed: 'Claude just finished a turn. Check the result.',
  idle: 'Ready for your next prompt. Nothing is running.',
  stalled: 'Marked working, but no activity for a while. It may be hung or waiting on something slow.',
  rate_limited: 'Hit a usage limit. It will resume when the limit resets.',
  closed: 'This session has ended. Restore it from History to continue.',
  unknown: 'Status not known yet: no transcript data has been read for this session.',
};
export function pill(status, detail) {
  const [label, icon] = STATUS[status] || STATUS.unknown;
  const sp = h('span', { 'aria-hidden': 'true', class: status === 'working' ? 'spin' : '' }, icon);
  return h('span', { class: 'pill ' + (STATUS[status] ? status : 'unknown'), title: (STATUS_HELP[status] || STATUS_HELP.unknown) + (detail ? ' (' + detail + ')' : '') }, sp, label);
}
export function copyBtn(sid, onCopy) {
  return h('button', { type: 'button', class: 'icon-btn', title: 'Copy the full session id (use it with `claude --resume <id>`)', 'aria-label': 'Copy session id ' + short(sid),
    onclick: (e) => { e.stopPropagation(); onCopy(sid); } }, '⧉');
}

// cb: {focus, copy, pin, rename, restore, dismiss, dragstart, dragend}
// Stable per-session palette slot (0-5); the actual hue comes from the current season's --h0..--h5.
export function hueOf(id) {
  let n = 0;
  for (const ch of String(id || '')) n = (n * 31 + ch.charCodeAt(0)) >>> 0;
  return n % 6;
}
export function render(s, cb) {
  const closed = s.status === 'closed' || !!s.closed_at;
  const li = h('li', { class: 'row' + (closed ? ' closed' : '') + (s.status === 'needs_input' ? ' needs-you' : ''), 'data-sid': s.session_id, tabindex: '0', title: 'Click: bring this session\'s terminal window to the front. Drag: reorder or move. Right-click or F2: rename.', style: `--hue:var(--h${hueOf(s.session_id)})`,
    'aria-label': `${s.name}, ${(STATUS[s.status] || STATUS.unknown)[0]}. Enter to focus window, F2 rename, M move.` });
  const handle = h('button', { type: 'button', class: 'handle', tabindex: '-1', 'aria-hidden': 'true', title: 'Drag anywhere on the tile to reorder it or move it to another card' }, '⠿');
  li.draggable = true; // whole tile is the drag source; text inputs (inline rename) opt out so selection works
  li.addEventListener('pointerdown', (e) => { li.draggable = !e.target.closest('input'); });
  li.addEventListener('dragstart', (e) => { if (cb.canDrag && !cb.canDrag()) { e.preventDefault(); return; } e.dataTransfer.setData('text/plain', s.session_id); e.dataTransfer.effectAllowed = 'move'; li.classList.add('dragging'); cb.dragstart(s.session_id); });
  li.addEventListener('dragend', () => { li.draggable = true; li.classList.remove('dragging'); cb.dragend(); });

  const name = h('span', { class: 'name', title: (s.cwd ? 'Folder: ' + s.cwd + '. ' : '') + 'Double-click to rename.', text: s.name });
  name.addEventListener('dblclick', (e) => { e.stopPropagation(); cb.rename(s, li); });
  const main = h('div', { class: 'main' }, name,
    h('span', { class: 'sid', title: 'Session id ' + s.session_id, text: short(s.session_id) }),
    copyBtn(s.session_id, cb.copy), pill(s.status, s.detail), meter(s.context),
    h('span', { class: 'sid', title: 'Time since this session last did anything', text: ago(s.last_activity_at) }));
  const acts = h('div', { class: 'acts' },
    cb.noPin ? null : h('button', { type: 'button', class: 'icon-btn', 'aria-pressed': String(!!s.pinned), title: s.pinned ? 'Unpin: this tile can leave the card when the session closes' : 'Pin: keep this tile in its card even after the session closes',
      'aria-label': (s.pinned ? 'Unpin ' : 'Pin ') + s.name, onclick: (e) => { e.stopPropagation(); cb.pin(s); } }, '📌'));
  if (closed && s.pinned) {
    acts.append(h('button', { type: 'button', title: 'Start this session again (claude --resume) in a new terminal', onclick: (e) => { e.stopPropagation(); cb.restore(s); } }, 'Restore'),
      h('button', { type: 'button', title: 'Take this closed session off the card (it stays in History)', onclick: (e) => { e.stopPropagation(); cb.dismiss(s); } }, 'Remove from card'));
  }
  li.append(handle, main, acts);
  const blurb = s.summary || s.last_prompt;
  if (blurb) li.append(h('div', { class: 'sub' + (s.summary ? ' arc' : ''), text: blurb,
    title: s.summary ? 'The arc of this session, summarised by Haiku: ' + s.summary : 'Your most recent prompt (an arc summary appears once Haiku has read the session): ' + s.last_prompt }));
  li.addEventListener('contextmenu', (e) => {
    if (e.target.closest('input')) return;
    e.preventDefault();
    openMenu(e.clientX, e.clientY, [['Rename…', () => cb.rename(s, li)], ...(closed ? [] : [['Close session', () => cb.close(s)]])]);
  });
  li.addEventListener('click', (e) => { if (!e.target.closest('button,input')) cb.focus(s); });
  return li;
}

export function openMenu(x, y, items) {
  document.querySelectorAll('.ctx-menu').forEach((m) => m.remove());
  const menu = h('div', { class: 'ctx-menu', role: 'menu' });
  const close = () => { menu.remove(); document.removeEventListener('pointerdown', away, true); document.removeEventListener('keydown', esc, true); };
  const away = (e) => { if (!menu.contains(e.target)) close(); };
  const esc = (e) => { if (e.key === 'Escape') close(); };
  for (const [label, fn] of items) menu.append(h('button', { type: 'button', role: 'menuitem', onclick: () => { close(); fn(); } }, label));
  document.body.append(menu);
  menu.style.left = Math.min(x, innerWidth - menu.offsetWidth - 4) + 'px';
  menu.style.top = Math.min(y, innerHeight - menu.offsetHeight - 4) + 'px';
  document.addEventListener('pointerdown', away, true); document.addEventListener('keydown', esc, true);
  menu.querySelector('button').focus();
}
