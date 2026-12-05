# Limits registry and approvals

Every size, time and count limit that can stop a run is defined once in
`workflow_lib/limits.py` with a default and a hard upper bound. No setting can
exceed a hard bound. A refusal caused by a limit names the limit, the measured
value, the effective value, its source and the setting that changes it.

Precedence, lowest to highest: the registry default, the committed project
settings file `docs/devflow-settings.json` (read from `HEAD`, never the working
tree), and a run-scoped override. A run override above the project value needs
a recorded human approval (`run approve`, kind `limit-override`). The approval
uses the same user authority check as review authorizations: user-message
provenance and an actor independent of the run.

Command entry points (`run set-limit`) check the hard bound, the project value
and the approval, then record the accepted value in the `run.limit.overridden`
event. The journal reducer only stores it, so replay never depends on the
settings at `HEAD`. Journals written before these events replay unchanged.

The brief budget `context.brief_max_bytes` is the single default for every
context and host brief path; the hook wire bound, its reserve and deadline, and
the Claude adapter's input cap and helper timeout are read from the same
registry. The adapter reads the settings of the repository at the hook's `cwd`.
Unreadable or uncommitted settings leave the defaults and run overrides, never a
refusal.

Hooks never block on settings. In the Claude adapter, the host hook and the
lifecycle hooks, any settings failure (a malformed committed file, git missing
or slower than its short per-call timeout) leaves the defaults and run
overrides and adds an advisory that names the settings file and the field. CLI
brief commands still refuse a malformed file (`SETTINGS_INVALID`). The adapter
and the host hook read the settings of the attached run's specification-pair
repository (the working directory's repository when no run is attached) and
apply the run's overrides; the adapter's helper timeout shrinks to stay one
second inside the `hooks.json` timeout. The lifecycle hooks apply committed
`hook.wire_max_bytes`, `hook.wire_reserve_bytes` and `hook.worker_deadline_seconds`.

An explicit `--max-bytes` on a brief command is checked: above the hard bound it
fails with `LIMIT_ABOVE_HARD_BOUND`; above the effective limit it fails with
`LIMIT_ABOVE_EFFECTIVE`. Its `recovery` is a list: the `limit-override-approval`
human decision (`run approve`), then `run set-limit --limit context.brief_max_bytes --value N`
(approval-gated), then a re-run of the refused command. The earlier one-line string stays
in the error as `recovery_hint`. A value
at or below the effective limit is accepted. Request-level `context_max_bytes`
values (native, interactive, prepare-context and lifecycle requests) are checked
the same way; a reviewer authorization does not raise the limit. On a hook path
unreadable settings leave the defaults, and a request above the effective limit
takes the hook's ordinary block path.

The `source` in a limit refusal is `default`, `project` (committed setting) or
`run-override`, plus two more: `argument` when a caller passed an explicit value
(or a hook was given its own bound) that matches none of those, and `hard-bound`
when the refusal is against the registry's hard bound, as for adapter input
over 1 MiB, which is rejected before the project is known.

See [project limits](../setup-and-usage.md#project-limits-and-run-overrides) for
the file format and commands, and the [example](../examples/devflow-settings.json).

## Limits at the other sites

The remaining limits come from the same registry; none is a literal in a module
(`tests/test_limits_sites.py` scans for them). Each site reads the settings of the
repository it already holds, or of the run's specification-pair repository.

| Limit | Sites |
| --- | --- |
| `repository.read_max_bytes` | specification pairs, governing documents, context sources |
| `ingest.file_max_bytes` | `ingest` (a profile's `max_file_bytes` still overrides it for one call) |
| `review.record_max_bytes` | review facts (`REVIEW_RECORD_LIMIT`) |
| `context.artifact_max_bytes` | stored context artifacts (`CONTEXT_ARTIFACT_OVERFLOW`) |
| `review.specialist_prompt_max_bytes`, `review.reviewer_prompt_max_bytes` | specialist and reviewer prompts (`NATIVE_CONTEXT_OVERFLOW`; `REVIEWER_BRIEF_OVER_LIMIT` with `needed` when the setting cannot hold DevFlow's fixed reviewer brief, its rules and headers; for a nested reviewer, its inline input plus the larger of that and the brief budget) |
| `review.invoke_timeout_seconds` | native invocation default (`NATIVE_TIMEOUT_INVALID` above the hard bound) |
| `build.verify_timeout_seconds` | `build verify`, `verify-iac-plan`, `verify-iac-apply`, `verify-eval-set` `--timeout` |
| `gate.timeout_seconds` | `harden configure`, `harden gate` |
| `sqlite.busy_timeout_ms` | the control database connection |
| `native.invoke_prompt_max_bytes` | the prompt of `host native` and `host delegation-prepare` requests (`NATIVE_PROMPT_OVER_LIMIT`; a missing or blank prompt is still `NATIVE_INPUT_REQUIRED`) |
| `review.standalone_snapshot_max_bytes` | the Git material, each selected file and the whole snapshot of a standalone review (`STANDALONE_REVIEW_BLOCKED`) |
| `hook.worker_input_max_bytes` | the one-line request a lifecycle hook sends its worker (`HOOK_INPUT_UNAVAILABLE`) |

Each refusal carries `limit`, `measured`, `effective`, `source` and `setting`. A hard-bound refusal
(`NATIVE_TIMEOUT_INVALID`, `INVALID_GATE_TIMEOUT`) also carries `hard_max`; the effective value is
the default used when no value is given, not a ceiling, so an explicit gate or native timeout stays
valid up to its hard bound. An explicit `build verify --timeout` above the effective value fails with
`LIMIT_ABOVE_EFFECTIVE` like a brief budget.

`harden configure` checks each gate's `timeout_seconds` at the command, and records the effective value in
the request when a project setting or run override supplies one and the gate gives none. The
`domain.harden.configure` reducer keeps only the fixed 1 to 1,200 shape check, so an old event replays
unchanged whatever the settings at `HEAD` say.

Sites a hook can reach (context sources, governing documents, the host hook's artifact cap and the
spec-pair check that `repo_input_gate` shares with context preparation) never block on settings: a malformed
committed file leaves the defaults. Command paths refuse it with `SETTINGS_INVALID`, including the
`spec.approved` guard and the mutating `run` and `host handoff` commands that run the shared check, and
`harden gate` (which resolves its timeout before it journals `domain.harden.started`, so a refusal strands
nothing).

The lifecycle hook worker reads no settings. Its parent resolves `hook.worker_input_max_bytes` with the other hook limits
(committed value and run overrides; any settings failure leaves the default), refuses an over-long request before starting
the worker, and sends the cap with the request; the worker enforces it and never above the hard bound. The refusal keeps
the hook's `block` outcome and the reason `HOOK_INPUT_UNAVAILABLE`, and its `details` carry the five fields.

Re-verification (the `verify` step of the review driver and `enforcement session-verify`) no longer has a 300 second
default. An omitted timeout is the effective `build.verify_timeout_seconds` (900 by default), so a suite that passed
`build verify` cannot time out when it is re-verified; an explicit `timeout_seconds` is checked like `build verify
--timeout` (`LIMIT_ABOVE_EFFECTIVE` above the effective value, `LIMIT_ABOVE_HARD_BOUND` above the bound; a non-integer value is checked the same way). A retry with the same operation
ID reuses the timeout its first attempt recorded (300 for a session execution recorded before the field existed), so a
changed setting or an upgrade cannot turn it into another request.

The scoped context transport and the retained parent inputs follow the effective `context.artifact_max_bytes`. A write above
it refuses with `CONTEXT_PREPARATION_OVERFLOW` or `CONTEXT_PARENT_INPUT_OVERFLOW` and the five fields; the read-back is
bounded only by the hard bound (as is garbage collection's read of retained context). Each retained input is checked against
its own run's limit; the store-wide total over every scope is bounded by the hard bound, so one run's override never
makes another run refuse.

A stored context artifact may be up to the effective `context.artifact_max_bytes`; every read-back (inspect,
cache, checkpoints, hook envelopes) is bounded only by the hard bound, since the content address guards integrity.

Sites that hold no repository:

| Limit | Site | Source |
| --- | --- | --- |
| `review.record_max_bytes` | review policy, finding, contract, authorization and orchestration records | default plus the run's overrides only (they run inside journal reducers, which never read settings); `execute_challenge` and session dispatch also apply the repository's committed value |
| `review.record_max_bytes` | `review_driver` request, `semantic_report_hash` | default only |
| `review.invoke_timeout_seconds`, `review.specialist_prompt_max_bytes` | session dispatch | the session repository's committed value plus the run's overrides |
| `sqlite.busy_timeout_ms` | the control database connection | default only: the connection opens before any state or repository is readable |

`build verify` and the typed verifiers record the accepted timeout in the tool claim, so a same-ID retry
without `--timeout` reuses it after the project changes the setting.

## Status and where a value applies

`run status` lists every limit with `value`, `source` and `setting`, plus `applies`, one of these strings:

| `applies` | Meaning |
| --- | --- |
| `everywhere` | the project value and run overrides apply at every site |
| `default-only` | the registry default is the only value in effect (`sqlite.busy_timeout_ms`) |
| `run overrides only at replay (journal reducers never read settings)` | `review.record_max_bytes` |
| `host hook artifacts only; other stores use the default` | `context.artifact_max_bytes` |

A `default-only` limit reports the default in effect and shows a committed or overridden value separately as
`project_value_ignored` (or `run_override_ignored`). For `review.record_max_bytes`, `value` and `source` are the value in
effect at replay (the default plus the run's overrides); a committed project value is shown apart as `project_value`, with
`project_value_applies` (`execute_challenge and session dispatch`) naming where it takes effect.

One report is checked by several functions (the record check, `semantic_report_hash`,
`seal_actual_report`, the acceptance seal, finding grouping); all take the run's overrides, so a raised
`review.record_max_bytes` admits and seals the same report everywhere.
