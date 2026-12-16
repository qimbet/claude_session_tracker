import dataclasses
import pathlib
import random
import sqlite3
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from helpers import FakeClock, make_temp_db, temp_dir  # noqa: E402

from tracker.config import load_config  # noqa: E402
from tracker.db.repo import Repo  # noqa: E402

DAY = 86400000


class Base(unittest.TestCase):
    def setUp(self):
        self._td = temp_dir()
        self.dir = self._td.__enter__()
        self.clock = FakeClock()
        self.repo = Repo(str(self.dir / "t.db"), clock=self.clock.now_ms)
        self.addCleanup(self._td.__exit__, None, None, None)
        self.addCleanup(self.repo.close)

    def sess(self, sid, **kw):
        d = {"session_id": sid, "launch_cwd": "/x", "started_at": self.clock.now_ms(),
             "status": "idle"}
        d.update(kw)
        return self.repo.upsert_session(d)[0]

    def positions(self, card_id):
        b = self.repo.board()
        card = next(c for c in b["cards"] if c["card_id"] == card_id)
        return [(s["session_id"], s["card_position"]) for s in card["sessions"]]


class SchemaTests(Base):
    def test_created_and_idempotent(self):
        c = sqlite3.connect(self.dir / "t.db")
        self.assertEqual(c.execute("PRAGMA user_version").fetchone()[0], 1)
        tables = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        for t in ("sessions", "cards", "card_membership", "pending_launches", "status_history",
                  "snapshots", "snapshots_fts", "settings"):
            self.assertIn(t, tables)
        c.close()
        self.sess("a")
        Repo(str(self.dir / "t.db")).close()
        self.assertIsNotNone(self.repo.get_session("a"))

    def test_helper_schema_matches(self):
        (self.dir / "sub").mkdir()
        path, conn = make_temp_db(self.dir / "sub")
        self.assertTrue(conn.execute("SELECT 1 FROM sqlite_master WHERE name='snapshots_fts'").fetchone())
        conn.close()


class SessionTests(Base):
    def test_upsert_changed(self):
        row, ch = self.repo.upsert_session({"session_id": "a", "launch_cwd": "/p", "status": "idle"})
        self.assertTrue(ch)
        self.assertEqual(row["status"], "idle")
        self.clock.advance(5)
        row2, ch2 = self.repo.upsert_session({"session_id": "a", "status": "idle"})
        self.assertFalse(ch2)
        self.assertEqual(row2["updated_at"], row["updated_at"])
        self.clock.advance(5)
        row3, ch3 = self.repo.upsert_session({"session_id": "a", "status": "working"})
        self.assertTrue(ch3)
        self.assertEqual(row3["status_since"], self.clock.now_ms())
        self.assertEqual(row3["launch_cwd"], "/p")
        with self.assertRaises(ValueError):
            self.repo.upsert_session({"session_id": "a", "bogus": 1})

    def test_open_and_history(self):
        self.sess("a")
        self.sess("b")
        self.sess("c", user_created=0)
        self.assertEqual({s["session_id"] for s in self.repo.list_open_sessions()}, {"a", "b", "c"})
        now = self.clock.now_ms()
        self.repo.mark_closed("a", now - 1000)
        self.repo.mark_closed("c", now - 500)
        self.repo.upsert_session({"session_id": "b", "last_prompt": "fix the ELECTRON bug"})
        self.repo.mark_closed("b", now - 100)
        self.assertEqual([s["session_id"] for s in self.repo.list_open_sessions()], [])
        h = self.repo.list_history(60, None, 10, 0)
        self.assertEqual([s["session_id"] for s in h], ["b", "a"])  # c excluded, newest first
        self.assertEqual([s["session_id"] for s in self.repo.list_history(60, "electron", 10, 0)], ["b"])
        self.assertEqual(len(self.repo.list_history(60, None, 1, 1)), 1)
        self.repo.mark_closed("a", now - 61 * DAY)
        self.assertEqual([s["session_id"] for s in self.repo.list_history(60, None, 10, 0)], ["b"])

    def test_names_seen(self):
        self.sess("a")
        self.repo.set_user_name("a", " Hi ")
        self.repo.mark_seen("a", 42)
        s = self.repo.get_session("a")
        self.assertEqual((s["user_name"], s["seen_at"]), ("Hi", 42))
        self.repo.set_user_name("a", None)
        self.assertIsNone(self.repo.get_session("a")["user_name"])


