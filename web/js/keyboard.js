// Global shortcuts. actions: {focus, copy, pin, rename, move, reorder, newSession, help}
const rowOf = (el) => el && el.closest && el.closest('.row');
export function install(a) {
  document.addEventListener('keydown', (e) => {
    const t = e.target;
    const typing = t.matches && t.matches('input,textarea,select');
    if (typing) return;
    if (document.querySelector('dialog[open]')) return;
    const row = rowOf(t);
    const sid = row && row.dataset.sid;
    if (e.key === '?') { e.preventDefault(); a.help(); return; }
    if (!row) return;
    if (e.altKey && (e.key === 'ArrowUp' || e.key === 'ArrowDown')) { e.preventDefault(); a.reorder(sid, e.key === 'ArrowUp' ? -1 : 1); return; }
    if (e.altKey && (e.key === 'ArrowLeft' || e.key === 'ArrowRight')) { e.preventDefault(); a.move(sid); return; }
    if (e.ctrlKey || e.metaKey || e.altKey) return;
    if (t !== row) return; // let inner buttons handle Enter/Space
    const k = e.key;
    if (k === 'Enter') { e.preventDefault(); a.focus(sid); }
    else if (k === 'j' || k === 'k') {
      const rows = [...document.querySelectorAll('.row')];
      const n = rows[rows.indexOf(row) + (k === 'j' ? 1 : -1)];
      if (n) n.focus();
    }
    else if (k === 'c') a.copy(sid);
    else if (k === 'p') a.pin(sid);
    else if (k === 'F2') { e.preventDefault(); a.rename(sid); }
    else if (k === 'm') a.move(sid);
    else if (k === 'n') a.newSession(sid);
  });
}
