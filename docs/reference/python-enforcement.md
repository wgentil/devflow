# Python enforcement foundation (development branch)

This is an opt-in development foundation for the approved Python enforcement
contract. Existing runs retain their original behavior unless explicitly adopted.
The [implementation plan](../superpowers/plans/2026-11-04-python-enforcement.md)
tracks the foundation. The [review companion](adversarial-review.md) implements specialist/standalone review and explicit bounded repair through these shared records. Standalone execution, review and completion primitives are available here.

## Action boundaries and compatibility

Explicit adoption selects `protocol: devflow.python-enforcement/v1`. Older opaque
extension metadata does not select this contract; unknown versions in this namespace
cannot authorize new work. Adoption requires authorization against the exact run version and
no active attempt, repair claim or active/uncertain effect. An existing selected
contract cannot be reset or downgraded through adoption. Existing evidence is
invalidated. Generic patches cannot replace adopted authority or spending history.

Shared checks cover affected attempts, code proof/result acceptance, host completion,
finding closure and delivery. Reducers repeat durable prerequisites, including
ordinary-attempt dependencies, completed-item exclusion and fresh-token requirements.
Live adapters inspect current files; historical replay validates bound records and
does not inspect today's repositories or contact providers. A replay receipt is
not authorization for a new effect. Final gates honor current blockers even when
the stage label is already `delivery`.

Actor strings and local provenance references are coordination metadata, not
cryptographic authentication of users, reviewers or native hosts. Tests use
explicitly synthetic authorization/reviewer identities and owned processes.

## Questions and user decisions

Questions and answers are versioned. An actual user-message reference and exact
question version are required. Unclassified specification impact is retained but
does not unblock work: `material` must be an explicit boolean. Material changes
remain blocked until the corresponding approved specification or standalone
contract binding is renewed. Worker prose, elapsed time and passing tests cannot
resolve business ambiguity.

Question scope propagates through declared dependencies; unknown scope blocks
shared work. Unaffected item tokens are preserved, while affected proof/review and
acceptance freshness is invalidated. A separate enforcement revision binds these
changes without renumbering independent attempts. Preparation must be renewed
when its journal/context binding changes. Diagnostic read-only assessments remain
recordable, and review packages include relevant questions and recorded answers.

## Runtime test evidence

Adopted code capture requires declared verification inputs/targets and a governing
protection inventory for every repository. Capture binds input bytes and file/link
identity, approved requirement authority, item contract, tool/report format,
question versions, actual source snapshots, protected-context receipts and raw logs.
Protected content is checked before and after execution. Changed protected context
requires a renewed linked contract rather than silent RED normalization.

Runtime RED/GREEN records remain `pending-review`. The existing independent review
round assesses actual linked proof IDs, unchanged inputs, authority and failure
relevance before derived evidence becomes semantically reviewed. No extra pre-test
model review is required. Eligible cross-run RED reuse retains the original evidence
and validated lineage. A changed approved item/specification cannot reuse an old
oracle approval. Result and gate checks revalidate declared inputs, including
ignored files that ordinary Git fingerprints omit.

Generic failure reports have unknown assertion phase. Supported versioned JSON
reports use `schema: devflow-test-report-v2` with per-test
`failure_phase: test-assertion`; independent failure relevance remains necessary.
Import, discovery, setup, teardown, timeout, skip and missing-target outcomes do
not establish a relevant assertion failure. Exit status alone is insufficient.

## Protection, closure and acceptance

Inventories explicitly name individual files or symlinks from governing context.
Directory/special-file entries are rejected rather than implying recursive coverage.
Git path names are literal. Observations compare commit, index and worktree,
retaining preimages, types and link values. Confined symlinks also bind resolved
referent bytes and link chains, including ignored targets. External targets and
unsupported referent types block until protection scope is corrected. A baseline cannot be reset to remove
its protection. Exact-change proposals, actual user approval and independent
review are separate records; another edit needs another applicable authorization.

Compact receipts bind inventory, retained baseline and exact observed content.
Normal proof/acceptance receipts contain hashes rather than embedded preimages.
Pure receipt validation can replay original evidence after files change; current
live authorization still rechecks actual bytes. Relevant protection dispositions
are loaded without hydrating unrelated review packages. Detection does not revert
user edits or prevent arbitrary shell writes.

