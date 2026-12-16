import http.client
import json
import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from helpers import FakeClock, ephemeral_server, temp_dir  # noqa: E402

from tracker.api import Ctx, ApiServer, is_loopback, make_handler  # noqa: E402
from tracker.config import Config  # noqa: E402
from tracker.db.repo import Repo  # noqa: E402


class FakeFocus:
    def available(self):
        return True

    def focus_session(self, s, titles):
        self.last = (s["session_id"], titles)
        return {"ok": True, "method": "title", "window_id": 7, "reason": ""}


class ApiBase(unittest.TestCase):
    def setUp(self):
        self._td = temp_dir()
        self.dir = self._td.__enter__()
        self.addCleanup(self._td.__exit__, None, None, None)
        self.clock = FakeClock()
        self.repo = Repo(str(self.dir / "t.db"), clock=self.clock.now_ms)
        self.addCleanup(self.repo.close)
        (self.dir / "web").mkdir()
        (self.dir / "web" / "index.html").write_text("<h1>hi</h1>")
        (self.dir / "secret.txt").write_text("nope")
        self.spawned = []
        self.focus = FakeFocus()
        self.ctx = Ctx(Config(), self.repo, focus=self.focus, runner=self.spawned.append,
                       clock_ms=self.clock.now_ms, web_root=self.dir / "web", ping_s=0.2,
                       launch_bin="/bin/tl")
        self.repo.upsert_session({"session_id": "aaaaaaaa-1", "launch_cwd": str(self.dir),
                                  "project_key": "proj", "auto_name": "alpha", "status": "idle",
                                  "status_since": 1, "context_tokens": 80000,
                                  "model": "claude-sonnet-5-5"})
        self.repo.upsert_session({"session_id": "bbbbbbbb-2", "launch_cwd": str(self.dir),
                                  "project_key": "proj", "status": "working", "status_since": 1})
        cm = ephemeral_server(make_handler(self.ctx))
        self.host, self.port = cm.__enter__()
        self.addCleanup(cm.__exit__, None, None, None)

    def req(self, method, path, body=None, headers=None, client=True):
        h = {"Content-Type": "application/json"}
        if client and method != "GET":
            h["X-Tracker-Client"] = "test"
        h.update(headers or {})
        c = http.client.HTTPConnection(self.host, self.port, timeout=5)
        c.request(method, path, json.dumps(body) if body is not None else None, h)
        r = c.getresponse()
        raw = r.read()
        c.close()
        ctype = r.getheader("Content-Type", "")
        data = json.loads(raw) if "json" in ctype and raw else raw.decode()
        return r.status, data


