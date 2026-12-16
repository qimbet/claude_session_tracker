"""M10 - tracker daemon: scan loop, maintenance, API server.

`python3 -m tracker.daemon [--config PATH] [--once]`
"""
from __future__ import annotations

import argparse
import datetime as _dt
import json
import logging
import logging.handlers
import os
import pathlib
import signal
import sys
import threading
import time

from tracker.api import Ctx, create_server
from tracker.api.routes import enrich
from tracker.config import load_config
from tracker.db.repo import Repo
from tracker.scanner import proc as _proc
from tracker.scanner.registry import read_registry
from tracker.scanner.transcript import (TranscriptState, derive_project_key, find_transcript,
                                        is_interactive, update_state)
from tracker.snapshots import service as snap_svc
from tracker.status.engine import CLOSED, compute_status, effective_window

log = logging.getLogger("tracker.daemon")

DAY_MS = 86400000
PUBLISH_THROTTLE_S = 1.0
MAINTENANCE_INTERVAL_S = 3600.0
DEFAULT_WORKSPACE_PROJECTS = "~/claude-workspace/projects"


class Daemon:
    def __init__(self, cfg, repo: Repo, ctx: Ctx, clock_ms=None, alive_fn=None,
                 mono=None, workspace_projects=None, outbox_dir=None, backup_dir=None):
        self.cfg, self.repo, self.ctx = cfg, repo, ctx
        self.clock_ms = clock_ms or ctx.clock_ms
        self.alive = alive_fn or _proc.pid_alive
        self.mono = mono or time.monotonic
        self.workspace_projects = pathlib.Path(
            workspace_projects or DEFAULT_WORKSPACE_PROJECTS).expanduser()
        data_dir = cfg.db_path.parent
        self.outbox_dir = pathlib.Path(outbox_dir) if outbox_dir else data_dir / "outbox"
        self.backup_dir = pathlib.Path(backup_dir) if backup_dir else data_dir / "backups"
        self.states: dict[str, TranscriptState] = {}
        self.paths: dict[str, pathlib.Path] = {}
        self._last_pub: dict[str, float] = {}
        self._stop = threading.Event()
        self._last_maint = None

    # ---- helpers --------------------------------------------------------
    def _publish_session(self, sid: str, force: bool = False) -> None:
        t = self.mono()
        if not force and t - self._last_pub.get(sid, -1e9) < PUBLISH_THROTTLE_S:
            return
        s = self.repo.get_session(sid)
        if s is None:
            return
        self._last_pub[sid] = t
        from tracker.api.routes import _enriched  # includes card membership (pinned/position)
        self.ctx.bus.publish("session", _enriched(self.ctx, sid))

    def _publish_board(self) -> None:
        from tracker.api.routes import enriched_board
        self.ctx.bus.publish("board", enriched_board(self.ctx))

    def _transcript(self, sid: str) -> tuple[pathlib.Path | None, TranscriptState | None]:
        path = self.paths.get(sid)
        if path is None or not path.exists():
            path = find_transcript(self.cfg.claude_home_path, sid)
            if path is None:
                return None, self.states.get(sid)
            self.paths[sid] = path
        st = self.states.get(sid) or TranscriptState()
        try:
            st = update_state(path, st)
        except OSError as e:
            log.warning("transcript read failed for %s: %s", sid, e)
        self.states[sid] = st
        return path, st

    # ---- backfill -------------------------------------------------------
    def backfill(self, skip: set[str] = frozenset()) -> int:
        """Import recently modified top-level transcripts as closed sessions."""
        now = self.clock_ms()
        cutoff = now - self.cfg.retention.history_days * DAY_MS
        root = self.cfg.claude_home_path / "projects"
        n = 0
        try:
            files = sorted(root.glob("*/*.jsonl"))
        except OSError:
            return 0
        for f in files:
            sid = f.stem
            if sid in skip or self.repo.get_session(sid) is not None:
                continue
            try:
                mtime = int(f.stat().st_mtime * 1000)
                if mtime < cutoff:
                    continue
                st = update_state(f, TranscriptState())
            except OSError:
                continue
            except Exception as e:  # noqa: BLE001
                log.warning("backfill parse failed for %s: %s", f, e)
                continue
            cwd = st.current_cwd or ""
            win, inferred = effective_window(st.model, st.max_context_tokens, self.cfg)  # D12
            closed_at = max(st.last_record_at or 0, mtime)
            self.repo.upsert_session({
                "session_id": sid, "launch_cwd": cwd, "current_cwd": cwd or None,
                "project_key": derive_project_key(cwd, self.workspace_projects) if cwd else None,
                "transcript_path": str(f), "auto_name": self._auto_name(None, st),
                "model": st.model, "status": CLOSED, "status_since": closed_at,
                "context_tokens": None if st.compacted_after_last_usage
                else st.last_assistant_usage_tokens,
                "last_prompt": (st.last_prompt or "")[:200] or None,
                "last_activity_at": closed_at, "started_at": None, "closed_at": closed_at,
                "user_created": int(st.user_prompt_count >= 1 and is_interactive(st)),
                "context_window": win, "window_inferred": int(inferred),
                "transcript_offset": st.offset, "created_at": closed_at, "updated_at": closed_at})
            n += 1
        return n

    @staticmethod
    def _auto_name(reg, st) -> str | None:
        name = None
        if st is not None:
            name = st.custom_title or st.ai_title
        if not name and reg is not None:
            name = reg.name
        if not name and st is not None and st.first_prompt:
            name = st.first_prompt[:60]
        return name

    # ---- scan -----------------------------------------------------------
    def scan_once(self) -> dict:
        now = self.clock_ms()
        cfg = self.cfg
        entries = read_registry(cfg.claude_home_path / "sessions")
        live: dict[str, object] = {}
        for e in entries:
            if self.alive(e.pid, e.proc_start):
                live[e.session_id] = e  # later (higher pid) wins on duplicate ids
        # Ignore our own `claude -p` summarizer runs (they register like sessions but are not user sessions).
        skip_cwd = str((self.cfg.db_path.parent / "summarizer-cwd").resolve())
        live = {k: v for k, v in live.items()
                if not (v.cwd and os.path.realpath(v.cwd) == skip_cwd)}
        board_dirty = False
        stats = {"live": len(live), "closed": 0, "new": 0}

        for sid, reg in live.items():
            row = self.repo.get_session(sid)
            is_new = row is None
            if row is not None and row.get("closed_at") is not None:
                # same session resumed in a new process: reopen
                row = None
                is_new = True
            path, st = self._transcript(sid)
            cwd = (st.current_cwd if st and st.current_cwd else None) or reg.cwd
            upd = {"session_id": sid, "pid": reg.pid, "proc_start": reg.proc_start,
                   "raw_status": reg.status, "closed_at": None}
            if is_new:
                upd["launch_cwd"] = reg.cwd or cwd or ""
                upd["started_at"] = reg.started_at
                upd["created_at"] = now
                upd["user_created"] = int(reg.kind in (None, "interactive")) if not st \
                    else int(reg.kind in (None, "interactive") and st.user_prompt_count >= 1
                             and is_interactive(st))
            elif st:
                upd["user_created"] = int(reg.kind in (None, "interactive")
                                          and st.user_prompt_count >= 1 and is_interactive(st))
            if cwd:
                upd["current_cwd"] = cwd
                upd["project_key"] = derive_project_key(cwd, self.workspace_projects)
            if path:
                upd["transcript_path"] = str(path)
            acts = [reg.updated_at]
            if st:
                upd["transcript_offset"] = st.offset
                upd["model"] = st.model
                upd["context_tokens"] = None if st.compacted_after_last_usage \
                    else st.last_assistant_usage_tokens
                win, inferred = effective_window(st.model, st.max_context_tokens, cfg)
                upd["context_window"] = win
                upd["window_inferred"] = int(inferred)
                upd["last_prompt"] = (st.last_prompt or "")[:200] or None
                acts.append(st.last_record_at)
            if path:
                try:
                    acts.append(int(path.stat().st_mtime * 1000))
                except OSError:
                    pass
            acts = [a for a in acts if a]
            if acts:
                upd["last_activity_at"] = max(acts)
            name = self._auto_name(reg, st)
            if name:
                upd["auto_name"] = name

            seen_at = row.get("seen_at") if row else None
            status, detail = compute_status(reg, True, st, now, cfg, seen_at,
                                            self.ctx.hook_hints.get(sid))
            prev = row.get("status") if row else None
            upd["status"] = status
            if is_new or prev != status:
                upd["status_since"] = now
            _, changed = self.repo.upsert_session(upd)
            if is_new:
                stats["new"] += 1
                self._link_pending(sid, reg)
                board_dirty = True
            if is_new or prev != status:
                self.repo.add_status_event(sid, status, now, detail)
                self._publish_session(sid, force=True)
            elif changed:
                self._publish_session(sid)

        # close open sessions that are no longer live
        for row in self.repo.list_open_sessions():
            sid = row["session_id"]
            if sid in live:
                continue
            self._close(sid, now)
            stats["closed"] += 1
            board_dirty = True
        if board_dirty:
            self._publish_board()
        return stats

    def _link_pending(self, sid: str, reg) -> None:
        try:
            pl = self.repo.take_pending_launch(reg.pid)
            if not pl:
                return
            old = pl.get("resume_of")
            if old and old != sid:
                # `claude --resume` produced a new id: inherit the old row's card slot + pin
                m = self.repo.get_membership(old)
                if m:
                    self.repo.move_session(sid, m["card_id"], m["position"])
                    self.repo.set_pinned(sid, bool(m["pinned"]))
                    self.repo.move_session(old, None, 0)  # old row -> History
                    return
            if pl.get("card_id") is not None:
                self.repo.move_session(sid, pl["card_id"], 10 ** 9)
        except Exception as e:  # noqa: BLE001
            log.warning("pending-launch link failed for pid %s: %s", reg.pid, e)

    def _close(self, sid: str, now: int) -> None:
        st = self.states.get(sid)
        path = self.paths.get(sid)
        if path is not None and st is not None:
            try:
                st = update_state(path, st)
                self.states[sid] = st
            except OSError:
                pass
        try:
            if st is not None:
                snap_svc.seed_away_summary(self.repo, sid, st.away_summaries, now,
                                           self.cfg.snapshots.auto_away_summary)
        except Exception as e:  # noqa: BLE001
            log.warning("away-summary seed failed for %s: %s", sid, e)
        self.repo.mark_closed(sid, now)
        self.repo.add_status_event(sid, CLOSED, now, None)
        self._publish_session(sid, force=True)
        self.states.pop(sid, None)
        self.paths.pop(sid, None)
        self._last_pub.pop(sid, None)
        self.ctx.hook_hints.pop(sid, None)

    # ---- maintenance ----------------------------------------------------
    def import_outbox(self) -> int:
        if not self.outbox_dir.is_dir():
            return 0
        n = 0
        done = self.outbox_dir / "imported"
        for f in sorted(self.outbox_dir.glob("*.json")):
            try:
                b = json.loads(f.read_text())
                if not isinstance(b, dict):
                    raise ValueError("not an object")
                tags = b.get("tags") or []
                files = b.get("files") or []
                if isinstance(tags, str):
                    tags = tags.split(",")
                if isinstance(files, str):
                    files = files.splitlines()
                created = b.get("created_at")
                created = created if isinstance(created, int) else self.clock_ms()
                snap_svc.create_snapshot(self.repo, b.get("session_id"), b.get("title") or "",
                                         b.get("summary_md") or "", b.get("kind") or "manual",
                                         tags, files, created)
                done.mkdir(exist_ok=True)
                f.rename(done / f.name)
                n += 1
            except (OSError, ValueError) as e:
                log.warning("outbox import skipped %s: %s", f.name, e)
                try:
                    if self.clock_ms() / 1000 - f.stat().st_mtime > 7 * 86400:
                        f.rename(f.with_suffix(".bad"))
                except OSError:
                    pass
        return n

    def maintenance(self) -> dict:
        now = self.clock_ms()
        out = {"outbox": self.import_outbox(), "pruned": self.repo.prune(now, self.cfg)}
        day = _dt.datetime.fromtimestamp(now / 1000).strftime("%Y%m%d")
        dest = self.backup_dir / f"tracker-{day}.db"
        if not dest.exists():
            self.repo.backup(str(dest))
            out["backup"] = str(dest)
            keep = max(1, self.cfg.retention.backups_keep)
            for old in sorted(self.backup_dir.glob("tracker-????????.db"))[:-keep]:
                try:
                    old.unlink()
                except OSError:
                    pass
        return out

    def _maybe_maintain(self) -> None:
        t = self.mono()
        if self._last_maint is None or t - self._last_maint >= MAINTENANCE_INTERVAL_S:
            self._last_maint = t
            try:
                self.maintenance()
            except Exception:  # noqa: BLE001
                log.exception("maintenance failed")

    # ---- lifecycle ------------------------------------------------------
    def startup(self) -> None:
        try:
            self.import_outbox()
        except Exception:  # noqa: BLE001
            log.exception("outbox import failed")
        live = {e.session_id for e in read_registry(self.cfg.claude_home_path / "sessions")
                if self.alive(e.pid, e.proc_start)}
        try:
            n = self.backfill(skip=live)
            log.info("backfilled %d closed sessions", n)
        except Exception:  # noqa: BLE001
            log.exception("backfill failed")

    def stop(self) -> None:
        self._stop.set()

    def run_loop(self) -> None:
        interval = max(0.2, float(self.cfg.scan.registry_interval_s))
        while not self._stop.is_set():
            try:
                self.scan_once()
                self._maybe_maintain()
            except Exception:  # noqa: BLE001
                log.exception("scan failed")
            self._stop.wait(interval)


