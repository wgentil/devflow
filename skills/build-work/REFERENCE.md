# build-work procedures

Use explicit project check mappings for focused validation feedback. A focused pass never replaces outstanding full checks. Failure digests are bounded
navigation over original evidence; preserve the verifier verdict on digest failure.

## Verification and rework

```mermaid
flowchart TD
    Inputs["Check spec and applicable governing inputs"] --> Policy{"Changed governing files?"}
    Policy -->|Yes| Approve["Separate exact-diff human approval"]
    Policy -->|No| Attempt
    Approve --> Reassess["Reassess plan and verification; revalidate"]
    Reassess --> Fresh["Start fresh run for changed governing digest"]
    Fresh --> Attempt
    Attempt["Active item and attempt token"] --> Kind{"Work-item kind"}
    Kind -->|Code| Red["Record target RED failure with locked test hashes"]
    Red --> Native["Resolve native implementation model and immutable invocation scope"]
    Native --> Code["Implement code; record actual worker result"]
    Code --> Green["Run declared targets for GREEN"]
    Kind -->|IaC| Plan["Verify plan and policy"]
    Plan --> Auth["Record explicit apply authorization bound to plan"]
    Auth --> Apply["Verify apply and policy"]
    Kind -->|Agent configuration| Baseline["Record baseline evaluation"]
    Baseline --> Config["Update configuration and run post evaluation"]
    Green --> Passed{"Fresh kind-matched proof passed?"}
    Apply --> Passed
    Config --> Passed
    Passed -->|No| Fix["Agent diagnoses, fixes and reruns verification"]
    Fix --> Kind
    Passed -->|Yes| Result["Submit result and proceed to independent item review"]
    Result -.-> Gates["Later: configured E2E or red-team hardening commands"]
    Gates --> GatePass{"All required gates pass on current repository?"}
    GatePass -->|No; eligible and opted in| Repair["Explicit bounded repair claim and native worker"]
    Repair --> Rerun["Rerun configured gate and journal remaining failures"]
    Rerun --> GatePass
    GatePass -->|No; otherwise| Rework["Agent reworks and renews affected proof and reviews"]
    Rework --> Attempt
    GatePass -->|Yes| Delivery["Proceed to delivery checks"]
```

Unit and E2E suites can be declared code verification targets if they emit a
supported report. E2E and red-team checks can also be configured hardening gates.
Failures block the relevant gate. An explicit opted-in `repair next` command can
dispatch the current implementer for a failed configured hardening gate, rerun it,
and stop at attempt, time, spend or no-progress limits. Review findings and item
verification still need agent-led rework and fresh proof. No hook launches repair.
Test reruns have no enforced correction counter; review correction limits apply
when reviewers request changes.

Use this skill only for an active run attempt with declared test paths and target test IDs. Run the target test command and have it emit either JSON `{ "tests": [{ "id": "...", "outcome": "passed|failed|skipped|error" }] }` or JUnit XML to standard output. A nonzero exit alone never proves RED. GREEN requires all declared targets to pass and the same test files to match the recorded RED hashes.

```sh
python3 <plugin-root>/skills/workflow/scripts/run.py build verify \
  --root <control-root> --run-id <run-id> --attempt-id <token> \
  --phase red --argv-json '["python3", "test_runner.py", "tests/test_feature.py"]' \
  --test-path tests/test_feature.py --target-id tests.test_feature.TestFeature.test_case
```

Repeat with `--phase green` after implementation. The proof binds the run, item, token, registered repository, command, repository fingerprint, test hashes, exit status and captured logs. Unsupported reports, timeouts, stale tokens, changed tests and unrelated failures remain unverified. This helper cannot prevent an agent from running commands outside the recorded attempt.

