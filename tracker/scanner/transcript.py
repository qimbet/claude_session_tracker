"""Incremental transcript parser (M3). Pure reader; no DB."""
from __future__ import annotations

import dataclasses
import glob
import json
import os
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

_SKIP_PREFIXES = ("<command-", "<local-command", "<system-reminder>")
_FIRST_PROMPT_MAX = 200


@dataclass
class TranscriptState:
    offset: int = 0
    ai_title: str | None = None
    custom_title: str | None = None
    first_prompt: str | None = None
    last_prompt: str | None = None
    model: str | None = None
    last_assistant_usage_tokens: int | None = None
    max_context_tokens: int = 0
    last_record_at: int | None = None
    last_turn_end_at: int | None = None
    open_tool_uses: dict[str, tuple[str, int]] = field(default_factory=dict)
    last_stop_reason: str | None = None
    compacted_after_last_usage: bool = False
    compact_pre_tokens: int | None = None
    rate_limit_text: str | None = None
    rate_limit_at: int | None = None
    current_cwd: str | None = None
    git_branch: str | None = None
    user_prompt_count: int = 0
    entrypoint: str | None = None
    away_summaries: list[tuple[int, str]] = field(default_factory=list)

    def to_json(self) -> str:
        return json.dumps(dataclasses.asdict(self))

    @classmethod
    def from_json(cls, s: str) -> "TranscriptState":
        d = json.loads(s)
        d["open_tool_uses"] = {k: (v[0], v[1]) for k, v in d.get("open_tool_uses", {}).items()}
        d["away_summaries"] = [(a, b) for a, b in d.get("away_summaries", [])]
        names = {f.name for f in dataclasses.fields(cls)}
        return cls(**{k: v for k, v in d.items() if k in names})


INTERACTIVE_ENTRYPOINTS = (None, "cli")


def is_interactive(st: "TranscriptState") -> bool:
    """D5: False for `claude -p` / SDK / CI transcripts (entrypoint e.g. sdk-cli, sdk-py)."""
    return st.entrypoint in INTERACTIVE_ENTRYPOINTS


def find_transcript(claude_home: Path, session_id: str) -> Path | None:
    if not session_id or any(c in session_id for c in "/*?[]\\"):
        return None
    hits = sorted(glob.glob(os.path.join(glob.escape(str(claude_home)), "projects", "*",
                                         session_id + ".jsonl")))
    return Path(hits[0]) if hits else None


def _ts_ms(ts) -> int | None:
    if not isinstance(ts, str):
        return None
    try:
        return int(datetime.fromisoformat(ts.replace("Z", "+00:00")).timestamp() * 1000)
    except ValueError:
        return None


