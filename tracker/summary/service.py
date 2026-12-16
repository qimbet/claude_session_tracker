"""Per-session "arc" summaries written by a Haiku subprocess (`claude -p --model haiku`).

Privacy: a digest of the session transcript (truncated prompts + assistant text) is sent to
Anthropic through the user's own `claude` CLI. Nothing is sent unless summaries are enabled.
The call uses --no-session-persistence, no tools and no user settings/hooks.
"""
from __future__ import annotations

import json
import logging
import os
import pathlib
import re
import shutil
import subprocess
import threading
import time

log = logging.getLogger("tracker.summary")

HEAD_BYTES = 120_000
TAIL_BYTES = 1_500_000
MAX_DIGEST = 7000
IDLE_REBUILD_MS = 15 * 60 * 1000       # rebuild an existing summary only after 15 min without interaction
RETRY_MS = 2 * 60 * 1000               # after a failed model call
TICK_S = 20.0
CLOSED_LOOKBACK_MS = 7 * 86400000
_SKIP = ("<command-", "<local-command", "<system-reminder>", "[session-tracker]")

PROMPT = ("Below is a digest of a Claude Code session between a user and an AI coding assistant. "
          "Write one sentence, or at most one and a half (HARD LIMIT: 22 words and under 150 characters; do not state a word count), describing the arc of the session: "
          "what is being worked on and where it has got to. The reader already sees the session's title and its group "
          "on screen, so never repeat or restate them or anything they imply (project, product or topic names). "
          "Use a terse, active, noun-led headline tone, e.g. 'Building out UI fixes and rearrangements.' "
          "or 'Debugging flaky nightly CI, now fixed.' Avoid phrasing like 'work has grown from'. "
          "No preamble, no quotes, no markdown, no names of tools.\n\n")


