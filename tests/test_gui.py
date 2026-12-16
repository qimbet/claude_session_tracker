"""M12 tests that need no display: URL policy, health check, size state."""
import importlib.util
import json
import pathlib
import tempfile
import unittest

from helpers import ROOT

try:
    spec = importlib.util.spec_from_file_location("gui_app", ROOT / "gui" / "app.py")
    gui = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(gui)
except Exception as e:  # gi/WebKit missing
    gui = None
    _err = e


@unittest.skipIf(gui is None, "gi/WebKit unavailable")
class GuiTests(unittest.TestCase):
    def test_local_url(self):
        for u in ("http://127.0.0.1:47821/x", "http://localhost/", "about:blank"):
            self.assertTrue(gui.is_local_url(u), u)
        for u in ("https://example.com/", "http://127.0.0.1.evil.com/", "file:///etc/passwd"):
            self.assertFalse(gui.is_local_url(u), u)

    def test_health_down(self):
        self.assertFalse(gui.health_ok("http://127.0.0.1:1/", timeout=0.5))

    def test_size_roundtrip(self):
        with tempfile.TemporaryDirectory() as d:
            p = pathlib.Path(d) / "sub" / "s.ini"
            self.assertEqual(gui.read_size(p), (1200, 800))
            gui.write_size(900, 700, p)
            self.assertEqual(gui.read_size(p), (900, 700))

    def test_title_and_id(self):
        self.assertEqual(gui.TITLE, "Claude Sessions")
        self.assertEqual(gui.APP_ID, "local.claudeworkspace.SessionTracker")


if __name__ == "__main__":
    unittest.main()
