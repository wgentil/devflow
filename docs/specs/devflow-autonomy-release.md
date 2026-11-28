# DevFlow autonomy release: run unattended except for human approvals

Mode: new

## Diagrams

### Every stop in a run is either a human approval or a defect

```mermaid
flowchart TD
    Start[Agent starts or resumes a run] --> Pre[Run-start and plan-validation preflight, including the gate and verify dry check]
    Pre -->|prerequisite missing| Fix[Refusal names the field and the exact recovery command]
    Fix --> Pre
    Pre --> Item[Item work: contract, RED, GREEN]
    Item -->|host re-pin or gate runner reconfigure| Recover[Recover in place with a recorded event]
    Recover --> Item
    Item --> Review[Review phase: same-harness reviewers by default]
    Review --> Decide{Needs a human?}
    Decide -->|approval, waiver, finding decision, amend-item, limit raise| Human[Human approval stop]
    Human --> Item
    Decide -->|no| Next{More items?}
    Next -->|yes| Item
    Next -->|no| Deliver[Delivery: human approval]
    Item -.->|fixed limit, deadlock, late surprise, opaque error, run restart| Defect[Non-approval stop = release defect, counted by the autonomy test]
```

## AUT-1: Every size, time and count limit is configurable from one setting

Each limit that can stop a run has exactly one default in one place. At 184bbe0 these limits are: the context brief budget, which has two defaults today (20,000 bytes for prepare-context and the run context commands, 65,536 bytes for host and hook briefs) that collapse into one; the hook wire bound of 8,192 bytes with a 768-byte reserve; the Claude adapter input and output cap of 65,536 bytes and its 8-second helper timeout; the 5-second lifecycle worker deadline; the 1 MiB repository read cap for specification pairs, governing documents and context sources; the 1 MiB ingest per-file cap; the 256 KiB review record cap; the 32 MiB context artifact cap; the 20,000-byte specialist prompt cap; the 262,144-byte reviewer prompt cap; the 300-second reviewer invoke timeout; the 900-second build verify timeout; the gate timeout (900 seconds by default, 1 to 1,200 seconds per gate); and the 1,000 ms SQLite busy timeout. The per-unit untrusted-envelope overhead counts against the brief budget. Projects set limits in a committed project settings file, so a change is an ordinary reviewed commit and needs no further approval. A run-scoped override above the project value needs a human approval recorded with its actor. Each limit also has a hard upper bound in DevFlow (for example, the reviewer prompt cannot exceed what the model accepts) that no setting can exceed. A refusal caused by a limit names the limit, the measured value, the effective value, its source (default, project setting or run override) and the setting that changes it.

Provenance: derived

Acceptance criteria:
- A single limits definition lists every limit with its default and hard upper bound; no other module hard-codes these values (checked by a test that scans for the literals)
- The two current brief budget defaults (DEFAULT_HOST_CONTEXT_MAX_BYTES of 65,536 and the 20,000-byte literals in lifecycle hooks, context preparation, task views and the run command) collapse into one registered default used by every brief path
- Limits are read from a committed project settings file; changing a value there needs no DevFlow approval
- A run-scoped override above the project value is refused without a recorded human approval, and accepted with one
- A value above a limit's hard upper bound is refused wherever it is set
- Run status shows each effective limit and its source
- Every limit refusal includes reason code, limit name, measured value, effective value, source and setting name, including the read-limit refusals (SPEC_PAIR_OVER_LIMIT, CONTEXT_SOURCE_OVER_LIMIT, INGEST_FILE_TOO_LARGE and INVALID_GOVERNING_DOCS over the read limit) and HOOK_OUTPUT_OVERFLOW
- A project whose brief exceeds the registered default (for example about 43 KB against today's 20,000-byte prepare-context default, and about 80 KB against today's 65,536-byte host brief default) passes on both the prepare-context path and the host hook path after raising the brief budget in project settings, with no source edit and no plugin hand-patch

