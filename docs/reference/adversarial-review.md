# Adversarial review orchestration (development)

The approved [implementation plan](../superpowers/plans/2026-11-05-adversarial-review-repair.md)
extends the merged [Python enforcement foundation](python-enforcement.md).
This repository implements policy/risk, implementation-contract prerequisites, specialist dispatch, selected-scope coverage gates, standalone review, explicit bounded repair and local outcome summaries. Final validation and independent assessment are recorded with the change; installed older releases retain their shipped capabilities.

New workflow runs declare `devflow.adversarial-review/v1` with shared enforcement.
Existing stored runs retain their original contract. Explicit adoption requires
an exact current run version, actual user-message authorization and no active or
uncertain attempt, tool/model worker or repair. Adoption preserves spending and
history and invalidates affected assessments/acceptance. Unknown selected versions
block; opaque historical extension fields do not select a new contract.

Substantive item/branch requirements include code and test perspectives. Missing,
stale or unknown risk conservatively requires architecture and security too.
Architecture triggers include interfaces/boundaries, data/migrations, dependencies,
cross-component and operational design. Security triggers include trust/auth,
permissions, sensitive data/secrets, external input, dependencies and execution
surface. Lightweight classification needs positive scope evidence and a reason
with evidence for each exemption. A documentation filename alone proves nothing.
Branch risk confirmation will occur in the existing independent branch round;
a recorded candidate is not independently confirmed or a passing assessment.

Policy/source/scope/specification/contract/question bindings identify risk facts.
Changing risk invalidates reserved decisions without resetting attempts or budgets.
These deterministic records neither launch a model nor authorize repairs. No model
mapping has been added and no existing provider eligibility rule has been relaxed.

Optional developer commands are `review adopt` and `review assess-risk`, each with
`--root`, `--run-id`, `--input`, `--operation-id` and optional `--expected-version`.
Adoption input contains `approved`, `actor_id`, `run_id`, exact `state_version`,
and `provenance` with `kind: user-message` and the actual message `ref`.
Risk input contains `scope` and `risk`. Risk schema 1 binds `review_bindings` and
contains classification, scope evidence, recognized triggers, and per-perspective
applicability/reason/evidence. Unknown facts require coverage rather than a guessed
exemption. Commands are idempotent; an operation ID cannot be reused for another
request. User/reviewer references remain local coordination metadata.

Plugin users continue through conversational workflow setup; these developer
records do not require shell variables, manual plugin paths or direct Python setup.

## Derived implementation contracts and configured checks

For current-policy work, derive a scoped contract from approved specification
requirements or actual user decisions before worker dispatch. Record observable
behaviors, invariants, non-goals, interfaces and cited neighboring behavior at risk.
A contract is derived metadata; it grants no new business authority. Missing or
conflicting authority creates a pending question with its actual text. Changing
intended behavior under the same authority requires a recorded user decision or
approved amendment. Source, contract and answer changes stale dependent rationale.

`review contract` and `review rationale` use the mutation flags above. Contract
input includes `scope` (`role: item`, `item_id`), `source_identity`, `behaviors`
with `id`, `text`, `authority_refs`, and explicit `invariants`, `non_goals`,
`interfaces` lists. Cite requirements as `spec:<approved-hash>#<requirement-id>`.
Record `neighboring` cases with reason, evidence and targets, or an explicit
`neighboring_disposition` with reason and evidence. Neighbouring targets must be
run by this item's own verifier (plan targets or `build extend-tests`); a
dependency's own behaviour is not a neighbour unless this item changes it, and
its tests stay that dependency's evidence. Behaviour targets follow the same
rule. `review contract` still records a contract naming other targets
(behaviour or neighbouring), with a receipt `advisories` entry naming them and
the fixes; a test review of it is refused as contract-side
(`CONTRACT_TARGET_UNVERIFIED`): renew the contract (after `build extend-tests`,
prove RED and GREEN under the extension first). `review contract --input` takes the bare record, not
`{run_id, record}`. `checks` can reference existing
configured gate IDs; contracts cannot introduce commands. Rationale records name
the finding, current scope/source/contract, observed failure, evidence, cause
(`confirmed` or `hypothesis`), correction and causal explanation.

`review prerequisites --root … --run-id … --input scope.json` reads current facts.
Missing/stale contracts, unresolved questions, neighboring-case rationale, current
GREEN and configured `pre_review: true` gate proofs block accepted review.
Unconfigured syntax/type/lint checks are reported as unconfigured. A diagnostic
scope may inspect missing prerequisites without claiming an accepted pass. Accepted specialist reports also enforce these prerequisites; diagnostic completion
remains distinct from a passing assessment.

A review package's `checks_hash` binds only the configured checks its scope sees: the `pre_review: true` gates, and
for an item review only those whose `item_ids` name the item or name none (branch and acceptance see every pre-review
gate of the run); each gate's configuration and proof, not the run-wide `config_hash` a reconfigure restamps on an
unchanged gate's proof. Configuring or rerunning any other gate (not pre-review, or another item's) leaves recorded reviews
current. A package bound before this rule, to every gate's configuration and proof, is still compared in that form while
that value is current. A specialist call that no review records yet supersedes a
recorded review of its perspective only while it can still be recorded: an allowed, dispatched call under the actor the
role allows. A refused dispatch, or a call under an actor the one-actor-per-role rule refuses, never does.

