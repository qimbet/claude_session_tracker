"""M11: web UI assets are served by the API static route and reference only existing files."""
import http.client
import pathlib
import re
import shutil
import subprocess
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from helpers import FakeClock, ephemeral_server, temp_dir  # noqa: E402

from tracker.api import Ctx, make_handler  # noqa: E402
from tracker.config import Config  # noqa: E402
from tracker.db.repo import Repo  # noqa: E402

WEB = pathlib.Path(__file__).resolve().parent.parent / "web"
IMPORT_RX = re.compile(r"""(?:from\s+|import\s*\(\s*|import\s+)['"](\.{1,2}/[^'"]+)['"]""")


class WebAssets(unittest.TestCase):
    def setUp(self):
        td = temp_dir()
        d = td.__enter__()
        self.addCleanup(td.__exit__, None, None, None)
        clock = FakeClock()
        repo = Repo(str(d / "t.db"), clock=clock.now_ms)
        self.addCleanup(repo.close)
        ctx = Ctx(Config(), repo, web_root=WEB, clock_ms=clock.now_ms)
        cm = ephemeral_server(make_handler(ctx))
        self.host, self.port = cm.__enter__()
        self.addCleanup(cm.__exit__, None, None, None)

    def get(self, path):
        c = http.client.HTTPConnection(self.host, self.port, timeout=5)
        c.request("GET", path)
        r = c.getresponse()
        body = r.read()
        c.close()
        return r.status, r.getheader("Content-Type", ""), body

    def test_index_and_references(self):
        st, ct, body = self.get("/")
        self.assertEqual(st, 200)
        self.assertIn("text/html", ct)
        html = body.decode()
        refs = re.findall(r'(?:src|href)="(/static/[^"]+)"', html)
        self.assertIn("/static/styles.css", refs)
        self.assertIn("/static/js/app.js", refs)
        for r in refs:
            self.assertEqual(self.get(r)[0], 200, r)

    def test_all_modules_served_and_imports_resolve(self):
        js = sorted(WEB.rglob("*.js"))
        self.assertGreaterEqual(len(js), 12)
        for f in js:
            rel = f.relative_to(WEB).as_posix()
            st, ct, body = self.get("/static/" + rel)
            self.assertEqual(st, 200, rel)
            self.assertIn("javascript", ct)
            for imp in IMPORT_RX.findall(body.decode()):
                target = (f.parent / imp).resolve()
                self.assertTrue(target.is_file(), f"{rel} imports missing {imp}")

    def test_required_ui_features_present(self):
        src = "\n".join(f.read_text() for f in WEB.rglob("*.js"))
        for needle in ["New claude session", "Rename card", "Session History", "Restore Session",
                       "/compact advisable", "EventSource", "/api/events", "Undo", "Alt", "aria-pressed",
                       "All sessions sorted", "Drag sessions here or start a new one",
                       "Tracker service not reachable", "gnome-extensions enable",
                       "X-Tracker-Client", "/focus", "/move", "/restore", "/pin"]:
            self.assertIn(needle, src, needle)
        css = (WEB / "styles.css").read_text()
        self.assertIn("prefers-color-scheme:dark", css)
        self.assertIn(":focus-visible", css)

    def test_no_external_resources(self):
        for f in [WEB / "index.html", WEB / "styles.css", *WEB.rglob("*.js")]:
            self.assertNotRegex(f.read_text(), r"https?://(?!127\.0\.0\.1|localhost)", f.name)

    @unittest.skipUnless(shutil.which("gjs"), "gjs not available")
    def test_js_syntax_with_gjs(self):
        prog = ("for (const f of ARGV) { try { await import('file://' + f); } catch (e) {"
                " if (e.name === 'SyntaxError') { print('SYNTAX ' + f + ': ' + e.message); } } }")
        td = temp_dir()
        d = td.__enter__()
        self.addCleanup(td.__exit__, None, None, None)
        chk = d / "chk.js"
        chk.write_text(prog)
        files = [str(f) for f in sorted(WEB.rglob("*.js"))]
        out = subprocess.run(["gjs", "-m", str(chk), *files], capture_output=True, text=True, timeout=60)
        self.assertNotIn("SYNTAX", out.stdout + out.stderr, out.stdout + out.stderr)


if __name__ == "__main__":
    unittest.main()
