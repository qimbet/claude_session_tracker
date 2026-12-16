import pathlib, tempfile, unittest
from tracker import globalctx as g


class T(unittest.TestCase):
    def test_roundtrip_keeps_rest(self):
        with tempfile.TemporaryDirectory() as d:
            p = pathlib.Path(d) / "CLAUDE.md"
            p.write_text("# Mine\nkeep me\n")
            g.save([{"name": "Language", "text": "Plain words.\nShort."}], p)
            g.save([{"name": "Language", "text": "Plain."}, {"name": "Style", "text": "x"}], p)
            self.assertEqual(g.load(p), [{"name": "Language", "text": "Plain."}, {"name": "Style", "text": "x"}])
            t = p.read_text()
            self.assertTrue(t.startswith("# Mine\nkeep me\n"))
            self.assertEqual(t.count(g.BEGIN), 1)
            self.assertTrue((pathlib.Path(d) / ("CLAUDE.md.bak-claude-" + __import__("datetime").date.today().strftime("%Y%m%d"))).exists())

    def test_rejects_markers(self):
        with self.assertRaises(ValueError):
            g.validate([{"name": "a", "text": "<!-- x -->"}])
        with self.assertRaises(ValueError):
            g.validate([{"name": "", "text": "x"}])


if __name__ == "__main__":
    unittest.main()
