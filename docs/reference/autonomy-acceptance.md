# Autonomy acceptance: stop classes

The release's AUT-10 acceptance run is judged by the classes below. Read it with [workflow invariants](workflow-invariants.md).

A stop is a refusal or a block with its printed recovery: a CLI error or blocked decision (the `offload.jsonl` row
carries its `reason_code`, `argv` and `recovery`) or a hook block or advisory (a record in `stops.jsonl`). Each is
exactly one class.

- Human approval: its recovery holds a `human-decision` entry whose decision belongs to the stop's code; the code
  alone is not enough. The ten decisions that stay human by design are specification approval (and governing-document
  approval), the per-run reviewer authorization, `EXTERNAL_FINDING_HUMAN_DECISION`, the waiver decisions
  (`WAIVER_PROVENANCE_REQUIRED`, `WAIVER_INDEPENDENCE_REQUIRED`, `WAIVER_SEVERITY_FORBIDDEN`), protected-change
  approval, a run-scoped limit override, an enforced-run amend-item approval and delivery. Tampered release files, a
  release refresh and a reached repair limit are also human, but outside that list: a report that holds one fails.
- Agent-recovered (not a stop): a later call in the same run is exactly the printed recovery (or its `then` chain,
  step by step), succeeds, and no human decision came between. Placeholders and operation IDs match any value.
- Defect: every other stop. Its kind is `fixed-limit`, `hook-deadlock`, `late-prerequisite`, `opaque-error` (no
  recovery, or only `run inspect`) or `run-restart` (a new run or a discarded run, including `PLAN_STALE` without a
  human re-specification before it, and a `WORKER_BACKEND_CHANGED` or `GATE_RUNNER_CHANGED` the agent cannot clear).

`scripts/autonomy_acceptance_report.py --root R --run-id X --approval-limits <json> --output <json>` lists every stop
with its class and code, counts human approvals per item, and passes only with zero defects and no item above its
limit. A hook stop recorded before its run was known is listed with `unattributed: true`. An item with no limit entry (and no `"*"`) is allowed none; run-level approvals count under `(run)`.
