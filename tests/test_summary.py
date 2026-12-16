import json, pathlib, tempfile, unittest, sys
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
from tracker.summary.service import tidy, build_digest


class SummaryTests(unittest.TestCase):
    def test_tidy_strips_word_count_and_trims(self):
        self.assertEqual(tidy('"Did a thing." (5 words)'), "Did a thing.")
        out = tidy("word " * 100)
        self.assertLessEqual(len(out), 192)
        self.assertTrue(out.endswith("…"))

    def test_digest_skips_tool_results_and_needs_content(self):
        with tempfile.TemporaryDirectory() as d:
            p = pathlib.Path(d) / "s.jsonl"
            recs = [{"type": "user", "message": {"content": "build me a thing"}},
                    {"type": "assistant", "message": {"content": [{"type": "text", "text": "ok, doing it"}]}},
                    {"type": "user", "message": {"content": [{"type": "tool_result", "content": "noise"}]}}]
            p.write_text("\n".join(json.dumps(r) for r in recs))
            dg = build_digest(p)
            self.assertIn("build me a thing", dg)
            self.assertNotIn("noise", dg)
            p.write_text("")
            self.assertIsNone(build_digest(p))


if __name__ == "__main__":
    unittest.main()
