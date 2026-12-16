"""M9 route handlers. Each returns (status, obj) or a Raw response; errors via ApiError."""
from __future__ import annotations

import json
import os
import re
import time
from dataclasses import dataclass

from tracker import launcher
from tracker.snapshots import service as snap_svc
from tracker.status.engine import context_level

VERSION = "0.1.0"
DEFAULT_CWD = "~/claude-workspace"


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


@dataclass
class Raw:
    body: bytes
    content_type: str
    status: int = 200


def bad(msg): return ApiError(400, "bad_request", msg)
def not_found(msg="not found"): return ApiError(404, "not_found", msg)


class Ctx:
    """Shared server state: cfg, repo, focus bridge, event bus, injectable runner/clock."""

    def __init__(self, cfg, repo, focus=None, bus=None, runner=None, clock_ms=None,
                 web_root=None, ping_s: float = 15.0, launch_bin=None):
        from tracker.api.sse import EventBus
        from tracker.config import ROOT
        self.cfg, self.repo, self.focus = cfg, repo, focus
        self.bus = bus or EventBus()
        self.runner = runner
        self.launch_bin = launch_bin
        self.clock_ms = clock_ms or (lambda: int(time.time() * 1000))
        self.web_root = web_root if web_root is not None else ROOT / "web"
        self.ping_s = ping_s
        self.started = time.monotonic()
        self.hook_hints: dict[str, dict] = {}


# ---- enrichment ----------------------------------------------------------
def enrich(ctx: Ctx, s: dict, pinned=None, position=None) -> dict:
    tokens = s.get("context_tokens")
    window = s.get("context_window") or ctx.cfg.window_for(s.get("model"))
    lvl = context_level(tokens, window, ctx.cfg)
    detail = None
    if s.get("status") not in (None, "closed"):
        h = ctx.repo.status_history(s["session_id"], 1)
        if h and h[0]["status"] == s.get("status"):
            detail = h[0].get("detail")
    return {
        "session_id": s["session_id"],
        "name": snap_svc.session_display_name(s),
        "status": s.get("status"), "status_since": s.get("status_since"), "detail": detail,
        "context": {"tokens": tokens, "window": window, "pct": lvl["pct"], "band": lvl["band"],
                    "advise_compact": lvl["advise_compact"],
                    "window_inferred": bool(s.get("window_inferred"))},
        "last_activity_at": s.get("last_activity_at"), "last_prompt": s.get("last_prompt"),
        "cwd": s.get("current_cwd") or s.get("launch_cwd"), "project_key": s.get("project_key"),
        "model": s.get("model"), "pid": s.get("pid"),
        "pinned": bool(s.get("pinned") if pinned is None else pinned),
        "position": s.get("card_position") if position is None else position,
        "closed_at": s.get("closed_at"), "started_at": s.get("started_at"),
        "user_name": s.get("user_name"),
        "summary": ((ctx.repo.get_summary(s["session_id"]) or {}).get("text") or None),
    }


def enriched_board(ctx: Ctx) -> dict:
    b = ctx.repo.board()
    for card in b["cards"]:
        card["sessions"] = [enrich(ctx, s) for s in card["sessions"]]
    # One tile per session id: first card placement wins; unsorted never repeats a carded session.
    seen: set[str] = set()
    for card in b["cards"]:
        uniq = []
        for s in card["sessions"]:
            if s["session_id"] not in seen:
                seen.add(s["session_id"])
                uniq.append(s)
        card["sessions"] = uniq
    rest = []
    for s in b["unsorted"]:
        if s["session_id"] not in seen:
            seen.add(s["session_id"])
            rest.append(s)
    b["unsorted"] = [enrich(ctx, s, pinned=False, position=i) for i, s in enumerate(rest)]
    return b


def _sess(ctx, sid) -> dict:
    s = ctx.repo.get_session(sid)
    if s is None:
        raise not_found(f"no such session: {sid}")
    return s


def _enriched(ctx, sid) -> dict:
    s = _sess(ctx, sid)
    for card in ctx.repo.board()["cards"]:
        for m in card["sessions"]:
            if m["session_id"] == sid:
                return enrich(ctx, m)
    return enrich(ctx, s, pinned=False)


def _membership_card(ctx, sid):
    for card in ctx.repo.board()["cards"]:
        if any(m["session_id"] == sid for m in card["sessions"]):
            return card["card_id"]
    return None


