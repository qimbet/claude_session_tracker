// HTML5 drag-and-drop with delegated listeners. onDrop(sid, cardId|null, index).
import { state } from './store.js';
let dragSid = null;
const line = document.createElement('li');
line.className = 'drop-line';
line.setAttribute('aria-hidden', 'true');

function indexAt(list, y) {
  const rows = [...list.querySelectorAll(':scope > .row')].filter((r) => r.dataset.sid !== dragSid);
  for (let i = 0; i < rows.length; i++) {
    const b = rows[i].getBoundingClientRect();
    if (y < b.top + b.height / 2) return { i, before: rows[i] };
  }
  return { i: rows.length, before: null };
}
export function start(sid) { dragSid = sid; state.dragging = true; }
export function end() {
  dragSid = null; state.dragging = false; line.remove();
  document.querySelectorAll('.dragover').forEach((e) => e.classList.remove('dragover'));
}
export function install(onDrop) {
  document.addEventListener('dragover', (e) => {
    const list = e.target.closest && e.target.closest('[data-drop]');
    if (!list || !dragSid) return;
    e.preventDefault();
    e.dataTransfer.dropEffect = 'move';
    document.querySelectorAll('.dragover').forEach((x) => x !== list && x.classList.remove('dragover'));
    list.classList.add('dragover');
    const { before } = indexAt(list, e.clientY);
    if (before) list.insertBefore(line, before); else list.append(line);
  });
  document.addEventListener('drop', (e) => {
    const list = e.target.closest && e.target.closest('[data-drop]');
    if (!list || !dragSid) return;
    e.preventDefault();
    const { i } = indexAt(list, e.clientY);
    const sid = dragSid;
    end();
    onDrop(sid, list.dataset.drop === 'unsorted' ? null : Number(list.dataset.drop), i);
  });
}
