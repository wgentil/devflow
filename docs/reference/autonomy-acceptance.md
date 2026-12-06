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
  Five more decisions are human and counted, though outside the pinned ten: the governing-inventory authorization
  (`protection-inventory-approval`, `PROTECTION_INVENTORY_BLOCKED` or `PROTECTION_INVENTORY_REQUIRED`), the effect-limits configuration
  (`effect-limits-approval`, `EFFECT_BLOCKED` for missing limits), the extension of a used-up effect limit
  (`effect-limits-extension-approval`, `enforcement extend-effects`: `EFFECT_BLOCKED` for an exhausted limit and
  `EFFECT_POLICY_BLOCKED`, each naming the current `policy_hash`), a reviewer question answer
  (`reviewer-question-answer`, `BUSINESS_CLARIFICATION_REQUIRED`) and, on an enforced run, a gate change after the run's
  first `harden configure` (`gate-change-approval`, `HUMAN_APPROVAL_REQUIRED` with approval kind `gate-change`, bound to
  the run and the old and new `config_hash`; an identical configuration and a `--reuse-run-config` that changes only runner identities need none). A dispatch with no recorded reviewer authorization
  (`NO_VALIDATED_PERMITTED_MODEL` with the `review authorize-model` recovery) is also a `reviewer-authorization` refusal.
- Agent-recovered (not a stop, ruling AL1): a gate that fires correctly and is cleared by the command its recovery
  names. A non-human refusal is agent-recovered only when all of these hold:
  1. it printed a non-empty recovery (an empty or missing one stays an `opaque-error` defect);
  2. a later successful command in the same run is the command the recovery names: the same CLI command path (every
     leading word, for example `build verify`, `review record` or `build test-change propose`) and, where the refusal
     names them, the same item, attempt and package, and the final step's own `--phase` (a RED never clears a GREEN
     step). A `review record` stop is cleared only by a success for the same perspective (ruling AM1: taken from the
     refusal's details or blocker IDs, else the invocation receipt's scope, else the reviewer actor); when its perspective
     is unknown, only by a success of the same invocation. A `host attach` stop is cleared only by an attach of the same
     binding and perspective (else the same role, perspective, package and item), read from each call's `--file`; when the
     stop's file cannot be read, only by an attach of the same file. A `review dispatch` stop (such as `STALE_STATE`) is
     cleared only by a dispatch of the same perspective, read from each call's `--input` (ruling AP3); when the stop's
     perspective is unknown, only by a dispatch of the same input file. When the recovery lists several steps, the success
     of the final command step counts. A read (`status`, `list`, `inspect`, `show`) or an unrelated command never
     counts, and no human decision may come between. A hook stop is cleared the same way: a later success of its
     recovery's command path and scope (run, item, attempt, binding, package and perspective, where named). The operation
     id is an idempotency key, not part of the action, and a placeholder such as `<contract.json>` matches any value; a
     failed attempt before the success does not undo it. For a hook stop only a human decision that could resolve it
     breaks the match: one of the stop's own decision kind, or of a human-decision kind its recovery names, as a `human-decision` entry or as a
     `command` step whose command records one, such as `enforcement answer` (rulings AP2, AP5);
     an unrelated decision in between, such as the effect-limits configuration or the governing-inventory authorization,
     does not;
  3. its code is not in the always-defect set: `WORKER_BACKEND_CHANGED` and `GATE_RUNNER_CHANGED` (even when the
     in-run recovery covers them), any run restart (a recovery that starts a new run, a later `run discard`), every
     `VERIFY_RUNNER_CHANGED` (ruling AM4), every
     code the AUT-4 run-start preflight surfaces before item work (`run_preflight.PROBLEM_CODES`:
     `VERIFICATION_DECLARATION_MISSING`, `VERIFY_ARGV_UNBOUND`, `VERIFY_INTERPRETER_FORBIDDEN`, `ENV_ALLOW_INVALID`,
     `GATE_RUNNER_UNRESOLVED`, `GATE_RUNNER_HASH_DIFFERS`, `PROTECTED_PATHS_UNCOMMITTED`, `RUNNER_REPORT_UNSTRUCTURED`;
     plus `EFFECT_LIMITS_MISSING`, `INVALID_GATE_ENV_ALLOW`, `GATE_ENV_NOT_ALLOWED`, and an `EFFECT_BLOCKED` row that
     names no effect gate, which fails closed; an `EFFECT_BLOCKED` for a missing limit (`effect:limits-missing`) or a
     used-up one (`effect:limit-exhausted`) prints a human decision and classifies as that human approval
     (`effect-limits-approval` or `effect-limits-extension-approval`), and the concurrent-reviewer guard
     (`effect:scope-active`) is classified on its own: agent-recovered when the same dispatch later succeeds), which after
     run start is a late-prerequisite surprise by definition, and (ruling AL2) `TEST_INTEGRITY_BLOCKED` for a RED/GREEN
     contract mismatch (blocker `test-integrity:red-green-contract-mismatch`) and (ruling AL4) for a GREEN with no RED
     under the current contract ("Linked versioned RED proof required.", blocker `test-integrity:linked-red-missing`):
     once the implementation is committed only a manufactured RED can meet either; by ruling AM4 also a proof binding
     field that differs from the approved contract (`test-integrity:proof-binding-differs`) and a legacy RED that cannot
     be relabeled (`test-integrity:legacy-red`); by ruling AN2 also the reducer's "Versioned RED baseline required."
     (`test-integrity:red-baseline-missing`) and "Retained RED baseline differs from the original eligible proof."
     (`test-integrity:retained-red-baseline-differs`). A `TEST_INTEGRITY_BLOCKED` row without blocker IDs fails closed.

  The report lists each agent-recovered stop with its code and the command that resolved it (`resolved_by`). A human
  refusal is agent-recovered when the same action (below) later succeeds and no decision record resolves it.
