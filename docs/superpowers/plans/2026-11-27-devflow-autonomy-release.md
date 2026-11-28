# DevFlow Autonomy Release Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make a DevFlow run proceed unattended except for named human approvals (AUT-1 to AUT-12), prove it on native Windows CI, and record a live Claude-host and Codex-host acceptance run.

**Architecture:** Three new shared modules carry the cross-cutting parts: `workflow_lib/limits.py` (one registry of every limit, read from a committed project settings file), `workflow_lib/human_approvals.py` (recorded human approvals for run-scoped limit overrides and enforced-run amendments) and `workflow_lib/recovery.py` (blocker IDs plus an exact next command or named human decision for every refusal). Feature tasks change the existing call sites at 184bbe0. Native Windows failures are fixed first, one task per root cause, so every later test is written Windows-aware. Two final tasks need the user: pushing a branch to run CI, and running the real host CLIs.

**Tech Stack:** Python 3.11 standard library (local `python3`), `unittest`, git, GitHub Actions.

**Spec:** `docs/specs/devflow-autonomy-release.md` (JSON twin `docs/specs/devflow-autonomy-release.json`, approved content hash `4e7ee3e9ec29fc7b60c45942919f5ee591fc03948e120313af47dd3eb441ddb8`). Line references below are at `184bbe0`.

**Execution order:** Tasks 1–14, then 16–23, then 15, then 24–27. Task numbers stay as written. Tasks 13, 16, 19, 21 and 22 each add recovery entries to `recovery.py` for the refusals they create or change. Task 15 runs after them as the final sweep: every refusal site, including theirs, has blockers and a recovery that parses.

## Global Constraints

