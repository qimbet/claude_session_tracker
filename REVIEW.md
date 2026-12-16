# Session Tracker — Review (2026-11-25)

Reviewer: review agent. Method: read all source (tracker/, web/, gui/, bin/, install/, extension/,
skill/, claude-md/), ran `python3 -m unittest discover -s tests` (**139 tests, OK**, ~14 s, only
ResourceWarnings for unclosed sqlite connections), and smoke-tested the daemon with a temp config
(temp HOME, temp DB, copy of `tests/fixtures/claude_home`, ephemeral port 56851, fake terminal
script). Nothing was installed; nothing outside the workspace/scratchpad was touched; daemon was
stopped afterwards (log shows "stopped").

Smoke results: `/api/health`, `/api/board`, `/api/history` (3 backfilled sessions),
`POST /api/cards`, `move`, `pin`, `POST /api/snapshots`, FTS `GET /api/snapshots?q=parser`,
`/api/projects`, `/api/projects/%2Ftmp%2Fdemo/digest` (markdown with "Treat as notes" prefix),
`POST /api/hooks`, `cards/1/new-session` (fake terminal got the right argv), CSRF (no header → 403,
foreign Origin → 403), path traversal → 404, static files OK. `bin/tracker-hook` exits 0 with the
daemon up, down, and on garbage stdin. Live lifecycle: a fake registry entry (real `sleep` pid +
procStart) reopened a pinned session in its card; killing it → `closed`, row stayed pinned in the
card; SSE delivered `board` + `session` events.

Two defects were **reproduced** at runtime (D1, D2) and one by a direct call (D3).

---

## 1. User requirements

| # | Requirement | Verdict | Evidence / note |
|---|---|---|---|
| U1 | Session tracker GUI | PARTIAL (unverified) | `gui/app.py:237-338` Adw window + WebKit 6 WebView; desktop file `install/claude-session-tracker.desktop`. Not run (no display test). |
| U2 | Each session a row within a card | PASS | `web/js/components/card.js:5-17`, `row.js:20-46`; `repo.py:267-284` |
| U3 | Row: name, session id, copy-id button | PASS | `row.js:29-33` (short id, full id in `title`), `app.js:19-27` clipboard + fallback |
| U4 | Row: status (working / recently completed / prompt active / stalled…) | PARTIAL | Enum + pills `engine.py:4-12`, `row.js:4-8`. Mapping not verified against a live Claude (no `tests/fixtures/REGISTRY-STATUS-NOTES.md`); Notification-hook mapping likely wrong (D6). |
| U5 | Row: context level (prompt /compact) | PASS | `engine.py:93-107`, `meter.js:3-18` "⚠ /compact advisable" at ≥70 %; backfilled sessions can show >100 % (D12). |
| U6 | Click row raises session window | PARTIAL (unverified) | `row.js:44` → `routes.py:179-190` → `focus/bridge.py:115-140` → extension `extension.js:186-200`. Title matching unverified (`extension/TITLE-NOTES.md` says UNVERIFIED). |
| U7 | Drag to reposition rows within card | PARTIAL | `dnd.js`, `repo.py:236-258` persist order; drag can be aborted by full re-render (D7). Keyboard Alt+↑/↓ `keyboard.js:14`. |
| U8 | Card buttons "New claude session", "Rename card" | PARTIAL | Buttons `card.js:14-15`; launch works (smoke), but the new session does **not** land in the card (D3). |
| U9 | Pin keeps sessions in card after closing | PASS (with UI bug D2) | `repo.py:123-137`; smoke-verified. Pin button state corrupted by SSE (D2). |
| U10 | Closed sessions → "Session History" (60 days, user-created) + "Restore Session" | PARTIAL | `repo.py:150-166`, `history.js`, `routes.py:222-229`. Backfill treats `claude -p`/SDK transcripts as user-created (D5). |
| U11 | Collapsible sidebar of unsorted sessions, same data, draggable into cards | PASS | `sidebar.js`, `app.js:181-190`, `data-drop="unsorted"` |
| U12 | Local DB under user systemd tracking open sessions | PARTIAL | SQLite + user unit `install/claude-session-tracker.service`; connection/fd leak makes it fall over (D1); unit hardening breaks spawned terminals (D4). |
| U13 | Snapshots at milestones | PASS | `snapshots/service.py`, auto away-summary seed `daemon.py:245-250` |
| U14 | `/snapshot` skill | PASS (unverified live) | `skill/snapshot/SKILL.md`, `bin/tracker-snapshot` (outbox fallback `:193-200`) |
| U15 | CLAUDE.md feature-switched prompt every ~30 % / milestone | PARTIAL | Block `claude-md/snapshot-block.md` (exact §M13 text), reminder `routes.py:319-347`, flag file; UI toggle missing (D8). |
| U16 | Future sessions can summarize what was built across sessions | PASS | `GET /api/projects/{key}/digest` (`routes.py:405-409`), `tracker-snapshot digest`, `/snapshot recall` |
| U17 | Modular design | PASS | Layout matches PLAN §4; modules M1-M15 separated; pure status engine |

