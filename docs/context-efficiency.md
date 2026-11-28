# Context efficiency reference

## Document selection

`definitions/documentation.json` owns documentation source IDs, exact selectors,
stage read routes, dependencies, historical classifications and byte budgets.
`scripts/check_documentation.py --check` checks the registry, generation drift
and byte limits; `--write` replaces only marked navigation blocks. Catalog/profile
generation through the existing `docs` helper remains separate and compatible.

Markdown selectors use an exact heading path and ignore headings inside fenced
code. JSON selectors use RFC 6901 pointers and include the transitive closure of
local or registered repository-relative `$ref` targets. Cycles are supported.
Missing, remote, unregistered or unsupported references fail explicitly. Sources
with `$id`/anchor scope changes or dynamic references are not projected as if
their reference semantics were supported. References cannot escape their owning
registered repository, even when another repository is registered.
Sources must stay within visible registered paths; private, ignored and symlinked sources
are rejected. YAML remains a whole-file input with no additional parser.

Skill entries route to one common invariant reference and exact domain sections.
Detailed procedures stay in each skill's `REFERENCE.md`; companion guides retain
command, input, output and recovery sections. Public paths and referenced anchors
remain available through short compatibility entries. Generated navigation and
the size/duplication report come from the registry, never copied normative prose.

## Content caches

Context artifacts live under the selected control root's `context-artifacts/`
directory. Their IDs bind content, selectors, dependency closure, policy and
builder version. Current source hashes are checked on every retrieval; unrelated
commits do not prevent reuse of unchanged content. Fresh provenance accompanies
reused material. Missing/corrupt artifacts rebuild, while unavailable required
sources fail explicitly.

The advisory dependency index invalidates affected retrieval entries for source,
selector or policy changes. Unknown dependencies or a stale graph invalidate
conservatively. Immutable artifacts remain inspectable after index invalidation.
The Python inspection helper accepts only validated content IDs. These caches
never refresh verification evidence, clear governing reassessment or substitute
for live authorization, approval and ownership checks.

## Complete task views

`run next`, `run retry` and `run brief` add `task_view` to their existing control
envelope. `host brief` uses the same builder after validating the binding. The
view includes task requirements and criteria, every applicable governing rule,
stage documentation and supported dependency closure. Live spec-pair and governing
checks run before cache reuse. Missing required sources or stale plans fail.

Every brief path shares one budget, `context.brief_max_bytes`, of 65,536 exact UTF-8
bytes including envelope overhead: `run next/retry/reverify/brief`, `host brief`,
prepare-context, attached host briefs and the native and delegation mirrors. A
project raises it (up to 1,048,576) with a committed `docs/devflow-settings.json`
change, with no source edit or plugin patch (see
[limits](reference/limits.md)). `--max-bytes` overrides it for one call. A
refusal names the limit, the measured and effective values, the source and the
setting. Settings that cannot be read leave the default and the run's overrides;
a brief is never refused for that. Optional omissions are named; required
overflow returns references and a rescoping action. Bytes/4 is a token estimate
only. Hidden host instructions, unrelated reads and history are outside coverage.

`run brief` and `host brief` support `--representation markdown|json` and
`--output-mode full|refs`. Validate the specification pair together, then emit
one representation. Reference output preserves control blockers and required-ID
coverage and points to complete content-addressed artifacts.

## Checkpoints and recovery

Run/host brief reads return full context by default. `--since-checkpoint ID`
requests an exact-base delta; unattached CLI consumers also need `--consumer-id`.
`--full-context` explicitly rebuilds full context and conflicts with `--since-checkpoint`.
Reference output cannot request a delta. Each delta supplies changed units,
removed IDs and the complete current control envelope; applying it to its exact
base reconstructs the current document view.
Returned sparse fields must match the exact ordered changes, sorted removals and
current unit order derived from the verified snapshots. Redundant or duplicate
units refuse with `HOOK_REFERENCE_INVALID` and the sparse field path. A supplied
`task_view.units` key also refuses at that exact path. Both the
returned sparse delta and reconstructed full view must fit the parent context
limit with reserved telemetry widths. A returned full checkpoint must also fit
that limit as returned, even when its prepared view fits; an oversized one
refuses at `budget.serialized_bytes`.