Sources:
- skills/workflow/scripts/workflow_lib/context_budget.py@184bbe0:10-10
- skills/workflow/scripts/workflow_lib/lifecycle_hooks.py@184bbe0:196-196
- skills/workflow/scripts/workflow_lib/lifecycle_hooks.py@184bbe0:207-208
- skills/workflow/scripts/workflow_lib/context_preparation.py@184bbe0:127-128
- skills/workflow/scripts/workflow_lib/task_views.py@184bbe0:131-131
- skills/workflow/scripts/workflow_lib/task_views.py@184bbe0:243-243
- skills/workflow/scripts/run.py@184bbe0:244-262
- skills/workflow/scripts/workflow_lib/host_hook.py@184bbe0:104-114
- skills/workflow/scripts/workflow_lib/lifecycle_hooks.py@184bbe0:132-146
- skills/workflow/scripts/workflow_lib/lifecycle_hooks.py@184bbe0:186-186
- adapters/claude-code/hook.py@184bbe0:14-14
- adapters/claude-code/hook.py@184bbe0:37-38
- skills/workflow/scripts/workflow_lib/bounded_io.py@184bbe0:8-14
- skills/workflow/scripts/workflow_lib/ingestion.py@184bbe0:14-14
- skills/workflow/scripts/workflow_lib/ingestion.py@184bbe0:60-61
- skills/workflow/scripts/workflow_lib/repo_specs.py@184bbe0:86-86
- skills/workflow/scripts/workflow_lib/document_units.py@184bbe0:167-167
- skills/workflow/scripts/workflow_lib/governing_docs.py@184bbe0:111-113
- skills/workflow/scripts/workflow_lib/hardening.py@184bbe0:54-54
- skills/workflow/scripts/workflow_lib/journal_domains.py@184bbe0:671-672
- skills/workflow/scripts/workflow_lib/native_runtime.py@184bbe0:155-157
- skills/workflow/scripts/workflow_lib/native_runtime.py@184bbe0:334-335
- skills/workflow/scripts/workflow_lib/native_models.py@184bbe0:536-536
- skills/workflow/scripts/workflow_lib/native_models.py@184bbe0:577-577
- skills/workflow/scripts/commands/build.py@184bbe0:49-49
- skills/workflow/scripts/workflow_lib/session_models.py@184bbe0:186-186
- skills/workflow/scripts/workflow_lib/review_policy.py@184bbe0:27-27
- skills/workflow/scripts/workflow_lib/context_artifacts.py@184bbe0:14-14
- skills/workflow/scripts/workflow_lib/sqlite_store.py@184bbe0:191-191
- skills/workflow/scripts/workflow_lib/runs.py@184bbe0:172-185

## AUT-10: An autonomy acceptance test proves every stop is a human decision

The release ships a recorded acceptance run: a real multi-item project (at least three items with tests, review and delivery) driven end to end by an agent on a Claude host and on a Codex host. The Claude-host run includes the outstanding Phase 1 exit walkthrough (one item, Claude host, no Codex). Every stop is classified as a human approval or a defect. Human-approval stops stay human by design: specification approval, the per-run reviewer authorization (GATE-8), EXTERNAL_FINDING_HUMAN_DECISION for each finding from an enveloped PR package, waiver approvals (WAIVER_PROVENANCE_REQUIRED, WAIVER_INDEPENDENCE_REQUIRED), WAIVER_SEVERITY_FORBIDDEN for critical and important findings, protected-change approval, a run-scoped limit override, an approved run amend-item on an enforced run, and delivery. A WORKER_BACKEND_CHANGED or GATE_RUNNER_CHANGED stop that the in-run recovery covers, and any run restart, is a defect. The release passes only with zero defect stops; human approvals are counted and reported.

Provenance: authored

