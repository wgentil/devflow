# Host lifecycle details

## Shared host contract

When explicitly attached, retain the current binding ID/revision and include them
in workflow mutations; transferred/stale bindings require refresh. Map actual
host task IDs explicitly and check completion using the shared host policy.
For model work here request `implementation` stage routing; deterministic helper execution
uses no separate model. Unknown effective settings remain advisory; strict mode
blocks. New scoped workers use bundled native discovery and launch; explicit advisory
pins require user permission for unvalidated suitability. Claude effort remains unobservable; authorized Claude reviewers record it as declared. See [host contracts](../../docs/hosts.md) for handoff and model limits.

For Claude prompt refresh, a helper timeout is advisory; prompt acceptance does
not waive required context or mapped completion gates. Ask the harness to verify
attachment/context before work. Explicit returned policy blocks and completion
timeouts still block. Undiscoverable optional refreshes skip journal reads;
attached refreshes reuse their one authoritative read. See
[hook event policy](../hosts.md#prompt-refresh-and-timeouts).

Before new model work, resolve the relevant stage with `host profile-resolve` for
this binding. Use `host model-discover` for the native account context, then
`host model-run` with a unique invocation and operation ID for an eligible scoped
worker. The bundled helper applies supported native controls and records actual
host observations. Parent conversation settings stay under user control. If only an advisory
recommendation is available, disclose it and preserve user/account choices.
An unavailable pin or strict blocker requires a user decision, not silent fallback.
Record immutable invocation receipts and interruptions; do not supply caller claims
as observed host settings. Preferences may name a specific stage and apply only to
new invocations. After rework/refresh, explicitly remap the task using the previous
mapping hash returned by `host status`.

Receipts must be created for the actual active invocation and mapped to its exact
binding/role/stage/item token or review package. Preferences update fields; use
explicit `clear` for removal. Known mapped tasks with inconsistent locators block.
After a compatible upgrade, refresh an active binding or explicitly resume the
exact detached revision without changing identity, then remap tasks. See the
[recovery contracts](../../docs/hosts.md#review-fixes-and-remaining-model-scope).
To attach this session to a new active run after its prior run is delivered or
discarded, use a new binding ID and the new run ID. Attachment atomically detaches
the terminal binding and clears its task mappings; a running worker or repair
cycle blocks the switch. Do not refresh the old binding with a different run ID.

Before delegated model work, follow the [native invocation guide](../../docs/native-models.md).
Keep the actual actor/stage and item token or review package. Hooks never launch
workers. Preserve blocked policy decisions and classify interrupted work before
any replacement. Deterministic operations do not need a model invocation.

Before planning, starting runs, transferring hosts or delivering repository-backed
work, use the shared live specification preflight. Observed pair drift requires
explicit human reapproval even after restoration. Keep legacy journal flows
readable; migration creates an unapproved visible candidate and preserves targets.
See the [guide](../../skills/workflow/GUIDE.md#repository-specification-preflight) for recovery.



For specialist input integrity, known nondispatch and uncertain-launch handling,
follow the [dispatch safeguards](adversarial-review.md#final-dispatch-and-repair-safeguards).

### Authorized observed workflow reviewers

A native review request may explicitly name `review_authorization_hash` for its
workflow run. Consent is checked before native launch and after configuration;
the completed receipt retains the exact hash and the
`human-authorized-observed/v1` eligibility basis (`human-authorized-declared/v1`
for Claude, whose effort is declared rather than observed). These receipts keep
`capability_validated: false` and disclose unvalidated suitability. Revocation
prevents current admission even when an already-started provider call finishes;
actual output/usage and interruption evidence remain retained. Portable receipt
commands cannot assert this native provenance. Acceptance retains its ordinary
`acceptance` stage and independent requirements-review role.

Known attached and prior reviewer-agent actors cannot act as the human consent authority; recorded consent actors cannot attach as reviewer agents later. Explicit positive `context_max_bytes` is required for authorized calls. In opted-in acceptance, `review_report_kind: observed-acceptance-output/v1` identifies the versioned seal retaining requirement verdicts/citations, for both authorized and subsequent genuinely validated native routes. Historical semantic hashes remain unchanged.

## Hook brief body loading

Claude hook briefs expose item/contract IDs, hashes and counts. Findings expose
collection counts, hashes and fixed severity/status aggregates. Individual records
remain in the verified artifact. Agents load the verified full artifact before work. The shared parent
hydrates complete context for internal/native consumers; summary rows grant no
execution or completion authority. Attempt, stage, package, clarification and
blocking decisions stay inline. [Wire fields and recovery](../context-efficiency.md#hook-body-references)
retain the 8,192-byte cap, artifact checks and ordinary gates. The cap and the
Claude adapter's input cap and helper timeout come from the
[limits registry](limits.md), so a project's committed settings apply to them; a
brief over `context.brief_max_bytes` is refused with the limit fields.

## Review phase evidence at completion

A review task with a phase-bearing native receipt is checked against the actual
control root before completion allows. Invalid evidence blocks with
`NATIVE_MESSAGE_EVIDENCE_INVALID`; the artifact never chooses the root.
[Native contract](../native-models.md#live-phase-evidence).

Cached review use follows the [shared live guard](../native-models.md#shared-live-evidence-guard); terminal host delivery rechecks its reviews.
