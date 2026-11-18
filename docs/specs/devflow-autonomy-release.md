# DevFlow autonomy release: run unattended except for human approvals

Mode: new

## Diagrams

### Every stop in a run is either a human approval or a defect

```mermaid
flowchart TD
    Start[Agent starts or resumes a run] --> Pre[Run-start and plan-validation preflight]
    Pre -->|prerequisite missing| Fix[Refusal names the field and the exact recovery command]
    Fix --> Pre
    Pre --> Item[Item work: contract, RED, GREEN]
    Item --> Review[Review phase: same-harness reviewers by default]
    Review --> Decide{Needs a human?}
    Decide -->|approval, waiver, scope, limit raise| Human[Human approval stop]
    Human --> Item
    Decide -->|no| Next{More items?}
    Next -->|yes| Item
    Next -->|no| Deliver[Delivery: human approval]
    Item -.->|fixed limit, deadlock, late surprise, opaque error| Defect[Non-approval stop = release defect, counted by the autonomy test]
```

## AUT-1: Every size, time and count limit is configurable from one setting

Each limit that can stop a run (context brief budget, hook output bound, review package cap, reviewer prompt cap, reviewer and gate timeouts, SQLite busy timeout) has exactly one default in one place. Projects set limits in a committed project settings file, so a change is an ordinary reviewed commit and needs no further approval. A run-scoped override above the project value needs a human approval recorded with its actor. Each limit also has a hard upper bound in DevFlow (for example, the reviewer prompt cannot exceed what the model accepts) that no setting can exceed. A refusal caused by a limit names the limit, the measured value, the effective value, its source (default, project setting or run override) and the setting that changes it.

Provenance: derived

Acceptance criteria:
- A single limits definition lists every limit with its default and hard upper bound; no other module hard-codes these values (checked by a test that scans for the literals)
- Limits are read from a committed project settings file; changing a value there needs no DevFlow approval
- A run-scoped override above the project value is refused without a recorded human approval, and accepted with one
- A value above a limit's hard upper bound is refused wherever it is set
- Run status shows each effective limit and its source
- Every limit refusal includes reason code, limit name, measured value, effective value, source and setting name
- A project whose prompt brief needs about 43 KB against the 20,000-byte default passes after raising the brief budget in project settings, with no source edit and no plugin hand-patch

Sources:
- skills/workflow/scripts/workflow_lib/host_completion.py@7f5a070:134-136
- skills/workflow/scripts/workflow_lib/lifecycle_hooks.py@7f5a070:125-125
- skills/workflow/scripts/workflow_lib/lifecycle_hooks.py@7f5a070:154-164
- skills/workflow/scripts/workflow_lib/hardening.py@7f5a070:18-18
- skills/workflow/scripts/workflow_lib/native_runtime.py@7f5a070:44-44

## AUT-10: An autonomy acceptance test proves every stop is a human decision

The release ships a recorded acceptance run: a real multi-item project (at least three items with tests, review and delivery) driven end to end by an agent on a Claude host and on a Codex host. Every stop is classified as a human approval or a defect. The release passes only with zero defect stops; human approvals are counted and reported.

Provenance: authored

Acceptance criteria:
- Acceptance evidence lists every stop with its classification and reason code
- Zero stops caused by fixed limits, hook deadlocks, late prerequisite surprises, opaque errors or run restarts
- Human approval count per item is reported and does not exceed the count in the release notes

## AUT-2: The prompt hook never blocks the reply that would unblock it

UserPromptSubmit may refuse to inject context but must not block the user's prompt for a state the user or agent has to fix by talking to the agent: unapproved or stale specification, stale plan, context over budget, detached or mismatched binding. In those cases it lets the prompt through with an advisory that names the state and the recovery. Enforcement stays where it is today: mutating helper commands (run next, build verify, review, delivery) keep refusing, and TaskCompleted keeps blocking.

Provenance: derived

Acceptance criteria:
- With an unapproved spec, a stale plan, or a brief over budget, a prompt is delivered to the agent with an advisory naming the reason code and the recovery command
- The same states still make every mutating helper command refuse with the same reason codes as before
- TaskCompleted blocking behaviour is unchanged (existing tests pass unmodified)
- Recovering from SPEC_NOT_APPROVED then PLAN_STALE then CONTEXT_BUDGET_EXCEEDED needs no terminal command outside the session

Sources:
- skills/workflow/scripts/workflow_lib/repo_input_gate.py@7f5a070:28-28
- skills/workflow/scripts/workflow_lib/context_preparation.py@7f5a070:147-147
- skills/workflow/scripts/workflow_lib/host_hook.py@7f5a070:55-57

## AUT-3: Inline control envelopes carry references, not bodies

Hook and context control envelopes carry bounded rows (id, severity or status, binding hash) for findings, work items and contracts, with full bodies in the verified context artifact. The inline envelope size does not grow with the number or length of findings. Consumers verify row-to-artifact correspondence and refuse on mismatch.

Provenance: derived

Acceptance criteria:
- An envelope with 3 and with 30 preserved findings both fit the default hook output bound
- A missing, tampered or reordered finding body refuses
- Envelopes without findings are byte-identical to before
- If an equivalent finding projection has already shipped in an earlier release, this requirement is satisfied by it plus the 30-finding test

Sources:
- skills/workflow/scripts/workflow_lib/lifecycle_hooks.py@7f5a070:125-150