Configured checks execute only their recorded argv, with a durable tool claim,
live source/protection/question checks immediately before launch, and retained
raw byte reports. They do not create synthetic work items or model invocations.
A replayed or uncertain tool claim never authorizes another process. Reconcile
stopped workers before retrying under a fresh identity; do not refund spent work.
Selected contracts and causal rationales are mandatory bounded worker context.

## Test-quality assessment

A current-policy passing test perspective must include `test_quality`: exact
`contract_binding`, explicit `limitations`, and one behavior record for each
contract behavior (include `item_id` in branch assessments). Cite independent
rule/decision authority, explain the oracle, map each assertion location and
locked input path to executed targets, and describe plausible incorrect behavior
with its actual relevant assertion RED and corrected GREEN proof IDs. Cover
selected neighboring targets. An implementation-output snapshot is insufficient
oracle authority. Setup/import failures, skips, missing targets or an unrelated
assertion do not demonstrate discrimination. Existing actual defect regressions
can supply this evidence; blanket mutation runs are not required.

The optional developer helper `execute_challenge` executes caller-authorized
verification in disposable copies of explicitly selected source and locked
fixture/test/config inputs. Literal changes require an exact unique preimage;
oracle mutation, escapes, symlinks, no-op changes and stale hashes are rejected.
Baseline and wrong-variant reports retain bounded raw bytes; timeouts/unavailable
reports and surviving relevant alternatives never count as detection. Output
must be outside the reviewed checkout. This is supplementary diagnostic evidence,
not an accepted workflow proof or command authorization. Test code remains trusted
project code; the copy is not an operating-system sandbox. Automated orchestration
and durable challenge admission are later integration work. See the owned runnable
[challenge example](../examples/challenge_demo.py).

Structural validation cannot prove that an English rule or test is correct.
Independent reviewers must judge oracle authority, actual failure relevance,
mocked boundaries and disclosed limitations; missing business intent requires the
actual user answer rather than a guessed assertion.

## Fixed reviewer briefs

DevFlow owns the reviewer prompt (AUT-8). The Task section of every workflow and
acceptance reviewer turn is the fixed brief for its role and perspective in
`definitions/reviewer-briefs.json`, followed by DevFlow's own rules (the
specialist report rule, or the acceptance output and raw-JSON rules) and, for a
nested Codex reviewer, the inline review input. The brief tells the reviewer to
judge the package independently, oracle authority included; the package's
`report_contract` still governs every field. For the run's workflow and
acceptance reviewers (`review dispatch`, `review drive` reviewer settings and
`host model-run` on a reviewer binding) a host `prompt` never reaches the
reviewer, and neither does free text in task facts: `required_output` is
replaced by DevFlow's fixed text, and `evidence_refs`, `scope` and `task_id` keep
only reference shapes: a relative path of filename-like segments (optionally
`:line` or `:line-line`) or `<kind>:<id>` with a kind DevFlow issues (such as
`plan`, `item`, `requirements`, `spec`, `package`, `finding`, `gate`); a
replaced `task_id` becomes a hash of itself, so its routing lineage is kept. When either is supplied, the result and the
receipt record `host_prompt_ignored` or `host_task_ignored` (sha256 and the
replaced fields) only, never the text; `review dispatch` output adds a
`HOST_PROMPT_IGNORED` or `HOST_TASK_TEXT_IGNORED` advisory, and the acceptance
report lists the dispatch under `host_prompts_ignored`. Interactive delegation
builds the reviewer's `worker_input` the same way, but the host spawns that
reviewer, so DevFlow cannot enforce what it is told. Standalone
`review next --session` (outside a run, not AUT-8 evidence) still takes the
host's `prompt`. The receipt records the brief's id and sha256
(`reviewer_brief`). An invocation recorded before this change replays its stored
receipt unchanged. If `review.reviewer_prompt_max_bytes` is too small for the
fixed text plus its headers (for a nested reviewer, the inline input plus the
larger of that and the brief budget), dispatch refuses `REVIEWER_BRIEF_OVER_LIMIT` before any reservation,
naming the setting and the bytes it needs; the brief is never truncated.

