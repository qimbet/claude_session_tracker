"""Global context: grouped instructions kept in a marked block of ~/.claude/CLAUDE.md.

Everything outside the block is never touched. Groups are `### Name` headings, each
followed by free text (one instruction per line).
"""
from __future__ import annotations

import datetime
import os
import pathlib
import re

BEGIN = "<!-- session-tracker:global-context BEGIN (managed by the Session Tracker 'Global context' window; edit there) -->"
END = "<!-- session-tracker:global-context END -->"
DEFAULT_PATH = pathlib.Path.home() / ".claude" / "CLAUDE.md"
_BLOCK = re.compile(re.escape(BEGIN) + r"\n(.*?)" + re.escape(END), re.S)


def parse(block: str) -> list[dict]:
    groups, cur = [], None
    for ln in block.splitlines():
        if ln.startswith("### "):
            cur = {"name": ln[4:].strip(), "text": []}
            groups.append(cur)
        elif cur is not None:
            cur["text"].append(ln)
    return [{"name": g["name"], "text": "\n".join(g["text"]).strip("\n")} for g in groups]


def render(groups: list[dict]) -> str:
    parts = [f"### {g['name'].strip()}\n{g['text'].strip()}\n" for g in groups]
    return BEGIN + "\n" + "\n".join(parts) + END


def load(path=DEFAULT_PATH) -> list[dict]:
    try:
        text = pathlib.Path(path).read_text()
    except FileNotFoundError:
        return []
    m = _BLOCK.search(text)
    return parse(m.group(1)) if m else []


def validate(groups) -> list[dict]:
    if not isinstance(groups, list) or len(groups) > 50:
        raise ValueError("groups must be a list (max 50)")
    out = []
    for g in groups:
        if not isinstance(g, dict) or not isinstance(g.get("name"), str) or not isinstance(g.get("text"), str):
            raise ValueError("each group needs a name and text")
        name = " ".join(g["name"].split())
        if not name:
            raise ValueError("group names cannot be empty")
        text = g["text"].replace("\r\n", "\n")
        if "<!--" in text or "<!--" in name or len(text) > 20000:
            raise ValueError("text may not contain HTML comments and must be under 20000 characters")
        if any(ln.startswith("### ") for ln in text.splitlines()):
            raise ValueError("lines may not start with '### '")
        out.append({"name": name, "text": text.strip("\n")})
    return out


def save(groups, path=DEFAULT_PATH) -> list[dict]:
    groups = validate(groups)
    path = pathlib.Path(path)
    try:
        old = path.read_text()
    except FileNotFoundError:
        old = ""
    if old:
        bak = path.with_name(path.name + ".bak-claude-" + datetime.date.today().strftime("%Y%m%d"))
        if not bak.exists():
            bak.write_text(old)
    block = render(groups)
    if _BLOCK.search(old):
        new = _BLOCK.sub(lambda _m: block, old, count=1)
    else:
        new = old.rstrip("\n") + ("\n\n" if old else "") + block + "\n"
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(new)
    os.replace(tmp, path)
    return groups
