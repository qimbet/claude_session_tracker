import unittest

from tracker.config import Config
from tracker.scanner.registry import RegistryEntry
from tracker.scanner.transcript import TranscriptState
from tracker.status.engine import compute_status, context_level, effective_window

M = 60_000
NOW = 10_000 * M
CFG = Config()


def reg(status, upd=None):
    return RegistryEntry(pid=1, session_id="s", cwd="/x", started_at=0, proc_start="1",
                         name="n", name_source=None, status=status, updated_at=upd,
                         status_updated_at=upd if upd is not None else NOW, kind="interactive",
                         version="1")


def run(r, ts=None, alive=True, seen=None, hint=None, now=NOW):
    return compute_status(r, alive, ts or TranscriptState(), now, CFG, seen, hint)


class StatusTests(unittest.TestCase):
    def test_closed(self):
        self.assertEqual(run(None)[0], "closed")
        self.assertEqual(run(reg("busy"), alive=False)[0], "closed")

    def test_rate_limited(self):
        ts = TranscriptState(rate_limit_at=NOW - M, rate_limit_text="Usage limit reached")
        self.assertEqual(run(reg("busy"), ts), ("rate_limited", "Usage limit reached"))

    def test_waiting(self):
        self.assertEqual(run(reg("waiting"))[0], "needs_input")

    def test_notification_hint(self):
        ts = TranscriptState(last_record_at=NOW - 5 * M)
        h = {"event": "Notification", "at": NOW - M}
        self.assertEqual(run(reg("idle", NOW - 5 * M), ts, hint=h)[0], "needs_input")
        h = {"event": "Notification", "at": NOW - 9 * M}
        self.assertEqual(run(reg("idle", NOW - 5 * M), ts, hint=h)[0], "idle")

    def test_busy_hint_and_stop_hint(self):
        ts = TranscriptState(last_record_at=NOW - 5 * M)
        r = reg("idle", NOW - 5 * M)
        self.assertEqual(run(r, ts, hint={"event": "UserPromptSubmit", "at": NOW - 1000})[0], "working")
        self.assertEqual(run(reg("busy", NOW - 5 * M), ts, hint={"event": "Stop", "at": NOW - M})[0],
                         "recently_completed")

    def test_working(self):
        ts = TranscriptState(last_record_at=NOW - M)
        self.assertEqual(run(reg("busy", NOW - M), ts)[0], "working")

    def test_stall_no_tools_boundary(self):
        r = reg("busy", NOW - 6 * M)
        ts = TranscriptState(last_record_at=NOW - 6 * M)
        self.assertEqual(run(r, ts)[0], "working")  # exactly at threshold
        r = reg("busy", NOW - 6 * M - 1)
        ts = TranscriptState(last_record_at=NOW - 6 * M - 1)
        self.assertEqual(run(r, ts)[0], "stalled")

    def test_tool_stall(self):
        r = reg("busy", NOW - M)
        ts = TranscriptState(last_record_at=NOW - M, open_tool_uses={"a": ("Bash", NOW - 30 * M)})
        self.assertEqual(run(r, ts)[0], "working")
        ts = TranscriptState(last_record_at=NOW - M, open_tool_uses={"a": ("Bash", NOW - 31 * M)})
        self.assertEqual(run(r, ts), ("stalled", "Bash running 31m"))

    def test_open_tool_suppresses_quiet_stall(self):
        r = reg("busy", NOW - 20 * M)
        ts = TranscriptState(last_record_at=NOW - 20 * M, open_tool_uses={"a": ("Bash", NOW - 20 * M)})
        self.assertEqual(run(r, ts)[0], "working")

    def test_idle_recent_and_seen(self):
        r = reg("idle")
        ts = TranscriptState(last_turn_end_at=NOW - 9 * M)
        self.assertEqual(run(r, ts)[0], "recently_completed")
        self.assertEqual(run(r, ts, seen=NOW - 8 * M)[0], "idle")
        self.assertEqual(run(r, ts, seen=NOW - 9 * M)[0], "idle")
        self.assertEqual(run(r, ts, seen=NOW - 10 * M)[0], "recently_completed")
        ts = TranscriptState(last_turn_end_at=NOW - 10 * M)  # boundary
        self.assertEqual(run(r, ts)[0], "idle")
        self.assertEqual(run(r, TranscriptState())[0], "idle")

    def test_fallback(self):
        r = reg("weird")
        self.assertEqual(run(r, TranscriptState(open_tool_uses={"a": ("Bash", NOW)}))[0], "working")
        ts = TranscriptState(last_stop_reason="tool_use", last_record_at=NOW - M)
        self.assertEqual(run(r, ts)[0], "working")
        ts = TranscriptState(last_stop_reason="tool_use", last_record_at=NOW - 3 * M)
        self.assertEqual(run(r, ts)[0], "unknown")
        ts = TranscriptState(last_turn_end_at=NOW - 20 * M)
        self.assertEqual(run(reg(None), ts)[0], "idle")


class ContextTests(unittest.TestCase):
    def band(self, pct):
        return context_level(pct * 1000, 100000, CFG)

    def test_bands(self):
        self.assertEqual(self.band(49)["band"], "ok")
        self.assertEqual(self.band(50)["band"], "notice")
        self.assertEqual(self.band(69)["band"], "notice")
        self.assertFalse(self.band(69)["advise_compact"])
        self.assertEqual(self.band(70)["band"], "advise")
        self.assertTrue(self.band(70)["advise_compact"])
        self.assertEqual(self.band(84)["band"], "advise")
        r = self.band(85)
        self.assertEqual(r["band"], "critical")
        self.assertTrue(r["advise_compact"])

    def test_unknown(self):
        self.assertEqual(context_level(None, 200000, CFG),
                         {"pct": None, "band": "unknown", "advise_compact": False})
        self.assertEqual(context_level(5, 0, CFG)["band"], "unknown")

    def test_window(self):
        self.assertEqual(effective_window("claude-sonnet-5-5", 100000, CFG), (200000, False))
        self.assertEqual(effective_window("claude-sonnet-5-5", 200000, CFG), (200000, False))
        self.assertEqual(effective_window("claude-sonnet-5-5", 319000, CFG), (1000000, True))
        self.assertEqual(effective_window("x[1m]", 0, CFG), (1000000, False))
        self.assertEqual(effective_window(None, 0, CFG), (200000, False))


if __name__ == "__main__":
    unittest.main()
