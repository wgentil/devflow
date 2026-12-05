# Native model work

Every new worker receives a full checked task view. Codex sends it once in the
turn input; configuration contains stable actor/stage instructions. Claude uses
the same full view once. Required preparation failure prevents worker creation.
Known configuration/turn text is measured together against `context_max_bytes`
(default: the shared `context.brief_max_bytes`, 65,536); protocol envelopes and hidden host content remain outside that
measurement. The prompt itself is also capped by `native.invoke_prompt_max_bytes` (65,536 bytes by default); a longer one refuses with `NATIVE_PROMPT_OVER_LIMIT`. Explicit overrides do not change workflow approval or spending gates.

Invoke DevFlow from an initialized project with the plugin enabled. The agent uses
bundled helpers and the host's existing CLI login. Users do not configure shell
variables, Python commands, installation paths or API keys. Python 3.11+ and the
selected host CLI must already be available; Claude provider identity is supported
only for first-party authentication in this adapter; missing executables/authentication
produce diagnostics. Native workers are new scoped conversations; they do not
change the current parent conversation. A threaded pipe transport is present for
Windows, with processes attached to a Job Object before their initial thread
resumes. Cleanup retains verified member handles, terminates and waits for them,
rescans for descendants, and confirms the job has no active processes. A failed
query or five-second timeout reports unconfirmed cleanup and blocks
replacement work. Installed startup and transport evidence is listed separately from signed-in
worker execution in the [platform matrix](windows-validation.md). Signed-in
Windows worker acceptance remains unverified.

Say “Use my permitted model for implementation, advisory with unvalidated
suitability explicitly allowed; preserve the spending cap and show actual settings.”
Or “Discover models available to this Codex account before choosing.” Claude has
no enumerated account model catalog here: an explicit selection is tested by a
native invocation. Probes and workers can incur provider usage. An access probe
establishes access, never suitability for specification, coding or review.

No capability-validated automatic mappings ship. Default advisory routing therefore
returns a stage/effort recommendation without launching. Explicit unvalidated
choices require an advisory pin and `allow_unvalidated: true`. The default validated route
requires a released validated mapping, supported configuration and trusted observed
model/effort. Workflow-only explicit human authorization provides a separate
observed-but-unvalidated reviewer route described below. Claude returns model identity but no effective effort, and strict
Claude work blocks. Codex reads the native thread's effective configuration.
Policy schema 2 now defines versioned representative-eval thresholds for
specification, coding, debugging and review. An approved case set and observed
results can produce a candidate report with `improve model-evaluate`; this is
review material, not an installed mapping. A released mapping must embed its
matching report hash, policy version, host/model revision and tested host
version. Runtime resolution accepts it only when current discovery exposes the
same host version and model revision. Missing revision metadata, an alias with
unknown backing revision, or a changed host release leaves the mapping
ineligible. No provider mapping has been released in this package.

```mermaid
flowchart TD
    scope[Attached actor and current item or review scope] --> prepare[Live input checks and full task view]
    prepare --> discover[Existing native login and bounded account discovery]
    discover --> policy[Resolve task or stage, pin, effort, allowlist and sourced cost estimate]
    policy --> controls[Check path controls and fresh configuration identity]
    controls --> blocked
    cases[Reviewed stage cases] --> eval[Run representative model eval]
    eval --> release[Human-reviewed versioned mapping release]
    release -.-> policy
    policy --> blocked{Eligible selected worker?}
    blocked -->|No| pause[Show recommendation or blocker; preserve owner and attempt]
    blocked -->|Yes| start[Lock lease and journal immutable invocation before model work]
    start --> native[Apply native controls; send complete context once]
    native --> result{Completed with matching identity?}
    result -->|Yes| receipt[Journal actual observations, output reference and usage]
    result -->|No| interrupted[Record classified interruption and invalidate discovery]
    interrupted --> replacement[New invocation ID; bounded transient allowance or explicit user decision]
    replacement --> policy
    receipt --> proof[Run deterministic verification and ordinary proof/review gates]
    orphan[Launcher vanished] --> inspect[Human inspects and stops worker and children]
    inspect --> reconcile[Lease free, launcher absent, explicit stop confirmation]
    reconcile --> interrupted
```