## 2. PLAN.md §10 checklist

| R | Verdict | Evidence / note |
|---|---|---|
| R1 Desktop window, app grid, no system installs | PARTIAL (unverified) | `gui/app.py`; `.desktop` Exec abs path. Not launched. Desktop-file/app-id mismatch (D14). |
| R2 Cards, one row per open session | PASS | `app.js:172-180`, `repo.py:267-284` |
| R3 Row fields, status pill text+icon, meter ≥70 % flag | PASS | `row.js:4-46`, `meter.js` |
| R4 Click raises window via extension; non-blocking failure | PARTIAL (unverified) | `app.js:28-33` toast on `ok:false`; GNOME runtime untested |
| R5 DnD reorder, persists, keyboard alternative | PARTIAL | persists (`repo.py:236-258`); D7 re-render race; D11 search-filter index mismatch |
| R6 New claude session lands in card; Rename card | **FAIL** (landing) | D3: `launcher.py:69-71` omits `X-Tracker-Client`; API 403 → `pending_launches` empty (reproduced) |
| R7 Pin; pinned stays after close with Restore | PASS (UI bug D2) | `repo.py:123-137`, `row.js:38-41` |
| R8 Unpinned closed → History; user-created; 60 d; pruned | PARTIAL | `repo.py:150-166`, prune `repo.py:387-408`; D5 (`claude -p` sessions in History) |
| R9 Restore Session → `claude --resume <id>` in cwd | PASS (code) / unverified | `launcher.py:55-60`, `claude_argv` `:78-79`; restore-to-card relies on D3 path; `resume_of` ignored (D9) |
| R10 Sidebar collapsible, same rows, drag into card | PASS | `sidebar.js`, `dnd.js:21-40` |
| R11 GNOME extension user-level, D-Bus ListWindows/Activate/ActivateByTitle | PARTIAL (unverified) | `extension.js` correct shape, installer copies to `~/.local/share/gnome-shell/extensions/` (`install.py:121-140`); never run on GNOME 50 |
| R12 systemd user unit, enabled, restart on failure | PARTIAL | unit has `Restart=on-failure`; D4 (`PrivateTmp`/`NoNewPrivileges`/cgroup kill affect spawned terminals) |
| R13 SQLite owned by service; schema tables | PASS (D1 bug) | `tracker/db/schema.sql:2-100` sessions, cards, card_membership(position,pinned), snapshots + fts5, status_history |
| R14 HTTP+SSE on loopback, CSRF guard, all §M9 routes | PARTIAL | all 22 routes present (`routes.py:426-449`), CSRF verified; D1 leak; `/api/launches` unusable by its only client (D3) |
| R15 Digest, FTS, project list via curl + CLI | PASS | smoke-verified |
| R16 /snapshot skill saves via API, outbox fallback | PASS | `bin/tracker-snapshot:170-200`, import `daemon.py:260-291` |
| R17 CLAUDE.md block exact text, default ON, toggles, backup, LEDGER | PARTIAL | text identical to §M13; flag file shipped ON; `tracker-ctl snapshots on/off`; backup `.bak-claude-YYYYMMDD` (`apply_claude_md.py:229-234`); **UI toggle absent** (D8) |
| R18 UserPromptSubmit reminders; hooks merged safely; backup | PASS | `apply_hooks.py:99-156`, `tracker-hook`, `routes.py:308-360` |
| R19 Status from registry + procStart + transcript + hooks; verification notes | PARTIAL | `engine.py`, `proc.py:342-353`; **no `tests/fixtures/REGISTRY-STATUS-NOTES.md`**, TITLE-NOTES unverified; D6 |
| R20 Modules match §4/§6; tests pass offline | PASS | 139 tests OK. Minor deviations: `tracker-ctl` lacks `backup` (D15); store re-renders whole board instead of keyed diff (D7) |
| R21 Keyboard, focus ring, status not colour-only, themes, empty states, banners, undo | PASS (unverified runtime) | `styles.css:11-31` (dark + `:focus-visible`), banners `app.js:191-196`, undo toasts; D10 rename-Esc glitch; D13 undo loses pin |
| R22 No writes to ~/.claude/projects|sessions; `.key` never read; LEDGER; uninstall marker-only | PASS | registry reads only `*.json` (`registry.py:44`); transcripts read-only; installer markers (`install.py:93-114,211-257`); LEDGER via `ctx.ledger` |