The argv must name every `--test-path` as a token (`path`, `./path`, `--opt=path` or a pytest `path::test`), or name a declared, hashed runner configuration that contains the whole path; otherwise `VERIFY_ARGV_UNBOUND`. `VERIFY_INTERPRETER_FORBIDDEN` refuses shells (`sh`, `bash`, `zsh`, `dash`, `ksh`, `mksh`, `fish`, `cmd`, `powershell`, `pwsh`, plus `ash`, `csh`, `tcsh`, `rbash`, `nu` and `busybox <shell>`; any case, `.exe`/`.com`/`.cmd`/`.bat`/`.ps1`, quotes, trailing dots, any directory or Windows path, any flags; detection is by program name, so renamed or versioned copies such as `bash5` need the allow-list or review), `python -c` and `node -e`/`-p`/`--eval`/`--print` (names case-insensitive, symlinks followed), directly or through `env`, `uv run`, `npx`, `timeout`, `nice`, `command` or `exec`. A launcher option whose wrapped program is uncertain (`env -S`, `env -`, `env -P`, `npx -c`, any unlisted option, including uv global options before `run`) is refused as that form, for example `env -S`; accepted options are listed in `_LAUNCHERS` and `_UV_GLOBAL` in `skills/workflow/scripts/workflow_lib/subprocess_env.py`. `harden configure` `interpreter_allow` may list any of these entries or forms. A script or module run by an interpreter is allowed. A proof records the permitting entry as `interpreter_allowed`; GREEN must use the same entry as its RED, or neither uses one. Proofs record `runner` (resolved `path` and `sha256`); GREEN fails with `VERIFY_RUNNER_CHANGED` when that binary differs from a RED proof that recorded one. The command is resolved once: the interpreter check and the hash of its realpath use that selection, the command runs by that path, and a path no longer leading to the same file and sha256 after the run fails `VERIFY_RUNNER_CHANGED`. `harden configure` records each gate's `runner` (`which`, `sha256`), refuses `true`, `:` and `exit 0` with `GATE_COMMAND_NOOP`, and refuses a command that does not resolve to a readable file with `GATE_RUNNER_UNRESOLVED`. `harden gate` resolves its runner once and refuses `GATE_RUNNER_CHANGED` when that path or sha256 differs from the recorded one; it hashes that path's realpath after the repository fingerprint, runs the path, fails `GATE_RUNNER_CHANGED` if it no longer leads to the same file and sha256 after the run, and its proof records it as `runner`. Verification, gate and verifier commands get no stdin, and relative PATH entries resolve against the repository. A relative command path such as `./.venv/bin/python` runs unresolved; it and its target stay in the repository, except a venv interpreter's target (`pyvenv.cfg` above its `bin` or `Scripts`). On Windows `PATHEXT` resolves an extensionless or bare command to its on-disk name.

For IaC, run `build verify-iac-plan` with separate plan and policy argv JSON arrays. A passing policy command must emit JSON containing an empty `violations` list. After plan verification, record explicit scope with `build authorize-apply`, binding the active attempt, repository, exact argv arrays, actor, and plan proof ID; then apply with the returned authorization ID. Authorization is journaled and rejected if the repository changes after planning. For agent-configuration evaluation, record `verify-eval-set --phase baseline`, then run `--phase post --baseline-id ID` with the same case IDs and the configured pass-rate threshold.

Inspect recorded proposals with `build test-change list --root <control> --run-id <run>`: no proposal ID is needed; `proposals` is empty or contains the complete collection. Listing skips live-input preflight and receipt refresh; it does not approve, apply, establish work readiness or change authoritative state. See the [example](../../docs/examples/test-change-list.md).

If a RED-locked test needs a correction, propose a content-only patch with `build test-change propose`, review its returned patch and hash, then separately approve and apply that exact hash with the approving human's actor ID. An `applying` event is journaled before touching files, so gates stop accepting affected GREEN proofs even if the process is interrupted. Retrying reconciles an already-applied patch. Re-run verification after applying it. Use `build verify --report-format unittest` for verbose Python unittest output (JSON, JUnit also work). If an item remains unresolved through the correction limit, stop and record independent adjudication; do not keep cycling changes.

## Reusing recorded RED

For GREEN on a new attempt, explicitly pass `--red-proof-id ID`; add
`--red-run-id RUN` only for another run in the same control root. The helper
requires identical plan/spec/governing/item/repository identities, test hashes,
target IDs, argv and report format, with a real failed target in the source RED.
GREEN still executes freshly under the current token. Legacy proofs missing this
contract cannot be reused. No manual implementation removal is required when a
qualifying recorded RED exists. A changed test or verifier requires new RED.

