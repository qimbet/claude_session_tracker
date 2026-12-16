"""M5/M6 python side: client for the session-tracker-focus GNOME Shell extension via `gdbus`."""
from __future__ import annotations

import ast
import json
import os
import re
import subprocess
import time
from typing import Callable

IFACE = "org.gnome.Shell.Extensions.SessionTrackerFocus"
TERMINAL_CLASSES = ("ptyxis", "kitty", "foot", "gnome-terminal", "alacritty", "wezterm", "konsole")
STRIP_GLYPHS = "✳⠂⠐·✻✶✢●* \t"
_BRAILLE = re.compile("[⠀-⣿]")
AVAIL_TTL_S = 30.0


def default_runner(argv, *args, **kwargs):
    try:
        p = subprocess.run(argv, capture_output=True, text=True, timeout=2)
    except (OSError, subprocess.TimeoutExpired) as e:
        return 127, "", str(e)
    return p.returncode, p.stdout, p.stderr


def normalize_title(t: str) -> str:
    t = _BRAILLE.sub("", t or "")
    return t.lstrip(STRIP_GLYPHS).strip().lower()


def _gv_str(s: str) -> str:
    return "'" + s.replace("\\", "\\\\").replace("'", "\\'") + "'"


def parse_gdbus(out: str):
    """Parse gdbus text output like "('json',)", "(true,)", "(uint32 1,)" -> first element."""
    s = out.strip()
    if not re.match(r"""\(\s*['"]""", s):  # string payloads (JSON) must not be rewritten
        s = re.sub(r"\buint\d+ |\bint\d+ |\bbyte ", "", s)
        s = re.sub(r"\btrue\b", "True", s)
        s = re.sub(r"\bfalse\b", "False", s)
    val = ast.literal_eval(s)
    return val[0] if isinstance(val, tuple) else val


def proc_parent_chain(pid: int) -> list[int]:
    chain, seen = [], set()
    while pid and pid > 1 and pid not in seen:
        seen.add(pid)
        chain.append(pid)
        try:
            with open(f"/proc/{pid}/stat") as f:
                pid = int(f.read().rsplit(")", 1)[1].split()[1])
        except (OSError, ValueError, IndexError):
            break
    return chain


class FocusBridge:
    def __init__(self, cfg=None, runner: Callable | None = None, clock: Callable | None = None,
                 parent_chain: Callable[[int], list[int]] | None = None,
                 terminal_classes=TERMINAL_CLASSES):
        focus = getattr(cfg, "focus", None)
        self.dest = getattr(focus, "dbus_dest", "org.gnome.Shell")
        self.path = getattr(focus, "dbus_path", "/org/gnome/Shell/Extensions/SessionTrackerFocus")
        self.title_match = tuple(getattr(focus, "title_match",
                                         ("user_name", "custom_title", "ai_title", "registry_name")))
        self.runner = runner or default_runner
        self.clock = clock or time.monotonic
        self.parent_chain = parent_chain or proc_parent_chain
        self.terminal_classes = tuple(c.lower() for c in terminal_classes)
        self._avail: tuple[float, bool] | None = None

    def _call(self, method: str, *args: str):
        argv = ["gdbus", "call", "--session", "--dest", self.dest, "--object-path", self.path,
                "--method", f"{IFACE}.{method}", *args]
        rc, out, _err = self.runner(argv)
        if rc != 0:
            raise RuntimeError(f"gdbus {method} failed ({rc})")
        return parse_gdbus(out)

    def available(self) -> bool:
        now = self.clock()
        if self._avail and now - self._avail[0] < AVAIL_TTL_S:
            return self._avail[1]
        try:
            ok = int(self._call("Version")) >= 1
        except Exception:
            ok = False
        self._avail = (now, ok)
        return ok

    def list_windows(self) -> list[dict]:
        try:
            data = json.loads(self._call("ListWindows"))
        except Exception:
            return []
        return [w for w in data if isinstance(w, dict)] if isinstance(data, list) else []

    def activate(self, window_id: int) -> bool:
        try:
            return bool(self._call("Activate", str(int(window_id))))
        except Exception:
            return False

    def activate_by_title(self, needle: str, wm_class: str = "") -> bool:
        try:
            return bool(self._call("ActivateByTitle", _gv_str(needle), _gv_str(wm_class)))
        except Exception:
            return False

    def _is_terminal(self, w: dict) -> bool:
        s = f"{w.get('wm_class', '')} {w.get('app_id', '')}".lower()
        return any(c in s for c in self.terminal_classes)

    def focus_session(self, session: dict, candidates_titles: list[str] | None = None) -> dict:
        def res(ok, method, wid, reason):
            return {"ok": ok, "method": method, "window_id": wid, "reason": reason}

        if not self.available():
            return res(False, "none", None, "focus extension unavailable")
        windows = self.list_windows()
        if not windows:
            return res(False, "none", None, "window not found")
        cands = [normalize_title(t) for t in (candidates_titles or []) if t and normalize_title(t)]
        terms = [w for w in windows if self._is_terminal(w)]
        for c in cands:
            for w in terms:
                if c in normalize_title(w.get("title", "")):
                    if self.activate(w["id"]):
                        return res(True, "title", w["id"], "")
                    return res(False, "title", w["id"], "activate failed")
        pid = session.get("pid") if session else None
        if pid:
            chain = set(self.parent_chain(int(pid)))
            for w in windows:
                if w.get("pid") in chain:
                    if self.activate(w["id"]):
                        return res(True, "pid", w["id"], "")
                    return res(False, "pid", w["id"], "activate failed")
        return res(False, "none", None, "window not found")