---

## 3. Prioritized defects (fix instructions for remediation agent)

### Critical

**D1 — SQLite connection / file-descriptor leak per HTTP request (reproduced).**
`tracker/db/repo.py:44-52` opens one connection per thread and stores it in `self._conns`
forever; `ThreadingHTTPServer` creates a new thread per request. Smoke test: 200 `GET
/api/health` → +400 fds (`tracker.db` + `tracker.db-wal` each 414×). Under systemd (default soft
`LimitNOFILE=1024`) the daemon hits EMFILE after ~500 requests (≈2 h with the UI polling health
every 15 s), then every API call 500s.
Fix: in `tracker/api/server.py` close the thread's connection at the end of each request, e.g.
add `Repo.release_thread_conn()` (close `self._local.conn`, remove it from `self._conns`, set to
None) and call it in a `finally:` in `Handler._handle` (and after `_sse` exits). Alternative:
one shared connection (`check_same_thread=False`) guarded by `_wlock` for reads too. Add a test
that issues 300 requests and asserts `len(repo._conns)` (or `/proc/self/fd` count) stays bounded.

### High

**D2 — Daemon SSE `session` events report `pinned:false, position:null` for pinned sessions
(reproduced).** `tracker/daemon.py:57-65` calls `enrich(self.ctx, s)` on a plain `sessions` row
(no membership columns). `web/js/store.js:26` merges it, so every status/token update flips a
pinned row's pin button to "unpinned" (clicking it then sends `pinned:true`, a no-op; the user
cannot unpin until the next `board`).
Fix: in `Daemon._publish_session` use `tracker.api.routes._enriched(self.ctx, sid)` (looks up
membership) or have `Repo.get_session` LEFT JOIN `card_membership` for `pinned`/`card_position`.
Defensive client fix too: in `store.applySession` keep `pinned` from the existing entry unless
the event comes from a membership change. Add a daemon test asserting a pinned session's
published event has `pinned: true`.