Acceptance criteria:
- Acceptance evidence lists every stop with its classification and reason code
- The stop taxonomy classifies as human approvals: specification approval, the GATE-8 per-run reviewer authorization, EXTERNAL_FINDING_HUMAN_DECISION, WAIVER_PROVENANCE_REQUIRED, WAIVER_INDEPENDENCE_REQUIRED, WAIVER_SEVERITY_FORBIDDEN, protected-change approval, run-scoped limit override, enforced-run amend-item approval and delivery
- Zero stops caused by fixed limits, hook deadlocks, late prerequisite surprises, opaque errors or run restarts, including WORKER_BACKEND_CHANGED and GATE_RUNNER_CHANGED stops that the in-run recovery covers
- The Claude-host acceptance run includes the outstanding Phase 1 exit walkthrough (one item, Claude host, no Codex)
- Human approval count per item is reported and does not exceed the count in the release notes
- The acceptance run is recorded on a commit whose platform CI passes on every job (AUT-12)

## AUT-11: Host and gate runner changes recover within the run

Two Phase 1 identity checks stop a run today and force a new run or a full re-proof. When the native host executable changes within a run (WORKER_BACKEND_CHANGED, for example after a Claude Code auto-update), DevFlow re-pins it in place and records a re-pin event with the old and new version and sha256. It does so only when the new host is at the same resolved path and passes every Phase 1 backend identity check (outside the project, the control root and registered repositories; not a shell or env wrapper; the script interpreter rules), so that only the version and sha256 differ. Any other change still stops with WORKER_BACKEND_CHANGED. When a gate runner changes (GATE_RUNNER_CHANGED) and harden configure is run again, DevFlow keeps the hardening proofs of gates whose runner identity and gate configuration are unchanged; only changed gates need new proof (user decision, 2026-11-27).

Provenance: authored

Acceptance criteria:
- A host executable that differs only in version and sha256, at the same resolved path and passing every backend identity check, is re-pinned within the run with a journaled re-pin event naming the path and the old and new version and sha256; later invocations in the run use the new identity
- The re-pin needs no new run and no hand-edit of run state
- A host whose resolved path changed, that resolves inside the project, control root or a registered repository, that is a shell or env wrapper, or whose script interpreter fails the interpreter rules is not re-pinned and still refuses with WORKER_BACKEND_CHANGED or the existing backend refusal
- Running harden configure again after GATE_RUNNER_CHANGED keeps the proofs of every gate whose runner path, runner sha256 and gate configuration are unchanged, and clears only the proofs of changed gates
- The GATE_RUNNER_CHANGED refusal names the changed gates and the exact harden configure command

## AUT-12: Phase 1 hardening works on native Windows

Windows is a supported platform, but the Phase 1 hardening was never run on native Windows. At 184bbe0 the platform CI fails on windows-latest (Python 3.11 and 3.x) and in the windows-legacy 3.11 job. The failures are in the Phase 1 tests for gate runner identity, build verify argv, relative and venv commands, worker isolation and the minimal subprocess environment, declared-effort reviewers, and the review driver and liveness corrections. This release fixes the code or the tests so that every Phase 1 guarantee holds on native Windows, without weakening any check on any platform. A Windows-only difference in behaviour is documented in docs/hosts.md or docs/windows-validation.md. The test-isolation fix that keeps tests from starting a real host CLI and from reading git history lands before this release (user decision, 2026-11-27).

Provenance: authored

Acceptance criteria:
- Every platform CI job passes on the release commit: ubuntu-latest, macos-latest and windows-latest on Python 3.11 and 3.x, both windows-legacy jobs, claude-plugin-windows and undefined-names
- No Phase 1 test is skipped, removed or weakened on Windows; a test made Windows-aware asserts the Windows equivalent (Scripts and .exe paths, PATHEXT, drive and case rules)
- No test starts a real claude or codex CLI, and the suite passes in a depth-1 checkout
- docs/windows-validation.md records the CI run and per-job results for the release commit

## AUT-2: The prompt hook never blocks the reply that would unblock it

