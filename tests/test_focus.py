import json
import unittest

from helpers import FakeGdbus
from tracker.focus.bridge import FocusBridge, normalize_title, parse_gdbus


def gv(s):  # gdbus text for a string result
    return "(" + repr(s) + ",)\n"


class Script:
    """Method-aware fake runner built on FakeGdbus conventions."""
    def __init__(self, windows, act=True, ver="(uint32 1,)\n"):
        self.windows, self.act, self.ver, self.calls = windows, act, ver, []

    def __call__(self, argv, *a, **k):
        self.calls.append(argv)
        m = argv[argv.index("--method") + 1].rsplit(".", 1)[1]
        if m == "Version":
            return 0, self.ver, ""
        if m == "ListWindows":
            return 0, gv(json.dumps(self.windows)), ""
        return 0, "(true,)\n" if self.act else "(false,)\n", ""


W = [
    {"id": 7, "title": "bash", "pid": 100, "wm_class": "org.gnome.Ptyxis", "app_id": "org.gnome.Ptyxis"},
    {"id": 9, "title": "✳ Fix the parser", "pid": 100, "wm_class": "org.gnome.Ptyxis", "app_id": ""},
    {"id": 11, "title": "Fix the parser - firefox", "pid": 5, "wm_class": "firefox", "app_id": ""},
]


class T(unittest.TestCase):
    def test_parse(self):
        self.assertIs(parse_gdbus("(true,)"), True)
        self.assertEqual(parse_gdbus("(uint32 1,)"), 1)
        self.assertEqual(parse_gdbus("('{\"minimized\":true}',)"), '{"minimized":true}')
        self.assertEqual(parse_gdbus("('[{\"a\": \"it\\'s\"}]',)"), '[{"a": "it\'s"}]')

    def test_normalize(self):
        self.assertEqual(normalize_title("⠂ ✳ Fix  "), "fix")

    def test_fakegdbus_unavailable_and_cache(self):
        f = FakeGdbus(returncode=1, stderr="no")
        t = [0.0]
        b = FocusBridge(runner=f, clock=lambda: t[0])
        self.assertFalse(b.available()); self.assertFalse(b.available())
        self.assertEqual(len(f.calls), 1)
        t[0] = 31
        b.available()
        self.assertEqual(len(f.calls), 2)
        self.assertEqual(b.list_windows(), [])
        self.assertFalse(b.activate(1))
        self.assertEqual(b.focus_session({}, ["x"])["reason"], "focus extension unavailable")

    def test_fakegdbus_activate_args(self):
        f = FakeGdbus(stdout="(true,)\n")
        b = FocusBridge(runner=f)
        self.assertTrue(b.activate(42))
        self.assertIn("42", f.calls[0]); self.assertEqual(f.calls[0][0], "gdbus")
        self.assertTrue(b.activate_by_title("it's", ""))
        self.assertIn("'it\\'s'", f.calls[-1])

    def test_title_match_prefers_terminal(self):
        s = Script(W)
        r = FocusBridge(runner=s).focus_session({"pid": 1}, ["fix the parser"])
        self.assertEqual((r["ok"], r["method"], r["window_id"]), (True, "title", 9))

    def test_pid_fallback(self):
        s = Script(W)
        b = FocusBridge(runner=s, parent_chain=lambda p: [p, 100])
        r = b.focus_session({"pid": 55}, ["nomatch"])
        self.assertEqual((r["ok"], r["method"], r["window_id"]), (True, "pid", 7))

    def test_not_found(self):
        b = FocusBridge(runner=Script(W), parent_chain=lambda p: [p])
        r = b.focus_session({"pid": 55}, [])
        self.assertFalse(r["ok"]); self.assertEqual(r["reason"], "window not found")

    def test_activate_refused(self):
        r = FocusBridge(runner=Script(W, act=False)).focus_session({}, ["fix the parser"])
        self.assertFalse(r["ok"])


class Static(unittest.TestCase):
    def test_metadata(self):
        import pathlib
        d = pathlib.Path(__file__).parent.parent / "extension" / "session-tracker-focus@claude-workspace.local"
        m = json.loads((d / "metadata.json").read_text())
        self.assertEqual(m["shell-version"], ["50"])
        self.assertIn("ActivateByTitle", (d / "extension.js").read_text())


if __name__ == "__main__":
    unittest.main()