Discovery is an advisory fifteen-minute cache keyed by host, opaque account hash,
policy version and release fingerprint. An explicit refresh or availability failure
invalidates it. Completion uses cached context and immutable receipts; hooks do not
enumerate models, launch workers or contact providers. Re-authentication is checked
before new native work. Raw account metadata is not journaled.

Workers capture binding/revision, actor/role, stage, policy revision and item/token
or attached review package. Start rejects scope or preference changes during
preflight. Running workers block attempt changes, detach, refresh and handoff.
Exact terminal worker and reconciliation retries return the original receipt without
spending again; changed input under the same operation ID is rejected.
Provider output is a referenced artifact and is not verification evidence.

Model/auth/quota/context/retirement failures preserve attempts and evidence. Network
and rate-limit failures permit at most two explicitly requested replacements using
new invocation IDs; no automatic launch loop is included. Other failures require an
explicit user decision. Pins never silently fall back. Unknown numerical cost
estimates block; estimated caps are preflight eligibility checks, not a provider
billing ceiling. Prices must be a versioned sourced record in the shared journal.

A crashed launcher leaves work blocked. Inspect native processes and stop the
worker and its children before asking DevFlow to reconcile, naming the human actor
confirming they stopped. Reconciliation checks the invocation lease and recorded
launcher PID; a live or reused PID fails closed. It never kills an arbitrary PID,
restarts work or treats a crash as a failed test. Stop confirmation is a human
attestation because this adapter has no native cross-process worker-status query.

Destination handoff checks its own account and selected-model eligibility before
changing ownership. Explicit selections require a small native probe; default
advisory recommendations do not. A policy change during that check rejects transfer.
Source remains owner on any mismatch or blocked destination decision.

## Developer command reference

These are optional agent/developer calls, not onboarding steps. Resolve the helper
relative to the loaded skill. All stateful native calls use the existing control
root and an explicit operation ID.

```sh
python3 <workflow-skill>/scripts/run.py host model-discover --root <control> --binding-id <binding> --revision 1
python3 <workflow-skill>/scripts/run.py host model-probe --root <control> --binding-id <binding> --revision 1 --stage implementation
python3 <workflow-skill>/scripts/run.py host model-run --root <control> --file <request.json> --operation-id <unique-operation>
python3 <workflow-skill>/scripts/run.py host model-reconcile --root <control> --file <reconcile.json> --operation-id <unique-operation>
```