An implementer's correction is a candidate, not resolution. Closure requires current
review bindings and an independent disposition covering all consolidated obligations.
Proof applicability must explicitly map the supplied proof IDs to those obligations.
Proofs must belong to the applicable current item attempt and sufficient proof kind;
code proof additionally needs independent oracle acceptance. Execution-inapplicable
closure requires explicit independent evidence. Unresolved disagreements and missing
required perspectives block closure. One invocation cannot impersonate several
required reviewers. Closure can aggregate `review_ids` from distinct required perspectives. Every
disposition binds the finding contract and all consolidated obligations.

A completed request-changes assessment may resolve one finding while others remain
open. Non-waivable findings and affected pending business questions cannot be
waived. Waived work is not verified repair. Public closure rechecks current source,
protected context and actual review inputs; an old proof cannot close work after
its protected verification context changes. Perspective labels may be retained on
reports; this does not supply specialist dispatch. Effective workflow assessments
are the latest current report for each scope/role/perspective. A current block in
any effective perspective prevents advancing; an old pass cannot hide it. Reducers
repeat invocation uniqueness, perspective/actor and correction-limit validation.

Adopted requirement acceptance uses schema version 2 and binds the package, source
and executed protection receipts into its identity. Durable reducers check current
proof/review prerequisites. Delivery preparation, verification, recording and its
reducer honor the final gate rather than the stage label alone. Live final gates
also detect protected ignored-file edits. Typed non-code execution uses the same
durable execution claims, source observations and protected-context receipts.
Infrastructure apply consumes its exact authorization when claimed; renaming an
operation cannot reuse that authorization.

## Refusal recovery

Every refusal from a command, the action policy or the host hook carries `blocker_ids`
(a nonempty list naming what caused it, for example
`contract:IMPLEMENTATION_CONTRACT_MISSING_OR_STALE` or `limit:context.brief_max_bytes`) and
`recovery` (a nonempty list of entries). The existing error keys stay; the new keys are
additive. An entry is one of:

- `{"kind": "command", "cli": "devflow", "argv": [...], "inputs": {...}}`: run this command;
  `inputs` names each file or value the agent must write first.
- `{"kind": "human-decision", "decision": <name>, "argv": [...]}`: a person decides, then the
  agent runs `argv` to record it. Decisions are `specification-approval`,
  `reviewer-authorization`, `external-finding-decision`, `waiver-provenance`,
  `waiver-independence`, `waiver-severity`, `protected-change-approval`,
  `limit-override-approval`, `amend-item-approval`, `effect-limits-extension-approval` (a person
  extends a used-up effect limit with `enforcement extend-effects`), `gate-change-approval` (an enforced run's
  `harden configure` after the first one, with another `config_hash`), `delivery-approval`,
  `document-approval` (a person approves the exact proposed governing-document change),
  `repair-limit-reached` (a repair attempt, time or cost limit stops the run: its policy is frozen once repair has started, so the
  person finishes by hand or starts a new run with its own `repair configure`),
  `restore-release-files` (a person restores or removes the listed release files) and
  `release-refresh-approval` (a person accepts the listed in-place edits as the new baseline).
  `recovery.DECISIONS` is the only registry of these kinds.
- `{"kind": "settings-change", "file": "docs/devflow-settings.json", "key": "limits.<name>",
  "value": <int or bool>, "then": [...]}`: commit the setting, then run `then`.

A limit refusal whose source is `hard-bound` gets no settings-change entry, because no
setting raises a hard bound; its entry re-runs the refused command with a smaller input.
A human-decision entry carries `then`, the command to run after the decision; the one exception is `repair-limit-reached`, whose `then` is null because no command in the same run can clear it. A decision lists at most 8 entries; when more blockers exist the last entry says how many and names `run inspect`. A refusal that already held a string `recovery` keeps it as `recovery_hint`. The recovery
is built from the refusal's details alone: hook paths never read settings or raise to
attach it. The Claude adapter prints the blocker IDs and one line per entry on stderr.

### Coverage