Unknown/corrupt checkpoints or consumer/run/session/binding revision/stage/role/task
scope changes return full context with a reason. Session start, compaction,
handoff and new native workers require full context. Checkpoints live under
`context-checkpoints/` in the selected control root; they are advisory and never
advance gates or transfer ownership.

## Retained workflow authority

Before worker dispatch, the parent atomically publishes immutable input-only
records in `context-verification-inputs/`, grouped by current journal run or
binding/revision and journal epoch. Each record binds the original envelope,
selection, source inputs/policy/hashes and preparation identity; returned task,
budget, fingerprint and checkpoint bytes never become parent authority. There is
no mutable index or extra journal write. Readers independently select the current
scope, verify every retained name/content identity and live source binding, then
require exactly one valid match. Missing, corrupt, foreign, stale, superseded or
ambiguous inputs refuse with `HOOK_REFERENCE_INVALID` and a field path. An
existing record is never repaired during preparation. Control-root write access
remains the trust boundary, as for journal and artifact storage.

The store allows at most 64 retained records and, in total, the effective `context.artifact_max_bytes` (32 MiB by default; an over-limit write names the setting), including
concurrent preparations with distinct limits. Existing preparation pins protect
in-flight inputs. When no other pin prevents collection, expired journal epochs
and their paired outer result artifacts are collected together; document/task and
checkpoint artifacts remain separate. Refusal does not authorize deleting live
records or increasing these bounds.

Public workflow hydration independently validates generated preparation controls,
parent context and source-derived units. Claude additionally discovers the actual
requesting locator and checks journal run, binding, current revision, role, host,
session and project before forwarding; a valid sibling binding is insufficient.
Checkpoint operation/base identity is captured before dispatch. A delta must
reconstruct its exact verified base and match the current checkpoint, derived
fingerprint and budget without rerunning task composition. Full caller-held
`expected` values support transport-only round trips; they grant no independent
workflow authority. In this explicit transport route, a markerless host reference
with a nonempty validated historical collection body keeps its verified wrapper
return shape. Other full bodies hydrate; workflow-scoped loading returns the
complete view. This classification grants no authority and follows artifact and
shape validation. Producers pass their prepared authority and the adapter passes
its independently discovered scope.

```mermaid
flowchart LR
    Journal[Current journal scope] --> Inputs[Immutable parent inputs]
    Worker[Worker result] --> Check[Artifact and parent validation]
    Inputs --> Check
    Locator[Requesting Claude locator] --> Check
    Check --> Context[Complete verified context]
```

## Portable lifecycle hooks

The shared Python hook runner uses an allowlisted worker at existing helper
boundaries. Context preparation, retrieval-cache invalidation, validation planning and failure
digests share the same helper boundaries. Offline regression checks use this
pipeline without provider calls. No Git hooks or user
configuration are installed, and hooks never launch model/provider work.

Interactive defaults are a five-second deadline (`hook.worker_deadline_seconds`) and
an 8,192-byte inline result budget (`hook.wire_max_bytes`; `HOOK_OUTPUT_OVERFLOW`
names it). The internal runner accepts explicit recorded overrides (1,024–1,048,576
output bytes and up to 3,600 seconds). Process-tree cleanup follows timeout or
overflow. Results record effective limits, elapsed time, exact output bytes,
input/config/source identities and complete artifact references. Large prepared
views use verified body references; internal callers hydrate the complete result.
The fixed wrapper reserve (`hook.wire_reserve_bytes`) is 768 bytes within the 8,192-byte default wire cap.

