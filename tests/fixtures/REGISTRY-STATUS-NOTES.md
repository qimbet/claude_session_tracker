# Registry status verification notes (M4 / D16 d, e)

STATUS: UNVERIFIED. Not checkable in the build/remediation sessions (containment rules forbid
reading `~/.claude`, and no live Claude session was observable). The status engine
(`tracker/status/engine.py`) assumes `sessions/<pid>.json` `status` is one of
`busy | idle | waiting` (see `tests/fixtures/claude_home/sessions/`). Verify after install.

## What the user must verify

Run in one terminal with a live `claude` session; in another, poll its registry file
(replace PID; `pgrep -a claude` finds it):

    watch -n1 'python3 -m json.tool ~/.claude/sessions/<PID>.json | grep -E "status|updatedAt|entrypoint|kind"'

Record the observed `status` value for each situation (fill in the table):

| Situation                                           | Expected | Observed |
|-----------------------------------------------------|----------|----------|
| Sitting at the prompt, nothing running              | idle     |          |
| Model generating / tool running (short)             | busy     |          |
| Long tool (> `tool_stall_minutes`, e.g. `sleep 120`)| busy     |          |
| Permission prompt shown, unanswered                 | waiting  |          |
| AskUserQuestion shown, unanswered                   | waiting  |          |
| Turn just finished                                  | idle     |          |
| `statusUpdatedAt` changes on each transition?       | yes      |          |

If values differ, adjust `compute_status` (raw == "waiting"/"busy"/"idle" branches) and the
fixtures in `tests/fixtures/claude_home/sessions/`, then re-run the tests.

## Hook behaviour (D6)

After `tracker-ctl install` (hooks merged), leave a session idle for ~2 minutes. To see the
raw hook payloads, run `claude --debug hooks` (or temporarily point a COPY of the hook command at
`tee /tmp/hook.json`). Record the `Notification` payload for (a) a permission prompt and (b) the idle
reminder: fields `notification_type` (expected `permission_prompt` / `idle_prompt`) and
`message` (expected text contains "waiting for your input" for idle). The daemon treats a
Notification as idle (not "Needs input") when `notification_type == "idle_prompt"` or, if the type
is absent, the message contains "waiting for your input". Adjust `routes.post_hook` if the real
payload differs.

## Transcript `entrypoint` (D5)

The daemon excludes non-interactive transcripts from Session History when the first
user/assistant record's `entrypoint` is anything other than `cli` (or absent). Verify read-only:

    grep -h -o '"entrypoint":"[^"]*"' ~/.claude/projects/*/*.jsonl | sort | uniq -c

Expect `cli` for interactive sessions and something like `sdk-cli` for `claude -p`. If an
interactive session shows another value (e.g. `vscode`, `desktop`), add it to
`INTERACTIVE_ENTRYPOINTS` in `tracker/scanner/transcript.py`.

## `claude --resume` session id (D9)

Run `claude --resume <id>` from History > Restore Session and compare the new registry
`sessionId` to `<id>`. If the same id is kept the daemon reopens the row (existing behaviour); if
a new id is minted the daemon moves the old card slot + pin onto it (`Daemon._link_pending`).
Record which happens here: ______

## Environment for spawned terminals (D16 f)

    systemctl --user show-environment | grep -E 'WAYLAND_DISPLAY|DBUS_SESSION_BUS_ADDRESS|XDG_RUNTIME_DIR'
    systemd-run --user --scope --collect --quiet -- true && echo scope-ok

Both must succeed, otherwise "New claude session" cannot open Ptyxis from the service.
