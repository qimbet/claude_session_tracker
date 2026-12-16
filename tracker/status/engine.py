"""M4 status engine: pure functions mapping registry + transcript state to a status."""
from __future__ import annotations

WORKING = "working"
NEEDS_INPUT = "needs_input"
RECENTLY_COMPLETED = "recently_completed"
IDLE = "idle"
STALLED = "stalled"
RATE_LIMITED = "rate_limited"
CLOSED = "closed"
UNKNOWN = "unknown"
STATUSES = (WORKING, NEEDS_INPUT, RECENTLY_COMPLETED, IDLE, STALLED, RATE_LIMITED, CLOSED, UNKNOWN)

_MIN = 60_000
_BUSY_HOOKS = ("UserPromptSubmit", "PreToolUse")


def _fmt_min(ms: int) -> int:
    return max(0, int(ms // _MIN))


def compute_status(reg, alive, ts, now, cfg, seen_at, hook_hint=None):
    """Return (status, detail). Decision table in PLAN.md section M4 (first match wins)."""
    if reg is None or not alive:
        return CLOSED, None
    if ts is None:
        return UNKNOWN, "no transcript state"
    sc = cfg.status
    last_rec = ts.last_record_at
    turn_end = ts.last_turn_end_at
    raw = reg.status
    hook_ev = hook_at = None
    if hook_hint and hook_hint.get("event"):
        hook_ev, hook_at = hook_hint["event"], hook_hint.get("at")

    if ts.rate_limit_at is not None:
        return RATE_LIMITED, ts.rate_limit_text

    # Hooks override registry lag only when newer than the registry/transcript evidence.
    if hook_ev and hook_at is not None:
        reg_t = max(reg.status_updated_at or 0, last_rec or 0)
        if hook_at > reg_t:
            if hook_ev == "Notification":
                # D6: Claude also emits a Notification when a session merely sits idle
                # ("waiting for your input"); that is not a permission/question prompt.
                if not hook_hint.get("idle"):
                    return NEEDS_INPUT, "notification"
            elif hook_ev in _BUSY_HOOKS:
                raw = "busy"
            elif hook_ev == "Stop":
                raw = "idle"
                turn_end = hook_at

    if raw == "waiting":
        return NEEDS_INPUT, None

    if raw == "busy":
        for name, started in ts.open_tool_uses.values():
            age = now - started
            if started and age > sc.tool_stall_minutes * _MIN:
                return STALLED, f"{name} running {_fmt_min(age)}m"
        if not ts.open_tool_uses:
            ref = max(last_rec or 0, reg.status_updated_at or 0)
            if ref and now - ref > sc.stall_minutes * _MIN:
                return STALLED, f"no activity {_fmt_min(now - ref)}m"
        return WORKING, None

    if raw == "idle":
        return _idle_or_recent(turn_end, seen_at, now, sc)

    # Unrecognised registry status: fall back to transcript.
    if ts.open_tool_uses or (
        ts.last_stop_reason == "tool_use" and last_rec and now - last_rec < 2 * _MIN
    ):
        return WORKING, "inferred from transcript"
    if turn_end is not None:
        return _idle_or_recent(turn_end, seen_at, now, sc)
    return UNKNOWN, None


def _idle_or_recent(turn_end, seen_at, now, sc):
    if (turn_end is not None and now - turn_end < sc.recent_minutes * _MIN
            and (seen_at is None or seen_at < turn_end)):
        return RECENTLY_COMPLETED, None
    return IDLE, None


def effective_window(model, max_seen, cfg):
    """Return (window, inferred). Upgrades to 1M if observed context exceeds the window."""
    window = cfg.window_for(model)
    if max_seen and max_seen > window:
        return 1_000_000, True
    return window, False


def context_level(tokens, window, cfg):
    """Return {"pct", "band", "advise_compact"}; bands ok|notice|advise|critical|unknown."""
    if tokens is None or not window or window <= 0:
        return {"pct": None, "band": "unknown", "advise_compact": False}
    pct = tokens * 100.0 / window
    c = cfg.context
    if pct >= c.critical_pct:
        band = "critical"
    elif pct >= c.compact_advise_pct:
        band = "advise"
    elif pct >= c.notice_pct:
        band = "notice"
    else:
        band = "ok"
    return {"pct": pct, "band": band, "advise_compact": pct >= c.compact_advise_pct}