Prepared results are validated against the original parent snapshot before timing
metadata is finalized. Nested context, preparation identities, source hashes,
selectors, dependency closure, unit order and other controls must match. Existing
optional omissions remain an ordered prefix; additional omissions must follow the
eligible order and be necessary at the byte limit. Refusals identify the field.
The parent uses the document extractor to check units; it does not run task
composition again. Offline regression replies use parent-read fixture policy and
recomputed pass/problems values, with a finite observed-measurement schema.

Task telemetry permits `cache_outcome` values `hit`, `miss` and `disabled`, and
integer, non-boolean `retrieval_calls` from zero through three times the number of
distinct registered source paths. `telemetry_max_calls` records that parent-derived
bound. Context, omission, checkpoint, wire and native/delegation size decisions
reserve `disabled` and the maximum count width. Actual emitted byte accounting,
telemetry values and prompts remain unchanged by this reservation. A borderline
request can therefore refuse even when its particular measured frame is smaller.

Required context failure blocks the dependent operation. Advisory formatting or
telemetry failure exposes a diagnostic and preserves the original verifier verdict,
exit code and evidence. Hooks grant no approvals and cannot advance gates.

## Discovery and inspection

`docs --discover` returns active source references from the registry;
`--include-history` includes historical entries and `--required-source-id ID`
includes their dependency closure even when historical. Broad `ingest` uses the
declared historical path patterns by default and reports excluded paths/counts.
Explicit historical scopes, `--include-history`, required governing files and
`--required-path` inputs override exclusion. Old receipts replay unchanged.

`ingest --output-mode refs` needs a control root and returns source metadata plus
a complete index artifact. `context-artifact inspect --root CONTROL --id ID`
retrieves complete content with hash verification. The inspection command accepts
content IDs, never arbitrary filesystem paths. Existing full output stays default.

## Validation feedback and failure digests

`build validation-plan --root CONTROL --config CHECKS.json --changed-path PATH`
selects focused checks from explicit project-owned mappings. Repeated paths
represent edits, deletions and both sides of renames. Overlapping mappings merge;
unknown paths, absent mappings or stale configuration select the complete
configured set. Missing/invalid check configuration remains unavailable.
The plan executes nothing, grants no authorization, and leaves every configured
required check outstanding for existing runners and proof gates.

Build verification and configured hardening responses add advisory failure
digests beside original results. JSON/JUnit/unittest reports yield measured
failure/error/skip counts, affected IDs, grouped excerpts and complete artifact
references. Raw evidence and original verdict/exit/attempt/hash stay authoritative.
Unittest digests require a terminal summary and matching test totals; partial
output leaves totals unavailable. Malformed/incomplete reports never imply zero failures. Reads are bounded to
1 MiB per log plus the hook deadline; omissions and unknown totals are explicit.
Output overflow or digest failure preserves the verifier result unchanged.

Governing Markdown projections use the same stable-ID rule boundaries as approval
resolution, including ordinary headings and fenced examples within each rule.

## Measurements