def setup_logging(cfg) -> None:
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    sh = logging.StreamHandler(sys.stderr)
    sh.setFormatter(fmt)
    root.addHandler(sh)
    try:
        cfg.log_path.parent.mkdir(parents=True, exist_ok=True)
        fh = logging.handlers.RotatingFileHandler(cfg.log_path, maxBytes=1_000_000, backupCount=3)
        fh.setFormatter(fmt)
        root.addHandler(fh)
    except OSError as e:
        log.warning("file logging disabled: %s", e)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="tracker.daemon")
    ap.add_argument("--config")
    ap.add_argument("--once", action="store_true", help="run one scan and exit")
    a = ap.parse_args(argv)
    cfg = load_config(a.config)
    setup_logging(cfg)
    repo = Repo(str(cfg.db_path))
    try:
        from tracker.focus.bridge import FocusBridge
        focus = FocusBridge(cfg)
    except Exception:  # noqa: BLE001
        focus = None
    ctx = Ctx(cfg, repo, focus=focus)
    d = Daemon(cfg, repo, ctx)
    d.startup()
    if a.once:
        print(json.dumps(d.scan_once()))
        d.maintenance()
        repo.close()
        return 0

    srv = create_server(ctx)
    t = threading.Thread(target=srv.serve_forever, name="api", daemon=True)
    t.start()
    log.info("listening on %s:%s", *srv.server_address[:2])

    from tracker.summary.service import Summarizer
    summ = Summarizer(repo, cfg, d, ctx.bus)
    threading.Thread(target=summ.run_loop, name="summarizer", daemon=True).start()

    def _sig(_n, _f):
        d.stop()
        summ.stop()
    signal.signal(signal.SIGTERM, _sig)
    signal.signal(signal.SIGINT, _sig)
    try:
        d.run_loop()
    finally:
        srv.shutdown()
        srv.server_close()
        t.join(timeout=5)
        repo.close()
        log.info("stopped")
    return 0


if __name__ == "__main__":
    sys.exit(main())