See [worker request](examples/native-worker.json) and
[stopped-worker reconciliation](examples/native-reconcile.json). Replace fixture
identities with the active binding. `model-run` fields: binding_id, revision,
invocation_id, stage, prompt (on a reviewer binding at the review or acceptance
stage `prompt` is optional and ignored: DevFlow sends its
[fixed reviewer brief](reference/adversarial-review.md#fixed-reviewer-briefs) and
records `host_prompt_ignored` with the prompt's sha256); optional access (`read-only`, default, or
`workspace-write` for implementation owner), timeout_seconds (1–3600), refresh,
task_id, replace/previous_mapping_hash, replacement_of and replacement_authorization
(`approved: true`, actor_id). Output includes status/reason, scoped decision,
observed settings, native invocation reference, output artifact and optional usage.
Missing usage remains unavailable. `model-reconcile` requires invocation identity
and worker_stop_confirmation (`approved: true`, actor_id).

The illustrative [model suitability input](examples/model-suitability.json)
shows four stage cases and result fields. The agent first records genuinely
approved cases in the selected DevFlow journal, then calls `improve
model-evaluate --root ROOT --input INPUT.json` with their IDs and actual
observed results. A reported `eligible` decision does not install a mapping;
source-controlled policy release and host observation remain separate. The
example's invented model and results are not validation evidence.

Codex uses app-server initialize/account/read/model/list/thread/start/turn/start;
configured external MCP and app tools are disabled, approval requests denied.
Claude uses a native `--agents` definition, explicit model/effort, bounded tool
allowlist, strict empty MCP configuration and no session persistence. Read-only
Claude workers allow Read/Glob/Grep; writing workers additionally permit project
Edit/Write, with Bash requests not automatically approved. Native host settings
and organization policies may deny these controls; DevFlow reports interruption.
The adapter targets the documented native CLI protocol, and incompatible future
host versions produce diagnostics rather than fabricated observations.

Live smoke tests used Codex and Claude 2.1.284 existing logins, exact requested
model identity, tiny no-tool outputs, immutable receipts and exact retry replay.
Worker smoke is separate from the successful earlier isolated plugin-install
checks and does not establish current-release install-to-workflow behavior or
representative model capability. See [validation](cross-host-validation.md).

## Task routing intent

The canonical [task routing reference](reference/task-routing.md) defines facts,
stage defaults, user constraints and receipt limits. Existing stage-only requests
remain valid. Routed isolated requests use the same model policy and live gates.

## Escalation boundaries

See [authorization and recovery](reference/task-routing.md#escalation-and-recovery).

## Routed isolated requests

`host model-run` accepts optional task facts and `execution_path: isolated-native`.
Use the [task schema](reference/task-routing.md#task-decisions); the item identity
is required for item-bound work. Native capabilities and model suitability inputs are refreshed before launch;
revision, availability or observation-support drift blocks the prepared decision.
Operational retries after escalation retain the route/count through `replacement_of`
and fresh checks; they do not consume another escalation.

## Interactive delegation preparation

`host delegation-prepare --root CONTROL --file REQUEST.json` returns a complete
prepared input with `status: not-dispatched`, `dispatch: false`. It starts nothing.
Use the [example](examples/delegation-request.json) with live identities.
No production interactive bridge ships; see [host control limits](reference/task-routing.md#host-controls).

## Routing outcomes and offline comparison

See [outcomes and evaluation](reference/task-routing.md#outcomes-and-evaluation)
for scoped worker reports, `stats routing` and reviewed offline comparisons.

## Native Windows executable forms

Windows host transport resolves Codex/Claude native `.exe` installations directly.
For recognized global-prefix or local `.bin` npm wrappers, it reads the matching
package's declared entry and starts that JavaScript file with native `node.exe`.
Node is required for this npm form; native `.exe` installs do not require it.
Missing, ambiguous or escaping package entries block startup. Arguments remain
literal, including spaces, Unicode and shell metacharacters. Batch wrappers are
never evaluated by the transport. The receipt `backend` keeps the shim's path and
sha256, adds `launch` (sha256 of the node.exe and entry started) and `shim`: the entry
named by a standard npm `.cmd`/`.ps1` line, hashed when read statically, or
`target_resolution: shim-only` with `reason` `unrecognized-form` or `target-missing`.
A shim naming an entry outside its `node_modules`, or another entry than the package,
blocks startup. The host and node.exe are searched on drive-letter or UNC PATH entries
(quotes removed) in PATHEXT order, never the current directory, and are refused with
`NATIVE_UNAVAILABLE` when their real path, the shim target or node.exe lies inside the
project, control root or a registered repository; install the backend outside the project.
On POSIX a `#!` host's interpreter gets the same check and its own `launch` hash; the host must be a native
executable or a `#!` script whose interpreter is one, so shell wrappers and script interpreters (asdf-style
shims) are refused. Known limit: a native shim binary that picks `node` from project config (mise-style) is not
detected. Installed-host evidence and remaining acceptance
gates are listed in [Windows validation](windows-validation.md).

```mermaid
flowchart TD
    Host[Native Windows host launch] --> Resolve{Installed form}
    Resolve -->|Native exe| Transport[Existing bounded Job Object transport]
    Resolve -->|Recognized npm shim| Entry[Validate matching package and contained bin]
    Entry --> Node[Native node.exe with literal argument vector]
    Node --> Transport
    Resolve -->|Unavailable or unsupported| Block[Report unavailable; preserve attempt]
    Entry -->|Missing or escaping| Block
```


## Opt-in Python enforcement

Explicitly adopted runs reserve model work and validation probes before invocation.
Work uses `max_attempts`; probes use `max_probe_attempts` (default zero). Both share
finite estimated/observed cost and the original elapsed allowance. Probe requests
need an estimate and exact operation ID; a retry returns the retained result.
Native invocation timeouts are capped by remaining elapsed allowance. Estimates
are reservations, not provider billing caps; raw usage is retained separately.

Selected-profile recovery requires the recorded local coordinator to be absent
and an exact user-message attestation that workers and children have stopped.
It records termination evidence without refunding allowance or claiming successful
work. Process absence alone cannot prove remote termination. See the
[foundation contracts](reference/python-enforcement.md) for native/tool/session
recovery, probe developer flags and trust limitations. Older runs retain their
existing reconciliation behavior.

Selected-profile reconciliation uses the [exact stop-attestation example](examples/enforced-native-reconcile.json):
identify the recorded worker reference, actual reason and user-message provenance.
New native recovery events require the adapter-held lease and repeat the live
coordinator absence check under the selected-state transaction lock. The older
[legacy example](examples/native-reconcile.json) retains its original contract.
Probe receipts retain normalized provider token usage separately when reported;
no currency cost is inferred from those counts.

## Current-policy specialist reviews

Workflow reviewer attachments include an explicit perspective. Substantive
reviews use supported high effort with eligible configured deep-reasoning entries;
actual receipts bind perspective, exact package and current policy/risk/source.
Known prelaunch failures retain their reservation cost and record non-dispatch;
uncertain invocations require stopped-worker reconciliation. See [specialist
dispatch](reference/adversarial-review.md#actual-specialist-dispatch).

Specialist transports seal actual structured review output and retain a monotonic
review sequence. An unrecorded newer output blocks stale coverage. Complete
package artifacts carry proof/intent/check material and the output contract;
interactive worker envelopes carry that structured report under `review`.

Standalone [review sessions](reference/adversarial-review.md#standalone-selected-scope-review) use the same eligible native adapters with session-local claims, actual observed receipts and sealed output. Session reviews and repairs pin the host before it starts, as runs do: the session's receipts record `backend`, and a changed host is `WORKER_BACKEND_CHANGED` (a workflow run, unlike a session, re-pins an updated host in place with `host backend-repin`; see [hosts](hosts.md)). No fabricated workflow binding is created; missing mappings remain blockers. Recovery observes the original coordinator and exact worker-stop attestation.

The [bounded review driver](reference/adversarial-review.md#bounded-live-execution) uses actual native/session producers and current scope. It never substitutes host instructions for an executed receipt. Unknown launches retain their claims and require observed recovery; actual implementation and independent specialist roles retain their separate model policies.

Specialist dispatch compares effective settings before a turn and verifies full
input bytes before/after execution. Known unlaunched rejection is retained as
nondispatch; uncertain launches require reconciliation. See
[dispatch safeguards](reference/adversarial-review.md#final-dispatch-and-repair-safeguards).

### Explicit run-scoped reviewer eligibility

The workflow can prepare an exact human authorization for a named reviewer model
at deep-reasoning/high. This distinct route reuses availability, allowlist,
configuration, observation and spending checks. It keeps suitability unvalidated
and `capability_validated: false`; missing revision metadata remains unknown.
Default released-mapping resolution is unchanged. Native receipt admission must
also validate the current authorization; consent alone is not execution evidence.

#### Shipped same-harness reviewer mappings

`definitions/reviewer-mappings.json` ships eligible reviewer models per host:
Claude `claude-opus-5-5` and `claude-sonnet-5-5` (the concrete IDs the host
reports, so declared-receipt admission keeps its exact model comparison), Codex
`gpt-6.1-sol`, each at deep-reasoning/high. The shipped list is updated for each
new model family. A
proposal input of `{"mapping": "shipped", "roles": [...], "perspectives": [...]}`
with `--binding-id` (the implementer's binding) is filled from them, so the run
needs one reviewer authorization and no custom model. The mapping only fills the
proposal: GATE-8's single human approval of the exact `proposal_hash` is unchanged,
and an agent cannot approve it. That one approval covers item, branch and
acceptance review, with no further reviewer approval per review.

The reviewer defaults to the implementer's host. Claude's discovery lists no
models before launch, so its available set is the shipped models: a
`claude-opus-5-5` implementer gets a `claude-sonnet-5-5` reviewer and the
reverse, recorded `different-model`. Where discovery lists models (Codex), the
available set is the shipped models that discovery also lists. Models compare
exactly. The reviewer is the first available model that differs from the
implementer's observed model; with none it is the implementer's model
(`same-model`). When Codex discovery lists nothing, the same-model fallback
applies only if the implementer's model is itself shipped; otherwise the proposal
is refused with a `host model-discover --refresh` recovery (or, when discovery lists the implementer's unshipped model, a named-model `review model-proposal` recovery). Codex ships one model,
so same-model applies there until a second one is added. A model that is neither
shipped nor discovered is never chosen. If the implementer's model is unknown
(its latest receipt observed none), the selection is recorded `same-model` with
the rationale "implementer model unknown". A `host attach` file may declare the
implementer host's own model (`declared_model`, implementer role only), fixed at the
first attach (a refresh or resume cannot change it). It is used only when no receipt
of that binding ever observed a model; a declaration that differs from an observed
model is refused, naming both. The rationale says it was declared at host attach,
not observed.

The proposal and review evidence record `reviewer_independence`
(`different-model`, `same-model` or `cross-harness`) and a `rationale`, for a
shipped proposal and for a human-named model alike: a named proposal
(`schema_version` 2; recorded version 1 proposals still replay) is compared with
the implementer (`--binding-id`, else the run's implementer binding) the same way. They are
the claim the human approved with the proposal hash; admission does not
re-verify them. `review.require_different_model` (`docs/devflow-settings.json`,
default `false`) refuses the same-model case, and an unknown implementer model.
Its recovery is a human decision: a person makes a second capable model available or
changes the setting; an agent never turns it off. A new schema-1 named proposal
refused at `review authorize-model` recovers to `review model-proposal`, with the run
and the implementer binding filled in. Naming a `host` that differs from the
implementer's is an explicit opt-in and is recorded `cross-harness`; it needs a
binding on that host already in the run.

Authorized review requests must supply an explicit positive context budget before reservation or launch. Acceptance after scope opt-in can use either the selected authorization or a genuinely released-validated native route; both must bind the independent requirement verdicts and citations to actual output. Default historical acceptance hashes are unchanged.

## Verified hook bodies in worker context

Hook item/contract rows and finding summaries reference bodies. The parent verifies
the full artifact and reference/preparation bindings before checkpoints, native
prompt construction or interactive delegation consume the bodies. Native workers
receive full context once; a reference-only host brief must be inspected before
agent work. Artifact or control overflow failures remain blockers. This changes
context transport only, with no model launch, receipt or eligibility exception.
See [body references](context-efficiency.md#hook-body-references).

## Codex final-answer evidence

Native Codex progress is retained with its original message phases. One declared
final answer supplies report text; a missing or ambiguous final blocks report
admission. All-null legacy streams keep their previous handling. See
[native report phases](#native-report-phases) for
raw evidence, inspection, refusal and historical-output rules. This changes no
model/effort authorization or workflow gate.

## Native report phases

Codex app-server progress and final answers are separate `agentMessage` items.
If any item has a non-null phase, report output is the exact text of one
`final_answer`. Zero or multiple finals, unknown phases, or malformed final items
produce no report text and no report seal; commentary, partial and null-phase
items are never searched for JSON. When every phase is null or absent, the
previous newline join remains. The report parser, semantic hash and independent
seal comparison are unchanged. `outputSchema` is not used by this change.

Every completed message item keeps all original fields, text and phases in a
content-addressed raw artifact encoded as sorted, compact ASCII-escaped JSON,
including null or absent phase fields and unpaired Unicode surrogates. Native
receipts bind `agent_messages_ref`, `agent_messages_hash` and `report_selection`
(mode, counts, selected item and refusal reason) to the actual invocation and
scope. `native_runtime.inspect_agent_messages`, native invocation replay and
public review dispatch (both fresh and cached returns) verify the
confined reference, bytes, scope, message selection and completed output. Missing,
corrupt or substituted new evidence refuses with `NATIVE_MESSAGE_EVIDENCE_INVALID`.
Legacy receipts without these fields remain legacy. The raw evidence grants no
permission and cannot replace trusted model settings or input verification.

Progress remains available for audit. Historical flattened unsealed output has
no recoverable phase boundaries; keep it unmodified and unadmitted. Never strip
commentary, extract a JSON suffix, infer phases or reseal an old output. New
reviews use unique invocation evidence paths, fresh coordinator verification
before and after, and the original final-text seal. Read-only lock limitations
remain disclosed for the independent reviewer to assess.

A protocol-declared final answer must encode as UTF-8. If it cannot, DevFlow
journals a terminal interrupted refusal (`UNENCODABLE_FINAL_ANSWER`) without
parsing or sealing it. The completed transport is accounted separately; the
original message code units remain losslessly available in raw evidence. There
is no replacement character, normalization or fallback to commentary. A valid
final with malformed Unicode only in commentary can still complete normally.

A public blocked review response adds `next_action` recovery guidance. That
response field is separate from the stored model receipt. Cached replay verifies
new phase evidence before returning either form; old receipts without evidence
fields retain their prior behaviour and are never migrated or resealed.

Selected message IDs that cannot encode as UTF-8 use a lossless journal-safe representation: `report_selection.selected_item_id` holds an ASCII JSON string and `selected_item_id_encoding` is `json-string-ascii`. JSON-decoding that string recovers the exact original code units. Raw evidence retains the original ID. Encodable IDs, legacy receipts and historical hashes are unchanged; valid final text still completes durably and replays without relaunch.

## Live phase evidence

The [phase transport](#native-report-phases) is unchanged. Fresh review
admission for every role, PR recording/publication/completion, acceptance and
live gate evaluation use the current journal-held receipt and actual caller
root with `native_runtime.inspect_agent_messages`. Missing, corrupt, partial,
substituted or conflicting evidence refuses with
`NATIVE_MESSAGE_EVIDENCE_INVALID` before new permission, provider writes or
append. No worker is relaunched. The latest logically current assessment is
selected before evidence eligibility; invalid latest evidence cannot revive an
older pass, including legacy-policy/reference-only acceptance.

A nonempty model invocation ID is authoritative: it must exist and any supplied
invocation reference must match it. It never falls back to another receipt.
Only an ID-absent historical record may resolve a unique journal-held reference;
ambiguity refuses. New PR records retain receipt IDs under every policy.
The report, package and artifact never choose the root. Session consumers use
the selected session artifact directory. Genuine receipts without any of the
three phase fields keep their existing legacy checks; partial fields are not a
legacy opt-out.

Control-root write access is the trust boundary. These are consistency checks,
not attestation against an actor able to forge the journal and artifacts.
Historical reducers, state verification and `live=False` projections remain
filesystem-free and preserve original IDs, report text, receipts and hashes.
Restore exact unavailable bytes from a trusted retained copy or seek explicit
authorization for a new review; never migrate, relabel or reseal an old report.

### Shared live-evidence guard

`review_evidence.guard_live_evidence` protects fresh admission, gate evaluation
and final fresh append in both stores. PR human decisions and review-driven
rework, finding/reuse transitions and session completion also enter it before
new review-dependent permission. External-update synchronization consumes no
review verdict. Host completion is a new live gate and cannot inherit a prior
completion's evidence availability.



An already-committed operation or cached return reproduces stored facts without
live phase re-verification. Review-record/package integrity checks reject different
run/action/package/operation inputs with `OPERATION_CONFLICT`, including
cross-run and same-run different-package retries. Generic storage and unrelated
CLI retries retain their existing committed-fact/error contracts. Cached facts are not fresh
authorization. They cannot bypass a later new gate or append. Native transport
receipt replay keeps the integrity checks described above; this distinction
changes neither its parser nor its seals.

Owned-handler regressions distinguish fresh live refusal from exact committed
replay, and separately exercise scope conflicts in generic CLI, handlers and
both stores. The earlier broad cached-return live-guard conformance requirement
is superseded. Absent historical test paths provide no current coverage.

### Review replay identity and append dependencies

The review-record handler compares the committed and requested report, actor,
invocation reference and effective model invocation ID together. Acceptance
uses its existing requirements-binding report hash; changes to requirement
verdicts, citations or rationale conflict too. An omitted ID retains the
committed identity (or its unique journal-held legacy reference). Explicit
flag/report IDs cannot substitute a receipt. The CLI shares this handler check.
PR retry identity uses the same sorted-file storage normalization as admission.
Legacy acceptance retries use the committed record's requirements retention;
controlled records still compare all retained requirement content. Neither
historical hashes nor exact retries require phase-file reads. Fresh reuse verifies
the exact named original receipt's evidence, even when a newer review owns its seat.


Fresh workflow gate appends inspect current required item, branch and acceptance
seats, selected before live verification. They do not consume unrelated stale
reviews. Result recording depends on its attempt/proof unless the event cites a
review explicitly; cited reviews still require verification. This selection
does not grant permission, bypass legacy/reference-only evidence or expose an
older pass when the latest current assessment has invalid evidence.

Fresh append checks preserve structured malformed-event errors. Standalone
sessions return committed retries and reject stale versions before inspecting
phase evidence; well-formed, current-version appends still verify before mutation.
Core event evidence uses the top-level run identity, matching its reducer; domain
events use the request envelope. A conflicting nested core run identity refuses
as `INVALID_EVENT`; nonconflicting extra core metadata retains its prior shape.
