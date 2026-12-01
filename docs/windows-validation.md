# Windows validation status

Current release: v0.3.18. See its [release validation](releases/v0.3.18-validation.md)
for exact-package results. The v0.3.13 matrix below is historical.

DevFlow v0.3.13 contains the native Windows compatibility fixes. Automated core
runtime, actual plugin installation/startup and signed-in host acceptance are
separate gates. All five automated jobs pass for
[`146d503`](https://github.com/wgentil/devflow/actions/runs/39809931113),
including both complete native Windows suites and actual installed Codex/Claude checks.
The [review report](superpowers/reviews/2026-10-22-native-windows-compatibility.md)
records corrections, requirement evidence and delivery status.

## v0.3.21 branch CI (2026-12-01)

Every [Platform tests job](https://github.com/wgentil/devflow/actions/runs/46483094452) passes at `f5b22d1`
on `feat/devflow-autonomy-release`. Windows Python 3.11 and Ubuntu Python 3.11 passed on attempt 2: on attempt 1
each failed one timing-bound test that this branch does not change. Windows 3.11's large-history `run next` hit the
unchanged 5-second worker deadline (5,187 ms). Ubuntu 3.11's cancellation test saw a worker not yet marked stopped.

| Job | Configuration | Result |
| --- | --- | --- |
| Complete ordinary Windows suite | Python 3.11.9, Git 2.56.1.windows.1, CP1252 | PASS: 2374 tests, 35 skipped, 8511.326s |
| Complete ordinary Windows suite | Python 3.15.2, Git 2.56.1.windows.1, UTF-8 mode | PASS: 2374 tests, 35 skipped, 5779.121s |
| Windows legacy-code-page checks | Python 3.11.9 and 3.15.2 | PASS: 22 groups, 201 tests each |
| Claude plugin on Windows | `claude-plugin-windows`, npm Codex 0.172.0 and Claude Code 2.1.332 | PASS |
| Complete Ubuntu suite | Python 3.11.18 / 3.15.2, Git 2.56.1 | PASS: 2374 tests, 7 skipped, 1198.172s / 1428.363s |
| Complete macOS suite | Python 3.11.9 / 3.15.2, Git 2.56.1 | PASS: 2374 tests, 6 skipped, 1489.776s / 1483.657s |

The 35 Windows skips are POSIX-only properties: stub hosts that are `#!` scripts or shell wrappers (Windows hosts
are native `.exe` files), relative-PATH and spawn-path fixtures, newline filenames, executable bits, private-file
permissions, and fork or inherited-lease ownership probes. The Ubuntu and macOS skips are the matching Windows-only
properties: NTFS junctions, Job Objects, file handles and byte-range lock retries; only Ubuntu also skips the
case-insensitive lookup.

A venv interpreter is accepted in `<venv>\Scripts` (any case), as described under "What is implemented" below.
`Targeted release validation` runs only on manual dispatch and was not run for `f5b22d1`.

Windows-only fixes on this branch include git end-of-line conversion counted as committed protected content,
a refused lock-file initialization reported as contention rather than a crash, and forward-slash paths in an
allow-listed `env -S` command. Claude workers on Windows now also get permission rules in Claude Code's
POSIX-normalised form (`//c/Users/...`). Neither rule form has been verified on a live Windows Claude host.
Signed-in Windows acceptance remains NOT_RUN.

## Release package v0.3.13

All five [release CI jobs](https://github.com/wgentil/devflow/actions/runs/39819785691) pass at `6793345`, with 733 tests
per complete suite and both 22-test Windows legacy checks. Fresh actual Windows
npm installations and isolated local/GitHub Codex/Claude installations match
fingerprint `e978d5a6065e8a3815502bb7de1fe82111944086b00ed5992dce5c5f3e225b55`. Startup, Codex RPC/cleanup and twelve installed
hook tests pass; signed-in acceptance remains NOT_RUN. See
[release validation](releases/v0.3.13-validation.md) for the exact configurations.
The implementation matrix below retains its original pre-release source scope.

## Implementation matrix (2026-10-22)

| Gate | Configuration | Result |
| --- | --- | --- |
| Complete local suite | macOS, Python 3.14.7 | PASS: 733 tests, three Windows-only skips, 223.993s |
| Complete CI suite | Ubuntu, Python 3.11.17, Git 2.55.0 | PASS: 733 tests, three Windows-only skips, 92.317s |
| Complete CI suite | macOS, Python 3.11.9, git version 2.56.0 | PASS: 733 tests, three Windows-only skips, 364.772s |
| Complete ordinary Windows suite | Native Windows, Python 3.11.9, Git 2.56.0.windows.2; ordinary CP1252, UTF-8 mode off | PASS: 733 tests, one POSIX filename skip, 1100.328s |
| Complete ordinary Windows suite | Native Windows, Python 3.15.1, Git 2.56.0.windows.2 | PASS: 733 tests, one POSIX filename skip, 912.444s |
| Explicit legacy-code-page checks | Windows Python 3.11.9, `-X utf8=0`, `PYTHONIOENCODING=cp1252` | PASS: 22 tests, zero skips, 21.188s |
| Explicit legacy-code-page checks | Windows Python 3.15.1, same explicit CP1252 settings | PASS: 22 tests, zero skips, 12.268s |
| Actual isolated Codex and Claude installs | Windows npm profile, native Node 22, Codex 0.163.0 / Claude 2.1.308 | PASS: eleven skills each, exact candidate package |
| Actual startup / protocol | Both Windows CLIs; Codex initialize/account RPC and confirmed cleanup | PASS; no model turn submitted |
| Installed Claude hook scripts | Python 3.11.9 available as `python3` | PASS: twelve tests; live host event dispatch NOT_RUN |
| Actual isolated local installs / startup | macOS Codex 0.162.1 / Claude 2.1.299 | PASS: same exact package, eleven skills, RPC and twelve installed hook tests |
| Signed-in guided workflow / worker execution / live events | Native Windows | NOT_RUN: suitable authenticated Windows environment unavailable |
| Same-release live host handoff / cross-OS relocation | Native Windows | NOT_RUN; deterministic workflow checks are a separate gate |
| WSL2 Linux filesystem / `/mnt/c` | Separate environments | NOT_RUN |

Actual Windows installed checks used PowerShell 7 and runner image
`windows-2025-vs2026` / `20261018.275.1`. The verified Windows and macOS installed
packages share fingerprint
`316f713a312b78b2fa7e8e92639221ceb14b7fddd33207189d5a210a37ee488f`.
These implementation results identify the pre-release 0.3.12-labelled candidate.
The v0.3.13 version change creates a new package fingerprint; its exact-package
release verification is recorded in the [release notes](releases/v0.3.13.md).
[Retained machine reports](superpowers/reviews/evidence/2026-10-22-native-windows/README.md)
separate initial failures from final acceptance evidence.

## What is implemented

Owned document/request boundaries and CLI/hook protocol bytes use explicit UTF-8
without ordinary-user encoding environment settings. Structured reports decode
strictly; arbitrary command logs retain their raw evidence bytes. Package Git
attributes retain LF package and routed-reference text and unchanged binary
assets across OS checkouts, so
release parity remains an exact-byte comparison. Application documents retain
existing tracked-CRLF approval identities.

Windows host launching uses native executables or validated npm package entry
points through native Node, without evaluating batch/shell text. Processes join a
Windows Job Object before their initial thread resumes. Cleanup retains verified
member handles, terminates and waits, rescans descendants and confirms zero active
processes; failed or timed-out confirmation blocks replacement. Deterministic
transport fixtures establish process behavior, not signed-in model execution.
Native vendor `.exe` resolution is implemented and fixture-tested; the actual
installed Windows acceptance profile here is npm.

Gate and verify commands resolve against the repository the same way on Windows as
on POSIX. A relative command stays under the repository root, every directory on
its path resolves inside the repository, and the only file allowed to resolve
outside is a venv interpreter in `<venv>\Scripts` (any case) whose `<venv>` and
`pyvenv.cfg` both resolve inside it. A command without an extension, relative or
absolute, resolves through `PATHEXT` at that exact path, and a bare name is found
through `PATHEXT` on the `PATH`; either way the on-disk spelling (`python.exe`) is
the path that is hashed and launched, and the confinement rules apply to that file.

The native Claude profile requires Python 3.11+ available as `python3` and Claude
Code 2.1.295+ for mandatory launcher-failure blocking. DevFlow provisions neither
Python nor aliases. Live Claude dispatch must still prove that installed events
arrive in real sessions. Ordinary onboarding remains in the
[quick start](quick-start.md) and [primary setup guide](setup-and-usage.md).

## Reproduce the maintainer checks

`python scripts/run_platform_tests.py --output REPORT.json` runs a complete
non-fail-fast suite and records all failure/error IDs, counts, skips, OS/Python/Git
versions and encoding settings. Optional `--pattern` selects modules;
`--start-dir` selects an owned fixture directory for runner tests. Empty suites
fail. The ordinary CI jobs do not force UTF-8; dedicated Windows legacy checks
set their own validation environment. The full suite needs the development-only
test tool `pyflakes==3.4.0` installed (`python -m pip install pyflakes==3.4.0`).

`python scripts/verify_windows_install.py --source-root PACKAGE --codex-list CODEX.json --codex-cache CACHE --claude-list CLAUDE.json --output REPORT.json`
checks enabled actual installations, eleven skills, exact package identity,
startup (each host resolved as workers resolve it and started with their narrowed
environment), Codex RPC and installed hook scripts. Wrapped failures retain a bounded
underlying cause; a cleanup failure remains a failed gate. Disposable host
configurations must be outside the source package; regular user installations
are left unchanged. These are developer checks, not onboarding steps.

The [signed-in Windows acceptance procedure](examples/windows-host-acceptance.md)
specifies the missing environment, genuine approvals, live events, worker
interruption/cleanup, independent review and handoff evidence. Credentials were
not copied to CI and no paid model probes were submitted.

## Historical evidence

The older [421-test CI run](https://github.com/wgentil/devflow/actions/runs/37936398518)
at `c574eeb` and Claude 0.3.2 package checks describe that historical release.
They do not establish this candidate's compatibility. The first complete current
candidate run at `2a8e7df` retained all Windows failures; fixture/client encoding,
newline, NTFS mode-bit and exact package identity corrections followed. Its
reports remain in the evidence directory. The historical
[WSL2 plan](superpowers/plans/2026-10-08-wsl2-validation.md) and
[native Windows plan](superpowers/plans/2026-10-08-native-windows-port.md) retain
original planning scope; current results and missing host gates are above.

## Archive-backed storage checks

New-root helpers require standard-library SQLite and advertise storage formats
1/2 separately from logical schema 1. Existing legacy roots remain usable without
automatic conversion. The installed-package validator creates owned control roots
through each actual installed helper, verifies both formats, and runs the actual
installed Claude hook script suite against v1 and v2 fixtures. This validates
script/package behavior; signed-in model/event/worker acceptance remains a
separate gate. Platform reports must retain SQLite version, compile options and
effective durability settings before release acceptance.


The archive-storage candidate runs ordinary jobs on Ubuntu, macOS and Windows
with Python 3.11 and latest supported Python. CI fetches the frozen v0.3.15 tag for
actual old-helper refusal checks. Windows CP1252 jobs include storage, indexed
transactions, archived runs and typed records in addition to encoding fixtures.
The platform report measures SQLite version/build options and WAL/FULL,
foreign-key and busy-timeout settings on an owned database. These checks retain
the signed-in acceptance limitation described above.

SQLite initialization and backup reopen the owned database with non-truncating
write access before durability flush. Windows requires a write-capable handle
for [FlushFileBuffers](https://learn.microsoft.com/en-us/windows/win32/api/fileapi/nf-fileapi-flushfilebuffers).
The storage durability regressions preserve complete database content while
exercising that access rule; native installed-helper CI confirms the OS behavior.


Ordinary suites and Windows CP1252 suites run in independent jobs with separate
reports. The six ordinary jobs, two legacy Windows jobs and installed-host job
retain complete coverage without sharing one cumulative timeout. Report JSON
keeps every failure/error ID plus bounded head/tail traceback excerpts (64K
characters, with an explicit truncation flag), so diagnosis does not depend on a
subsequent job's logs surviving cancellation. The process exit status remains
nonzero for any failure, error or empty suite.


Windows mandatory byte locks also affect reads through other handles. Reservation
leases therefore use a byte beyond managed metadata reads, supported by
[MSVCRT locking beyond EOF](https://learn.microsoft.com/en-us/cpp/c-runtime-library/reference/locking).
Descriptors are version 2; reconciliation supports old/new lease locations and
never infers ownership from PID or age. Native tests read/hash live descriptors,
prove active owners cannot be reconciled, preserve empty/foreign descriptors,
and retry concurrent publication across fresh roots. Backup/recovery fixtures and
markers use explicit UTF-8 under CP1252. Name-surrogate reparse points follow the
[Windows reparse-tag contract](https://learn.microsoft.com/en-us/windows/win32/fileio/reparse-point-tags).
