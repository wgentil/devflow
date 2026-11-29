---
name: review-work
description: Prepare content-bound review packages and record independent Devflow review decisions.
---

# review-work

Review item/branch/acceptance independently. Load verified bodies; check input before/after dispatch. Return exact `review_input_ref`/`reviewed_inputs`; cover changes, requirements and obligations, never self-approve. Check live review dependencies; retain seals/raw data.

Current-policy test review needs independent oracle authority, behavior-to-assertion mapping and relevant discrimination; see [test quality](../../docs/reference/adversarial-review.md#test-quality-assessment).

Bind independent invocations to perspective/package and eligible route; retain requested/resolved/observed settings. Preparatory/advisory work proves no coverage.

Read package/rework procedures; renew affected evidence after rework. UX reports/digests are inputs. PRs require full diff, exact head and confirmed status; never merge implicitly.

Read [invariants](../../docs/reference/workflow-invariants.md), stage sections and [delegation routing](../../docs/reference/task-routing.md#task-decisions). The harness runs helpers; preserve user constraints.

```mermaid
flowchart LR
    Scope[Workflow package or canonical standalone Git root] --> Checks[Live checks and shared invariants]
    Checks --> Inputs[Complete inputs and verified full bodies]
    Inputs --> Eligibility[Released mapping or exact run-scoped consent]
    Eligibility --> Model[Settings, input and live phase evidence]
    Model --> Quality[Oracle, discrimination and intact seal]
    Quality --> Coverage[Latest independent seats; live checks]
    Coverage --> Work[Stage responsibility]
    Work --> Result{Worker outcome}
    Result -->|Complete scoped report| Evidence[Current evidence and next gate]
    Result -->|Item request-changes| Retry[Retain obligations and renew verification]
    Result -->|Partial or blocked| Recover[Resolve missing facts or controls]
```

<!-- devflow:routes:review-work -->
- `skill.review-work`: `skills/review-work/SKILL.md`
- `common`: `docs/reference/workflow-invariants.md`
- `guide.review-work`: `skills/review-work/GUIDE.md` → review-work usage guide / Purpose and prerequisites
- `routing.task-decisions`: `docs/reference/task-routing.md` → Task routing / Task decisions
<!-- /devflow:routes -->

Use `--item ID` and complete [input scopes](REFERENCE.md#scoped-item-review-liveness). Request-changes reopens that item for retry/fresh verification.

For [standalone review](../../docs/reference/adversarial-review.md#standalone-selected-scope-review), select canonical Git root, range/worktree and external output; default report-only.

## Documentation

Read matching [procedures](REFERENCE.md) and [guide sections](GUIDE.md) before verification/review/recovery. User entry: [quick start](../../docs/quick-start.md).

## Independent review gates

See [canonical guidance](REFERENCE.md#independent-review-gates).

## Shared host contract

See [canonical guidance](../../docs/reference/host-lifecycle.md).

## Governing-document evidence

See [canonical guidance](../../docs/reference/governing-inputs.md#governing-document-evidence).

## Governing input reassessment

See [canonical guidance](../../docs/reference/governing-inputs.md#governing-input-reassessment).

[Review/outcomes](../../docs/reference/adversarial-review.md#bounded-live-execution).

[Workflow-only consent](GUIDE.md#run-scoped-observed-reviewer-choice): shipped same-harness mappings fill the one proposal; exact human approval, observed high effort, unvalidated suitability; use the shared live guard. No repair/standalone inheritance.
