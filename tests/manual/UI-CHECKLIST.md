# UI manual checklist (M11 web UI; M12 adds GUI-shell items)

Setup: run the daemon (or `python3 -m tracker.daemon`), open `http://127.0.0.1:<port>/` in a browser
or the GTK window. Check the browser console shows no errors throughout.

## R2 Cards and rows
- [ ] Cards appear in a grid; each open session is one row in its card, or in the Unsorted sidebar.
- [ ] Empty card shows "Drag sessions here or start a new one"; empty sidebar shows "All sessions sorted".
- [ ] With no cards, a hint plus "+ Add card" is shown; adding a card prompts for a title.

## R3 Row contents
- [ ] Row shows name, short id (8 chars); hovering the id shows the full id.
- [ ] Copy button copies the full id (paste elsewhere to verify); toast "Copied".
- [ ] Status pill has text + icon (Working, Needs input, Recently completed, Ready, Stalled, Rate limited, Closed), not color alone.
- [ ] Context meter shows % and window; at >=70% shows "/compact advisable" with warning icon; "~" shown when window inferred.
- [ ] Double-click name or F2 renames inline; Enter saves, Esc cancels; empty clears the override.

## R4 Focus
- [ ] Click row body: terminal window is raised. With the extension off/window missing: error toast, UI stays usable.
- [ ] Extension missing: banner with `gnome-extensions enable session-tracker-focus@claude-workspace.local`.

## R5 Reorder + keyboard alternative
- [ ] Drag a row by its handle within a card; insertion line shows; order persists after reload / daemon restart.
- [ ] Keyboard: focus row (Tab, j/k), Alt+Up/Down reorders, focus stays on the row.
- [ ] Toast "Moved" has Undo (within 8 s) which restores the previous position.

## R6 Card buttons
- [ ] "+ New claude session" opens a Ptyxis window in the card's folder; the new session lands in that card.
- [ ] "Rename card" opens a dialog; Enter saves; title updates live.
- [ ] Card "..." menu: set default folder, collapse/expand, delete (confirm; Undo recreates card and members).

## R7 Pin
- [ ] Pin button toggles (aria-pressed); unpin shows Undo toast.
- [ ] Close a pinned session: row stays, dimmed, with Restore and Remove from card (Undo available).

## R8/R9 Session History
- [ ] Tab "Session History" lists closed, unpinned sessions (name, id+copy, project, folder, closed date).
- [ ] Search box filters; pagination at 50; empty state "No closed sessions in the last 60 days".
- [ ] "Restore Session" asks for target card/Unsorted then opens a terminal running `claude --resume <id>`.
- [ ] "View snapshots" expands the session's snapshots.

## R10 Sidebar
- [ ] Unsorted sidebar collapses to a 48px rail with count badge; state persists after reload.
- [ ] Drag a row from the sidebar into a card; it moves; drag back to the sidebar unsorts it.
- [ ] Keyboard: M (or Alt+Left/Right) on a row opens "Move to..." with all cards + Unsorted.

## R21 Accessibility and states
- [ ] Everything reachable by keyboard; visible focus ring on every control; "/" focuses search, "?" shows shortcuts.
- [ ] Light and dark themes both legible (OS preference; header button cycles auto/light/dark).
- [ ] Stop the service: red "Tracker service not reachable" banner with start command; recovers automatically after start.
- [ ] Loading skeletons appear on first load; live updates arrive without reload (SSE): change a session status and watch the pill.
- [ ] 600 px wide window: layout stacks, no horizontal scroll.