- Branch `feat/devflow-autonomy-release`, base `184bbe0`. No push, tag, PR or other remote call except in Task 26 after its STOP step, and the tag and publish in Task 27 after its STOP step 7.
- Never run a real `claude` or `codex` CLI except in Task 27 after its STOP step 1. Tagging or publishing happens only in Task 27 after its STOP step 7. Tests never start one (Task 1's guard fails any test that does).
- Run tests with the hosts hidden from PATH:
  `HOSTLESS_BIN=$(mktemp -d) && ln -s "$(command -v python3)" "$(command -v git)" "$HOSTLESS_BIN"/ && cd tests && env PATH="$HOSTLESS_BIN:/usr/bin:/bin" PYTHONPATH=.. python3 -B -m unittest -v <modules>`.
  Under that PATH `command -v claude codex` prints nothing.
- Test first: every new test fails by assertion before its fix. Never skip, delete or weaken an existing test. A pre-existing test may have its fixture or expected platform spelling changed only to keep its original intent on a new platform or default (Tasks 2–5, 7, 9, 11, 25). Each such change is listed in the commit body. No assertion is removed or loosened. The only change to an assertion is `test_prompt_hook_composition.test_prompt_hook_authority_refusals_still_block` (Task 14, through an approved protected-test change). If any other existing test must change, stop and report to the controller with the diff before editing it. Probe first: prototype the fix in a scratch worktree, run the modules named in the task's last step, and list every pre-existing test that fails.
- A Windows-aware test asserts the Windows equivalent (`Scripts` and `.exe` paths, PATHEXT, drive letters, case rules); it is never `skipIf(os.name == 'nt')` for a Phase 1 assertion.
- Limit checks never run in a journal reducer. The command entry point checks the effective value and records it in the event payload. The reducer only stores it, so replay never depends on the settings at HEAD.
- Journals recorded before this release replay unchanged. New behaviour is selected by new event fields or new event kinds, never by changing an old reducer's result for an old payload.
- Runtime code uses only the Python 3.11 standard library.
- Follow `AGENTS.md`: update the affected `SKILL.md`, `GUIDE.md`, `REFERENCE.md`, `docs/` pages and `docs/examples/` in the same task. Review `docs/setup-and-usage.md` in every task and say in the commit body whether it changed. Keep `python3 -B scripts/check_documentation.py --check` clean (`--write` regenerates `docs/reference/context-size-report.json`).
- Public-safe content only: no user names, private paths or private project names in code, docs, tests or evidence.
- Never open, read, grep or cite `docs/superpowers/reviews/2026-11-07-devflow-adversarial-review.md`, `docs/superpowers/specs/2026-11-07-devflow-hardening-and-efficiency-spec.md` or `docs/superpowers/specs/2026-11-07-devflow-hardening-codex-kickoff.md`. Exclude `docs/superpowers/reviews` and `docs/superpowers/specs` from every grep.
- Gates before final review: `python3 -B scripts/check_documentation.py --check` and `python3 -B scripts/run_platform_tests.py --output <scratch>/platform-report.json` (about 10 minutes), both under the hostless PATH.
- Commit messages end with
  `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>` and
  `Claude-Session: https://claude.ai/code/session_01Myuft6aKwJa7gAo6QhzStW`.

## Review Focus

- A project with no `docs/devflow-settings.json`, or a malformed one, keeps today's behaviour, or gets one clear refusal naming the file and the field (Task 10: `test_missing_settings_use_defaults`, `test_malformed_settings_refuse_naming_field`).
- A settings value edited but not committed has no effect and is reported, so an agent cannot raise its own limit without a commit (Task 10: `test_uncommitted_settings_are_ignored_and_reported`).
- Older journals replay byte-identical state after Tasks 17, 20, 21 and 22 (each task has an `..._replays_unchanged` test).
- A recovery command quoted by a refusal really parses: every `command` recovery entry is accepted by DevFlow's own argument parser (Task 15: `test_every_recovery_command_parses`).
- The prompt hook's new advisory never turns a TaskCompleted block into an allow, and an oversized hook input event still blocks (Task 14: `test_task_completed_states_still_block`, existing `test_claude_hooks.test_oversized_known_prompt_event_blocks`).

---

### Task 1: Bring in the CI test-isolation fix

**Files:**
- Merge: local branch `fix/ci-test-host-isolation` (adds `tests/host_isolation.py`, a vendored sha-pinned oracle under `tests/fixtures/`, a `.gitattributes` line, and edits to `tests/test_backend_launch_binding.py`, `tests/test_hosts.py`, `tests/test_native_models.py`, `tests/test_platform_efficiency.py`)

**Interfaces:**
- Produces: `tests/host_isolation.isolate_hosts(testcase) -> str` (the fake-host directory) (fake `codex`/`claude` on PATH, real-host guard, undone by the test's cleanups). Every later test that reaches a backend calls it in `setUp`.

- [x] **Steps 1–2 (done by the controller):** `fix/ci-test-host-isolation` was reviewed and merged as `980f52f`. It edits `tests/test_hosts.py` instead of the three pinned report-phase modules, which `test_review_phase_boundary_v5` pins byte for byte; `host_isolation` isolates those classes when `test_hosts` is imported.
- [ ] **Step 2b: Make the real-host guard suite-wide.** Today the guard is live only while a test has called `isolate_hosts`. Install it in every suite process (the `scripts/run_platform_tests.py` workers and its serial fallback), so any spawn of a `codex` or `claude` that does not resolve under a test-created temporary directory fails that test. Add `tests/test_host_isolation_guard.py`: `test_guard_fails_a_real_host_spawn_outside_isolation` (a stub named `codex` in a directory on PATH that is not a fake-host directory → the test fails with the guard message) and `test_guard_allows_fake_hosts_from_isolate_hosts`. If an existing test legitimately spawns its own fixture host, allow its temporary directory; never weaken that test.
- [ ] **Step 3:** Run the full suite under the hostless PATH: `python3 -B scripts/run_platform_tests.py --output <scratch>/t1.json`. Expected: the 16 POSIX failures that CI showed on ubuntu-latest and macos-latest at `184bbe0` (`test_codex_report_phase_corrections`, `test_codex_report_phases`, `test_codex_selected_id_correction`, `test_platform_efficiency`, `test_platform_efficiency_regressions`, `test_backend_launch_binding.WindowsSearchTests`, `ProjectSuppliedHostTests.test_windows_node_inside_the_project_is_refused`, `PinnedArgvGuardTests.test_no_implicit_which_lookup_remains`) now pass, and nothing else fails.
- [ ] **Step 4:** Run the suite from a depth-1 clone: `git clone --depth 1 file://$PWD <scratch>/shallow && cd <scratch>/shallow && python3 -B scripts/run_platform_tests.py --output <scratch>/t1-shallow.json`. Expected: same result.
- [ ] **Step 5:** The merge commit is the commit. Its body records both suite results.

### Task 2: Windows: native runner fixtures and PATHEXT bare commands (AUT-12)

Root cause (CI logs for `184bbe0`, windows-latest 3.11 and 3.x; the controller supplies them): the tests write POSIX `#!` scripts as gate and verify runners. Windows cannot execute them (`[WinError 193] %1 is not a valid Win32 application`, errno 8), and a bare `devflow-check` without an extension does not resolve (`GATE_RUNNER_UNRESOLVED`).

**Files:**
- Create: `tests/platform_runners.py`
- Modify: `tests/test_gate_runner_identity.py`, `tests/test_verify_argv_hardening.py`, `tests/test_subprocess_env_hardening.py` (runner fixtures only, never assertions)

**Interfaces:**
- Produces: `platform_runners.make_runner(directory: Path, name: str, *, exit_code: int = 0, stdout: str = '') -> Path`. It returns a POSIX `#!` script on POSIX. On Windows it returns `name + '.exe'`, a native PE launcher that prints `stdout` and exits with `exit_code`. A copy of the venv launcher created by `python -m venv --without-pip` next to a `<name>.py` body is one way to build it. `platform_runners.bare(name) -> str` returns the name a bare command test passes (`name` on both; Windows resolves it through PATHEXT).

- [ ] **Step 1: Write the failing test** `tests/test_platform_runners.py::test_runner_is_native_on_windows`: on `nt`, `make_runner(d, 'check')` ends with `.exe` and its first two bytes are `b'MZ'`; on POSIX it starts with `b'#!'`. Write it as a method of `PlatformRunnerTests` in that module.
- [ ] **Step 2:** Run it. Expected: FAIL (`platform_runners` missing). After step 3 on macOS, the POSIX branch passes and the `nt` branch is not exercised. That is the reason Task 26 exists. Record this in the commit body.
- [ ] **Step 3:** Implement `make_runner`, then switch these tests' runner writes to it: `test_gate_runner_identity` (`test_path_change_resolving_other_binary_is_refused`, `test_unchanged_runner_passes_and_proof_records_identity`, `test_legacy_config_without_runner_behaves_as_before`, `test_committed_null_runner_configuration_still_runs`, `test_verify_gate_records_the_runner_it_executes`, `test_harden_gate_looks_the_runner_up_once`, `test_symlink_retargeted_after_hashing_is_refused`, `test_symlinked_runner_is_launched_by_its_argv0_path`), `test_verify_argv_hardening` (`test_harden_configure_records_which_and_sha`, `test_red_green_runner_mismatch_refused`, `test_runner_swapped_during_the_source_checks_is_refused`, `test_symlink_retargeted_after_hashing_is_refused`, `test_symlinked_runner_is_launched_by_its_argv0_path`, `test_uncertain_launcher_forms_fail_closed`) and `test_subprocess_env_hardening` (`RunnerEnvTests.test_bare_command_executes_the_path_binary_that_was_checked`, `RunnerEnvTests.test_relative_command_resolved_against_repo`, `VenvCommandTests.test_in_repository_relative_link_is_launched_by_its_own_path`). This task changes no runtime code. The `.EXE` spelling fix in `resolve_command` belongs to Task 3.
- [ ] **Step 4:** Run `test_platform_runners test_gate_runner_identity test_verify_argv_hardening test_subprocess_env_hardening` under the hostless PATH. Expected: all pass on macOS.
- [ ] **Step 5:** Commit `test(windows): native runner fixtures for gate and verify runner tests (AUT-12)`.

### Task 3: Windows: venv `Scripts` spelling and link rules (AUT-12)

Root cause: on Windows, `resolve_command` returns `python.EXE` where the test expects `python.exe` (`test_venv_interpreter_gate_keeps_its_prefix_for_every_command_form`). It also accepts linked or out-of-repository `pyvenv.cfg` markers that POSIX refuses (`test_linked_pyvenv_cfg_outside_the_repository_is_refused`, `test_repository_root_link_cannot_use_a_marker_above_the_repository` return a path instead of `None`; `test_outside_link_without_pyvenv_cfg_is_unavailable` gives `GATE_FAILED` instead of `COMMAND_UNAVAILABLE`), and it misses a relative PATH entry (`RunnerInputTests.test_relative_path_entry_resolves_against_the_repository` returns `None`).

**Files:**
- Modify: `skills/workflow/scripts/workflow_lib/subprocess_env.py:73-129` (`resolve_command`: the `.EXE` spelling of a bare name, the venv exception and the relative-entry search)
- Modify: `tests/test_subprocess_env_hardening.py` (fixtures create `Scripts\python.exe` on `nt`, via `make_runner` or a real `venv`)
- Docs: `docs/windows-validation.md` (the Windows venv rule)

- [ ] **Step 1: Write the failing tests** in `tests/test_subprocess_env_hardening.py`. Simulate Windows the way existing tests do: `patch.object(<module>.os, 'name', 'nt')` (`tests/test_platform_lock.py:61`, `tests/test_process_transport.py:47`), plus a lower-case PATHEXT under `patch.dict(os.environ, {'PATHEXT': '.com;.exe'})` (`tests/test_backend_launch_binding.py:487-489`, needed because the host file system may be case-sensitive). `resolve_command` (subprocess_env.py:73) has no platform parameter and none is added. The bare-name branch uses `shutil.which` (line 123), which decides Windows behaviour from `sys.platform`, not `os.name`. So the fix routes the `nt` bare-name search through `find_executable` (line 155), which honours `os.name` and PATHEXT. Tests:
  `VenvCommandTests.test_windows_scripts_spelling_is_the_on_disk_name`: with simulated `nt`, a bare `python` on a PATH holding `Scripts/python.exe` returns argv[0] with the on-disk spelling `python.exe` exactly, not the PATHEXT spelling;
  `VenvCommandTests.test_bare_name_resolves_through_pathext`: with simulated `nt`, `resolve_command(['check'], repo, {'PATH': str(d)})[0] == str(d / 'check.exe')` for an on-disk `check.exe`.
- [ ] **Step 2:** Run it. Expected: FAIL (`.EXE` returned).
- [ ] **Step 3:** In `resolve_command`, keep the directory entry's own name (the `.EXE` spelling fix moved here from Task 2). Apply the same link and marker checks on `nt` as on POSIX: a `Scripts` directory reached through a link or junction leaving the repository is refused, and `pyvenv.cfg` must itself resolve inside the repository. Make the five failing Windows fixtures create Windows venv layouts.
- [ ] **Step 4:** Run `test_subprocess_env_hardening test_gate_runner_identity test_verify_argv_hardening`. Expected: all pass.
- [ ] **Step 5:** Commit `fix(windows): venv interpreter spelling and link rules match POSIX (AUT-12)`.

### Task 4: Windows: drive-qualified absolute paths in worker fixtures (AUT-12)

Root cause: fixtures use `/p`, `/fixture/codex` and POSIX `#!` hosts. On Windows these are not absolute, so `minimal_env` drops PATH `'/p'` (`test_worker_environment_shares_the_definition`), `_cli_version` raises `needs an absolute, resolved argv[0]` (`test_probes_use_the_worker_environment`, `test_claude_workers_and_probes_receive_user`, `test_codex_version_probe_uses_the_codex_environment`), and `launch_identity` refuses the `#!` host (`test_receipt_records_backend_identity`: `claude needs a native executable or recognized npm launcher`).

**Files:**
- Modify: `tests/test_subprocess_env_hardening.py` (`MinimalEnvTests`), `tests/test_worker_isolation_hardening.py` (the four tests above; hosts built with `make_runner` or the npm `.cmd` shim fixture that `tests/test_backend_launch_binding.py` already uses)

- [ ] **Step 1:** Add `tests/platform_runners.abs_path(posix: str) -> str`: `posix` on POSIX, `os.path.join(os.environ['SystemDrive'] + os.sep, *posix.strip('/').split('/'))` on `nt`. Write `tests/test_platform_runners.py::PlatformRunnerTests.test_abs_path_is_absolute`, which asserts `os.path.isabs(abs_path('/p'))` on every platform.
- [ ] **Step 2:** Run it. Expected: FAIL (AttributeError: `abs_path` missing).
- [ ] **Step 3:** Implement `abs_path`. Replace the literal paths in the four tests and build the hosts as native or npm-shim forms on `nt`. The assertions keep comparing exactly; only the fixture values change.
- [ ] **Step 4:** Run `test_platform_runners test_subprocess_env_hardening test_worker_isolation_hardening test_backend_launch_binding`. Expected: all pass.
- [ ] **Step 5:** Commit `test(windows): drive-qualified worker and probe fixtures (AUT-12)`.

### Task 5: Windows: Claude permission rule path spelling (AUT-12)

Root cause: `native_models._path_rule` (`native_models.py:259-260`) emits `Read(//C:/Users/...)`. `test_claude_argv_restricted` and `test_read_scope_covers_required_review_input_only` expect the raw Windows spelling. One of the two is wrong for Claude Code on Windows.

**Files:**
- Modify: `skills/workflow/scripts/workflow_lib/native_models.py:259-260`
- Modify: `tests/test_worker_isolation_hardening.py` (expected rules built with the documented Windows form)
- Docs: `docs/hosts.md` (Windows permission rule form)

- [ ] **Step 1:** Confirm the path form that Claude Code's permission rules use on Windows for the CI-pinned `@anthropic-ai/claude-code@2.1.332`, from its published permissions documentation. The expected form is `//c/Users/...`: drive letter lower-case, no colon, forward slashes. Record the source in `docs/hosts.md`. If the documentation says otherwise, use the documented form and say so in the commit body.
- [ ] **Step 2: Write the failing test** `tests/test_worker_isolation_hardening.py::WorkerIsolationTests.test_windows_rule_uses_claude_posix_form`: `native_models._path_rule('Read', 'C:\\Users\\x\\proj')` (with `os.path.realpath` patched to identity and `os.name` simulated as `nt`) equals `'Read(//c/Users/x/proj/**)'`.
- [ ] **Step 3:** Run it. Expected: FAIL.
- [ ] **Step 4:** Implement `_path_rule(tool: str, path: str) -> str` with the documented form on `nt`. Leave POSIX unchanged. Make the two existing tests compute their expected rule through `_path_rule`'s documented form on `nt`. On POSIX they still compare the same literal strings.
- [ ] **Step 5:** Run `test_worker_isolation_hardening test_native_models`. Expected: all pass.
- [ ] **Step 6:** Commit `fix(windows): Claude permission rules use the host's Windows path form (AUT-12)`.

### Task 6: Windows: argv binding path separators (AUT-12)

Root cause: `evidence.bind_argv_inputs` (`evidence.py:150-173`) normalises with `os.path.normpath`, which on Windows turns `tests/a.py` into `tests\a.py`. The search for the name inside a runner configuration then misses forward-slash text (`test_dot_slash_mention_binds_in_runner_config` and `test_runner_config_binding_requires_path_boundary` raise `VERIFY_ARGV_UNBOUND`).

**Files:**
- Modify: `skills/workflow/scripts/workflow_lib/evidence.py:150-173`
- Test: `tests/test_verify_argv_hardening.py`

- [ ] **Step 1: Write the failing test** `VerifyArgvTests.test_binding_is_separator_independent`: with `evidence.os.path` patched to `ntpath`, `bind_argv_inputs(['runner', 'dot.cfg'], ['tests/a.py', 'dot.cfg'], {'dot.cfg': b'./tests/a.py\n'})` returns `None`, and the same with content `b'tests\\a.py'`. `bind_argv_inputs(['runner','dot.cfg'], ['tests/a.py','dot.cfg'], {'dot.cfg': b'xtests/a.py'})` still raises `VERIFY_ARGV_UNBOUND`.
- [ ] **Step 2:** Run it. Expected: FAIL.
- [ ] **Step 3:** Normalise repository-relative names and tokens with `posixpath.normpath(value.replace('\\', '/'))`. Match the mention in either separator form while keeping the existing boundary rule.
- [ ] **Step 4:** Run `test_verify_argv_hardening test_evidence test_verification_flow`. Expected: all pass.
- [ ] **Step 5:** Commit `fix(windows): argv input binding ignores path separator style (AUT-12)`.

### Task 7: Windows: handles released before cleanup (AUT-12)

Root cause: `[WinError 32] ... session.db` at `TemporaryDirectory` cleanup in `test_review_liveness_8b_correction.AppendCorrectionTests` (`test_direct_standalone_append_refuses_unavailable_phase_evidence`, `test_stale_session_version_precedes_unavailable_phase_evidence`). The production openers already close: `review_sessions._connection` (review_sessions.py:28) and `sqlite_store._connection` both close in `finally`. The open handle is the fixture's own `with sqlite3.connect(path) as conn:` (`tests/test_review_liveness_8b_correction.py:58`), because the sqlite3 context manager commits but never closes. `test_backend_launch_binding.PinnedArgvGuardTests.test_no_implicit_which_lookup_remains` (as merged in Task 1) restores its working directory with `addCleanup`. That cleanup runs after the temporary directory exits.

**Files:**
- Modify: `tests/test_review_liveness_8b_correction.py:58` (fixture only: `with contextlib.closing(sqlite3.connect(path)) as conn, conn:`)
- Modify: `tests/test_backend_launch_binding.py` (restore the cwd before the temporary directory exits)
- Modify production code only where the Windows logs show a production handle (see step 1)

- [ ] **Step 1:** Re-check every Task 7 failure (session.db, cwd and temporary-directory cleanup) against the Windows CI logs for `184bbe0`. Record which handle each traceback names. If a traceback names a production opener, stop and report it to the controller as a separate root cause with a failing test. Otherwise this task is fixture-only.
- [ ] **Step 2: Write the failing test** `tests/test_review_liveness_8b_correction.py::AppendCorrectionTests.test_fixture_closes_its_seeding_connection`: wrap `sqlite3.connect` with a spy that records each returned connection. After `self.session()`, every recorded connection is closed: `conn.execute('SELECT 1')` raises `sqlite3.ProgrammingError`.
- [ ] **Step 3:** Run it. Expected: FAIL (the seeding connection is still open).
- [ ] **Step 4:** Wrap the fixture connection in `contextlib.closing`. In `test_no_implicit_which_lookup_remains`, restore the cwd with `os.chdir(cwd)` inside the `with` block. List both fixture changes in the commit body (Global Constraints).
- [ ] **Step 5:** Run `test_review_liveness_8b_correction test_backend_launch_binding test_sqlite_store test_review_session_enforcement`. Expected: all pass.
- [ ] **Step 6:** Commit `test(windows): close fixture connections and restore cwd before cleanup (AUT-12)`.

### Task 8: Windows: LF checkout for hashed test files (AUT-12)

Root cause: `test_review_phase_boundary_v5.NarrowBoundaryTests.test_current_pin_claims_have_real_inputs` hashes pinned `tests/*.py` files. A Windows checkout converts them to CRLF.

**Files:**
- Modify: `.gitattributes` (add `tests/*.py text eol=lf`)

- [ ] **Step 1: Write the failing test** `tests/test_package.py::CrossPlatformPackageIdentityTests.test_hashed_test_sources_are_lf_on_checkout`: `git check-attr eol -- tests/test_codex_report_phases.py` reports `eol: lf`.
- [ ] **Step 2:** Run it. Expected: FAIL (`unspecified`).
- [ ] **Step 3:** Add the attribute line with a comment that names the pin manifest `docs/plans/devflow-review-phase-evidence-liveness-targets.json`.
- [ ] **Step 4:** Run `test_package test_review_phase_boundary_v5`. Expected: all pass.
- [ ] **Step 5:** Commit `fix(windows): keep hashed test sources LF on checkout (AUT-12)`.

### Task 9: Windows: review orchestration elapsed budget (AUT-12)

Root cause: review-driver scenarios stop with `Orchestration elapsed limit reached before effect.` (`TIME_LIMIT`, review_orchestration.py:139: `now_ms-state['started_ms']>=policy['max_elapsed_ms']`). After that, `ORCHESTRATION_BLOCKED` ("Exact executable predecessor required") and short review counts (`3 != 4`, `KeyError: 'test'`) follow in `test_declared_effort_reviewers` (`test_claude_only_project_completes_item_review_v1`, `test_declared_below_high_refused_for_code_and_test`, `test_declared_class_shown_in_summary_brief_and_stats`, `test_declared_receipt_not_replayable_as_observed`, `test_evidence_class_labels_agree_in_summary_and_trace`, `test_claimed_observation_on_declared_route_is_interrupted`, `test_many_declared_reviews_keep_hook_control_bounded`), `test_review_driver` (`test_failed_green_reenters_bounded_repair_without_reviewing_bad_candidate`, `test_workflow_format2_real_repair_preserves_final_gates`), `test_review_final_regressions.test_actual_gate_only_repair_keeps_original_proof_and_independent_review` and `test_adversarial_integration` (the failing tests named in the CI log; the module has five). The elapsed budget is the fixtures' effect policy `max_elapsed_ms` (`120000` at `tests/test_review_driver.py:107,127,285,311`), and slower Windows runners exhaust it. The 4th argument of `review_driver.run_orchestration(location, request, operation_id, max_actions)` (review_driver.py:334) is an action count from 1 to 100, not a time budget. It stays exactly as written.

**Files:**
- Modify: the `max_elapsed_ms` fixture values in the modules above. Change a value only where no assertion depends on it; an assertion about the limit itself keeps its literal.
- Modify if the probe shows per-step waste: `skills/workflow/scripts/workflow_lib/review_orchestration.py`

- [ ] **Step 1:** From the CI logs, list each failing test's steps and the elapsed time of its first `blocked` step. Record the table in the commit body. If any failure is not preceded by `TIME_LIMIT`, stop and report that test to the controller as a separate root cause.
- [ ] **Step 2: Write the failing test** `tests/test_review_driver.py::ReviewDriverTests.test_fixture_elapsed_budget_is_shared`: a scan of the listed modules for a `'max_elapsed_ms'` key with a literal integer value finds none, except the assertion-bearing literals listed in the test by file and line. Every other value comes from `tests/platform_runners.ORCHESTRATION_ELAPSED_MS`.
- [ ] **Step 3:** Run it. Expected: FAIL (literals present).
- [ ] **Step 4:** Add `ORCHESTRATION_ELAPSED_MS = 120000 if os.name != 'nt' else <value derived from step 1's table>` and use it for those fixture values. POSIX values are unchanged. No `run_orchestration(..., max_actions)` argument changes.
- [ ] **Step 5:** Run `test_review_driver test_declared_effort_reviewers test_review_final_regressions test_adversarial_integration`. Expected: all pass.
- [ ] **Step 6:** Commit `test(windows): platform elapsed budget for review-driver fixtures (AUT-12)`.

### Task 10: Limits registry, project settings and run-scoped overrides (AUT-1)

**Files:**
- Create: `skills/workflow/scripts/workflow_lib/limits.py`, `skills/workflow/scripts/workflow_lib/human_approvals.py`
- Modify: `skills/workflow/scripts/workflow_lib/runs.py:176-185` (`_summary` adds `limits`), `skills/workflow/scripts/workflow_lib/store.py` (reducers for `run.approval.recorded` and `run.limit.overridden`), `skills/workflow/scripts/workflow_lib/storage_scopes.py:36` (register both kinds), `skills/workflow/scripts/run.py` (subcommands `run approve` and `run set-limit`; dispatch near `run.py:758`)
- Test: `tests/test_limits.py`
- Docs: `docs/setup-and-usage.md` (project settings), `docs/reference/workflow-invariants.md`, `docs/examples/devflow-settings.json`

**Interfaces:**
- Produces in `limits.py`:
  - `Limit(name: str, default: int, hard_max: int, unit: str, setting: str)`, a frozen dataclass.
  - `LIMITS: dict[str, Limit]` with exactly these entries (name: default / hard bound):
    `context.brief_max_bytes`: 65,536 / 1,048,576 (worker transport bound in `lifecycle_hooks._dispatch_worker`);
    `hook.wire_max_bytes`: 8,192 / 8,192 (the host injection contract is not raised without a documented host cap);
    `hook.wire_reserve_bytes`: 768 / 4,096;
    `claude_adapter.io_max_bytes`: 65,536 / 1,048,576;
    `claude_adapter.helper_timeout_seconds`: 8 / 9 (must stay below the `hooks.json` timeout of 10);
    `hook.worker_deadline_seconds`: 5 / 7 (must stay below the helper timeout, which stays below the `hooks.json` timeout of 10);
    `repository.read_max_bytes`: 1,048,576 / 33,554,432;
    `ingest.file_max_bytes`: 1,048,576 / 33,554,432;
    `review.record_max_bytes`: 262,144 / 16,777,216;
    `context.artifact_max_bytes`: 33,554,432 / 268,435,456 (journal record cap);
    `review.specialist_prompt_max_bytes`: 20,000 / 262,144;
    `review.reviewer_prompt_max_bytes`: 262,144 / 524,288 (model input bound);
    `review.invoke_timeout_seconds`: 300 / 3,600;
    `build.verify_timeout_seconds`: 900 / 3,600;
    `gate.timeout_seconds`: 900 / 1,200;
    `sqlite.busy_timeout_ms`: 1,000 / 60,000.
    `setting` is the dotted name itself.
  - `load_project_settings(repo: Path) -> dict` reads the committed blob `HEAD:docs/devflow-settings.json`, schema `{"schema_version": 1, "limits": {name: int}, "review": {"require_different_model": bool}}`. A missing file returns `{}`. A malformed file raises `SETTINGS_INVALID` with `{'path', 'field'}`. A working-tree copy that differs from HEAD is ignored, and the result carries `uncommitted: True`.
  - `effective_limit(name: str, *, settings: dict | None = None, run: dict | None = None) -> dict` returns `{'name', 'value', 'source': 'default'|'project'|'run-override', 'setting'}`.
  - `effective_limits(settings, run) -> dict[str, dict]`.
  - `limit_error(code: str, name: str, measured: int, effective: dict, message: str) -> WorkflowError` with details `{'limit', 'measured', 'effective', 'source', 'setting'}`.
  - `validate_limit_value(name: str, value: int) -> int` raises `LIMIT_ABOVE_HARD_BOUND` with `{'limit', 'value', 'hard_max'}`.
  - `settings_for(data: dict) -> dict`: settings from the spec-pair repository (`data['spec_pair']['repo_id']`), else `{}`.
- Produces in `human_approvals.py`:
  - `record_human_approval(run: dict, record: dict) -> dict`, where record is `{'kind': 'limit-override'|'amend-item', 'subject': dict, 'actor_id': str, 'provenance': dict}`. It checks user authority with `finding_closure.validate_user_authority` as `review_authorizations._human` does, and stores the record at `run['human_approvals'][digest({'kind','subject'})]`.
  - `require_human_approval(run: dict, kind: str, subject: dict) -> dict` raises `HUMAN_APPROVAL_REQUIRED` with `{'approval_kind', 'subject_hash'}`.
- CLI: `run approve --root --run-id --input <approval.json> --operation-id`; `run set-limit --root --run-id --limit NAME --value N --operation-id`. A value above the project value needs an approval of kind `limit-override` with subject `{'run_id', 'limit', 'value'}`. `run set-limit` checks the hard bound, the project value and the approval at the command entry point, and records the accepted value in the `run.limit.overridden` payload. The reducer only stores it (Global Constraints).

- [ ] **Step 1: Write the failing tests** in `tests/test_limits.py`:
  `test_registry_lists_every_spec_limit` (the 16 names and the default/hard pairs above, exactly);
  `test_hook_timeouts_stay_nested` (`LIMITS['hook.worker_deadline_seconds'].hard_max < LIMITS['claude_adapter.helper_timeout_seconds'].hard_max < ` the `timeout` of every hook in `adapters/claude-code/hooks.json`, read from the file);
  `test_missing_settings_use_defaults` (`effective_limit('context.brief_max_bytes')['source'] == 'default'`, value 65536);
  `test_committed_setting_applies` (a git repo with a committed settings file setting 131072 gives source `project`, value 131072);
  `test_uncommitted_settings_are_ignored_and_reported`;
  `test_malformed_settings_refuse_naming_field` (`SETTINGS_INVALID`, `field == 'limits.context.brief_max_bytes'` for a string value);
  `test_value_above_hard_bound_refused_everywhere` (settings file and `run set-limit` both refuse `LIMIT_ABOVE_HARD_BOUND` for `hook.wire_max_bytes` 8193);
  `test_run_override_above_project_needs_human_approval` (`run set-limit` gives `HUMAN_APPROVAL_REQUIRED` without an approval, and after `run approve` succeeds with source `run-override`);
  `test_run_status_shows_effective_limits` (`run status` output `limits['gate.timeout_seconds'] == {'value': 900, 'source': 'default', 'setting': 'gate.timeout_seconds', ...}`);
  `test_limit_error_carries_all_fields`;
  `test_earlier_journal_replays_unchanged` (a journal without the new kinds gives an identical state).
- [ ] **Step 2:** Run `test_limits`. Expected: FAIL (`limits` missing).
- [ ] **Step 3:** Implement both modules, the two reducers, the scope registration, the CLI and `_summary` `limits`. Read the committed blob with `git cat-file blob HEAD:<path>` under `minimal_env()`.
- [ ] **Step 4:** Run `test_limits test_runs test_gates test_storage_compatibility test_mutation_replay_hardening`. Expected: all pass.
- [ ] **Step 5:** Commit `feat(limits): one limits registry read from committed project settings (AUT-1)`.

### Task 11: One brief budget on every brief path; hook and adapter limits from the registry (AUT-1)

**Files:**
- Modify: `skills/workflow/scripts/workflow_lib/context_budget.py:10` (`DEFAULT_HOST_CONTEXT_MAX_BYTES` becomes `LIMITS['context.brief_max_bytes'].default`), `lifecycle_hooks.py:44-62,146,186-208` (wire bound, 768 reserve, deadline, `context_max_bytes` default), `context_preparation.py:127-128`, `task_views.py:130-131,242-243`, `host_hook.py:104-114` (8192 literals and brief budget from `effective_limit`), `commands/host.py:63`, `run.py:244-262` (`--max-bytes` default `None`, resolved through `effective_limit`), `adapters/claude-code/hook.py:14,22-25,37-38,74-76` (`LIMIT`, the stdin read, `timeout=8`, 8192)
- Test: `tests/test_limits_brief_paths.py`
- Docs: `docs/context-efficiency.md`, `docs/reference/host-lifecycle.md`, `skills/workflow/GUIDE.md` (brief budget setting)

**Interfaces:**
- Consumes: Task 10 `effective_limit`, `settings_for`, `load_project_settings`, `limit_error`.
- Produces: every brief entry point takes `max_bytes: int | None = None`, where `None` means the effective `context.brief_max_bytes`. `CONTEXT_BUDGET_EXCEEDED` and `HOOK_OUTPUT_OVERFLOW` details gain the `limit_error` fields.

- [ ] **Step 1: Probe.** In a scratch worktree, change only the default to 65,536 on the prepare-context paths. Run `test_task_views test_context_preparation test_large_context_preparation test_context_budget_diagnostics test_optional_context_budget test_hook_authority_revision6 test_hook_full_budget_c4`. Report every pre-existing test that fails (for example `test_context_budget_diagnostics.test_large_required_rule_remains_blocking`, whose 60,000-byte rule passed the old 20,000 default). Controller ruling: the single default is 65,536. A pre-existing test whose fixture only exceeded the old 20,000 default (for example the 60,000-byte rule in `test_context_budget_diagnostics.test_large_required_rule_remains_blocking`) gets its fixture raised to 70,000 so it still exceeds the default; keep every assertion. Report any other failing pre-existing test before changing it.
- [ ] **Step 2: Write the failing tests** in `tests/test_limits_brief_paths.py`:
  `test_one_default_on_every_brief_path` (signature defaults of `prepared_context`, `_prepare_context`, `build_task_view`, `prepare_task_view`, `host_brief` and the `run brief/next/retry/reverify` and `host brief` parsers all resolve to `effective_limit('context.brief_max_bytes')['value']`);
  `test_43kb_project_passes_prepare_context_after_raising_setting` and `test_80kb_project_passes_host_hook_after_raising_setting` (a fixture project whose brief is 43,000 and 80,000 bytes refuses `CONTEXT_BUDGET_EXCEEDED` with `setting == 'context.brief_max_bytes'` and `source == 'default'`, then passes after a committed settings change to 131,072, with no source edit);
  `test_hook_overflow_names_limit` (`HOOK_OUTPUT_OVERFLOW` details include `limit == 'hook.wire_max_bytes'`, `measured`, `effective == 8192`);
  `test_adapter_reads_io_cap_and_timeout_from_registry`;
  `test_adapter_refuses_input_over_effective_cap_with_limit_fields` (with a committed `claude_adapter.io_max_bytes` of 32,768, a 40,000-byte payload is refused, and the diagnostic carries `limit == 'claude_adapter.io_max_bytes'`, `measured == 40000`, `effective == 32768`, `source == 'project'` and `setting`).
- [ ] **Step 3:** Run them. Expected: FAIL.
- [ ] **Step 4:** Replace the literals with registry reads. The per-unit untrusted-envelope overhead counts against `context.brief_max_bytes` as today; leave its accounting in `task_views` unchanged. The adapter reads stdin up to `LIMITS['claude_adapter.io_max_bytes'].hard_max + 1` bytes, parses `cwd`, loads the project settings from `discover_project(Path(payload['cwd']))`, then enforces the effective cap. A payload over the effective cap is refused with the full limit fields.
- [ ] **Step 5:** Run `test_limits_brief_paths test_limits test_prompt_hook_composition test_claude_hooks test_hook_control_collections test_context_preparation test_task_views test_context_budget_diagnostics test_host_integration`. Expected: all pass.
- [ ] **Step 6:** Commit `feat(limits): one brief budget for context and host briefs (AUT-1)`.

### Task 12: Remaining limit sites and the literal scan (AUT-1)

**Files:**
- Modify: `bounded_io.py:8` (`DEFAULT_READ_LIMIT` from the registry; `read_capped(path, limit=None)`), `repo_specs.py:79-87`, `document_units.py:164-168`, `governing_docs.py:111-113`, `ingestion.py:14,60-61`, `review_policy.py:27`, `context_artifacts.py:14`, `session_models.py:186`, `native_runtime.py:155-157,328-329`, `native_models.py:536,577`, `commands/build.py:49,62,71,81`, `hardening.py:54`, `journal_domains.py:671-672`, `sqlite_store.py:191`
- Test: `tests/test_limits_sites.py`
- Docs: `skills/build-work/REFERENCE.md` (verify timeout), `skills/ingest/REFERENCE.md`, `docs/reference/control-storage.md`

**Interfaces:**
- Consumes: Task 10 registry and `limit_error`.
- Produces: `SPEC_PAIR_OVER_LIMIT`, `CONTEXT_SOURCE_OVER_LIMIT`, `INGEST_FILE_TOO_LARGE`, `INVALID_GOVERNING_DOCS` (read limit), `REVIEW_RECORD_LIMIT`, `NATIVE_CONTEXT_OVERFLOW`, `NATIVE_TIMEOUT_INVALID`, `INVALID_GATE_TIMEOUT`, the specialist prompt refusal (session_models.py:186), the context artifact cap refusal (context_artifacts.py:14), the build verify timeout refusal (commands/build.py:49) and the adapter IO cap refusal carry the `limit_error` fields.
- Reducers: the `journal_domains.py:671-672` gate timeout check sits in the `domain.harden.configure` reducer. It moves to the `harden configure` command entry point, which checks the effective `gate.timeout_seconds` and records the accepted value in the request. The reducer keeps only the fixed 1 to 1,200 shape check that replays old events unchanged. The same applies to any other check this task finds in a reducer.

- [ ] **Step 1: Write the failing tests** in `tests/test_limits_sites.py`:
  `test_no_module_hard_codes_a_registered_limit`: for each (module, literal) pair from the spec's AUT-1 sources (`20000`, `65536`, `8192`, `768`, `timeout=8`, `1_048_576`, `262144`, `256 * 1024`, `32 * 1024 * 1024`, `300`, `900`, `1200`, `busy_timeout=1000`), the literal does not appear in that module's AST as a limit. The allow-list holds only chunk sizes passed to `.read(`, `os.read(`, `os.write(` and slice bounds, each listed by file and line;
  one refusal test per code above, asserting the five fields, including `test_specialist_prompt_cap_refusal_names_limit`, `test_native_timeout_invalid_names_limit`, `test_context_artifact_cap_refusal_names_limit`, `test_build_verify_timeout_refusal_names_limit` and `test_adapter_io_cap_refusal_names_limit` (for example `read_spec_pair` on a 1,048,577-byte JSON gives `SPEC_PAIR_OVER_LIMIT`, `limit == 'repository.read_max_bytes'`, `measured == 1048577`, `effective == 1048576`, `source == 'default'`);
  `test_gate_timeout_hard_bound_unchanged` (`timeout_seconds` 1201 still gives `INVALID_GATE_TIMEOUT`);
  `test_gate_timeout_replay_ignores_current_settings` (a configure event recorded under one committed `gate.timeout_seconds` replays to the same state after the setting changes at HEAD).
- [ ] **Step 2:** Run them. Expected: FAIL.
- [ ] **Step 3:** Replace each literal with a registry read. Each site gets its project settings from the repository it already holds, or from `settings_for(data)`. Do not change chunk sizes.
- [ ] **Step 4:** Run `test_limits_sites test_limits test_bounded_reads_hardening test_repo_specs test_ingestion test_governing_docs test_document_units test_context_artifacts test_native_models test_gate_timeouts test_sqlite_store`. Expected: all pass.
- [ ] **Step 5:** Commit `feat(limits): every size, time and count limit from the registry (AUT-1)`.

### Task 13: Recovery core: blocker IDs and an exact next command (AUT-9)

**Files:**
- Create: `skills/workflow/scripts/workflow_lib/recovery.py`
- Modify: `action_policy.py:41-63` (`evaluate_action` recovery per blocker; `blocked_action_details`), `run.py:345-347,851-857` (error JSON gains `blocker_ids` and `recovery`), `host_hook.py` (every `block` decision carries both), `adapters/claude-code/hook.py:38-47` (print the recovery)
- Test: `tests/test_refusal_recovery.py`
- Docs: `docs/reference/python-enforcement.md` (recovery field), `adapters/claude-code/GUIDE.md`

**Interfaces:**
- Produces in `recovery.py`:
  - A recovery entry is `{'kind': 'command', 'cli': 'devflow', 'argv': list[str], 'inputs': dict}`, `{'kind': 'human-decision', 'decision': str, 'argv': list[str]}` or `{'kind': 'settings-change', 'file': 'docs/devflow-settings.json', 'key': str, 'value': int | bool, 'then': list[str]}`, where `then` is the devflow command to re-run after the settings commit. `CONTEXT_BUDGET_EXCEEDED` gives a `settings-change` entry for `limits.context.brief_max_bytes`, whose `then` re-runs the refused command. `inputs` names each argument the agent must write (for example `{'--input': {'schema': 'implementation-contract', 'item_id': 'W1'}}`). `decision` is one of `specification-approval`, `reviewer-authorization`, `external-finding-decision`, `waiver-provenance`, `waiver-independence`, `waiver-severity`, `protected-change-approval`, `limit-override-approval`, `amend-item-approval`, `delivery-approval`.
  - `RECOVERY: dict[str, Callable[[dict, dict], list[dict]]]`: code to builder of (details, context).
  - `recovery_for(code: str, details: dict, context: dict) -> list[dict]`, where context is `{'root', 'run_id', 'item_id', 'binding_id', 'revision', 'project_dir'}` taken from the parsed command or the binding.
  - `attach(code: str, details: dict, context: dict) -> dict` returns details with `blocker_ids` (a nonempty list) and `recovery` (a nonempty list).
  - `render(entries: list[dict]) -> str`, one line per entry, used by the adapter.
  - `GENERIC_TEXT = 'Supply current required evidence or resolve the reported policy/action error.'`, which is banned.
- `evaluate_action` builds `recovery` from each blocker ID: `contract:IMPLEMENTATION_CONTRACT_MISSING_OR_STALE` gives `review contract --root R --run-id X --input <contract.json> --operation-id contract:<item>:<n>`, a clarification ID gives `enforcement answer`, and `effect:<id>` gives `enforcement effect-transition` (or `enforcement reconcile-tool` for a `tool:` effect).

- [ ] **Step 1: Write the failing tests** in `tests/test_refusal_recovery.py`:
  `test_run_next_missing_contract_names_review_contract_command` (from the `tests/test_action_blocker_diagnostics.py::test_run_next_names_missing_contract` fixture: `'contract:IMPLEMENTATION_CONTRACT_MISSING_OR_STALE' in decision['blocker_ids']`, and `decision['recovery'][0]['argv'][:2] == ['review', 'contract']` with `--root` and `--run-id` equal to the fixture values);
  `test_generic_recovery_text_is_gone` (`GENERIC_TEXT` appears in no module under `skills/workflow/scripts`);
  `test_cli_error_json_carries_blockers_and_recovery`;
  `test_host_block_decision_carries_recovery`;
  `test_adapter_prints_recovery_for_block_and_advisory` (adapter stderr contains `render(recovery)` for a block decision);
  `test_context_budget_recovery_is_a_settings_change` (`recovery_for('CONTEXT_BUDGET_EXCEEDED', ...)[0]` has `kind == 'settings-change'`, `key == 'limits.context.brief_max_bytes'` and a `then` argv).
  Keep `test_action_blocker_diagnostics.assert_diagnostic` passing: `recovery[0]` must still appear in `message`, so `blocked_action_details` puts `render([recovery[0]])` in the message.
- [ ] **Step 2:** Run them. Expected: FAIL.
- [ ] **Step 3:** Implement `recovery.py` with builders for the action-policy blocker kinds and for `SPEC_NOT_APPROVED`, `SPEC_APPROVAL_STALE`, `PLAN_STALE`, `CONTEXT_BUDGET_EXCEEDED`, `BINDING_DETACHED`, `HOOK_OUTPUT_OVERFLOW`, `TEST_INTEGRITY_BLOCKED`, `PROTECTED_CHANGE_BLOCKED`, `GATE_RUNNER_CHANGED`, `REVIEW_AUTHORIZATION_BLOCKED`, `WORKER_BACKEND_CHANGED`, `HUMAN_APPROVAL_REQUIRED`, `SETTINGS_INVALID`, `LIMIT_ABOVE_HARD_BOUND`. `GATE_RUNNER_CHANGED` and `WORKER_BACKEND_CHANGED` use today's commands here; Tasks 22 and 21 replace them. Wire `attach` into both `run.py` error writers and every `host_hook.evaluate` block return.
- [ ] **Step 4:** Run `test_refusal_recovery test_action_policy test_action_blocker_diagnostics test_claude_hooks test_host_integration test_prompt_hook_composition`. Expected: all pass.
- [ ] **Step 5:** Commit `feat(recovery): refusals carry blockers and the exact next command (AUT-9)`.

### Task 14: The prompt hook never blocks the reply that would unblock it (AUT-2)

**Files:**
- Modify: `adapters/claude-code/hook.py:14-16` (`ADVISORY_PROMPT_REASONS`), `hook.py:37-47` (state advisory written as `additionalContext`), `hook.py:89-91` (malformed or oversized helper output on UserPromptSubmit returns 0)
- Modify (protected, approved change only): `tests/test_prompt_hook_composition.py:97-103`
- Test: `tests/test_prompt_hook_advisories.py`
- Docs: `docs/hosts.md` "Prompt refresh and timeouts", `adapters/claude-code/GUIDE.md`, `docs/setup-and-usage.md` troubleshooting

**Interfaces:**
- Consumes: Task 13 `recovery.render`, and the `recovery` on every block decision.
- Produces: `PROMPT_STATE_ADVISORIES = frozenset({'SPEC_NOT_APPROVED', 'SPEC_APPROVAL_STALE', 'PLAN_STALE', 'CONTEXT_BUDGET_EXCEEDED', 'BINDING_DETACHED', 'LOCATOR_BINDING_MISMATCH', 'PROJECT_BINDING_MISMATCH'})`. On UserPromptSubmit, a block decision with one of these codes exits 0 and writes `{"hookSpecificOutput":{"hookEventName":"UserPromptSubmit","additionalContext":"DevFlow advisory: <CODE>. <message> Recovery: <render(recovery)>"}}`. `HOOK_REFERENCE_INVALID`, `CONTEXT_SCOPE_CHANGED` and `CONTEXT_PREPARATION_STALE` still exit 2. The internal-failure advisories keep their current stderr-only form.

- [ ] **Step 1: Write the failing tests** in `tests/test_prompt_hook_advisories.py`:
  `test_state_refusals_reach_the_agent_as_advisories` (for each of the seven codes: exit 0, and `additionalContext` contains the code and the recovery argv text);
  `test_reference_scope_preparation_refusals_still_block` (exit 2);
  `test_malformed_or_oversized_helper_output_is_advisory` (a helper stdout of 65,537 bytes or non-JSON gives exit 0 on UserPromptSubmit and exit 2 on TaskCompleted);
  `test_task_completed_states_still_block` ("still block" means unchanged from HEAD per state: for each of the seven codes on TaskCompleted, the exit code and decision equal those recorded at `184bbe0`, kept as expected values in the test. That includes the states that are `inactive` today, for example an unmapped task with a binding issue (host_hook.py:42-52). It does not assert exit 2 for all);
  `test_mutating_helpers_still_refuse_same_codes` (`run next`, `build verify`, `review record`, `delivery prepare` with an unapproved spec refuse `SPEC_NOT_APPROVED`, and with a stale plan `PLAN_STALE`, exactly as before);
  `test_recovery_sequence_needs_no_outside_terminal` (one session: SPEC_NOT_APPROVED, then PLAN_STALE, then CONTEXT_BUDGET_EXCEEDED, each advisory's recovery run as a helper command from the session fixture clears it, and the next prompt shows the next state).
- [ ] **Step 2:** Run them. Expected: FAIL.
- [ ] **Step 3: Change `test_prompt_hook_authority_refusals_still_block`.** The user approved this change with the spec (gap G6, 2026-11-27); the commit body cites G6 and the diff's sha256, and the delivery summary lists the diff. Change nothing else in that test. The new test body asserts `(code, out) == (2, '')` and the reason in `err` for `HOOK_REFERENCE_INVALID`, `CONTEXT_SCOPE_CHANGED` and `CONTEXT_PREPARATION_STALE`. For `SPEC_NOT_APPROVED`, `CONTEXT_BUDGET_EXCEEDED` and `BINDING_DETACHED` it asserts `code == 0` and that `json.loads(out)['hookSpecificOutput']['additionalContext']` contains the reason. This change supersedes the old assertions for those three codes (AUT-2).
- [ ] **Step 4:** Implement the adapter change.
- [ ] **Step 5:** Run `test_prompt_hook_advisories test_prompt_hook_composition test_claude_hooks test_host_integration test_action_blocker_diagnostics`. Expected: all pass, and `test_task_completed_still_blocks_on_error`, `test_oversized_known_prompt_event_blocks` and every TaskCompleted test pass unmodified.
- [ ] **Step 6:** Commit `feat(hooks): prompt state refusals become advisories with recovery (AUT-2)`. The body records the protected-test approval.

### Task 15: Every refusal site has blockers and a recovery (AUT-9)

Runs after Task 23 (see Execution order). It is the final sweep over every refusal site, including those Tasks 16, 19, 21 and 22 added or changed.

**Files:**
- Modify: `skills/workflow/scripts/workflow_lib/recovery.py` (a builder for every code still missing one; `REVIEW_AUTHORIZATION_BLOCKED` gives the human decision `reviewer-authorization` when the run has no recorded authorization), the raise sites whose details lack blocker identifiers (`review_authorizations.py:33-38`, `protected_changes.py:111-114`, `host_hook.py:113-114` and others the test finds)
- Test: `tests/test_refusal_sites.py`
- Docs: `docs/reference/python-enforcement.md` (the recovery table, generated or checked by `check_documentation`)

**Interfaces:**
- Consumes: Task 13 `RECOVERY`, `attach`; the recovery entries from Tasks 16 (`TEST_INTEGRITY_BLOCKED` `field`), 19 (the eight preflight codes), 21 (`WORKER_BACKEND_CHANGED` → `host backend-repin`) and 22 (`GATE_RUNNER_CHANGED` `gate_ids` → `harden configure --reuse-run-config`).
- Produces: `recovery.BLOCKER_FIELDS: dict[str, tuple[str, ...]]`, for each code the details keys that hold its blocker identifiers (for example `GATE_RUNNER_CHANGED: ('gate_ids',)`, `PROTECTED_CHANGE_BLOCKED: ('changed_paths', 'observation_hash')`, `TEST_INTEGRITY_BLOCKED: ('field', 'item_id')`).

- [ ] **Step 1: Write the failing tests** in `tests/test_refusal_sites.py`:
  `test_every_refusal_code_has_a_recovery_builder` (an AST scan of `skills/workflow/scripts/**/*.py` and `adapters/**/*.py` for `WorkflowError('<CODE>'`, plus `'status': 'block'` decisions with a literal `reason_code`, plus `run_preflight.PROBLEM_CODES`: every code is in `RECOVERY` and `BLOCKER_FIELDS`);
  `test_every_recovery_command_parses` (each builder applied to a fixture context returns entries whose `argv`, or `then` for a `settings-change` entry, is accepted by `run.py`'s `argparse` parser without `SystemExit`);
  `test_missing_reviewer_authorization_recovery_is_human_decision` (`REVIEW_AUTHORIZATION_BLOCKED` raised for a run with no recorded authorization has recovery `[{'kind': 'human-decision', 'decision': 'reviewer-authorization', ...}]`);
  `test_named_non_policy_refusals_carry_blockers` (`TEST_INTEGRITY_BLOCKED`, `PROTECTED_CHANGE_BLOCKED`, `GATE_RUNNER_CHANGED`, `REVIEW_AUTHORIZATION_BLOCKED`, `HOOK_OUTPUT_OVERFLOW` raised from their real sites give error JSON with nonempty `blocker_ids` and an exact `recovery`);
  `test_human_decision_entries_use_known_decisions`.
- [ ] **Step 2:** Run them. Expected: FAIL, with the list of missing codes printed.
- [ ] **Step 3:** Add builders and blocker fields for every listed code. A code whose recovery truly is "fix the input" names the exact command that is re-run with the corrected input (`inputs` names the field). Generic text is never allowed.
- [ ] **Step 4:** Run `test_refusal_sites test_refusal_recovery` and the full suite. Expected: all pass.
- [ ] **Step 5:** Commit `feat(recovery): every refusal site names its blocker and next command (AUT-9)`.

### Task 16: Proof recording compares only the declared targets (AUT-5)

**Files:**
- Modify: `skills/workflow/scripts/workflow_lib/store.py:262-277` (proof binding check), `skills/workflow/scripts/workflow_lib/evidence.py:356-361` (keep the full outcomes in `integrity` by reference), `skills/workflow/scripts/workflow_lib/recovery.py` (`TEST_INTEGRITY_BLOCKED` blocker fields `('field', 'item_id')` and its recovery)
- Test: `tests/test_proof_target_binding.py`

**Interfaces:**
- Produces: `store.proof_binding_difference(proof: dict, contract: dict, expected: dict, observation: dict, integrity: dict) -> str | None`, the first differing field name among `contract`, `snapshots`, `source_identity`, `integrity.source_identity`, `stdout_ref`, `stderr_ref`, `target_outcomes` and `exit_code`. The target comparison uses `{t: integrity['outcomes'].get(t) for t in contract['targets']} == proof['target_outcomes']`. The refusal is `TEST_INTEGRITY_BLOCKED` with message `Proof binding field <field> differs from the approved execution contract.` and details `{'field': <field>, 'item_id': ...}`.

- [ ] **Step 1: Write the failing tests** in `tests/test_proof_target_binding.py`, building on the enforced RED/GREEN fixture of `tests/test_junit_assertion_phase.py::HardeningTests`:
  `test_27_targets_plus_unrelated_rows_record_red_and_green` (a `devflow-test-report-v2` report with 27 declared targets and 5 unrelated rows records RED and GREEN), and the same as `test_junit_27_targets_plus_unrelated_rows_record`;
  `test_changed_declared_outcome_still_refuses_naming_field` (`field == 'target_outcomes'`);
  `test_unrelated_rows_retained_for_audit` (the proof's `stdout_ref` blob holds all 32 rows);
  `test_older_proofs_replay_unchanged`.
- [ ] **Step 2:** Run them. Expected: FAIL (`Proof bindings differ`).
- [ ] **Step 3:** Implement `proof_binding_difference` and use it at `store.py:269-277`.
- [ ] **Step 4:** Run `test_proof_target_binding test_junit_assertion_phase test_junit_orchestration_phase test_evidence test_review_driver test_red_reuse test_enforced_typed_tools`. Expected: all pass.
- [ ] **Step 5:** Commit `fix(evidence): record proofs by their declared targets only (AUT-5)`.

### Task 17: An approved protected change survives its own commit (AUT-6)

**Files:**
- Modify: `skills/workflow/scripts/workflow_lib/protected_changes.py:99-114` (`validate_protected_changes`), `skills/workflow/scripts/workflow_lib/protection_receipts.py:12-35` (`independent_dispositions`)
- Do not change `snapshot_protected` or `observe_protected_changes`. Task 1's vendored oracle compares their output.
- Test: `tests/test_protected_change_commit.py`
- Docs: `docs/reference/python-enforcement.md` (protected-change validity)

**Interfaces:**
- Produces in `protected_changes.py`:
  - `protected_content(observation: dict) -> dict`: for each path in `after.entries`, its worktree identity (`type`, `sha256`, `executable`, symlink `target`).
  - `protected_content_hash(observation: dict) -> str`, the digest of `{'inventory_hash', 'content': protected_content(observation)}`.
  - `committed_equals_worktree(observation: dict) -> bool`: every path's commit-layer blob equals its worktree content, and the index has no other stage.
- Protected-change approvals and protected reviews recorded from this release carry `protected_content_hash` (computed at record time from their observation). An approval or review covers a current observation C when its recorded `protected_content_hash == protected_content_hash(C)` and `committed_equals_worktree(C)`. `validate_protected_changes` compares against that recorded value. Records without the field match only by `observation_hash`, as today. `independent_dispositions` accepts a package whose protected content hash equals the current one instead of requiring `package['source_identity'] == subject['source_identity']`. This holds for `proposal_version` 2 proposals per repository.

- [ ] **Step 1: Write the failing tests** in `tests/test_protected_change_commit.py`, using the `tests/test_protected_change_repositories.py::SharedObservationTests.fixture`:
  `test_commit_of_approved_runner_then_red_with_stubbed_item_files_succeeds`;
  `test_committed_content_differing_from_approved_refuses` (`PROTECTED_CHANGE_BLOCKED`);
  `test_unprotected_edit_keeps_review_valid` and `test_protected_edit_invalidates_review`;
  `test_holds_for_proposal_version_2_per_repository`;
  `test_earlier_proposals_replay_unchanged`.
- [ ] **Step 2:** Run them. Expected: FAIL.
- [ ] **Step 3:** Implement the three functions and the two acceptance rules.
- [ ] **Step 4:** Run `test_protected_change_commit test_protected_change_repositories test_protected_change_membership test_protected_changes test_protection_receipts test_enforcement_integration test_platform_efficiency`. Expected: all pass.
- [ ] **Step 5:** Commit `fix(enforcement): protected approvals bind protected content, not whole-repository state (AUT-6)`.

### Task 18: Release mismatches say what changed and how to recover (AUT-7)

**Files:**
- Modify: `skills/workflow/scripts/workflow_lib/releases.py:11-41`, `skills/workflow/scripts/workflow_lib/hosts.py:135-160` (the attach event stores `release_manifest`), `skills/workflow/scripts/commands/host.py:200-215` (attach records it; refresh re-binds)
- Test: `tests/test_release_diagnostics.py`
- Docs: `docs/hosts.md` (mismatch output and refresh), `docs/setup-and-usage.md` upgrade section

**Interfaces:**
- Produces in `releases.py`:
  - `release_manifest(package_root: Path = PACKAGE_ROOT) -> dict` returns `{'schema_version': 1, 'files': {relpath: sha256}}` over the same paths `release_descriptor` hashes.
  - `explain_mismatch(loaded: dict, loaded_manifest: dict | None, installed_root: Path, binding_package_root: str | None) -> dict` returns `{'added', 'removed', 'changed', 'stray_backups', 'version': {'loaded', 'installed'}, 'matching_package_root', 'recovery'}`. Stray backups are files named `*.orig`, `*.rej`, `*.bak` or `*~`. The recovery entries are, as applicable: restore the listed files, run the CLI at `matching_package_root`, or `host attach --file <attach.json> --loaded-release <descriptor>` with `"refresh": true` in the attach file.
  - `check_release(...)` adds `explain_mismatch` to the `RELEASE_MISMATCH` result.

- [ ] **Step 1: Write the failing tests** in `tests/test_release_diagnostics.py` (on copies of the package in a temporary directory):
  `test_one_edited_file_is_named` (`changed == ['skills/workflow/scripts/run.py']`);
  `test_stray_backup_flagged`;
  `test_other_version_cli_names_both_versions_and_matching_root`;
  `test_refresh_rebinds_to_current_install` (after a refresh attach, `check_release` allows);
  `test_binding_without_manifest_still_reports_fingerprint_mismatch` (older bindings).
- [ ] **Step 2:** Run them. Expected: FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run `test_release_diagnostics test_releases test_host_integration test_sqlite_store test_package`. Expected: all pass.
- [ ] **Step 5:** Commit `feat(releases): mismatch names changed files, versions and recovery (AUT-7)`.

### Task 19: Prerequisites checked at plan validation and run start (AUT-4)

**Files:**
- Create: `skills/workflow/scripts/workflow_lib/run_preflight.py`
- Modify: `plans.py:15` (`validate_plan` reports missing `verification_inputs` and `verification_target_ids` for every code item, all at once; accepts the optional item field `verification_command`), `run.py:582-594` (`run start` runs the preflight and returns its report; new `run preflight` subcommand), `commands/harden.py` (configure runs the gate part of the preflight), `skills/workflow/scripts/commands/enforcement.py` (protect-inventory refuses uncommitted protected paths), `skills/workflow/scripts/workflow_lib/recovery.py` (builders for the eight preflight codes)
- Test: `tests/test_run_preflight.py`
- Docs: `skills/plan-work/REFERENCE.md` (item verification fields), `skills/build-work/GUIDE.md`, `docs/setup-and-usage.md`

**Interfaces:**
- Consumes: `evidence.bind_argv_inputs`, `evidence.refuse_inline_interpreter` (`evidence.py:150-183`), `subprocess_env.validate_env_allow`, `subprocess_env.resolve_command`, `hardening.check_gate_runner`, Task 13 `recovery_for`.
- Produces in `run_preflight.py`:
  - `preflight(root: Path, data: dict, run: dict) -> dict` returns `{'status': 'ok'|'block'|'warn', 'problems': [{'code', 'item_id'|'gate_id', 'detail', 'recovery'}]}`, covering every item and gate in one pass. Codes: `VERIFICATION_DECLARATION_MISSING`, `VERIFY_ARGV_UNBOUND`, `VERIFY_INTERPRETER_FORBIDDEN`, `ENV_ALLOW_INVALID`, `GATE_RUNNER_UNRESOLVED`, `GATE_RUNNER_HASH_DIFFERS`, `PROTECTED_PATHS_UNCOMMITTED` (with `paths`), and `RUNNER_REPORT_UNSTRUCTURED` (warning, citing `skills/build-work/REFERENCE.md#runner-report-formats`).
  - `PROBLEM_CODES: frozenset[str]`, the eight codes above, each with a recovery builder in `recovery.py`.
  - `dry_runner_report(argv: list[str], repo: Path, env_allow: list[str] | None) -> str`: one dry invocation with no targets. It returns `'v2'`, `'junit-markers'` or `'unstructured'` from the output.
- Item field (optional): `verification_command: {'argv': list[str], 'env_allow': list[str], 'report_format': 'json'|'junit'}`.
- Protected inventories are declared after run start. So `PROTECTED_PATHS_UNCOMMITTED` is checked at run start for inventories already present, at `enforcement protect-inventory`, and at `run next` before the first attempt.
- Gate configs exist only after `harden configure`, which needs an active run (journal_domains.py:663-664). So the gate dry-check runs at `harden configure` and again at `run next` before the first attempt. Items' `verification_command`s are dry-checked at run start. This meets AUT-4's "at run start" at the earliest point a gate exists (ledger ruling).
- `setup ground-check` calls `dry_runner_report` for the declared commands and adds the same warning.

- [ ] **Step 1: Write the failing tests** in `tests/test_run_preflight.py` (runners via `make_runner`):
  `test_plan_validation_reports_every_missing_declaration` (3 items missing, so 3 problems in one refusal);
  `test_run_start_dry_checks_all_items_at_once` (unbound argv, `python -c` and a bad `env_allow` entry across items give three problems at `run start`, each with an exact `recovery` command);
  `test_gate_dry_check_at_configure_and_first_run_next` (an unresolvable gate and a changed runner hash give two problems at `harden configure`, and again at `run next` before the first attempt, each with an exact `recovery` command);
  `test_run_start_warns_on_unstructured_runner_report`;
  `test_ground_check_warns_on_unstructured_runner_report`;
  `test_uncommitted_protected_paths_refuse_naming_paths` (at protect-inventory and at `run next`);
  `test_clean_project_preflight_is_ok`.
- [ ] **Step 2:** Run them. Expected: FAIL.
- [ ] **Step 3:** Implement. Preflight never launches a gate command. The dry runner invocation applies only to declared `verification_command`s and uses the minimal environment and the registry `build.verify_timeout_seconds`.
- [ ] **Step 4:** Run `test_run_preflight test_plans test_runs test_gate_runner_identity test_verify_argv_hardening test_enforcement_integration test_ground_interview`. Expected: all pass.
- [ ] **Step 5:** Commit `feat(preflight): plan and run start report every verification prerequisite (AUT-4)`.

### Task 20: Test amendments in place and enforced-run amend-item (AUT-4)

**Files:**
- Modify: `commands/build.py:28-35,116-125` (`extend-tests --actor-id` optional at parse time; execution refuses without it, naming the flag in the recovery), `test_extensions.py:40-57` (`record_extension` accepts the item's own undeclared inputs and targets; records `actor_id`), `action_policy.py:173-185` (`validate_authority_patch` allows `run.item.amended` with `{'plan'}` when the payload carries an `approval_hash`), `gates.py:271-311` (`amend_item` on an enforced run requires `require_human_approval(run, 'amend-item', {'run_id', 'item_id', 'replacement_hash', 'plan_hash'})`), `run.py:758-767`
- Test: `tests/test_in_run_amendments.py`
- Docs: `docs/releases/v0.3.21.md` (replace "Known enforced-run amendment limitation"), `skills/build-work/GUIDE.md`, `skills/build-work/REFERENCE.md` and `docs/setup-and-usage.md` (`devflow-test-report-v2` and JUnit marker formats, a generic-to-v2 migration example, the recommended phase mapping with "CI script exits are never test-assertion"), `docs/examples/` (a v2 report example)

**Interfaces:**
- Consumes: Task 10 `require_human_approval`, `run approve`.
- Produces: `run.item.amended` payload `{'run_id', 'plan', 'amendment', 'approval_hash'?}`. The `approval_hash` field is present only for enforced runs, so older payloads replay unchanged. The `build extend-tests` request is `{'input_paths', 'target_ids', 'reason'}` plus `--actor-id`.

- [ ] **Step 1: Write the failing tests** in `tests/test_in_run_amendments.py`:
  `test_extend_tests_journals_actor`;
  `test_extend_tests_without_actor_refuses_naming_flag` (parsing without `--actor-id` still succeeds, as in `tests/test_review_driver_cli.py:46` and `tests/test_cli_json_receipts_repair4.py:86`; execution refuses and the recovery argv contains `--actor-id`);
  `test_extend_tests_accepts_items_own_missing_files_and_targets` (an item that declared neither can declare them through extend-tests);
  `test_extend_tests_succeeds_with_attempt_open`;
  `test_enforced_amend_item_refuses_without_approval_naming_it` (`HUMAN_APPROVAL_REQUIRED`, with recovery `run approve` and `approval_kind == 'amend-item'`);
  `test_enforced_amend_item_succeeds_with_approval_without_discarding_run`;
  `test_unenforced_amend_item_unchanged` (existing `tests/test_gates.py` amendment tests keep passing);
  `test_earlier_amendments_replay_unchanged`.
- [ ] **Step 2:** Run them. Expected: FAIL (`ENFORCEMENT_TRANSITION_REQUIRED`).
- [ ] **Step 3:** Implement. Keep `record_extension`'s rule that an extension cannot replace locked inputs: the item's own files are allowed only when the item declared none.
- [ ] **Step 4:** Run `test_in_run_amendments test_gates test_review_driver test_review_contracts test_storage_compatibility test_review_driver_cli test_cli_json_receipts_repair4`, then `python3 -B scripts/check_documentation.py --check`. Expected: all pass.
- [ ] **Step 5:** Commit `feat(plans): in-run test amendments and approved enforced amend-item (AUT-4)`.

### Task 21: Host executable re-pin within the run (AUT-11)

User decision (2026-11-27): re-pin between attempts, keeping the Phase 1 tests below. A host update landing mid-attempt gives one `WORKER_BACKEND_CHANGED` whose recovery is `run retry`, which the agent runs itself, so AUT-10 does not count it as a stop. These existing tests assert that a backend whose sha256 changed at the same path is refused before any host process starts, including `--version`: `test_backend_launch_binding.CodexCheckedBeforeAppServerTests.test_changed_codex_refused_before_any_process_starts`, `ProbeStabilityTests.test_run_probe_refuses_a_changed_backend_before_it_starts`, `test_backend_pinning_entry_points.test_changed_backend_is_refused_before_any_process_starts`, `test_session_receipt_records_backend_and_a_changed_backend_is_refused`, `SessionRepairPinningTests.test_changed_backend_refuses_the_next_repair_writer`, and `test_worker_isolation_hardening.test_changed_backend_refused` and `test_runtime_refuses_changed_backend_before_launch_and_records_it`. The re-pin therefore needs the new version without breaking them. Here it runs in a separate step, not inside `pin_backend`.

**Files:**
- Modify: `native_runtime.py:101-139` (`require_stable_backend` reads the updated pin; new `repin_backend`), `hosts.py:38` (`apply_host_event` kind `backend-repin`), `recovery.py` (`WORKER_BACKEND_CHANGED` recovery), `run.py` (`run next` and `run retry` call `repin_backend` before issuing an attempt), `commands/host.py` (new `host backend-repin --root --binding-id --revision`)
- Test: `tests/test_backend_repin.py` (uses `host_isolation.isolate_hosts`)
- Docs: `docs/hosts.md:150-170`, `docs/native-models.md:259`

**Interfaces:**
- Pin location (Phase 1, unchanged): the pinned identity is the `backend` of each run receipt in `run['model_receipts']`. It is written when the native finish host event records the receipt (`hosts.py:398`) and compared in `require_stable_backend` (`native_runtime.py:107-111`), which refuses on any receipt whose `path`/`sha256`/`version` differs. There is no `run['backend_pins']`. The `backend-repin` host event updates that pin by recording one receipt `run['model_receipts']['backend-repin:<n>'] = {'kind': 'backend-repin', 'backend': {**current, 'host': host}, 'previous': {...}, 'scope': {'binding_id', 'revision'}}`. `require_stable_backend` then compares only against that host's latest `backend-repin` receipt and the receipts recorded after it. Readers of `run['model_receipts']` that expect invocation fields skip `kind == 'backend-repin'` entries (`test_repin_receipt_skipped_by_receipt_readers`).
- Produces: `repin_backend(root: Path, data: dict, binding: dict) -> dict | None`. It resolves the host with `resolve_backend` (project, control-root and registered-repository refusal, wrapper refusal, interpreter rules) and hashes it without running it. It returns `None` when the identity is unchanged. When the path equals the pinned one and the sha256 differs, it runs the version probe, and when the version differs too it appends a `backend-repin` event `{'binding_id', 'revision', 'host', 'path', 'previous': {'version', 'sha256'}, 'current': {'version', 'sha256'}}`. Any other difference returns `None`, and `pin_backend` refuses later exactly as today. `WORKER_BACKEND_CHANGED` for a same-path change gains the recovery `host backend-repin ...`.

- [ ] **Step 1: Write the failing tests** in `tests/test_backend_repin.py`:
  `test_same_path_new_version_and_sha_repins_with_event` (stub host 1.0.0 then 1.1.0 at the same path: the event names the path and both version/sha pairs, and the next invocation in the run is admitted with the new identity);
  `test_repin_needs_no_new_run_or_state_edit`;
  `test_changed_path_project_host_wrapper_or_bad_interpreter_not_repinned` (each still refuses `WORKER_BACKEND_CHANGED` or the existing `NATIVE_UNAVAILABLE`);
  `test_same_version_new_sha_not_repinned` (tamper case);
  `test_repin_receipt_skipped_by_receipt_readers`;
  `test_earlier_runs_replay_unchanged`.
- [ ] **Step 2:** Run them, plus the seven existing tests listed above. Expected: the new tests FAIL, the existing ones PASS.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run `test_backend_repin test_backend_launch_binding test_backend_pinning_entry_points test_worker_isolation_hardening test_native_models test_host_integration`. Expected: all pass.
- [ ] **Step 5:** Commit `feat(hosts): re-pin an updated host in place within the run (AUT-11)`.

### Task 22: Gate reconfigure keeps unchanged gates' proofs (AUT-11)

**Files:**
- Modify: `journal_domains.py:662-690` (`domain.harden.configure`: when `req.get('retain_unchanged_proofs') is True`, keep each proof whose gate config including `runner` and the `interpreter_allow` are unchanged, and re-stamp its `config_hash`; otherwise clear proofs as today), `journal_domains.py:720-740` (new proofs record `gate_config_hash`), `commands/harden.py:44-80` (the CLI always sends `retain_unchanged_proofs: True`; new `--reuse-run-config RUN_ID`, exclusive with `--input`), `hardening.py:13-27` (`check_gate_runner(argv, expected, executable=None, *, gate_id=None)`; the refusal details gain `gate_ids` and the recovery), `recovery.py` (`GATE_RUNNER_CHANGED` builder with `gate_ids` and the `--reuse-run-config` command). Keep Task 12's command-time gate timeout check; the configure reducer reads no project settings (Global Constraints)
- Test: `tests/test_gate_reconfigure.py`
- Docs: `docs/releases/v0.3.21.md` gate paragraph, `skills/build-work/REFERENCE.md`

**Interfaces:**
- Produces: the `GATE_RUNNER_CHANGED` details `{'gate_ids': [...], 'configured', 'current'}` with recovery `harden configure --root R --reuse-run-config X --operation-id harden-reconfigure:<n>`. `--reuse-run-config` rebuilds the request from `run['hardening_config']` with the runners stripped, so `_configure_runners` records the current runners.

- [ ] **Step 1: Write the failing tests** in `tests/test_gate_reconfigure.py`:
  `test_reconfigure_keeps_unchanged_gate_proofs_and_clears_changed`;
  `test_changed_config_or_runner_sha_clears_only_that_gate`;
  `test_gate_runner_changed_names_gates_and_exact_command` (the recovery argv parses, see Task 15);
  `test_reuse_run_config_records_current_runner`;
  `test_earlier_configure_events_replay_unchanged` (a journal without `retain_unchanged_proofs` still clears all proofs on replay).
- [ ] **Step 2:** Run them. Expected: FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run `test_gate_reconfigure test_gate_runner_identity test_gates test_hardening test_review_final_regressions test_storage_compatibility`. Expected: all pass.
- [ ] **Step 5:** Commit `feat(gates): reconfigure keeps proofs of unchanged gates (AUT-11)`.

### Task 23: Same-harness reviewer mappings by default (AUT-8)

**Files:**
- Create: `definitions/reviewer-mappings.json`
- Modify: `commands/review.py:101-113` (the existing proposal path, `review model-proposal --root --run-id --input`, gains `--binding-id`, required for a shipped-mapping input), `review_authorizations.py:49-75` (`propose_authorization(subject, selection, *, reviewer=None)` accepts `{'mapping': 'shipped', 'roles', 'perspectives'}` and expands it with the `reviewer` it is given), the review evidence recording in `review_dispatch.py:60-84` (records `reviewer_independence` and `rationale`)
- Test: `tests/test_shipped_reviewer_mappings.py`
- Docs: `docs/native-models.md:30-50` (shipped mappings; GATE-8 approval unchanged), `skills/review-work/GUIDE.md`, `docs/setup-and-usage.md`

**Interfaces:**
- `definitions/reviewer-mappings.json`: `{"schema_version": 1, "hosts": {"claude": {"provider": "anthropic", "models": [...]}, "codex": {"provider": "openai", "models": [...]}}, "effort": "high", "profile": "deep-reasoning"}`.
- Produces: `select_reviewer(run: dict, host: str, implementer_model: str | None, available: list[str], *, require_different: bool) -> dict` returns `{'host', 'provider', 'model', 'effort': 'high', 'profile': 'deep-reasoning', 'independence': 'different-model'|'same-model'|'cross-harness', 'rationale': str}`. It prefers the first shipped model that is available and differs from the implementer's. Otherwise, with only one model available, it returns `same-model`. With `require_different` set and no alternative, it raises `REVIEW_AUTHORIZATION_BLOCKED` with details `{'setting': 'review.require_different_model'}`. `review model-proposal` calls it and passes every input explicitly: `implementer_model` is the `observed.model` of the latest `run['model_receipts']` entry whose `scope.binding_id` is the implementer's binding (receipts record `observed` at `hosts.py:391`); `available` is the model list from the binding's cached host discovery (`native_runtime.discover(root, binding, refresh=False, data=data)`, `native_runtime.py:174`, `discovery.models`); `require_different` is `settings_for(data)['review']['require_different_model']` (Task 10), default `False`. Claude proposals keep `DISCLOSURE` unchanged.

- [ ] **Step 0: Shipped model IDs (controller ruling).** Claude: the aliases `opus` and `sonnet`. Codex: `gpt-6.1-sol`. If a shipped mapping also needs a second Codex model for the different-model default, record that the single-model rule applies on Codex until one is added.
- [ ] **Step 1: Write the failing tests** in `tests/test_shipped_reviewer_mappings.py`:
  `test_fresh_install_ships_nonempty_claude_and_codex_mappings`;
  `test_authorization_selects_shipped_mapping_without_custom_model`;
  `test_one_reviewer_authorization_per_run` (item, branch and acceptance reviews in one run: `len(run['review_model_authorizations']) == 1` and no further approval stop);
  `test_different_model_recorded_with_rationale`;
  `test_single_model_harness_records_same_model`;
  `test_require_different_setting_refuses_naming_setting`;
  `test_codex_project_uses_codex_reviewers`;
  `test_cross_harness_selection_recorded`.
  The existing `test_declared_effort_reviewers.test_claude_only_project_completes_item_review_v1` must still pass.
- [ ] **Step 2:** Run them. Expected: FAIL.
- [ ] **Step 3:** Implement. The approval stays GATE-8's single human approval.
- [ ] **Step 4:** Run `test_shipped_reviewer_mappings test_declared_effort_reviewers test_review_authorizations test_authorized_review_execution test_review_dispatch test_package`. Expected: all pass.
- [ ] **Step 5:** Commit `feat(review): shipped same-harness reviewer mappings (AUT-8)`.

### Task 24: Stop taxonomy and acceptance evidence report (AUT-10)

**Files:**
- Create: `skills/workflow/scripts/workflow_lib/stop_taxonomy.py`, `scripts/autonomy_acceptance_report.py`, `tests/fixtures/autonomy/` (a stop log and a journal fixture)
- Modify: `run.py:109-120` (`_measure_cli` records `reason_code` for error results and the command argv), `host_hook.py` (block and advisory decisions append a stop record)
- Test: `tests/test_stop_taxonomy.py`
- Docs: `docs/reference/workflow-invariants.md` (stop classes)

**Interfaces:**
- Consumes: Task 13 recovery entries. A stop is a human approval only when its recovery is a `human-decision` whose `decision` matches its code.
- Produces in `stop_taxonomy.py`:
  - `HUMAN_APPROVALS: dict[str, frozenset[str]]`, decision to codes: `specification-approval: {SPEC_NOT_APPROVED, SPEC_APPROVAL_STALE}`, `reviewer-authorization: {REVIEW_AUTHORIZATION_BLOCKED}` (only when its recovery entry is the human decision `reviewer-authorization`, which Task 15 emits when the run has no recorded authorization), `external-finding-decision: {EXTERNAL_FINDING_HUMAN_DECISION}`, `waiver-provenance: {WAIVER_PROVENANCE_REQUIRED}`, `waiver-independence: {WAIVER_INDEPENDENCE_REQUIRED}`, `waiver-severity: {WAIVER_SEVERITY_FORBIDDEN}`, `protected-change-approval: {PROTECTED_CHANGE_BLOCKED}` (only with no approval recorded for the observation), `limit-override-approval: {HUMAN_APPROVAL_REQUIRED}` with `approval_kind == 'limit-override'`, `amend-item-approval: {HUMAN_APPROVAL_REQUIRED}` with `approval_kind == 'amend-item'`, `delivery-approval` (delivery confirmation).
  - `classify_stop(stop: dict, later: list[dict]) -> dict`, where `later` is the same run's telemetry sequence after the stop (CLI measurements and stop records, in order). It returns `{'class': 'human-approval'|'agent-recovered'|'defect', 'decision'|'defect_kind', 'reason_code'}`, where `defect_kind` is one of `fixed-limit`, `hook-deadlock`, `late-prerequisite`, `opaque-error`, `run-restart`. A refusal counts as class `agent-recovered`, and is not a stop, when a later call in `later` in the same run is exactly its printed recovery command, that call succeeds, and no human decision is recorded in between (for example `run retry` after a mid-attempt `WORKER_BACKEND_CHANGED`, which re-pins per Task 21; user decision, 2026-11-27). For this, `_measure_cli` also records the command argv. A `WORKER_BACKEND_CHANGED` or `GATE_RUNNER_CHANGED` that the agent cannot clear that way is a defect. A run discarded or restarted is `run-restart`.
  - `record_stop(root: Path, stop: dict) -> None` appends to `<control>/stops.jsonl` with the same locked append as `telemetry.record_offload`.
  - `acceptance_report(root: Path, run_id: str, *, approval_limits: dict) -> dict` passes each stop's later telemetry to `classify_stop` and returns `{'stops': [...], 'human_approvals_per_item': {...}, 'defects': [...], 'passed': bool}`, where `passed` means zero defects and no per-item approval count above `approval_limits`.
- `scripts/autonomy_acceptance_report.py --root R --run-id X --approval-limits <json> --output <json>`.

- [ ] **Step 1: Write the failing tests** in `tests/test_stop_taxonomy.py`:
  `test_taxonomy_lists_every_spec_human_approval` (the ten decisions in the spec's AUT-10 list);
  `test_agent_recovered_backend_change_is_not_a_stop`;
  `test_recovery_not_rerun_or_human_between_is_not_agent_recovered` (a different later command, a failing re-run, or a human decision between keeps the stop's class);
  `test_backend_and_gate_runner_changes_are_defects`;
  `test_fixed_limit_deadlock_late_prerequisite_opaque_and_restart_are_defects` (one fixture stop each);
  `test_report_lists_every_stop_with_class_and_code`;
  `test_report_fails_on_any_defect_and_on_excess_approvals`;
  `test_cli_and_hook_stops_are_recorded`.
- [ ] **Step 2:** Run them. Expected: FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run `test_stop_taxonomy test_refusal_sites test_claude_hooks test_telemetry`. Expected: all pass.
- [ ] **Step 5:** Commit `feat(acceptance): stop taxonomy and autonomy evidence report (AUT-10)`.

### Task 25: AUT-3 verification, version 0.3.21 and release notes

Release decision: the autonomy work ships in 0.3.21, which becomes the published release containing the Phase 1 work. 0.3.21 cannot be published on its own: its notes say the Phase 1 exit walkthrough is unverified (now part of AUT-10), and its platform CI fails on Windows (AUT-12). Shipping both as 0.3.21 publishes the collection projection (AUT-3) in a tested release. The efficiency work stays a separate later release (G1).

**Files:**
- Modify: `plugin.json`, `.claude-plugin/plugin.json`, `.codex-plugin/plugin.json` (version `0.3.21`), `tests/test_package.py:35` (expected `'0.3.21'`, a version-bump edit stated in the commit body), `README.md:32`, `docs/setup-and-usage.md:27`, `docs/github-distribution.md:12`, `docs/releases/v0.3.21.md` (status line, sections for AUT-1 to AUT-12, an approvals table stating at most 3 human approvals per run (specification, GATE-8 reviewer authorization, delivery) and 0 per item unless the item's plan declares a protected change, waiver, external finding, amendment or limit override)

- [ ] **Step 1:** Run the AUT-3 tests: `test_hook_control_collections.test_current_correction_frame_with_rationales_fits test_hook_control_collections.test_30_findings_30_rationales_fit test_hook_control_collections.test_100_findings_100_rationales_fit test_hook_control_collections.test_collection_tamper_reorder_missing_refuses test_hook_control_collections.test_absent_collections_wire_bytes_unchanged test_declared_effort_reviewers.test_many_declared_reviews_keep_hook_control_bounded`. Expected: all pass with no change to the projection code.
- [ ] **Step 2:** Bump the versions and write the release notes. Keep the status `unreleased` until Task 27 passes.
- [ ] **Step 3:** Run `python3 -B scripts/check_documentation.py --check` and the full suite `python3 -B scripts/run_platform_tests.py --output <scratch>/t25.json` under the hostless PATH. Expected: both clean. Record the counts in the commit body.
- [ ] **Step 4:** Commit `release: 0.3.21 autonomy release notes and version (AUT-3)`.

### Task 26: Windows CI validation (AUT-12)

- [ ] **Step 1: STOP.** Pushing a branch to run CI needs the user's approval. The controller asks and waits. Nothing in this task runs before that approval.
- [ ] **Step 2:** After approval, the controller pushes `feat/devflow-autonomy-release` to the approved remote and branch name, and lets `Platform tests` and `Targeted release validation` run.
- [ ] **Step 3:** Collect per-job results: ubuntu-latest, macos-latest and windows-latest on 3.11 and 3.x, both windows-legacy jobs, claude-plugin-windows and undefined-names. A failing job becomes a new root-cause task modelled on Tasks 2 to 9 and is fixed before continuing. Any further push needs approval again.
- [ ] **Step 4:** When every job passes, record the run URL, commit and per-job results (tests run, skips, time) in `docs/windows-validation.md`, together with any Windows-only behaviour difference (venv `Scripts`, permission rule form). Run `check_documentation --check`.
- [ ] **Step 5:** Commit `docs(windows): record CI validation for the release commit (AUT-12)`. The acceptance run (Task 27) uses this commit or a later commit whose CI also passes on every job.

### Task 27: Live acceptance run (AUT-10)

**Files:**
- Create: `docs/releases/v0.3.21-autonomy-acceptance.md`, `docs/releases/v0.3.21-evidence/autonomy/claude-report.json`, `docs/releases/v0.3.21-evidence/autonomy/codex-report.json`

- [ ] **Step 1: STOP.** Running the real Claude and Codex CLIs needs the user's approval. The controller asks and waits. No real host CLI runs before that approval.
- [ ] **Step 2:** With approval, the controller runs the outstanding Phase 1 exit walkthrough on a Claude host: one item, no Codex involvement.
- [ ] **Step 3:** The controller drives a public-safe multi-item project (at least three code items with tests, item, branch and acceptance review, and delivery) end to end on a Claude host, then on a Codex host, from the CI-passing commit of Task 26.
- [ ] **Step 4:** Run `python3 -B scripts/autonomy_acceptance_report.py --root <control> --run-id <run> --approval-limits <limits from the release notes> --output docs/releases/v0.3.21-evidence/autonomy/<host>-report.json` for each run. Expected: `passed: true`, zero defects, and per-item approval counts within the release notes. A defect stop is fixed as a new task, followed by a new run.
- [ ] **Step 5:** Write `docs/releases/v0.3.21-autonomy-acceptance.md`: every stop with its classification and reason code, approvals per item, host versions, and the commit with its CI run link. No private paths, user names or private project names. Then set the release notes status to released and run `check_documentation --check`.
- [ ] **Step 6:** Commit `docs(acceptance): record the autonomy acceptance runs (AUT-10)`.
- [ ] **Step 7: STOP.** Tagging and publishing 0.3.21 needs the user's approval. The controller asks and waits. With approval, the controller tags `v0.3.21` and publishes it as `docs/github-distribution.md` describes. AUT-3's "published" criterion is met only when the user approves and the release is published.
