import { h, short } from './dom.js';
import { get, post, patch, put, del, enc } from './api.js';
import * as store from './store.js';
import { state } from './store.js';
import * as dnd from './dnd.js';
import * as kb from './keyboard.js';
import { render as renderCard } from './components/card.js';
import { render as renderSidebar } from './components/sidebar.js';
import { render as renderHistory } from './components/history.js';
import { toast } from './components/toast.js';
import * as dlg from './components/dialog.js';
// Colours come from the shared seasonal theme; styles.css has fallbacks if it is missing.
import('/theme/theme.js').then((t) => t.install()).catch((e) => console.warn('seasonal theme unavailable', e));

const $ = (id) => document.getElementById(id);
const EXT = 'session-tracker-focus@claude-workspace.local';
const errToast = (e) => toast(e.message || String(e), { error: true });
let dirty = false;

// ---------- actions ----------
async function copy(sid) {
  try { await navigator.clipboard.writeText(sid); toast('Copied ' + short(sid)); }
  catch (e) {
    const ta = h('textarea', { style: 'position:fixed;opacity:0' }, sid);
    document.body.append(ta); ta.select();
    let ok = false; try { ok = document.execCommand('copy'); } catch (_) { /* ignore */ }
    ta.remove(); toast(ok ? 'Copied ' + short(sid) : 'Copy failed: ' + sid, { error: !ok });
  }
}
async function focusSession(s) {
  try {
    const r = await post(`/api/sessions/${enc(s.session_id)}/focus`);
    if (!r.ok) toast(`Could not raise window: ${r.reason || 'unknown reason'}`, { error: true });
  } catch (e) { errToast(e); }
}
async function reloadBoard() { try { store.setBoard(await get('/api/board')); } catch (e) { /* banner covers it */ } }
async function doMove(sid, cardId, index, undoable = true) {
  const prev = store.moveLocal(sid, cardId, index);
  try {
    store.setBoard(await post(`/api/sessions/${enc(sid)}/move`, { card_id: cardId, position: index }));
    if (undoable) toast('Moved', { undo: () => doMove(sid, prev.card_id, prev.position, false) });
  } catch (e) { errToast(e); reloadBoard(); }
}
async function pin(s) {
  if (!s || !store.cardOf(s.session_id)) { toast('Move the session into a card to pin it'); return; }
  const want = !s.pinned;
  try {
    await post(`/api/sessions/${enc(s.session_id)}/pin`, { pinned: want });
    if (!want) toast('Unpinned', { undo: () => post(`/api/sessions/${enc(s.session_id)}/pin`, { pinned: true }) });
  } catch (e) { errToast(e); }
}
function renameInline(s, li) {
  const nameEl = li.querySelector('.name');
  if (!nameEl || state.editing) return;
  state.editing = true;
  const input = h('input', { type: 'text', class: 'rename', value: s.name, 'aria-label': 'Session name' });
  let finished = false;
  const finish = async (save) => {
    if (finished) return; finished = true; state.editing = false; dirty = true; // D10: always restore the name span
    if (save) {
      const v = input.value.trim();
      try { await patch(`/api/sessions/${enc(s.session_id)}`, { user_name: v || null }); } catch (e) { errToast(e); }
    }
    li.focus(); flush();
  };
  input.addEventListener('keydown', (e) => { e.stopPropagation(); if (e.key === 'Enter') finish(true); else if (e.key === 'Escape') finish(false); });
  input.addEventListener('blur', () => finish(true));
  input.addEventListener('click', (e) => e.stopPropagation());
  nameEl.replaceWith(input); input.focus(); input.select();
}
async function restore(s, cardId) {
  try {
    const body = cardId === undefined ? {} : { card_id: cardId };
    await post(`/api/sessions/${enc(s.session_id)}/restore`, body);
    toast('Restoring ' + s.name + ' in a new terminal window');
  } catch (e) { errToast(e); }
}
async function closeSession(s) {
  if (!await dlg.confirmDlg('Close ' + s.name + '?', 'This ends the running Claude process.')) return;
  try { await post(`/api/sessions/${enc(s.session_id)}/close`); toast('Closing ' + s.name + '…'); }
  catch (e) { errToast(e); }
}
async function dismiss(s) {
  const card = store.cardOf(s.session_id);
  const idx = card ? card.sessions.findIndex((x) => x.session_id === s.session_id) : 0;
  try {
    await post(`/api/sessions/${enc(s.session_id)}/dismiss`);
    toast('Moved to Session History', { undo: async () => {
      await doMove(s.session_id, card && card.card_id, idx, false);
      if (s.pinned && card) await post(`/api/sessions/${enc(s.session_id)}/pin`, { pinned: true }); // D13
    } });
  } catch (e) { errToast(e); }
}
async function newSession(card) {
  const name = await dlg.prompt('Name this session', '', 'Session name');
  if (name === null) return; // cancelled; an empty name is allowed (falls back to auto-naming)
  try { await post(`/api/cards/${card.card_id}/new-session`, { name }); toast(`Starting ${name || 'claude'} in ${card.default_cwd || 'default folder'}…`); }
  catch (e) { errToast(e); }
}
async function newUnsortedSession() {
  const name = await dlg.prompt('Name this session', '', 'Session name');
  if (name === null) return;
  try { await post('/api/new-session', { name }); toast(`Starting ${name || 'claude'} (unsorted)…`); }
  catch (e) { errToast(e); }
}
async function renameCard(card) {
  const v = await dlg.prompt('Rename card', card.title, 'Card title');
  if (!v) return;
  try { await patch(`/api/cards/${card.card_id}`, { title: v }); } catch (e) { errToast(e); }
}
async function addCard() {
  const v = await dlg.prompt('New card title', '', 'Card title');
  if (!v) return;
  try { await post('/api/cards', { title: v }); } catch (e) { errToast(e); }
}
async function cardMenu(card) {
  const c = await dlg.choose(card.title, [
    { label: 'Set default folder…', value: 'cwd' },
    { label: card.collapsed ? 'Expand card' : 'Collapse card', value: 'collapse' },
    { label: 'Delete card', value: 'delete' }]);
  try {
    if (c === 'cwd') {
      const v = await dlg.prompt('Default folder', card.default_cwd || '', 'Default folder');
      if (v !== null) await patch(`/api/cards/${card.card_id}`, { default_cwd: v || null });
    } else if (c === 'collapse') await patch(`/api/cards/${card.card_id}`, { collapsed: !card.collapsed });
    else if (c === 'delete') {
      if (!await dlg.confirmDlg('Delete card?', `"${card.title}" will be removed; its sessions become unsorted or move to History.`)) return;
      const members = card.sessions.map((s) => ({ id: s.session_id, pinned: !!s.pinned }));
      await del(`/api/cards/${card.card_id}`);
      toast('Card deleted', { undo: async () => {
        const nc = await post('/api/cards', { title: card.title, default_cwd: card.default_cwd });
        for (let i = 0; i < members.length; i++) {
          await post(`/api/sessions/${enc(members[i].id)}/move`, { card_id: nc.card_id, position: i });
          if (members[i].pinned) await post(`/api/sessions/${enc(members[i].id)}/pin`, { pinned: true }); // D13
        }
        await reloadBoard();
      } });
    }
  } catch (e) { errToast(e); }
}
async function moveMenu(sid) {
  const opts = state.cards.map((c) => ({ label: c.title, value: c.card_id }));
  opts.push({ label: 'Unsorted', value: null });
  const v = await dlg.choose('Move to…', opts);
  if (v === undefined) return;
  const n = v === null ? 0 : state.cards.find((c) => c.card_id === v).sessions.length;
  await doMove(sid, v, n);
  focusRow(sid);
}
function reorder(sid, dir) {
  const card = store.cardOf(sid);
  if (!card) return;
  const i = card.sessions.findIndex((s) => s.session_id === sid);
  const j = i + dir;
  if (j < 0 || j >= card.sessions.length) return;
  doMove(sid, card.card_id, j).then(() => focusRow(sid));
}
function focusRow(sid) {
  const el = document.querySelector(`.row[data-sid="${CSS.escape(sid)}"]`);
  if (el) el.focus();
}
async function settingsDialog() {
  let cur = false, arc = true;
  try { const st = await get('/api/settings'); cur = !!st.snapshot_prompts; arc = st.arc_summaries !== false; } catch (e) { errToast(e); return; }
  const arcBox = h('input', { type: 'checkbox', id: 'arc-summaries', role: 'switch', title: 'Sends a trimmed digest of each session transcript to Anthropic (Haiku via your claude login) to write the one-line summary on each tile' });
  arcBox.checked = arc;
  arcBox.addEventListener('change', async () => {
    try { await put('/api/settings', { arc_summaries: arcBox.checked ? '1' : '0' }); toast('Session summaries ' + (arcBox.checked ? 'on' : 'off')); }
    catch (e) { arcBox.checked = !arcBox.checked; errToast(e); }
  });
  const box = h('input', { type: 'checkbox', id: 'snap-prompts', role: 'switch' });
  box.checked = cur;
  box.addEventListener('change', async () => {
    try { await put('/api/settings', { snapshot_prompts: box.checked }); toast('Snapshot prompts ' + (box.checked ? 'on' : 'off')); }
    catch (e) { box.checked = !box.checked; errToast(e); }
  });
  dlg.info('Settings', h('div', { class: 'opts' }, h('label', {}, box, ' Snapshot prompts (Claude asks to save a snapshot at ~30/60/90% context)'),
    h('label', {}, arcBox, ' Tile summaries (Haiku reads a trimmed transcript digest to describe each session)')));
}
async function renderContextPane() {
  const main = $('main');
  main.replaceChildren(h('div', { class: 'empty' }, 'Loading\u2026'));
  let groups, path;
  try { const r = await get('/api/global-context'); groups = r.groups; path = r.path; } catch (e) { errToast(e); return; }
  if (state.tab !== 'context') return;
  const list = h('div', { class: 'gc-list' });
  const addGroup = (g) => {
    const name = h('input', { type: 'text', value: g.name, 'aria-label': 'Group name', title: 'Group name, e.g. Language' });
    const text = h('textarea', { rows: '4', 'aria-label': 'Instructions', title: 'One instruction per line' }); text.value = g.text;
    const del = h('button', { type: 'button', class: 'icon-btn', title: 'Remove this group', 'aria-label': 'Remove group', onclick: () => box.remove() }, '✕');
    const box = h('section', { class: 'gc-group' }, h('div', { class: 'gc-head' }, name, del), text);
    list.append(box);
  };
  groups.forEach(addGroup);
  const save = h('button', { type: 'button', class: 'primary', title: 'Write these groups into the global CLAUDE.md', onclick: async () => {
    const out = [...list.querySelectorAll('.gc-group')].map((b) => ({ name: b.querySelector('input').value, text: b.querySelector('textarea').value }));
    try { await put('/api/global-context', { groups: out }); toast('Global context saved. New Claude sessions will use it'); }
    catch (e) { errToast(e); }
  } }, 'Save');
  const node = h('div', { class: 'gc' },
    h('p', { class: 'gc-note', text: 'Claude reads these in every session. Saved into ' + path + ' (only the marked block; the rest of the file is untouched).' }),
    list,
    h('div', { class: 'btns' }, h('button', { type: 'button', title: 'Add a new group', onclick: () => addGroup({ name: 'New group', text: '' }) }, '+ Add group'), save));
  main.replaceChildren(h('h2', {}, 'Global context'), node);
}
function helpDialog() {
  const rows = [['j / k', 'Next / previous row'], ['Enter', 'Raise session window'], ['c', 'Copy session id'],
    ['p', 'Pin / unpin'], ['F2', 'Rename session'], ['n', 'New session in this card'], ['m or Alt+←/→', 'Move to card…'],
    ['Alt+↑/↓', 'Reorder within card'], ['?', 'This help']];
  dlg.info('Keyboard shortcuts', h('dl', {}, rows.map(([k, d]) => [h('dt', {}, h('kbd', {}, k)), h('dd', {}, d)])));
}

