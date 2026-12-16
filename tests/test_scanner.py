import json
import os
import pathlib
import unittest
from unittest import mock

from helpers import CLAUDE_HOME_FIXTURE, temp_dir, copy_claude_home  # noqa: E402
from tracker.scanner import proc, registry, transcript
from tracker.scanner.transcript import TranscriptState, update_state


def line(**kw):
    return json.dumps(kw) + "\n"


def asst(ts, tokens=(1, 2, 3, 4), model="claude-sonnet-5-5", stop="end_turn", content=None, side=False):
    return line(type="assistant", timestamp=ts, isSidechain=side, message={
        "model": model, "stop_reason": stop, "content": content or [],
        "usage": dict(zip(("input_tokens", "cache_creation_input_tokens",
                           "cache_read_input_tokens", "output_tokens"), tokens))})


def user(ts, content, **kw):
    return line(type="user", timestamp=ts, isSidechain=False, cwd="/w", message={"content": content}, **kw)


class ProcTests(unittest.TestCase):
    def test_self_alive_and_reuse_guard(self):
        pid = os.getpid()
        start = proc._stat_fields(pid)[1][19]
        self.assertTrue(proc.pid_alive(pid, start))
        self.assertTrue(proc.pid_alive(pid, None))
        self.assertFalse(proc.pid_alive(pid, "1"))
        self.assertFalse(proc.pid_alive(2 ** 22 + 12345, "1"))

    def test_parent_chain(self):
        ch = proc.parent_chain(os.getpid())
        self.assertEqual(ch[0][0], os.getpid())
        self.assertLessEqual(len(ch), 8)
        self.assertEqual(len(proc.parent_chain(os.getpid(), max_depth=1)), 1)
        self.assertEqual(proc.parent_chain(2 ** 22 + 12345), [])

    def test_comm_with_parens_and_spaces(self):
        with temp_dir() as d:
            (d / "7").mkdir()
            (d / "7" / "stat").write_text("7 (a) b (c)) S 1 " + " ".join(["0"] * 17) + " 999 0\n")
            with mock.patch.object(proc, "PROC", d):
                self.assertEqual(proc._stat_fields(7)[0], "a) b (c)")
                self.assertTrue(proc.pid_alive(7, "999"))
                self.assertEqual(proc.parent_chain(7), [(7, "a) b (c)")])


class RegistryTests(unittest.TestCase):
    def test_fixture(self):
        es = registry.read_registry(CLAUDE_HOME_FIXTURE / "sessions")
        self.assertEqual([e.pid for e in es], [900001, 900002, 900003])
        e = es[1]
        self.assertEqual((e.status, e.proc_start, e.name, e.kind, e.cwd), ("busy", "123456790", "demo-02", "interactive", "/tmp/demo"))
        self.assertEqual(e.status_updated_at, 1795200700000)

    def test_skips_key_and_bad_files_without_opening_keys(self):
        with temp_dir() as d:
            s = copy_claude_home(d) / "sessions"
            (s / "900001.abc.key").write_text("SECRET")
            (s / "bad.json").write_text("{partial")
            (s / "list.json").write_text("[1]")
            opened = []
            real = open

            def spy(f, *a, **k):
                opened.append(str(f))
                return real(f, *a, **k)
            with mock.patch("builtins.open", spy):
                es = registry.read_registry(s)
            self.assertEqual(len(es), 3)
            self.assertFalse([o for o in opened if o.endswith(".key")])

    def test_missing_dir(self):
        self.assertEqual(registry.read_registry(pathlib.Path("/nonexistent-xyz")), [])


