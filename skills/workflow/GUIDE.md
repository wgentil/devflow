# workflow usage guide

Run next/retry/brief return complete bounded task views; attached clients can
use `host brief`. See [context selection and limits](../../docs/context-efficiency.md).
Attached session start/compaction/handoff rebuild full context. A prompt refresh timeout is advisory; required context and completion checks still apply. See [host recovery, UTF8 and replay](../../docs/hosts.md#prompt-refresh-and-timeouts). A reference-only hook
response carries item/contract IDs, hashes and counts. The agent loads its verified
artifact for full bodies before work; native workers receive hydrated context
once after required preparation succeeds. See [body references](../../docs/context-efficiency.md#hook-body-references).

Prepared replies are checked against parent context, preparation identities and
source-derived units before use. Preserve named refusal fields and ordered,
necessary optional omissions. Telemetry widths are reserved for size decisions;
actual measured bytes remain visible. See [prepared authority](../../docs/context-efficiency.md#portable-lifecycle-hooks).

Start with the [complete setup and initialization guide](../../docs/setup-and-usage.md). For native Windows, distinguish core/runtime, installed-package and signed-in gates in the [platform matrix](../../docs/windows-validation.md). Live Windows event/worker/handoff acceptance remains unverified; WSL2 is a separate target.

Read the [shared setup and conventions](../../docs/skills.md#shared-setup) first.
Commands below are optional developer reference and use its `df` function and path variables. Plugin users describe their goal; the agent runs the helpers.

## Purpose and prerequisites

For delegated model/report work, the harness supplies [task facts](../../docs/reference/task-routing.md#task-decisions). Load controls/recovery sections only when needed; prepared requests start no workers.

Coordinate the whole process shown in [SKILL.md](SKILL.md). Begin with registered
repositories, resolved context, a human-approved specification and a validated
plan. New control roots initialize storage format 2 with Python 3.11+ and SQLite.
Existing legacy roots remain format 1 across initialization and upgrades until explicit maintenance conversion;
SQLite absence does not block legacy reads. Preparation is covered by the context,
specification and planning guides.

### Checks

Verify bodies and live phase evidence at each review gate. Prepared replies must pass parent context/unit checks; retain the named field on refusal. See [context authority](../../docs/context-efficiency.md#portable-lifecycle-hooks).

### Hook body references

Hook rows use ID/hash refs; verify full artifacts before body use. [Wire contract](../../docs/context-efficiency.md#hook-body-references).

Prepared-path admission also checks parent context/identities, document extraction
and necessary ordered omissions. Keep `HOOK_REFERENCE_INVALID` field diagnostics;
rebuild current context after refusal. See [authority and telemetry admission](../../docs/context-efficiency.md#portable-lifecycle-hooks).

[Checks](../../docs/native-models.md#live-phase-evidence).

Gates: docs/reference/platform-suite.md.

One brief budget, `context.brief_max_bytes` (65,536), covers every context and host brief; raise it in the committed `docs/devflow-settings.json` ([limits](../../docs/reference/limits.md)). For public/Claude hydration and the shared host default, see [retained authority](../../docs/context-efficiency.md#retained-workflow-authority). Sparse deltas must match the exact verified change; they and returned full checkpoints must fit the parent byte limit; matching artifacts do not authorize extra units.

## First-use ground interview

After guided setup, inspect existing code, repository documents and inherited
organization rules. Record the project baseline in
`docs/devflow-ground-interview.json` using the
[complete example](../../docs/examples/ground-interview.json). Ask focused
questions only for decisions that evidence cannot establish. Record each topic
as `answered`, `established` with source references, `deferred` with a reason,
or `not-applicable` with a reason. Mark material choices explicitly; material
deferrals block repository-backed planning and work. The agent checks the quality
of decisions and whether each choice is material. Revisit the baseline when
project choices change and reassess affected feature work. Older manifests
without the declaration are compatible and are not retroactively gated.
The [project-context guide](../project-context/GUIDE.md) covers setup; the
[specify guide](../specify/GUIDE.md) covers feature-specific gaps.

## Start, inspect and resume

```sh
df run start --root "$CONTROL" --run-id greeting-run --actor-id implementer-1 --operation-id start-greeting
df harden configure --root "$CONTROL" --input hardening.json --operation-id configure-gates-v1
df run next --root "$CONTROL" --run-id greeting-run --operation-id next-W1 > next.json
ATTEMPT=$(python3 -c 'import json; print(json.load(open("next.json"))["attempt_id"])')
df run status --root "$CONTROL" --run-id greeting-run
df run brief --root "$CONTROL" --run-id greeting-run --item W1
df run gate-status --root "$CONTROL" --run-id greeting-run
df run inspect --root "$CONTROL" --run-id greeting-run
```

`next` issues an attempt token and scoped work package. Save the token for build
verification and result submission. `brief` reads context without issuing a new
attempt. `inspect` is the full record; use compact status/brief for routine work.
Configure gates right after `run start`, before the first `run next`: the first
configure is the agent's own, so choose the gates before any result is known and
mark review gates `pre_review: true`; a later change needs the person's
`gate-change` approval. Then follow implementation, item review, branch review,
acceptance, gate runs and delivery. An active attempt must be resolved or abandoned before retrying.

## Configured hardening example

Copy `hardening.json` and replace its actor. It declares a real argv array for a
unit-suite gate (`-B` avoids new bytecode files during verification); add E2E or red-team commands only when those tools exist. It is configured at run start (above); run the gates once the work is accepted.

```sh
df harden gate --root "$CONTROL" --input "$EXAMPLES/gate.json" --operation-id unit-gate-v1
```

Failed or stale gate proofs block delivery. The agent fixes the cause, renews
verification and affected reviews, then reruns the gate with a new operation ID.
Interrupted execution reports `EXECUTION_INTERRUPTED`; a new execution requires
a new ID. Exact successful retries return committed proof without running again.

Gates default to `exit-status`: exit zero passes; output stays raw. Optional
`timeout_seconds` is an integer 1–1200 (default 900), capped by remaining run time.
Invalid values refuse with `INVALID_GATE_TIMEOUT`. On an enforced run only the first `harden configure` is the agent's own (show that first gate set to the person at delivery): a later one with a different `config_hash` (any gate added, loosened or removed) refuses with `HUMAN_APPROVAL_REQUIRED` (kind `gate-change`) until the person records `run approve` for the exact old and new hash (used once); an identical configuration, or a `--reuse-run-config` that changes only runner identities, needs no approval. Configure records each gate's resolved
`runner` (`which`, `sha256`) and refuses `true`, `:` or `exit 0` (`GATE_COMMAND_NOOP`) and a command that does not resolve to a readable file (`GATE_RUNNER_UNRESOLVED`: make it resolvable and configure again). `harden gate` resolves the command once, as it will run (same cwd, PATH and repository-relative lookup), and refuses `GATE_RUNNER_CHANGED` when that path or its sha256 differs from the configured `runner`; the refusal names the changed gates (`gate_ids`) and the exact recovery command, `harden configure --root R --reuse-run-config RUN_ID --actor-id WHO --operation-id N` (no `--input`; exclusive with it; the actor is journaled), which records the current runners from the run's own configuration. A configure keeps the proof of every gate whose whole configuration (runner path and sha256, argv, `timeout_seconds` and every other field) and the run's `interpreter_allow` are unchanged, and clears the rest, including any proof recorded without a `gate_config_hash` (earlier releases). `--reuse-run-config` refuses a run with no recorded configuration (`REUSE_RUN_CONFIG_UNAVAILABLE`). That same path is recorded as the proof's `runner` (`path`, `sha256`), never looked up again; its realpath is hashed after the repository fingerprint, the command runs by that path, and a path no longer leading to the same file and sha256 after the run fails `GATE_RUNNER_CHANGED`; configurations recorded earlier with no runner run as before. A relative command with a path separator (such as `./.venv/bin/python`) runs by its repository path with its own symlinks unresolved, so a venv interpreter keeps its environment; that path, and any directory symlink on it, must stay inside the repository, and so must its target unless it is a venv interpreter whose `pyvenv.cfg` (the directory above its `bin` or `Scripts`) is in the repository; anything else is unavailable. On Windows a command without an extension, relative or absolute, resolves through `PATHEXT` at that exact path and a bare name through `PATHEXT` on the `PATH`; the on-disk spelling (`python.exe`) is hashed and run, and the same confinement applies to that file. A top-level
`"interpreter_allow":["python -c"]` (or a shell name such as `"pwsh"`) permits that interpreter for `build verify`
([argv binding](../build-work/REFERENCE.md#verification-and-rework)). Gate and test commands run with a minimal
environment (PATH, HOME, LANG, LC_ALL, TMPDIR); add project variables with `"env_allow":["JAVA_HOME"]`
(`--env-allow-json` on `build verify*`); auto-repair sends their values to `harden gate` as data, never its environment. The GitHub CLI gets its token (`GH_TOKEN`, else
`GITHUB_TOKEN`) plus `GH_HOST`, `GH_ENTERPRISE_TOKEN`, `GH_CONFIG_DIR`, `XDG_CONFIG_HOME`,
`DBUS_SESSION_BUS_ADDRESS`, proxy variables and `SSL_CERT_FILE` when set. For structured scanners, use
`"contract":{"kind":"json-report","version":1}`; see
[structured-gate.json](../../docs/examples/structured-gate.json). Version 1 needs
one JSON object with a `findings` array of nonempty string `id` objects. Only an
empty array passes; missing, malformed, oversized or nonempty reports fail even
on exit zero. The example wraps unit tests; replace it with your security scanner.

```sh
df harden configure --root "$CONTROL" --input "$EXAMPLES/structured-gate.json" --operation-id configure-structured-v1
df harden gate --root "$CONTROL" --input "$EXAMPLES/gate.json" --operation-id structured-gate-v1
```

## Optional bounded repair

Existing runs remain manual until a policy is recorded. Copy and adjust
[bounded-repair.json](../../docs/examples/bounded-repair.json), then configure
the selected run. `max_estimated_cost` is a numerical cap in the same unit as
the estimate supplied for each cycle; the caller must provide a known estimate.

```sh
df repair configure --root "$CONTROL" --run-id greeting-run --input "$EXAMPLES/bounded-repair.json" --operation-id repair-policy-v1
df repair status --root "$CONTROL" --run-id greeting-run
df repair next --root "$CONTROL" --run-id greeting-run --operation-id repair-cycle-1 --estimated-cost 0.50
```

`next` claims exactly one cycle before launching the attached implementer's
native worker, reruns the failed configured hardening gates, and records the
remaining failure IDs. It requires native model eligibility; a strict-model
blocker or unknown price never counts as a pass. Replaying a claimed operation
does not launch another worker. If interrupted, inspect the native invocation,
reconcile a stopped orphan through `host model-reconcile`, then explicitly stop
the repair cycle with `repair stop --reason-code HUMAN_DECISION
--confirm-stopped-by ACTOR`. Stop preserves remaining failures and is terminal
for automatic repair on that run. Review findings and item proofs still
require agent-led rework and fresh validation; independent review is renewed
after repository edits.
If the worker returns a terminal failure or the gate runner errors after claim,
DevFlow journals an aborted cycle, its reason and remaining failures. This
stops automatic repair without leaving a claimed lease. A still-running native
invocation keeps the claim until it is reconciled.

## Run-derived improvement cases

Selected runs may opt into redacted improvement traces. Use a real actor ID
for opt-in, then inspect the trace and copy its returned `trace_hash` into
[improvement-case.json](../../docs/examples/improvement-case.json). Feedback
records a case proposal; a different human actor approves the exact returned
`case_hash` before it becomes runnable.

```sh
df improve trace-enable --root "$CONTROL" --run-id greeting-run --actor-id reviewer-1 --operation-id trace-opt-in
df stats trace --root "$CONTROL" --options '{"run_id":"greeting-run"}'
df improve feedback --root "$CONTROL" --input "$EXAMPLES/improvement-case.json" --operation-id feedback-1
```

Approve with `improve case-approve --input APPROVAL.json --operation-id ID`,
where `APPROVAL.json` has the returned `feedback_id`, `case_hash`, a distinct
human `actor_id`, and `"approved":true`. `improve inspect` lists approved
cases. `improve run-cases --input CANDIDATE.json --cwd CHECKOUT` executes the
same approved argv cases against a candidate checkout; the candidate JSON
must include its artifact hash. Save both baseline and candidate results, then
pass them together with `improve compare --input COMPARISON.json`. Case and
scoring-version mismatch blocks comparison. `improve retrospective --input
TRACES.json` groups cited feedback by owner without editing the plugin.
The artifact hash is a caller-supplied label: the runner does not select or
verify that artifact, and comparison accepts supplied result JSON. Prepare
and review separate baseline/candidate checkouts and attest their results
before treating a quality delta as evidence for a revision.
Trace output omits prompts, worker output and repository content. Missing
runtime usage is unknown; byte estimates do not establish token savings.
For model suitability, approve cases tagged `specification`, `coding`,
`debugging` and `review`, then supply actual host/model/version-bound results
to `improve model-evaluate --root "$CONTROL" --input INPUT.json`. The
[illustrative input](../../docs/examples/model-suitability.json) shows the
shape but cannot itself authorize a model: its cases are not in the journal
and its results are invented. A passing report needs human review and a
new plugin policy release. Runtime host/model revision checks still apply;
no automatic provider mapping ships.

## Optional host Goals

Ask DevFlow to show `host goal-status` for the attached binding. It returns a
contract hash, verification surface, constraints and blocked condition. After
the user authorizes that exact condition, activate `/goal` in the current
Codex or Claude session and fill
[goal-binding.json](../../docs/examples/goal-binding.json) with the active
binding, opaque host reference, contract hash and authorizing actor. Record it
with `host goal-bind --root "$CONTROL" --file goal-binding.json
--operation-id goal-bind-v1`. The host Goal's completion signal never replaces
DevFlow proof, independent review or delivery approval. On cross-host handoff,
the destination reviews the carried contract and activates a new Goal with
fresh authorization. See the [Codex](../../adapters/codex/GOALS.md) and
[Claude](../../adapters/claude/GOALS.md) adapter notes.

## Delivery example

After all gates pass, set `REPOSITORIES_JSON` to a JSON object mapping `app` to its
absolute location, base commit and exact current head (see the review guide).

```sh
df delivery prepare --root "$CONTROL" --run-id greeting-run --repositories-json "$REPOSITORIES_JSON" --outcome retained-branch > manifest.json
HASH=$(python3 -c 'import json; print(json.load(open("manifest.json"))["manifest_hash"])')
df delivery verify --root "$CONTROL" --run-id greeting-run --manifest-file manifest.json --confirm-hash "$HASH" --repositories-json "$REPOSITORIES_JSON" > verified-manifest.json
```

Ask the human to choose and authorize the exact outcome. After performing that
choice, write `actual-result.json` with `outcome`, every `repository_heads` entry,
and `authorization: {approved: true, actor_id, manifest_hash, action}`. The action
is `delivery.retained-branch` or `delivery.local-merge` for this command.
Local merge also needs matching `merge_commits`. New PR outcomes use `pr open`
with action `delivery.pull-request` after verified GitHub ruleset setup. It
creates or finds the exact-head PR, posts a pending required status, and keeps
the run active for a separate full PR review. Use `review pr-package`, attach a
distinct `pr-reviewer`, record its every-file verdict, then `pr publish` and
`pr complete` only on a fresh passing package and confirmed GitHub status.
After a published changes-requested report, `pr rework` reopens all item proofs,
reviews, acceptance and hardening. The implementer repairs, renews these gates,
pushes a new head, and uses `pr refresh` with a newly verified manifest before
another package. After two automatic correction rounds, a later rework needs
independent human direction. A human decision is scoped to an exact finding;
only an accepting choice can precede a pass, and no choice waives CI.
For a PR changed externally, `pr sync` reopens those gates before the same
refresh sequence; DevFlow has no background watcher.
Historical PR delivery records remain readable. The helper never merges a PR.

Once the authorized direct result is recorded, or `pr complete` records a
ready-to-merge PR, close the build report with this one-time question:
“Would you like me to update the [DevFlow Codex site](https://devflow-field-guide.waygent.chatgpt.site/)
with this build?” Ask for documentation-only builds too. This is an agent prompt,
not a helper command or a delivery gate. A no or no answer leaves the recorded
build complete; a yes starts a separate site-update task. Never publish site
changes from the prompt alone before the user answers.

For example, after reporting the delivered branch and test results, say:

> The build is delivered and the required checks passed. Would you like me to
> update the [DevFlow Codex site](https://devflow-field-guide.waygent.chatgpt.site/)
> with this build?

```sh
df delivery record --root "$CONTROL" --run-id greeting-run --manifest-file verified-manifest.json --actual-result-file actual-result.json --operation-id deliver-greeting
```

## Outputs and recovery

If required context preparation blocks, use [preparation recovery](../../docs/context-efficiency.md#preparation-recovery). Distinguish worker time from input preflight and byte limits; resolve the reported phase before starting work.

Expect durable run status, attempt tokens, gate stage and bound delivery records.
Fresh sessions resume by root/run ID. Missing verification, mandatory unresolved
findings or incomplete acceptance prevent delivery. Historical delivered records
remain readable after later repository edits or relocation.

### Initialization example

Say “start DevFlow in this project.” Workflow discovers the Git/worktree root,
initializes `.devflow/control` and excludes runtime state locally. Existing records
are reused without converting legacy storage. New roots use format 2; it requires
standard-library SQLite support. Multiple resumable runs require a selection.
Missing compatible Python or required SQLite support is diagnosed; the plugin does not bundle an interpreter. See [hosts](../../docs/hosts.md).

### Initialization recovery

An interrupted first-root initialization may leave a durable initialization intent.
Use `state compact --root ROOT --resume --operation-id NEW_RECOVERY_OP
--actor-id ACTOR` with a fresh recovery ID and the authorized recovering actor (not necessarily
the first-work actor). Retry that recovery with its same ID/actor. Then retry the original first-work
request with its original ID. Do not consume that first-work ID for recovery.
This differs from interrupted compaction, which resumes with its original
compaction ID and actor. Recovery validates root/layout/schema and preserves a
newer selected tail. A late legacy writer or unverifiable database blocks
activation; preserve both histories for diagnosis rather than resetting to empty.
Missing SQLite is checked before creating a new initialization intent.

```mermaid
flowchart TD
    Init[Initialize project] --> Existing{Existing legacy journal?}
    Existing -->|Yes| Legacy[Reuse v1 without conversion]
    Existing -->|New root| Runtime[Check Python and SQLite]
    Runtime --> New[Initialize v2 atomically]
    New --> Interrupted{Initialization interrupted?}
    Interrupted -->|Yes| Recovery[Fresh recovery ID; verify authority]
    Recovery --> Retry[Retry first work with original ID]
    Interrupted -->|No| Work[Continue guided workflow]
```

## Host usage example

Read [canonical guidance](../../docs/hosts.md). Stage routing is declared in this skill.

## Repository specification preflight

Repository-backed specifications use one live file gate before plan validation
and readiness, run start, host handoff preparation/acceptance, and delivery
preparation/verification/recording. Both visible JSON and deterministic Markdown
must match the approved receipt. Read-only readiness and delivery inspection
report drift without recording invalidations. Matching files can use the prior
approval when no earlier mutating check recorded an invalidation. Mutating work
records observed drift; after that, restoring files does not revive approval.
Repair and store the pair when necessary,
then ask the human to approve it explicitly with a new operation ID. Historical
receipts remain readable; journal replay does not read repository files. Changes
that occur and are restored between checks cannot be detected.
New or edited repository-backed specifications need a titled Mermaid diagram in
their authoritative JSON before approval. The deterministic Markdown companion
renders it for human review. The agent checks its meaning and syntax; the helper
checks its shape and presence. Previously approved repository content without a
diagram remains usable until it changes.

Legacy journal-backed specifications remain usable under their existing approval
checks. To move one to visible files, ask the agent to migrate the specification
from the explicit control root into a registered repository and a new relative
JSON path (for example `docs/specs/greeting.json`). The agent uses
`spec migrate --root <source-control-root> --repo-id <target-repo-id>
--path <relative-json-target> --operation-id <stable-migration-id>`. It copies the
actual recorded JSON, preserves its content hash, creates the Markdown companion,
and never overwrites either target. It does not reconstruct absent JSON from a
hash. Retrying the same operation ID returns the recorded candidate receipt; a
different target needs a different ID. Migration creates no approval: human
reapproval is required before new work uses the candidate. Installed plugin
files and `.devflow` are never specification targets.
If the migrated JSON lacks a diagram, add one with `spec store`, review the new
Markdown and hash, then approve; the migration command preserves the original
JSON and does not invent a diagram.

Migration writes visible files before recording the journal receipt. An external
interruption between those steps can leave a candidate without a receipt. Inspect
and recover those files explicitly; retrying does not overwrite them. The live
specification check is a command preflight, not an atomic filesystem snapshot
with the subsequent journal commit.

A retry of a committed host handoff first validates the original request hash and
returns its recorded receipt before checking live specification files. Changed or
missing files cannot alter that read-only retry. A changed request with the same
operation ID reports an operation conflict. New handoff operations still require
the live pair gate.


## Governing-document evidence

Read [canonical guidance](../../docs/reference/governing-inputs.md#governing-document-evidence). Stage routing is declared in this skill.

## Guided organization and project setup

Open an existing Git project and invoke workflow or project-context. The agent
inspects the repository without writing documents, including from nested directories.
Choose project-only (the default), attach an accessible organization Git URL, or
create a local organization with a name and an explicit absolute directory outside
the project. DevFlow creates necessary folders and a visible `docs/devflow-context.json`.
Existing documents are adopted through explicit category, path and rule IDs; their
contents are preserved. Repeating setup preserves an existing manifest and validates
its organization source. Change an existing manifest through the document proposal
and approval workflow rather than rerunning setup with another choice.

Attachment validates reachability, remote identity, the organization manifest and
rule documents before writing a project manifest. It creates an excluded runtime
checkout under `.devflow/org/`; use the returned `org_checkout` when resolving context.
Local organization creation writes and locally commits an empty organization manifest;
it creates no remote repository and publishes nothing. Optional remote URLs must
already contain an accessible organization with the same stable identity. Prefer
attachment for an existing remote. No policy text is generated or automatically approved.

Local paths and file URLs are labeled local-only. Another host must resolve the same
source; missing or inaccessible organization sources block setup recovery and handoff.
Do not silently substitute cached organization policy. Newly created empty manifests
supply no policy until humans author and approve governing documents.

```mermaid
flowchart TD
    Open[Open existing Git project] --> Inspect[Read-only document inspection]
    Inspect --> Choice{Choose setup}
    Choice --> Project[Project-only default]
    Choice --> Attach[Validate existing organization Git URL]
    Choice --> Create[Explicit local organization directory]
    Attach --> Valid{Reachable and valid?}
    Valid -->|No| Block[Block without project manifest]
    Valid -->|Yes| Adopt[Adopt existing documents]
    Create --> Adopt
    Project --> Adopt
    Adopt --> Manifest[Create or preserve visible manifest]
    Manifest --> Ground[Ground interview: establish or ask missing choices]
    Ground --> Fresh{Organization HEAD current?}
    Fresh -->|No| Recover[Block stale checkout; explicit recovery]
    Fresh -->|Yes| Human[Human policy review and approval]
```

### Recovering a stale organization checkout

Setup and governing-document resolution verify that the selected organization
checkout HEAD matches the Git source's advertised HEAD. A mismatch returns
`GOVERNING_SOURCE_STALE` before reading effective organization policy. Fetching
updates remote references but does not move the checkout. DevFlow never silently
resets or checks out a user repository. Ask the agent to select an up-to-date clone,
or explicitly authorize updating the chosen checkout after preserving local work.
For a stale generated `.devflow/org/` checkout, ask the agent to preserve or remove
that runtime clone and rerun guided setup to clone the source anew. Retry context
resolution and policy review afterward. Source HEAD must be advertised and reachable;
custom pinned older revisions are not currently supported.

## Control-state maintenance

The harness explains and runs maintenance; users do not need skill names or
storage internals. Begin with `state compact --root ROOT --dry-run` (also the
default). Use the returned `plan_hash` for apply. Maintenance inspection reads recorded authority without mutating live
input preflight; unapproved application Markdown need not be repaired for this
inspection. Preserve history and existing active runs.

Apply only an authorized exact plan with `state compact --root ROOT --apply
--plan-hash HASH --operation-id OP --actor-id ACTOR`. Quiesce old clients first.
Use `--details` to review all bound files/reasons; changed head, policy, files or
pins require a fresh plan. Resume interrupted compaction with `state compact
--root ROOT --resume --operation-id ORIGINAL_OP --actor-id ORIGINAL_ACTOR`.
`state verify --root ROOT --full` checks complete history; `state backup --root
ROOT --output PATH --operation-id OP --actor-id ACTOR` makes a consistent backup.

For v2 unreachable content, `state gc --root ROOT --dry-run` reports candidates;
apply requires the same plan hash, explicit operation and actor. Unknown content
is retained or blocks proof. Never age-delete archives, active runs or pins.
Inspect `state pins --root ROOT`; `state pins --root ROOT --reconcile
--operation-id OP --actor-id ACTOR` releases only reservations with provably
stopped OS owners and matching root identity. Native/repair work still needs its
separate stopped-worker reconciliation.

Post-terminal compaction is off by default. `state policy --root ROOT --file
POLICY --operation-id OP --actor-id ACTOR` records schema-1 settings with boolean
`post_terminal_compaction`, for example
`{"schema_version":1,"post_terminal_compaction":false}`. Enabling it never converts a legacy root or runs GC.
On v2, the helper attempts compaction after delivery/discard commits only when no
work remains in flight. Busy/failure diagnostics leave the terminal result valid.
See [maintenance details](../../docs/reference/control-maintenance.md).

```mermaid
flowchart TD
    Request[Requested maintenance] --> Dry[Read-only dry-run; no live approval repair]
    Dry --> Auth[Authorized exact plan, actor and operation]
    Auth --> Safe{Current plan and no in-flight work?}
    Safe -->|No| Refuse[Explain blocker; preserve authority]
    Safe -->|Yes| Apply[Backup, verify and apply under coordination]
    Delivered[Terminal event committed] --> Opt{Opted-in v2 and idle root?}
    Opt -->|Yes| Best[Best-effort compaction; terminal receipt unchanged]
    Opt -->|No| Keep[Keep successful outcome; no migration or GC]
```

## Governing input reassessment

Read [canonical guidance](../../docs/reference/governing-inputs.md#governing-input-reassessment). Stage routing is declared in this skill.

## Completed-item verification recovery

After all implementation commits, inspect the gates. For completed code items
whose proof is stale, use [reverification](../build-work/REFERENCE.md#reverify-completed-work)
with qualified recorded RED and freshly executed GREEN. The same run and its
history are retained; there is no need to abandon it or remove implementation.

## Item review corrections

Item packages prepared with `--item ID` reopen that item on a valid independent
`request-changes` verdict. Follow the returned retry action; fix findings, renew
verification and prepare a fresh item package. See [correction recovery](../review-work/GUIDE.md#item-correction-recovery).

## Approve generated manifests during setup

Use the setup response's exact proposal/diff and selected control root to obtain
required human governing approval during setup. Handle a pending proposal before
proceeding; no content is auto-approved. See [approval-ready setup](../project-context/GUIDE.md#approval-ready-setup).

## Deployment compatibility questions

For unresolved deployment-release and performance-reliability topics, the ground-interview helper returns prompts about cached clients meeting new pages or APIs, static asset versioning and rollback, and reliability under mixed asset versions. Establish actual project behavior from evidence or ask the user; these are guidance within existing topics, not additional readiness gates. Answered and justified not-applicable topics stay resolved.

After item-bound request-changes, gate status routes the pending item to implementation/retry even if its historical GREEN still matches the repository. Only a new proof-bound passing result completes the retry.


## Opt-in enforcement development foundation

Explicitly adopted runs apply versioned clarification checks at affected action
boundaries. Preserve actual user-answer provenance and renew stale preparation;
read-only assessments remain possible. New runs select shared enforcement; historical runs require explicit adoption. Specialist review and bounded repair use these foundations; see [current scope and developer contracts](../../docs/reference/python-enforcement.md).

Final authorization honors current blockers even when the historical stage label
is delivery. Native reservations bind the exact attachment and budget; diagnostic
review remains distinct from implementation acceptance. Standalone execution/review/completion
records use their own review contract without a fake workflow specification.
Work and probe attempts have separate counters sharing cost and elapsed budgets.
Recovery requires actual coordinator absence plus an exact worker-stop attestation.

```mermaid
flowchart LR
    Adopt[Explicitly adopted run] --> Check[Current action and question checks]
    Check -->|Affected unresolved question| Ask[Record and classify actual user answer]
    Ask --> Check
    Check -->|Allowed dispatch| Reserve[Reserve shared budget and separate work or probe attempt]
    Reserve --> Launch[Recheck current source and questions immediately before effect]
    Launch --> Existing[Existing verification and review gates]
```


## Versioned review policy (development)

New runs select the risk-based review contract; historical runs need explicit
quiescent adoption. Unknown risk requires all substantive perspectives and cited
exemptions cannot be inferred from filenames. Recording risk does not dispatch a
reviewer or prove coverage; [current implementation scope](../../docs/reference/adversarial-review.md)
describes explicit dispatch, bounded execution and remaining limitations.

```mermaid
flowchart LR
    Scope[Current selected scope] --> Policy[Versioned policy and risk facts]
    Policy --> Unknown{Complete current evidence?}
    Unknown -->|No| All[Conservatively require all perspectives]
    Unknown -->|Yes| Required[Code and test plus triggered architecture/security]
    Required --> Confirm[Independent branch confirmation remains required]
    All --> Confirm
```

## Selected-policy review coverage

Current-policy stages use [shared report and coverage gates](../../docs/reference/adversarial-review.md#content-bound-reports-and-effective-coverage).
Each actual perspective inspects the full required artifact; source, model,
questions and proof bindings must remain current. Important findings cannot be
erased by a later pass. Independent whole-scope code review confirms risk, while
requirement acceptance remains a distinct stage. Standalone selected-scope review and explicit bounded repair use the same
evidence gates.

```mermaid
flowchart LR
    Item[Current item coverage] --> Branch[Whole-scope coverage and risk confirmation]
    Branch --> Acceptance[Independent requirement acceptance]
    Acceptance --> PR[Exact-head PR coverage when selected]
    PR --> Delivery[Existing authorized delivery decision]
```


## Explicit review and repair state

The [versioned orchestration policy](../../docs/reference/adversarial-review.md#bounded-orchestration-state)
extends one-shot repair only when the user authorizes exact finite limits and the
shared model budget hash. `repair status` and resume/host views then return a pure
next action, including actual pending question text. A worker exit does not bypass
RED/GREEN, configured checks, current packages, independent review or original
finding closure. Waiting retains elapsed limits. Bookkeeping does not launch work;
use the explicit [bounded driver](../../docs/reference/adversarial-review.md#bounded-live-execution) to execute authorized steps.

```mermaid
flowchart LR
    Policy[Exact finite user policy] --> Clarify[Current intent and actual questions]
    Clarify --> Red[Relevant RED and fix rationale]
    Red --> Worker[Actual implementer]
    Worker --> Verify[Cheap checks and linked GREEN]
    Verify --> Reviews[Fresh packages and independent required reviews]
    Reviews --> Close[Original constituent closure]
    Close --> Progress{Verified progress and remaining limits?}
    Progress -->|Rework| Clarify
    Progress -->|None or exhausted| Stop[Actual blocker and next action]
    Progress -->|Live evidence current| Final[Distinct final gates]
```


## Local review outcomes

Read the [summary and conservative reuse contract](../../docs/reference/adversarial-review.md#reuse-and-local-outcomes)
for read-only scope metrics, unknown costs/escapes, original-receipt reuse and
explicit later reports. These commands do not add model calls or replace gates.

```mermaid
flowchart LR
    Records[Selected retained metadata] --> Summary[Counts, wall span, summed time and unknowns]
    Original[Original assessment and exact package] --> Bindings{All current bindings valid?}
    Bindings -->|Yes| Reuse[Record original receipt without execution]
    Bindings -->|No or PR| Renew[Required fresh assessment and gates]
    Later[Explicit later report linked to original review] --> Escapes[Confirmed report count]
    Escapes --> Summary
```


## Dispatch integrity and configured-check repair

Follow the [dispatch and repair safeguards](../../docs/reference/adversarial-review.md#final-dispatch-and-repair-safeguards).
Check full input bytes before/after workers and effective settings before a turn;
retain actual execution separately from report acceptance. Explicit mapped failed
pre-review checks can initiate code repair without inventing findings. Unknown
scope and kind-specific proof gaps require a handoff. Deferred nonmandatory
minor findings remain visible; independent perspectives share a source round.

```mermaid
flowchart LR
    Configure[Configure actual model] --> Before[Validate effective settings and full input]
    Before -->|Valid| Worker[Actual independent worker]
    Before -->|Rejected| NoLaunch[Retain known nondispatch; no refund]
    Worker --> After[Validate full input again]
    After -->|Intact| Admit[Admit report under current gates]
    After -->|Changed| Block[Retain actual work; reject assessment]
    Gate[Actual failed pre-review check] --> Mapping{Explicit same-repository items?}
    Mapping -->|Yes| Repair[Authorized code repair and independent review]
    Mapping -->|No| Handoff[Require scope clarification]
```

## Recovery when reviewer mappings are absent

The agent can prepare an exact run-scoped reviewer-model proposal and record the human's confirmation. Authorized native calls require observed provider/model/high effort; receipts disclose unvalidated suitability and unknown model revisions. Existing independent perspectives, acceptance, test-quality and spending controls remain. The permission covers only the listed review roles in that run; it cannot authorize implementation, repairs or standalone sessions. A revocation invalidates affected coverage without deleting the original execution evidence. See [review-work](../review-work/GUIDE.md#run-scoped-observed-reviewer-choice). Unmodified v0.3.19 has no such route; source edits alone do not upgrade an attached run.

```mermaid
flowchart LR
    Route[Reviewer route blocked] --> Consent[Exact human-approved run and model scope]
    Consent --> Observe[Actual native settings and independent output]
    Observe --> Gates[Existing current review and acceptance gates]
    Gates --> Delivery[Separate authorized delivery decision]
```

The agent supplies an explicit bounded context for authorized reviewers and verifies human/agent actor separation. Independent acceptance output seals its requirement-level decisions; a caller cannot substitute them at acceptance. Readiness and the prepared delivery manifest disclose any unvalidated reviewer suitability used by the run. A genuine released-validated route remains available without selecting the run-scoped authorization.

## Host delegation input errors

`host delegation-prepare` requires a JSON object. A non-object request returns the JSON error `NATIVE_INPUT_REQUIRED` with exit status 2. A prompt over `native.invoke_prompt_max_bytes` (65,536 by default) returns `NATIVE_PROMPT_OVER_LIMIT`, which names the setting to change. Source CI checks undefined Python names separately from runtime tests. Unparseable CLI JSON input returns `INVALID_INPUT`; a command's own rejection of parsed input returns `REQUEST_REJECTED`. Gate validators report named failures on stderr instead of hiding them ([developer commands](../../docs/developer-cli.md)).

## Blocked-action diagnostics

`run next`, `host check` and TaskCompleted decisions expose top-level `blocker_ids` and `recovery`. Their message shows the policy reason, a colon and comma-separated blocker IDs, then, on the next line, the first recovery entry rendered as one line; the full `recovery` list (at most 8 entries) is in the JSON. For example, a missing implementation contract names `contract:IMPLEMENTATION_CONTRACT_MISSING_OR_STALE`; inspect the named blocker and supply its required evidence before retrying. Completion decisions retain their existing `blockers` and `policy_decision` fields. No `host complete-task` command exists.
When every item is complete, `run next` refuses `NO_ELIGIBLE_WORK` with what is pending: each blocking question (`question:<id>`, the person's `enforcement answer`) and the next review phase (`phase:item-review`, `phase:branch-review` or `phase:acceptance`) with its `review package` command.

## Gate failure evidence

[Raw failures/recovery](../../docs/reference/platform-suite.md#failed-command-fields): errors grant no retry/reconciliation.

## Retained review evidence

One guard protects fresh review use and appends. Cached facts retain integrity
checks; a new gate still verifies phase files. Follow
[review recovery](../../docs/native-models.md#live-phase-evidence).