class CardTests(Base):
    def test_card_crud_and_order(self):
        a, b, c = (self.repo.create_card(t, "/w") for t in "abc")
        self.assertEqual([a["position"], b["position"], c["position"]], [0, 1, 2])
        self.assertEqual(self.repo.rename_card(a["card_id"], "A2")["title"], "A2")
        r = self.repo.update_card(c["card_id"], position=0, collapsed=True)
        self.assertEqual(r["position"], 0)
        self.assertEqual(r["collapsed"], 1)
        self.assertEqual([x["title"] for x in self.repo.board()["cards"]], ["c", "A2", "b"])
        self.repo.delete_card(c["card_id"])
        self.assertEqual([x["position"] for x in self.repo.board()["cards"]], [0, 1])
        with self.assertRaises(ValueError):
            self.repo.update_card(a["card_id"], nope=1)
        with self.assertRaises(KeyError):
            self.repo.update_card(999, title="x")

    def test_move_and_board(self):
        c1 = self.repo.create_card("one")["card_id"]
        c2 = self.repo.create_card("two")["card_id"]
        for s in "abc":
            self.sess(s)
        for i, s in enumerate("abc"):
            self.repo.move_session(s, c1, i)
        self.assertEqual(self.positions(c1), [("a", 0), ("b", 1), ("c", 2)])
        self.repo.move_session("a", c1, 99)
        self.assertEqual(self.positions(c1), [("b", 0), ("c", 1), ("a", 2)])
        self.repo.move_session("c", c2, 0)
        self.assertEqual(self.positions(c1), [("b", 0), ("a", 1)])
        self.assertEqual(self.positions(c2), [("c", 0)])
        self.repo.move_session("b", None, 0)
        self.assertEqual([s["session_id"] for s in self.repo.board()["unsorted"]], ["b"])
        self.assertEqual(self.positions(c1), [("a", 0)])

    def test_random_moves_stay_dense(self):
        rnd = random.Random(7)
        cards = [self.repo.create_card(f"c{i}")["card_id"] for i in range(3)]
        sids = [f"s{i}" for i in range(8)]
        for s in sids:
            self.sess(s)
        for _ in range(300):
            self.repo.move_session(rnd.choice(sids), rnd.choice(cards + [None]), rnd.randint(0, 6))
            seen = set()
            for cid in cards:
                pos = [p for _, p in self.positions(cid)]
                self.assertEqual(pos, list(range(len(pos))))
                seen |= {s for s, _ in self.positions(cid)}
            unsorted = {s["session_id"] for s in self.repo.board()["unsorted"]}
            self.assertEqual(seen | unsorted, set(sids))
            self.assertFalse(seen & unsorted)

    def test_pin_and_close(self):
        c1 = self.repo.create_card("one")["card_id"]
        for s in "abc":
            self.sess(s)
            self.repo.move_session(s, c1, 99)
        self.repo.set_pinned("a", True)
        with self.assertRaises(ValueError):
            self.sess("z") and self.repo.set_pinned("z", True)
        now = self.clock.now_ms()
        self.repo.mark_closed("a", now)
        self.repo.mark_closed("b", now)
        self.assertEqual(self.positions(c1), [("a", 0), ("c", 1)])
        self.assertEqual(self.repo.get_session("a")["status"], "closed")
        self.assertEqual([s["session_id"] for s in self.repo.list_history(60, None, 10, 0)], ["b"])
        # deleting the card sends the closed pinned session to history, open one to unsorted
        self.repo.delete_card(c1)
        self.assertEqual({s["session_id"] for s in self.repo.list_history(60, None, 10, 0)}, {"a", "b"})
        self.assertEqual([s["session_id"] for s in self.repo.board()["unsorted"]], ["c", "z"])

    def test_pinned_flag_survives_move(self):
        c1 = self.repo.create_card("one")["card_id"]
        c2 = self.repo.create_card("two")["card_id"]
        self.sess("a")
        self.repo.move_session("a", c1, 0)
        self.repo.set_pinned("a", True)
        self.repo.move_session("a", c2, 0)
        self.assertEqual(self.repo.board()["cards"][1]["sessions"][0]["pinned"], 1)


class StatusLaunchTests(Base):
    def test_status_history(self):
        self.sess("a")
        for i, st in enumerate(["working", "idle", "working"]):
            self.repo.add_status_event("a", st, 100 + i, f"d{i}")
        h = self.repo.status_history("a", 2)
        self.assertEqual([e["at"] for e in h], [102, 101])
        self.assertEqual(h[0]["detail"], "d2")

    def test_pending_launch(self):
        c1 = self.repo.create_card("one")["card_id"]
        self.repo.add_pending_launch(10, c1, "/w", None)
        self.repo.add_pending_launch(11, None, "/w", "sid")
        d = self.repo.take_pending_launch(10)
        self.assertEqual((d["card_id"], d["cwd"]), (c1, "/w"))
        self.assertIsNone(self.repo.take_pending_launch(10))
        self.clock.advance(11 * 60)
        self.assertIsNone(self.repo.take_pending_launch(11))


