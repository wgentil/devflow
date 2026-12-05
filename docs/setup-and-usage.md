# DevFlow setup and usage

For the minimum install-and-start path, use the [quick start](quick-start.md).
This remains the detailed primary reference. The harness guides setup and next
steps; users should not need to understand skill names or helper commands.

Install/enable DevFlow, open your Git project and invoke workflow. The agent calls
bundled helpers, discovers the project and initializes or resumes its records.
No shell variables, CLI function, installation paths or Python commands are user
setup steps. Existing Python 3.11+ available as `python3` on macOS/Linux is
required; this package does not provision an interpreter. Native Windows core
runtime, installed-package/startup checks and signed-in workflows are separate
validation gates. See the [platform matrix](windows-validation.md) for exact
tested profiles and release evidence. Signed-in Windows event/worker/handoff acceptance remains
unverified, and WSL2 is a separate target. The native Windows Claude profile
requires Python 3.11+ available as `python3` and Claude Code 2.1.295+ for mandatory
launcher-failure blocking. DevFlow does not install Python or create aliases.
Npm host installations also need native Node; native host `.exe` installations
use their executable directly. Detailed maintainer checks stay in the
[acceptance procedure](examples/windows-host-acceptance.md).


## Installation

Codex and Claude have separate installations of the same shared package. Users
choose when to upgrade. Both manifests and one skills/helper tree are included;
the package version is `0.3.21`;
the Claude marketplace descriptor is packaged at `.claude-plugin/marketplace.json`.
The private GitHub repository `wgentil/devflow` serves the marketplace from
`main`. Codex users with access to that repository can install it:

```sh
codex plugin marketplace add wgentil/devflow
codex plugin add devflow@devflow-marketplace
codex plugin list
```

Claude Code CLI users can install it separately:

```sh
claude plugin marketplace add wgentil/devflow
claude plugin install devflow@devflow-marketplace
claude plugin list
```

