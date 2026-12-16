import json
import os
import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

from tracker.config import Config, PathsCfg, ROOT, load_config
import helpers


class ConfigTests(unittest.TestCase):
    def write(self, d, text):
        p = d / "c.toml"
        p.write_text(text)
        return str(p)

    def test_root(self):
        self.assertTrue((ROOT / "PLAN.md").exists())

    def test_missing_file_defaults(self):
        with helpers.temp_dir() as d:
            c = load_config(str(d / "nope.toml"))
        self.assertEqual(c, Config())
        self.assertEqual(c.server.port, 47821)
        self.assertEqual(c.context.snapshot_prompt_pcts, (30, 60, 90))

    def test_shipped_toml_equals_defaults(self):
        self.assertEqual(load_config(), Config())

    def test_partial_override(self):
        with helpers.temp_dir() as d:
            c = load_config(self.write(d, "[server]\nport = 1234\n[context.windows]\n\"m[1m]\" = 1000000\n"))
        self.assertEqual(c.server.port, 1234)
        self.assertEqual(c.server.host, "127.0.0.1")
        self.assertEqual(c.context.windows, {"m[1m]": 1000000})
        self.assertEqual(c.status.stall_minutes, 6)

    def test_paths_resolved(self):
        c = Config()
        self.assertEqual(c.claude_home_path, pathlib.Path.home() / ".claude")
        self.assertEqual(c.db_path, ROOT / "data" / "tracker.db")
        self.assertEqual(c.prompt_flag_path, ROOT / "config" / "snapshot-prompts.enabled")

    def test_invalid_type(self):
        with helpers.temp_dir() as d:
            for text in ('[server]\nport = "x"\n', '[server]\nport = 1.5\n',
                         '[scan]\nregistry_interval_s = "1"\n',
                         '[context]\nsnapshot_prompt_pcts = "a"\n',
                         '[server]\nbogus = 1\n', '[nosuch]\na = 1\n',
                         '[context.windows]\nm = "big"\n', 'not toml ['):
                with self.assertRaises(ValueError, msg=text):
                    load_config(self.write(d, text))

    def test_window_for(self):
        c = Config()
        self.assertEqual(c.window_for("claude-sonnet-5-5"), 200000)
        self.assertEqual(c.window_for("x[1m]"), 1000000)
        self.assertEqual(c.window_for(None), 200000)


class HelperTests(unittest.TestCase):
    def test_fixtures_valid(self):
        home = helpers.CLAUDE_HOME_FIXTURE
        for f in (home / "sessions").glob("*.json"):
            json.loads(f.read_text())
        self.assertEqual(len(list((home / "sessions").glob("*.json"))), 3)
        self.assertEqual(len(list((home / "projects/-tmp-demo").glob("*.jsonl"))), 3)

    def test_clock_db_gdbus_server(self):
        c = helpers.FakeClock(1000)
        c.advance(seconds=2)
        self.assertEqual(c.now_ms(), 3000)
        with helpers.temp_dir() as d:
            path, conn = helpers.make_temp_db(d)
            conn.close()
            self.assertTrue(path.exists())
        g = helpers.FakeGdbus()
        self.assertEqual(g(["gdbus", "call"])[0], 0)
        self.assertEqual(g.calls, [["gdbus", "call"]])
        with helpers.ephemeral_server() as (h, p):
            self.assertEqual(h, "127.0.0.1")
            self.assertGreater(p, 0)


if __name__ == "__main__":
    unittest.main()


class ThemePathTests(unittest.TestCase):
    def test_falls_back_to_bundled_theme(self):
        cfg = Config(paths=PathsCfg(theme="/nonexistent/theme"))
        self.assertTrue((cfg.theme_path / "palette.json").is_file())
