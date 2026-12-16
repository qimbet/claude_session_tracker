import http.server
import json
import os
import pathlib
import stat
import subprocess
import sys
import threading
import unittest

from tests.helpers import ROOT, free_port, temp_dir
from tracker import launcher
from tracker.config import load_config


class BuildCommand(unittest.TestCase):
    def setUp(self):
        self.cfg = load_config("/nonexistent/x.toml")

    def test_spaces_in_cwd(self):
        a = launcher.build_command(self.cfg, "/tmp/my dir", 3, launch_bin="/x/tl")
        self.assertEqual(a, ["ptyxis", "--new-window", "-d", "/tmp/my dir", "--", "/x/tl",
                             "--card", "3", "--cwd", "/tmp/my dir"])

    def test_resume_no_card(self):
        a = launcher.build_command(self.cfg, "/tmp", None, "sid-1", launch_bin="/x/tl")
        self.assertNotIn("--card", a)
        self.assertEqual(a[a.index("--resume") + 1], "sid-1")


    def test_name_passed_through(self):
        a = launcher.build_command(self.cfg, "/tmp", None, launch_bin="/x/tl", name="My task")
        self.assertEqual(a[a.index("--name") + 1], "My task")
        self.assertNotIn("--name", launcher.build_command(self.cfg, "/tmp", launch_bin="/x/tl"))

    def test_claude_argv_name(self):
        self.assertEqual(launcher.claude_argv(self.cfg, None, [], "Foo")[-2:], ["--name", "Foo"])


class Launch(unittest.TestCase):
    def setUp(self):
        self.cfg = load_config("/nonexistent/x.toml")
        self.calls = []

    def test_new_and_resume_use_runner(self):
        with temp_dir() as d:
            r = launcher.launch_new(1, str(d), self.cfg, runner=self.calls.append)
            r2 = launcher.launch_resume("abc", str(d), None, self.cfg, runner=self.calls.append)
        self.assertTrue(r["ok"])
        self.assertEqual(len(self.calls), 2)
        self.assertEqual(r2["command"], self.calls[1])
        self.assertIn("abc", self.calls[1])

    def test_missing_cwd_spawns_nothing(self):
        with self.assertRaises(launcher.LaunchError):
            launcher.launch_new(None, "/no/such/dir-xyz", self.cfg, runner=self.calls.append)
        self.assertEqual(self.calls, [])


class Main(unittest.TestCase):
    def test_daemon_down_still_execs(self):
        cfg = load_config("/nonexistent/x.toml")
        cfg = type(cfg)(**{**cfg.__dict__, "server": type(cfg.server)(port=free_port())})
        got = []
        launcher.main(["--resume", "s1", "--", "--foo"], cfg=cfg,
                      execvp=lambda f, a: got.append((f, a)))
        self.assertEqual(got, [("claude", ["claude", "--resume", "s1", "--foo"])])

    def test_registers_pid_with_daemon(self):
        seen = []

        class H(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                seen.append((self.path, json.loads(self.rfile.read(int(self.headers["Content-Length"])))))
                self.send_response(200); self.send_header("Content-Length", "0"); self.end_headers()
            def log_message(self, *a): pass

        port = free_port()
        srv = http.server.HTTPServer(("127.0.0.1", port), H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        cfg = load_config("/nonexistent/x.toml")
        cfg = type(cfg)(**{**cfg.__dict__, "server": type(cfg.server)(port=port)})
        try:
            launcher.main(["--card", "2", "--resume", "s9"], cfg=cfg, execvp=lambda f, a: None)
        finally:
            srv.shutdown()
        self.assertEqual(seen[0][0], "/api/launches")
        self.assertEqual(seen[0][1]["pid"], os.getpid())
        self.assertEqual((seen[0][1]["card_id"], seen[0][1]["resume_of"]), (2, "s9"))


class Script(unittest.TestCase):
    def test_script_execs_fake_claude(self):
        with temp_dir() as d:
            fake = d / "fakeclaude"
            out = d / "argv.txt"
            fake.write_text(f"#!/bin/sh\necho \"$@\" > {out}\n")
            fake.chmod(0o755)
            toml = d / "t.toml"
            toml.write_text(f'[server]\nport = {free_port()}\n[launch]\nclaude_cmd = "{fake}"\n')
            env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
            code = ("import sys; sys.path.insert(0, %r); from tracker import launcher, config; "
                    "launcher.main(sys.argv[1:], cfg=config.load_config(%r))" % (str(ROOT), str(toml)))
            subprocess.run([sys.executable, "-c", code, "--resume", "S", "--cwd", str(d)],
                           check=True, env=env, timeout=10)
            self.assertEqual(out.read_text().strip(), "--resume S")
        self.assertTrue(os.access(ROOT / "bin" / "tracker-launch", os.X_OK))


if __name__ == "__main__":
    unittest.main()
