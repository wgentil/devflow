---
name: build-work
description: Record fresh, attempt-bound verification evidence for Devflow work items.
---

# build-work

Implement the eligible work item; record fresh attempt-bound evidence. For code, prove actual assertion RED then GREEN with unchanged locked test hashes; use v2 JSON or classified JUnit. IaC needs plan/policy proof and explicit exact-scope apply authorization; agent configuration needs the recorded baseline/post evaluation.

For current review-policy runs, derive the scoped [implementation contract](../../docs/reference/adversarial-review.md#derived-implementation-contracts-and-configured-checks) before dispatch; preserve real clarification text and labeled causal hypotheses. Current defect acceptance requires distinct baseline/corrected source and independent oracle approval.

Read the matching verification/rework procedure before checks. Focused validation never replaces full required checks. Keep original failure verdicts and raw evidence when a digest is unavailable. Changes need renewed evidence; completion needs `outcome: passed` and current `verifier_proof_id`; a result alone cannot complete an item.

Read [shared invariants](../../docs/reference/workflow-invariants.md) and declared stage sections before work. The harness runs helpers and guides users. For delegated work read [task routing](../../docs/reference/task-routing.md#task-decisions); use the actual stage; preserve user constraints.

```mermaid
flowchart LR
    Scope[Current task and declared inputs] --> Checks[Live checks and shared invariants]
    Checks --> Prep{Required context ready?}
    Prep -->|Blocked| Context[Explain phase and resolve preparation]
    Prep -->|Ready| Contract[Derived intent and neighboring cases]
    Contract --> Source[Assertion RED: v2 JSON or classified JUnit]
    Source --> Work[Current bound verification]
    Work --> Result{Worker outcome}
    Result -->|Complete scoped report| Evidence[Current evidence and next gate]
    Result -->|Partial or blocked| Recover[Resolve missing facts or controls]
```

<!-- devflow:routes:build-work -->
- `skill.build-work`: `skills/build-work/SKILL.md`
- `common`: `docs/reference/workflow-invariants.md`
- `guide.build-work`: `skills/build-work/GUIDE.md` → build-work usage guide / Purpose and prerequisites
- `routing.task-decisions`: `docs/reference/task-routing.md` → Task routing / Task decisions
<!-- /devflow:routes -->

Recorded RED can support a fresh GREEN attempt only through [explicit qualified reuse](REFERENCE.md#reusing-recorded-red).

For context timeout, stale preparation or mandatory overflow, follow [preparation recovery](../../docs/context-efficiency.md#preparation-recovery) before starting work.

## Documentation

Read [procedures](REFERENCE.md) for the matching stage/mode before verification, review or advanced operations. [Guide](GUIDE.md) contains command/input/output and recovery sections; load the section for the operation, not the entire manual. [Quick start](../../docs/quick-start.md) is the user entry point.

## Verification and rework

[Verification](REFERENCE.md#verification-and-rework); [gate evidence](REFERENCE.md#configured-platform-gates).

## Shared host contract

See [canonical guidance](../../docs/reference/host-lifecycle.md).

## Governing-document evidence

See [canonical guidance](../../docs/reference/governing-inputs.md#governing-document-evidence).

## Governing input reassessment

See [canonical guidance](../../docs/reference/governing-inputs.md#governing-input-reassessment).

[Bounded repair](../../docs/reference/adversarial-review.md#bounded-live-execution).
