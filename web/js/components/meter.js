import { h } from '../dom.js';
const fmtK = (n) => (n >= 1e6 ? (n / 1e6).toFixed(n % 1e6 ? 1 : 0) + 'M' : Math.round(n / 1000) + 'k');
export function render(ctx) {
  const c = ctx || {};
  const known = c.pct != null && c.tokens != null;
  const pct = known ? Math.round(c.pct) : null;
  const band = known ? (c.band || 'ok') : 'unknown';
  const on = known ? Math.min(5, Math.max(pct > 0 ? 1 : 0, Math.round(pct / 20))) : 0;
  const label = known ? `Context ${c.window_inferred ? '~' : ''}${pct}% of ${fmtK(c.window)}` : 'Context unknown';
  const segs = h('span', { class: 'segs', 'aria-hidden': 'true' },
    [0, 1, 2, 3, 4].map((i) => h('span', { class: 'seg' + (i < on ? ' on' : '') })));
  const el = h('span', { class: 'meter ' + band, role: 'meter', 'aria-valuemin': 0, 'aria-valuemax': 100,
    'aria-valuenow': known ? pct : null, 'aria-label': label + (c.advise_compact ? ', /compact advisable' : ''), title: label + '. How full the conversation window is; near 100% Claude forgets older context, so compact or start fresh.' },
    segs, h('span', { text: known ? (c.window_inferred ? '~' : '') + pct + '%' : '--' }));
  if (c.advise_compact) {
    el.append(h('span', { class: 'flag', title: `${label}. Run /compact in that session to summarise and free up context.` }, '⚠ /compact advisable'));
  }
  return el;
}