The third-party Claude marketplace does not auto-update by default. To upgrade at a
time you choose, run `claude plugin update devflow@devflow-marketplace`, then
start a new session or reload plugins. For Codex, run `codex plugin marketplace
upgrade devflow-marketplace` and select the new version in the plugin browser
or run `codex plugin add devflow@devflow-marketplace`. Align the installations
before a cross-host handoff; DevFlow checks exact installed release parity.
If a session then refuses with `RELEASE_MISMATCH`, the refusal lists the files that
were added, removed or changed since the session attached, any stray `.orig`,
`.rej`, `.bak` or `~` files and both versions. Restore those files, run the CLI of
the matching install it names, or reload and refresh the attachment (`host attach`
with `"refresh": true`) to re-bind the session to the current install. See
[hosts](hosts.md).
For source development, `claude --plugin-dir` loads a local checkout for one
session as described in the optional
[developer guide](developer-cli.md#local-claude-package-check).
Isolated Claude and Codex GitHub marketplace installs of 0.3.1 succeeded. These
checks validate those earlier packages; they do not establish current-release
end-to-end workflow, repair, or cross-OS behavior. The current package contains
eleven skills, including the standalone UX reviewer.
An isolated local Claude v0.3.9 installation and its hook-script behavior checks
also passed; these checks do not establish live installed-session event dispatch.
Host-specific verification and remaining limitations
are recorded in [hosts](hosts.md) and [validation](cross-host-validation.md).
The [evidence-loop acceptance review](evidence-loops-acceptance.md) separates
implemented policy from live host behavior and remaining proof limits.
Local source-package testing is described in the optional [developer guide](developer-cli.md).

## Context and recovery

Run/host briefs include complete bounded task context. Required missing/oversized
inputs stop the operation; optional omissions are named. Session start, compaction
and handoff rebuild full context. Hook item/contract rows are IDs, hashes and
counts; growing body collections carry counts, whole-collection hashes and finite aggregates; decisions, evidence_refs and instructions stay inline; the agent loads verified full artifacts for their bodies before model work. Focused feedback and failure digests preserve full verification gates. See
[context behavior and measurement limits](context-efficiency.md).

Prepared worker replies must match the parent’s context and document authority.
If a mismatch names a field, rebuild from current inputs; a matching artifact hash
alone does not clear it. Public workflow bodies also require current retained parent inputs;
Claude verifies the requesting locator before forwarding. Deltas must contain the
exact change between verified snapshots and fit the context limit. See
[retained authority](context-efficiency.md#retained-workflow-authority). Size decisions reserve valid telemetry widths, so a
borderline frame can require rescoping even when its measured bytes are smaller.

## Initialize a project

Ask “Start DevFlow in this repository.” Workflow resolves the helper relative to
its loaded skill, checks the interpreter and discovers Git/worktree metadata.
It initializes missing `.devflow/control` records, registers a stable repository
identity and preserves existing data. `.devflow/hosts` holds rebuildable session
locators. Git excludes runtime data locally, and ingestion excludes it independently.
Mutable inputs/artifacts belong in the project/control root, never plugin caches.
Write the input files a host passes with `--input`, `--file` or `--report-json` under `<control>/inputs/`, one file per operation, and never edit one after use: the acceptance report rereads them. Never use a name DevFlow owns (`artifacts`, `events`, `objects`, `store-v2`, `pins`, `maintenance`, `context-*`, `native-*`, `*.jsonl`), and keep throwaway scratch outside both the control root and the repository. Verification runners and other tools a command or gate runs belong in the repository, committed and reviewed, so their proofs can be reproduced from the delivered code; a runner kept in the control root cannot be.

No Git project requires a focused project choice; DevFlow does not initialize Git
or choose a sibling project. Several resumable runs require a run selection.
An advanced external control root is optional. Initialization does not approve a
spec/plan, create an attempt or grant permission for provider writes or delivery.
Ordinary host work stays inert until explicit attachment and task mapping.

Guided document setup returns an exact manifest/policy approval proposal. The
harness shows the changes and requests required human approval during setup,
before specification and planning. Generated content is not auto-approved.
Pending proposal preparation is reported with recovery guidance; completed file
creation alone does not mean governing approval is complete.

## Requirements, planning and work

Ask for a UX review of a live interface, design, screenshot, or requirements to
use [ux-reviewer](../skills/ux-reviewer/GUIDE.md). Supply the target and main
user task when known. Its report classifies observed defects, requirement gaps,
risks, and questions; prioritizes evidence-backed findings by user impact; and
states what could not be checked. It can inform a formal DevFlow review,
which still follows the independent [review-work](../skills/review-work/GUIDE.md)
gates; the UX skill adds no helper command or automatic approval.

Describe the intended outcome. The agent gathers relevant context, interviews
unresolved requirements and shows a written specification for exact-content
approval. For a newly initialized project, DevFlow first conducts a ground
interview in Git-trackable `docs/devflow-ground-interview.json`. It covers product
and users, constraints, architecture, languages, coding and lint standards, data
and database, API and UI frameworks, design system, accessibility and
localization, security and privacy, integrations, testing, performance and
reliability, release, operations, and team conventions. The agent inspects code
and inherited organization rules, then asks only for missing choices. Each topic
is answered, established with source references, deferred with a reason, or
not applicable with a reason. Material deferrals block repository-backed planning
and work. The helper checks the inventory; the agent judges answer quality and
materiality. Older manifests without an interview declaration retain legacy
behavior. See the [workflow guide](../skills/workflow/GUIDE.md#first-use-ground-interview).
Feature-specific gaps still belong in the spec. If the baseline changes, reassess
affected specifications, plans, verification and governing documents. Changes
require renewed approval. Semantic gap discovery remains
agent-led; the helper validates structure and lists recorded gaps, rather than
proving semantic completeness. Approval currently permits recorded unanswered gaps,
so the agent must resolve material questions before proceeding.
DevFlow authors at least one relevant Mermaid diagram in every new or revised
specification. The diagram lives in the authoritative JSON and appears in the
rendered Markdown for review. New or changed repository-backed specs cannot be
approved without it; older approved content remains valid until edited. The
agent checks the diagram's meaning and rendering, because the helper only
validates its structure.

```mermaid
flowchart TD
    Invoke[Invoke workflow] --> Init[Discover project and initialize or resume]
    Init --> Docs[Select project and organization documents]
    Docs --> Ground[First-use ground interview; resolve material choices]
    Ground --> Spec[Clarify requirements and author Mermaid diagram in visible specification pair]
    Spec --> SpecApprove[Review and approve exact specification content]
    SpecApprove --> Policy[Review and approve exact governing diffs separately]
    Policy --> Impact[Record plan and verification reassessment after changes]
    Impact --> Fresh[Revalidate plan; start a fresh run for changed digest]
    Fresh --> Plan[Validate covered plan and dependencies]
    SpecApprove -.-> Migration[Optional ordered migration increments]
    Migration --> Pilot[Run declared legacy and replacement pilot on hashed fixtures]
    Pilot -.-> Accept
    Plan --> Attach[Attach session and map host tasks]
    Attach --> Work[Issue attempt and implement]
    Work --> Proof[Execute real required verification]
    Proof --> Review[Independent item and branch review]
    Review --> Accept[Acceptance and configured hardening]
    Accept --> Deliver[Human delivery choice]
    Deliver -->|Local merge or retained branch| DirectResult[Record actual terminal result]
    Deliver -->|Create PR| PendingPR[Create exact-head PR and pending status]
    PendingPR --> PRPackage[Read complete GitHub PR and full diff]
    PRPackage --> PRReview[Independent PR reviewer covers every changed file]
    PRReview -->|Changes requested| PRRework[Reopen proofs and reviews; implementer repairs]
    PRRework --> PRRefresh[Verify new manifest and refresh hosted PR head]
    PRRefresh --> PRPackage
    PendingPR -.->|External PR update: pr sync| PRRework
    PRReview -->|Human decision required| HumanPR[Human chooses exact finding option]
    HumanPR -->|Accept| PRPackage
    HumanPR -->|Request changes| PRRework
    HumanPR -->|Reject| PRBlocked[Keep PR non-passing]
    PRReview -->|Pass with current CI| PRStatus[Publish report and required status]
    PRStatus -->|Confirmed success| PRDelivered[Record ready-to-merge PR delivery]
    DirectResult --> SitePrompt[Ask whether to update the DevFlow Codex site]
    PRDelivered --> SitePrompt
    Proof -->|Failure| Fix[Current implementer reworks]
    Review -->|Changes requested| Fix
    Accept -->|Configured hardening gate fails| Repair{Opted-in bounded repair eligible?}
    Repair -->|Yes, explicit command| Claim[Journal one scoped claim]
    Claim --> Worker[Current implementer native worker]
    Worker --> Recheck[Rerun configured gate and record delta]
    Recheck -->|Still failing within limits| Repair
    Recheck -->|Passes| Review
    Repair -->|No or limit reached| Fix
    Fix --> Work
    Work -.-> Transfer[Prepare handoff; destination checks release and profile]
    Transfer -.-> Work
    SpecApprove -.-> Goal[Optional user-authorized host Goal]
    Goal -.-> Work
    Transfer -.-> NewGoal[Destination activates a new Goal]
    Deliver -.-> Trace[Optional redacted run trace]
    Trace --> Feedback[Reviewed feedback and exact case approval]
    Feedback --> Eval[Run same versioned cases on candidate and baseline]
```

Code needs declared-target RED/GREEN proof. IaC requires plan/policy proof and
explicit authorization before apply. Agent configurations need baseline/post
results. E2E/red-team checks must be configured as supported targets/hardening
gates; DevFlow does not infer all suites. A proof must match the latest attempt
and current repository fingerprint. Missing live evidence never counts as success.
For a bounded migration pilot, DevFlow can run declared legacy and replacement
commands over separate copies of the same hashed fixtures and compare declared
outputs. The passing proof binds the increment, criterion, current item attempt
and repository fingerprint; delivery rejects stale proof. Existing manual
final-proof parity and scoped waivers remain available. See the
[migration guide](../skills/migrate/GUIDE.md#executable-pilot-parity).
The temporary working directories are not a sandbox; use trusted commands or
an external OS sandbox when process isolation is required.
Configured hardening gates use command exit status by default. A version 1
`json-report` gate also requires valid JSON with a `findings` array; missing or
malformed output and reported findings fail the gate even on exit zero. The
[workflow guide](../skills/workflow/GUIDE.md#configured-hardening-example)
shows both contracts. Per-gate `timeout_seconds` optionally sets an integer 1–1200 seconds (default 900, or the project's committed `gate.timeout_seconds`), capped by remaining run time; invalid values refuse with `INVALID_GATE_TIMEOUT` and the limit fields ([limits](reference/limits.md)).
On an enforced run, gates are changed only with a person's approval after the first `harden configure`: a later
configuration with another `config_hash` refuses with `HUMAN_APPROVAL_REQUIRED` (kind `gate-change`) until `run approve`
records the exact old and new hash.
An identical configuration needs none. A `--reuse-run-config` that changes only runner identities needs none; one that changes anything else (a timeout read from committed settings, say) needs the approval. Each approval is used once, and only from the configuration it names.

Reviewers use separate invocations and distinct actors, excluding every actor who
implemented the run. Item reviews allow four correction waves; branch/acceptance
allow one, then independent adjudication is needed. Recording request-changes or
block completes the assessment, but leaves advancement blocked. Feedback goes to
the current implementer. Legacy bounded repair is manual by default and starts
only with `repair next` after explicit policy configuration. It claims one cycle,
launches the attached implementer, reruns failed configured hardening gates and
records remaining failures. Attempt, elapsed-time, cost and no-progress limits
stop further dispatch. Missing cost estimates or model eligibility block dispatch.
Interrupted claims require reconciliation and never replay a second worker.
Terminal worker failures or gate-runner errors journal an abort and remaining
failures; an active native worker still needs reconciliation.
For explicitly selected orchestration, the [bounded driver](reference/adversarial-review.md#bounded-live-execution) also handles review findings, linked item proofs and independent rereview through actual producers. Hooks never launch repair, and independent review must be renewed after source changes.

For improvement work, select a run and explicitly enable its redacted trace.
The agent can show its stage, evidence IDs, repair fingerprints, model observations
and reported usage while omitting prompts and repository contents. A reviewer
records feedback against the exact trace hash; a different human actor approves
the resulting case hash. Approved cases can run against baseline and candidate
checkouts with identical scoring versions. The report exposes quality,
coverage and elapsed time; missing usage stays unknown. No skill or policy
revision is promoted automatically. See the [workflow guide](../skills/workflow/GUIDE.md#run-derived-improvement-cases).
The caller prepares each checkout and supplies its artifact hash; DevFlow does
not verify that hash or bind comparison JSON to a checkout, so comparison
results are advisory until a reviewer verifies the artifact and execution.

For long-running work, ask DevFlow to show the optional Goal contract for the
attached host. Review its outcome, verification, limits and blocked condition
before authorizing activation in the current Codex or Claude session. DevFlow
records that host-specific Goal reference only after authorization. A host Goal
cannot mark tests, review or delivery complete in DevFlow. Handoff carries the
contract, not the Goal ID; the destination requires a new host Goal. Host
activation and lifecycle are currently agent/user actions, not an automatic
plugin API. See [host Goal adapters](hosts.md#optional-goals).

## Host task completion

Claude hooks check explicitly mapped task IDs. An item task requires current fresh
final proof and a verified result. Reviewer completion requires its actual independent
assessment on the current package, separate from acceptance of requirements.
Delivery completion requires the recorded terminal result and manifest. Unmapped
tasks remain ordinary host work even during an attached run. Codex uses the same
shared check explicitly; automatic Codex hook enforcement is not claimed.

A prompt context-refresh timeout warns and lets the conversation continue. Ask
the harness to check attachment and required context before starting workflow
work; prompt acceptance does not waive those prerequisites. A prompt refused for
project state or missing evidence (unapproved or stale specification, stale plan, context
over budget, detached or mismatched binding, a new run without its contract) is delivered with a `DevFlow advisory` that names
the reason code and the recovery command, so the agent can run it in the same
session. Reference, scope, preparation, approval and unsupported-policy refusals and
task-completion failures still block. See
[hook refresh and timeout behavior](hosts.md#prompt-refresh-and-timeouts).

Hooks never run tests or change ownership. Stop permits pauses and human-input
waits. A completion blocker directs rework; it does not force endless continuation.
Host bindings coordinate trusted local clients, rather than secure arbitrary shell
or filesystem access.

## Model choices

Design/planning/debugging/review/acceptance/security request deep-reasoning with
high supported effort; bounded coding requests efficient-coding with moderate
effort; narrow scans request fast-analysis. Executing deterministic tests, indexing
and journal/delivery-record operations uses no additional model.

Ask for preferences conversationally, for example “use strict policy for planning”
or “pin this permitted model for new implementation calls.” Requested, resolved
and observed settings are separate. New models remain candidates until capability
validation; unavailable pins pause; fallback needs a validated permitted equivalent.
Representative suitability evaluation requires approved cases for
specification, coding, debugging and review with versioned thresholds. The
agent can generate a report with `improve model-evaluate`, but installing a
mapping remains a reviewed plugin release. Host/model revision observations
must match that release; unknown revisions remain ineligible. No validated
provider default ships yet. See [native model work](native-models.md).
Unknown pricing under a numerical spending cap blocks rather than counting as zero.
Stage preferences preserve prior constraints unless explicitly removed. Receipts
are scoped to the actual binding/actor/stage and item attempt or review package;
an unrelated earlier advisory receipt cannot relax strict completion.

This release supports scoped workers using the installed Codex or Claude CLI and
its existing authentication. Ask “Run this stage with my permitted model and show
the observed settings.” The agent invokes bundled helpers; no environment variables,
API keys, helper paths or direct Python commands are required from the user.
Native discovery and selection use bounded account-scoped caches. Explicit model
probes and workers may incur provider usage. No capability-validated automatic
provider defaults are shipped. Claude reports model identity but no trusted effective
effort, so strict Claude workers pause. See [native worker usage](native-models.md).
Adapters disclose advisory recommendations. Strict dispatch/completion pauses when
mapping, configuration or actual model/effort cannot be verified. Existing parent
conversations are not silently switched. See [model limitations](hosts.md).

## Pause, resume and cross-host handoff

Ask “Resume DevFlow and show the item and blockers.” Records preserve attempt
identity, proof, reviews and findings; no transcript replay is required. Resume
briefs are scoped and deduplicated. A pause does not abandon an attempt.

All-Claude, all-Codex and sequential collaboration use the same local journal.
One implementation owner is active at a time; reviewers may attach independently.
Source prepares a handoff and stays owner until destination acceptance. Destination
checks its own installed helper, the source package, exact DevFlow release identity,
supported schema and model eligibility before CAS transfer. The token is preserved.

Parity means identical DevFlow release/version/fingerprint/protocol, not identical
host application or provider models. A mismatch leaves ownership unchanged; users
align installations themselves. Matching older pairs can hand off. After upgrading,
reload instructions and explicitly refresh an active attachment or resume the exact
detached binding revision with unchanged identity. Compatible explicit resume keeps
release history and attempts; known release history cannot
be bypassed by detaching or pretending the run is legacy. Lost locators are repaired
through explicit attachment retry; they never grant authority. Known mapped tasks
block if their locator points at the wrong root or binding. An exact committed
retry returns its original receipt even after detach/refresh/transfer.

When a session starts a new active run after its previous run was delivered or
discarded, attach with a new binding ID and the new run ID. The journal detaches
the terminal binding and removes its session task mappings atomically. The host
locator and task index are then rebuilt for the new binding, including on an
exact attach retry. Active native work or a claimed repair cycle blocks the
switch until resolved. A nonterminal run still needs the normal detach or
handoff path.

## Delivery and optional workflows

After acceptance and required gates pass, choose merge, PR or retained branch.
DevFlow verifies the exact manifest and records the actual authorized outcome.
It does not infer permission for external writes, merges, pushes or publication.
Missing remote makes PR unavailable, without preventing local implementation.
The optional GitHub PR ruleset setup helper can currently inspect and configure
the dedicated `devflow/pr-review` required status with named direct-push bypass
actors. It requires authenticated GitHub CLI access and repository ruleset
permission. PR opening, publication, refresh and completion recheck the live
ruleset; a stale setup receipt cannot silently remove the required gate.
The `pr open` command can create or find one exact-head GitHub PR and
post an initial pending status after explicit authorization. It leaves the run
active. `review pr-package` gathers complete hosted and local diff evidence;
a distinct PR reviewer records every-file coverage. `pr publish` writes a
concise summary, actionable inline findings and a required status, then
`pr complete` records delivery only after a fresh successful status readback.
The helper does not merge the PR. While delivery is pending, use `pr sync`
after an external PR change, renew the gates and `pr refresh`, then rerun the
review. After PR delivery is recorded, start a fresh run for a later update;
there is no webhook watcher. A fork's exact commits must be locally available.
An explicit human rejection also closes this run's PR path; a later attempt
needs a fresh run.
After each completed delivery record, including a ready-to-merge PR, the agent
asks whether to update the [DevFlow Codex site](https://devflow-field-guide.waygent.chatgpt.site/)
with that build. The question is asked once per completed build and does not
hold up delivery if declined or unanswered. Site updates are a separate user-
approved action; DevFlow does not synchronize or publish the site automatically.
If CI is missing, GitHub pages are truncated, or the PR changes, the gate
stays closed. The setup receipt alone does not create or review a PR. See the
[full review guide](../skills/review-work/GUIDE.md#github-pr-full-review) for
the explicit `pr rework`, `pr sync` and `pr refresh` recovery steps. See the
[developer command reference](usage.md) for its input and recovery behavior.

Optional source ingestion, issues, migrations and usage reporting are documented
in the [skill guides](skills.md). Missing usage is unavailable, not zero; example
prices and provider records are fixtures unless explicitly described as live.

## Recovery and maintenance

New control roots initialize archive-backed storage format 2 using standard-library
SQLite with Python 3.11+. Existing legacy roots stay format 1 on read, initialization,
upgrade, host attachment and delivery unless explicitly converted. Legacy reads
remain available without SQLite; new/v2 work reports a missing SQLite runtime
before proceeding. Logical workflow schema remains 1. Capture the helper's release
and storage capabilities; reload an older helper before using a v2 root.

Ask the harness to inspect control storage and explain a concrete maintenance
plan. It guides backup, explicit compaction/conversion and safe GC; you do not need
skill names or storage internals. Installing an upgrade does not convert existing
roots. Compaction and GC default to dry-run; applying requires an authorized exact
plan, actor and operation identity. Post-terminal compaction is optional and off by
default; it never automatically migrates a legacy root or runs GC.

Back up authoritative control storage through the helper. Legacy event journals
and v2 database/object/archive content must be retained together; `state.json`,
locators and brief caches are not substitutes for authority. Use coordinated
backup and full verification, not a bare live SQLite file copy. The harness retries
an interrupted backup with its original request identity and output; a new backup
uses a new destination so an older snapshot cannot be mistaken for current work. Crashed pins need
stopped-owner reconciliation, never age deletion. See [maintenance and recovery](reference/control-maintenance.md)
for authorization, resume, disk requirements and limitations. Corrupt/future-schema
records require diagnosis, not history edits.
Stale active bindings require refresh; detached ones require explicit revision-bound
resume. Interrupted first-root initialization uses a fresh recovery operation ID,
then retries the original first-work ID; interrupted compaction retains its
original maintenance ID and actor. The harness validates the durable intent and
never replaces a newer committed tail with empty state. Stale proof requires verification; changed review
inputs require a renewed package. Uncertain provider outcomes require reconciliation.

Review this guide and affected skills, guides, diagrams and examples whenever
DevFlow changes. The [developer CLI](developer-cli.md), [command contracts](usage.md)
and [cross-host design](superpowers/specs/2026-10-06-devflow-cross-host-design.md)
provide deeper reference. Documentation describes actual behavior and distinguishes
fixture verification from installed-host readiness.

If a project moves, ask DevFlow to repair repository/binding references explicitly.
Existing local records with a different location produce a relocation diagnostic
rather than a duplicate repository identity. Preserve the original journal.

### Repository-backed specifications

New requirements use short ID/title headings followed by ordinary description
paragraphs. Exact legacy Markdown stays readable; rewriting it needs renewed
approval of the new pair. See the [specify guide](../skills/specify/GUIDE.md).

Ask DevFlow to store the specification in the selected registered repository as a
visible JSON/Markdown pair, for example `docs/specs/greeting.json`
and `.md`, and review the rendered file before confirming its exact content hash.
Include a titled `diagrams` entry with Mermaid source in the JSON; DevFlow renders
it into the Markdown and requires it before approving new or edited content.
The helper records the repository ID, relative paths and both hashes. Approval
rereads both files immediately before journaling; changed or missing files require
repair and renewed review. Ignored paths, `.devflow`, and paths escaping the
repository cannot hold the pair. Repository files are authoritative for this flow.
An interrupted pair write must be repaired by storing the pair again.

Existing journal-only specifications remain available as legacy behavior. Optional
CLI details are in the [specify guide](../skills/specify/GUIDE.md); plugin users
need no shell variables or manual installation paths.

## Specification drift and legacy upgrades

For repository-backed work, DevFlow checks the visible specification pair before
planning, run start, host handoff and delivery. Mutating work records observed
drift as a blocker even after restoration; ask the agent to repair/store the pair
and obtain fresh human approval. Read-only readiness and delivery inspection
reject drift without recording invalidation. Matching files can use the prior
approval when no earlier mutating check invalidated it. Journal inspection and
replay remain available without repository files. A temporary change restored
between checks is unobservable.

Existing journal-backed specifications remain compatible. Ask “Migrate the legacy
specification from this control root to `docs/specs/greeting.json` in
the registered repository.” The agent requires explicit source and target, uses
a stable operation ID, preserves the recorded JSON content hash, and refuses to
overwrite either companion. Migration creates a candidate requiring new human
approval. See the [workflow guide](../skills/workflow/GUIDE.md#repository-specification-preflight)
and [developer migration example](examples/spec-migration.md).

A retry of a committed host handoff first validates the original request hash and
returns its recorded receipt before checking live specification files. Changed or
missing files cannot alter that read-only retry. A changed request with the same
operation ID reports an operation conflict. New handoff operations still require
the live pair gate.

## Repository governing context

Invoke `project-context` to resolve Git-backed organization/project documents.
Use `docs/devflow-context.json` in the project and `docs/devflow-org.json` in the
organization checkout. The agent runs explicit resolution with existing checkout
paths; no shell setup is required for plugin users. Organization ID and URL must
match the supplied source. Unreachable sources block even with a local cached clone.
Fetch verifies availability and updates remote refs; the user maintains the selected
checkout branch. Stale organization HEAD blocks resolution; guided setup can create
a runtime clone, while explicit resolution requires a selected checkout. Legacy journal
slice context remains supported independently. See the
[project-context schema, diagram and limitations](../skills/project-context/GUIDE.md#git-backed-governing-documents)
and [manifest examples](examples/devflow-context.json).


### Governing-document approval during feature work

Ask DevFlow to review changed governing documents and present their exact diff
for human approval before feature implementation. This approval is separate from
specification approval and is scoped to the registered repository that owns the
files. A commit does not authorize an edit. The first feature preflight accepts
unchanged files already in Git history; later preflights compare the recorded
applicable content as well as the working tree, so committing observed drift
cannot bypass approval. Register the organization checkout when inherited rules
are configured. A removed governing manifest blocks further work once recorded.
Windows checkout CRLF is ignored when the tracked Git blob uses LF; tracked
CRLF document content keeps its established hash.

The project manifest may record `irrelevance_decisions`, an array of objects
containing `rule_id` and a nonempty `reason`. All other effective rules are
applicable. Changing the manifest itself requires approval. Handoff preserves
the effective digest and refuses a mismatch before ownership transfer. Journal
replay reads historical receipts without consulting repository files.

Developer command syntax and a sample manifest are in
[the governing approval example](examples/governing-approval.md). Plugin users
can ask DevFlow to perform these actions; no shell setup is required.

In a clean project attached to an organization URL, the first plan validation
stops until the visible specification pair is approved. It then names the new
project manifest as `DOCUMENT_APPROVAL_REQUIRED`. After a human reviews and
approves that exact manifest diff separately, plan validation can proceed with
the inherited organization rules. A later edit to an applicable organization
policy blocks a new handoff at the owning organization repository; the current
host remains the owner. Review the new policy diff, approve it separately and
retry the handoff with a new operation ID. An organization source whose HEAD has
moved also needs explicit checkout recovery before policy can be trusted.


Accepted governing receipts retain file bytes for reconstructing exact changes.
Committing an unapproved edit cannot turn its proposal into an empty diff:
the proposal still compares against the accepted feature input. Approval applies
only to that exact before/after change; restoring an older approved version from
a newer baseline requires a new proposal. Committing an already accepted edit
remains allowed. If an older receipt lacks the original bytes and Git HEAD no
longer matches its digest, DevFlow reports `GOVERNING_BASELINE_UNAVAILABLE`
instead of approving an empty diff; restore the recorded baseline from trusted
history before proposing the change.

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
    Manifest --> Fresh{Organization HEAD current?}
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

## Governing input reassessment

Plan validation records the effective governing digest. An applicable policy
change after validation leaves a persistent `GOVERNING_REASSESSMENT_REQUIRED`
blocker, even after exact-diff approval or a repeated preflight. Reassess the
plan and verification impact, then explicitly validate the plan with a recorded
assessment. The helper checks that the assessment is nonempty; the agent and
human remain responsible for its substance and any required plan edits.

Runs retain their original governing digest. A run with an older digest remains
blocked with `RUN_GOVERNING_INPUTS_STALE` after plan revalidation. Preserve that
run and its evidence for audit and start a fresh run from the revalidated plan;
previous verification and review evidence are not carried forward. Discarding an
old run is a separate, explicit user-directed action, never automatic recovery.

Use the repository-document category `application-contracts` for application API,
data and event contracts. Existing OpenAPI YAML/JSON and JSON Schema files retain
their formats and paths, with one declared rule ID per machine-readable file.
Inheritance, explicit overrides, sealing and exact-diff approvals apply normally.
JSON syntax is checked; contract semantic/schema validation uses the project's
own tools. These documents are distinct from DevFlow host/verification contracts.

The harness supplies task facts and guides model/effort decisions within your constraints. You do not need to learn skill names or control syntax. Unsupported controls or missing observations are reported as unresolved; see [routing limits](reference/task-routing.md#host-controls).

## Recovering verification and review

The harness guides recovery within the current run when later commits stale completed code evidence or an item reviewer requests a correction. It can issue a fresh attempt, explicitly reuse a qualifying recorded RED, run fresh GREEN and bind the result to its proof. Keep implementation files in place. Exact repository freshness still applies; finish planned commits before renewing stale proofs. See [build recovery](../skills/build-work/REFERENCE.md#reverify-completed-work) and [item review corrections](../skills/review-work/GUIDE.md#item-correction-recovery).


## Context preparation on long-lived projects

The harness checks journal and approved inputs before starting its bounded context
worker. Total preparation can take longer than the worker's five-second limit.
A stale-preparation result means inputs changed; ask the harness to rebuild current
context before trying again. Required context errors do not issue a new attempt.

For a context byte-budget error, the harness can explain which components are
large. Explicitly allow a larger context budget or split the task while retaining
all applicable rules. Unrelated delivered history is not task prompt content.
Storage compaction is manual by default; optional v2 post-terminal compaction
never changes a successful outcome. See [maintenance](reference/control-maintenance.md) and the
[context limits and diagnostics](context-efficiency.md#mandatory-context-byte-diagnostics)
and [preparation recovery](context-efficiency.md#preparation-recovery).


If storage reports a catalog/header mismatch, preserve the control root and run
full verification through the harness before continuing. Rebuilding an advisory
locator or context cache does not repair authoritative storage. Current-context
retrieval on format 2 rebuilds its selected cache scope on first use after
conversion; historical context artifacts remain available.

## Python enforcement development status

The current development branch includes the Python clarification/enforcement
foundation. New runs select it; existing runs are not silently upgraded. It includes scoped user
questions, proof/closure protection, durable work and probe budgets, recovery and
standalone execution/review/completion primitives. Standalone specialist review is
available together with explicitly authorized bounded repair. See the [foundation status and developer contracts](reference/python-enforcement.md)
for implemented boundaries and limitations. Normal plugin onboarding
and the existing workflow remain the supported path.


## Adversarial review development status

New runs on this development branch select the versioned review policy and shared
enforcement. Existing runs retain their stored contract unless explicitly adopted
with current user authorization and stopped/reconciled workers. The harness must
obtain actual governing protection scope and verification inputs; policy selection
does not invent approvals. Current-policy worker dispatch also requires a derived
implementation contract; configured prerequisite checks retain actual command
evidence and stop on unresolved questions. Passing test-perspective records require
independent oracle and actual assertion discrimination evidence. Optional owned
challenges are diagnostic helpers; automatic admission is still pending. Workflow specialist dispatch now uses actual native or in-process host receipts.
Content-bound coverage gates now enforce required independent perspectives across
workflow and exact PR stages; diagnostics remain distinct from passes. Required
review artifacts contain the complete scoped inputs. Standalone selected-scope
review is available without a project/spec/plan or workflow root. Ask for an explicit
commit range or working tree and external session output. It defaults to report only;
source edits and project command execution need separate authorization. Explicit bounded repair is available after exact scope authorization; missing
eligible mappings still block automatic specialist work. See [current review scope](reference/adversarial-review.md).

When recording a sealed review, retain its complete report, including blockers
and reviewed file order. Each blocker needs a reason and next action. Do not
remove those fields to force admission: altered sealed output still refuses, and
a recorded block remains nonpassing. Ask the agent to diagnose mismatches using
the [report field contract](../skills/review-work/REFERENCE.md#sealed-report-fields).

Finding grouping uses evidence in existing independent reviews, retains every original obligation and never resets limits. [Finding lineage](reference/adversarial-review.md#finding-lineage-and-dispositions) describes atomic member closure and distinct resolved/rejected/deferred/waived outcomes; diagnostics cannot authorize current-policy resolution or rejection.

An explicit [bounded orchestration policy](reference/adversarial-review.md#bounded-orchestration-state) now exposes shared workflow/session next actions and actual clarification text. It preserves clocks, spending and original obligations. Configuration/status do not run a loop. Explicit [bounded execution](reference/adversarial-review.md#bounded-live-execution) now runs authorized steps through actual tools and independent native reviewers. Ask the agent to fix the selected findings within finite limits; missing eligibility or business authority remains blocked. Standalone review stays report-only until the fix request is bound to its exact editable scope.

Ask for a [local review summary](reference/adversarial-review.md#reuse-and-local-outcomes) to inspect findings, repair cycles, review timing and retained usage without model calls. Unknown costs and unreported escaped defects stay unknown. Explicit later defect reports link to the original review; they do not authorize repairs or reopen delivery.


Current specialist dispatch checks full artifact bytes before and after the worker
and checks effective model settings before a turn. Known unlaunched failures
retain an exact-retry receipt without an active claim. Independent perspectives
on the same source share a correction round. Explicitly deferred nonmandatory
minor findings remain visible without blocking completion. A required pre-review
check can initiate code repair when its affected item mapping is explicit;
unknown scope, unavailable tools and kind-specific proof gaps require a handoff.
See [dispatch and repair safeguards](reference/adversarial-review.md#final-dispatch-and-repair-safeguards).

Standalone review accepts equivalent canonical Git root spellings on each platform
and follows Git executable-mode configuration when selecting working-tree changes.

## Recover an issue-batch history after an upgrade

If a helper reports `ISSUE_POLICY_SELECTION_REQUIRED`, ask:

> Inspect issue replay recovery for this project's control root. Show me the
> original batch starts that need a policy choice. Do not choose for me.

For each unstamped start, confirm whether it used the legacy contract or the
v0.3.18 enforcement/review contract. The helper cannot reliably infer this from
its event shape: both releases wrote the same start shape. A v0.3.18 run that has
not executed any tools is still ambiguous. If you cannot establish its original
contract, leave it unresolved rather than guessing.

After those choices, ask the host to validate the recovery on a disposable copy
and show the results before applying it to that exact root. Successful recovery
adds immutable policy decisions alongside history; it does not rewrite original
events or proofs. Copy/backup those decisions with the control root. A changed
history invalidates the inspected proposal, and a choice that conflicts with
existing evidence or stored v2 policies fails validation. Exact retries reuse the
original decision. New issue batches record their policy and do not need this
recovery step.

The v0.3.18 symptom may instead say `CORRUPT_STATE` with “Recorded matching
execution/source/protection claim required.” This compatibility defect alone
does not establish damaged journal bytes. Preserve the root and use a helper
containing this repair to inspect it. Do not delete proofs, edit event files or
skip enforcement to work around the error. This repair is included in v0.3.19. Upgrade and reload the selected host
before inspection; upgrading does not choose or apply recovery automatically.

## When no validated reviewer model is available

DevFlow can offer a separate, explicit choice: authorize one named permitted reviewer model at high reasoning effort for this workflow run, while acknowledging that its suitability has not been validated. The agent presents the exact model, roles, limitation and content-bound proposal for your approval. It handles recording and dispatch; no manual policy editing or extra setup commands are needed. Availability or an ordinary model preference does not grant this permission.

The native host must report the actual provider, model and high-effort setting. Independent reviewers, complete package inputs, test-quality checks and existing spending limits still apply. Review summaries identify this authorization separately from released model validation and leave missing revision IDs unknown. You may revoke the authorization; dependent reviews then stop counting toward readiness, while their original output and usage remain recorded. The permission never extends to another run, standalone review or repair work.

The unmodified v0.3.19 plugin does not provide this route. This route is available in v0.3.20. Reload the upgraded plugin and explicitly refresh the host attachment under the ordinary upgrade checks. Updating repository source does not update an installed plugin or automatically unblock an existing run. On this route Claude remains ineligible while its adapter cannot report effective reasoning effort; Claude reviewers are admitted instead through the declared-effort reviewer authorization and the shipped mappings (see Project limits and run overrides).

For this permission, the approving human must be distinct from known reviewer and implementer agents. Independent acceptance retains the reviewer's requirement-level verdicts and evidence; the agent cannot replace them with its own conclusions. The delivery approval artifact also discloses unvalidated reviewer suitability. A genuinely validated reviewer remains an available alternative when its released mapping is eligible.

### Malformed delegation requests

If host delegation receives a JSON array or another non-object value, it returns `NATIVE_INPUT_REQUIRED`. Supply a request object through the host integration. No additional runtime package is required; the undefined-name CI check is source-development tooling.

### Blocked-action recovery

When work is blocked, DevFlow reports the specific blocker IDs and recovery instructions. A missing implementation contract is named `contract:IMPLEMENTATION_CONTRACT_MISSING_OR_STALE`; ask the agent to record the item’s approved behavior contract against current source, then retry. Host completion remains blocked until the required evidence exists.

### Prerequisites reported before work starts

DevFlow checks everything an item needs to record RED and GREEN before work begins, and reports every problem at once with its exact fix. `run start` returns a `preflight` report (`run preflight` repeats it): every code item that lacks `verification_inputs` or `verification_target_ids` where the run policy requires them (`VERIFICATION_DECLARATION_MISSING`), and, for items that declare an optional `verification_command`, an unbound argv, an inline interpreter (also one reached through a venv link), a missing or invalid `env_allow`, or a runner whose dry-run output is neither `devflow-test-report-v2` nor JUnit whose failures match the assertion markers (a warning; a passing suite of either format does not warn). `setup ground-check` runs the same dry check for commands declared in `docs/plans/*.json`; it has no control state, so it checks only the shipped JUnit assertion markers and can warn about a runner that governing `junit_assertion_markers` would accept (`run start` applies those too). Each distinct declared command runs once with no targets, for up to `build.verify_timeout_seconds`, in the minimal environment. `harden configure` and the first `run next` check each gate's runner without launching it (`GATE_RUNNER_UNRESOLVED`, `GATE_RUNNER_HASH_DIFFERS`), and `enforcement protect-inventory` and the first `run next` refuse protected paths with uncommitted changes (`PROTECTED_PATHS_UNCOMMITTED`), naming them (a refusal git cannot answer counts as uncommitted). Before protection the recovery is to commit them and run `protect-inventory` again; after protection it is to restore them, or, for an intended change, to follow the whole approval sequence: `enforcement propose-protected-change`, `review package` and `review record` (the independent review), `enforcement approve-protected-change`, and only then commit the change. A commit alone clears this check but leaves the change unapproved, and verification still refuses it (`PROTECTED_CHANGE_BLOCKED`). `run start` does not check them, because a new run has no inventory yet; instead, beside the report, an enforced run's `run start` and `run preflight` return `protection_inventory_pending`, one pending human step per repository with no protected inventory, naming `enforcement protect-inventory` as the person's decision (with its `inventory_hash` and `governing_digest`). Without one, `build extend-tests`, RED and GREEN refuse `PROTECTION_INVENTORY_REQUIRED` naming the repositories (`repo_ids`) and the same decision. They also return `advisories`: a `VERIFICATION_COMMAND_UNDECLARED` warning for each enforced code item with no `verification_command`, whose runner no dry run checked; RED needs one that emits `devflow-test-report-v2` rows with `failure_phase` or JUnit assertion markers. A run started with no governing inputs (no resolved governing documents, so a null governing digest) gets a `governing_inputs_advisory` (`GOVERNING_INPUTS_ABSENT`, information only) from `run start`, and the acceptance report notes it as "no governing inputs (project-only)"; it is allowed and never a stop. `build extend-tests` takes only `input_paths`, `target_ids`, `reason` and `requested_by_finding` in its input file (the run and item come from `--run-id` and `--item`); any other key refuses `TEST_EXTENSION_BLOCKED` naming it in `unexpected_fields`. See the [build guide](../skills/build-work/GUIDE.md#prerequisites-checked-before-work-starts).

### Assertion reports for verification

For current-policy RED evidence, supply v2 JSON with `failure_phase: test-assertion`, or a JUnit assertion failure matching the shipped markers. Error-only and unclassified failure reports cannot establish RED. Approved governing JSON documents may extend the marker list. Migrate generic outcome-only JSON (`{"tests": [{"id": "t", "outcome": "failed"}]}`) by adding `"schema": "devflow-test-report-v2"` and a `failure_phase` to each failed row. Recommended phase mapping: `test-assertion` for an assertion that ran and failed, `setup-or-runtime` for import, setup, teardown, timeout and crash errors, `unknown` otherwise; a CI script's exit status is never `test-assertion`. See the [report formats](../skills/build-work/GUIDE.md#runner-report-formats) and the [build report contract](../skills/build-work/GUIDE.md#assertion-failure-phases-in-json-and-junit).

### Fixing the plan during a run

A plan fix does not need a new run. `build extend-tests ... --actor-id ACTOR` records who asked for a test-only amendment (the command refuses without `--actor-id`), works with the attempt open and lets an item that declared no test inputs or targets declare its own. Any other change uses `run amend-item`; on an enforced run it needs a recorded human approval first. Without one it refuses with `HUMAN_APPROVAL_REQUIRED`, naming `run approve` for kind `amend-item` and the exact subject, then the amendment to re-run. The subject binds the ruling (decision, why and cost_if_wrong) by hash as well as the replacement and plan, and the recorded ruling names the approving person as its actor. See the [build guide](../skills/build-work/GUIDE.md#fixing-the-plan-during-a-run).

After `run reverify`, an item whose targets came from `build extend-tests` records the extension again for the new attempt with the same input paths, targets, reason (and `requested_by_finding`); GREEN with `--red-proof-id` then reuses the earlier RED, because the integrity contract binds the extension's content, not the attempt it was recorded under. A stale extension refuses `TEST_EXTENSION_BLOCKED` (`reason: EXTENSION_STALE`) naming that renewal, and a RED/GREEN contract mismatch names the reuse path with the retained RED proved under the current contract (`reusable_red_ids`). When none qualifies, it asks for a fresh RED only on source that genuinely fails the changed test, and never for restoring older code. Changing the extension's content, targets or input paths still needs a new RED.

## Native review report recovery

Codex review progress is retained separately from its declared final answer.
Missing or multiple final answers stop report admission; the agent preserves the
raw evidence and reports the blocker. Historical unsealed outputs remain
unadmitted. See [native report phases](native-models.md#native-report-phases).

`UNENCODABLE_FINAL_ANSWER` means the selected final text cannot encode as UTF-8.
DevFlow records a terminal refusal and keeps the original messages for audit;
it does not repair the text or parse progress as a substitute. Missing, corrupt
or substituted phase evidence blocks native dispatch receipt replay. Preserve the
reported evidence and use its recovery guidance; old outputs are not resealed.

### Platform gate timeouts

Ask the agent to inspect raw failures and disclosed serial fallbacks under the [platform contract](reference/platform-suite.md); partial success grants no retry permission.

## Project limits and run overrides

Every size, time and count limit has one default and one hard upper bound in a
single registry (`workflow_lib/limits.py`). A project raises or lowers a limit
in the committed file `docs/devflow-settings.json` (see
[the example](examples/devflow-settings.json)): `{"schema_version": 1,
"limits": {"context.brief_max_bytes": 131072}}`. A change is an ordinary
reviewed commit and needs no DevFlow approval. DevFlow reads the file from
`HEAD` of the specification repository; a working-tree edit that is not
committed is ignored and run status reports `limits_settings_uncommitted`. If the repository or git cannot be read, status applies defaults and reports `limits_settings_unavailable`, and `run set-limit` refuses with `SETTINGS_UNAVAILABLE`. A
malformed file refuses with `SETTINGS_INVALID` naming the field, and a value
above a limit's hard bound refuses with `LIMIT_ABOVE_HARD_BOUND`.

The limits that can stop a run also include `native.invoke_prompt_max_bytes` (a host prompt, `NATIVE_PROMPT_OVER_LIMIT`), `review.standalone_snapshot_max_bytes` (a standalone review snapshot) and `hook.worker_input_max_bytes` (a lifecycle hook request); re-verification uses `build.verify_timeout_seconds`. Each refusal names the setting to change ([registry](reference/limits.md)).

Reviewers default to the implementer's host: shipped Claude and Codex reviewer mappings fill the one per-run reviewer authorization, so no custom model is named, and the human still approves that single proposal once per run. A different shipped model is used where one exists (Claude's `claude-opus-5-5` and `claude-sonnet-5-5` swap; Codex uses the shipped models its discovery lists); otherwise same-model review is recorded as such, and an unknown implementer model is recorded as "implementer model unknown". Set `"review": {"require_different_model": true}` in the same file to refuse same-model review and an unknown implementer model instead ([shipped mappings](native-models.md#shipped-same-harness-reviewer-mappings)).

`run status` (and only it) lists every effective limit with its source (`default`, `project`
or `run-override`) and the setting that changes it. To exceed the project value
for one run, a human records an approval, then sets the limit. The approval
file is `{"kind": "limit-override", "subject": {"run_id": ..., "limit": ...,
"value": ...}, "actor_id": ..., "provenance": {"kind": "user-message", "ref":
...}}`; the actor must not be an implementer, run actor or reviewer.

```bash
python3 skills/workflow/scripts/run.py run approve --root "$ROOT" --run-id "$RUN" --input approval.json --operation-id approve-1
python3 skills/workflow/scripts/run.py run set-limit --root "$ROOT" --run-id "$RUN" --limit context.brief_max_bytes --value 200000 --operation-id limit-1
```

A refused submission fails with `HUMAN_APPROVAL_INVALID` and a `reason` (for example `WAIVER_PROVENANCE_REQUIRED`, `WAIVER_INDEPENDENCE_REQUIRED`, `ACTOR_MISSING`, `ACTOR_IS_REVIEWER`) and records nothing. Without the approval, `run set-limit` refuses with `HUMAN_APPROVAL_REQUIRED`. A
value at or below the project value needs none.

## Unavailable native review evidence

A recorded review stops supplying new coverage when its retained phase evidence
is missing or changed. Fresh admission, PR publication/completion, acceptance,
gates and final appends verify the actual root. Restore the exact trusted bytes
or authorize a new review; invalid latest evidence cannot expose an older pass.
An exact committed operation retry returns stored facts without a phase-file
check. Review retries reject conflicting run/action/package/operation inputs;
generic storage retries retain their existing contracts. Those
facts grant no fresh permission. Control-root write access is the trust boundary.
See [the shared live guard](native-models.md#shared-live-evidence-guard) and
[the recovery example](examples/review-phase-evidence-liveness.md).
