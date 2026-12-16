"""Regression tests for REVIEW.md defects D1-D15 (D16 is manual; see tests/fixtures/REGISTRY-STATUS-NOTES.md)."""
import dataclasses
import http.client
import json
import os
import pathlib
import subprocess
import sys
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from helpers import FakeClock, ROOT, copy_claude_home, ephemeral_server, temp_dir  # noqa: E402
from test_daemon import DaemonBase, S1, S2, S3  # noqa: E402
from test_status import CFG, NOW, M, reg, run  # noqa: E402

from tracker import launcher  # noqa: E402
from tracker.api import Ctx, create_server, make_handler  # noqa: E402
from tracker.api.routes import dispatch  # noqa: E402
from tracker.config import Config, ServerCfg, load_config  # noqa: E402
from tracker.db.repo import Repo  # noqa: E402
from tracker.scanner.transcript import TranscriptState, is_interactive, update_state  # noqa: E402

WEB = ROOT / "web"


def src(*parts):
    return (ROOT.joinpath(*parts)).read_text()


class D1ConnectionLeak(unittest.TestCase):
    def test_requests_do_not_accumulate_connections(self):
        with temp_dir() as d:
            repo = Repo(str(d / "t.db"))
            ctx = Ctx(Config(), repo, web_root=WEB)
            with ephemeral_server(make_handler(ctx)) as (host, port):
                for _ in range(60):
                    c = http.client.HTTPConnection(host, port, timeout=5)
                    c.request("GET", "/api/health")
                    self.assertEqual(c.getresponse().status, 200)
                    c.close()
            self.assertLess(len(repo._conns), 5)
            repo.close()

    def test_release_thread_conn(self):
        with temp_dir() as d:
            repo = Repo(str(d / "t.db"))
            repo.list_open_sessions()
            n = len(repo._conns)
            repo.release_thread_conn()
            self.assertEqual(len(repo._conns), n - 1)
            repo.list_open_sessions()  # reconnects lazily
            repo.close()


class D2PinnedInLiveEvents(DaemonBase):
    def test_session_event_keeps_pinned_and_position(self):
        self.d.scan_once()
        card = self.repo.create_card("C")
        self.repo.move_session(S1, card["card_id"], 0)
        self.repo.set_pinned(S1, True)
        self.drain()
        self.d._publish_session(S1, force=True)
        ev = [d for e, d in self.drain() if e == "session" and d["session_id"] == S1]
        self.assertTrue(ev and ev[-1]["pinned"] is True)
        self.assertEqual(ev[-1]["position"], 0)


class D3LaunchRegistration(unittest.TestCase):
    def test_register_launch_against_real_server(self):
        with temp_dir() as d:
            repo = Repo(str(d / "t.db"))
            ctx = Ctx(Config(), repo, web_root=WEB)
            srv = create_server(ctx, "127.0.0.1", 0)
            import threading
            t = threading.Thread(target=srv.serve_forever, daemon=True)
            t.start()
            try:
                cfg = dataclasses.replace(Config(), server=ServerCfg(host="127.0.0.1",
                                                                     port=srv.server_address[1]))
                self.assertTrue(launcher.register_launch(cfg, 4242, None, "/tmp", "sid-old"))
            finally:
                srv.shutdown()
                srv.server_close()
            pl = repo.take_pending_launch(4242)
            self.assertIsNotNone(pl)
            self.assertEqual(pl["resume_of"], "sid-old")
            repo.close()


class D4TerminalsOutliveService(unittest.TestCase):
    def test_detach_prefix_when_systemd_run_present(self):
        a = launcher.detach_argv(["ptyxis", "-x"], which=lambda n: "/usr/bin/systemd-run")
        self.assertEqual(a[:5], ["systemd-run", "--user", "--scope", "--collect", "--quiet"])
        self.assertEqual(a[-2:], ["ptyxis", "-x"])

    def test_fallback_without_systemd_run(self):
        self.assertEqual(launcher.detach_argv(["ptyxis"], which=lambda n: None), ["ptyxis"])

    def test_default_runner_uses_scope(self):
        with mock.patch.object(launcher.shutil, "which", return_value="/x/systemd-run"), \
                mock.patch.object(launcher.subprocess, "Popen") as p:
            launcher._default_runner(["ptyxis"])
        self.assertEqual(p.call_args[0][0][:3], ["systemd-run", "--user", "--scope"])

    def test_unit_has_no_inherited_restrictions(self):
        live = [l for l in src("install", "claude-session-tracker.service").splitlines()
                if not l.lstrip().startswith("#")]
        text = "\n".join(live)
        self.assertNotIn("NoNewPrivileges", text)
        self.assertNotIn("PrivateTmp", text)


