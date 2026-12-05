# build-work usage guide

Read the [shared setup and conventions](../../docs/skills.md#shared-setup) first.
Commands below use its `df` function and path variables.

## Purpose and prerequisites

For delegated model work, the harness supplies [task facts](../../docs/reference/task-routing.md#task-decisions). Load controls/recovery sections only when needed; prepared interactive requests do not start workers.

Verification responses add an advisory `failure_digest` beside the original
proof. It preserves verdicts, exit codes and complete evidence references, with
bounded error excerpts and explicit omissions. Digest failure never turns a
failed/unknown verifier result into success.

Before validation, use `build validation-plan --config` with explicit project-owned
check mappings and repeated `--changed-path` values. The plan selects focused
feedback but retains every required check outstanding; it executes no commands.
See [validation-checks.json](../../docs/examples/validation-checks.json).

```mermaid
flowchart LR
    Changes[Changed paths and explicit check mapping] --> Plan[Focused feedback and full required set]
    Plan --> Runner[Existing authorized verification runner]
    Runner --> Evidence[Unchanged verdict and raw evidence]
    Evidence --> Digest[Advisory bounded failure digest]
```

Record actual verification for the active attempt. Register the item's repository
and save the token returned by `run next` as `ATTEMPT`. Code targets require RED
and GREEN evidence with unchanged test-file hashes.

## Unit-test example

In a disposable application checkout, copy `test_greeting.py` into `tests/` and
copy `test_runner.py` to the application root and start with `greet` returning an
incorrect result. Keep the test unchanged between
RED and GREEN. Run from your documentation shell:

```sh
df build verify --root "$CONTROL" --run-id greeting-run --attempt-id "$ATTEMPT" --phase red --argv-json '["python3","-B","test_runner.py","tests/test_greeting.py"]' --test-path tests/test_greeting.py --target-id test_greeting.GreetingTests.test_name --report-format json
# Implement greet(name) as in docs/examples/greeting.py, then:
GREEN_JSON=$(df build verify --root "$CONTROL" --run-id greeting-run --attempt-id "$ATTEMPT" --phase green --argv-json '["python3","-B","test_runner.py","tests/test_greeting.py"]' --test-path tests/test_greeting.py --target-id test_greeting.GreetingTests.test_name --report-format json)
GREEN_PROOF=$(python3 -c 'import json,sys; print(json.loads(sys.argv[1])["proof_id"])' "$GREEN_JSON")
RESULT_JSON=$(python3 -c 'import json,sys; print(json.dumps({"outcome":"passed","verifier_proof_id":sys.argv[1]}))' "$GREEN_PROOF")
df run result --root "$CONTROL" --run-id greeting-run --attempt-id "$ATTEMPT" --result "$RESULT_JSON" --operation-id result-W1
```

The proof captures IDs, repository fingerprint, test hashes, command, timestamps
and log references. A nonzero exit by itself is not RED; declared targets must
actually fail. GREEN requires every declared target to pass and a stable repo.
Commit the item's work before GREEN: GREEN binds the exact HEAD, so a commit after GREEN stales it.
The argv names each test path; see [verification](REFERENCE.md#verification-and-rework) for argv binding; a runner the argv reaches only through a configuration it names (a script listed in `jest.config.js`, say) is bound only when declared, so lock it with `--test-path`.
The bundled runner executes real unittest cases and emits portable JSON; `-B`
avoids bytecode changes during fingerprint checks. Its JSON has no `failure_phase`, so
it cannot prove RED on an enforced run: use [test_runner_v2.py](../../docs/examples/test_runner_v2.py)
there (`devflow-test-report-v2`; a failure is `test-assertion` only when its failing frame is
the test method, so an assertion in `setUp` or a helper is `setup-or-runtime`). A runner committed into the
project (such as `tools/test_runner_v2.py`) is also declared as a `--test-path`, so its bytes are bound between RED
and GREEN. The verbose
unittest adapter reads both the 3.10 and 3.11+ id formats but never proves RED. Target IDs follow the runner; the v2 runner's are module paths from the root (`tests.test_x.Class.test_y`), the same as the 3.11+ verbose adapter's. JSON reports use `{"tests":[{"id":"TARGET","outcome":"passed"}]}`; JUnit XML
is selected with `--report-format junit`. Declare E2E targets the same way when
the runner emits a supported report; hardening gates accept exit-status commands.

## Other item kinds

IaC: `build verify-iac-plan` takes `--plan-argv-json` and `--policy-argv-json`.
After real user approval, `build authorize-apply` takes exact apply/policy argv,
`--plan-proof-id` and `--actor-id`; `build verify-iac-apply` takes the returned
`--authorization-id`. All use root/run/attempt. Policy commands must report an
empty JSON `violations` list. Apply may change external infrastructure.

Agent configuration: `build verify-eval-set` takes `--eval-argv-json`,
`--phase baseline|post` and `--pass-rate-threshold`; post additionally needs
`--baseline-id`. Use the same evaluation case IDs. Inspect subcommand help for
complete arguments and the current verifier contracts before configuring tools.

## Failure and recovery

If required context preparation blocks, use [preparation recovery](../../docs/context-efficiency.md#preparation-recovery). Distinguish worker time from input preflight and byte limits; resolve the reported phase before starting work.

Check `passed` and `failure`, not just shell exit status. Fix failed implementation
and rerun. An opted-in, explicit bounded repair cycle can launch the current
implementer for failed configured hardening gates and rerun those gates; see
[workflow repair](../workflow/GUIDE.md#optional-bounded-repair). It does not
replace item RED/GREEN proof or independent review. Timeout, changed files or
unsupported reports do not complete the item. If abandoning an attempt, use
`run abandon --attempt-id "$ATTEMPT"`, then `run retry --item W1`, with root/run
and distinct operation IDs. A new token needs fresh GREEN; an explicitly qualified recorded RED may be reused.

Locked-test correction uses `build test-change propose --patch-file --reason
--item`, then separate `approve --proposal-id --confirm-hash --actor-id` and
`apply --proposal-id --confirm-hash` after real approval. All require root/run.
Inspect the run's recorded proposals with `build test-change list --root "$CONTROL"
--run-id greeting-run`; no proposal ID is required. It returns `{"proposals": {}}`
when empty, or the complete recorded collection without approving or applying it.
This reads historical records without live-input preflight or governing receipt
refresh; listing does not establish readiness for work.
See the [developer example](../../docs/examples/test-change-list.md).

Applied changes invalidate affected GREEN proof. Never weaken tests merely to
claim GREEN. Continue with independent review.

## Host usage example

Read [canonical guidance](../../docs/hosts.md). Stage routing is declared in this skill.

## Governing-document evidence

Read [canonical guidance](../../docs/reference/governing-inputs.md#governing-document-evidence). Stage routing is declared in this skill.

## Governing input reassessment

Read [canonical guidance](../../docs/reference/governing-inputs.md#governing-input-reassessment). Stage routing is declared in this skill.

## Recorded RED reuse

To verify an existing implementation under a new attempt, keep the test runner,
tests and target IDs unchanged and pass `--red-proof-id` to GREEN. For an explicit
cross-run source also pass `--red-run-id`. See [eligibility and provenance](REFERENCE.md#reusing-recorded-red).
A matching source does not skip GREEN execution or repository-freshness checks.

## Stale completed items

`run reverify` opens a fresh attempt for completed code work after later commits
invalidate its proof. Use [the final-head recovery sequence](REFERENCE.md#reverify-completed-work);
do not remove implementation files to manufacture RED. Regression tests for a
review-driven fix go in a new test file through `build extend-tests`, so the
existing RED-bound test files stay byte-identical and their earlier RED still counts.
The extension is cumulative and explicit: send the current extension's inputs and
targets plus the new ones; DevFlow never merges them (`LOCKED_INPUTS_OMITTED` prints the merged input).
Reported recovery actions
name affected items. A qualifying recorded RED is explicit, not assumed.

## Proof-bound result contract

Successful code verification returns `proof_id` and the identical legacy `id`.
For completion submit `outcome: passed` with `verifier_proof_id`. Success-like
labels without that contract fail before consuming the token; correct the request
and retry. Deliberate nonpassing labels such as `failed`, `blocked`, `skipped`
or `error` record an unverified result and leave the item pending. Other
non-success labels likewise never complete work. No proof is selected implicitly.


## Opt-in enforcement development foundation

Explicitly adopted runs apply versioned clarification checks at affected action
boundaries. Preserve actual user-answer provenance and renew stale preparation;
read-only assessments remain possible. New runs select shared enforcement; historical runs require explicit adoption. Specialist review and bounded repair use these foundations; see [current scope and developer contracts](../../docs/reference/python-enforcement.md).

Adopted code verification requires declared governing protection inventories.
Capture binds compact protected-content receipts before and after execution;
changing that context requires renewed linked evidence. Raw RED/GREEN remains
pending semantic approval by the existing independent review round. Code and
typed tools reserve a durable execution identity; an exact operation retry reuses
the result. Uncertain executions require reconciliation before replacement.

```mermaid
flowchart LR
    Adopt[Explicitly adopted run] --> Check[Current action and question checks]
    Check -->|Affected unresolved question| Ask[Record actual user answer]
    Ask --> Check
    Check -->|Allowed| Protect[Validate current declared protection context]
    Protect --> Claim[Reserve durable tool execution]
    Claim --> Launch[Immediate live action and input recheck]
    Launch --> Capture[Capture raw RED and GREEN evidence]
    Capture --> Review[Existing independent review assesses test oracle]
    Review --> Existing[Existing verification and review gates]
```

## Current-policy contract prerequisites

Derive the scoped [implementation contract](../../docs/reference/adversarial-review.md#derived-implementation-contracts-and-configured-checks)
from approved rules. Preserve pending question text, source bindings and labeled
cause hypotheses. Run only configured checks; missing tools or failed checks
remain blockers. Diagnostic inspection does not grant an accepted review pass.

```mermaid
flowchart LR
    Rules[Approved rules and actual decisions] --> Contract[Derived observable behavior]
    Contract --> Checks[Configured checks with live guards]
    Checks --> Facts[Raw proof and neighboring behavior evidence]
    Rules --> Question[Ask about missing business authority]
```

## Independent test quality

The current-policy test perspective must map approved behavior to actual locked
assertions and relevant incorrect alternatives. Read the [test-quality contract](../../docs/reference/adversarial-review.md#test-quality-assessment).
A defect's real assertion RED then corrected GREEN can supply discrimination;
a setup crash or always-passing assertion cannot. Optional challenges run only in
owned copies with authorized commands and retained reports.

```mermaid
flowchart LR
    Rule[Independent rule or actual decision] --> Assertion[Mapped locked assertions]
    Assertion --> Wrong[Relevant incorrect behavior]
    Wrong --> RED[Actual assertion RED]
    RED --> GREEN[Corrected GREEN]
    GREEN --> Review[Independent test-quality judgment]
```

Passing test review also requires registered independent oracle approval for
actual current RED/GREEN; unchanged source does not establish a corrected defect.
Selected current proof/contract material is retained in the full review artifact.


## Explicit bounded repair and regression renewal

Follow the [live driver contract](../../docs/reference/adversarial-review.md#bounded-live-execution)
for authorized bounded fixes, additive locked regression inputs, actual RED/GREEN,
independent rereview and observed recovery. Creation/status never starts a loop.

```mermaid
flowchart LR
    Scope[Explicit scope and finite authorization] --> Red[Actual locked RED]
    Red --> Fix[Actual correction]
    Fix --> Green[Linked GREEN and cheap checks]
    Green --> Review[Independent required assessments]
    Review --> Close[Original constituent closure]
    Green -->|Known assertion remains| Bounds[Retained limits and no-progress guard]
    Bounds --> Red
    Fix -->|Uncertain| Recover[Observed recovery without replacement]
```

## Prerequisites checked before work starts

`run start` reports every code item without `verification_inputs` or `verification_target_ids` (`VERIFICATION_DECLARATION_MISSING`) where the run policy requires them, all at once, and (with `run preflight`) dry-checks each item's optional `verification_command`, which needs an `env_allow` list: `VERIFY_ARGV_UNBOUND`, `VERIFY_INTERPRETER_FORBIDDEN`, `VERIFY_ARGV_OUTSIDE_REPOSITORY` (commit the runner into the project), `ENV_ALLOW_INVALID`, and the warning `RUNNER_REPORT_UNSTRUCTURED` ([formats](REFERENCE.md#runner-reports-and-executable-failures)). `harden configure` checks gates only (`GATE_RUNNER_UNRESOLVED`, `GATE_RUNNER_HASH_DIFFERS`); the first `run next` checks gates and protected paths (`PROTECTED_PATHS_UNCOMMITTED`, also at `enforcement protect-inventory`). Each problem names its item or gate with the exact recovery; no gate command is launched. Declare every plan amendment these checks call for at preflight, before the first `run next`: an amendment binds the whole plan, so a later one stales every item's package, contract and risk record. See [setup and usage](../../docs/setup-and-usage.md#prerequisites-reported-before-work-starts). For an enforced run, `run start` and `run preflight` also return `effect_limits_pending` (beside the report, so `status` can stay `ok`) while no finite effect limits are configured. It names the `enforcement configure-effects` command as a human decision: the person sets `max_attempts`, cost and elapsed time, so do not choose them. Read it before the first review dispatch, which would otherwise refuse with `EFFECT_BLOCKED`. Beside it, `protection_inventory_pending` names each repository with no protected inventory (the person's `enforcement protect-inventory` decision, needed before extend-tests, RED and GREEN); its `inventory_hash_argv` (`enforcement inventory-hash`, read-only) prints the inventory and the `inventory_hash` the person authorizes, so never import DevFlow's modules to compute it, and `advisories` warns of each code item with no `verification_command` (`VERIFICATION_COMMAND_UNDECLARED`): its runner gets no dry run, so RED needs a v2 or JUnit runner. A run with no governing inputs (project-only) gets an information-only `governing_inputs_advisory` from `run start`; nothing refuses.

## Assertion failure phases in JSON and JUnit

Current-policy RED must substantiate a target assertion failure. Use `devflow-test-report-v2` JSON with each failing target declaring `failure_phase: test-assertion`; generic outcome-only JSON does not establish that phase. Setup/import/discovery/teardown errors do not qualify. See the [v2 example](../../docs/examples/target-test-report-v2.json).

With `--report-format junit`, a `<failure>` establishes `test-assertion` when its `type`, `message` or body contains a shipped literal marker: `AssertionError`, `AssertionFailedError`, `assert ` (including its trailing space), `expect(`, `Expected`, `toBe`, or `toEqual`. Matching is case-sensitive. The list is shipped in [junit-assertion-markers.json](../../definitions/junit-assertion-markers.json). `<error>` takes precedence and classifies as `setup-or-runtime`, even if it contains an assertion marker. An unclassified `<failure>` stays `unknown`; neither establishes RED. Independent review still assesses the assertion's oracle and requirement relevance.

An approved JSON governing document may add `"junit_assertion_markers": ["ProjectPredicate"]`. Declare that document through the existing governing-document workflow and approve its exact change. Extensions add literal markers to the shipped list; they cannot remove defaults. Changed governing input still requires the existing reassessment/fresh-run process. Marker settings come from the current approved governing receipt, never from the test report.

## Runner report formats

A runner's output must show which target failed and why. Two formats qualify; the failure phase decides whether a failure can be RED.

`devflow-test-report-v2` JSON is `{"schema": "devflow-test-report-v2", "tests": [...]}`. Each row has an exact `id` (the declared target ID), an `outcome` (`passed`, `failed`, `skipped` or `error`) and, on every failed row, a `failure_phase`. Generic outcome-only JSON (rows without `schema` or `failure_phase`) is accepted for GREEN but cannot establish RED. Migrate by adding the schema line and a phase per failed row:

```json
{"tests": [{"id": "sync.upserts_existing_row", "outcome": "failed"}]}
```

becomes

```json
{"schema": "devflow-test-report-v2", "tests": [{"id": "sync.upserts_existing_row", "outcome": "failed", "failure_phase": "test-assertion"}]}
```

Recommended phase mapping: `test-assertion` only for a test body whose assertion ran and failed; `setup-or-runtime` for import, collection, fixture, setup, teardown, timeout and crash errors; `unknown` when the runner cannot tell. A CI script's exit status, a lint or build step and a runner wrapper exit are never `test-assertion`: report them as `setup-or-runtime` or leave them out of the report. Rows for tests that are not declared targets are kept for audit and never block recording. See the [v2 example](../../docs/examples/target-test-report-v2.json), the [phase example](../../docs/examples/target-test-report-v2-phases.json) and the generic [before example](../../docs/examples/target-test-report.json).

JUnit reports (`--report-format junit`) are classified by the shipped `junit_assertion_markers` (and approved governing extensions): a `<failure>` matching a marker is `test-assertion`, `<error>` is `setup-or-runtime`, anything else `unknown`. The markers and extension rules are in [Assertion failure phases in JSON and JUnit](#assertion-failure-phases-in-json-and-junit); run `run preflight` to dry-check a runner (`RUNNER_REPORT_UNSTRUCTURED`).

## Fixing the plan during a run

A plan fix does not need a new run. For a test-only gap, `build extend-tests --root ROOT --run-id RUN --item ITEM --input extra-tests.json --operation-id ID --actor-id ACTOR` records who asked (`--actor-id` is required; without it the command refuses and names the flag). It adds test files and target IDs, may declare them for an item that declared none, works with the attempt open, and never replaces locked inputs. The argv must name every declared input ([argv binding](REFERENCE.md#verification-and-rework)); under `-m unittest` or the unmodified shipped v2 runner, a positional dotted module, target or `.py` path also binds its ancestor package `__init__.py` files (`tests.test_slug` binds `tests/__init__.py`). With a declared `verification_command`, extend-tests refuses an unbound input (`VERIFY_ARGV_UNBOUND`, naming it) before recording, and `run preflight` binds the extension's inputs too; without one, `build verify` checks it at RED. A RED refusal's recovery is `build verify` again with those paths in `--argv-json`. Any other plan change uses `run amend-item` (no active attempt). On an enforced run it first needs a human approval of that exact amendment: the refusal `HUMAN_APPROVAL_REQUIRED` names `run approve` with kind `amend-item` and the subject `{run_id, item_id, replacement_hash, plan_hash, ruling_hash}` (`ruling_hash` binds the ruling's decision, why and cost_if_wrong, which the refusal shows as `ruling`); the user records it (user-message provenance, an actor who did not review the run), then re-runs `run amend-item` with that same ruling. The event records `approval_hash`, and the recorded ruling names the approving person as `actor_id` and the agent that wrote it as `proposed_by`; the run, its history and its evidence are kept, and the amended item and dependent reviews are renewed. Runs without enforcement amend as before.

### A test a reviewer requested

When a review finding asks for a test the code already satisfies (walkthrough2's T-1: no test used a digit), the new test passes at once and cannot fail first. Retry the item (`run retry`), add the test in a new test file, and record it on the active retried attempt with `build extend-tests` whose input also names `"requested_by_finding": "<finding id>"`. With a declared `verification_command.argv`, the added files bind as its trailing arguments; do not amend the item. The finding must be a recorded, open finding of this run and item from a recorded review, naming the perspective that raised it among its `required_perspectives`; the inputs the prior passed GREEN bound stay unchanged, and every other input must be a file that did not exist at that GREEN's commit and shows as added since it (else `INPUT_NOT_NEW`, naming those paths); naming a file in a plain extension first does not change that. Anything else is refused with `TEST_EXTENSION_BLOCKED`. If the retry only added files since the prior passed GREEN (its tree was committed; every change is a new file, status A or untracked, and only the extension's own; any modified, deleted or renamed file counts as an implementation change), each added file sits in a directory that already holds one of the item's RED-bound test files, and the GREEN contract differs from that attempt's RED only by the requested targets in the added files (the runner may name the added files only as trailing arguments, and no name may start with `-`), the GREEN pairs with the prior attempt's RED (or the RED its GREEN reused with `--red-proof-id` after `run reverify`, when that is a passed, fresh RED of the item under an identical integrity contract): the proof records `red_source.lineage: reviewer-requested-lineage` with the prior attempt, its GREEN, the finding and its perspective, and every requested target must pass on the current source. Any code change, a requested target in a file the RED already ran, or a changed RED-bound file falls back to the ordinary rules (a RED of this attempt first); the refusal names why in `lineage_refused`, and its recovery names that ordinary path. An untracked file that is not an input of the extension does not fall back: the GREEN is refused with `TEST_INTEGRITY_BLOCKED` (`integrity: lineage-untracked`) naming the files. Remove or ignore them (keep the tree clean, or ignore `.devflow/` when host input files are written into the project), or commit them, then verify GREEN again; a committed file that is not an extension input counts as an implementation change, so that GREEN then needs a RED of this attempt. An added target without `requested_by_finding` always needs RED. The finding stays open, so the item cannot pass, until a re-review of the same perspective returns `resolved` for it in `closure_dispositions` and `enforcement close-finding` records that. The review package re-checks a lineage GREEN's recorded additions against the repository before review; when they differ it refuses with `integrity: lineage-changed`, naming the paths, and its recovery verifies GREEN again for the same item and attempt. A requested target that did not pass on the current source (the runner may exit 0 while it was skipped or not run) is refused with `TEST_INTEGRITY_BLOCKED` (`integrity: lineage-target-not-passed`) naming the targets; make each run and pass, then verify GREEN again for the same item and attempt, and never record a RED for it. A lineage does not chain: when the prior passed GREEN was itself a reviewer-requested lineage GREEN, the lineage is refused. A reverify is not a chain: after `run reverify`, renew the extension with the same content (even once the finding is resolved); a GREEN whose integrity contract equals the prior lineage GREEN's pairs with the same RED and records `red_source.carried_from`, and any changed test, runner or target refuses. When a refused lineage's GREEN shows every target passing on an implementation unchanged since the prior passed GREEN, no RED can fail first, so the recovery is the person's `red-evidence-decision`, never a RED. The person records that decision with `run approve` (kind `red-evidence-decision`: item, behavior, targets and a choice); only `accept-without-red` lets the test review cite it as `red_exemption`, disclosed as "accepted without RED", and the run still fails AUT-10. A RED in which some contract behavior has no target failing by assertion, and no retained RED with unchanged test files and runner covers it, is refused with `BEHAVIOR_RED_MISSING`: fix the placeholder and record RED again before any GREEN.

## Configured platform gates

Use the [platform contract](../../docs/reference/platform-suite.md) for evidence/fallbacks; never reclassify tests for speed.

`--timeout` on the verify commands defaults to the effective `build.verify_timeout_seconds`; see [limits](../../docs/reference/limits.md).