`tests/test_refusal_sites.py` scans the helper and adapter sources for every refusal code
(`WorkflowError('<CODE>'`, wrapper functions that forward a code, native error kinds, hook
decisions with status `block`, and the preflight problem codes) and fails on any code that has no
builder in `recovery.RECOVERY` or no entry in `recovery.BLOCKER_FIELDS`. Every builder returns at
least one entry that the CLI parser accepts, and no entry reruns the refused command unchanged: a
rerun lists the `inputs` that must differ (the input file to correct, or the argument to supply).
A step that only reads (`run status`, `host check`, `state verify`, a dry run) or that starts a new run never hands back
to the refused command: its `then` is `null` (the note says what to decide) or the refused command for the new run id. Every
`<placeholder>` in `argv` or `then` is named in `inputs` with where its value comes from, and no template token reaches the
output. A refusal whose recovery is a person's decision names it and the command that follows (`then`).

Blocked repair, goal-handoff and model-validation decisions (`status` or `kind` `blocked` with a `reason_code`) carry
`blocker_ids`, `blockers` and `recovery` the same way; a repair policy limit (`ATTEMPT_LIMIT`, `TIME_LIMIT`, `SPEND_LIMIT`)
asks for the `repair-limit-reached` decision, with no `then`, and never a settings change or an approval.

`BLOCKER_FIELDS` maps each code to the details keys that hold its blocker identifiers, so the
blockers are specific: `GATE_RUNNER_CHANGED` names one `gate-runner:<gate_id>` per changed gate,
`PROTECTED_CHANGE_BLOCKED` the `protected-path:<path>` entries and the `observation:<hash>`,
`TEST_INTEGRITY_BLOCKED` the `proof-field:<field>` and `item:<id>`. A code with no such keys is named
`<scope>:<CODE>`.

Most input and state refusals are built from a few families in `recovery_catalog.py`: fix the
named input file and run the command again; supply a missing argument; run the command that creates
what is missing (`run start`, `plan validate`, `repo register`, `host attach`) and then the refused
command; reconcile an uncertain effect; or take the named human decision. The codes in
`recovery.INTERNAL_INVARIANTS` (`CORRUPT_STATE`, `CORRUPT_STORAGE`, `INVALID_STORED_RECORD` and
the like) signal a store defect rather than a bad input: their recovery is the read-only
`state verify` and `run inspect`, never a retry. Only the trailing entry of a capped list is
`run inspect` for any other code.

## Dispatch, budgets and recovery

Native and interactive work dispatch reserve finite known cost/attempt allowances
before preparation, bind the exact attachment/actor/revision and work/package scope,
and recheck source, question context, policy and elapsed time immediately before
launch. Reviewers cannot reserve implementation work. Diagnostic reviewer claims
remain possible with pending questions. Exact retries do not launch replacements.
Native invocation timeout is capped by the remaining elapsed allowance.

A completed transport with partial work remains blocked for work acceptance without
leaving a fictitious uncertain worker. Genuine transport uncertainty retains its
reservation. Generic transitions cannot fabricate bound native completion; lifecycle
times and observed spending cannot move backward. Claims do not expire by age.
An operation rename or failed launch does not refund allowance.

Policy extension requires exact predecessor policy, nondecreasing finite limits,
actual user authorization/reason/message provenance and reconciled/terminal workers.
It retains the original elapsed-time start and all spending/attempt history. Cost
reservations are estimates, not provider billing caps. Work-dispatch budgeting is
implemented for work and model-validation probes. `max_attempts` counts model
work; `max_probe_attempts` separately counts probes (default zero). Both draw from
the same `max_estimated_cost` and `max_elapsed_ms`, including reserved or higher observed
cost. There is no automatic conversion of provider token usage into currency.
Selected-profile probes require an explicit estimate and operation ID; the
optional developer `host model-probe` flags are `--estimated-cost` and
`--operation-id`. Handoff preflight accepts `probe_estimated_cost`. Exact retries
reuse retained results without constructing another backend.

A caller-supplied assertion that an OS worker stopped is insufficient for
reconciliation. A recorded adapter termination observation is required. Recovery checks that the
recorded local coordinator process is absent and requires an exact user-message
attestation that its workers and children have stopped. Process absence alone
does not prove remote termination. Native, tool and standalone reconciliation
retain spending/history and never declare successful work or relaunch a worker.
No distributed exactly-once or provider cancellation guarantee is claimed.

## Standalone persistence