def _publish_session(ctx, sid):
    ctx.bus.publish("session", _enriched(ctx, sid))


def _publish_board(ctx):
    ctx.bus.publish("board", enriched_board(ctx))


def _int(v, name, default=None, required=False):
    if v is None or v == "":
        if required:
            raise bad(f"{name} required")
        return default
    if isinstance(v, bool):
        raise bad(f"{name} must be an integer")
    try:
        return int(v)
    except (TypeError, ValueError):
        raise bad(f"{name} must be an integer")


def _obj(body):
    if not isinstance(body, dict):
        raise bad("JSON object body required")
    return body


# ---- handlers: fn(ctx, m, q, body) --------------------------------------
def health(ctx, m, q, body):
    focus_ok = False
    try:
        focus_ok = bool(ctx.focus and ctx.focus.available())
    except Exception:
        pass
    return 200, {"ok": True, "version": VERSION, "db": str(ctx.repo.db_path),
                 "focus_available": focus_ok,
                 "sessions_open": len(ctx.repo.list_open_sessions()),
                 "uptime_s": round(time.monotonic() - ctx.started, 1)}


def get_board(ctx, m, q, body):
    return 200, enriched_board(ctx)


def get_session(ctx, m, q, body):
    sid = m["sid"]
    s = _sess(ctx, sid)
    out = _enriched(ctx, sid)
    out["session"] = s
    out["status_history"] = ctx.repo.status_history(sid, 50)
    out["snapshots"] = ctx.repo.query_snapshots(session_id=sid, limit=100)
    out["arc_summaries"] = out.get("arc_summaries", "1") != "0"
    return 200, out


def patch_session(ctx, m, q, body):
    sid, body = m["sid"], _obj(body)
    _sess(ctx, sid)
    if "user_name" in body:
        n = body["user_name"]
        if n is not None and not isinstance(n, str):
            raise bad("user_name must be string or null")
        ctx.repo.set_user_name(sid, n)
    if body.get("seen") is True:
        ctx.repo.mark_seen(sid, ctx.clock_ms())
    _publish_session(ctx, sid)
    return 200, _enriched(ctx, sid)


def focus_session(ctx, m, q, body):
    sid = m["sid"]
    s = _sess(ctx, sid)
    ctx.repo.mark_seen(sid, ctx.clock_ms())
    tm = tuple(getattr(ctx.focus, "title_match", ("user_name", "auto_name")) or ())
    titles = []
    if "user_name" in tm:
        titles.append(s.get("user_name"))
    if any(k != "user_name" for k in tm):
        titles.append(s.get("auto_name"))
    titles = [t for t in titles if t]
    if ctx.focus is None:
        res = {"ok": False, "method": "none", "window_id": None, "reason": "focus unavailable"}
    else:
        res = ctx.focus.focus_session(s, titles)
    ctx.bus.publish("focus_status", {"session_id": sid, **res})
    _publish_session(ctx, sid)
    return 200, res


def move_session(ctx, m, q, body):
    sid, body = m["sid"], _obj(body)
    _sess(ctx, sid)
    cid = body.get("card_id")
    if cid is not None:
        cid = _int(cid, "card_id")
    pos = _int(body.get("position"), "position", 0)
    try:
        ctx.repo.move_session(sid, cid, pos)
    except KeyError as e:
        raise not_found(str(e.args[0]))
    b = enriched_board(ctx)
    ctx.bus.publish("board", b)
    return 200, b


def pin_session(ctx, m, q, body):
    sid, body = m["sid"], _obj(body)
    _sess(ctx, sid)
    if not isinstance(body.get("pinned"), bool):
        raise bad("pinned (bool) required")
    try:
        ctx.repo.set_pinned(sid, body["pinned"])
    except ValueError as e:
        raise ApiError(409, "conflict", str(e))
    _publish_session(ctx, sid)
    return 200, _enriched(ctx, sid)


def restore_session(ctx, m, q, body):
    sid, body = m["sid"], _obj(body)
    s = _sess(ctx, sid)
    cid = body.get("card_id")
    cid = _int(cid, "card_id") if cid is not None else _membership_card(ctx, sid)
    cwd = s.get("current_cwd") or s.get("launch_cwd") or DEFAULT_CWD
    return 200, launcher.launch_resume(sid, cwd, cid, ctx.cfg, runner=ctx.runner,
                                       launch_bin=ctx.launch_bin)


