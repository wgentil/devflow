---
name: workflow
description: Guide a software project through scoped context, requirements, planning, verification, review, and delivery using Devflow's durable records.
---

# workflow

Resolve the helper; need Python 3.11+, save `run.py version > release.json` at load as `--loaded-release`, then run `host init` in the actual project. Retain root/repo IDs. New roots use v2; preserve legacy format. Offer guided documents and first-use interview; resolve material decisions and ordinary prerequisites before run creation.

Inspect read-only; verify worker input bytes. Follow journal gates, eligible attempts and the active token. Require independent item/branch/acceptance reviews, hardening and exact-head delivery. After recording delivery, ask once whether to update the [DevFlow Codex site](https://devflow-field-guide.waygent.chatgpt.site/); update it only if accepted.

[Parent/body checks](GUIDE.md#checks).

For [maintenance](GUIDE.md#control-state-maintenance), inspect read-only; apply an authorized exact plan and preserve history.

Read [invariants](../../docs/reference/workflow-invariants.md), stage sections and [delegation routing](../../docs/reference/task-routing.md#task-decisions). The harness runs helpers; keep user constraints.

```mermaid
flowchart LR
    Scope[Initialized root and current task] --> Mode{Inspect or change?}
    Mode -->|Inspect| Inspect[Read-only state and input checks]
    Mode -->|Change| Checks[Inputs, settings; live review evidence]
    Checks --> Prep{Parent-validated context ready?}
    Prep -->|Blocked| Context[Explain phase and resolve preparation]
    Prep -->|Ready| ReviewRoute[Verify bodies and reviewer mapping or scoped consent]
    ReviewRoute --> Work[Stage or bounded repair]
    Work --> Result{Worker outcome}
    Result -->|Complete scoped report| Evidence[Coverage and raw gate evidence]
    Result -->|Stale completed proof| Reverify[Reverify with fresh token and GREEN]
    Result -->|Partial or blocked| Recover[Questions or missing controls]
    Evidence -->|Terminal, opted-in idle v2| Compact[Best-effort compaction]
    Scope -->|Requested maintenance| Plan[Dry-run then authorized exact plan]
```

<!-- devflow:routes:workflow -->
- `skill.workflow`: `skills/workflow/SKILL.md`
- `common`: `docs/reference/workflow-invariants.md`
- `guide.workflow`: `skills/workflow/GUIDE.md` → workflow usage guide / Purpose and prerequisites
- `routing.task-decisions`: `docs/reference/task-routing.md` → Task routing / Task decisions
<!-- /devflow:routes -->

For stale completed code, use [reverification](../build-work/REFERENCE.md#reverify-completed-work).

For timeout, stale preparation or mandatory overflow, use [preparation recovery](../../docs/context-efficiency.md#preparation-recovery) before work.

## Documentation

Before work read [procedures](REFERENCE.md) and [guide sections](GUIDE.md). User entry: [quick start](../../docs/quick-start.md).

## Work orchestration

See [canonical guidance](REFERENCE.md#work-orchestration).

## Explicit project initialization

See [canonical guidance](REFERENCE.md#explicit-project-initialization).

## Shared host contract

See [canonical guidance](../../docs/reference/host-lifecycle.md).

## Governing-document evidence

See [canonical guidance](../../docs/reference/governing-inputs.md#governing-document-evidence).

## Governing input reassessment

See [canonical guidance](../../docs/reference/governing-inputs.md#governing-input-reassessment).

### Guided document setup

See [governing guidance](../../docs/reference/governing-inputs.md).

### First-use ground interview

See [governing guidance](../../docs/reference/governing-inputs.md).

[Review/repair](../../docs/reference/adversarial-review.md#bounded-live-execution).

For blocked reviewer routing, follow [scoped consent](../review-work/GUIDE.md#run-scoped-observed-reviewer-choice): exact human approval, observed high effort, unvalidated suitability and unchanged gates/budgets. Use the shared live guard.

Malformed delegation: `NATIVE_INPUT_REQUIRED`. Denials expose `blocker_ids`/`recovery`.
