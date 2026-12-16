<!-- session-tracker:snapshot-prompts BEGIN (managed by ~/claude-workspace/projects/session-tracker; toggle: tracker-ctl snapshots on|off) -->
## Session snapshots (feature switch)

This section is active only while the file
`~/claude-workspace/projects/session-tracker/config/snapshot-prompts.enabled` exists.
If it does not exist, ignore this section entirely.

When active:
- After completing a meaningful milestone (a feature works, tests pass, a deploy or a decision
  is done), or when a `[session-tracker] Context is at NN%` reminder appears (about every 30% of
  context), ask the user one short question: "Save a session snapshot now? (y/n)". Check that the
  flag file exists before asking at a milestone (`test -f …`).
- If they agree, run the `snapshot` skill (/snapshot). If they decline, do not ask again until
  the next milestone or reminder.
- Never ask more than once per milestone, and never interrupt work in progress to ask.
- To learn what earlier sessions built in a project, use `/snapshot recall <project>`.
<!-- session-tracker:snapshot-prompts END -->
