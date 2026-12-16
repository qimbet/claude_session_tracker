#!/usr/bin/env python3
"""Idempotently add/replace/remove the session-tracker block in CLAUDE.md (M13).

Claude home = $TRACKER_CLAUDE_HOME or ~/.claude. Backup: CLAUDE.md.bak-claude-YYYYMMDD (never overwritten).
"""
import argparse
import datetime
import difflib
import os
import pathlib
import re
import shutil
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
BLOCK_FILE = ROOT / "claude-md" / "snapshot-block.md"
BEGIN = "<!-- session-tracker:snapshot-prompts BEGIN"
END = "<!-- session-tracker:snapshot-prompts END -->"
_RE = re.compile(r"\n?" + re.escape(BEGIN) + r".*?" + re.escape(END) + r"\n?", re.S)


def claude_home():
    return pathlib.Path(os.environ.get("TRACKER_CLAUDE_HOME") or pathlib.Path.home() / ".claude")


def read_block():
    return BLOCK_FILE.read_text().rstrip("\n")


def apply_block(text, block):
    """Pure: return text with block appended, or the existing block replaced."""
    block = block.rstrip("\n")
    if BEGIN in text and END in text:
        m = re.search(re.escape(BEGIN) + r".*?" + re.escape(END), text, re.S)
        return text[:m.start()] + block + text[m.end():]
    if not text:
        return block + "\n"
    sep = "" if text.endswith("\n") else "\n"
    return text + sep + "\n" + block + "\n"


def remove_block(text):
    """Pure: delete only the marker-delimited block (and the blank-line separator we added)."""
    m = re.search(r"\n?" + re.escape(BEGIN) + r".*?" + re.escape(END) + r"\n?", text, re.S)
    if not m:
        return text
    before, after = text[:m.start()], text[m.end():]
    if m.group(0).startswith("\n") and before and not before.endswith("\n"):
        before += "\n"
    # apply_block added "\n" + block + "\n" after text ending in "\n": drop that one "\n"
    return before + after


def backup(path, today=None):
    today = today or datetime.date.today().strftime("%Y%m%d")
    bak = path.with_name(path.name + ".bak-claude-" + today)
    if not bak.exists():
        shutil.copy2(path, bak)
    return bak


def run(path, uninstall=False, dry_run=False, block=None, today=None):
    path = pathlib.Path(path)
    old = path.read_text() if path.exists() else ""
    new = remove_block(old) if uninstall else apply_block(old, block or read_block())
    diff = "".join(difflib.unified_diff(old.splitlines(True), new.splitlines(True), "before", "after"))
    if new == old or dry_run:
        return diff, False
    if path.exists():
        backup(path, today)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(new)
    return diff, True


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--uninstall", "--remove", dest="uninstall", action="store_true")
    ap.add_argument("--path", help="CLAUDE.md path (default: <claude home>/CLAUDE.md)")
    a = ap.parse_args(argv)
    path = pathlib.Path(a.path) if a.path else claude_home() / "CLAUDE.md"
    diff, changed = run(path, a.uninstall, a.dry_run)
    if a.dry_run:
        print(diff or "(no changes)")
    else:
        print(f"{path}: {'updated' if changed else 'no change'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
