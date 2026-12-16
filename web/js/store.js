// Single state object; fed by SSE board + incremental session/card events.
export const state = {
  cards: [], unsorted: [], loaded: false, connected: false, health: null,
  tab: 'board', sidebarCollapsed: false, history: { items: [], total: 0, offset: 0 },
  dragging: false, editing: false, pointerActive: false,
};
const subs = new Set();
let queued = false;
export function subscribe(fn) { subs.add(fn); return () => subs.delete(fn); }
export function notify() {
  if (queued) return;
  queued = true;
  queueMicrotask(() => { queued = false; subs.forEach((f) => f(state)); });
}
// One tile per session id. Cards win over the unsorted list; within cards the first placement wins.
function dedupe() {
  const seen = new Set();
  for (const c of state.cards) c.sessions = (c.sessions || []).filter((s) => !seen.has(s.session_id) && seen.add(s.session_id));
  state.unsorted = state.unsorted.filter((s) => !seen.has(s.session_id) && seen.add(s.session_id));
}
export function setBoard(b) {
  state.cards = b.cards || []; state.unsorted = b.unsorted || []; dedupe(); state.loaded = true; notify();
}
export function allSessions() {
  return [...state.cards.flatMap((c) => c.sessions), ...state.unsorted];
}
export function findSession(sid) { return allSessions().find((s) => s.session_id === sid); }
export function cardOf(sid) { return state.cards.find((c) => c.sessions.some((s) => s.session_id === sid)); }
export function applySession(s) {
  // Update in place only; an event for a session we are not showing never creates a tile.
  for (const list of [...state.cards.map((c) => c.sessions), state.unsorted]) {
    const i = list.findIndex((x) => x.session_id === s.session_id);
    if (i >= 0) { list[i] = { ...list[i], ...s, position: list[i].position }; break; }
  }
  notify();
}
export function applyCard(c) {
  if (c.deleted) { state.cards = state.cards.filter((x) => x.card_id !== c.card_id); }
  else {
    const i = state.cards.findIndex((x) => x.card_id === c.card_id);
    if (i >= 0) state.cards[i] = { ...state.cards[i], ...c, sessions: state.cards[i].sessions };
    else state.cards.push({ ...c, sessions: [] });
    state.cards.sort((a, b) => a.position - b.position || a.card_id - b.card_id);
  }
  notify();
}
// Optimistic move; returns {card_id, position} of the previous place (for undo).
export function moveLocal(sid, cardId, index) {
  const prevCard = cardOf(sid);
  const prev = { card_id: prevCard ? prevCard.card_id : null,
    position: prevCard ? prevCard.sessions.findIndex((s) => s.session_id === sid) : 0 };
  const s = findSession(sid);
  if (!s) return prev;
  state.cards.forEach((c) => { c.sessions = c.sessions.filter((x) => x.session_id !== sid); });
  state.unsorted = state.unsorted.filter((x) => x.session_id !== sid);
  if (cardId == null) state.unsorted.push(s);
  else { const c = state.cards.find((x) => x.card_id === cardId); if (c) c.sessions.splice(index, 0, s); else state.unsorted.push(s); }
  dedupe(); notify();
  return prev;
}