**D3 — `tracker-launch` cannot register pending launches → "New claude session" / Restore never
land in the target card (reproduced).** `tracker/launcher.py:69-71` POSTs `/api/launches` without
`X-Tracker-Client`; the CSRF guard (`server.py:64-67`) returns 403; `register_launch` returned
False and `pending_launches` stayed empty. Unit test `tests/test_launcher.py:~78` fakes the HTTP
layer so it did not catch this.
Fix: add `"X-Tracker-Client": "tracker-launch"` to the request headers. Add an integration test
that runs `register_launch` against a real `ApiServer` on an ephemeral port and asserts the row
exists.

**D4 — Service hardening and cgroup leak into launched terminals.**
`install/claude-session-tracker.service` sets `NoNewPrivileges=yes` and `PrivateTmp=yes`;
`launcher.py:36-38` starts `ptyxis` with `Popen` (same cgroup). If no Ptyxis instance is running,
the new Ptyxis becomes the primary instance inside the service: `sudo` fails in those terminals
(NoNewPrivileges), they get a private `/tmp`, and `systemctl --user restart/stop
claude-session-tracker` (or a crash + `Restart=`) kills every terminal and Claude session it
spawned (default `KillMode=control-group`).
Fix: spawn terminals outside the service, e.g. prefix argv with
`["systemd-run", "--user", "--scope", "--collect", "--quiet", "--"]` when `systemd-run` exists
(or `gio launch`/D-Bus activation of `org.gnome.Ptyxis`). Keep `build_command` pure and add the
prefix in `_default_runner`; update tests. Optionally drop `PrivateTmp`/`NoNewPrivileges` if the
scope approach is not used. Re-run installer tests.

### Medium

**D5 — Backfilled History includes non-interactive (`claude -p` / SDK / CI) sessions.**
`daemon.py:122` sets `user_created = user_prompt_count >= 1` with no `kind`/`entrypoint` check;
spec §2.3 requires interactive only. Fix: in `scanner/transcript.py::_apply` record the first
`entrypoint` (and `userType`) seen on user/assistant records into `TranscriptState`; in
`backfill` set `user_created` only when entrypoint is `cli` (or absent) — verify the field values
on a real transcript read-only first and note them in PLAN §2.2. Add fixture + test.

**D6 — `Notification` hook forces `needs_input` for idle sessions.** `engine.py:43-44` maps any
Notification newer than registry/transcript evidence to `needs_input`. Claude Code also emits a
Notification when a session has been idle (~60 s, "waiting for your input"); registry
`statusUpdatedAt` and the transcript do not change after that, so idle sessions would show
"Needs input" indefinitely once hooks are installed. Fix: in `routes.post_hook` store the
payload's `message`/`notification_type` in `hook_hints`; in `compute_status` only treat it as
`needs_input` when it is a permission/question notification (not the idle-reminder text), or
rely solely on registry `waiting`. Also expire hook hints when the registry status changes.
Record verified behaviour in `tests/fixtures/REGISTRY-STATUS-NOTES.md` (see D16).

**D7 — Whole-board re-render on every SSE event can swallow clicks and abort drags.**
`app.js:160-180` rebuilds all cards/rows (`main.replaceChildren`) on each `session` event
(≈1/s per active session). A row replaced between `pointerdown` on the handle (`row.js:25`) and
`dragstart` never starts dragging; a click whose `pointerdown`/`pointerup` straddle a re-render
is lost. Spec §M11 asks for keyed diffing. Fix: implement keyed update — keep a
`Map<session_id, li>` and use `update(el, props)` per component, or at minimum set a
`state.pointerActive` flag on `pointerdown` (cleared on `pointerup`/`dragend`) and defer
`render()` while it is set (same mechanism as `state.dragging`).

**D8 — Snapshot-prompt toggle in the UI missing (R17).** No ⚙ button in `web/index.html`, and
`routes.put_settings` (`routes.py:417-421`) does not create/remove the flag file. Fix: add a
settings dialog (header ⚙ button) with a "Snapshot prompts" switch calling
`PUT /api/settings {snapshot_prompts: true|false}`; in `put_settings` special-case
`snapshot_prompts` → `cfg.prompt_flag_path.touch()` / `unlink(missing_ok=True)` and report the
current state in `GET /api/settings` from the flag file. Add API test.