A standalone session uses a separate SQLite file outside the declared repositories,
with versioned finite JSON, a content-bound review contract, compare-and-swap versions
and individual operation receipts. Initialization accepts scope and contract only;
it cannot preload reviews, claims or termination evidence. No fake workflow, plan or
specification is created. Questions/answers bind `contract_hash`; workflow records
continue to use `spec_hash`.

`amend-review-contract` preserves the original reviewed repository scope and requires
actual user approval of the exact replacement request and predecessor hash. It
invalidates dependent evidence while retaining raw execution facts. Material answers
remain blocked until that approval matches. Contract corruption fails closed.

Manifest bodies are limited to 4 MiB. Failed/corrupt initialization is preserved for
explicit recovery. Cooperating helpers use real SQLite transactions; two actual
competing processes cannot spend one allowance twice. Status reads launch no workers.
Standalone primitives capture actual bounded RED/GREEN subprocesses with retained
raw logs in a sibling artifact directory outside reviewed repositories. Independent
review validates exact proof pairs, oracle authority and applicability. Immediate
pre-command checks prevent launches after newly recorded questions. Producer-only
execution/proof transitions require the actual live capture context; generic
session events cannot clear an execution or manufacture an OS observation. A report-only
session can complete as assessed; verified repair additionally requires explicit
user repair authorization, a distinct implementer, current passing independent
review and applicable reviewed proof. Required perspectives need a distinct-actor
assignment covering each perspective, rather than an aggregate actor count. It does not supply specialist orchestration.

## Optional developer interfaces

The helper's `enforcement` group offers `decide`, `adopt`, `question`, `answer`,
`propose-fix`, `close-finding`, `configure-effects`, `extend-effects`, `claim`,
`effect-transition`, `observe-source`, `protect-inventory`, `reconcile-tool`,
`propose-protected-change` and `approve-protected-change`. When another registered
repository proposes an identical protected-change observation, its `repo_id` joins
the retained proposal's `repo_ids`; approval must name a proposing repository, and
a repository's receipt is accepted only when that repository is listed on the proposal.
Membership is reducer-owned: a proposal record that supplies `repo_ids` is refused, so a
repository joins only through its own proposal. The command records `proposal_version: 2`;
other versions are refused. Workflow-journal proposals without a version were written before
membership existed and replay as before: the latest proposing repository replaces the earlier one.
A new workflow proposal without `proposal_version: 2` is refused with `PROPOSAL_VERSION_REQUIRED`
by the shared append guard, whatever path submits it.

An approved protected change stays approved after it is committed. `approve-protected-change`
and every review recording command (run review, PR review, session review) store a
`protected_content_hash` taken from the retained proposal: a digest of the inventory hash and, for each
protected path, its type, sha256, executable bit, symlink target and referent. A deleted path and a
newly created path both change it. A record covers a current observation when its `observation_hash`
is equal (the earlier rule), or when its recorded content hash equals the hash of the current
observation and every protected path's `HEAD` blob equals its worktree content (including mode and
symlink target) with no unmerged index stage. On a live check a file also counts as committed when
its worktree bytes differ from the `HEAD` blob only by git's own end-of-line conversion: CRLF where
the blob has LF, no `filter`, `ident` or `working-tree-encoding` attribute on the path,
`git hash-object --path` of the observed bytes giving the committed object id, and `git status`
reporting the path unmodified (for example a CRLF checkout under `core.autocrlf=true`). Replay
reads no repository and compares bytes only. Records written before this release carry no
content hash and match only by `observation_hash`, so they replay unchanged and a commit still
invalidates them. A review package records `protected_content_hashes` when a protected change is pending. Only
protected-disposition acceptance reads it: the independent review of the protected change stays valid
while those hashes match and the approved content is committed unchanged, so editing an unprotected
file or committing the approved change does not invalidate it. No general review currency check reads
it: an item, branch or acceptance code review goes stale on any commit, edit or untracked file as before.
A content match also requires the record's retained proposal to list the repository and share its
baseline, and the index to hold exactly the committed blob and mode for each path. A deleted path needs
no index entry. Any change to protected content, or an unmerged stage, still refuses with
`PROTECTED_CHANGE_BLOCKED`, whose recovery lists the order: propose the protected change again, prepare a review package and
record the independent review that disposes the proposed observation, then approve it.

