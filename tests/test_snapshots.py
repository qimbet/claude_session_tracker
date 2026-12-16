import http.server
import json
import os
import pathlib
import subprocess
import sys
import threading
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from helpers import FakeClock, ROOT, ephemeral_server, free_port, temp_dir  # noqa: E402

from tracker.db.repo import Repo  # noqa: E402
from tracker.snapshots import service as svc  # noqa: E402

DAY = 86400000
CLI = str(ROOT / "bin" / "tracker-snapshot")


class Base(unittest.TestCase):
    def setUp(self):
        self._td = temp_dir()
        self.dir = self._td.__enter__()
        self.clock = FakeClock()
        self.repo = Repo(str(self.dir / "t.db"), clock=self.clock.now_ms)
        self.addCleanup(self._td.__exit__, None, None, None)
        self.addCleanup(self.repo.close)
        self.repo.upsert_session({"session_id": "aaaaaaaa-1", "launch_cwd": "/x",
                                  "project_key": "proj", "auto_name": "alpha",
                                  "context_tokens": 1234})
        self.repo.upsert_session({"session_id": "bbbbbbbb-2", "launch_cwd": "/x",
                                  "project_key": "proj", "user_name": "beta"})

    def snap(self, sid, title, body, at):
        return svc.create_snapshot(self.repo, sid, title, body, "manual", [], [], at)


class ServiceTests(Base):
    def test_create_fills_fields(self):
        s = svc.create_snapshot(self.repo, "aaaaaaaa-1", " T  one ", "body", "milestone",
                                ["a", "b"], ["f1", "f2"], 5000)
        self.assertEqual((s["project_key"], s["cwd"], s["context_tokens"], s["created_at"]),
                         ("proj", "/x", 1234, 5000))
        self.assertEqual((s["title"], s["tags"], s["files_touched"]), ("T one", "a,b", "f1\nf2"))

    def test_create_errors(self):
        for sid, kind in ((None, "manual"), ("nope", "manual"), ("aaaaaaaa-1", "bogus")):
            with self.assertRaises(ValueError):
                svc.create_snapshot(self.repo, sid, "t", "b", kind, [], [], 1)
        with self.assertRaises(ValueError):
            svc.create_snapshot(self.repo, "aaaaaaaa-1", "", "b", "manual", [], [], 1)
        self.assertTrue(svc.valid_kind("context-60"))

    def test_digest_order_and_prefix(self):
        self.snap("bbbbbbbb-2", "second", "S2", 2000)
        self.snap("aaaaaaaa-1", "first", "S1", 1000)
        d = svc.project_digest(self.repo, "proj", None)
        self.assertTrue(d.startswith(svc.DIGEST_PREFIX))
        self.assertIn("# Project proj — 2 snapshots across 2 sessions", d)
        self.assertLess(d.index("first"), d.index("second"))
        self.assertIn("alpha (aaaaaaaa) · manual", d)
        self.assertIn("beta (bbbbbbbb)", d)

    def test_digest_since_and_empty(self):
        self.snap("aaaaaaaa-1", "old", "x", 1000)
        self.snap("aaaaaaaa-1", "new", "y", 3000)
        d = svc.project_digest(self.repo, "proj", 2000)
        self.assertIn("new", d)
        self.assertNotIn("old", d)
        self.assertIn("0 snapshots", svc.project_digest(self.repo, "none", None))

    def test_digest_truncates_oldest_first(self):
        for i in range(10):
            self.snap("aaaaaaaa-1", f"title{i}", "z" * 300, 1000 + i)
        d = svc.project_digest(self.repo, "proj", None, max_chars=1500)
        self.assertLessEqual(len(d), 1500)
        self.assertIn("title9", d)
        self.assertNotIn("title0", d)
        self.assertIn("older snapshots omitted", d)
        self.assertTrue(d.startswith(svc.DIGEST_PREFIX))

    def test_digest_single_huge_truncated(self):
        self.snap("aaaaaaaa-1", "big", "z" * 5000, 1000)
        d = svc.project_digest(self.repo, "proj", None, max_chars=800)
        self.assertLessEqual(len(d), 800)

    def test_resolve_own_session(self):
        sd = self.dir / "sessions"
        sd.mkdir()
        (sd / "200.json").write_text(json.dumps({"sessionId": "sid-200"}))
        (sd / "150.json").write_text("not json")
        chain = lambda pid: [(pid, "python"), (150, "sh"), (200, "claude"), (1, "init")]  # noqa: E731
        self.assertEqual(svc.resolve_own_session(sd, 999, chain), "sid-200")
        self.assertIsNone(svc.resolve_own_session(sd, 999, lambda p: [(p, "x")]))
        self.assertIsNone(svc.resolve_own_session(self.dir / "missing", 1, chain))

    def test_seed_away_summary(self):
        recaps = [(1, "did A"), (2, "did B")]
        self.assertIsNone(svc.seed_away_summary(self.repo, "aaaaaaaa-1", recaps, 9, enabled=False))
        self.assertIsNone(svc.seed_away_summary(self.repo, "aaaaaaaa-1", [], 9))
        s = svc.seed_away_summary(self.repo, "aaaaaaaa-1", recaps, 9)
        self.assertEqual((s["kind"], s["title"]), ("away-summary", "alpha"))
        self.assertIn("did A", s["summary_md"])
        self.assertIn("did B", s["summary_md"])
        # already has a snapshot -> no second seed
        self.assertIsNone(svc.seed_away_summary(self.repo, "aaaaaaaa-1", recaps, 10))
        self.assertEqual(len(self.repo.query_snapshots(session_id="aaaaaaaa-1")), 1)