def dismiss_session(ctx, m, q, body):
    sid = m["sid"]
    s = _sess(ctx, sid)
    if s.get("closed_at") is None:
        raise ApiError(409, "conflict", "session is still open")
    ctx.repo.move_session(sid, None, 0)  # drops membership -> History
    _publish_board(ctx)
    return 200, {"ok": True}


def close_session(ctx, m, q, body):
    """End the running Claude process (SIGTERM); the scanner then marks the session closed."""
    import os, signal
    s = _sess(ctx, m["sid"])
    pid = s.get("pid")
    if s.get("closed_at") is not None or not pid:
        raise ApiError(409, "conflict", "session is not running")
    try:
        with open(f"/proc/{int(pid)}/cmdline", "rb") as f:
            if b"claude" not in f.read():
                raise ApiError(409, "conflict", "pid no longer belongs to claude")
        os.kill(int(pid), signal.SIGTERM)
    except (FileNotFoundError, ProcessLookupError):
        raise ApiError(409, "conflict", "session is not running")
    except PermissionError:
        raise ApiError(403, "forbidden", "not allowed to signal that process")
    return 200, {"ok": True}


def history(ctx, m, q, body):
    days = _int(q.get("days"), "days", ctx.cfg.retention.history_days)
    limit = max(1, min(_int(q.get("limit"), "limit", 50), 500))
    offset = max(0, _int(q.get("offset"), "offset", 0))
    qq = q.get("q") or None
    items = ctx.repo.list_history(days, qq, limit, offset)
    total = len(ctx.repo.list_history(days, qq, 10 ** 9, 0))
    out = []
    for s in items:
        e = enrich(ctx, s, pinned=False)
        e["snapshot_count"] = ctx.repo.snapshot_count(s["session_id"])
        out.append(e)
    return 200, {"items": out, "total": total}


def create_card(ctx, m, q, body):
    body = _obj(body)
    try:
        card = ctx.repo.create_card(body.get("title"), body.get("default_cwd"))
    except ValueError as e:
        raise bad(str(e))
    ctx.bus.publish("card", card)
    return 201, card


def patch_card(ctx, m, q, body):
    body = _obj(body)
    fields = {k: body[k] for k in ("title", "default_cwd", "collapsed", "position") if k in body}
    if "position" in fields:
        fields["position"] = _int(fields["position"], "position")
    try:
        card = ctx.repo.update_card(int(m["id"]), **fields)
    except KeyError as e:
        raise not_found(str(e.args[0]))
    except ValueError as e:
        raise bad(str(e))
    ctx.bus.publish("card", card)
    return 200, card


def delete_card(ctx, m, q, body):
    cid = int(m["id"])
    if not any(c["card_id"] == cid for c in ctx.repo.board()["cards"]):
        raise not_found(f"no such card: {cid}")
    ctx.repo.delete_card(cid)
    ctx.bus.publish("card", {"card_id": cid, "deleted": True})
    _publish_board(ctx)
    return 200, {"ok": True}


def card_new_session(ctx, m, q, body):
    body = _obj(body)
    cid = int(m["id"])
    card = next((c for c in ctx.repo.board()["cards"] if c["card_id"] == cid), None)
    if card is None:
        raise not_found(f"no such card: {cid}")
    cwd = body.get("cwd") or card.get("default_cwd") or DEFAULT_CWD
    return 200, launcher.launch_new(cid, cwd, ctx.cfg, runner=ctx.runner, launch_bin=ctx.launch_bin,
                                    name=_name(body))


def new_session_unsorted(ctx, m, q, body):
    """Start a session that belongs to no card (lands in Unsorted)."""
    body = _obj(body)
    cwd = body.get("cwd") or DEFAULT_CWD
    return 200, launcher.launch_new(None, cwd, ctx.cfg, runner=ctx.runner, launch_bin=ctx.launch_bin,
                                    name=_name(body))


def _name(body):
    n = body.get("name")
    return n.strip() if isinstance(n, str) and n.strip() else None