class RouteTests(ApiBase):
    def test_health(self):
        st, d = self.req("GET", "/api/health")
        self.assertEqual(st, 200)
        self.assertTrue(d["ok"])
        self.assertEqual(d["sessions_open"], 2)
        self.assertTrue(d["focus_available"])

    def test_cards_board_move_pin(self):
        st, card = self.req("POST", "/api/cards", {"title": "Work", "default_cwd": str(self.dir)})
        self.assertEqual(st, 201)
        cid = card["card_id"]
        st, b = self.req("POST", "/api/sessions/aaaaaaaa-1/move", {"card_id": cid, "position": 0})
        self.assertEqual(st, 200)
        self.assertEqual(b["cards"][0]["sessions"][0]["name"], "alpha")
        self.assertEqual([s["session_id"] for s in b["unsorted"]], ["bbbbbbbb-2"])
        ctxd = b["cards"][0]["sessions"][0]["context"]
        self.assertEqual(ctxd["band"], "ok")
        self.assertEqual(ctxd["window"], 200000)
        self.assertEqual(self.req("POST", "/api/sessions/bbbbbbbb-2/pin", {"pinned": True})[0], 409)
        st, s = self.req("POST", "/api/sessions/aaaaaaaa-1/pin", {"pinned": True})
        self.assertTrue(s["pinned"])
        st, c2 = self.req("PATCH", f"/api/cards/{cid}", {"title": "Renamed", "collapsed": True})
        self.assertEqual((c2["title"], c2["collapsed"]), ("Renamed", 1))
        self.assertEqual(self.req("PATCH", "/api/cards/999", {"title": "x"})[0], 404)
        self.assertEqual(self.req("POST", "/api/cards", {"title": " "})[0], 400)
        self.assertEqual(self.req("GET", "/api/board")[1]["cards"][0]["title"], "Renamed")
        self.assertEqual(self.req("DELETE", f"/api/cards/{cid}")[0], 200)
        self.assertEqual(self.req("DELETE", f"/api/cards/{cid}")[0], 404)

    def test_session_get_patch_focus(self):
        st, d = self.req("GET", "/api/sessions/aaaaaaaa-1")
        self.assertEqual(st, 200)
        self.assertEqual(d["session"]["session_id"], "aaaaaaaa-1")
        self.assertIn("status_history", d)
        self.assertEqual(self.req("GET", "/api/sessions/nope")[0], 404)
        st, d = self.req("PATCH", "/api/sessions/aaaaaaaa-1", {"user_name": "Mine", "seen": True})
        self.assertEqual(d["name"], "Mine")
        self.assertIsNotNone(self.repo.get_session("aaaaaaaa-1")["seen_at"])
        st, f = self.req("POST", "/api/sessions/aaaaaaaa-1/focus", {})
        self.assertTrue(f["ok"])
        self.assertEqual(self.focus.last[1], ["Mine", "alpha"])
        self.assertEqual(self.req("PATCH", "/api/sessions/aaaaaaaa-1", {"user_name": 5})[0], 400)

    def test_new_session_named_and_unsorted(self):
        st, r = self.req("POST", "/api/new-session", {"cwd": str(self.dir), "name": " Fix bug "})
        self.assertEqual(st, 200)
        self.assertNotIn("--card", r["command"])
        self.assertEqual(r["command"][r["command"].index("--name") + 1], "Fix bug")
        st, r = self.req("POST", "/api/new-session", {"cwd": str(self.dir)})
        self.assertNotIn("--name", r["command"])

    def test_launch_restore_dismiss_history(self):
        _, card = self.req("POST", "/api/cards", {"title": "W"})
        cid = card["card_id"]
        st, r = self.req("POST", f"/api/cards/{cid}/new-session", {"cwd": str(self.dir)})
        self.assertEqual(st, 200)
        self.assertEqual(self.spawned[0], r["command"])
        self.assertIn("--card", r["command"])
        st, e = self.req("POST", f"/api/cards/{cid}/new-session", {"cwd": "/no/such/dir"})
        self.assertEqual(st, 400)
        self.assertEqual(e["error"]["code"], "bad_request")
        # close a pinned session -> restore & dismiss
        self.req("POST", "/api/sessions/aaaaaaaa-1/move", {"card_id": cid, "position": 0})
        self.req("POST", "/api/sessions/aaaaaaaa-1/pin", {"pinned": True})
        self.assertEqual(self.req("POST", "/api/sessions/aaaaaaaa-1/dismiss", {})[0], 409)
        self.repo.mark_closed("aaaaaaaa-1", self.clock.now_ms())
        self.repo.mark_closed("bbbbbbbb-2", self.clock.now_ms())
        st, r = self.req("POST", "/api/sessions/aaaaaaaa-1/restore", {})
        self.assertEqual(st, 200)
        self.assertIn("--resume", r["command"])
        self.assertEqual(r["command"][r["command"].index("--card") + 1], str(cid))
        self.assertEqual(self.req("POST", "/api/sessions/aaaaaaaa-1/dismiss", {})[0], 200)
        st, h = self.req("GET", "/api/history?days=60&limit=10")
        self.assertEqual(h["total"], 2)
        self.assertEqual({i["session_id"] for i in h["items"]}, {"aaaaaaaa-1", "bbbbbbbb-2"})
        st, h = self.req("GET", "/api/history?q=alpha")
        self.assertEqual(h["total"], 1)
        self.assertEqual(self.req("GET", "/api/history?limit=abc")[0], 400)

    def test_launches_hooks_settings(self):
        st, _ = self.req("POST", "/api/launches", {"pid": 4242, "card_id": None, "cwd": "/x",
                                                   "resume_of": None})
        self.assertEqual(st, 200)
        self.assertEqual(self.repo.take_pending_launch(4242)["cwd"], "/x")
        self.assertEqual(self.req("POST", "/api/launches", {"cwd": "/x"})[0], 400)
        st, d = self.req("POST", "/api/hooks", {"hook_event_name": "Stop", "session_id": "s1"})
        self.assertTrue(d["ok"])
        self.assertEqual(self.ctx.hook_hints["s1"]["event"], "Stop")
        self.req("PUT", "/api/settings", {"theme": "dark", "n": 3})
        st, s = self.req("GET", "/api/settings")
        s.pop("snapshot_prompts", None)  # derived from the flag file (D8)
        self.assertEqual(s, {"theme": "dark", "n": "3"})

    def test_snapshots_projects_digest(self):
        st, s = self.req("POST", "/api/snapshots", {
            "session_id": "aaaaaaaa-1", "title": "T1", "summary_md": "### Goal\nelectron thing",
            "tags": ["a", "b"], "files": ["x.py"]})
        self.assertEqual(st, 201)
        self.assertEqual(s["session_name"], "alpha")
        self.assertEqual(s["project_key"], "proj")
        self.assertEqual(self.req("POST", "/api/snapshots", {"session_id": "zzz", "title": "t",
                                                             "summary_md": "x"})[0], 400)
        self.assertEqual(self.req("POST", "/api/snapshots", {"session_id": "aaaaaaaa-1",
                                                             "title": "t", "summary_md": "x",
                                                             "kind": "bogus"})[0], 400)
        st, d = self.req("GET", "/api/snapshots?project=proj&q=electron&limit=5")
        self.assertEqual(len(d["items"]), 1)
        self.assertIn("summary_md", d["items"][0])
        self.assertEqual(len(self.req("GET", "/api/snapshots?project=other")[1]["items"]), 0)
        st, p = self.req("GET", "/api/projects")
        self.assertEqual(p["items"][0]["project_key"], "proj")
        self.assertEqual(p["items"][0]["snapshot_count"], 1)
        st, md = self.req("GET", "/api/projects/proj/digest?max_chars=5000")
        self.assertEqual(st, 200)
        self.assertIn("# Project proj", md)

    def test_unknown_route_and_method(self):
        self.assertEqual(self.req("GET", "/api/nope")[0], 404)
        self.assertEqual(self.req("DELETE", "/api/board")[0], 405)

    def test_bad_json(self):
        c = http.client.HTTPConnection(self.host, self.port)
        c.request("POST", "/api/cards", "{bad", {"X-Tracker-Client": "t"})
        self.assertEqual(c.getresponse().status, 400)