Workflow actions take `--root` and `--input`; mutations require explicit
`--operation-id` and may use `--expected-version`. `decide` reads persisted state;
it is diagnostic, not an effect-launch receipt. Mutation output identifies the
transition and bindings using `transition_hash`, not a hash/hydration of all review
history. `subject_state_version` identifies the run version; the command envelope's
`state_version` identifies the current journal version; `journal_version` retains
the original transition position on replay.

Adoption input contains `run_id` and `authorization` with `approved: true`,
`actor_id`, `run_id` and exact run `state_version`. Other workflow mutations contain
`run_id` and `record`. Questions need `id`, `text`, `scope` (known item IDs, or null
for unknown impact), `source_identity` and `spec_hash`. Answers need `id`,
`question_version`, `answer`, `actor_id`, `spec_hash`, explicit boolean `material`
to unblock work, and `provenance` with `kind: user-message` and actual message `ref`.

Protection inventory capture requires exact governing-inventory approval. The acceptance report counts it as one human approval under `(run)` for each protected repository, derived from the run's `protected_inventories` ([autonomy acceptance](autonomy-acceptance.md)). Proposals
capture actual current observations; approval names `repo_id`, `observation_hash`,
reason and user-message provenance. `extend-effects` names `previous_policy_hash`,
a complete replacement `policy` and actual authorization. These developer records
are not automatic adoption or authenticated host acceptance.

`session-init --session PATH --input FILE` accepts `id`, explicit `repositories`,
`source_identity` and optional object `review_contract`.
`session-status --session PATH` reads the manifest.
`session-event --session PATH --input FILE --expected-version N --operation-id ID`
records an `action` and `record`. Session questions/answers use the returned
`review_contract_hash` as `contract_hash`. Amendment supplies
`previous_contract_hash`, replacement `review_contract`, and authorization with
its exact `contract_hash`, reason, actor and user-message provenance.

Exercise public-command fixtures with the ordinary developer runner:
`python3 -m unittest discover -s tests -p test_enforcement_integration.py -v`.
No production control roots, paid provider probes, merge or release are needed.
Plugin onboarding remains conversational; these are optional developer interfaces.


`session-protect-inventory`, `session-verify`, `session-prepare`, `session-review`,
`session-complete` and `session-reconcile` take `--session` and `--operation-id`.
Verify, review, inventory and reconcile also take `--input`. Verification input
names `phase` and optional positive `timeout_seconds` (default: the effective `build.verify_timeout_seconds`, 900; a larger explicit value needs a raised limit); the command, targets and
inputs come from the approved session contract. Preparation and completion take
no input file. `session-event` records exact `authorize-session-repair` approval
before repair work; recording a candidate alone does not authorize repair.
See [owned fixture examples](../examples/python-enforcement.md).

Code and typed tool verification accept an optional `--operation-id`. For adopted
runs, durable tool claims precede execution, block conflicting work and bind the
actual coordinator, attempt, source, decisions and protected context. Exact
completed retries return retained evidence. Uncertain executions require recovery.
An unrelated journal change may retry the evidence commit after current-scope
checks; it never reruns the process. Question DTOs are bounded and reject imported
answers/history; reopening requires `expected_question_version`. Historical
answers remain in audit storage but do not accumulate in current prompt bindings.


Standalone diagnostic packages bind raw protected-change observations so the
independent disposition can be recorded before an approval receipt exists. Those
observations do not authorize execution or verified completion. Exact user
approval plus current independent disposition remains necessary at those strict
boundaries. New findings start open; a report cannot import resolution, waiver or duplicate
authority. New findings are assessment output and do not invalidate their own
report; changed packaged input obligations still invalidate freshness.
Native reconciliation live transactions require the adapter-held recovery lease
and repeat OS coordinator absence checks; historical reducers make no live reads.

The companion now adds [standalone selected-scope native review](adversarial-review.md#standalone-selected-scope-review); primitive manifests retain compatibility. Read-only defaults, exact source identity and independent output remain enforced.

Current review-policy material answers require an actually changed approved authority hash. An older approval of the question’s original contract cannot authorize a new material change. Explicit later escaped-defect/reuse bookkeeping may append metadata after completion; it never reopens execution or delivery authority.
