# Autonomy acceptance: stop classes

The release's AUT-10 acceptance run is judged by the classes below. Read it with [workflow invariants](workflow-invariants.md).

A stop is a refusal or a block with its printed recovery: a CLI error or blocked decision (the `offload.jsonl` row
carries its `reason_code`, `argv` and `recovery`) or a hook block or advisory (a record in `stops.jsonl`). Each is
exactly one class.

- Human approval: its recovery holds a `human-decision` entry whose decision belongs to the stop's code; the code
  alone is never enough (a hook stop or an empty recovery with the same code is a defect). Approvals are counted from
  the run's recorded decisions, not only from refusals (see Evidence rules). The ten decisions that stay human by design are specification approval (and governing-document
  approval), the per-run reviewer authorization, `EXTERNAL_FINDING_HUMAN_DECISION`, the waiver decisions
  (`WAIVER_PROVENANCE_REQUIRED`, `WAIVER_INDEPENDENCE_REQUIRED`, `WAIVER_SEVERITY_FORBIDDEN`), protected-change
  approval, a run-scoped limit override, an enforced-run amend-item approval and delivery. Tampered release files, a
  release refresh and a reached repair limit are also human, but outside that list: a report that holds one fails.
  Two more decisions are human and counted, though outside the pinned ten: the governing-inventory authorization
  (`protection-inventory-approval`, `PROTECTION_INVENTORY_BLOCKED`) and the effect-limits configuration
  (`effect-limits-approval`, `EFFECT_BLOCKED` for missing limits).
- Agent-recovered (not a stop): a later call in the same run is exactly the printed recovery (or its `then` chain,
  step by step), succeeds, and no human decision came between. Placeholders and operation IDs match any value.
- Defect: every other stop. Its kind is `fixed-limit`, `hook-deadlock`, `late-prerequisite`, `opaque-error` (no
  recovery, or only `run inspect`) or `run-restart` (a new run or a discarded run, including `PLAN_STALE` without a
  human re-specification before it, and a `WORKER_BACKEND_CHANGED` or `GATE_RUNNER_CHANGED` the agent cannot clear).

`scripts/autonomy_acceptance_report.py --root R --run-id X --approval-limits <json> --output <json>` lists every stop
with its class and code, counts human approvals per item, and passes only with zero defects and no item above its
limit. A hook stop recorded before its run was known is listed with `unattributed: true`. An item with no limit entry (and no `"*"`) is allowed none; run-level approvals count under `(run)`.

## Evidence rules

- Every CLI invocation lands as its own measurement row. A refusal is never dropped on write, and a success that follows
  a refusal under a reused operation ID is a separate row, so a recovery chain can complete. Repeated successes under
  one ID are still written once.
- A measurement names its run from `--run-id`, the result, the run in a refusal's details (for example an attempt),
  then the run of the binding or attempt it names. A stop that still names no run is listed under `unattributed` and
  fails the report unless it is a human approval. Use one control root per acceptance run: any other run in the root's state also counts as a restart.
- Hook blocks and advisories are recorded under the session's control root, including the adapter's own limits and a
  failing helper. Nothing is recorded, and no root created, when no root resolves: check transcripts for hook output.
- A `settings-change` recovery inside a hard bound is the agent's own recovery: the rerun succeeding clears the stop.
  A limit at its hard bound, or with only an override, stays a defect or a human approval.
- A second run started in the root, a discarded run, and any restart without a human specification approval before it
  are `run-restart` defects; with one they are listed under `deviations`.
- Human approvals count per decision: refusals repeated before the decision is recorded are one approval. Run-level
  decisions (specification, reviewer authorization, limit override, governing-inventory authorization, delivery) count under `(run)`.
- Task 27 checks: pre-flight and argument-parse refusals are never recorded, so scan the transcript for them; the
  approval limits need `"*"` and `"(run)"`.
- A refusal that offers a human decision counts only when that decision is recorded after it. If instead the same action
  (same command, run, item, attempt, binding, phase, target, perspective and package) later succeeds without the decision
  (for example the agent lowers a limit), the stop is an agent recovery; otherwise it is a `late-prerequisite` defect. An
  approval that was never recorded is never counted.
- Recorded approvals: the report reads the run's journal events and run record and counts each valid human decision
  once: specification approval (`spec.approved`), governing-document approval (`document.approved`), each reviewer
  authorization (`review_model_authorizations`), each protected repository's inventory authorization
  (`protected_inventories[repo].authorization`), the effect-limits configuration (`configure-effects` with its
  authorization), protected-change approvals, waivers, external-finding decisions, run-scoped limit overrides and
  amend-item approvals and reviewer question answers (`enforcement answer`, counted under the question's item, else `(run)`;
  an unanswered question in a delivered run is a defect). A record with no human actor (and, where the reducer demands it, user-message provenance)
  never counts. A refusal followed by its recorded decision counts once, as the decision. The governing-inventory and
  effect-limits refusals never count themselves: unless their decision is recorded and its command succeeded after
  them, they are a `late-prerequisite` defect, never a zero-count approval. `(run)` is 3 plus one per protected
  repository plus one for the effect limits on an enforced run that reviews natively.
- Delivery approvals are derived, not recorded: each successful `delivery record` (else `pr complete`, never both for one
  outcome) is one `delivery-approval` under `(run)`, marked `evidence: derived-from-delivery-record`, never a defect.
  The operator confirms in the transcript that a person chose the delivery outcome before that call.
- An unattributed stop fails the report even if it looks recovered. Repeated refusals collapse into one approval only
  for the same decision, code and subject (finding, proposal, limit or item); distinct subjects count separately.
- The report reads the root's state: a state that cannot be read, or that does not hold the run, is a `run-restart` defect
  (`detail: state-unreadable` or `run-absent`). Run-level approvals ignore the item a refused command named, and the
  recorded subject keeps only scalar ids, never free text or recovery entries.
- Run the acceptance report before any storage maintenance or compaction on the control root. Archiving keeps a
  finished run in state, but a run whose archived detail cannot be read reports `state-unreadable` and fails.