UserPromptSubmit may refuse to inject context but must not block the user's prompt for a state the user or agent has to fix by talking to the agent: unapproved or stale specification, stale plan, context over budget, detached or mismatched binding. In those cases it lets the prompt through with an advisory that names the state and the recovery command, as Phase 1 already does for internal hook failures. Reference, scope and preparation refusals (HOOK_REFERENCE_INVALID, CONTEXT_SCOPE_CHANGED, CONTEXT_PREPARATION_STALE) keep blocking. Enforcement stays where it is today: mutating helper commands (run next, build verify, review, delivery) keep refusing, and TaskCompleted keeps blocking. This requirement supersedes the Phase 1 test test_prompt_hook_authority_refusals_still_block for SPEC_NOT_APPROVED, CONTEXT_BUDGET_EXCEEDED and BINDING_DETACHED. That protected test changes only through an approved protected-test change (user decision, 2026-11-27).

Provenance: derived

Acceptance criteria:
- With an unapproved spec, a stale plan, a brief over budget or a detached binding, a prompt is delivered to the agent with an advisory naming the reason code and the recovery command
- test_prompt_hook_composition.test_prompt_hook_authority_refusals_still_block is changed only through a recorded, approved protected-test change; afterwards it asserts the advisory for SPEC_NOT_APPROVED, CONTEXT_BUDGET_EXCEEDED and BINDING_DETACHED and still asserts blocking for HOOK_REFERENCE_INVALID, CONTEXT_SCOPE_CHANGED and CONTEXT_PREPARATION_STALE
- A UserPromptSubmit helper failure from malformed or oversized helper output is advisory, like the existing internal-failure advisories
- The same states still make every mutating helper command refuse with the same reason codes as before
- TaskCompleted blocking behaviour is unchanged (existing TaskCompleted tests pass unmodified)
- Recovering from SPEC_NOT_APPROVED then PLAN_STALE then CONTEXT_BUDGET_EXCEEDED needs no terminal command outside the session

Sources:
- adapters/claude-code/hook.py@184bbe0:14-16
- adapters/claude-code/hook.py@184bbe0:38-47
- adapters/claude-code/hook.py@184bbe0:89-91
- skills/workflow/scripts/workflow_lib/host_hook.py@184bbe0:54-54
- skills/workflow/scripts/workflow_lib/host_hook.py@184bbe0:85-88
- skills/workflow/scripts/workflow_lib/repo_input_gate.py@184bbe0:18-18
- skills/workflow/scripts/workflow_lib/repo_input_gate.py@184bbe0:28-28
- skills/workflow/scripts/workflow_lib/context_preparation.py@184bbe0:151-151
- skills/workflow/scripts/workflow_lib/context_preparation.py@184bbe0:306-306
- tests/test_prompt_hook_composition.py@184bbe0:97-103
- tests/test_prompt_hook_composition.py@184bbe0:105-105

## AUT-3: Inline control envelopes carry references, not bodies

Hook and context control envelopes carry whole-collection references (name, record count, binding hash, and severity or status counts) for findings, fix rationales, reviewer evidence, artifacts and context values, and id-and-hash rows for work items and contracts, with full bodies in the verified context artifact. The inline envelope size does not grow with the number or length of findings. Consumers recompute the projection from the verified artifact and refuse on mismatch. Decisions, approvals, permissions and instructions stay inline. The Phase 1 collection projection (hook body references in the 0.3.21 candidate) already meets this requirement, so its remaining scope is verification only: the existing tests keep passing and the projection ships in a published release. No new projection code is written for it.

Provenance: derived

Acceptance criteria:
- tests/test_hook_control_collections.py test_current_correction_frame_with_rationales_fits, test_30_findings_30_rationales_fit and test_100_findings_100_rationales_fit pass: envelopes with 3, 30 and 100 findings fit the default hook output bound
- test_collection_tamper_reorder_missing_refuses passes: a missing, tampered, reordered or extra collection row, or a missing or corrupt artifact, refuses
- test_absent_collections_wire_bytes_unchanged passes: envelopes without findings are byte-identical to before
- tests/test_declared_effort_reviewers.py test_many_declared_reviews_keep_hook_control_bounded passes on the host hook path
- The release containing the projection is published (0.3.21 is an unreleased candidate at 184bbe0)