const rowCb = {
  focus: focusSession, copy, pin, rename: renameInline, restore: (s) => restore(s), dismiss, close: closeSession,
  dragstart: dnd.start, dragend: () => { dnd.end(); flush(); },
  canDrag: () => true,
};
async function toggleCollapse(card) {
  try { await patch(`/api/cards/${card.card_id}`, { collapsed: !card.collapsed }); } catch (e) { errToast(e); }
}
const cardCb = { ...rowCb, newSession, renameCard, menu: cardMenu, toggleCollapse };

// ---------- render ----------
function busy() { return state.dragging || state.editing || state.pointerActive; }
function flush() { if (dirty && !busy()) render(); }
function render() {
  if (busy()) { dirty = true; return; } // D7: never rebuild rows mid-click/drag/edit
  dirty = false;
  const active = document.activeElement;
  const keep = active && active.closest && active.closest('.row');
  const keepSid = keep && keep.dataset.sid;
  renderBanners(); renderConn();
  renderSidebarPane();
  const main = $('main');
  if (state.tab === 'board') renderBoard(main);
  if (keepSid) focusRow(keepSid);
}
function renderBoard(main) {
  if (!state.loaded) { main.replaceChildren(h('div', { class: 'cards' }, [1, 2, 3].map(() => h('div', { class: 'skeleton' })))); return; }
  const kids = state.cards.map((c) => renderCard(c, c.sessions, cardCb));
  const box = h('div', { class: 'cards' }, kids);
  const nodes = [box, h('p', {}, h('button', { type: 'button', title: 'Add a new empty card to group sessions', onclick: addCard }, '+ Add card'))];
  if (!state.cards.length) nodes.unshift(h('div', { class: 'empty' }, 'No cards yet. Add a card, then drag sessions into it.'));
  main.replaceChildren(...nodes);
}
function renderSidebarPane() {
  const sb = $('sidebar');
  const list = state.unsorted;
  sb.classList.toggle('collapsed', state.sidebarCollapsed);
  sb.replaceChildren(...renderSidebar(list, state.sidebarCollapsed, { ...rowCb, noPin: true, newSession: newUnsortedSession, toggle: async () => {
    state.sidebarCollapsed = !state.sidebarCollapsed; render();
    try { await put('/api/settings', { sidebar_collapsed: state.sidebarCollapsed ? '1' : '0' }); } catch (e) { /* non-critical */ }
  } }));
  sb.hidden = state.tab !== 'board';
}
function renderBanners() {
  const b = $('banners'); const kids = [];
  if (!state.connected) kids.push(h('div', { class: 'banner err', role: 'alert' }, 'Tracker service not reachable — run ', h('code', {}, 'systemctl --user start claude-session-tracker'), '. Retrying automatically…'));
  else if (state.health && !state.health.focus_available) kids.push(h('div', { class: 'banner', role: 'status' }, 'Window-focus extension not available — clicking a row cannot raise windows. Enable it with ', h('code', {}, 'gnome-extensions enable ' + EXT), ' (log out/in if it was just installed).'));
  b.replaceChildren(...kids);
}
function renderConn() {
  const c = $('conn'); c.className = 'conn ' + (state.connected ? 'ok' : 'bad');
  $('conn-text').textContent = state.connected ? 'Live' : 'Disconnected';
}