def post_launch(ctx, m, q, body):
    body = _obj(body)
    pid = _int(body.get("pid"), "pid", required=True)
    cid = body.get("card_id")
    cid = _int(cid, "card_id") if cid is not None else None
    if cid is not None and not any(c["card_id"] == cid for c in ctx.repo.board()["cards"]):
        cid = None  # card vanished; still register the launch
    ctx.repo.add_pending_launch(pid, cid, body.get("cwd"), body.get("resume_of"))
    return 200, {"ok": True}


def next_threshold(pct, reminded, pcts=(30, 60, 90)):
    """Highest threshold <= pct that is above `reminded`, else None."""
    due = [t for t in sorted(pcts) if reminded < t <= pct]
    return due[-1] if due else None


def reminder_text(pct):
    return (f"[session-tracker] Context is at {pct}%. Per the Session snapshots instruction, "
            "ask the user whether to save a snapshot (/snapshot) before continuing.")


def context_reminder(ctx, sid):
    """Return reminder text if a snapshot-prompt threshold was newly crossed, else None."""
    try:
        if not ctx.cfg.prompt_flag_path.exists():
            return None
    except OSError:
        return None
    s = ctx.repo.get_session(sid)
    if s is None or s.get("context_tokens") is None:
        return None
    window = s.get("context_window") or ctx.cfg.window_for(s.get("model"))
    lvl = context_level(s["context_tokens"], window, ctx.cfg)
    if lvl["pct"] is None:
        return None
    pct = lvl["pct"]
    pcts = tuple(ctx.cfg.context.snapshot_prompt_pcts)
    key = f"reminded:{sid}"
    try:
        reminded = int(ctx.repo.get_setting(key, "0") or 0)
    except ValueError:
        reminded = 0
    if pct < reminded:  # context shrank (compaction): re-arm thresholds above current level
        reminded = max([t for t in pcts if t <= pct] or [0])
        ctx.repo.set_setting(key, str(reminded))
    t = next_threshold(pct, reminded, pcts)
    if t is None:
        return None
    ctx.repo.set_setting(key, str(t))
    return reminder_text(int(pct))


def post_hook(ctx, m, q, body):
    body = _obj(body)
    sid, ev = body.get("session_id"), body.get("hook_event_name")
    out = {"ok": True}
    if isinstance(sid, str) and isinstance(ev, str):
        hint = {"event": ev, "at": ctx.clock_ms()}
        if ev == "Notification":
            ntype = str(body.get("notification_type") or "")
            msg = str(body.get("message") or "")
            hint["idle"] = (ntype == "idle_prompt"
                            or (not ntype and "waiting for your input" in msg.lower()))
        ctx.hook_hints[sid] = hint
        if ev == "UserPromptSubmit":
            text = context_reminder(ctx, sid)
            if text:
                out["additional_context"] = text
    return 200, out


def _str_list(v):
    if v is None:
        return []
    if isinstance(v, str):
        return [t for t in v.split(",") if t.strip()]
    if isinstance(v, list) and all(isinstance(t, str) for t in v):
        return v
    raise bad("tags/files must be a list of strings")


def post_snapshot(ctx, m, q, body):
    body = _obj(body)
    now = body.get("created_at")
    now = now if isinstance(now, int) and not isinstance(now, bool) else ctx.clock_ms()
    try:
        snap = snap_svc.create_snapshot(
            ctx.repo, body.get("session_id"), body.get("title") or "", body.get("summary_md") or "",
            body.get("kind") or "manual", _str_list(body.get("tags")),
            _str_list(body.get("files")), now)
    except ValueError as e:
        raise bad(str(e))
    snap["session_name"] = snap_svc.session_display_name(ctx.repo.get_session(snap["session_id"]))
    ctx.bus.publish("snapshot", snap)
    return 201, snap


def get_snapshots(ctx, m, q, body):
    items = ctx.repo.query_snapshots(
        project=q.get("project") or None, q=q.get("q") or None,
        since=_int(q.get("since"), "since"), until=_int(q.get("until"), "until"),
        session_id=q.get("session_id") or None,
        limit=max(1, min(_int(q.get("limit"), "limit", 20), 1000)))
    return 200, {"items": items}


def get_projects(ctx, m, q, body):
    items = [{"project_key": p["project_key"], "session_count": p["session_count"],
              "snapshot_count": p["snapshot_count"], "last_activity_at": p["last_activity"]}
             for p in ctx.repo.projects()]
    return 200, {"items": items}