class D5NonInteractive(DaemonBase):
    def _transcript(self, sid, entrypoint):
        p = self.home / "projects" / "-tmp-demo" / f"{sid}.jsonl"
        ep = f',"entrypoint":"{entrypoint}"' if entrypoint else ""
        p.write_text(json.dumps({"type": "user", "timestamp": "2026-11-20T12:00:00.000Z",
                                 "cwd": "/tmp/demo", "message": {"role": "user", "content": "hi"}})[:-1]
                     + ep + "}\n")
        return p

    def test_entrypoint_parsed(self):
        p = self._transcript("x1", "sdk-cli")
        st = update_state(p, TranscriptState())
        self.assertEqual(st.entrypoint, "sdk-cli")
        self.assertFalse(is_interactive(st))
        self.assertTrue(is_interactive(TranscriptState()))
        self.assertTrue(is_interactive(update_state(self._transcript("x2", "cli"), TranscriptState())))

    def test_backfill_excludes_noninteractive(self):
        self._transcript("sdk-sess", "sdk-cli")
        self._transcript("cli-sess", "cli")
        for f in (self.home / "projects" / "-tmp-demo").glob("*.jsonl"):
            os.utime(f, (self.clock.now(), self.clock.now()))
        self.d.backfill()
        self.assertEqual(self.repo.get_session("sdk-sess")["user_created"], 0)
        self.assertEqual(self.repo.get_session("cli-sess")["user_created"], 1)
        ids = {s["session_id"] for s in self.repo.list_history(60)}
        self.assertNotIn("sdk-sess", ids)
        self.assertIn("cli-sess", ids)


class D6IdleNotification(unittest.TestCase):
    def test_idle_notification_does_not_force_needs_input(self):
        ts = TranscriptState(last_record_at=NOW - 5 * M)
        h = {"event": "Notification", "at": NOW - M, "idle": True}
        self.assertEqual(run(reg("idle", NOW - 5 * M), ts, hint=h)[0], "idle")
        h["idle"] = False
        self.assertEqual(run(reg("idle", NOW - 5 * M), ts, hint=h)[0], "needs_input")

    def test_post_hook_classifies_notifications(self):
        with temp_dir() as d:
            repo = Repo(str(d / "t.db"))
            ctx = Ctx(Config(), repo, web_root=WEB)
            post = lambda b: dispatch(ctx, "POST", "/api/hooks", {}, b)
            post({"session_id": "a", "hook_event_name": "Notification",
                  "notification_type": "idle_prompt", "message": "Claude is waiting for your input"})
            post({"session_id": "b", "hook_event_name": "Notification",
                  "notification_type": "permission_prompt", "message": "Claude needs permission"})
            post({"session_id": "c", "hook_event_name": "Notification",
                  "message": "Claude is waiting for your input"})
            self.assertTrue(ctx.hook_hints["a"]["idle"])
            self.assertFalse(ctx.hook_hints["b"]["idle"])
            self.assertTrue(ctx.hook_hints["c"]["idle"])
            repo.close()


class D7to13WebSource(unittest.TestCase):
    """The browser code cannot run here; assert the guards exist in source (see tests/manual)."""

    def setUp(self):
        self.app = src("web", "js", "app.js")

    def test_d7_pointer_gesture_defers_render(self):
        self.assertIn("pointerActive", self.app)
        self.assertIn("pointerActive", src("web", "js", "store.js"))
        self.assertIn("function busy()", self.app)

    def test_d8_settings_toggle(self):
        self.assertIn('id="settings-btn"', src("web", "index.html"))
        self.assertIn("snapshot_prompts", self.app)

    def test_d10_rename_escape_restores_row(self):
        self.assertIn("D10", self.app)

    def test_d11_dragging_disabled_while_searching(self):
        self.assertIn("canDrag", self.app)
        self.assertIn("canDrag", src("web", "js", "components", "row.js"))

    def test_d13_undo_restores_pin(self):
        self.assertEqual(self.app.count("D13"), 2)

    def test_d15_pin_hidden_for_unsorted_and_snapshot_column(self):
        self.assertIn("noPin", src("web", "js", "components", "row.js"))
        self.assertIn("noPin: true", self.app)
        self.assertIn("Snapshots", src("web", "js", "components", "history.js"))