`stats context` projects best-effort metadata from run/host/native/hook operations.
It reports emitted document/envelope bytes, repeated content, helper and
selector/cache reads, durations, cache outcomes, full/delta counts and required-ID
coverage. It stores no document bodies. Repeated operation IDs count once.
Collection failure or a busy/bounded telemetry scan leaves an explicit gap without
changing the operation. See [measurement limits](usage.md#context-measurements).

## Routed worker context and reports

Routed workers receive task facts and the required output alongside the existing
complete task view. Known configuration, agent description and turn JSON/text
bytes count toward the shared `context.brief_max_bytes` budget (65,536 by default). Required skill bodies
already belong to that view, so additional caller preloads are rejected; optional
skills are not preloaded automatically. Host-internal instructions remain unknown.

Workers return a scoped JSON report with status, the supplied scope,
`completed_scope`, `evidence_refs` and `unresolved_facts`. Unstructured, mismatched,
incomplete or limited output stays partial/blocked even if it is shorter. Reports
are navigation only: existing fresh verification and independent review still
own completion. New workers receive full context; resumed/retried decisions retain
live checks and the durable task escalation allowance.


## Authoritative input preflight

Input validation reuses its authoritative journal state on unchanged paths.
When governing checks record a receipt or reassessment, they carry the transaction's
returned state forward; concurrent advancement returns `CONTEXT_PREPARATION_STALE`
rather than combining different approval versions. Existing specification drift
invalidation, exact-diff governing approval and reassessment requirements remain.
Context composition receives a private scoped input artifact after this preflight;
it does not replay the journal. The five-second worker limit starts at dispatch,
so total operation time can exceed five seconds. Temporary inputs are removed on
success or failure; orphaned inputs never become trusted cache entries.
Preparation binds root/run/items/stage/attempt, source content and journal version.
Changed sources or journal state require fresh preparation. Manifest/interview
existence and content are bound across live preflight; every applicable project
and organization receipt file remains covered by the final guard, preserving
canonical Windows checkout handling.

```mermaid
flowchart LR
    Journal[Authoritative journal preflight] --> Scoped[Bound scoped input]
    Scoped --> Worker[Five-second composition worker]
    Worker --> Live[Recheck source and version bindings]
    Live --> View[Complete context or bounded inspection reference]
    View --> Commit[Locked version and source guard before a new token]
```


## Mandatory context byte diagnostics

Selected-item briefs include the selected work and its declared dependencies'
latest attempts, not unrelated items' result bodies. Task views preserve selected
requirements and shared specification facts in both Markdown and JSON, including
unclassified shared metadata. Governing rules and required dependency closure are
never dropped to make a view fit. Optional context values and provenance are reconsidered against the combined
envelope and task-unit budget before optional documents. Retained optional slices
are counted as optional bytes; required slices remain mandatory. Whole optional
units are omitted after reserving artifact references and diagnostics.

`budget.component_bytes` partitions actual serialized UTF-8 bytes into requirements,
shared specification, governing, stage documents, control envelope, artifact
references, optional content and serialization overhead. The latter includes graph,
binding and budget metadata plus punctuation; categories sum to `serialized_bytes`.
Required overflow retains `CONTEXT_BUDGET_EXCEEDED` and adds composition phase,
component sizes and a supported recovery action. A real oversized required fact
still blocks; references do not silently replace mandatory context.

## Preparation recovery

The harness explains the failed phase and guides the next action. It must resolve
required preparation before issuing a new attempt or starting model work.

- `HOOK_DEADLINE_EXCEEDED`: inspect the returned worker `limits.deadline_seconds`
  and elapsed time. The `worker` phase starts after authoritative input preflight;
  raising context bytes does not extend it. Retry from current inputs; if bounded
  composition still times out, retain the diagnostic and report the failure.
- `CONTEXT_PREPARATION_STALE` or `CONTEXT_SOURCE_CHANGED`: rebuild from current
  inputs. Diagnostics identify `preflight`, `freshness` or `commit`; a final locked
  guard checks journal version, approved sources and host identity before writing
  a new attempt. A failed live guard does not consume the operation's retry key.
- `CONTEXT_BUDGET_EXCEEDED`: inspect component sizes, then explicitly request
  sufficient context bytes or reduce task scope while preserving applicable shared
  rules and dependencies. Inspection references do not waive mandatory content.

Successful views report `preparation.preflight_ms`, `worker_ms`, their sum
`total_ms`, `journal_version` and `binding_hash`. Initial replay is included when
the caller uses the timed authoritative-read wrapper. The public lifecycle-hook
entry and reverification currently use untimed initial reads, so their reported
preflight time can omit that replay cost.
`total_ms` covers those measured phases, not the final locked replay or every
parent artifact/freshness operation. Full CLI time is measured separately. Legacy
journal replay still grows with history. The internal v2 backend uses selected
indexed reads; explicit compaction/GC commands are described in the
[maintenance reference](reference/control-maintenance.md). Preserve the journal rather than deleting history to advance a gate.
Exact historical operation receipts retain their existing replay semantics; new
attempts always use the live guard.

Scoped preparation files use POSIX 0700 directory/0600 file modes where supported.
On native Windows, filesystem access follows the containing directory's inherited
ACLs; POSIX mode bits do not enforce NTFS ACLs. Root/run/hash/size and symlink
binding checks apply on both platforms, and temporary inputs are removed after use.

### Archive-backed context reads

The internal v2 backend reads selected host/run records without replaying unrelated
history. Package bodies are resolved for the selected body consumer; routine
preparation and attempt commits preserve historical package references. Explicit
inspection and full audit still restore complete logical detail. Legacy public
roots retain replay until explicitly migrated through the maintenance interface. Preparation also checks layout/generation changes and reserves
in-flight content so maintenance cannot remove it during composition or dispatch.

## Hook body references

Claude hook briefs always carry work items and implementation contracts by
reference, even when their bodies are small. Lifecycle context-hook responses use
the same projection when either field or a nonempty registered body collection is present. `control_projection_version: 1`
distinguishes reference rows from full bodies:

- `work_items` retains ordered `{id, binding_hash}` rows; `work_item_count` is their
  count. Each binding hash is the canonical digest of that exact full item body.
- `implementation_contracts.records` retains ordered `{id, contract_hash}` rows,
  where IDs use contract scope keys such as `item:W1`. `count` reports their number;
  `required` and the existing aggregate `binding` remain unchanged.
- `collection_projection_version: 1` adds fixed collection rows: `name`,
  `record_count` and `binding_hash` of the complete canonical collection. Lists
  retain record order in that hash. The registry is `unresolved_findings`,
  `fix_rationales.records`, `artifacts`, `context.values` and
  `context.provenance`. Per-record IDs, lineage and complete
  body text remain required artifact content. Findings add finite severity/status
  counters; rationales add finite status counters. Unknown/missing aggregate
  values use `other`; aggregate keys never grow with free text.
  Absent/empty collections keep their previous wire bytes. Historical per-record
  finding envelopes retain their exact validated compatibility route; removing a
  marker from a collection row cannot select that route.
- The lifecycle `full_result_artifact_id` identifies the complete result. The
  Claude brief uses `artifact_ref.artifact_id`. The document-only artifact inside
  `task_view` is a different reference and does not supply item, contract or finding bodies.

Agents load the verified artifact before using full bodies. The existing artifact
inspector checks the content address, builder version, size and safe location;
missing or corrupt bytes remain errors. The lifecycle parent also matches IDs,
order, counts, finite aggregates, hashes and remaining decisions to that artifact and its original
bound preparation before returning full bodies. Internal run/host briefs,
checkpoint/delta processing, native prompts and delegation retain complete views.
The Python `hook_envelopes.load_control` boundary checks a projected envelope
against its verified artifact; direct inspection alone does not approve work.

Decisions, approvals and permissions stay inline: clarification records and
bindings, questions, blockers, context declines/conflicts, latest attempt/results
and the entire next-action descriptor. Status/reason, attempt/token, stage and
package controls also stay inline. `evidence_refs` and `instructions` also remain
full inline under the historical wire contract. This projection does not bound
them; neither grows per finding or correction round. In the saved c3 correction
context, instructions occupy 253 canonical bytes and evidence_refs is absent.
Oversized remaining inline content still refuses; no text is truncated. Neither the 8,192-byte cap nor the 768-byte lifecycle wrapper
reserve changes. A body reference cannot waive a gate or a full-context budget.
If remaining mandatory decisions alone exceed the output bound,
`HOOK_OUTPUT_OVERFLOW` still blocks; callers must not suppress it. Legacy full
artifacts remain inspectable without conversion. Third-party consumers of inline
bodies must adopt verified reference loading; reference rows are not full objects.
See the [developer example](examples/hook-body-references.md).