def get_digest(ctx, m, q, body):
    from urllib.parse import unquote
    md = snap_svc.project_digest(ctx.repo, unquote(m["key"]), _int(q.get("since"), "since"),
                                 _int(q.get("max_chars"), "max_chars", 20000))
    return 200, Raw(md.encode(), "text/markdown; charset=utf-8")


def _gc_path(ctx):
    from tracker import globalctx
    return getattr(ctx, "global_context_path", None) or globalctx.DEFAULT_PATH


def get_global_context(ctx, m, q, body):
    from tracker import globalctx
    return 200, {"groups": globalctx.load(_gc_path(ctx)), "path": str(_gc_path(ctx))}


def put_global_context(ctx, m, q, body):
    from tracker import globalctx
    body = _obj(body)
    try:
        groups = globalctx.save(body.get("groups"), _gc_path(ctx))
    except ValueError as e:
        raise bad(str(e))
    return 200, {"groups": groups}


def get_settings(ctx, m, q, body):
    rows = ctx.repo._conn.execute("SELECT key, value FROM settings").fetchall()
    out = {r[0]: r[1] for r in rows}
    try:
        out["snapshot_prompts"] = bool(ctx.cfg.prompt_flag_path.exists())
    except OSError:
        out["snapshot_prompts"] = False
    return 200, out


def put_settings(ctx, m, q, body):
    body = _obj(body)
    for k, v in body.items():
        if k == "snapshot_prompts":  # D8: backed by the flag file, not the settings table
            if not isinstance(v, bool):
                raise bad("snapshot_prompts must be a boolean")
            flag = ctx.cfg.prompt_flag_path
            try:
                if v:
                    flag.parent.mkdir(parents=True, exist_ok=True)
                    flag.touch()
                else:
                    flag.unlink(missing_ok=True)
            except OSError as e:
                raise ApiError(500, "internal", f"cannot update flag file: {e}")
            continue
        ctx.repo.set_setting(str(k), v if isinstance(v, str) else json.dumps(v))
    return get_settings(ctx, m, q, None)


S = r"(?P<sid>[^/]+)"
I = r"(?P<id>\d+)"
ROUTES = [
    ("GET", r"/api/health", health),
    ("GET", r"/api/board", get_board),
    ("GET", rf"/api/sessions/{S}", get_session),
    ("PATCH", rf"/api/sessions/{S}", patch_session),
    ("POST", rf"/api/sessions/{S}/focus", focus_session),
    ("POST", rf"/api/sessions/{S}/move", move_session),
    ("POST", rf"/api/sessions/{S}/pin", pin_session),
    ("POST", rf"/api/sessions/{S}/restore", restore_session),
    ("POST", rf"/api/sessions/{S}/dismiss", dismiss_session),
    ("POST", rf"/api/sessions/{S}/close", close_session),
    ("GET", r"/api/history", history),
    ("POST", r"/api/cards", create_card),
    ("PATCH", rf"/api/cards/{I}", patch_card),
    ("DELETE", rf"/api/cards/{I}", delete_card),
    ("POST", rf"/api/cards/{I}/new-session", card_new_session),
    ("POST", r"/api/new-session", new_session_unsorted),
    ("POST", r"/api/launches", post_launch),
    ("POST", r"/api/hooks", post_hook),
    ("POST", r"/api/snapshots", post_snapshot),
    ("GET", r"/api/snapshots", get_snapshots),
    ("GET", r"/api/projects", get_projects),
    ("GET", r"/api/projects/(?P<key>[^/]+)/digest", get_digest),
    ("GET", r"/api/global-context", get_global_context),
    ("PUT", r"/api/global-context", put_global_context),
    ("GET", r"/api/settings", get_settings),
    ("PUT", r"/api/settings", put_settings),
]
COMPILED = [(meth, re.compile(pat + r"\Z"), fn) for meth, pat, fn in ROUTES]


def dispatch(ctx, method, path, query, body):
    """Returns (status, obj|Raw). Raises ApiError (404/405) or handler errors."""
    path_matched = False
    for meth, rx, fn in COMPILED:
        mt = rx.match(path)
        if mt:
            path_matched = True
            if meth == method:
                try:
                    return fn(ctx, mt.groupdict(), query, body)
                except launcher.LaunchError as e:
                    raise bad(str(e))
    if path_matched:
        raise ApiError(405, "method_not_allowed", f"{method} not allowed on {path}")
    raise not_found(f"no route: {path}")
