# DevFlow hosts

`host brief` validates the current binding and uses the same
[complete task-view builder](context-efficiency.md#complete-task-views) as run
briefs, including live input checks and required-context byte limits.
Authoritative journal/input preflight runs in the parent, followed by the shared
bounded composition worker. Required failure blocks read/dispatch. The worker
deadline excludes preflight; see [preparation recovery](context-efficiency.md#preparation-recovery). Large complete views travel through content-addressed artifacts
instead of overflowing the hook's inline response.
Attached Claude SessionStart rebuilds full context, including after compaction.
Ordinary repeated prompts still deduplicate only after live checks. An oversized
inline view exposes its control envelope and complete artifact reference with
`context_complete: false`; load that artifact before model work. Native workers
always receive the complete view directly and never reuse a previous worker's
checkpoint.

One package contains `.codex-plugin/plugin.json`, `.claude-plugin/plugin.json`,
`.claude-plugin/marketplace.json`, the shared `skills/`, helpers and all
guides/examples. The marketplace entry selects the repository root as the
Claude plugin source; the private `wgentil/devflow` repository now serves it
from `main`. Users manage
each host installation separately. Upgrades never happen automatically. Release identity hashes
skills, helpers, adapters, policy and manifests; relocated copies have the same identity.

The package requires an existing Python 3.11+ interpreter on macOS/Linux. It does
not provision Python. Claude hooks now use shell-free exec form with `python3`
and a plugin-root argument; native Windows script checks and actual host event dispatch are separate
[validation gates](windows-validation.md). Live installed event acceptance remains unverified. Missing runtime is an installation diagnostic; no environment
variables or manual helper paths are part of user onboarding.

Invoke workflow from the project after enabling the plugin. Capture the loaded
release when reading workflow instructions; after an upgrade, reload/restart and
explicitly refresh attachment. Unknown loaded release blocks attachment/handoff.

Attach also records a per-file digest manifest (`release_manifest`) over the same
files the release identity hashes. Bindings recorded before this field existed
replay unchanged and still report the fingerprint mismatch, without file names.
A `RELEASE_MISMATCH` refusal then says exactly what changed: the `added`,
`removed` and `changed` package paths, stray backup files (`*.orig`, `*.rej`,
`*.bak`, `*~`), the loaded and installed versions, and `matching_package_root`
when the binding's recorded install still has the loaded release. The refusal's
`blocker_ids` and `recovery` (also on the hook decision) name the ways out:
restore the listed files, run the CLI at `matching_package_root`, or refresh the
attachment with `host attach --file <attach.json> --loaded-release <release.json>`
(the path of the file holding `run.py version` output; at skill load the host
runs `run.py version > release.json` and keeps that file, never the release_id hash)
where the attach file carries the binding's identity, its `revision` and
`"refresh": true`; the loaded descriptor is the current install's, so the
binding re-binds to it. The file list is a `restore-release-files` decision entry
(capped, with an `omitted` count); when the versions are equal and files changed
in place, refresh is a `release-refresh-approval` decision, because it accepts
those files as the new baseline, while a plain version upgrade keeps a plain
command. A refresh must keep the binding's plugin and protocol; otherwise it is
refused with a fresh-attach recovery. Attach, handoff and resume refusals compare
the two descriptors (no file list) and point at reloading or aligning releases.
Building the explanation never raises: a missing
manifest, unreadable file or missing root gives a partial explanation. A prompt
event does not run the release check, so it never raises `RELEASE_MISMATCH`; a
task-completion check refuses with it.

Codex uses explicit completion checks. Claude's completion adapter is implemented
and has passed a real local-load smoke. Isolated Codex and Claude marketplace
installs succeeded for earlier releases. Scoped native model workers also passed
live CLI smoke tests; these are separate from current-release end-to-end workflow
validation. See the [validation report](cross-host-validation.md).

Packaging contracts: [Codex packaging](https://developers.openai.com/plugins/build/plugins)
and [Claude manifest](https://code.claude.com/docs/en/plugins-reference).

## Explicit attachment

The agent records a host/session/actor and role against a selected run. One
implementer owns a run; separate item, branch, acceptance and PR reviewers attach to prepared review packages.
A native reviewer needs no attach step: `review dispatch` takes the reviewer scope
(role, package_hash, perspective, item_id) and creates its binding under the run's
reviewer authorization, one command per perspective. See
[specialist dispatch](reference/adversarial-review.md#actual-specialist-dispatch).
All actors that implemented the run remain excluded from independent review.
Task mapping explicitly names the item/latest token or exact review package.
Unmapped tasks are ordinary host work. Detach preserves attempts and release history.

Locators under `.devflow/hosts/<host>/<hashed-session>.json` contain only control
root and binding ID. Journal state grants ownership. Retrying committed attachment
repairs a missing/corrupt locator; locator edits cannot grant ownership. Mutating
commands from attached sessions include binding ID/revision, checked again under
the journal lock. Unattached trusted developer CLI access remains supported.

## Handoff and upgrades

Prepare names the source revision and destination host/actor (session may be
chosen later). Source ownership remains active until destination acceptance.
Acceptance uses the destination's installed helper, rereads both package contents
and atomically transfers ownership under CAS without changing the attempt token.
Every mismatch leaves the original owner active. Detach/resume checks the last
owner's release; detaching cannot bypass parity. Matching older releases work.
An active bounded-repair claim also blocks handoff and mapped task completion.
Reconcile a stopped native invocation and stop its repair cycle before changing
ownership; the old owner remains active throughout.

For a new handoff preparation or acceptance, the helper rereads the approved
repository specification pair and applicable project and organization governing
documents. The organization checkout must be registered under its manifest ID,
reachable at its Git URL and at the source's current HEAD. An edited applicable
policy returns `DOCUMENT_APPROVAL_REQUIRED` for the owning repository and path;
the source host keeps ownership. Ask DevFlow to present the exact before/after
diff and hashes, obtain a separate human document approval, then reassess the
handoff with a new operation ID. Specification approval and a Git commit do not
authorize a policy edit. If the source HEAD has moved, preserve local checkout
work and select or explicitly update a current checkout before retrying; fetch
alone does not move its checked-out HEAD. Unreachable or local-only organization
URLs must be made reachable to the destination. See the
[governing approval sequence](examples/governing-approval.md) and
[setup recovery](setup-and-usage.md#recovering-a-stale-organization-checkout).

Preparation records the effective governing digest. Acceptance checks it again
before ownership transfers, so a policy change after preparation requires
reassessment. A retry of an already committed handoff validates the original
request hash and returns its recorded receipt before the live input check. It
does not transfer ownership again; changing that request with the same operation
ID returns `OPERATION_CONFLICT`.

## Optional Goals

`host goal-status` returns the current journal-derived completion contract and
hash. With explicit user authorization, an agent activates `/goal` in its own
host session and records an opaque reference using `host goal-bind`. Codex Goals
are thread-scoped; Claude Goals are session-scoped. Both host command surfaces
exist, but DevFlow does not claim a portable API to create, pause or inspect
them programmatically. See the [Codex adapter](../adapters/codex/GOALS.md) and
[Claude adapter](../adapters/claude/GOALS.md), grounded in their respective
official guides. `goal-status` reports `manual-host-goal-lifecycle` to make
that limitation explicit.

The binding records the exact run, release, host, contract hash and user
authorization. Goal status never grants a DevFlow gate. On handoff, the source
Goal reference stays with its host; the destination sees a fresh contract and
must obtain a new authorization and Goal. Repair exhaustion and user pause
remain blockers regardless of host Goal state.

After intentionally aligning installations, reload instructions and explicitly
refresh the existing attachment with its revision. For a detached binding, use explicit resume with the exact detached revision and
unchanged identity. Resume checks protocol/schema compatibility and preserves the
previous release in history; it cannot transfer ownership or bypass an active owner.
Compatible refresh/resume preserves
attempts and immutable release history. Unsupported journal contracts require a
separate migration; DevFlow never installs or chooses an upgrade.

A session bound to a delivered or discarded run can attach to a different active
run using a new binding ID. One journal event detaches the terminal binding and
clears its old task mappings, then activates the new binding. The CLI rewrites
the locator and task index; retry the same attach operation ID to repair those
caches after an interruption. A running native worker or claimed repair cycle
blocks this transition. Refresh remains limited to the same run, and an active
prior run still requires detach or handoff.

## Model profiles and lifecycle

Specification/planning/debugging/review/acceptance/security request deep-reasoning
(high supported effort); bounded implementation requests efficient-coding (moderate
supported effort); narrow scans request fast-analysis. Deterministic tests/indexing/
journal/calculations and delivery-record checks never dispatch a model. Designing tests and diagnosing failures
are model work, distinct from executing tests.

This release ships profiles but no capability-validated provider defaults. Runtime
availability does not prove suitability. Portable adapters disclose advisory
recommendations and do not configure an existing parent conversation. The library resolution
engine supports validated ordered mappings, pins, allowed fallback lists, effort and
sourced numerical cost caps. Production discovery uses Codex app-server model/list
or a Claude selected-model native probe. Native workers apply model/effort controls
and journal actual host model observations; Claude effective effort is unknown.
Claude workers launch isolated: prompt on stdin, `--setting-sources ""`, a `--settings`
file that disables hooks and allows only the working directory (plus read-only access to
the control root's `context-artifacts` and the repositories a review package cites), a minimal environment
(PATH, HOME, LANG, the three Claude routing overrides and, when set, USER, CLAUDE_CONFIG_DIR,
ANTHROPIC_API_KEY/AUTH_TOKEN/BASE_URL, proxy and CA settings; never GITHUB_TOKEN or GH_TOKEN) and no Bash unless an
allowlist is given. USER is passed because on macOS the Claude CLI finds its claude.ai login in the keychain through
it; without it the worker reports "Not logged in". Codex launches and the Codex `--version` probe never receive USER. Each backend resolves its host once, on the absolute entries of the PATH its launch
uses, and starts that absolute path; relative and empty PATH entries (and, on Windows, the current
directory) are never searched and are dropped from the worker and Codex launch PATH, so a project cannot
supply its own host or `node`. A host whose real path, or any file it launches, is inside the project, the
control root or a registered repository is refused (`NATIVE_UNAVAILABLE`) even through an absolute entry:
install the backend outside the project. Such absolute entries stay on the worker PATH for its tooling. For a
`#!` script host on POSIX, the interpreter (an absolute `#!` path, or `env <name>` found on the launch PATH) is
held to the same rule and hashed into the receipt's `launch`, so a same-version interpreter swap within a run is
`WORKER_BACKEND_CHANGED`; an interpreter that cannot be determined is unavailable. A POSIX host must be a native
executable (Mach-O or ELF), or a `#!` script whose interpreter is one and is not `env`: any shell-wrapper
launcher (such as pnpm's `#!/bin/sh … exec node …`, a Nix `makeWrapper` wrapper or a distro launcher script), an
interpreter that is itself a script (such as an asdf shim) and an `env -S` line that sets PATH are refused
(`NATIVE_UNAVAILABLE`); install with the npm or native installer, or put a real `node` binary
first on an absolute PATH entry outside the project. Known limit: a version-manager shim that is a native binary
and picks `node` from project config (mise- or Volta-style) is accepted, and the `node` it picks is not hashed.
Containment compares file identity, so letter case and links do not matter. Run and standalone session receipts
record the host `backend` (path, sha256, version, and `launch`/`shim` where recorded); a different executable
within a run or session is refused with `WORKER_BACKEND_CHANGED`. Every entry point pins the host this way before
it starts any host process, the Codex app-server, auth status, `--help` and `--version` included: native
invocation, run model probe, `host model-discover`, handoff and repair discovery, and session reviews and
repairs. A session's own artifact and lease stores and its repositories count as protected trees; session
receipts recorded before this release have no `backend` and constrain nothing.

An updated host is re-pinned in place within a run, between attempts. The host must stay at the same resolved
path: when the executable there has a different sha256 and reports a different version (for example an npm-installed
CLI updated in place), the next `run next` or `run retry` runs the re-pin step before it issues the attempt, and
`host backend-repin --root <control> --binding-id <id> --revision <n>` runs the same step by hand between attempts.
An update that changes the resolved path (an installer that switches a version symlink to a new directory) is not
re-pinned: it still refuses with `WORKER_BACKEND_CHANGED` and needs a new run.

The step resolves the host with every check above (project, control root and registered repository, wrapper,
interpreter), hashes it, and only then runs the bounded `--version` probe. It journals one `backend-repin` event
naming the path and the old and new version and sha256, and records the run receipt `backend-repin:<n>` (the next
free id; `host model-receipt` cannot use that prefix); `run inspect` shows both pairs. Later invocations compare
only against that receipt and those after it, per host. Never re-pinned, each refusing as before
(`WORKER_BACKEND_CHANGED`, or `NATIVE_UNAVAILABLE` for a host that fails an identity check): a changed path or
launch chain, a host inside a protected tree, a wrapper, a bad interpreter, a same-version executable with a different
sha256 (a swap, not an update) and a version that cannot be read. The refusal that precedes any host process cannot
learn the version, so it offers `host backend-repin` for a same-path sha256 change; the command itself probes, and
every refusal it returns offers no re-pin, and `run next` and `run retry` refuse such a change with the same
`WORKER_BACKEND_CHANGED` instead of issuing an attempt, so a recovery never loops. While an attempt is active the recovery
is `run abandon`, then `run retry` (which re-pins before it issues the new attempt); `host backend-repin` assesses the
host first (path and hash, no probe) and refuses a possible update with `ATTEMPT_ACTIVE`. If another process re-pins
first, the command refuses with `BACKEND_PIN_SUPERSEDED`: run it again. Runs
recorded before this release replay unchanged: their receipts are all invocation receipts, and the pin is the first.

The Codex app-server gets the minimal environment plus, when set, CODEX_HOME,
OPENAI_API_KEY/BASE_URL/ORG_ID, proxy and CA settings; never GITHUB_TOKEN or GH_TOKEN.
See [native usage and recovery](native-models.md).
The default validated route blocks when mapping, configuration or effective identity is unavailable. A separately selected [workflow reviewer authorization](reference/adversarial-review.md#human-authorized-observed-reviewer-route) may permit an observed named model with explicitly unvalidated suitability; it does not promote a mapping. For Claude, whose effort is not observable, that authorization discloses declared effort and receipts record `observation_source: declared`.
CLI input cannot manufacture trusted observation receipts.

New models remain candidates until representative specification/coding/debug/review
evaluations establish suitability and a user-installed release promotes them.
Policy schema 2 requires approved cases across all four stages, versioned
thresholds and a report hash bound to the released mapping. Native access is
only availability evidence. Discovery now reports a host CLI version and a
model revision only if the native catalog exposes it; absent revision metadata
cannot qualify a released strict mapping. This release still contains no
provider defaults. The [suitability guide](native-models.md) separates
illustrative cases, actual evaluated results and installed-host observations.
Unavailable pins pause; fallback requires a validated permitted equivalent mapping.
Auth/network/quota/rate-limit/context failures are distinct from retirement. A model
interruption preserves attempts/evidence and requires a new recorded invocation.
Transient retry allowance is bounded at two; no automatic spend escalation.
The production discovery cache is advisory, keyed by host/account/policy/release
with a fifteen-minute TTL (library maximum one hour), invalidated explicitly, on policy revision and on availability failure.
Hooks never enumerate models or contact providers.

## Completion and resume

Shared read-only completion policy checks only explicitly mapped task IDs. Item
completion needs the current token, no active item attempt, live fresh final proof
and verified result. Review completion means the mapped independent actor recorded
an assessment of the current package; request-changes/block completes assessment
but never passes the workflow gate. Acceptance assessment is separate from accepted
requirements. Delivery completion needs the recorded actual terminal manifest result.

Resume briefs name mapping, role, attempt, stage, blockers and budget; unrelated
journal events do not change their fingerprint. Every completion check rereads
eligibility and live repository freshness; a brief cache never grants permission.
Failures return to the current implementer; checks do not run tests or launch agents.

Native delegated configuration can be rendered with supported Claude agent
model/effort fields or Codex custom-agent TOML model/model_reasoning_effort. These
controls apply to new native invocations, not the current parent conversation.
Rendering configuration is not evidence that a host accepted it or exposed effective
identity; organization policy and substitutions must still be reported.

Real local Claude 2.1.284 smoke: relocated read-only package loaded, a mapped task
was blocked, genuine RED/GREEN/result allowed completion, and Stop permitted pause.
This establishes that protocol path, not capability validation for a provider default.

After rework issues a new attempt, explicitly remap the same host task to its
latest token. Remapping names the exact previous mapping hash and preserves
run/role/item ownership; it cannot quietly turn an item task into delivery.
Compatible binding refresh likewise requires remapping tasks to the new revision.

`host status` includes current task mapping hashes for explicit rework remapping.
Journal mutation events reference binding ID/revision rather than duplicating the
release descriptor on every operation; release history belongs to the binding.

Moving a project with its default control directory requires explicit repository/
binding relocation repair; initialization does not invent a second repository ID.
A locator copied from another project cannot make mapped work complete there.

## Review fixes and remaining model scope

Stage preferences are field updates in journal order. Omitting a field keeps its
prior restriction; explicit `clear` removes named fields for the chosen stage.
A stage-only mode change never silently removes a spending cap or allowlist.
Advisory observation does not override an explicit ineligible pin/budget decision.

Invocation receipts capture binding/revision, host/session, role/actor, run, stage,
policy revision and active item/token or attached review package/item. Map only
the receipt for that work. A matching invocation keeps its original mode; unrelated
or legacy unscoped receipts cannot relax completion. Interruption records derive
from that binding's immutable receipt and preserve its scope. Receipt creation for
implementation occurs while the attempt is active, before model work starts.

Exact committed host retries return the original response even after detach,
refresh or transfer. They do not mutate ownership again; conflicting reuse of an
operation ID fails. Retry cache repair only uses a still-current active binding.
Known mapped completion blocks on locator/root/binding inconsistencies, including
a wrong existing journal. Repair attachment against the task index's intended
control root; never edit authoritative history to make a task complete.

Write the input files a host passes with `--input`, `--file` or `--report-json` under `<control>/inputs/`, one file per operation, and never edit one after use: the acceptance report rereads them. Never use a name DevFlow owns (`artifacts`, `events`, `objects`, `store-v2`, `pins`, `maintenance`, `context-*`, `native-*`, `*.jsonl`), and keep throwaway scratch outside both the control root and the repository. Verification runners and other tools a command or gate runs belong in the repository, committed and reviewed, so their proofs can be reproduced from the delivered code; a runner kept in the control root cannot be.

Native discovery, selected-model probes and scoped launch are integrated. Hooks
and portable read-only resolution never launch workers or contact providers.
No representative capability-validated automatic mappings ship in this release.
Earlier isolated native Codex installation checks succeeded; current-release
install-to-workflow and repair validation remain separate evidence requirements.

Governing policy approval alone does not resume a paused repository-backed run.
Record plan and verification impact through explicit plan revalidation; a run
whose original governing digest differs still blocks handoff preparation and
acceptance. Retain it for audit and attach a fresh run from the revalidated plan.
The source host stays active when a handoff is rejected.

For delegated workers, use [task facts and host controls](reference/task-routing.md). Prepared interactive input is not execution; no production interactive bridge ships.

## Claude launcher failure policy

Mandatory `UserPromptSubmit` and `TaskCompleted` exec hooks declare
`onFailure: block`, requiring Claude Code 2.1.295+ for this policy. A host-side
launcher failure therefore cannot silently bypass those mandatory hooks on that
supported host profile. SessionStart/Stop retain their diagnostic policy. Python
3.11+ must be available through the descriptor's `python3` executable; DevFlow does
not create an alias or install a runtime. Script tests, host schema validation and
actual installed event dispatch are separate [acceptance gates](windows-validation.md).

## Optional attachment discovery

SessionStart and UserPromptSubmit skip journal/snapshot reads when that session
has neither a valid attachment locator nor a usable task index. The result is
inactive (`ATTACHMENT_NOT_DISCOVERED`, or `LOCATOR_INVALID` for a corrupt locator),
with guidance to retry explicit attachment. This discovers hints, not ownership:
a missing cache does not prove that the journal has no binding. No cache or
journal repair is performed. An empty but valid task index still selects its
authoritative root. TaskCompleted retains journal validation and its existing
default-control-root fallback, including when discovery caches are missing or
invalid; cache absence cannot waive completion checks in that journal.

## Prompt refresh and timeouts

An attached refresh reuses its authoritative read for context preparation. Legacy
format 1 replays the journal once and that read grows with history; format 2 uses
indexed selected state and exact current-context shards. The helper keeps its
eight-second deadline.
A UserPromptSubmit helper timeout emits a best-effort UTF-8 warning and lets the
prompt continue, without successful-context output. SessionStart timeouts remain
advisory. A returned internal-failure block (`HOOK_OUTPUT_INVALID`,
`HOOK_DEADLINE_EXCEEDED`, `HOOK_INTERNAL_ERROR`) is advisory on UserPromptSubmit:
exit 0 with the diagnostic on stderr. A returned refusal that only the agent's next reply can repair is also advisory,
because blocking it erases the prompt that would repair it: exit 0, the diagnostic
on stderr, and the advisory on stdout as `additionalContext`
(`DevFlow advisory: <CODE>. <message> Recovery: <exact next step>`). To fit the
wire bound the message is shortened first; the recovery stays whole, or keeps its
first entry plus the capped `run inspect` entry when it alone is too long. An
adapter-raised `HOOK_OUTPUT_OVERFLOW` on a prompt is the same advisory on stdout
(exit 0) with the reduce-the-input recovery and no settings change, because the wire
limit is at its hard bound; on other events it still exits 1. The set is the project-state codes (`SPEC_NOT_APPROVED`,
`SPEC_APPROVAL_STALE`, `PLAN_STALE`, `CONTEXT_BUDGET_EXCEEDED`, `BINDING_DETACHED`,
`LOCATOR_BINDING_MISMATCH`, `PROJECT_BINDING_MISMATCH`), `HOOK_OUTPUT_OVERFLOW`,
`RUN_NOT_FOUND`, `STALE_BINDING`, `CONTEXT_TASK_MISSING`, `CONTEXT_STAGE_UNAVAILABLE`,
and `ACTION_BLOCKED` when its reason codes are only `REQUIRED_EVIDENCE_MISSING`; that
advisory names the policy decision's own blockers (`contract:...`) and its first
step (`review contract`). A `PLAN_STALE` advisory about the run's own plan names the
real sequence, because a run keeps the plan it started with: `plan validate`,
`run start` with a new run ID, `enforcement observe-source`, `review contract`, then
`host detach` and `host attach` to the new run. A `CONTEXT_BUDGET_EXCEEDED` advisory
suggests `required_setting_bytes`, the value that clears the check once committed.
Reference, scope, preparation and source-change refusals (`HOOK_REFERENCE_INVALID`,
`CONTEXT_SCOPE_CHANGED`, `CONTEXT_PREPARATION_STALE`, `CONTEXT_SOURCE_CHANGED`),
`CORRUPT_STATE`, `CONTEXT_ACCOUNTING_INVALID`, `ACTION_BLOCKED` for an unsupported
policy or action, and every human-approval refusal still block the prompt, as do
helper/launcher failures and malformed mandatory input. Before a stale preparation
blocks, the helper prepares the brief once more from the current state (a concurrent
journal write, such as the host's own background command, made it stale) when a whole
worker deadline plus one second still fits before the effective helper timeout; a
second stale result, or no room for a retry, blocks. Helper output that is
non-JSON, not a decision object or over the adapter I/O limit is advisory on a
prompt and blocks TaskCompleted; a non-object output on SessionStart now exits 0 and
on TaskCompleted exits 2 (both were an uncaught error, exit 1: a deliberate change).
TaskCompleted blocks exactly as before, and the mutating helpers (`run next`,
`build verify`, `review record`, `delivery prepare`) keep refusing the same codes.
A prompt after a refused SessionStart refreshes cleanly: with no delivered
checkpoint the new checkpoint records the reason the operation recorded. An uncaught
exception inside `host hook-evaluate` returns a JSON `HOOK_INTERNAL_ERROR` block,
but a malformed worker result is an authority failure (`HOOK_REFERENCE_INVALID`), and
`OSError`/`ValueError` raised outside the hook pipeline still block (a conservative
boundary). The unchanged-input skip also requires the cached brief to match the
verified control-root checkpoint.
When the parent-verified composition inputs equal those of the last delivered
brief, UserPromptSubmit reports `BRIEF_UNCHANGED` without spawning the
composition worker; SessionStart always composes.
The adapter never lets slow pre-helper work push it past the host's own timeout:
once its settings budget is spent it skips the attached-state read, a read that
starts inside the budget runs on a daemon thread held to the budget and is abandoned
with an advisory when it overruns, and when no time
is left before the deadline (the host limit less one second) it does not start the
helper and takes the timeout branch (advisory on a prompt, blocking on TaskCompleted).
TaskCompleted timeouts and errors remain blocking. Descriptor `onFailure: block`
and the ten-second host limit are unchanged: this is not a host-launch failure
bypass or a new configurable timeout.

Prompt acceptance is not evidence that required context is ready. Ask the harness
to check attachment and refresh the required context before workflow work. Stop
continues to allow pauses. Direct script tests do not establish live host dispatch.

```mermaid
flowchart TD
    Event[Claude refresh or completion event] --> Kind{TaskCompleted?}
    Kind -->|Yes| Complete[Authoritative completion check; errors and timeouts block]
    Kind -->|No: SessionStart or UserPromptSubmit| Hints{Usable session hints?}
    Hints -->|No| Inactive[Inactive; no journal or snapshot read]
    Hints -->|Yes| Refresh[One authoritative read and current-context preparation]
    Refresh --> Result{Helper result}
    Result -->|Allow or inactive| Continue[Continue prompt or session]
    Result -->|Explicit block| Repair{Repairable by the agent's reply?}
    Repair -->|Yes: state, evidence, binding| Advise[Prompt continues with an advisory and its recovery]
    Repair -->|No: authority, reference, scope, approval| Block[Prompt blocked; SessionStart diagnostic]
    Result -->|Helper timeout| Warn[Warn and continue; required context still needed before work]
```

## Final dispatch freshness

Native and interactive worker launch validates the actual prepared context inside
the native-start commit after model/host discovery. A concurrent approval,
governing input, source-file or storage-identity change refuses dispatch and
requires fresh preparation. Pins protect the prepared payload through this
boundary; rereading a newer journal version does not authorize stale text. Exact
completed invocation retries return their original receipt without another launch.

Current-policy specialist bindings add `perspective` to exact review scope.
In-process host bridges retain actual model/effort observations; prepared requests
remain unexecuted. Requirements acceptance keeps its independent role. See
[specialist dispatch and recovery](reference/adversarial-review.md#actual-specialist-dispatch).

Current-policy assessment completion validates the same report bindings as the
workflow. Diagnostic completion does not satisfy passing coverage. A reviewer
can refresh its own established perspective for correction with a new actual
invocation; changing independent stage/perspective identity remains prohibited.

With an explicitly selected [review orchestration policy](reference/adversarial-review.md#bounded-orchestration-state), host briefs/resume views expose the current deterministic next action and actual pending question. This metadata does not start a hook loop or satisfy verification.

The [bounded review driver](reference/adversarial-review.md#bounded-live-execution) uses actual native/session producers and current scope. It never substitutes host instructions for an executed receipt. Unknown launches retain their claims and require observed recovery; actual implementation and independent specialist roles retain their separate model policies.

## Codex final-answer evidence

Native Codex progress is retained with its original message phases. One declared
final answer supplies report text; a missing or ambiguous final blocks report
admission. All-null legacy streams keep their previous handling. See
[native report phases](native-models.md#native-report-phases) for
raw evidence, inspection, refusal and historical-output rules. This changes no
model/effort authorization or workflow gate.

Malformed UTF-8 final answers terminate with a journaled, unsealed refusal; raw
message values remain lossless. Public review dispatch verifies retained phase
evidence on both first return and cached replay. See the native report rules
above for the separate public `next_action` recovery field and legacy behaviour.