def _prompt_text(content) -> str | None:
    """Text of a real user prompt, or None if content is only tool results / empty."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = [b.get("text", "") for b in content
                 if isinstance(b, dict) and b.get("type") == "text" and isinstance(b.get("text"), str)]
        return "\n".join(parts) if parts else None
    return None


def _apply(st: TranscriptState, rec: dict) -> None:
    t = rec.get("type")
    ts = _ts_ms(rec.get("timestamp"))
    if ts is not None and (st.last_record_at is None or ts > st.last_record_at):
        st.last_record_at = ts
    side = bool(rec.get("isSidechain"))
    ep = rec.get("entrypoint")
    if st.entrypoint is None and isinstance(ep, str) and ep and t in ("user", "assistant"):
        st.entrypoint = ep

    if t == "ai-title":
        if rec.get("aiTitle"):
            st.ai_title = rec["aiTitle"]
    elif t == "custom-title":
        if rec.get("customTitle"):
            st.custom_title = rec["customTitle"]
    elif t == "last-prompt":
        if rec.get("lastPrompt"):
            st.last_prompt = rec["lastPrompt"]
    elif t == "attachment":
        a = rec.get("attachment")
        if isinstance(a, dict) and a.get("type") == "model":
            mid = (a.get("identity") or {}).get("modelId")
            if mid and mid != "<synthetic>":
                st.model = mid
    elif t == "system":
        sub = rec.get("subtype")
        if sub == "turn_duration":
            if ts is not None:
                st.last_turn_end_at = ts
            st.open_tool_uses.clear()
        elif sub == "compact_boundary":
            st.compacted_after_last_usage = True
            pre = (rec.get("compactMetadata") or {}).get("preTokens")
            st.compact_pre_tokens = pre if isinstance(pre, int) else None
        elif sub == "away_summary":
            c = rec.get("content")
            if isinstance(c, str) and c:
                st.away_summaries = (st.away_summaries + [(ts or 0, c)])[-5:]
        elif sub == "informational":
            c = rec.get("content")
            if isinstance(c, str) and "Usage limit reached" in c:
                st.rate_limit_text, st.rate_limit_at = c, ts
    elif t == "user" and not side:
        if rec.get("cwd"):
            st.current_cwd = rec["cwd"]
        if rec.get("gitBranch"):
            st.git_branch = rec["gitBranch"]
        msg = rec.get("message") or {}
        content = msg.get("content") if isinstance(msg, dict) else None
        if isinstance(content, list):
            for b in content:
                if isinstance(b, dict) and b.get("type") == "tool_result":
                    st.open_tool_uses.pop(b.get("tool_use_id"), None)
        if rec.get("isCompactSummary") or rec.get("isMeta"):
            return
        text = _prompt_text(content)
        if text is not None:
            s = text.strip()
            if s and not s.startswith(_SKIP_PREFIXES):
                st.user_prompt_count += 1
                if st.first_prompt is None:
                    st.first_prompt = s[:_FIRST_PROMPT_MAX]
    elif t == "assistant" and not side:
        if rec.get("cwd"):
            st.current_cwd = rec["cwd"]
        if rec.get("gitBranch"):
            st.git_branch = rec["gitBranch"]
        msg = rec.get("message") or {}
        if not isinstance(msg, dict):
            return
        model = msg.get("model")
        if model == "<synthetic>":
            return
        if model:
            st.model = model
        st.last_stop_reason = msg.get("stop_reason")
        st.rate_limit_text = st.rate_limit_at = None
        content = msg.get("content")
        if isinstance(content, list):
            for b in content:
                if isinstance(b, dict) and b.get("type") == "tool_use" and b.get("id"):
                    st.open_tool_uses[b["id"]] = (b.get("name") or "?", ts or 0)
        u = msg.get("usage")
        if isinstance(u, dict):
            n = sum(u.get(k) or 0 for k in ("input_tokens", "cache_creation_input_tokens",
                                             "cache_read_input_tokens", "output_tokens"))
            st.last_assistant_usage_tokens = n
            st.max_context_tokens = max(st.max_context_tokens, n)
            st.compacted_after_last_usage = False


def update_state(path: Path, state: TranscriptState) -> TranscriptState:
    """Parse complete lines from state.offset to EOF; return a new advanced state."""
    path = Path(path)
    try:
        size = path.stat().st_size
    except OSError:
        return dataclasses.replace(state)
    if size < state.offset:
        state = TranscriptState()
    st = TranscriptState.from_json(state.to_json())  # deep copy
    if size == st.offset:
        return st
    with open(path, "rb") as f:
        f.seek(st.offset)
        data = f.read()
    pos = 0
    while pos < len(data):
        nl = data.find(b"\n", pos)
        end = len(data) if nl < 0 else nl
        line = data[pos:end]
        try:
            rec = json.loads(line) if line.strip() else None
        except ValueError:
            if nl < 0:
                break  # partial trailing line: retry later
            rec = None  # corrupt complete line: skip
        if isinstance(rec, dict):
            _apply(st, rec)
        pos = end + 1 if nl >= 0 else end
    st.offset += min(pos, len(data))
    return st


def derive_project_key(cwd: str, workspace_projects: Path) -> str:
    p = Path(cwd)
    wp = Path(workspace_projects)
    try:
        rel = p.relative_to(wp)
        if rel.parts:
            return rel.parts[0]
    except ValueError:
        pass
    for d in [p, *p.parents]:
        if (d / ".git").exists():
            return d.name
    return str(cwd)
