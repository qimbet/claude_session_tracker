import json
import os
import pathlib
import subprocess
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
INSTALL = ROOT / "install" / "install.py"
CTL = ROOT / "bin" / "tracker-ctl"


class InstallTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        t = pathlib.Path(self.tmp.name)
        self.home = t / "home"
        (self.home / ".claude").mkdir(parents=True)
        (self.home / ".claude" / "settings.json").write_text('{"model": "x"}\n')
        (self.home / ".claude" / "CLAUDE.md").write_text("# mine\n")
        self.ledger = t / "LEDGER.md"
        self.ledger.write_text("# ledger\n")
        stub = t / "bin"
        stub.mkdir()
        (stub / "systemctl").write_text(f'#!/bin/sh\necho "$@" >> {t}/sysctl.log\n')
        (stub / "systemctl").chmod(0o755)
        self.t = t
        self.env = {k: v for k, v in os.environ.items() if not k.startswith(("XDG_", "TRACKER_"))}
        self.env.update(HOME=str(self.home), TRACKER_LEDGER=str(self.ledger),
                        PATH=f"{stub}:{os.environ['PATH']}")

    def tearDown(self):
        self.tmp.cleanup()

    def run_py(self, *args, script=INSTALL):
        return subprocess.run([sys.executable, str(script), *args], env=self.env,
                              capture_output=True, text=True)

    def tree(self):
        return sorted(str(p.relative_to(self.home)) for p in self.home.rglob("*"))

    def test_dry_run_changes_nothing(self):
        before, led = self.tree(), self.ledger.read_text()
        r = self.run_py("install", "--dry-run", "--yes")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("[dry-run]", r.stdout)
        self.assertEqual(self.tree(), before)
        self.assertEqual(self.ledger.read_text(), led)
        self.assertFalse((self.t / "sysctl.log").exists())

    def test_install_idempotent_and_uninstall(self):
        r = self.run_py("install", "--hooks", "--claude-md")
        self.assertEqual(r.returncode, 0, r.stderr)
        h = self.home
        unit = h / ".config/systemd/user/claude-session-tracker.service"
        self.assertIn("Restart=on-failure", unit.read_text())
        self.assertIn(str(ROOT), unit.read_text())
        self.assertTrue((h / ".local/share/applications/claude-session-tracker.desktop").exists())
        ext = h / ".local/share/gnome-shell/extensions/session-tracker-focus@claude-workspace.local"
        self.assertTrue((ext / "extension.js").exists())
        self.assertEqual(os.readlink(h / ".claude/skills/snapshot"), str(ROOT / "skill/snapshot"))
        self.assertIn("tracker-hook", (h / ".claude/settings.json").read_text())
        self.assertIn("model", json.loads((h / ".claude/settings.json").read_text()))
        self.assertIn("session-tracker:snapshot-prompts BEGIN", (h / ".claude/CLAUDE.md").read_text())
        self.assertTrue(list((h / ".claude").glob("settings.json.bak-claude-*")))
        self.assertTrue(list((h / ".claude").glob("CLAUDE.md.bak-claude-*")))
        led = self.ledger.read_text()
        for needle in ("claude-session-tracker.service", ".desktop", "gnome-shell/extensions",
                       "skills/snapshot", "settings.json", "CLAUDE.md"):
            self.assertIn(needle, led)
        self.assertIn("enable --now", (self.t / "sysctl.log").read_text())

        r2 = self.run_py("install", "--hooks", "--claude-md")
        self.assertIn("Nothing to do", r2.stdout)
        self.assertEqual(self.ledger.read_text(), led)

        r3 = self.run_py("uninstall")
        self.assertEqual(r3.returncode, 0, r3.stderr)
        self.assertEqual([p for p in self.tree() if "bak-claude" not in p and not p.endswith(("/user", "systemd", "applications", "extensions", "gnome-shell", "skills", "share", ".local", ".config"))],
                         [".claude", ".claude/CLAUDE.md", ".claude/settings.json"])
        self.assertEqual((h / ".claude/CLAUDE.md").read_text(), "# mine\n")
        self.assertEqual(json.loads((h / ".claude/settings.json").read_text()), {"model": "x"})
        self.assertIn("removed", self.ledger.read_text())

    def test_foreign_files_untouched(self):
        unit = self.home / ".config/systemd/user/claude-session-tracker.service"
        unit.parent.mkdir(parents=True)
        unit.write_text("[Unit]\nmine\n")
        skill = self.home / ".claude/skills/snapshot"
        skill.mkdir(parents=True)
        self.run_py("install")
        self.assertEqual(unit.read_text(), "[Unit]\nmine\n")
        self.assertTrue(skill.is_dir() and not skill.is_symlink())
        self.run_py("uninstall")
        self.assertEqual(unit.read_text(), "[Unit]\nmine\n")
        self.assertTrue(skill.is_dir())

    def test_hooks_not_applied_by_default(self):
        self.run_py("install")
        self.assertNotIn("tracker-hook", (self.home / ".claude/settings.json").read_text())

    def test_ctl_snapshots_and_help(self):
        flag = ROOT / "config" / "snapshot-prompts.enabled"
        was = flag.exists()
        try:
            self.assertIn("off", self.run_py("off", script=CTL).stdout + self.run_py("snapshots", "off", script=CTL).stdout)
            self.assertFalse(flag.exists())
            self.run_py("snapshots", "on", script=CTL)
            self.assertTrue(flag.exists())
        finally:
            flag.touch() if was else flag.unlink(missing_ok=True)
        self.assertIn("usage", self.run_py("help", script=CTL).stdout)

    def test_ctl_doctor_runs(self):
        r = self.run_py("doctor", script=CTL)
        self.assertIn("doctor:", r.stdout)


if __name__ == "__main__":
    unittest.main()