// ---------- history ----------
async function loadHistory() {
  try {
    const r = await get(`/api/history?limit=50&offset=${state.history.offset}`);
    state.history = { ...state.history, items: r.items, total: r.total };
  } catch (e) { state.history.items = []; }
  if (state.tab === 'history') renderHistoryPane($('main'));
}
function renderHistoryPane(main) {
  const p = { ...state.history };
  main.replaceChildren(h('h2', {}, 'Session History'), renderHistory(p, {
    copy,
    restore: async (s) => {
      const opts = [{ label: 'Original card (if any) / Unsorted', value: undefined }, ...state.cards.map((c) => ({ label: c.title, value: c.card_id }))];
      const v = await dlg.choose(`Restore "${s.name}" into…`, opts.map((o, i) => ({ label: o.label, value: i })));
      if (v === undefined) return;
      restore(s, opts[v].value);
    },
    page: (d) => { state.history.offset = Math.max(0, state.history.offset + d * 50); loadHistory(); },
    snaps: async (s) => {
      try {
        const r = await get(`/api/snapshots?session_id=${enc(s.session_id)}&limit=20`);
        if (!r.items.length) return h('p', { class: 'empty' }, 'No snapshots');
        return h('ul', { class: 'snaps' }, r.items.map((x) => h('li', {}, h('strong', {}, x.title), ' — ', (x.summary_md || '').slice(0, 200))));
      } catch (e) { return h('p', {}, e.message); }
    },
  }));
}
const TABS = ['board', 'history', 'context'];
function setTab(t) {
  state.tab = t;
  $('main').dataset.tab = t;
  if (t === 'history' || t === 'context') $('main').replaceChildren(h('div', { class: 'empty' }, 'Loading\u2026'));
  document.querySelectorAll('[data-tab]').forEach((b) => b.setAttribute('aria-selected', String(b.dataset.tab === t)));
  if (t === 'history') { state.history.offset = 0; loadHistory(); }
  if (t === 'context') { $('sidebar').hidden = true; renderBanners(); renderConn(); renderContextPane(); return; }
  render();
}