class TranscriptTests(unittest.TestCase):
    def test_fixtures(self):
        h = CLAUDE_HOME_FIXTURE
        p1 = transcript.find_transcript(h, "11111111-aaaa-4aaa-8aaa-000000000001")
        self.assertIsNotNone(p1)
        s = update_state(p1, TranscriptState())
        self.assertEqual((s.ai_title, s.custom_title), ("Add hello function", "Hello task"))
        self.assertEqual(s.first_prompt, "Please add a hello function.")
        self.assertEqual(s.last_prompt, "Please add a hello function.")
        self.assertEqual(s.last_assistant_usage_tokens, 100 + 2000 + 8000 + 50)
        self.assertEqual(s.model, "claude-sonnet-5-5")
        self.assertEqual((s.current_cwd, s.git_branch, s.user_prompt_count), ("/tmp/demo", "main", 1))
        self.assertIsNotNone(s.last_turn_end_at)
        self.assertEqual(s.offset, p1.stat().st_size)
        s2 = update_state(p1, s)
        self.assertEqual(s2, s)

        p2 = transcript.find_transcript(h, "22222222-bbbb-4bbb-8bbb-000000000002")
        s = update_state(p2, TranscriptState())
        self.assertEqual(list(s.open_tool_uses), ["toolu_01"])
        self.assertEqual(s.open_tool_uses["toolu_01"][0], "Bash")
        self.assertEqual(s.last_stop_reason, "tool_use")

        p3 = transcript.find_transcript(h, "33333333-cccc-4ccc-8ccc-000000000003")
        s = update_state(p3, TranscriptState())
        self.assertIn("Usage limit reached", s.rate_limit_text)
        self.assertIsNotNone(s.rate_limit_at)
        self.assertEqual(s.max_context_tokens, 300015)

    def test_find_missing(self):
        self.assertIsNone(transcript.find_transcript(CLAUDE_HOME_FIXTURE, "nope"))
        self.assertIsNone(transcript.find_transcript(CLAUDE_HOME_FIXTURE, "../x"))

    def test_synthetic_sidechain_titles_prompts(self):
        with temp_dir() as d:
            p = d / "t.jsonl"
            p.write_text(
                line(type="ai-title", aiTitle="A") + line(type="custom-title", customTitle="C")
                + line(type="ai-title", aiTitle="A2")
                + user("2026-11-20T10:00:00Z", "<system-reminder>x") + user("2026-11-20T10:00:01Z", "real one", isMeta=True)
                + user("2026-11-20T10:00:02Z", "first real", gitBranch="dev")
                + user("2026-11-20T10:00:03Z", "x", isCompactSummary=True)
                + asst("2026-11-20T10:00:04Z", (10, 0, 0, 5))
                + asst("2026-11-20T10:00:05Z", (999, 0, 0, 9), model="<synthetic>")
                + asst("2026-11-20T10:00:06Z", (999999, 0, 0, 9), side=True))
            s = update_state(p, TranscriptState())
            self.assertEqual((s.ai_title, s.custom_title), ("A2", "C"))
            self.assertEqual((s.first_prompt, s.user_prompt_count, s.git_branch), ("first real", 1, "dev"))
            self.assertEqual((s.last_assistant_usage_tokens, s.max_context_tokens, s.model), (15, 15, "claude-sonnet-5-5"))

    def test_compact_and_rate_limit_cleared(self):
        with temp_dir() as d:
            p = d / "t.jsonl"
            p.write_text(asst("2026-11-20T10:00:00Z", (100, 0, 0, 0))
                         + line(type="system", subtype="compact_boundary", timestamp="2026-11-20T10:01:00Z",
                                compactMetadata={"preTokens": 150000, "trigger": "auto"})
                         + line(type="system", subtype="informational", timestamp="2026-11-20T10:02:00Z",
                                content="Usage limit reached · continuing automatically at 3:10am")
                         + line(type="system", subtype="away_summary", timestamp="2026-11-20T10:02:30Z", content="recap"))
            s = update_state(p, TranscriptState())
            self.assertTrue(s.compacted_after_last_usage)
            self.assertEqual(s.compact_pre_tokens, 150000)
            self.assertIsNotNone(s.rate_limit_text)
            self.assertEqual(s.away_summaries[0][1], "recap")
            with open(p, "a") as f:
                f.write(asst("2026-11-20T10:03:00Z", (50, 0, 0, 0)))
            s = update_state(p, s)
            self.assertFalse(s.compacted_after_last_usage)
            self.assertIsNone(s.rate_limit_text)
            self.assertEqual(s.last_assistant_usage_tokens, 50)

    def test_tool_open_close_and_turn_end(self):
        with temp_dir() as d:
            p = d / "t.jsonl"
            tu = lambda i: {"type": "tool_use", "id": i, "name": "Read"}
            p.write_text(asst("2026-11-20T10:00:00Z", stop="tool_use", content=[tu("a"), tu("b")])
                         + user("2026-11-20T10:00:01Z", [{"type": "tool_result", "tool_use_id": "a"}]))
            s = update_state(p, TranscriptState())
            self.assertEqual(list(s.open_tool_uses), ["b"])
            self.assertEqual(s.user_prompt_count, 0)
            with open(p, "a") as f:
                f.write(line(type="system", subtype="turn_duration", timestamp="2026-11-20T10:00:09Z"))
            s = update_state(p, s)
            self.assertEqual(s.open_tool_uses, {})

    def test_partial_line_then_complete(self):
        with temp_dir() as d:
            p = d / "t.jsonl"
            full = user("2026-11-20T10:00:00Z", "hello")
            p.write_text(full[:20])
            s = update_state(p, TranscriptState())
            self.assertEqual((s.offset, s.user_prompt_count), (0, 0))
            p.write_text(full)
            s = update_state(p, s)
            self.assertEqual((s.offset, s.user_prompt_count), (len(full), 1))

    def test_truncation_reparse(self):
        with temp_dir() as d:
            p = d / "t.jsonl"
            p.write_text(user("2026-11-20T10:00:00Z", "one") + user("2026-11-20T10:00:01Z", "two") + user("2026-11-20T10:00:02Z", "three"))
            s = update_state(p, TranscriptState())
            self.assertEqual(s.user_prompt_count, 3)
            p.write_text(user("2026-11-20T10:00:00Z", "new"))
            s = update_state(p, s)
            self.assertEqual((s.user_prompt_count, s.first_prompt), (1, "new"))

    def test_incremental_equals_oneshot_10mb(self):
        with temp_dir() as d:
            p = d / "big.jsonl"
            recs = []
            for i in range(20000):
                ts = "2026-11-20T10:%02d:%02dZ" % (i // 60 % 60, i % 60)
                if i % 3 == 0:
                    recs.append(user(ts, "prompt %d " % i + "x" * 400))
                elif i % 3 == 1:
                    recs.append(asst(ts, (i, 1, 2, 3), stop="tool_use",
                                     content=[{"type": "tool_use", "id": "t%d" % i, "name": "Bash"}]))
                else:
                    recs.append(user(ts, [{"type": "tool_result", "tool_use_id": "t%d" % (i - 1)}]))
            blob = "".join(recs).encode()
            self.assertGreater(len(blob), 5_000_000)
            p.write_bytes(b"")
            inc = TranscriptState()
            step = 777_777  # arbitrary chunk boundaries, mid-line
            for i in range(0, len(blob), step):
                with open(p, "ab") as f:
                    f.write(blob[i:i + step])
                inc = update_state(p, inc)
            one = update_state(p, TranscriptState())
            self.assertEqual(inc, one)
            self.assertEqual(one.offset, len(blob))

    def test_state_json_roundtrip(self):
        s = TranscriptState(offset=5, open_tool_uses={"a": ("Bash", 1)}, away_summaries=[(1, "x")])
        self.assertEqual(TranscriptState.from_json(s.to_json()), s)

    def test_project_key(self):
        with temp_dir() as d:
            wp = d / "ws" / "projects"
            (wp / "foo" / "sub").mkdir(parents=True)
            self.assertEqual(transcript.derive_project_key(str(wp / "foo" / "sub"), wp), "foo")
            (d / "repo" / ".git").mkdir(parents=True)
            (d / "repo" / "a").mkdir()
            self.assertEqual(transcript.derive_project_key(str(d / "repo" / "a"), wp), "repo")
            (d / "plain").mkdir()
            self.assertEqual(transcript.derive_project_key(str(d / "plain"), wp), str(d / "plain"))


if __name__ == "__main__":
    unittest.main()