- Defect: every other stop. Its kind is `fixed-limit`, `hook-deadlock`, `late-prerequisite`, `opaque-error` (no
  recovery, or only `run inspect`) or `run-restart` (a new run or a discarded run, including `PLAN_STALE` without a
  human re-specification before it). A `WORKER_BACKEND_CHANGED` or `GATE_RUNNER_CHANGED` stop is a defect whether or not
  the agent clears it.

`scripts/autonomy_acceptance_report.py --root R --run-id X --approval-limits <json> --output <json>` lists every stop
with its class and code, counts human approvals per item, and passes only for a delivered run (a successful
`delivery record`, else `pr complete`) with zero defects and no item above its limit. An undelivered run gets a
`run-undelivered` defect (`RUN_UNDELIVERED`, ruling AP7): an AUT-10 pass means the run reached delivery autonomously. A stop that names no run, outside that pre-start rule, is listed with `unattributed: true`. An item with no limit entry (and no `"*"`) is allowed none; run-level approvals count under `(run)`.

## Evidence rules

- Every CLI invocation lands as its own measurement row. A refusal is never dropped on write, and a success that follows
  a refusal under a reused operation ID is a separate row, so a recovery chain can complete. Repeated successes under
  one ID are still written once.
- A measurement names its run from `--run-id`, the result, the run in a refusal's details (for example an attempt),
  then the run of the binding or attempt it names. A `host attach` row carries its run inside `--file`: it is attributed
  from that file's `run_id`, else from the run of the binding the file names, when the file is a readable regular JSON
  object of at most 64 KiB; otherwise it is left as it was. A relative path is read only when the row records the
  command's `cwd`. The file is read as it is when the report runs, not as it was when the command ran, so keep acceptance
  input files unchanged after use. A stop that still names no run is attributed to the run only when
  both hold: the control root holds exactly one run, and the stop precedes that run's start row. It is then classified by
  the normal rules (agent-recovered only when its printed recovery's command later succeeded; no recovery is an
  `opaque-error`; always-defect codes stay defects). A stop that names no run after the run's start (a command refused
  before it read the input naming the run) is also the run's when its printed recovery is agent-recovered by a success
  under the same operation id that names the run; it is listed once. Every other stop that names no run is listed under `unattributed`
  and fails the report unless it is a human approval. Use one control root per acceptance run: any other run in the root's state also counts as a restart.