Sources:
- skills/workflow/scripts/workflow_lib/hook_envelopes.py@184bbe0:80-122
- skills/workflow/scripts/workflow_lib/hook_envelopes.py@184bbe0:142-183
- skills/workflow/scripts/workflow_lib/host_hook.py@184bbe0:104-114
- tests/test_hook_control_collections.py@184bbe0:425-435
- tests/test_hook_control_collections.py@184bbe0:456-456
- tests/test_hook_control_collections.py@184bbe0:505-505
- tests/test_declared_effort_reviewers.py@184bbe0:340-340
- docs/releases/v0.3.21.md@184bbe0:1-3
- docs/releases/v0.3.21.md@184bbe0:51-55

## AUT-4: RED prerequisites are checked when the plan is validated, not at first RED

Plan validation and run start check everything an item will need to record RED and GREEN under the run's policy, so missing prerequisites surface before item work instead of at first RED or at GREEN. Each item declares verification_inputs and verification_target_ids when the policy requires them. The configured runner's output is devflow-test-report-v2 rows with failure_phase, or JUnit failures that match the shipped or governing junit_assertion_markers. Protected-path changes are committed before item work. When the run starts, DevFlow dry-checks every gate command and every build verify command: argv binding of declared test paths, inline-interpreter refusal, env_allow, runner resolution and runner hash. Missing prerequisites are reported for all items at once, with the exact fix. A test-only amendment uses the existing build extend-tests command, which records its actor, may also declare the item's own missing test files and target IDs, and works with the attempt open. Any other plan change uses run amend-item, which becomes reachable on enforced runs under a recorded human approval, so a plan fix does not need a new run (user decision, 2026-11-27).

Provenance: derived

Acceptance criteria:
- Plan validation reports every item missing verification_inputs or verification_target_ids when the run policy requires them
- Run start (and setup ground-check) warns when a dry runner invocation emits neither devflow-test-report-v2 rows with failure_phase nor JUnit failures matching the shipped or governing junit_assertion_markers, citing the docs
- Run start dry-checks every gate command and every declared build verify command and reports, for all items at once, each VERIFY_ARGV_UNBOUND, VERIFY_INTERPRETER_FORBIDDEN, invalid or missing env_allow entry, GATE_RUNNER_UNRESOLVED and runner hash that differs from the configured one, each with the exact fix command
- Run start refuses while protected paths have uncommitted changes, naming the paths
- build extend-tests journals the actor who requested the amendment, accepts the item's own missing test files and target IDs as well as added ones, and succeeds with the attempt open
- run amend-item on an enforced run succeeds with a recorded human approval without discarding the run, and without that approval refuses with a recovery naming the approval to record
- Release notes and build docs describe the devflow-test-report-v2 and JUnit marker formats with a generic-to-v2 migration example and a recommended phase mapping (CI script exits never test-assertion), extending the existing build-work guide, reference and setup-and-usage text

Sources:
- skills/workflow/scripts/workflow_lib/plans.py@184bbe0:15-15
- skills/workflow/scripts/workflow_lib/test_integrity.py@184bbe0:6-27
- skills/workflow/scripts/workflow_lib/test_integrity.py@184bbe0:52-65
- skills/workflow/scripts/workflow_lib/evidence.py@184bbe0:150-201
- skills/workflow/scripts/workflow_lib/evidence.py@184bbe0:413-416
- skills/workflow/scripts/workflow_lib/hardening.py@184bbe0:13-37
- skills/workflow/scripts/workflow_lib/journal_domains.py@184bbe0:671-688
- skills/workflow/scripts/workflow_lib/enforcement_live.py@184bbe0:28-43
- skills/workflow/scripts/commands/build.py@184bbe0:28-35
- skills/workflow/scripts/commands/build.py@184bbe0:116-125
- skills/workflow/scripts/workflow_lib/test_extensions.py@184bbe0:40-57
- skills/workflow/scripts/workflow_lib/action_policy.py@184bbe0:183-185
- skills/workflow/scripts/run.py@184bbe0:284-284
- docs/releases/v0.3.21.md@184bbe0:31-33
- docs/releases/v0.3.21.md@184bbe0:47-49