// ---------- live data ----------
async function checkHealth() {
  try { state.health = await get('/api/health'); state.connected = true; }
  catch (e) { state.connected = false; }
  store.notify();
}
function connectSSE() {
  const es = new EventSource('/api/events');
  es.onopen = () => { state.connected = true; store.notify(); };
  es.onerror = () => { state.connected = false; store.notify(); }; // EventSource retries by itself
  es.addEventListener('board', (e) => { state.connected = true; store.setBoard(JSON.parse(e.data)); checkHealth(); });
  es.addEventListener('session', (e) => store.applySession(JSON.parse(e.data)));
  es.addEventListener('card', (e) => store.applyCard(JSON.parse(e.data)));
  es.addEventListener('focus_status', (e) => {
    const d = JSON.parse(e.data);
    if (d.ok === false && d.reason && document.hasFocus()) { /* shown by the click handler */ }
  });
  es.addEventListener('snapshot', () => { if (state.tab === 'history') loadHistory(); });
}

// ---------- boot ----------
function initTheme() {
  const btn = h('button', { type: 'button', class: 'icon-btn', id: 'theme-btn' });
  const modes = ['auto', 'light', 'dark'];
  let m = 'auto'; try { m = localStorage.getItem('theme') || 'auto'; } catch (_) { /* ignore */ }
  const apply = () => {
    if (m === 'auto') document.documentElement.removeAttribute('data-theme'); else document.documentElement.dataset.theme = m;
    btn.textContent = m === 'auto' ? '◑' : m === 'light' ? '☀' : '☾';
    btn.title = 'Theme: ' + m + ' (auto follows your system, then light, then dark). Click to cycle';
    btn.setAttribute('aria-label', 'Theme: ' + m + ', click to change');
  };
  btn.addEventListener('click', () => { m = modes[(modes.indexOf(m) + 1) % 3]; try { localStorage.setItem('theme', m); } catch (_) { /* ignore */ } apply(); });
  $('help-btn').before(btn); apply();
}
async function boot() {
  initTheme();
  document.querySelectorAll('[data-tab]').forEach((b) => b.addEventListener('click', () => setTab(b.dataset.tab)));
  $('tab-board').parentElement.addEventListener('keydown', (e) => {
    if (e.key === 'ArrowRight' || e.key === 'ArrowLeft') setTab(TABS[(TABS.indexOf(state.tab) + (e.key === 'ArrowRight' ? 1 : TABS.length - 1)) % TABS.length]), $('tab-' + state.tab).focus();
  });
  $('help-btn').addEventListener('click', helpDialog);
  const rh = window.webkit && window.webkit.messageHandlers && window.webkit.messageHandlers.restart;
  if (rh) { $('restart-btn').hidden = false; $('restart-btn').addEventListener('click', () => rh.postMessage('restart')); }
  dnd.install(doMove);
  // D7: a click/drag gesture in progress blocks board re-renders until it ends.
  let ptTimer;
  const ptEnd = () => { clearTimeout(ptTimer); setTimeout(() => { state.pointerActive = false; flush(); }, 0); };
  document.addEventListener('pointerdown', () => { state.pointerActive = true; clearTimeout(ptTimer); ptTimer = setTimeout(ptEnd, 5000); }, true);
  ['pointerup', 'pointercancel', 'dragend', 'drop'].forEach((ev) => document.addEventListener(ev, ptEnd, true));
  $('settings-btn').addEventListener('click', settingsDialog);
  kb.install({ focus: (sid) => focusSession(store.findSession(sid)), copy, pin: (sid) => pin(store.findSession(sid)),
    rename: (sid) => renameInline(store.findSession(sid), document.querySelector(`.row[data-sid="${CSS.escape(sid)}"]`)),
    move: moveMenu, reorder, help: helpDialog,
    newSession: (sid) => { const c = store.cardOf(sid); if (c) newSession(c); else toast('Session is not in a card'); } });
  store.subscribe(render);
  render();
  try { const s = await get('/api/settings'); state.sidebarCollapsed = ['1', 'true'].includes(String(s.sidebar_collapsed)); } catch (_) { /* ignore */ }
  await checkHealth();
  await reloadBoard();
  connectSSE();
  setInterval(checkHealth, 15000);
  setInterval(() => { if (!busy() && state.tab === 'board') render(); }, 30000); // refresh relative times
}
boot();
