import dataclasses
import http.client
import json
import pathlib
import sys
import threading
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from helpers import FakeClock, copy_claude_home, temp_dir  # noqa: E402

from tracker.api import Ctx, create_server  # noqa: E402
from tracker.config import Config, PathsCfg  # noqa: E402
from tracker.daemon import Daemon, main  # noqa: E402
from tracker.db.repo import Repo  # noqa: E402

S1 = "11111111-aaaa-4aaa-8aaa-000000000001"
S2 = "22222222-bbbb-4bbb-8bbb-000000000002"
S3 = "33333333-cccc-4ccc-8ccc-000000000003"


class DaemonBase(unittest.TestCase):
    def setUp(self):
        td = temp_dir()
        self.dir = td.__enter__()
        self.addCleanup(td.__exit__, None, None, None)
        self.home = copy_claude_home(self.dir)
        self.cfg = Config(paths=PathsCfg(claude_home=str(self.home), db=str(self.dir / "t.db"),
                                         log=str(self.dir / "t.log")))
        self.clock = FakeClock()
        self.repo = Repo(str(self.dir / "t.db"), clock=self.clock.now_ms)
        self.addCleanup(self.repo.close)
        self.ctx = Ctx(self.cfg, self.repo, clock_ms=self.clock.now_ms, web_root=self.dir)
        self.dead: set[int] = set()
        self.d = Daemon(self.cfg, self.repo, self.ctx, clock_ms=self.clock.now_ms,
                        alive_fn=lambda pid, ps: pid not in self.dead,
                        workspace_projects=self.dir / "ws", outbox_dir=self.dir / "outbox",
                        backup_dir=self.dir / "backups")
        self.events = self.ctx.bus.subscribe()

    def drain(self):
        out = []
        while not self.events.empty():
            out.append(self.events.get_nowait())
        return out