After `review record` refuses a report on a mechanical field and names the
expected value (`ORACLE_REVIEW_REQUIRED`, `REVIEW_REPORT_INVALID`), the
redispatch input names the refused report's invocation in `correction_of`
instead of relaying the value. DevFlow reloads that receipt's output,
revalidates it exactly as `review record` does (recording nothing), and appends
its own correction note (the field, the rule and the expected value) to the
fixed brief; the receipt records `review_correction` (the invocation, code,
field and the expected value's sha256). A `correction_of` that names no such
refusal of this perspective and package refuses `REVIEW_CORRECTION_UNAVAILABLE`
before any effect. This covers item, branch and acceptance reviews; a PR package
always fails closed with `REVIEW_CORRECTION_UNAVAILABLE`, because `review record`
revalidation does not apply to PR reviews. A non-nested reviewer whose scoped
brief does not fit the setting still refuses `NATIVE_CONTEXT_OVERFLOW`; on a
review dispatch its recovery says the ignored prompt cannot be shortened.

## Actual specialist dispatch

Each perspective is one command: `review dispatch --root … --run-id … --input …
--operation-id …`, with no `host attach` step for the reviewer. The input names the
reviewer scope (`role` item, branch, pr or acceptance, the exact `package_hash`, the
explicit `perspective` `code`, `test`, `architecture` or `security`, and `item_id`
for an item), the `invocation_id`, a known finite `estimated_cost` and an
optional finite `timeout_seconds`. `prompt` is not an input: a supplied one is
ignored (see [fixed reviewer briefs](#fixed-reviewer-briefs)). DevFlow creates the
reviewer binding itself, atomically, under the run's current reviewer
authorization (the one recorded, or the `review_authorization_hash` named; its
host unless `host` is given). The binding and session ids are derived from the
run, scope, perspective and invocation. The actor id is the reviewer actor the run
already bound to that role and perspective when one is recorded, else one derived from the run, role and perspective
only (never the package or item), so a re-review after a package change and every item's reviewer of that
perspective record under the one actor `review record` allows. The binding is marked
`created_by: devflow-dispatch`; the result names it in `reviewer_binding`, whose
`actor_id` is the one `review record` takes. It passes the same attach checks as
a host-attached one and grants nothing more: independence comes from the dispatch
receipts (actual invocation, observed model, scope and usage). Without a recorded
authorization the dispatch is refused (`NO_VALIDATED_PERMITTED_MODEL`, naming
`review authorize-model`) and no binding is created; every other refusal stays. A
re-dispatch of the same invocation (after `STALE_STATE`, say) reuses its binding,
and a new invocation gets a binding and session of its own, so no `HOST_CONFLICT`
arises. A scope field that is missing is refused with `REVIEW_MODEL_BLOCKED` naming
it (`field`), and a derived binding found detached is refused with `STALE_BINDING`
(`derived: true`); both recoveries rerun `review dispatch` (the second under a new
`invocation_id`), never `host attach`. A binding whose actor is not the role's established one (an older derived
binding, or a hand-attached reviewer) is refused with `REVIEWER_ROLE_IDENTITY_CONFLICT` before any worker starts or
effect attempt is spent; its recovery, there and at `review record`, is a new dispatch by reviewer scope under a new
`invocation_id`. A `host attach` file cannot set
`created_by` or `created_for_invocation`: the CLI drops them. Input naming an
attached `binding_id` and `revision` instead keeps working. An explicit `diagnostic: true` permits inspection of
missing prerequisites; it never grants a passing assessment. Ordinary requirement
acceptance retains its independent acceptance role and ordinary execution path.

Substantive specialist work requires the eligible `deep-reasoning` profile with
supported high effort. Configured eligible entry order expresses preference,
including architecture/security; names do not imply model strength. An actually
current positive lightweight assessment can use `fast-analysis` for code/test.
Explicit model allowlists, pins and cost limits remain effective. Profile/effort
restrictions cannot silently downgrade substantive review. Advisory candidates
retain their unvalidated status and cannot provide compliant coverage. Missing
mappings, capabilities, observation or required prices remain explicit blockers.
No shipped mapping or parent-session model is changed by this feature.

Native execution uses existing model budgets, owner leases and backends. In-process
host bridges use the same specialist selection and actual scope/observation
receipts; prepared JSON or CLI assertions cannot mint trusted observations.
Receipts keep requested/resolved/observed settings, capability validation, actual
invocation reference, package/perspective/risk/source bindings and observed usage
separate. Each perspective needs a distinct actor and actual invocation. Selected
specialist facts are mandatory bounded worker context.

Claims precede execution and are checked again immediately before invoke/spawn.
Exact completed retries return historical facts without another backend call.
An uncertain call blocks replacement until actual stopped-worker reconciliation.
Known prelaunch failures release only their own unlaunched claim, retain the spent
attempt and store a non-dispatched receipt; they do not fabricate a model call or
refund budgets. Failures identify a resumable next action. The same content-bound coverage predicates protect workflow, exact PR, host
completion and selected-policy session gates.

## Content-bound reports and effective coverage

Each current-policy package binds policy, risk, source, questions, derived intent,
raw execution and configured-check facts. Reviewers receive a mandatory immutable
artifact with full repository snapshots/diffs, selected current proof and contract
records, raw evidence references and a versioned `report_contract`. Prompts carry
its exact reference rather than silently truncating the package. Raw report refs
are relative to `review_input.evidence_root`. The context artifact limit is the effective `context.artifact_max_bytes` (32 MiB by default);
unavailable/oversized required inputs block review. Review remains scoped to the
explicit package; a standalone assessment cannot satisfy workflow acceptance.

The `report_contract` states the rules its validators enforce: omit `item_id` outside an item package,
`test_quality.contract_binding` is required, and each incorrect behavior's `target_ids` may cite only targets its own
behavior's assertions assert. A test-perspective report that breaks one is refused (`TEST_QUALITY_BLOCKED`, or
`ADVERSARIAL_REVIEW_BLOCKED` for `item_id`) naming the report `field` (for example
`test_quality.behaviors[B8].incorrect_behaviors[0].target_ids`) and the `rule`; the recovery dispatches the perspective
again with that rule, since the recorded report must be the reviewer's actual output.

An acceptance review's findings become open findings (ruling AT1). One closes only through a later acceptance review on
the current source that returns `resolved` for it in `closure_dispositions` (an acceptance package lists it in
`closure_required` once a correction is proposed), followed by `close-finding`, or through a person's recorded decision;
a branch or item review never closes, rejects or defers it (`enforcement finding-disposition` refuses
`FINDING_INDEX_BLOCKED` naming the `finding_id` and the rule). On an enforced run its recovery is only a later
acceptance review, printed as the full chain: `enforcement propose-fix` (only while the finding has no fix recorded on
the current source), `review package --role acceptance`, `review dispatch`, `review record`, then
`enforcement close-finding` (or `enforcement finding-disposition` when that review rejected or deferred it). `run
resolve-finding` is refused there; an unenforced run also offers the person's `run resolve-finding`. A later review that reuses a finding ID for a different finding is refused
naming that `finding_id`, and its recovery dispatches again asking for a new ID. Acceptance findings pass the same named
shape checks as item findings before they are recorded.

A passing report identifies its `review_input_ref` artifact ID and every exact
`reviewed_inputs` row (`repo_id`, `path`). Whole and scoped packages include dirty
tracked and untracked changes with repository identity. The controller binds stage,
perspective, actor, invocation and package. Native and actual in-process host
transports seal normalized structured report content; recording different content
under a genuine model invocation is rejected. Interactive host workers put the
review in the `review` field of their ordinary worker report. A non-JSON or
incomplete output does not become an accepted judgment.

Effective coverage uses the latest current assessment per perspective. One broad
report cannot cover several independent perspectives; omitted roles, mismatched
settings/actors/invocations, stale source/contract/policy/questions, failed checks
or missing oracle approval block progression. A newer real review output awaiting
a valid report also prevents an old pass from remaining effective. Diagnostic
invocations cannot be relabeled as accepted passes. Pure journal replay performs
these same checks without reading live files or invoking models; live gates add
current repository/input liveness checks. Scope checks share package reads rather
than repeating them for every perspective.

The code perspective in the existing whole-scope branch, PR or session round
confirms risk with exact `risk_confirmation.assessment_hash`, disposition
`confirmed`, `conservative` or `raise`, reason and package evidence. A raise names
additional required perspectives; it makes that bound scope substantive and
requires strong code/test settings. It cannot reset spending or lower coverage.
Positive lightweight item exemptions advance only to independent whole-scope risk
confirmation. Requirement acceptance keeps its separate role and shared current
prerequisites. Item, branch, acceptance and exact-head PR results remain distinct.

Findings cite ID/severity, repository-relative evidence location, evidence refs,
failure scenario, impact and requested correction or actual question. Critical
and important findings remain durable obligations after a later passing report;
only an authorized independent disposition can resolve them. Deferred minors need
a visible reason. Reports cannot resolve/waive their own findings or replace an
existing identity with another obligation. A finding's identity covers every
reported key except `status`; on a PR package with the hosted-text envelope it also
excludes DevFlow's `source_tags`, and the reviewer's `human_decision` is dropped.
Findings first recorded on an earlier package keep their original identity, so
re-reporting such an ID from an enveloped package is refused when the earlier
report carried `human_decision` or `source_tags` (fail closed); report it under a
new ID. A finding is external only when DevFlow marked it: its package carries the
envelope, or its ID is in the run's `external_finding_packages`. Newly reported findings are outputs;
unchanged packaged input obligations remain valid, while changed/deleted inputs
invalidate the assessment. Business questions become actual pending clarification
records. A claimed corrected defect requires different bound baseline/correction
source identities; unchanged source is not correction evidence.

The read-only optional developer command `review coverage --root … --run-id …
--input scope.json` returns missing perspectives, blockers, disagreements and
compact effective review references. Scope contains `role` and optional `item_id`.
`review record` accepts `--model-invocation-id` for the actual transport receipt.
See [report shape](../examples/adversarial-report.json); its placeholder identities
are illustrative and cannot serve as verification or approval evidence.

Workflow report admission retains optional `blockers` and `reviewed_files` without
dropping, sorting or rewriting them. Each blocker has nonempty string `reason`
and `next_action`; extra fields remain intact. Reviewed files are nonempty path
strings, preserved in their reported order, and do not replace `reviewed_inputs`.
Supplied arrays are copied independently; absence and empty arrays retain their
existing meanings. The actual-output semantic seal is unchanged and still refuses
changed nonempty fields. Matching nonpassing reports remain nonpassing. This
producer correction does not rewrite historical decisions or authorize admission
of a changed old report. See [exact field handling](../../skills/review-work/REFERENCE.md#sealed-report-fields)
and the [illustrative blocked report](../examples/sealed-review-report.json).


## Finding lineage and dispositions

The finding index keeps every original ID, finding hash, provenance, severity,
affected item, required perspective and obligation. Similar text does not prove
that reports describe the same failure. An existing independent report may supply
`finding_equivalences` with exact current member hashes, the same observed failure
and correction, reason and evidence refs. `finding_partitions` can separate a
previous group while retaining every member. These are optional fields in an
already-required review, not an additional model stage. Newly reported findings
can be grouped by a later required report that has their exact admitted hashes.
Unresolved reviewer disagreements or business questions prevent consolidation.

The optional developer commands `enforcement consolidate-findings`,
`split-findings`, `finding-disposition`, and `close-canonical` accept `--root`,
`--operation-id`, and `--input`; the input contains `run_id` and `record`.
Consolidation selects `review_id`, `equivalence_id`, `member_ids` and optionally an
existing `canonical_id`. Splitting selects `review_id`, `partition_id` and
`canonical_id`. A disposition selects `review_id`, `disposition_id`, `finding_id`.
Canonical closure selects `canonical_id` and `member_closures`, each using the
ordinary finding closure shape (`finding_id` plus actual `review_ids`). All members
are validated before any status changes. Exact retries return recorded results.
Live producers check actual source, protected inputs and current review packages;
historical replay performs no filesystem or provider observations.

`enforcement import-finding` makes an open finding from another control root live
in this run. Its `record` binds `source_root`, `source_run_id`,
`source_journal_head`, `finding_id`, the exact `finding_hash` and `severity`. The
producer reads the quiescent store-v2 source without a lock, write handle or
migration, and the event embeds the exact source finding and binding, so replay
never reads the source. It refuses a changed hash, severity or journal head
(`FINDING_IMPORT_HASH_MISMATCH`, `FINDING_IMPORT_SEVERITY_MISMATCH`,
`FINDING_IMPORT_SOURCE_HEAD_CHANGED`), an id already in the run
(`FINDING_IMPORT_DUPLICATE`), a resolved, waived or parked source finding
(`FINDING_IMPORT_SOURCE_NOT_OPEN`), a missing, non-store, unreadable or busy
source (`FINDING_IMPORT_SOURCE_UNAVAILABLE`) and a source root that is the
destination, an alias of it or overlaps it (`FINDING_IMPORT_BLOCKED`). Both roots
are compared after `~` expansion and resolution, and also by filesystem identity, so
a case-only spelling on a case-insensitive filesystem counts as the same directory.
The command takes `--source-root`, which must equal `record.source_root` exactly.
`--root` is expanded and resolved and used in that canonical form throughout, and
both roots are known before anything is opened: the request file passed with
`--input` is resolved once (`~` expanded), must lie outside both, and exactly that
path is read, once, and used as checked. These checks
run before the global binding read, so a refused import reads, locks and measures
neither root. An imported
business question becomes a fresh pending `finding:<id>` clarification that blocks
closure until answered; no source answer is imported. The imported finding is open with its
original item scope, provenance and obligations plus `import_binding`; status,
resolution, dispositions, waivers, reviews, proofs and counters are never imported.
It closes only through `close-finding` with a distinct review recorded in this run.

Grouping does not close obligations or clear spending, cycles or no-progress
history. Every item needs its own current applicable proof and each required
perspective needs a distinct independent actual invocation. Current-policy
resolution/rejection needs compliant model evidence and sealed non-diagnostic
output, even when the report requests changes elsewhere. A rejected finding needs
actual approved authority; only nonmandatory minor/info findings can be deferred
without user waiver. Resolved, rejected, deferred and waived remain distinct.
Only proof-backed independently resolved obligations enter verified repair
progress. Waivers, new IDs, grouping and splitting never create verified progress.
See the illustrative [lineage request](../examples/finding-lineage.json).


## Standalone selected-scope review

Ask the harness to review an explicit base-to-head range or the current working
tree, and choose an output location outside the repository. No registered project,
specification, plan or workflow root is required. The harness must resolve the
selected mode and scope explicitly; it never guesses a comparison branch. Session
creation preserves repository settings and source and never posts to GitHub.

Committed ranges pin both SHAs and exclude dirty, staged and untracked changes.
Working-tree mode binds actual HEAD, index entries, tracked content and untracked
files. The external owned snapshot contains exact selected bytes and executable
modes, plus range and staged diffs. Snapshot creation uses Git plumbing without
project filters/hooks; source hashing performs no project command execution.
Symlinks/submodules are explicitly unsupported and block rather than disappearing.
A selected snapshot is bounded by `review.standalone_snapshot_max_bytes` (32 MiB by default; the refusal names the setting); the existing session manifest limit is
4 MiB, including protection preimages. Oversized manifests block before creating
the session database. A failed initial snapshot may remain externally; preserve
it and choose a fresh output rather than overwriting uncertain artifacts.

Selected `AGENTS.md` files and explicit `governing_paths` retain hashes. Full
organization discovery is unavailable here and is disclosed as a limitation.
Supply actual user intent or authority refs; missing business authority remains
a limitation and disputed intended outcomes produce real questions. The immutable
review copy initially protects every selected file. It is not authorization to
edit the user's checkout, change protected inputs or run project verification.

`review start` selects scope only. Status/next/report reads never invoke a model or
project check. Explicit `review next --execute` invokes an independent read-only
specialist through the existing native adapters, shared model policy, prerequisite
checks and finite explicitly authorized effect budget. Request `diagnostic: true`
for investigation without complete prerequisites; such work never grants a pass.
Empty shipped mappings produce resumable blocked output before constructing a
backend. Explicit model preferences retain strict eligibility, supported effort,
model restrictions and finite price/cost constraints; unavailable prices block.
The transport's observed settings and sealed structured output are recorded before
report ingestion. Exact retries reuse that output and cannot dispatch again.

`review report` returns `pass`, `changes-requested`, `needs-clarification`, or
`blocked`, actual coverage, questions, limitations and active workers. A pass needs
all applicable current independent perspectives and prerequisite evidence. A
positively exempt lightweight prose change still needs whole-scope independent
risk confirmation. Missing discrimination in substantive read-only review is
reported without pretending that a regression/mutation experiment ran. Standalone
results always return `workflow_acceptance: false`.

After interruption, `review recover` requires OS-observed coordinator absence, the
same exclusive lease and an exact user-message attestation identifying the stopped
worker and all children. It records reconciliation without relaunch/refund.
Report-only sessions cannot authorize writers. Explicit bounded repair requires a
current editable-scope proposal and separate actual user authorization. Legacy primitive session manifests
remain readable. [Optional developer commands](../developer-cli.md#standalone-review)
and [start request](../examples/standalone-review.json) show the interface.


## Bounded orchestration state

`devflow.review-orchestration/v1` is an explicit opt-in policy, separate from the
legacy one-shot repair policy. Configuration binds enabled status, finite attempt,
elapsed, estimated spending and no-progress limits, and the exact existing shared
`effect_policy_hash`. Actual user-message authorization names the policy hash.
Selecting the review policy or reading status never enables the loop. Existing
repair cycles, spending and the earliest repair/effect clock survive configuration.
An explicit monotonic extension retains cycle identities and the elapsed clock;
idle waiting cycles may extend, while active/uncertain effects or claimed actions
must be reconciled first. Work and probe attempt limits stay in the shared effect
policy; orchestration cannot refund either category.

The pure next-action reducer returns `kind`, scoped findings/item, `input_hash`,
`reason_code`, `required_evidence` and `executed: false`. It orders actual questions
and current intent, relevant assertion RED, fix rationale, implementation, configured
cheap checks, linked current GREEN, exact package, independent required reviews,
constituent closure, progress and the distinct final workflow/session gates.
A completed implementer receipt still leads to verification. Review-only findings
are actionable without a failed hardening gate. Unknown affected workflow items
need explicit mapping rather than an invented item. Original required perspectives
and verifier applicability still control closure, including individual resolution
in a report that requests changes elsewhere.

Cycles pin their item even after an individual finding closes. Claims bind exact
predecessor inputs; recorded results reference existing actual proofs, invocations,
packages or dispositions. Descriptors and bookkeeping are not execution receipts.
Uncertain actions/effects request reconciliation. Recorded missing tool/model/price
blockers remain visible until explicit retry or input renewal; retries never reset
limits. Pending business questions include the actual question text, even alongside
an elapsed-limit blocker. A material answer still requires the governing amendment.

Progress counts independently proof-backed original obligations and positive
required-check facts. Aliases, new operation IDs, receipt timestamps, unrelated
source changes, waivers/rejections/deferrals and regressing checks do not count as
improvement. A fully assessed cycle may retain unresolved rework; it cannot claim
successful completion. Required final workflow stages and exact PR-head checks
remain independent. The explicit bounded driver executes these steps; status and hooks do not
secretly run it.

Optional developer configuration uses `repair configure` with a wrapper containing
`policy`, `now_ms`, and `authorization`; ordinary legacy policy JSON retains its
one-shot meaning. Session events use `orchestration-configure` and the same record.
Subsequent shared transitions are `begin-cycle`, `claim-action`, `record-action`,
`finish-cycle`, `block`, `clear-blocker`, and `extend`, prefixed `orchestration-` in
session events or `domain.repair.orchestration-` in workflow journals. Workflow
`repair status`, host/resume views and session `review next` expose descriptors.
Legacy `repair next` does not run an upgraded loop; it requests `repair run`. [Policy shape](../examples/review-orchestration.json) is illustrative only.


## Bounded live execution

For an explicitly selected orchestration policy, `repair run` advances at most
1–100 actions per call. The persisted attempt, elapsed, spending and no-progress
limits also apply. Supply the actual implementer, separate specialist identities,
verifier argv/input paths/targets, rationale evidence and workflow repository
base/head manifests. Findings never supply executable commands. Missing native
eligibility or configuration returns a blocker or host handoff; the driver does
not invent a worker, model receipt, passing proof or delivery decision.

An actual relevant RED precedes implementation. Known failed GREEN assertion
results can start bounded rework while preserving the original baseline and
contract. Setup/import errors and unexplained failures stay blocked. Fresh GREEN,
cheap configured checks, full packages and actual independent required reports
precede constituent closure. Current active item candidates can receive oracle
review before their proof-bound passing item result. Branch, acceptance,
integration and selected exact-head PR gates remain separate.

Known failed steps retain a blocker. An explicit request with `resume: true`
retries against current inputs without refunding limits. An uncertain launch has
`executed: null`; it is never reported as zero work. Repeating an operation returns
its retained result. Unknown workers require actual worker reconciliation first;
`repair recover` then observes the original driver absent under its exclusive
lease and requires exact user worker-stop attestation. A retained actual verifier
proof or completed worker may be recovered without rerunning it. Missing results
remain unproven. Competing drivers share one subject lease in both workflow store
formats and standalone SQLite.

Standalone review remains report-only until an actual fix request authorizes an
exact editable working-tree proposal. `review repair-proposal` captures source,
original intent and governing/test protection preimages for a named implementer;
`review authorize-repair` binds actual user-message authorization to that complete
proposal hash. Changed scope requires a fresh proposal. This preserves existing
budgets, findings and elapsed clocks. `review next --execute` advances one driver
action when orchestration is selected; otherwise it retains standalone specialist
execution. Review never counts as workflow acceptance.

`build extend-tests` admits supplemental regression input files and target IDs for
a selected workflow item or standalone contract. It captures actual file/link
bindings, preserves every original input/target and locks earlier additions.
Renew the current attempt/answers binding after retry; changes to approved intent
still use clarification/amendment. Added test metadata alone does not invent a
business-rule question. Supplemental bytes, contracts and review packages must
remain current. Original protected files still require their existing change
process. An extension that names `requested_by_finding` (a recorded open
review finding of the item) on a retried, test-only attempt may pair its GREEN
with the prior passed attempt's RED (`red_source.lineage:
reviewer-requested-lineage`); see the [build guide](../../skills/build-work/GUIDE.md#a-test-a-reviewer-requested).
The finding closes only through a later same-perspective review. A report cannot close a finding it originated; later independent
assessment is required. [Developer command examples](../developer-cli.md#bounded-review-and-repair).


## Reuse and local outcomes

`review summary` reads only the selected run/session metadata. It does not dispatch,
load source/package bodies, fetch provider telemetry or infer production incidents.
It reports unique canonical actionable findings (requested correction/question
with recorded evidence), raw constituent dispositions, duplicate aliases,
perspective/severity counts, confirmed/unresolved findings, repair cycles,
recorded no-progress stops, current blocking questions and recorded reuse.
Confirmed findings have resolved evidence or an original non-diagnostic completed
model assessment; an unvalidated user report is separately actionable.

`review_wall_ms` is the earliest-start/latest-finish span of retained review
invocations; `summed_invocation_ms` adds their intervals. Overlap therefore does
not add to wall span. Workflow and session native producers retain their actual
launch/result timestamps; historical missing measurements remain unknown.
`observed_cost`, `estimated_reserved_cost` and token totals distinguish actual
measurements from reservations. Missing cost/usage/timing reports expose explicit
`unknown_measurements` and partial `known_subtotals`; missing cost never becomes
zero. Prelaunch blocked receipts are attempts, not completed model invocations.
Uncertain invocations retain an unknown measurement count. Measurements describe
the selected recorded scope and do not establish improved defect rates or speed.

`confirmed_escaped_defects` is unknown without an explicit later report.
`review escaped-defect` records a user-confirmed, evidence-linked report referring
to an actual retained original review, including after completion. The immutable
entry requires an ID, original `review_id`, external/local `report_ref`,
`confirmed: true`, and actual user-message provenance. Equal report references
count once. This is report bookkeeping and grants no repair, acceptance or delivery
authority. It does not independently observe production or contact another system.

`review reuse` records the exact original assessment/receipt and checked bindings,
never a new execution or additional coverage. The pure `review_reuse` validator
requires the same current package, original independent invocation, eligible
observed model/effort, policy/risk, approved requirements/contract, dependency
inputs, question answers and applicable proofs. Live command callers also check
source/protections and the exact named original review's retained phase evidence,
even if a newer assessment holds that seat. Changed/unknown inputs require renewal. PR reuse is declined;
its separate fresh exact-head/status checks remain required. No cross-package or
cross-head inheritance is added. Existing exact invocation retries return their
original receipt without relaunch; a returned historical receipt alone is not a
current pass. Final integration/acceptance gates remain independent.

Current-policy material answers must name a changed authority hash and its actual approval; an earlier approval of the question’s original contract is insufficient. No-progress stop records survive explicit resume and policy extensions, so summary counts do not disappear when a blocker clears.

Current-policy standalone review artifacts include the complete original user review contract and its exact hash, alongside derived implementation contracts. Reviewers can compare the asserted oracle with actual user intent. Missing or altered original-authority bodies invalidate the package; a recomputed package hash cannot substitute controller-authored intent. Historical pre-policy packages retain their original contract.


## Final dispatch and repair safeguards

Workflow, standalone and interactive specialists validate the exact published
full-input artifact after configuration and immediately before dispatch, then
again before report admission. Receipts retain both content-bound validation
facts for pure replay. An acknowledgment alone cannot prove intact input; changed
bytes block admission and are never silently republished after consumption.
Known completed transport remains actual executed work even when its report is
rejected. Standalone Codex configuration is compared with the selected provider,
model and effort before a turn starts. Known unlaunched rejections terminate their
claims without refund; exact retries return the retained failure. A failed spawn
or collection still requires stopped-worker reconciliation when launch is uncertain.

Independent perspectives assessing the same source consume one correction round,
not one round per reviewer. Diagnostic reports consume no correction rounds;
existing item, branch and acceptance limits remain in force. A passing report may
retain a nonmandatory minor/informational finding only with an explicit deferred
reason. It stays visible without becoming an open repair obligation. Mandatory,
important and critical obligations cannot use this shortcut; deferral is not
verified progress.

Required configured `pre_review: true` gates can drive code-item repair even
without review findings. Supply explicit `item_ids` naming existing items in the
gate's repository; absent, duplicate, malformed or cross-repository mappings
block automatic scope selection. The driver observes the actual configured
command first. Only a current known failed command/report can bind a gate cause
and rationale (`gate:<id>`), worker authorization and the actual RED/correction/
GREEN/independent-review sequence. Missing tools, setup failures and unknown
outcomes are blockers, not invented findings. A still-failing cheap check retains
its blocker for explicit diagnosis/retry; it does not silently dispatch another
writer. Non-code repair uses the existing kind-specific producer handoff; final
workflow gates remain separate. Existing typed evidence alone does not satisfy
the new test-quality requirement for actual assertion discrimination.

Summaries use the shared native usage normalizer, including supported nested
aggregate token fields and explicit zeros. Unknown executed state remains null
on exact replay; it never becomes a false claim that no work occurred.

Standalone Git root identity uses canonical physical paths rather than raw Git
path spelling. Equivalent Windows separators or root aliases are accepted;
subdirectories remain invalid. Working-tree modes honor Git `core.filemode` and
staged executable modes. Ignored filesystem access bits do not invent changes.

## Human-authorized observed reviewer route

A workflow may explicitly select a content-hashed human authorization for one named provider/model at `deep-reasoning`/`high`, with listed review roles/perspectives, run/spec/review-policy binding and `suitability: unvalidated`. This is a distinct eligibility basis, `human-authorized-observed/v1`; it keeps `capability_validated: false`. It is never a released suitability mapping, model-evaluation result or passing review. Missing backing revision metadata stays unknown. The old default route remains fail-closed.

Claude reports the model it used but not its effective effort. A Claude proposal therefore also discloses `effort_declared: true` and `mapping_validated: false`, and its receipts use the separate basis `human-authorized-declared/v1`: `observed` keeps the reported provider/model with `effort: null`, `observation_source` is `declared` and `declared` records the launched provider/model/effort with `evidence_class: declared`. The model must still match exactly. A declared receipt satisfies a substantive perspective only when its declared effort meets the review policy `substantive_effort` (refused with `DECLARED_EFFORT_INSUFFICIENT`), and it can never be presented as observed: the basis is bound to the authorization and observed checks reject it. `review summary` (`evidence_class`, `reviewer_evidence` counts), host briefs (`reviewer_evidence` declared/observed counts; rows stay in the bound context artifact), gate status and `stats trace` (`model_evidence`) show the declared class apart from observed evidence, using the same labels: `observed`, `declared`, `unobserved` (a trusted label without an observed effort, such as pre-GATE-8 Claude receipts) and `unknown`. Traces of runs without declared receipts are unchanged. Observed Codex receipts are unchanged. A Claude authorization recorded before the disclosure existed still replays but no longer admits a reviewer; prepare a new proposal.

Native dispatch, configuration, completion, report admission and current coverage/reuse check the exact selected authorization. Receipts bind actual trusted settings, package inputs and native lineage. Revocation does not erase or refund a completed call, but prevents its report from counting. Renewed consent has a new identity and cannot relabel an old invocation. Existing allowlists, model pins, spending/effect/context limits, actors, perspective coverage, test oracles and PR exact-head gates remain. Generic portable receipt commands cannot mint this basis.

Acceptance keeps its ordinary role and stage. If acceptance is included in a run's authorization history, an absent/revoked receipt cannot fall through its historical optional-receipt path. Standalone sessions, repair and implementation workers remain outside this permission. Both storage formats retain immutable approval/revocation events; old events never gain consent on replay. See [developer commands](../developer-cli.md#run-scoped-reviewer-consent-records).

For opted-in acceptance, an actual native receipt is mandatory for either the explicitly selected authorized route or a subsequently selected released-validated route. A versioned acceptance-output seal binds every requirement verdict/citation; overall pass cannot include NOT MET or CANNOT VERIFY. The acceptance payload must equal the retained independent requirements. Under review policy v1 every acceptance, opted in or not, needs its recorded native receipt bound to the record's actor, package and invocation; the requirement verdicts and output seal stay opt-in. Ordinary historical hashes remain unchanged.

Human consent excludes known attached agents, detached reviewer identities and recorded implementers/reviewers. Reviewer actor history is retained; a consent actor cannot later attach as a reviewer. Authorized native calls need an explicit positive context-byte budget before any reservation or launch. Readiness output and prepared delivery manifests include conditional `reviewer_models` provenance for unvalidated reviews, so the delivery decision exposes suitability and unknown revision metadata.

## Live native phase provenance

Current admission, reuse, coverage and completion require the retained phase
artifact in addition to the sealed report and current model/input facts. The
[native contract](../native-models.md#live-phase-evidence) defines trusted-root
selection, legacy compatibility, historical replay and failure recovery.

PR record validation stays pure during journal replay. Live PR completion and finding lineage/disposition transitions check the actual receipt at use and append; idempotent responses cannot substitute incoming receipt metadata. Latest acceptance selection precedes live eligibility. See the native contract above.

Cached review use follows the [shared live guard](../native-models.md#shared-live-evidence-guard); terminal host delivery rechecks its reviews.
