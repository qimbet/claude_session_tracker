#!/usr/bin/env python3
"""Idempotently merge/remove tracker-hook entries in settings.json (M13).

Claude home = $TRACKER_CLAUDE_HOME or ~/.claude. Backup: settings.json.bak-claude-YYYYMMDD.
"""
import argparse
import copy
import datetime
import difflib
import json
import os
import pathlib
import shutil
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
FRAGMENT = ROOT / "install" / "hooks.fragment.json"
MARK = "session-tracker/bin/tracker-hook"


def claude_home():
    return pathlib.Path(os.environ.get("TRACKER_CLAUDE_HOME") or pathlib.Path.home() / ".claude")


def _ours(group):
    return any(MARK in h.get("command", "") for h in group.get("hooks", []))


def merge_hooks(settings, fragment):
    """Pure: append our groups per event unless already present; keep everything else."""
    out = copy.deepcopy(settings)
    hooks = out.setdefault("hooks", {})
    for event, groups in fragment.get("hooks", {}).items():
        lst = hooks.setdefault(event, [])
        if not any(_ours(g) for g in lst):
            lst.extend(copy.deepcopy(groups))
    return out


def remove_hooks(settings):
    """Pure: drop only our hook groups; prune events/hooks keys that become empty because of us."""
    out = copy.deepcopy(settings)
    hooks = out.get("hooks")
    if not isinstance(hooks, dict):
        return out
    for event in list(hooks):
        kept = [g for g in hooks[event] if not _ours(g)]
        if len(kept) != len(hooks[event]):
            if kept:
                hooks[event] = kept
            else:
                del hooks[event]
    if not hooks:
        del out["hooks"]
    return out


def backup(path, today=None):
    today = today or datetime.date.today().strftime("%Y%m%d")
    bak = path.with_name(path.name + ".bak-claude-" + today)
    if not bak.exists():
        shutil.copy2(path, bak)
    return bak


def dumps(d):
    return json.dumps(d, indent=2, ensure_ascii=False) + "\n"


def run(path, uninstall=False, dry_run=False, fragment=None, today=None):
    path = pathlib.Path(path)
    old_text = path.read_text() if path.exists() else ""
    old = json.loads(old_text) if old_text.strip() else {}
    frag = fragment if fragment is not None else json.loads(FRAGMENT.read_text())
    new = remove_hooks(old) if uninstall else merge_hooks(old, frag)
    if new == old:
        return "", False
    new_text = dumps(new)
    diff = "".join(difflib.unified_diff(old_text.splitlines(True), new_text.splitlines(True), "before", "after"))
    if dry_run:
        return diff, False
    if path.exists():
        backup(path, today)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(new_text)
    return diff, True


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--uninstall", "--remove", dest="uninstall", action="store_true")
    ap.add_argument("--path", help="settings.json path (default: <claude home>/settings.json)")
    a = ap.parse_args(argv)
    path = pathlib.Path(a.path) if a.path else claude_home() / "settings.json"
    diff, changed = run(path, a.uninstall, a.dry_run)
    if a.dry_run:
        print(diff or "(no changes)")
    else:
        print(f"{path}: {'updated' if changed else 'no change'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