class TestScan(DaemonBase):
    def test_scan_upserts_sessions(self):
        st = self.d.scan_once()
        self.assertEqual(st["live"], 3)
        rows = {s["session_id"]: s for s in self.repo.list_open_sessions()}
        self.assertEqual(set(rows), {S1, S2, S3})
        s1 = rows[S1]
        self.assertEqual(s1["auto_name"], "Hello task")
        self.assertEqual(s1["pid"], 900001)
        self.assertEqual(s1["context_tokens"], 10150)
        self.assertEqual(s1["context_window"], 200000)
        self.assertEqual(s1["current_cwd"], "/tmp/demo")
        self.assertIsNotNone(s1["transcript_path"])
        self.assertTrue(s1["user_created"])
        for s in rows.values():
            hist = self.repo.status_history(s["session_id"])
            self.assertEqual(len(hist), 1)
            self.assertEqual(hist[0]["status"], s["status"])
        kinds = {e for e, _ in self.drain()}
        self.assertIn("session", kinds)
        self.assertIn("board", kinds)

    def test_rescan_is_quiet(self):
        self.d.scan_once()
        self.drain()
        self.d.scan_once()
        self.assertEqual(self.drain(), [])
        self.assertEqual(len(self.repo.status_history(S1)), 1)

    def test_status_change_records_history(self):
        self.d.scan_once()
        before = self.repo.get_session(S1)["status"]
        p = self.home / "sessions" / "900001.json"
        d = json.loads(p.read_text())
        d["status"] = "waiting"
        p.write_text(json.dumps(d))
        self.clock.advance(5)
        self.d.scan_once()
        self.assertEqual(self.repo.get_session(S1)["status"], "needs_input")
        self.assertNotEqual(before, "needs_input")
        self.assertEqual(self.repo.status_history(S1, 1)[0]["status"], "needs_input")

    def test_hook_hint_feeds_status(self):
        self.d.scan_once()
        self.ctx.hook_hints[S1] = {"event": "Notification", "at": self.clock.now_ms() + 10 ** 9}
        self.clock.advance(1)
        self.d.scan_once()
        self.assertEqual(self.repo.get_session(S1)["status"], "needs_input")

    def test_close_detection_and_away_summary(self):
        tp = next(self.home.glob(f"projects/*/{S1}.jsonl"))
        with open(tp, "a") as f:
            f.write(json.dumps({"type": "system", "subtype": "away_summary",
                                "timestamp": "2026-11-20T10:05:00.000Z",
                                "content": "Recap: hello added."}) + "\n")
        self.d.scan_once()
        self.dead.add(900001)
        self.clock.advance(3)
        st = self.d.scan_once()
        self.assertEqual(st["closed"], 1)
        s = self.repo.get_session(S1)
        self.assertEqual(s["status"], "closed")
        self.assertIsNotNone(s["closed_at"])
        self.assertIsNone(s["pid"])
        snaps = self.repo.query_snapshots(session_id=S1, limit=5)
        self.assertEqual(len(snaps), 1)
        self.assertEqual(snaps[0]["kind"], "away-summary")
        self.assertIn("Recap", snaps[0]["summary_md"])
        self.assertEqual(self.repo.status_history(S1, 1)[0]["status"], "closed")
        # a second scan must not re-close or duplicate
        self.d.scan_once()
        self.assertEqual(len(self.repo.query_snapshots(session_id=S1, limit=5)), 1)

    def test_away_summary_disabled(self):
        cfg = dataclasses.replace(self.cfg, snapshots=dataclasses.replace(
            self.cfg.snapshots, auto_away_summary=False))
        self.d.cfg = cfg
        tp = next(self.home.glob(f"projects/*/{S1}.jsonl"))
        with open(tp, "a") as f:
            f.write(json.dumps({"type": "system", "subtype": "away_summary",
                                "timestamp": "2026-11-20T10:05:00.000Z", "content": "x"}) + "\n")
        self.d.scan_once()
        self.dead.add(900001)
        self.d.scan_once()
        self.assertEqual(self.repo.query_snapshots(session_id=S1, limit=5), [])

    def test_pending_launch_links_card(self):
        card = self.repo.create_card("Work", None)
        self.repo.add_pending_launch(900002, card["card_id"], "/tmp/demo", None)
        self.d.scan_once()
        board = self.repo.board()
        members = [s["session_id"] for s in board["cards"][0]["sessions"]]
        self.assertEqual(members, [S2])
        self.assertIsNone(self.repo.take_pending_launch(900002))

    def test_unpinned_member_leaves_card_on_close(self):
        card = self.repo.create_card("Work", None)
        self.repo.add_pending_launch(900002, card["card_id"], "/tmp/demo", None)
        self.d.scan_once()
        self.dead.add(900002)
        self.d.scan_once()
        self.assertEqual(self.repo.board()["cards"][0]["sessions"], [])

    def test_reopen_after_close(self):
        self.d.scan_once()
        self.dead.add(900003)
        self.d.scan_once()
        self.assertEqual(self.repo.get_session(S3)["status"], "closed")
        self.dead.discard(900003)
        self.d.scan_once()
        s = self.repo.get_session(S3)
        self.assertIsNone(s["closed_at"])
        self.assertNotEqual(s["status"], "closed")


class TestMaintenance(DaemonBase):
    def test_backfill_marks_closed_and_skips_live(self):
        extra = self.home / "projects" / "-tmp-old"
        extra.mkdir()
        sid = "44444444-dddd-4ddd-8ddd-000000000004"
        (extra / f"{sid}.jsonl").write_text(json.dumps(
            {"type": "user", "timestamp": "2026-11-01T10:00:00.000Z", "cwd": "/tmp/old",
             "isSidechain": False, "message": {"role": "user", "content": "old prompt"}}) + "\n")
        n = self.d.backfill(skip={S1, S2, S3})
        self.assertEqual(n, 1)
        s = self.repo.get_session(sid)
        self.assertEqual(s["status"], "closed")
        self.assertTrue(s["user_created"])
        self.assertEqual(s["auto_name"], "old prompt")
        self.assertEqual(self.repo.list_open_sessions(), [])
        self.assertEqual(self.d.backfill(skip={S1, S2, S3}), 0)

    def test_startup_backfills_non_live_only(self):
        self.dead.add(900002)
        self.d.startup()
        self.assertIsNotNone(self.repo.get_session(S2))
        self.assertIsNone(self.repo.get_session(S1))

    def test_outbox_import(self):
        self.d.scan_once()
        ob = self.dir / "outbox"
        ob.mkdir()
        (ob / "a.json").write_text(json.dumps({
            "session_id": S1, "title": "T", "summary_md": "body", "kind": "manual",
            "tags": ["x"], "files": [], "created_at": 1795200000001}))
        (ob / "b.json").write_text(json.dumps({"session_id": "nope", "title": "T",
                                               "summary_md": "b"}))
        (ob / "c.json").write_text("garbage")
        self.assertEqual(self.d.import_outbox(), 1)
        self.assertEqual(len(self.repo.query_snapshots(session_id=S1, limit=5)), 1)
        self.assertFalse((ob / "a.json").exists())
        self.assertTrue((ob / "b.json").exists())  # kept for retry

    def test_maintenance_prunes_and_backs_up(self):
        self.d.scan_once()
        self.repo.add_status_event(S1, "idle", self.clock.now_ms() - 20 * 86400000, None)
        out = self.d.maintenance()
        self.assertEqual(out["pruned"]["status_history"], 1)
        self.assertTrue(pathlib.Path(out["backup"]).exists())
        self.assertNotIn("backup", self.d.maintenance())  # once per day

    def test_loop_stops(self):
        t = threading.Thread(target=self.d.run_loop)
        t.start()
        self.d.stop()
        t.join(5)
        self.assertFalse(t.is_alive())
        self.assertIsNotNone(self.repo.get_session(S1))