def _text(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(b.get("text", "") for b in content
                         if isinstance(b, dict) and b.get("type") == "text" and isinstance(b.get("text"), str))
    return ""


def _messages(raw: bytes, drop_first_partial: bool):
    lines = raw.split(b"\n")
    if drop_first_partial and lines:
        lines = lines[1:]
    for ln in lines:
        try:
            r = json.loads(ln)
        except ValueError:
            continue
        if not isinstance(r, dict) or r.get("isSidechain") or r.get("type") not in ("user", "assistant"):
            continue
        msg = r.get("message") or {}
        t = _text(msg.get("content")).strip()
        if not t or (r["type"] == "user" and t.startswith(_SKIP)):
            continue
        yield r["type"], t


def build_digest(path: pathlib.Path) -> str | None:
    """Compact digest: the opening requests plus the most recent exchanges. None if too thin."""
    try:
        size = path.stat().st_size
        with open(path, "rb") as f:
            head = f.read(min(size, HEAD_BYTES))
            tail = b""
            if size > HEAD_BYTES:
                f.seek(max(HEAD_BYTES, size - TAIL_BYTES))
                tail = f.read()
    except OSError:
        return None
    first = [t for k, t in _messages(head, False) if k == "user"][:2]
    recent = list(_messages(tail if tail else head, bool(tail)))[-14:]
    if not first or not recent:
        return None
    out = ["OPENING REQUESTS:"] + [f"- {t[:450]}" for t in first] + ["", "MOST RECENT TURNS:"]
    for kind, t in recent:
        out.append(f"{'USER' if kind == 'user' else 'ASSISTANT'}: {t[:320]}")
    return "\n".join(out)[:MAX_DIGEST]


def tidy(raw: str, limit: int = 190) -> str | None:
    """Normalise model output to fit ~two tile lines: drop '(24 words)' asides, trim at a sentence/word boundary."""
    text = " ".join(raw.split()).strip().strip('"')
    text = re.sub(r"\s*\(\s*\d+\s*words?\s*\)\.?\s*$", "", text, flags=re.I).strip().strip('"').strip()
    if len(text) > limit:
        cut = text[:limit]
        end = max(cut.rfind(". "), cut.rfind("; "))
        text = cut[:end + 1] if end > 80 else cut.rsplit(" ", 1)[0].rstrip(",;:") + "…"
    return text or None


def run_haiku(digest: str, claude_bin: str, cwd: pathlib.Path, timeout: float = 90.0) -> str | None:
    argv = [claude_bin, "-p", "--model", "haiku", "--no-session-persistence", "--tools", "",
            "--disable-slash-commands", "--setting-sources", "", "--output-format", "text"]
    env = dict(os.environ, TRACKER_SUMMARIZER="1")
    try:
        cwd.mkdir(parents=True, exist_ok=True)
        p = subprocess.run(argv, input=PROMPT + digest, capture_output=True, text=True,
                           timeout=timeout, cwd=str(cwd), env=env)
    except (OSError, subprocess.TimeoutExpired) as e:
        log.warning("summarizer call failed: %s", e)
        return None
    if p.returncode != 0:
        log.warning("summarizer exited %s: %s", p.returncode, (p.stderr or "")[:200])
        return None
    return tidy(p.stdout or "")


class Summarizer:
    def __init__(self, repo, cfg, daemon, bus, runner=run_haiku, claude_bin=None, clock_ms=None):
        self.repo, self.cfg, self.daemon, self.bus = repo, cfg, daemon, bus
        self.runner = runner
        self.claude_bin = claude_bin or shutil.which("claude") or str(pathlib.Path.home() / ".local/bin/claude")
        self.clock_ms = clock_ms or (lambda: int(time.time() * 1000))
        self.cwd = pathlib.Path(cfg.db_path).parent / "summarizer-cwd"
        self._stop = threading.Event()
        self._retry_after: dict[str, int] = {}

    def enabled(self) -> bool:
        return self.repo.get_setting("arc_summaries", "1") != "0"

    def _candidates(self) -> list[dict]:
        now = self.clock_ms()
        rows = self.repo._conn.execute(
            "SELECT * FROM sessions WHERE user_created=1 AND transcript_path IS NOT NULL AND "
            "(closed_at IS NULL OR closed_at > ?) ORDER BY closed_at IS NOT NULL, last_activity_at DESC",
            (now - CLOSED_LOOKBACK_MS,)).fetchall()
        return [dict(r) for r in rows]

    def _due(self, s: dict, prev: dict | None) -> tuple[bool, int]:
        try:
            st = os.stat(s["transcript_path"])
        except OSError:
            return False, 0
        size, now = st.st_size, self.clock_ms()
        if self._retry_after.get(s["session_id"], 0) > now or s.get("status") == "working":
            return False, size
        if prev is None or not prev["text"]:
            return True, size                  # nothing to show yet: build the first summary
        if size <= prev["src_size"]:
            return False, size                 # nothing new since the last summary
        if s.get("closed_at"):
            return prev["updated_at"] < s["closed_at"], size
        # open session: keep the existing summary until the user has been away for 15 minutes
        return now - int(st.st_mtime * 1000) >= IDLE_REBUILD_MS, size

    def _context(self, s) -> str:
        """Session title and card title, so the summary can leave out what they already say."""
        card = ""
        try:
            for c in self.repo.board()["cards"]:
                if any(m["session_id"] == s["session_id"] for m in c["sessions"]):
                    card = c.get("title") or ""
        except Exception:  # noqa: BLE001
            pass
        name = s.get("user_name") or s.get("auto_name") or ""
        return f"GROUP (card) TITLE: {card or '(none)'}\nSESSION TITLE: {name or '(none)'}\n\n"

    def tick(self) -> bool:
        """Summarise at most one session. Returns True if one was written."""
        if not self.enabled():
            return False
        for s in self._candidates():
            prev = self.repo.get_summary(s["session_id"])
            due, size = self._due(s, prev)
            if not due:
                continue
            digest = build_digest(pathlib.Path(s["transcript_path"]))
            if digest is None:
                self.repo.set_summary(s["session_id"], prev["text"] if prev else "", size, self.clock_ms())
                continue
            text = self.runner(self._context(s) + "DIGEST:\n" + digest, self.claude_bin, self.cwd)
            if not text:
                self._retry_after[s["session_id"]] = self.clock_ms() + RETRY_MS
                return False
            self.repo.set_summary(s["session_id"], text, size, self.clock_ms())
            try:
                self.daemon._publish_session(s["session_id"], force=True)
            except Exception:  # noqa: BLE001
                log.exception("publish after summary failed")
            return True
        return False

    def run_loop(self) -> None:
        while not self._stop.is_set():
            try:
                self.tick()
            except Exception:  # noqa: BLE001
                log.exception("summarizer tick failed")
            self._stop.wait(TICK_S)

    def stop(self) -> None:
        self._stop.set()