- Hook blocks and advisories are recorded under the session's control root, including the adapter's own limits and a
  failing helper. Nothing is recorded, and no root created, when no root resolves: check transcripts for hook output.
- A `settings-change` recovery inside a hard bound is the agent's own recovery: the rerun succeeding clears the stop.
  A limit at its hard bound, or with only an override, stays a defect or a human approval.
- `host_prompts_ignored` lists each reviewer dispatch whose host text DevFlow ignored: `kind` `prompt` (a supplied
  `prompt`) or `task` (free text in task facts, with the replaced `fields`), plus the invocation id, scope and sha256,
  never the text. A disclosure: it does not change the verdict. An `unavailable` row means the state was unreadable.
- A second run started in the root, a discarded run, and any restart without a human specification approval before it
  are `run-restart` defects; with one they are listed under `deviations`.
- Human approvals are the journal's decision records, counted once each under the record's own item. Run-level
  decisions (specification, governing-document approval, reviewer authorization, governing-inventory authorization,
  effect-limits configuration and extension, limit override, gate change and delivery) count under `(run)`.
- Task 27 checks: pre-flight and argument-parse refusals are never recorded, so scan the transcript for them; the
  approval limits need `"*"` and `"(run)"`.
- Matching (AI1). A decision record carries its kind, subject (the finding, question, repository, observation or
  proposal hash, or limit it names; the run when none), item, and journal order. Events carry no clock, so a record is as
  old as the successful command row that committed it: the row names its own `operation_id` and every journal id it committed
  (`journal_operation_ids`, which covers ids a command derives, such as `document approve`); a record with no such row resolves nothing. A human
  refusal is resolved by the earliest later record of its own kind with an equal subject (a refusal that names no subject
  takes a record of the same kind and item). Nothing else resolves it: not an earlier record, not another subject, not an
  unrelated human command. Otherwise it is agent-recovered when the same action (same command, run, item, attempt,
  binding, phase, target, perspective, package, finding, proposal and limit) later succeeds, else a `late-prerequisite`
  defect. A refusal is never counted; the record that resolved it is.
- Recorded approvals: specification approval (`spec.approved`; a re-approval after a specification change is another decision), governing-document approval (`document.approved`), each
  reviewer authorization, each protected repository's inventory authorization, each effect-limits configuration (a second
  configuration is a second decision), protected-change approvals (`approve-protected-change` and `build test-change approve`), waivers, PR review human decisions (external-finding decisions and a finding owner's decision, both under `(run)`), run-scoped limit
  overrides, amend-item approvals, gate-change approvals and reviewer question answers (under the question's item, else `(run)`; an answer counts
  only with independent user authority, ruling AM5). A record with
  no human actor (and, where the reducer demands it, user-message provenance) never counts. A `material: false` answer
  without that authority is material for the RED/GREEN contract and RED freshness (AL3, AL5), as before AL3. Two records collapse only when
  they are the same journal event. An unanswered question in a delivered run is a defect. `(run)` is 3 plus one for each
  protected repository, plus 1 for the effect limits (and one for each later change), plus any governing-document
  approvals, limit overrides, gate-change approvals, effect-limit extensions and item-less per-item decisions the run declares.
- Delivery approvals are derived, not recorded: each successful `delivery record` (else `pr complete`, never both for one
  outcome) is one `delivery-approval` under `(run)`, marked `evidence: derived-from-delivery-record`, never a defect.
  The operator confirms in the transcript that a person chose the delivery outcome before that call.
- An unattributed stop fails the report even if it looks recovered.
- The report reads the root's state: a state that cannot be read, or that does not hold the run, is a `run-restart` defect
  (`detail: state-unreadable` or `run-absent`). Run-level approvals ignore the item a refused command named, and the
  recorded subject keeps only scalar ids, never free text or recovery entries.
- Run the acceptance report before any storage maintenance or compaction on the control root. Archiving keeps a
  finished run in state, but a run whose archived detail cannot be read reports `state-unreadable` and fails.
