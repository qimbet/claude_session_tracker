"""Repository over the tracker SQLite database (PLAN.md M2).

One sqlite3 connection per thread; all writes are serialized by a process-wide lock and run
inside BEGIN IMMEDIATE transactions. Rows are returned as plain dicts.
"""
from __future__ import annotations

import contextlib
import re
import threading
import time
from typing import Any, Callable

from .connection import connect
from .migrate import migrate

SESSION_COLUMNS = (
    "session_id pid proc_start launch_cwd current_cwd project_key transcript_path auto_name "
    "user_name model status status_since raw_status context_tokens context_window "
    "window_inferred last_prompt last_activity_at started_at closed_at user_created seen_at "
    "transcript_offset created_at updated_at"
).split()
CARD_UPDATABLE = ("title", "default_cwd", "collapsed", "position")
PENDING_LAUNCH_TTL_MS = 10 * 60 * 1000
SNAPSHOT_COLUMNS = ("session_id", "project_key", "cwd", "created_at", "kind", "title",
                    "summary_md", "context_tokens", "tags", "files_touched")


def _d(row) -> dict | None:
    return dict(row) if row is not None else None


class Repo:
    def __init__(self, db_path: str, clock: Callable[[], int] | None = None):
        self.db_path = str(db_path)
        self._clock = clock or (lambda: int(time.time() * 1000))
        self._local = threading.local()
        self._wlock = threading.RLock()
        self._conns: list = []
        self._conns_lock = threading.Lock()
        migrate(self._conn)
        self._conn.execute("CREATE TABLE IF NOT EXISTS session_summaries (session_id TEXT PRIMARY KEY, "
                           "text TEXT NOT NULL, src_size INTEGER NOT NULL DEFAULT 0, updated_at INTEGER NOT NULL)")

    # ---- infrastructure -------------------------------------------------
    @property
    def _conn(self):
        c = getattr(self._local, "conn", None)
        if c is None:
            c = connect(self.db_path)
            self._local.conn = c
            with self._conns_lock:
                self._conns.append(c)
        return c

    @contextlib.contextmanager
    def _tx(self):
        with self._wlock:
            c = self._conn
            c.execute("BEGIN IMMEDIATE")
            try:
                yield c
            except BaseException:
                c.execute("ROLLBACK")
                raise
            else:
                c.execute("COMMIT")

    def release_thread_conn(self) -> None:
        """Close and forget this thread's connection (per-request threads must not leak fds)."""
        c = getattr(self._local, "conn", None)
        if c is None:
            return
        self._local.conn = None
        with self._conns_lock:
            try:
                self._conns.remove(c)
            except ValueError:
                pass
        try:
            c.close()
        except Exception:
            pass

    def close(self) -> None:
        with self._conns_lock:
            for c in self._conns:
                try:
                    c.close()
                except Exception:
                    pass
            self._conns.clear()
        self._local = threading.local()

    def _now(self) -> int:
        return int(self._clock())

    # ---- sessions -------------------------------------------------------
    def upsert_session(self, s: dict) -> tuple[dict, bool]:
        """Insert or update by session_id. Only keys present in `s` are written.
        Returns (row, changed); updated_at only moves when something changed."""
        sid = s.get("session_id")
        if not sid:
            raise ValueError("session_id required")
        unknown = set(s) - set(SESSION_COLUMNS)
        if unknown:
            raise ValueError(f"unknown session fields: {sorted(unknown)}")
        now = self._now()
        with self._tx() as c:
            cur = _d(c.execute("SELECT * FROM sessions WHERE session_id=?", (sid,)).fetchone())
            if cur is None:
                row = {"status": "unknown", "status_since": now, "created_at": now,
                       "updated_at": now}
                row.update(s)
                row.setdefault("launch_cwd", row.get("current_cwd") or "")
                row["created_at"], row["updated_at"] = s.get("created_at", now), s.get("updated_at", now)
                cols = list(row)
                c.execute(f"INSERT INTO sessions({','.join(cols)}) VALUES({','.join('?' * len(cols))})",
                          [row[k] for k in cols])
                changed = True
            else:
                diff = {k: v for k, v in s.items()
                        if k not in ("session_id", "created_at", "updated_at") and cur.get(k) != v}
                if "status" in diff and "status_since" not in s:
                    diff["status_since"] = now
                changed = bool(diff)
                if changed:
                    diff["updated_at"] = now
                    c.execute(f"UPDATE sessions SET {','.join(k + '=?' for k in diff)} WHERE session_id=?",
                              [*diff.values(), sid])
            return _d(c.execute("SELECT * FROM sessions WHERE session_id=?", (sid,)).fetchone()), changed

    def get_session(self, sid: str) -> dict | None:
        return _d(self._conn.execute("SELECT * FROM sessions WHERE session_id=?", (sid,)).fetchone())

    def list_open_sessions(self) -> list[dict]:
        rows = self._conn.execute(
            "SELECT * FROM sessions WHERE closed_at IS NULL ORDER BY started_at, session_id")
        return [dict(r) for r in rows]

    def mark_closed(self, sid: str, at: int) -> None:
        """Close a session. Pinned card members stay in their card; unpinned memberships go."""
        with self._tx() as c:
            row = c.execute("SELECT status FROM sessions WHERE session_id=?", (sid,)).fetchone()
            if row is None:
                return
            now = self._now()
            c.execute("UPDATE sessions SET closed_at=?, pid=NULL, status='closed', "
                      "status_since=CASE WHEN status='closed' THEN status_since ELSE ? END, "
                      "updated_at=? WHERE session_id=?", (at, at, now, sid))
            m = c.execute("SELECT card_id, pinned FROM card_membership WHERE session_id=?",
                          (sid,)).fetchone()
            if m is not None and not m["pinned"]:
                c.execute("DELETE FROM card_membership WHERE session_id=?", (sid,))
                self._densify(c, m["card_id"])

    def set_user_name(self, sid: str, name: str | None) -> None:
        name = (name or "").strip() or None
        with self._tx() as c:
            c.execute("UPDATE sessions SET user_name=?, updated_at=? WHERE session_id=?",
                      (name, self._now(), sid))

    def mark_seen(self, sid: str, at: int) -> None:
        with self._tx() as c:
            c.execute("UPDATE sessions SET seen_at=?, updated_at=? WHERE session_id=?",
                      (at, self._now(), sid))

    def list_history(self, days: int, q: str | None = None, limit: int = 100,
                     offset: int = 0, now: int | None = None) -> list[dict]:
        """Closed, user-created sessions closed within `days`, not shown in a card."""
        now = self._now() if now is None else now
        sql = ("SELECT s.* FROM sessions s WHERE s.closed_at IS NOT NULL AND s.user_created=1 "
               "AND s.closed_at >= ? "
               "AND NOT EXISTS (SELECT 1 FROM card_membership m WHERE m.session_id=s.session_id)")
        args: list[Any] = [now - days * 86400000]
        if q and q.strip():
            like = "%" + re.sub(r"([\\%_])", r"\\\1", q.strip()) + "%"
            sql += (" AND (COALESCE(s.user_name,'') || ' ' || COALESCE(s.auto_name,'') || ' ' || "
                    "COALESCE(s.last_prompt,'') || ' ' || COALESCE(s.project_key,'') || ' ' || "
                    "COALESCE(s.launch_cwd,'') || ' ' || s.session_id) LIKE ? ESCAPE '\\'")
            args.append(like)
        sql += " ORDER BY s.closed_at DESC, s.session_id LIMIT ? OFFSET ?"
        args += [limit, offset]
        return [dict(r) for r in self._conn.execute(sql, args)]

    # ---- cards & membership --------------------------------------------
    def _card(self, c, card_id: int) -> dict:
        row = c.execute("SELECT * FROM cards WHERE card_id=?", (card_id,)).fetchone()
        if row is None:
            raise KeyError(f"no such card: {card_id}")
        return dict(row)

    def _densify(self, c, card_id: int | None) -> None:
        if card_id is None:
            return
        rows = c.execute("SELECT session_id FROM card_membership WHERE card_id=? "
                         "ORDER BY position, added_at, session_id", (card_id,)).fetchall()
        for i, r in enumerate(rows):
            c.execute("UPDATE card_membership SET position=? WHERE session_id=? AND position<>?",
                      (i, r["session_id"], i))

    def _densify_cards(self, c) -> None:
        rows = c.execute("SELECT card_id FROM cards ORDER BY position, card_id").fetchall()
        for i, r in enumerate(rows):
            c.execute("UPDATE cards SET position=? WHERE card_id=?", (i, r["card_id"]))

    def create_card(self, title: str, default_cwd: str | None = None) -> dict:
        title = (title or "").strip()
        if not title:
            raise ValueError("card title required")
        now = self._now()
        with self._tx() as c:
            pos = c.execute("SELECT COALESCE(MAX(position)+1, 0) FROM cards").fetchone()[0]
            cur = c.execute("INSERT INTO cards(title, default_cwd, position, created_at, updated_at) "
                            "VALUES(?,?,?,?,?)", (title, default_cwd, pos, now, now))
            return self._card(c, cur.lastrowid)

    def rename_card(self, card_id: int, title: str) -> dict:
        return self.update_card(card_id, title=title)

    def update_card(self, card_id: int, **fields) -> dict:
        bad = set(fields) - set(CARD_UPDATABLE)
        if bad:
            raise ValueError(f"unknown card fields: {sorted(bad)}")
        with self._tx() as c:
            self._card(c, card_id)
            if "title" in fields:
                fields["title"] = (fields["title"] or "").strip()
                if not fields["title"]:
                    raise ValueError("card title required")
            if "collapsed" in fields:
                fields["collapsed"] = 1 if fields["collapsed"] else 0
            newpos = fields.pop("position", None)
            if fields:
                fields["updated_at"] = self._now()
                c.execute(f"UPDATE cards SET {','.join(k + '=?' for k in fields)} WHERE card_id=?",
                          [*fields.values(), card_id])
            if newpos is not None:
                ids = [r[0] for r in c.execute(
                    "SELECT card_id FROM cards WHERE card_id<>? ORDER BY position, card_id", (card_id,))]
                ids.insert(max(0, min(int(newpos), len(ids))), card_id)
                for i, cid in enumerate(ids):
                    c.execute("UPDATE cards SET position=? WHERE card_id=?", (i, cid))
                c.execute("UPDATE cards SET updated_at=? WHERE card_id=?", (self._now(), card_id))
            return self._card(c, card_id)

    def delete_card(self, card_id: int) -> None:
        """Members fall out of the card (membership cascades): open ones become unsorted,
        closed ones (pinned) go to history."""
        with self._tx() as c:
            c.execute("DELETE FROM cards WHERE card_id=?", (card_id,))
            self._densify_cards(c)

    def move_session(self, sid: str, card_id: int | None, position: int) -> None:
        with self._tx() as c:
            if c.execute("SELECT 1 FROM sessions WHERE session_id=?", (sid,)).fetchone() is None:
                raise KeyError(f"no such session: {sid}")
            if card_id is not None:
                self._card(c, card_id)
            old = c.execute("SELECT card_id, pinned FROM card_membership WHERE session_id=?",
                            (sid,)).fetchone()
            src = old["card_id"] if old else None
            pinned = old["pinned"] if old else 0
            if old:
                c.execute("DELETE FROM card_membership WHERE session_id=?", (sid,))
            self._densify(c, src)
            if card_id is not None:
                ids = [r[0] for r in c.execute(
                    "SELECT session_id FROM card_membership WHERE card_id=? ORDER BY position",
                    (card_id,))]
                idx = max(0, min(int(position), len(ids)))
                c.execute("INSERT INTO card_membership(session_id, card_id, position, pinned, added_at) "
                          "VALUES(?,?,?,?,?)", (sid, card_id, idx, pinned, self._now()))
                ids.insert(idx, sid)
                for i, s in enumerate(ids):
                    c.execute("UPDATE card_membership SET position=? WHERE session_id=?", (i, s))

    def snapshot_count(self, sid: str) -> int:
        return self._conn.execute("SELECT COUNT(*) FROM snapshots WHERE session_id=?",
                                  (sid,)).fetchone()[0]

    def get_membership(self, sid: str) -> dict | None:
        return _d(self._conn.execute(
            "SELECT card_id, position, pinned FROM card_membership WHERE session_id=?",
            (sid,)).fetchone())

    def set_pinned(self, sid: str, pinned: bool) -> None:
        with self._tx() as c:
            cur = c.execute("UPDATE card_membership SET pinned=? WHERE session_id=?",
                            (1 if pinned else 0, sid))
            if cur.rowcount == 0:
                raise ValueError("session is not in a card; cannot pin")

    def board(self) -> dict:
        c = self._conn
        cards = [dict(r) for r in c.execute("SELECT * FROM cards ORDER BY position, card_id")]
        by_card = {card["card_id"]: card for card in cards}
        for card in cards:
            card["sessions"] = []
        rows = c.execute(
            "SELECT s.*, m.card_id AS card_id, m.position AS card_position, m.pinned AS pinned, "
            "m.added_at AS added_at FROM card_membership m JOIN sessions s USING(session_id) "
            "ORDER BY m.card_id, m.position")
        for r in rows:
            d = dict(r)
            by_card[d["card_id"]]["sessions"].append(d)
        unsorted = [dict(r) for r in c.execute(
            "SELECT s.* FROM sessions s WHERE s.closed_at IS NULL AND NOT EXISTS "
            "(SELECT 1 FROM card_membership m WHERE m.session_id=s.session_id) "
            "ORDER BY s.started_at, s.session_id")]
        return {"cards": cards, "unsorted": unsorted}

    # ---- status ---------------------------------------------------------
    def add_status_event(self, sid: str, status: str, at: int, detail: str | None = None) -> None:
        with self._tx() as c:
            c.execute("INSERT INTO status_history(session_id, status, at, detail) VALUES(?,?,?,?)",
                      (sid, status, at, detail))

    def status_history(self, sid: str, limit: int = 100) -> list[dict]:
        """Most recent events first."""
        rows = self._conn.execute(
            "SELECT * FROM status_history WHERE session_id=? ORDER BY at DESC, id DESC LIMIT ?",
            (sid, limit))
        return [dict(r) for r in rows]

    # ---- launches -------------------------------------------------------
    def add_pending_launch(self, pid: int, card_id: int | None, cwd: str | None,
                           resume_of: str | None = None) -> None:
        with self._tx() as c:
            c.execute("INSERT OR REPLACE INTO pending_launches(pid, card_id, cwd, resume_of, created_at) "
                      "VALUES(?,?,?,?,?)", (pid, card_id, cwd, resume_of, self._now()))

    def take_pending_launch(self, pid: int) -> dict | None:
        """Return and delete the pending launch for pid (None if absent or expired)."""
        with self._tx() as c:
            row = _d(c.execute("SELECT * FROM pending_launches WHERE pid=?", (pid,)).fetchone())
            if row is None:
                return None
            c.execute("DELETE FROM pending_launches WHERE pid=?", (pid,))
            if row["created_at"] < self._now() - PENDING_LAUNCH_TTL_MS:
                return None
            return row

    # ---- snapshots ------------------------------------------------------
    def add_snapshot(self, snap: dict) -> dict:
        unknown = set(snap) - set(SNAPSHOT_COLUMNS) - {"snapshot_id"}
        if unknown:
            raise ValueError(f"unknown snapshot fields: {sorted(unknown)}")
        for k in ("session_id", "title", "summary_md"):
            if not snap.get(k):
                raise ValueError(f"{k} required")
        row = {"created_at": self._now(), "kind": "manual"}
        row.update({k: v for k, v in snap.items() if v is not None or k in SNAPSHOT_COLUMNS})
        if isinstance(row.get("tags"), (list, tuple)):
            row["tags"] = ",".join(row["tags"])
        if isinstance(row.get("files_touched"), (list, tuple)):
            row["files_touched"] = "\n".join(row["files_touched"])
        cols = list(row)
        with self._tx() as c:
            cur = c.execute(f"INSERT INTO snapshots({','.join(cols)}) VALUES({','.join('?' * len(cols))})",
                            [row[k] for k in cols])
            return dict(c.execute("SELECT * FROM snapshots WHERE snapshot_id=?",
                                  (cur.lastrowid,)).fetchone())

    @staticmethod
    def _fts_query(q: str) -> str:
        terms = re.findall(r"\w+", q, flags=re.UNICODE)
        return " ".join(f'"{t}"' + ("*" if i == len(terms) - 1 else "") for i, t in enumerate(terms))

    def query_snapshots(self, project: str | None = None, q: str | None = None,
                        since: int | None = None, until: int | None = None,
                        session_id: str | None = None, limit: int = 20) -> list[dict]:
        where, args = [], []
        join = ""
        order = "s.created_at DESC, s.snapshot_id DESC"
        fts = self._fts_query(q) if q and q.strip() else ""
        if q and q.strip() and not fts:
            return []
        if fts:
            join = "JOIN snapshots_fts f ON f.rowid = s.snapshot_id"
            where.append("snapshots_fts MATCH ?")
            args.append(fts)
            order = "f.rank, s.created_at DESC"
        if project is not None:
            where.append("s.project_key=?")
            args.append(project)
        if since is not None:
            where.append("s.created_at>=?")
            args.append(since)
        if until is not None:
            where.append("s.created_at<=?")
            args.append(until)
        if session_id is not None:
            where.append("s.session_id=?")
            args.append(session_id)
        sql = (f"SELECT s.* FROM snapshots s {join} "
               f"{'WHERE ' + ' AND '.join(where) if where else ''} ORDER BY {order} LIMIT ?")
        return [dict(r) for r in self._conn.execute(sql, [*args, limit])]

    def projects(self) -> list[dict]:
        rows = self._conn.execute("""
            SELECT project_key,
                   SUM(sc) AS session_count, SUM(nc) AS snapshot_count, MAX(la) AS last_activity
            FROM (
              SELECT project_key, COUNT(*) AS sc, 0 AS nc, MAX(last_activity_at) AS la
                FROM sessions WHERE project_key IS NOT NULL GROUP BY project_key
              UNION ALL
              SELECT project_key, 0, COUNT(*), MAX(created_at)
                FROM snapshots WHERE project_key IS NOT NULL GROUP BY project_key
            ) GROUP BY project_key ORDER BY last_activity DESC, project_key""")
        return [dict(r) for r in rows]

    # ---- maintenance ----------------------------------------------------
    def prune(self, now: int, cfg) -> dict:
        """Apply retention (PLAN section 5). `cfg` is a Config (uses cfg.retention)."""
        ret = cfg.retention
        day = 86400000
        out = {"snapshots": 0, "sessions": 0, "status_history": 0, "pending_launches": 0}
        with self._tx() as c:
            if ret.snapshot_days and ret.snapshot_days > 0:
                out["snapshots"] = c.execute("DELETE FROM snapshots WHERE created_at < ?",
                                             (now - ret.snapshot_days * day,)).rowcount
            out["sessions"] = c.execute(
                "DELETE FROM sessions WHERE closed_at IS NOT NULL AND closed_at < ? "
                "AND NOT EXISTS (SELECT 1 FROM card_membership m WHERE m.session_id=sessions.session_id "
                "AND m.pinned=1) "
                "AND NOT EXISTS (SELECT 1 FROM snapshots n WHERE n.session_id=sessions.session_id)",
                (now - ret.history_days * day,)).rowcount
            out["status_history"] = c.execute("DELETE FROM status_history WHERE at < ?",
                                              (now - ret.status_history_days * day,)).rowcount
            out["pending_launches"] = c.execute("DELETE FROM pending_launches WHERE created_at < ?",
                                                (now - PENDING_LAUNCH_TTL_MS,)).rowcount
            for r in c.execute("SELECT DISTINCT card_id FROM card_membership").fetchall():
                self._densify(c, r[0])
        return out

    def backup(self, dest: str) -> None:
        import sqlite3
        import pathlib
        pathlib.Path(dest).parent.mkdir(parents=True, exist_ok=True)
        target = sqlite3.connect(dest)
        try:
            with self._wlock:
                self._conn.backup(target)
        finally:
            target.close()

    # ---- settings (small extra, used by UI prefs) -----------------------
    def get_summary(self, sid: str) -> dict | None:
        return _d(self._conn.execute("SELECT * FROM session_summaries WHERE session_id=?", (sid,)).fetchone())

    def set_summary(self, sid: str, text: str, src_size: int, at: int) -> None:
        with self._tx() as c:
            c.execute("INSERT INTO session_summaries(session_id,text,src_size,updated_at) VALUES(?,?,?,?) "
                      "ON CONFLICT(session_id) DO UPDATE SET text=excluded.text, src_size=excluded.src_size, "
                      "updated_at=excluded.updated_at", (sid, text, src_size, at))

    def get_setting(self, key: str, default: str | None = None) -> str | None:
        r = self._conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        return r[0] if r else default

    def set_setting(self, key: str, value: str) -> None:
        with self._tx() as c:
            c.execute("INSERT OR REPLACE INTO settings(key, value) VALUES(?,?)", (key, value))