## AUT-5: Proof recording compares only the declared targets

Recording a RED or GREEN proof compares the declared targets' outcomes with the proof's target outcomes, consistent with the verification-time check. Non-target rows in a runner report are retained by reference for audit and never block recording. This applies to devflow-test-report-v2 and JUnit reports alike.

Provenance: derived

Acceptance criteria:
- A runner report containing the 27 declared targets plus unrelated tests records RED and GREEN
- Changing any declared target's outcome between verification and recording still refuses
- The refusal names the differing field instead of the generic 'Proof bindings differ'

Sources:
- skills/workflow/scripts/workflow_lib/store.py@184bbe0:269-277
- skills/workflow/scripts/workflow_lib/test_integrity.py@184bbe0:6-8
- skills/workflow/scripts/workflow_lib/evidence.py@184bbe0:361-361
- skills/workflow/scripts/workflow_lib/evidence.py@184bbe0:413-416

## AUT-6: An approved protected change survives its own commit

A protected-path change that was approved and independently reviewed stays approved after it is committed, when the committed blobs equal the approved content. Validity of a protected-change review depends on the protected paths and their content, not on the whole worktree, so stubbing unprotected item files for RED does not invalidate it. Today two whole-state couplings break this: the protected snapshot includes the index and commit layers, so a commit changes the observation hash that approvals and reviews bind to; and an independent disposition counts only when its review package's source identity equals the current whole-repository source identity. The behaviour must hold for proposal_version 2 per-repository proposals.

Provenance: derived

Acceptance criteria:
- Commit an approved runner change, then record RED by stubbing item files in the same run: succeeds
- Any difference between committed and approved protected content still refuses
- Editing an unprotected file does not invalidate a protected-change review; editing a protected file does
- The behaviour holds for proposal_version 2 per-repository proposals, and journals with earlier proposals replay unchanged

Sources:
- skills/workflow/scripts/workflow_lib/protected_changes.py@184bbe0:62-90
- skills/workflow/scripts/workflow_lib/protected_changes.py@184bbe0:99-112
- skills/workflow/scripts/workflow_lib/protection_receipts.py@184bbe0:12-35
- skills/workflow/scripts/workflow_lib/enforcement_live.py@184bbe0:9-25
- skills/workflow/scripts/workflow_lib/store.py@184bbe0:954-959

## AUT-7: Release mismatches say what changed and how to recover

At attach, DevFlow records a per-file digest manifest with the binding's release. On RELEASE_MISMATCH the refusal lists added, removed and changed package paths (or the version difference and which installed CLI matches the binding), flags stray backup files, and names the recovery: restore the files, use the matching CLI, or refresh the attachment.

Provenance: derived

Acceptance criteria:
- Editing one file in the installed package produces a refusal naming that file
- Running a different installed version's CLI names both versions and the matching package root
- A refresh path that re-binds the session to the current install is documented and tested

Sources:
- skills/workflow/scripts/workflow_lib/releases.py@184bbe0:11-41
- skills/workflow/scripts/workflow_lib/hosts.py@184bbe0:145-160

## AUT-8: Reviewers come from the implementer's harness by default