## AUT-4: RED prerequisites are checked when the plan is validated, not at first RED

Plan validation and run start check everything an item will need to record RED and GREEN under the run's policy: each item declares test files and target IDs when the policy requires them; the configured runner's output uses the devflow-test-report-v2 schema (or a supported format with failure phases); protected-path changes are committed before item work. Missing prerequisites are reported for all items at once, with the exact fix. A test-only amendment (adding an item's own test files and target IDs) is allowed without closing the open attempt and without a full amend-item ruling.

Provenance: derived

Acceptance criteria:
- Plan validation reports every item missing test targets when the run policy requires them
- Run start (and setup ground-check) warns when a dry runner invocation does not emit devflow-test-report-v2 rows with failure_phase, citing the docs
- Run start refuses while protected paths have uncommitted changes, naming the paths
- A test-only amendment succeeds with an open attempt and is journaled with its actor; any other plan change still requires amend-item
- Release notes and build docs describe the report format with a migration example and a recommended phase mapping (CI script exits never test-assertion)

Sources:
- skills/workflow/scripts/workflow_lib/test_integrity.py@7f5a070:11-19
- skills/workflow/scripts/workflow_lib/evidence.py@7f5a070:289-292
- skills/workflow/scripts/workflow_lib/plans.py@7f5a070:15-15

## AUT-5: Proof recording compares only the declared targets

Recording a RED or GREEN proof compares the declared targets' outcomes with the proof's target outcomes, consistent with the verification-time check. Non-target rows in a runner report are retained by reference for audit and never block recording.

Provenance: derived

Acceptance criteria:
- A runner report containing the 27 declared targets plus unrelated tests records RED and GREEN
- Changing any declared target's outcome between verification and recording still refuses
- The refusal names the differing field instead of the generic 'Proof bindings differ'

Sources:
- skills/workflow/scripts/workflow_lib/store.py@7f5a070:266-274
- skills/workflow/scripts/workflow_lib/evidence.py@7f5a070:289-292

## AUT-6: An approved protected change survives its own commit

A protected-path change that was approved and independently reviewed stays approved after it is committed, when the committed blobs equal the approved content. Validity of a protected-change review depends on the protected paths and their content, not on the whole worktree, so stubbing unprotected item files for RED does not invalidate it.

Provenance: assumed

Acceptance criteria:
- Commit an approved runner change, then record RED by stubbing item files in the same run: succeeds
- Any difference between committed and approved protected content still refuses
- Editing an unprotected file does not invalidate a protected-change review; editing a protected file does

Assumption: Behaviour observed in a user project and reported in wgentil/devflow#12 (third comment); the exact source lines of the whole-worktree comparison are to be cited during planning.

## AUT-7: Release mismatches say what changed and how to recover

At attach, DevFlow records a per-file digest manifest with the binding's release. On RELEASE_MISMATCH the refusal lists added, removed and changed package paths (or the version difference and which installed CLI matches the binding), flags stray backup files, and names the recovery: restore the files, use the matching CLI, or refresh the attachment.

Provenance: derived

Acceptance criteria:
- Editing one file in the installed package produces a refusal naming that file
- Running a different installed version's CLI names both versions and the matching package root
- A refresh path that re-binds the session to the current install is documented and tested

Sources:
- skills/workflow/scripts/workflow_lib/releases.py@7f5a070:11-40

## AUT-8: Reviewers come from the implementer's harness by default

The default reviewer host is the implementer's host. Where the harness offers another capable model, the default reviewer model differs from the implementer's. When only one capable model is available, same-model review at the required effort is allowed by default and recorded as same-model in the review evidence; a project setting can require a different model instead. Independence comes from a separate invocation, a fresh context and a fixed brief for each perspective, each with a distinct reviewer identity. Claude reviewers are admissible using launcher-recorded configured effort when the harness does not report effective effort, and the evidence records which kind of effort evidence was used. Eligible same-harness mappings ship so a fresh install can review without a custom authorization. Cross-harness review remains an explicit opt-in.

Provenance: derived

Acceptance criteria:
- A Claude Code project completes item, branch and acceptance review with Claude reviewers and no Codex involvement
- The recorded reviewer model differs from the implementer model when an eligible alternative exists, with the rationale in the review evidence
- On a single-model harness, review proceeds without a human approval and the evidence records same-model review
- With the project setting requiring a different model, a single-model harness refuses review with a reason naming the setting
- A Codex project behaves the same with Codex reviewers
- Selecting a different harness still works and is recorded as cross-harness

Sources:
- skills/workflow/scripts/workflow_lib/native_models.py@7f5a070:276-276

## AUT-9: Every refusal names its blocker and its next command

Every blocking refusal from a helper or hook carries a reason code, the specific blocker identifiers, and the exact next command (or human decision) that resolves it. Generic codes without blockers, such as ACTION_BLOCKED REQUIRED_EVIDENCE_MISSING with no blocker ID, are not allowed.

Provenance: derived

Acceptance criteria:
- A test enumerates refusal sites and fails on any refusal without blocker identifiers and a recovery field
- run next on a run missing implementation contracts names contract:IMPLEMENTATION_CONTRACT_MISSING_OR_STALE and the command that records it

Sources:
- skills/workflow/scripts/workflow_lib/action_policy.py@7f5a070:36-49