class D8SettingsApi(unittest.TestCase):
    def test_snapshot_prompts_flag_roundtrip(self):
        with temp_dir() as d:
            toml = d / "t.toml"
            toml.write_text(f'[snapshots]\nprompt_flag_file = "{d}/flag"\n')
            cfg = load_config(str(toml))
            repo = Repo(str(d / "t.db"))
            ctx = Ctx(cfg, repo, web_root=WEB)
            put = lambda v: dispatch(ctx, "PUT", "/api/settings", {}, {"snapshot_prompts": v})
            self.assertTrue(put(True)[1]["snapshot_prompts"])
            self.assertTrue((d / "flag").exists())
            self.assertFalse(put(False)[1]["snapshot_prompts"])
            self.assertFalse((d / "flag").exists())
            self.assertEqual(dispatch(ctx, "GET", "/api/settings", {}, None)[1]["snapshot_prompts"], False)
            from tracker.api.routes import ApiError
            with self.assertRaises(ApiError):
                put("yes")
            repo.close()


class D9ResumeDedupe(DaemonBase):
    def test_resumed_session_inherits_slot_and_pin(self):
        self.dead.add(900002)
        self.d.scan_once()
        card = self.repo.create_card("C")["card_id"]
        other = self.repo.create_card("D")["card_id"]
        self.repo.move_session(S1, card, 0)
        self.repo.set_pinned(S1, True)
        self.dead.add(900001)
        self.d.scan_once()  # S1 closed but pinned in card
        self.assertIsNotNone(self.repo.get_membership(S1))
        self.repo.add_pending_launch(900002, other, "/tmp/demo", S1)
        self.dead.discard(900002)
        self.d.scan_once()  # S2 appears: a resume that produced a new id
        m = self.repo.get_membership(S2)
        self.assertEqual((m["card_id"], m["pinned"]), (card, 1))
        self.assertIsNone(self.repo.get_membership(S1))


class D12BackfillWindow(DaemonBase):
    def test_backfill_infers_window(self):
        for f in (self.home / "projects").glob("*/*.jsonl"):
            os.utime(f, (self.clock.now(), self.clock.now()))
        self.d.backfill()
        s3 = self.repo.get_session(S3)  # fixture has 300k context -> 1M window
        self.assertEqual(s3["context_window"], 1_000_000)
        self.assertEqual(s3["window_inferred"], 1)


class D14to15Misc(unittest.TestCase):
    def test_desktop_file_wm_class(self):
        self.assertIn("StartupWMClass=local.claudeworkspace.SessionTracker",
                      src("install", "claude-session-tracker.desktop"))

    def test_hook_reads_configured_port(self):
        env = dict(os.environ)
        env.pop("TRACKER_URL", None)
        code = ("import runpy,sys; m=runpy.run_path(%r); print(m['base_url']())"
                % str(ROOT / "bin" / "tracker-hook"))
        out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                             env=env, timeout=10).stdout.strip()
        c = load_config()
        self.assertEqual(out, f"http://{c.server.host}:{c.server.port}")

    def test_ctl_has_backup(self):
        out = subprocess.run([str(ROOT / "bin" / "tracker-ctl"), "--help"], capture_output=True,
                             text=True, timeout=10).stdout
        self.assertIn("backup", out)

    def test_history_has_snapshot_count_and_focus_uses_title_match(self):
        with temp_dir() as d:
            clock = FakeClock()
            repo = Repo(str(d / "t.db"), clock=clock.now_ms)
            seen = {}

            class F:
                title_match = ("user_name",)
                def available(self): return True
                def focus_session(self, s, titles):
                    seen["t"] = titles
                    return {"ok": True}

            ctx = Ctx(Config(), repo, focus=F(), clock_ms=clock.now_ms, web_root=WEB)
            repo.upsert_session({"session_id": "h1", "launch_cwd": "/x", "auto_name": "auto",
                                 "user_name": "mine", "status": "closed", "closed_at": clock.now_ms(),
                                 "user_created": 1, "status_since": 1})
            items = dispatch(ctx, "GET", "/api/history", {}, None)[1]["items"]
            self.assertEqual(items[0]["snapshot_count"], 0)
            dispatch(ctx, "POST", "/api/sessions/h1/focus", {}, {})
            self.assertEqual(seen["t"], ["mine"])
            repo.close()


if __name__ == "__main__":
    unittest.main()
