# Terminal title notes (M5 verification task)

STATUS: UNVERIFIED. The extension is not installed (installer M14 does that; a new extension on
Wayland needs log out/in), so `ListWindows` could not be called read-only in the build session.

To verify after install: open two Claude sessions, run
`gdbus call --session --dest org.gnome.Shell --object-path /org/gnome/Shell/Extensions/SessionTrackerFocus --method org.gnome.Shell.Extensions.SessionTrackerFocus.ListWindows`
and record the titles here. Expected: session title, possibly prefixed by a spinner/status glyph.
`tracker/focus/bridge.py` strips leading `STRIP_GLYPHS` (currently `✳ ⠂ ⠐ · ✻ ✶ ✢ ●` and braille
U+2800-28FF); extend that set according to what is observed.

## Remediation checklist (D16 c) - what the user must verify after install

Nothing here could be run in the build/remediation sessions (no installed extension, no GNOME
Shell access). After `tracker-ctl install`, log out/in (Wayland), then:

1. `gnome-extensions enable session-tracker-focus@claude-workspace.local`; `gnome-extensions info`
   must show State ENABLED (not ERROR; `journalctl --user -b -g session-tracker` for errors,
   GNOME Shell 50).
2. `gdbus call --session --dest org.gnome.Shell --object-path /org/gnome/Shell/Extensions/SessionTrackerFocus --method org.gnome.Shell.Extensions.SessionTrackerFocus.Version`
   returns `(1,)` or higher.
3. Start two `claude` sessions in Ptyxis, run `...ListWindows` (command above) and paste the
   titles here: ______. Note any leading status glyph; add it to `STRIP_GLYPHS` in
   `tracker/focus/bridge.py` and a test line in `tests/test_focus.py`.
4. In the tracker UI click a row of a background session: its window must be raised
   (method `title`), and with a title mismatch it must fall back to `pid`.
5. Confirm `ActivateByTitle` and `Activate <id>` work from the CLI directly.

Also verify (GUI, D16 a/b): `python3 gui/app.py` opens a single window (a second launch raises
the first), the status page shows "Start service" when the daemon is down, and the WebKit
inspector console shows no errors. Walk through `tests/manual/UI-CHECKLIST.md`, including
the new items: drag/click while a session is streaming (D7), Settings toggle (D8), search +
drag refusal (D11), undo after Remove-from-card keeps the pin (D13).