class SnapshotTests(Base):
    def test_fts_and_filters(self):
        self.sess("a", project_key="proj1", last_activity_at=500)
        self.sess("b", project_key="proj2")
        s1 = self.repo.add_snapshot({"session_id": "a", "project_key": "proj1", "created_at": 1000,
                                     "title": "Choose Electron", "summary_md": "decided on gtk instead",
                                     "tags": ["ui", "decision"]})
        self.repo.add_snapshot({"session_id": "b", "project_key": "proj2", "created_at": 2000,
                                "title": "DB work", "summary_md": "sqlite fts5 done"})
        self.assertEqual(s1["tags"], "ui,decision")
        q = lambda **k: [s["title"] for s in self.repo.query_snapshots(**{"project": None, "q": None,
                         "since": None, "until": None, "session_id": None, "limit": 10, **k})]
        self.assertEqual(q(q="electron"), ["Choose Electron"])
        self.assertEqual(q(q="elec"), ["Choose Electron"])
        self.assertEqual(q(q="sqlite fts5"), ["DB work"])
        self.assertEqual(q(q="decision"), ["Choose Electron"])
        self.assertEqual(q(q='"weird" AND (') , [])
        self.assertEqual(q(), ["DB work", "Choose Electron"])
        self.assertEqual(q(project="proj1"), ["Choose Electron"])
        self.assertEqual(q(since=1500), ["DB work"])
        self.assertEqual(q(until=1500), ["Choose Electron"])
        self.assertEqual(q(session_id="b"), ["DB work"])
        self.assertEqual(q(q="gtk", project="proj2"), [])
        self.assertEqual(q(limit=1), ["DB work"])
        pr = {p["project_key"]: p for p in self.repo.projects()}
        self.assertEqual((pr["proj1"]["session_count"], pr["proj1"]["snapshot_count"],
                          pr["proj1"]["last_activity"]), (1, 1, 1000))
        with self.assertRaises(ValueError):
            self.repo.add_snapshot({"session_id": "a", "title": "x"})

    def test_fts_survives_delete(self):
        self.sess("a")
        self.repo.add_snapshot({"session_id": "a", "title": "t", "summary_md": "zebra"})
        self.repo._conn.execute("UPDATE snapshots SET summary_md='giraffe'")
        self.assertEqual(len(self.repo.query_snapshots(q="zebra")), 0)
        self.assertEqual(len(self.repo.query_snapshots(q="giraffe")), 1)
        self.repo._conn.execute("DELETE FROM snapshots")
        self.assertEqual(len(self.repo.query_snapshots(q="giraffe")), 0)


class PruneTests(Base):
    def test_prune(self):
        cfg = load_config(None)
        now = self.clock.now_ms()
        old = now - 61 * DAY
        c1 = self.repo.create_card("one")["card_id"]
        for sid in ("old", "old_pinned", "old_snap", "recent", "open", "old_unsorted"):
            self.sess(sid)
        for sid in ("old", "old_pinned", "old_snap", "old_unsorted"):
            self.repo.mark_closed(sid, old)
        self.repo.mark_closed("recent", now - 59 * DAY)
        # pinned must be set before close to survive; reproduce: pin then close
        self.repo.move_session("old_pinned", c1, 0)  # closed, unpinned membership re-added
        self.repo.set_pinned("old_pinned", True)
        self.repo.add_snapshot({"session_id": "old_snap", "title": "t", "summary_md": "s"})
        self.repo.add_status_event("open", "idle", now - 15 * DAY, None)
        self.repo.add_status_event("open", "idle", now - 13 * DAY, None)
        self.repo.add_status_event("old", "idle", now - 70 * DAY, None)
        self.repo.add_pending_launch(1, None, "/", None)
        self.clock.advance(11 * 60)
        self.repo.add_pending_launch(2, None, "/", None)
        now = self.clock.now_ms()
        out = self.repo.prune(now, cfg)
        self.assertEqual(out["sessions"], 2)  # old, old_unsorted
        self.assertEqual(out["status_history"], 1)  # 15d row; the 70d row cascaded with its session
        self.assertEqual(out["pending_launches"], 1)
        remaining = {r[0] for r in self.repo._conn.execute("SELECT session_id FROM sessions")}
        self.assertEqual(remaining, {"old_pinned", "old_snap", "recent", "open"})
        self.assertEqual(len(self.repo.status_history("open")), 1)
        self.assertEqual(len(self.repo.query_snapshots()), 1)

    def test_snapshot_days(self):
        cfg = load_config(None)
        cfg = dataclasses.replace(cfg, retention=dataclasses.replace(cfg.retention, snapshot_days=10))
        self.sess("a")
        now = self.clock.now_ms()
        self.repo.add_snapshot({"session_id": "a", "title": "o", "summary_md": "s", "created_at": now - 11 * DAY})
        self.repo.add_snapshot({"session_id": "a", "title": "n", "summary_md": "s", "created_at": now - 1 * DAY})
        self.assertEqual(self.repo.prune(now, cfg)["snapshots"], 1)
        self.assertEqual([s["title"] for s in self.repo.query_snapshots()], ["n"])

    def test_backup(self):
        self.sess("a")
        dest = self.dir / "bk" / "b.db"
        self.repo.backup(str(dest))
        r2 = Repo(str(dest))
        self.assertIsNotNone(r2.get_session("a"))
        r2.close()


if __name__ == "__main__":
    unittest.main()
