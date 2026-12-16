import importlib.machinery
import importlib.util
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "install"))
import apply_claude_md as acm  # noqa: E402
import apply_hooks as ah  # noqa: E402

HOOK = ROOT / "bin" / "tracker-hook"


def load_hook():
    loader = importlib.machinery.SourceFileLoader("tracker_hook", str(HOOK))
    spec = importlib.util.spec_from_loader("tracker_hook", loader)
    m = importlib.util.module_from_spec(spec)
    loader.exec_module(m)
    return m


class HookTests(unittest.TestCase):
    def run_hook(self, stdin):
        env = dict(os.environ, TRACKER_URL="http://127.0.0.1:1")
        t = time.time()
        p = subprocess.run([sys.executable, str(HOOK)], input=stdin, capture_output=True, text=True, env=env)
        return p, time.time() - t

    def test_daemon_down_and_garbage(self):
        for s in ('{"hook_event_name":"UserPromptSubmit","session_id":"x"}', "garbage", ""):
            p, dt = self.run_hook(s)
            self.assertEqual(p.returncode, 0)
            self.assertEqual(p.stdout, "")
            self.assertLess(dt, 1.2)

    def test_thresholds_once(self):
        h = load_hook()
        self.assertIsNone(h.next_threshold(25, 0))
        self.assertEqual(h.next_threshold(31, 0), 30)
        self.assertIsNone(h.next_threshold(45, 30))
        self.assertEqual(h.next_threshold(65, 30), 60)
        self.assertEqual(h.next_threshold(95, 0), 90)
        self.assertIn("Context is at 60%", h.reminder_text(60))


class ClaudeMdTests(unittest.TestCase):
    def test_roundtrip_and_files(self):
        block = acm.read_block()
        self.assertIn("snapshot-prompts.enabled", block)
        orig = "# Mine\n\nline\n"
        once = acm.apply_block(orig, block)
        self.assertEqual(acm.apply_block(once, block), once)
        self.assertEqual(acm.remove_block(once), orig)
        self.assertEqual(acm.remove_block(acm.apply_block("", block)), "")
        self.assertTrue((ROOT / "config" / "snapshot-prompts.enabled").exists())

    def test_run_temp(self):
        with tempfile.TemporaryDirectory() as d:
            p = pathlib.Path(d) / "CLAUDE.md"
            p.write_text("# Mine\n")
            diff, ch = acm.run(p, dry_run=True, today="20261125")
            self.assertFalse(ch)
            self.assertIn("+## Session snapshots", diff)
            self.assertEqual(p.read_text(), "# Mine\n")
            acm.run(p, today="20261125")
            bak = pathlib.Path(d) / "CLAUDE.md.bak-claude-20261125"
            self.assertEqual(bak.read_text(), "# Mine\n")
            self.assertEqual(acm.run(p, today="20261125"), ("", False))
            acm.run(p, uninstall=True, today="20261125")
            self.assertEqual(p.read_text(), "# Mine\n")


class HooksTests(unittest.TestCase):
    def test_merge(self):
        frag = json.loads(ah.FRAGMENT.read_text())
        orig = {"model": "x", "hooks": {"PostToolUse": [{"hooks": [{"type": "command", "command": "log"}]}],
                                        "Stop": [{"hooks": [{"type": "command", "command": "mine"}]}]}}
        m = ah.merge_hooks(orig, frag)
        self.assertEqual(ah.merge_hooks(m, frag), m)
        self.assertEqual(len(m["hooks"]["Stop"]), 2)
        self.assertEqual(m["hooks"]["PostToolUse"], orig["hooks"]["PostToolUse"])
        self.assertEqual(ah.remove_hooks(m), orig)
        self.assertEqual(ah.remove_hooks(ah.merge_hooks({}, frag)), {})

    def test_run_temp(self):
        with tempfile.TemporaryDirectory() as d:
            p = pathlib.Path(d) / "settings.json"
            p.write_text('{"a": 1}')
            ah.run(p, dry_run=True, today="20261125")
            self.assertEqual(p.read_text(), '{"a": 1}')
            ah.run(p, today="20261125")
            self.assertEqual((pathlib.Path(d) / "settings.json.bak-claude-20261125").read_text(), '{"a": 1}')
            self.assertEqual(ah.run(p, today="20261125"), ("", False))
            ah.run(p, uninstall=True, today="20261125")
            self.assertEqual(json.loads(p.read_text()), {"a": 1})

    def test_cli_env_home(self):
        with tempfile.TemporaryDirectory() as d:
            env = dict(os.environ, TRACKER_CLAUDE_HOME=d)
            for s in ("apply_hooks.py", "apply_claude_md.py"):
                r = subprocess.run([sys.executable, str(ROOT / "install" / s)], env=env, capture_output=True, text=True)
                self.assertEqual(r.returncode, 0, r.stderr)
            self.assertTrue((pathlib.Path(d) / "settings.json").exists())
            self.assertTrue((pathlib.Path(d) / "CLAUDE.md").exists())


if __name__ == "__main__":
    unittest.main()