The default reviewer host is the implementer's host. DevFlow ships eligible same-harness reviewer mappings, so the one per-run reviewer authorization that Phase 1 requires (GATE-8) selects a shipped mapping instead of a custom model. That one human approval per run stays the default, and the autonomy acceptance test counts it. Where the harness offers another capable model, the default reviewer model differs from the implementer's. When only one capable model is available, same-model review at the required effort is allowed by default and recorded as same-model in the review evidence; a project setting can require a different model instead. Independence comes from a separate invocation, a fresh context and a fixed brief for each perspective, each with a distinct reviewer identity. Claude reviewers remain admissible using launcher-recorded configured effort, with the evidence class recorded, as Phase 1 already provides. Cross-harness review remains an explicit opt-in. This requirement adds only the shipped mappings and the same-harness, same-model or different-model selection (user decision, 2026-11-27).

Provenance: derived

Acceptance criteria:
- A fresh install ships nonempty eligible same-harness reviewer mappings for the Claude and Codex hosts, and the per-run reviewer authorization can select one without naming a custom model
- Each run records exactly one reviewer-authorization human approval, as GATE-8 requires today, and no further reviewer approval per review
- A Claude Code project completes item, branch and acceptance review with Claude reviewers and no Codex involvement on a live Claude host (item review over synthetic transport is already shown by test_claude_only_project_completes_item_review_v1)
- The recorded reviewer model differs from the implementer model when an eligible alternative exists, with the rationale in the review evidence
- On a single-model harness, review proceeds after the per-run reviewer authorization and the evidence records same-model review
- With the project setting requiring a different model, a single-model harness refuses review with a reason naming the setting
- A Codex project behaves the same with Codex reviewers
- Selecting a different harness still works and is recorded as cross-harness

Sources:
- skills/workflow/scripts/workflow_lib/review_authorizations.py@184bbe0:9-13
- skills/workflow/scripts/workflow_lib/review_authorizations.py@184bbe0:28-38
- skills/workflow/scripts/workflow_lib/review_authorizations.py@184bbe0:98-113
- skills/workflow/scripts/workflow_lib/model_policy.py@184bbe0:128-143
- definitions/model-policy.json@184bbe0:49-52
- tests/test_declared_effort_reviewers.py@184bbe0:126-126

## AUT-9: Every refusal names its blocker and its next command

Every blocking refusal from a helper or hook carries a reason code, the specific blocker identifiers, and a recovery entry that is the exact next command, with its arguments filled in from the run, or the named human decision that resolves it. The recovery travels through every refusal path: action-policy denials, other helper refusals and hook decisions, and the Claude adapter prints it. Generic codes without blockers, such as ACTION_BLOCKED REQUIRED_EVIDENCE_MISSING with no blocker ID, and generic recovery text, such as 'Supply current required evidence or resolve the reported policy/action error.', are not allowed.

Provenance: derived

Acceptance criteria:
- A test enumerates refusal sites and fails on any refusal without blocker identifiers and a recovery field holding an exact command or a named human decision
- run next on a run missing implementation contracts names contract:IMPLEMENTATION_CONTRACT_MISSING_OR_STALE and a recovery entry that is the exact review contract command that records it
- Non-policy refusals, including TEST_INTEGRITY_BLOCKED, PROTECTED_CHANGE_BLOCKED, GATE_RUNNER_CHANGED, REVIEW_AUTHORIZATION_BLOCKED and HOOK_OUTPUT_OVERFLOW, carry blocker identifiers and the exact recovery command in their error details
- Host hook decisions carry the blocker identifiers and recovery command, and the Claude adapter prints them for every blocking or advisory decision

Sources:
- skills/workflow/scripts/workflow_lib/action_policy.py@184bbe0:26-63
- tests/test_action_blocker_diagnostics.py@184bbe0:49-49
- skills/workflow/scripts/workflow_lib/store.py@184bbe0:269-277
- skills/workflow/scripts/workflow_lib/hardening.py@184bbe0:25-25
- skills/workflow/scripts/workflow_lib/review_authorizations.py@184bbe0:33-38
- skills/workflow/scripts/workflow_lib/host_hook.py@184bbe0:113-114
- adapters/claude-code/hook.py@184bbe0:40-45