**D9 — `resume_of` ignored; pinned rows can duplicate on Restore.** `daemon.py:228-234` never
uses `pending_launches.resume_of`. If `claude --resume` yields a new session id, the old pinned
closed row stays in the card and the new one is appended. Fix (per §M7): when the pending launch
has `resume_of` and that session is in a card, give the new session its position and pinned flag
and remove the old membership (old one then goes to History). Verify whether Claude reuses the
id and note it.

### Low

**D10 — Inline rename Esc leaves the `<input>` in the row.** `app.js:55-62`: on Esc, nothing
restores the name span unless a render was pending. Fix: in `finish`, always `dirty = true` (or
call `render()` directly) after resetting `state.editing`.

**D11 — DnD index wrong while search filter active.** `dnd.js:8-15` counts visible rows only, but
`move` uses the index in the full list. Fix: compute the target by the `data-sid` of the row
before which the drop line sits and translate to the full-list index in `store`, or disable
dragging while `state.search` is non-empty.

**D12 — Backfilled sessions ignore window auto-upgrade.** `daemon.py:111-123` doesn't set
`context_window`/`window_inferred`; fixture 3 shows 150 % "critical". Fix: call
`effective_window(st.model, st.max_context_tokens, cfg)` in `backfill` and store both fields.

**D13 — Undo of "Remove from card" / "Delete card" loses the pin.** `app.js:80,111-115` re-add via
`move` (pinned=0), leaving closed unpinned zombies in the card. Fix: after the undo `move`, POST
`pin {pinned:true}` for sessions that were pinned (capture `s.pinned` before the action).

**D14 — Desktop file name ≠ application id.** App id `local.claudeworkspace.SessionTracker`
(`gui/app.py:175`) vs `claude-session-tracker.desktop`: GNOME won't associate the window with
the launcher (generic icon, separate dash entry). Fix: add
`StartupWMClass=local.claudeworkspace.SessionTracker` to the desktop file (or rename the desktop
file to `local.claudeworkspace.SessionTracker.desktop` and update installer paths/tests/LEDGER text).

**D15 — Small spec gaps.** `bin/tracker-ctl` has no `backup` command (§M14); History table lacks
the "snapshot count" column (§M11); `FocusBridge.title_match` is read but unused
(`bridge.py:65`); `bin/tracker-hook:119` hardcodes port 47821 instead of reading config (like
`tracker-snapshot` does); pin button is offered on Unsorted rows and always 409s (`row.js:36`) —
hide or disable it when the row is not in a card. Fix each as described.

### Unverified (needs the user's desktop; not defects yet)

**D16 — Runtime verification still owed.** (a) GTK window renders, single-instance, status page
+ Start service recovery; (b) web UI in WebKit with no console errors (code read only — no syntax
or obvious DOM errors found beyond D7/D10/D11); (c) GNOME extension loads on GNOME 50,
`ListWindows` JSON, `Activate`; record Claude terminal titles in `extension/TITLE-NOTES.md` and
adjust `STRIP_GLYPHS`; (d) registry status mapping: create
`tests/fixtures/REGISTRY-STATUS-NOTES.md` (§M4 verification task — file is missing) recording
`status` during a permission prompt, long tool, and after a turn; (e) whether `claude --resume`
keeps the session id (affects D9); (f) `systemctl --user show-environment` contains
`WAYLAND_DISPLAY`/`DBUS_SESSION_BUS_ADDRESS`. Remediation agent: list these as a checklist for
the user; do not install anything without approval.

## 4. Rules compliance