class SecurityTests(ApiBase):
    def test_csrf_missing_header(self):
        st, d = self.req("POST", "/api/cards", {"title": "x"}, client=False)
        self.assertEqual(st, 403)
        self.assertEqual(d["error"]["code"], "forbidden")
        self.assertEqual(self.repo.board()["cards"], [])

    def test_csrf_foreign_origin(self):
        st, _ = self.req("POST", "/api/cards", {"title": "x"}, headers={"Origin": "http://evil.example"})
        self.assertEqual(st, 403)
        st, _ = self.req("POST", "/api/cards", {"title": "x"},
                         headers={"Origin": f"http://localhost:{self.port}"})
        self.assertEqual(st, 201)
        st, _ = self.req("POST", "/api/cards", {"title": "y"},
                         headers={"Origin": f"http://127.0.0.1:{self.port}"})
        self.assertEqual(st, 201)

    def test_bad_host_rejected(self):
        st, _ = self.req("GET", "/api/health", headers={"Host": "evil.example"})
        self.assertEqual(st, 403)

    def test_static_and_traversal(self):
        st, body = self.req("GET", "/")
        self.assertEqual((st, body), (200, "<h1>hi</h1>"))
        self.assertEqual(self.req("GET", "/static/index.html")[0], 200)
        for p in ("/static/../tracker/config.py", "/static/../secret.txt",
                  "/static/%2e%2e/secret.txt", "/static/..%2fsecret.txt", "/static/", "/static/nope",
                  "/other"):
            self.assertEqual(self.req("GET", p)[0], 404, p)

    def test_loopback_only(self):
        self.assertTrue(is_loopback("127.0.0.1"))
        self.assertFalse(is_loopback("0.0.0.0"))
        self.assertFalse(is_loopback("192.168.1.5"))
        with self.assertRaises(ValueError):
            ApiServer(self.ctx, host="0.0.0.0", port=0)


class SseTests(ApiBase):
    def read_event(self, resp):
        ev = data = None
        while True:
            line = resp.fp.readline().decode()
            if line.startswith(":") or line.startswith("retry"):
                if line.startswith(":"):
                    return "ping", None
                continue
            if line.startswith("event:"):
                ev = line.split(":", 1)[1].strip()
            elif line.startswith("data:"):
                data = json.loads(line.split(":", 1)[1])
            elif line == "\n" and ev:
                return ev, data

    def test_board_then_session_after_patch(self):
        c = http.client.HTTPConnection(self.host, self.port, timeout=5)
        c.request("GET", "/api/events")
        r = c.getresponse()
        self.assertEqual(r.getheader("Content-Type").split(";")[0], "text/event-stream")
        ev, data = self.read_event(r)
        self.assertEqual(ev, "board")
        self.assertEqual(len(data["unsorted"]), 2)
        self.req("PATCH", "/api/sessions/aaaaaaaa-1", {"user_name": "Z"})
        while True:
            ev, data = self.read_event(r)
            if ev != "ping":
                break
        self.assertEqual(ev, "session")
        self.assertEqual(data["name"], "Z")
        # idle -> ping comment arrives
        self.assertEqual(self.read_event(r)[0], "ping")
        c.close()

    def test_bus_drop_oldest(self):
        from tracker.api import EventBus
        bus = EventBus(maxsize=3)
        q = bus.subscribe()
        for i in range(5):
            bus.publish("e", i)
        self.assertEqual([q.get_nowait()[1] for _ in range(3)], [2, 3, 4])


if __name__ == "__main__":
    unittest.main()