class TestServe(DaemonBase):
    def test_api_serves_daemon_data(self):
        self.d.scan_once()
        srv = create_server(self.ctx, "127.0.0.1", 0)
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            c = http.client.HTTPConnection("127.0.0.1", srv.server_address[1], timeout=5)
            c.request("GET", "/api/board")
            r = c.getresponse()
            body = json.loads(r.read())
            self.assertEqual(r.status, 200)
            ids = [s["session_id"] for s in body["unsorted"]]
            self.assertIn(S1, ids)
        finally:
            srv.shutdown()
            srv.server_close()
            t.join(5)


class TestMainOnce(unittest.TestCase):
    def test_once(self):
        with temp_dir() as d:
            home = copy_claude_home(d)
            cfgp = d / "c.toml"
            cfgp.write_text(f'[paths]\nclaude_home = "{home}"\ndb = "{d}/x.db"\nlog = "{d}/x.log"\n')
            import tracker.daemon as dm
            orig = dm.Daemon.__init__

            def init(self, cfg, repo, ctx, **kw):
                orig(self, cfg, repo, ctx, alive_fn=lambda p, s: True, **kw)
            dm.Daemon.__init__ = init
            try:
                self.assertEqual(main(["--config", str(cfgp), "--once"]), 0)
            finally:
                dm.Daemon.__init__ = orig
            r = Repo(str(d / "x.db"))
            self.addCleanup(r.close)
            self.assertEqual(len(r.list_open_sessions()), 3)


if __name__ == "__main__":
    unittest.main()


class TestHookReminder(DaemonBase):
    def _hook(self, ev="UserPromptSubmit", sid=S1):
        from tracker.api.routes import post_hook
        return post_hook(self.ctx, {}, {}, {"session_id": sid, "hook_event_name": ev})[1]

    def _flag(self, on=True):
        self.ctx.cfg = dataclasses.replace(
            self.cfg, snapshots=dataclasses.replace(
                self.cfg.snapshots, prompt_flag_file=str(self.dir / "flag")))
        if on:
            (self.dir / "flag").write_text("")

    def _tokens(self, n):
        self.repo.upsert_session({"session_id": S1, "context_tokens": n, "context_window": 100000})

    def test_thresholds_once_each(self):
        self.d.scan_once()
        self._flag()
        self._tokens(10000)
        self.assertNotIn("additional_context", self._hook())
        self._tokens(35000)
        self.assertIn("35%", self._hook()["additional_context"])
        self.assertNotIn("additional_context", self._hook())
        self._tokens(65000)
        self.assertIn("65%", self._hook()["additional_context"])
        self.assertNotIn("additional_context", self._hook("Stop"))
        self._tokens(20000)  # compaction: re-arm
        self.assertNotIn("additional_context", self._hook())
        self._tokens(40000)
        self.assertIn("additional_context", self._hook())

    def test_flag_absent_no_reminder(self):
        self.d.scan_once()
        self._flag(on=False)
        self._tokens(95000)
        self.assertNotIn("additional_context", self._hook())

    def test_hook_sets_hint(self):
        self._hook("Notification")
        self.assertEqual(self.ctx.hook_hints[S1]["event"], "Notification")