class CliTests(unittest.TestCase):
    def run_cli(self, args, env_extra, stdin=""):
        env = dict(os.environ, **env_extra)
        return subprocess.run([sys.executable, CLI, *args], input=stdin, text=True,
                              capture_output=True, env=env, timeout=30)

    def test_outbox_when_daemon_down(self):
        with temp_dir() as d:
            env = {"TRACKER_URL": f"http://127.0.0.1:{free_port()}", "TRACKER_OUTBOX": str(d / "ob")}
            r = self.run_cli(["save", "--title", "T", "--session", "sid1", "--tags", "a,b"],
                             env, stdin="### Goal\nx")
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("warning", r.stderr)
            files = list((d / "ob").glob("*.json"))
            self.assertEqual(len(files), 1)
            body = json.loads(files[0].read_text())
            self.assertEqual((body["session_id"], body["title"], body["tags"], body["kind"]),
                             ("sid1", "T", ["a", "b"], "manual"))

    def test_save_http_and_digest(self):
        seen = {}

        class H(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                n = int(self.headers["Content-Length"])
                seen["body"] = json.loads(self.rfile.read(n))
                seen["client"] = self.headers.get("X-Tracker-Client")
                out = json.dumps({"snapshot_id": 7, "session_name": "alpha"}).encode()
                self.send_response(200)
                self.end_headers()
                self.wfile.write(out)

            def do_GET(self):
                seen["path"] = self.path
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b"> digest text")

        with ephemeral_server(H) as (host, port):
            env = {"TRACKER_URL": f"http://{host}:{port}"}
            r = self.run_cli(["save", "--title", "T", "--session", "s1"], env, stdin="body")
            self.assertEqual(r.stdout.strip(), "snapshot #7 saved for alpha")
            self.assertEqual(seen["client"], "cli")
            r = self.run_cli(["digest", "--project", "p/x"], env)
            self.assertIn("digest text", r.stdout)
            self.assertIn("/api/projects/p%2Fx/digest", seen["path"])

    def test_save_no_session_fails(self):
        r = self.run_cli(["save", "--title", "T", "--session", ""], {"TRACKER_URL": "http://127.0.0.1:1"},
                         stdin="x")
        self.assertNotEqual(r.returncode, 0)


if __name__ == "__main__":
    unittest.main()