No violations found. Code writes only under the project (`data/`, `config/` flag) and, via the
installer, the §9 paths with LEDGER lines and `.bak-claude-YYYYMMDD` backups; marker-based
uninstall; tests use temp HOME / `TRACKER_CLAUDE_HOME` and clean their temp dirs. LEDGER currently
has no session-tracker entries (nothing installed yet — consistent). Note D4: the unit as written
would affect user terminals outside the project's scope; fix before installing.

---

## 5. Remediation (2026-11-25)

Result: `python3 -m unittest discover -s tests` -> 164 tests OK (139 before; 25 new in
`tests/test_remediation.py`, one existing assertion in `tests/test_api.py` adjusted for D8).
Re-smoke on a temp config / ephemeral port: 200 health requests left the daemon at 9 open fds
(was +400); settings toggle created/removed the flag file; `/api/launches` without the header
still 403; daemon stopped cleanly. Nothing installed; nothing outside the workspace touched.

| Defect | Status | Fix (test) |
|---|---|---|
| D1 fd leak | FIXED | `Repo.release_thread_conn()` called in a `finally` in `Handler._handle` and after the SSE initial board (`D1ConnectionLeak`) |
| D2 pinned in live events | FIXED | `Daemon._publish_session` uses `routes._enriched` (membership aware) (`D2PinnedInLiveEvents`) |
| D3 launch header | FIXED | `X-Tracker-Client: tracker-launch`; real-server integration test (`D3LaunchRegistration`) |
| D4 terminals outlive service | FIXED | `launcher.detach_argv` prefixes `systemd-run --user --scope --collect --quiet --` (falls back to plain argv if absent); unit no longer sets `NoNewPrivileges`/`PrivateTmp` (they would be inherited by the scope) (`D4TerminalsOutliveService`) |
| D5 `claude -p` in History | FIXED (value set unverified) | transcript `entrypoint` captured; `user_created` only for `cli`/absent (`D5NonInteractive`); verify values, see REGISTRY-STATUS-NOTES.md |
| D6 idle Notification | FIXED (payload unverified) | `post_hook` flags idle notifications (`notification_type == idle_prompt` or message "waiting for your input"); engine ignores them (`D6IdleNotification`) |
| D7 re-render swallows clicks/drags | PARTIAL | `state.pointerActive` defers render during a pointer gesture (+ 5 s safety), flushed after pointerup/dragend. Full keyed DOM diff NOT done (deferred; the review named the flag as the acceptable minimum). Source-level test only; runtime check in manual UI checklist |
| D8 UI toggle | FIXED | header gear -> Settings dialog; `PUT/GET /api/settings` `snapshot_prompts` backed by the flag file (`D8SettingsApi`) |
| D9 resume_of | FIXED | `_link_pending` moves new id into old slot with pin and drops the old membership (`D9ResumeDedupe`); whether Claude keeps the id is D16(e) |
| D10 rename Esc | FIXED | `finish()` always marks dirty then flushes (source test) |
| D11 DnD with search | FIXED | dragging is refused (toast) while search is non-empty (source test) |
| D12 backfill window | FIXED | `backfill` stores `context_window`/`window_inferred` (`D12BackfillWindow`) |
| D13 undo loses pin | FIXED | undo of dismiss/delete-card re-pins (source test) |
| D14 desktop/app id | FIXED | `StartupWMClass=local.claudeworkspace.SessionTracker` (test) |
| D15 small gaps | FIXED | `tracker-ctl backup`; History "Snapshots" column (`snapshot_count`); `title_match` now honoured by the focus route; `tracker-hook` reads config port; pin button hidden/guarded for Unsorted rows (`D14to15Misc`) |
| D16 runtime verification | DEFERRED to user | checklists in `tests/fixtures/REGISTRY-STATUS-NOTES.md` (new) and `extension/TITLE-NOTES.md`; plus `tests/manual/UI-CHECKLIST.md` |

Known limits: JS fixes (D7, D10, D11, D13, D8 dialog) are verified only by gjs syntax check and
source assertions, not in a browser. D4's `systemd-run` path is untested against a real user manager.