Regression tests for a review-driven fix go in a new test file through
`build extend-tests` (same directory as the item's RED-bound tests), so the
existing RED-bound files stay byte-identical. A test review may then cite, for a
behaviour the fix did not touch, a retained RED of an earlier attempt of the same
item: passed and fresh, every file and locked input it bound unchanged in the
current GREEN, the runner argv extended only by the new files and the runner
binary unchanged, a cited target failed by assertion, and its source differs from
the GREEN's. The current attempt's own RED/GREEN pair is still checked. The review
package lists the qualifying REDs per behaviour under `red_evidence`; when none
qualifies the review refuses `TEST_QUALITY_BLOCKED` with reason
`RED_EVIDENCE_UNAVAILABLE`, whose recovery is this evidence step, not a new review.

## Reverify completed work

When later commits stale a completed code item's exact-head proof, run
`enforcement observe-source` and renew the item's `review contract` (any commit
stales it), then `run reverify --root CONTROL --run-id RUN --item ITEM`. It
issues a fresh token and makes the item pending. Keep implementation files; run
GREEN with `--red-proof-id` only when its recorded contract qualifies (above),
then submit `passed` with the new proof ID.
Reverify one item at a time (reverify, GREEN, `run result`): a run has one
active attempt. Old tokens/proofs cannot complete the new attempt. Affected item
evidence stays in history; its reviews and acceptance need renewal. Same-token
workflows still work. Unrelated commits also stale proofs. Finish all planned
commits first; commit nothing between checks. Stop/reconcile active workers or
repairs first. Non-code items use their existing verifier flows.

## Result proof identity

Capture `proof_id` (alias of `id`) from successful verification and submit it as
`verifier_proof_id` with `outcome: passed`. Missing/mismatched proof or success-like
aliases do not consume the token. Deliberate nonpassing outcomes are unverified;
no reported result alone completes work. The stored proof schema is unchanged.

## Runner reports and executable failures

JSON target IDs are exact strings. JUnit IDs use `classname.name`, or `name` when classname is absent. Format-only [JSON](../../docs/examples/target-test-report.json) and [JUnit](../../docs/examples/target-test-report.junit.xml) examples show the same non-Python target. A project-owned runner must execute real tests and translate their results; no Node, pytest or PHPUnit adapter is shipped. Lock project-owned runner scripts with `--test-path` to bind their bytes too.

GREEN and reusable RED must report every requested target. A process/import failure alone is not RED: arrange the smallest executable interface so the intended assertion runs and fails. Preserve meaningful assertions; do not fabricate reports. Existing same-token RED behavior still accepts an observed declared-target failure without requiring all targets to appear.

## Runner report formats

See [GUIDE](GUIDE.md#runner-report-formats).

## JUnit assertion classification

`build verify --report-format junit` classifies each case's failure phase from `definitions/junit-assertion-markers.json` and any approved JSON governing-document `junit_assertion_markers` extensions. Error cases use `setup-or-runtime`; failures without a recognized marker use `unknown`. Only a failing declared target classified `test-assertion` substantiates assertion RED. The integrity record retains `failure_phases` per JUnit case and the existing `classification` used by linked proof validation. The `devflow-test-report-v2` JSON path is unchanged. See the [marker and report contract](GUIDE.md#assertion-failure-phases-in-json-and-junit).

## Configured platform gates

[Platform contract](../../docs/reference/platform-suite.md): execution/fallback, blob reuse, raw failures, limitations. Diagnostics grant no gate status.

```mermaid
flowchart LR
    Plan[Parent inventory] --> Workers[Bounded workers]
    Workers -->|Valid| Outcomes[Original outcomes]
    Workers -->|Rejected return| Parent[Disclosed serial fallback]
    Parent --> Outcomes
    Workers -->|Missing or exception| Block[Fail closed]
    Plan -->|Custom or failfast| Serial[Original serial path]
```
