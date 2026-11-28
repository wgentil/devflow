# Claude Code adapter

Enable DevFlow, open a Git project and invoke `/devflow:workflow`. Workflow resolves
bundled helpers and initializes the project. Capture the actual session ID from host
metadata; never derive it from a task title or model text. Explicitly attach and map
host task IDs before enforcement applies. See [hosts](../../docs/hosts.md).

SessionStart rebuilds full context. UserPromptSubmit emits context when relevant
state changes. A refusal the agent's reply can repair (unapproved or stale specification,
stale plan, context over budget, detached or mismatched binding, missing contract
evidence) lets the prompt through with a `DevFlow advisory` in `additionalContext`
that names the code and the recovery; reference, scope, preparation, approval and
unsupported-policy refusals still block submission.
TaskCompleted checks mapped tasks and exits 2 with feedback on blockers. Unmapped
tasks remain unaffected. Stop is always nonblocking; pausing does not trigger rework.
The hook adapter uses Claude command-hook exec form with `python3` and a
plugin-root script argument, avoiding shell-dependent path expansion. An installed
Python 3.11+ executable named `python3` must be available to the host. This
form has passed package validation. Earlier Windows CI checked installed hook
files and script behavior; live event dispatch for the current launcher remains
unverified. See [platform validation](../../docs/windows-validation.md). The adapter uses bounded JSON, argument arrays and a helper timeout. It never
runs tests, calls providers, changes ownership or creates attempts. The brief cache
is disposable; completion always rereads shared eligibility and live repository data.

Every blocking or advisory decision, and every limit diagnostic, prints its blocker IDs
and the exact next step on stderr: a `devflow` command with the inputs to write, a named
human decision, or the settings change to commit. See
[refusal recovery](../../docs/reference/python-enforcement.md#refusal-recovery).

Malformed payloads get bounded diagnostics; mapped failures block when event/session
scope is known. Corrupt project-local locators can be diagnosed from journal state.
An external control root whose locator is lost needs explicit attachment repair.
No host cache is an authentication boundary against arbitrary filesystem edits.

Supported model/effort surfaces vary by host version/account. The hook adapter
never launches model work. Explicit native discovery/probe/run helpers can launch
scoped Claude workers and record observed model identity, but effective effort
remains unknown, so strict Claude dispatch stays blocked. No capability-validated
provider mappings ship. See [native workers](../../docs/native-models.md).

Official contracts: [hooks](https://code.claude.com/docs/en/hooks) and
[plugin manifest](https://code.claude.com/docs/en/plugins-reference).

For new delegated work, the adapter renderer produces documented model/effort
fields for native agents. Confirm the host accepts them and report account policy
substitutions. Rendering alone grants no strict observation receipt. The actual
Claude 2.1.284 task-completion smoke passed in a relocated read-only package.

CLI capability discovery reports isolated and interactive paths separately. A
non-fork interactive effort request needs Claude Code 2.1.292+ and an available
enclosing host bridge; version alone is insufficient. Relevant effort/forced-model
environment overrides are disclosed, never cleared automatically. Fork controls
are not inferred from non-fork support. Effective effort observation remains a
separate limitation and strict dispatch retains its existing block.
