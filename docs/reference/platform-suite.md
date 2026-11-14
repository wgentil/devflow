# Platform suite and gate failure evidence

Developer contract: `scripts/run_platform_tests.py`, `workflow_lib.hardening.verify_gate`. Ask your agent; no shell setup.

## Execution and coverage

Command/selection unchanged:

```sh
python3 -B scripts/run_platform_tests.py --output platform-report.json
```

Parent discovery binds ordered occurrences/multiplicities, source hashes and real class boundaries. At most two spawned workers check ordinary source/collection before execution. Custom suites/cases, cross-module fixtures, repeated modules, `--failfast` and fewer than two jobs stay serial; no deduplication. Dynamic selection: no predictive iteration, unavailable inventory/hashes null, `complete` false. Serial runnables need no `id()`; unittest outcomes/rendering are authoritative.

Exact inventory/source and typed rows bind every callback/occurrence in one ordered stream. Module/class setup, cases and teardown follow real-class ordinals/qualified names and callback availability. Each blocked stop owns its group's disposition, never a same-label group's. Missing/partial/contradictory groups, misplaced/absent teardown and duplicate callbacks reject; dynamic cleanup errors/skips remain distinct. Case phases are decorator/setup/body/teardown/cleanup/terminal, ordered; at most one plain outcome/phase except cleanup, one terminal. A decorator outcome ends outcomes; failed setup forbids body/teardown, and a terminal cannot follow prior outcomes. Legitimate multiple outcomes and message/parameter/unlabelled/repeated subtests remain supported. Callback-time IDs survive label mutation; row/event ownership must match.

Discard invalid completed returns. After workers stop, recheck parent source/inventory and run that module once with original cases; its authoritative result replaces the return. `metadata.execution.fallbacks` discloses module/reason/parent PID. Child effects may repeat; logical coverage does not. Valid failures never retry. Exceptions, missing returns, stale parent inputs, cancellation and timeout fail closed without fallback or automatic reconciliation. Clean suite: zero fallbacks; fault injection is separate.

Worker evidence is checked for consistency, not attested. Workers and serial execution run the same repository test code in-process; coherent fabrication by it is outside both threat models. No waiver or finding closure.

`metadata.execution`: strategy, planned/started counts, plan/execution/accounted hashes, module counts/PIDs/timings, errors. Setup errors/skips account for blocked methods using original rows. Complete ordinary runs match manifest/execution hashes. Trace limits/raw gate output, locale/Python/platform metadata, fixtures/assertions, 1,000-run history and 100-MiB corpus are unchanged.

Cancellation retains consumed/unconsumed completed results/logs, stops owned active/queued workers only, leaves unrelated processes alone and reports incomplete accounting. No retry/reconciliation permission. Normal shutdown joins workers; timeout can leave descendants uncertain: confirm termination and obtain exact reconciliation authority. Failed/incomplete execution proves no coverage. Cancellation is GREEN-only preservation.

**Python 3.11 execution and native Windows workers remain unverified.** Diagnostics used Python 3.14.7; existing platform skips/locale checks remain visible.

## Immutable preimages and live facts

`snapshot_protected` reuses base64 blob preimages within one call/resolved repository only after recomputing Git header/content SHA-1/SHA-256 OIDs. Empty verified blobs qualify. Gitlinks, zero IDs, unsupported/unverified identities and retrieval failures keep prior behavior. Index, HEAD/tree, mode/stage, live bytes/types/executable bits, confinement, inventory, before/after and authorization checks stay live. Schema/hashes stay unchanged; later calls refetch.

Captured preimages do not prove continuing object-file availability. Independent security ruling on this race boundary is required; objection stops work, without waiver.

## Failed command fields

`timeout_seconds`: integer 1–1,200; default 900, capped by remaining effect time. B4 omits it for both gates; no exception.

`TimeoutExpired`: `passed:false`, `failure:TIMEOUT`, actual `exception_type`, configured/default `timeout_seconds`, `effective_timeout_seconds`, `command_elapsed_seconds`, `exit_code:null`, exact output refs/hash. `OSError`: `COMMAND_UNAVAILABLE`, actual type/message/errno when supplied. Missing-command preflight, successful contracts/proofs and source-staleness checks stay unchanged.

Gates store exact partial output in content-addressed `stdout_ref`/`stderr_ref`. Calls without a store return lossless `stdout_base64`/`stderr_base64` plus counts. UTF-8 errors/CRLF stay bytes, untruncated; hash covers stdout then stderr. Partial JSON success cannot pass timeout. Exceptions never clear uncertainty, erase proofs, authorize retry or grant permission. [Timeout example](../examples/gate-timeout-report.json).

## Measurement

Diagnostics grant no gate status; timings/accounting establish performance, not scheduling.

| Evidence | Count | Runner s | Outer s |
|---|---:|---:|---:|
| Historical d221829 diagnostic |1,357|—|907.620|
| Commit6 (`5e42ce1`) serial diagnostic |1,376|969.795|982.638|
| Held B gate |1,402|467.649|515.018|
| Held B diagnostic |1,402|466.227|466.358|

Both baselines: no duplicates/failures/errors, six existing skips. d221829 is not commit6. B4 needs its own documentation/platform gates and independent quiet diagnostic: both platform outer times below 600s, default 900s gate limit, exact accounting, no clean fallback. Quiet window, lid open, power/sleep disclosure and separate `caffeinate -dimsu -w <runner pid>` remain required.
