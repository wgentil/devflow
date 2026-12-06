"""AUT-4: every verification prerequisite is checked in one pass, before item work starts.

``preflight`` reports, for all items and gates at once, what RED and GREEN will need: the declared verification inputs
and targets, an optional declared ``verification_command`` (argv binding, inline-interpreter refusal, ``env_allow``,
runner report format), each configured gate's runner and the protected paths' commit state. Every problem carries an
exact recovery. Nothing here launches a gate command; the one dry invocation applies to a declared
``verification_command`` only, with the minimal environment and the effective ``build.verify_timeout_seconds``.
"""
from __future__ import annotations

import json
import subprocess
import xml.etree.ElementTree as ET
from pathlib import Path

from .store import WorkflowError, unresolved_gate_runner

PROBLEM_CODES = frozenset({'VERIFICATION_DECLARATION_MISSING', 'VERIFY_ARGV_UNBOUND', 'VERIFY_INTERPRETER_FORBIDDEN',
                           'ENV_ALLOW_INVALID', 'GATE_RUNNER_UNRESOLVED', 'GATE_RUNNER_HASH_DIFFERS',
                           'PROTECTED_PATHS_UNCOMMITTED', 'RUNNER_REPORT_UNSTRUCTURED'})
# Task 27h (ruling HA1): an enforced run's declared argv naming a file outside the repository; the capture refuses it too.
ARGV_PROBLEM_CODES = frozenset({'VERIFY_ARGV_OUTSIDE_REPOSITORY'})
WARNINGS = frozenset({'RUNNER_REPORT_UNSTRUCTURED'})
REPORT_DOC = 'skills/build-work/GUIDE.md#runner-report-formats'
RUNNER_DOC = 'skills/build-work/REFERENCE.md#runner-reports-and-executable-failures'
REPORT_FORMATS = ('json', 'junit')
VERIFY_TIMEOUT = 'build.verify_timeout_seconds'
PARTS = ('items', 'gates', 'protected')


def missing_declarations(item: dict, extension: dict | None = None) -> list[str]:
    """The verification declarations a code item lacks (an empty list or a non-list counts as missing).

    An admitted test extension supplies the item's own missing test files and target IDs."""
    if not isinstance(item, dict) or item.get('kind') != 'code':
        return []
    extra = {'verification_inputs': list((extension or {}).get('input_bindings') or []),
             'verification_target_ids': list((extension or {}).get('target_ids') or [])}
    return [name for name in ('verification_inputs', 'verification_target_ids')
            if not (isinstance(item.get(name), list) and item[name]
                    and all(isinstance(value, str) and value for value in item[name])) and not extra[name]]


def classify_report(text: str, governing_receipt: dict | None = None) -> str:
    """'v2', 'junit-markers' or 'unstructured' for a runner's stdout.

    v2: the ``devflow-test-report-v2`` schema, every failed row carrying a ``failure_phase``. JUnit: a parseable
    testsuite whose ``<failure>`` cases all match a shipped or governing assertion marker. A green suite of either
    format is structured: the format is classified, not the outcome."""
    try:
        value = json.loads(text)
    except ValueError:
        value = None
    if isinstance(value, dict) and value.get('schema') == 'devflow-test-report-v2' and isinstance(value.get('tests'), list):
        rows = [row for row in value['tests'] if isinstance(row, dict)]
        failing = [row for row in rows if row.get('outcome') in ('failed', 'error')]
        return 'v2' if len(rows) == len(value['tests']) and all(isinstance(row.get('failure_phase'), str) and row['failure_phase']
                                                               for row in failing) else 'unstructured'
    try:
        root = ET.fromstring(text)
        if root.tag not in ('testsuite', 'testsuites') or not root.findall('.//testcase'):
            return 'unstructured'
        from .junit_reports import failure_phases
        phases = failure_phases(text, governing_receipt)
        for case in root.findall('.//testcase'):
            identity = '.'.join(part for part in (case.get('classname'), case.get('name')) if part)
            if case.find('error') is None and case.find('failure') is not None and phases.get(identity) != 'test-assertion':
                return 'unstructured'
        return 'junit-markers'
    except (ET.ParseError, WorkflowError, ValueError, OSError):
        return 'unstructured'


def dry_runner_report(argv: list[str], repo: Path, env_allow: list[str] | None, *, run: dict | None = None,
                      governing_receipt: dict | None = None) -> str:
    """One dry invocation of the declared command with no targets added: 'v2', 'junit-markers' or 'unstructured'.

    The environment is the minimal one plus ``env_allow``; the timeout is the effective ``build.verify_timeout_seconds``.
    A command that cannot be resolved, launched or finished in time, or whose output is neither format, is 'unstructured'."""
    from .limits import limit_at
    from .subprocess_env import minimal_env, resolve_command
    repo = Path(repo)
    try:
        env = minimal_env(allow=env_allow)
        resolved = resolve_command(list(argv), repo, env)
        if resolved is None:
            return 'unstructured'
        timeout = limit_at(VERIFY_TIMEOUT, repo, run=run, lenient=True)['value']
        completed = subprocess.run(resolved, cwd=repo, capture_output=True, env=env, stdin=subprocess.DEVNULL,
                                   timeout=timeout, check=False)
        text = completed.stdout.decode('utf-8', 'replace')
    except (OSError, subprocess.SubprocessError, WorkflowError, ValueError):
        return 'unstructured'
    return classify_report(text, governing_receipt)


def interpreter_locator(argv: list[str], repo: Path, env: dict):
    """The ``resolve`` callback build verify gives ``refuse_inline_interpreter``: where a program name points, for detection
    only. The command's own program is the selection ``resolve_command`` made, so a venv-linked shell is seen as a shell."""
    import os
    from .subprocess_env import launch_executable, resolve_command
    resolved = resolve_command(list(argv), repo, env)
    executable = launch_executable(resolved) if resolved is not None else None

    def locate(name: str) -> str | None:
        if executable is not None and name == argv[0]:
            return executable
        if os.path.isabs(name) or '/' in name or os.sep in name:
            return str(repo / name)
        return (resolve_command([name], repo, env) or [None])[0]
    return locate


def _problem(code: str, ref: dict, detail: str, context: dict, **extra) -> dict:
    from .recovery import fill, recovery_for
    details = {**ref, **extra}
    entries = fill(recovery_for(code, details, {**context, **ref}), {**context, **ref})
    return {'code': code, **ref, 'detail': detail, **extra, 'severity': 'warn' if code in WARNINGS else 'block',
            'recovery': entries}


def _location(run: dict, data: dict, repo_id) -> Path | None:
    for source in (run.get('repositories'), data.get('repositories')):
        location = ((source or {}).get(repo_id) or {}).get('location')
        if location:
            return Path(location)
    return None


def _item_location(run: dict, data: dict, item: dict) -> Path | None:
    location = _location(run, data, item.get('repo_id'))
    if location is None:
        repositories = {**(data.get('repositories') or {}), **(run.get('repositories') or {})}
        if len(repositories) == 1:
            location = _location(run, data, next(iter(repositories)))
    return location


def _extension(run: dict, item: dict) -> dict | None:
    """The item's admitted test extension when it is still valid for the current attempt and authority (read from run state)."""
    if not (run.get('test_extensions') or {}).get(item.get('id')):
        return None
    from .test_extensions import current_extension
    try:
        return current_extension(run, item)
    except WorkflowError:
        return None


def item_problems(data: dict, run: dict, context: dict) -> list[dict]:
    from .action_policy import enforcement_version
    from .evidence import bind_argv_inputs, refuse_inline_interpreter
    from .subprocess_env import minimal_env, validate_env_allow
    problems = []
    reports = {}  # one dry run per distinct command
    for item in (run.get('plan') or {}).get('work_items', []):
        ref = {'item_id': item['id']}
        extension = _extension(run, item)
        missing = missing_declarations(item, extension) if enforcement_version(run) is not None else []  # only under a policy that needs them
        if missing:
            problems.append(_problem('VERIFICATION_DECLARATION_MISSING', ref,
                                     f"Work item {item['id']} must declare {' and '.join(missing)}.", context, missing=missing))
        declared = item.get('verification_command')
        if declared is None:
            continue
        argv = declared.get('argv') if isinstance(declared, dict) else None
        if not isinstance(argv, list) or not argv or any(not isinstance(a, str) for a in argv):
            problems.append(_problem('VERIFY_ARGV_UNBOUND', ref,
                                     f"Work item {item['id']} verification_command needs an argv list of strings.", context,
                                     unbound_test_paths=list(item.get('verification_inputs') or [])))
            continue
        env_allow = declared.get('env_allow')
        faults = 0
        try:
            if 'env_allow' not in declared:
                raise WorkflowError('INVALID_GATE_ENV_ALLOW', 'verification_command declares no env_allow (use [] for none)')
            validate_env_allow(env_allow)
        except WorkflowError as exc:
            faults += 1
            problems.append(_problem('ENV_ALLOW_INVALID', ref, f"Work item {item['id']}: {exc.message}.", context,
                                     **({'reason': 'missing'} if 'env_allow' not in declared else {}), env_allow=env_allow if isinstance(env_allow, (list, str, int, type(None))) else str(env_allow)))
            env_allow = []
        if declared.get('report_format', 'json') not in REPORT_FORMATS:
            faults += 1
            problems.append(_problem('ENV_ALLOW_INVALID', ref,
                                     f"Work item {item['id']}: report_format must be one of {list(REPORT_FORMATS)}.", context,
                                     field='report_format'))
        location = _item_location(run, data, item)
        try:
            locate = None
            if location is not None:
                try:
                    locate = interpreter_locator(argv, location, minimal_env(allow=env_allow))
                except (OSError, WorkflowError):
                    locate = None
            refuse_inline_interpreter(argv, run.get('verify_interpreter_allow'), locate)
        except WorkflowError as exc:
            faults += 1
            problems.append(_problem('VERIFY_INTERPRETER_FORBIDDEN', ref, f"Work item {item['id']}: {exc.message}", context,
                                     interpreter=exc.details.get('interpreter')))
        # Task 27d W4-F1: an admitted extension's inputs are declared test paths too, so the declared argv binds them.
        inputs = [name for name in item.get('verification_inputs') or [] if isinstance(name, str)]
        inputs += sorted(set((extension or {}).get('input_bindings') or {}) - set(inputs))
        contents = {}
        for name in inputs:  # a test file is written at RED, so a missing one binds as empty
            try:
                contents[name] = (location / name).read_bytes() if location else b''
            except OSError:
                contents[name] = b''
        bound_argv = argv
        if (extension or {}).get('requested_by_finding'):  # task 27i (M5-F2): the added files bind as trailing tokens
            from .requested_lineage import requested_trailing_files
            bound_argv = list(argv) + [name for name in requested_trailing_files(run, item, inputs)
                                       if not name.startswith('-') and name not in argv]
        try:
            bind_argv_inputs(bound_argv, inputs, contents, repo=location)
        except WorkflowError as exc:
            faults += 1
            problems.append(_problem('VERIFY_ARGV_UNBOUND', ref, f"Work item {item['id']}: {exc.message}", context,
                                     unbound_test_paths=exc.details.get('unbound_test_paths', [])))
        if location is not None and enforcement_version(run) is not None:
            from .evidence import argv_file_hashes  # task 27h (HA1): the capture refuses the same argv
            try:
                argv_file_hashes(argv, location, inputs)
            except WorkflowError as exc:
                faults += 1
                problems.append(_problem(exc.code, ref, f"Work item {item['id']}: {exc.message}", context,
                                         paths=exc.details.get('paths', [])))
        if faults or location is None:
            continue
        key = (tuple(argv), tuple(env_allow), str(location))
        if key not in reports:
            reports[key] = dry_runner_report(argv, location, env_allow, run=run,
                                             governing_receipt=data.get('governing_input_receipt'))
        if reports[key] == 'unstructured':
            problems.append(_problem('RUNNER_REPORT_UNSTRUCTURED', ref,
                                     f"A dry run of work item {item['id']}'s verification_command emitted neither "
                                     'devflow-test-report-v2 rows with failure_phase nor JUnit failures matching the '
                                     f'assertion markers. See {REPORT_DOC} (runner requirements: {RUNNER_DOC}).', context, doc=REPORT_DOC))
    return problems


def gate_problems(gates: dict, context: dict) -> list[dict]:
    """Resolve each gate's runner (never launching it) and compare it with the expected identity.

    ``gates`` maps a gate ID to {'command', 'env_allow', 'location', 'runner'}; ``runner`` is the expected
    {'which', 'sha256'} (a configuration recorded without one is never compared)."""
    from .hardening import check_gate_runner
    from .subprocess_env import minimal_env, resolve_command, validate_env_allow
    problems = []
    for gate_id, config in sorted(gates.items()):
        ref = {'gate_id': gate_id}
        command = config.get('command')
        location = config.get('location')
        if not (isinstance(command, list) and command and all(isinstance(a, str) for a in command)):
            continue
        argv = None
        if config.get('env_allow') is not None:
            try:
                validate_env_allow(config['env_allow'])
            except WorkflowError:
                continue  # the configuration's own validation refuses an invalid env_allow
        if location is not None:
            try:
                argv = resolve_command(command, Path(location), minimal_env(allow=config.get('env_allow')))
            except WorkflowError:
                argv = None
        if argv is None:
            problems.append(_problem('GATE_RUNNER_UNRESOLVED', ref, unresolved_gate_runner(gate_id, command).message,
                                     context, command=command))
            continue
        try:
            identity = check_gate_runner(argv, config.get('runner'))
        except WorkflowError as exc:
            problems.append(_problem('GATE_RUNNER_HASH_DIFFERS', ref, f'Gate {gate_id}: {exc.message}', context,
                                     configured=exc.details.get('configured'), current=exc.details.get('current')))
            continue
        if identity is None:
            problems.append(_problem('GATE_RUNNER_UNRESOLVED', ref,
                                     unresolved_gate_runner(gate_id, command, f"resolves to '{argv[0]}', which cannot be read").message,
                                     context, command=command))
    return problems


def run_gate_problems(data: dict, run: dict, context: dict) -> list[dict]:
    gates = {}
    for gate_id, config in (run.get('hardening_config') or {}).items():
        location = _location(run, data, config.get('repo_id'))
        gates[gate_id] = {'command': config.get('command'), 'env_allow': config.get('env_allow'),
                          'location': location, 'runner': config.get('runner')}
    return gate_problems(gates, context)


def uncommitted_paths(repo: Path, paths: list[str]) -> list[str]:
    """The listed repository paths with staged, unstaged or untracked changes, in sorted order.

    Fails closed: git that cannot run or answer is PROTECTION_OBSERVATION_FAILED, never "nothing changed"."""
    from .subprocess_env import minimal_env
    if not paths:
        return []
    try:
        result = subprocess.run(['git', '--literal-pathspecs', '-c', 'core.fsmonitor=false', 'status', '--porcelain', '-z',
                                 '--untracked-files=all', '--', *paths], cwd=repo, capture_output=True, check=False,
                                env=minimal_env())
    except OSError as exc:
        raise WorkflowError('PROTECTION_OBSERVATION_FAILED', f'git could not run in {repo}: {exc}') from exc
    if result.returncode:
        raise WorkflowError('PROTECTION_OBSERVATION_FAILED',
                            'git status failed: ' + result.stderr.decode('utf-8', 'replace').strip())
    tokens = [t.decode('utf-8', 'replace') for t in result.stdout.split(b'\0') if t]
    changed, index = set(), 0
    while index < len(tokens):
        token = tokens[index]
        index += 1
        if len(token) > 3:
            changed.add(token[3:])
            if token[0] in 'RC' or token[1] in 'RC':
                index += 1  # the original path of a rename or copy
    wanted = {Path(p).as_posix() for p in paths}
    return sorted(name for name in changed if name in wanted or any(name.startswith(p.rstrip('/') + '/') for p in wanted))


def protected_problem(repo_id, repo: Path, paths: list[str], context: dict, *, stage: str) -> dict | None:
    """``stage`` is where the refusal comes from: 'before-protection' (protect-inventory) or 'after-protection' (run next,
    run preflight); the recovery differs."""
    try:
        dirty = uncommitted_paths(repo, paths)
    except WorkflowError as exc:
        return _problem('PROTECTED_PATHS_UNCOMMITTED', {'repo_id': repo_id},
                        f'Cannot tell whether the protected paths are committed ({exc.message}); '
                        'treating them as uncommitted.', context, paths=sorted(paths), stage=stage, reason='unobservable')
    if not dirty:
        return None
    return _problem('PROTECTED_PATHS_UNCOMMITTED', {'repo_id': repo_id},
                    f'Commit these protected paths before item work: {", ".join(dirty)}.', context, paths=dirty, stage=stage)


def protected_problems(data: dict, run: dict, context: dict) -> list[dict]:
    problems = []
    for repo_id, protection in sorted((run.get('protected_inventories') or {}).items()):
        location = _location(run, data, repo_id)
        paths = ((protection or {}).get('inventory') or {}).get('paths')
        if location is None or not isinstance(paths, list):
            continue
        problem = protected_problem(repo_id, location, [p for p in paths if isinstance(p, str)], context, stage='after-protection')
        if problem:
            problems.append(problem)
    return problems


def effect_limits_pending(root: Path, run: dict) -> dict | None:
    """The pending human step of an enforced run without finite effect limits (AUT-4), or None.

    It is reported beside the preflight report (``effect_limits_pending`` in the ``run start`` and ``run preflight``
    results), not inside it: effect limits gate worker dispatch, not item verification, so they never turn the
    preflight status to warn or block."""
    from .action_policy import enforcement_version
    from .effect_claims import validate_effect_policy
    if enforcement_version(run) is None:
        return None
    try:
        validate_effect_policy(run.get('effect_policy'))
        return None
    except WorkflowError:
        pass
    problem = _problem('EFFECT_LIMITS_MISSING', {'run_id': run.get('id')},
                       'Set finite effect limits (max_attempts, max_estimated_cost, max_elapsed_ms) before any worker is '
                       'dispatched; configuring them is a per-run human approval.', {'root': str(root), 'run_id': run.get('id')})
    return {**problem, 'severity': 'pending-human'}


COMMIT_REQUIREMENT = ('Every path of the protected inventory, the approved spec pair included, must be committed: commit '
                      'before protect-inventory (it refuses PROTECTED_PATHS_UNCOMMITTED otherwise). enforcement '
                      'inventory-hash names any path still uncommitted.')


def protection_inventory_pending(root: Path, data: dict, run: dict) -> list[dict]:
    """Task 27c F1c (AUT-4): each repository of an enforced run with no protected inventory yet, as a pending human step.

    Extend-tests, RED and GREEN refuse PROTECTION_INVENTORY_REQUIRED without one, and declaring it is the person's
    authorization (`enforcement protect-inventory`), so run start and run preflight name it beside the report, never
    inside it, like ``effect_limits_pending``."""
    from .action_policy import enforcement_version
    if enforcement_version(run) is None:
        return []
    repositories = set(run.get('repositories') or {}) | {i.get('repo_id') for i in (run.get('plan') or {}).get('work_items', [])
                                                         if isinstance(i, dict) and i.get('repo_id')}
    declared = set(run.get('protected_inventories') or {})
    context = {'root': str(root), 'run_id': run.get('id')}
    return [{**_problem('PROTECTION_INVENTORY_REQUIRED', {'repo_id': repo_id},
                        f'Repository {repo_id} has no protected inventory: the person authorizes the exact governing '
                        'inventory with enforcement protect-inventory before extend-tests, RED or GREEN.', context),
             'severity': 'pending-human',
             # Task 27j item 4: protect-inventory refuses PROTECTED_PATHS_UNCOMMITTED otherwise; said here, first.
             'commit_requirement': COMMIT_REQUIREMENT,
             # Task 27i (P-F1): the read-only command that prints the inventory hash the person authorizes.
             'inventory_hash_argv': ['enforcement', 'inventory-hash', '--root', str(root), '--input', '<inventory-request.json>']}
            for repo_id in sorted(r for r in repositories if isinstance(r, str)) if repo_id not in declared]


def verification_command_advisories(root: Path, run: dict) -> list[dict]:
    """Task 27c F1 (AUT-4 AC2): an enforced code item with no verification_command gets no runner dry run, so nothing
    shows before RED that its runner can prove an assertion failure. Reported beside the preflight report as a warning."""
    from .action_policy import enforcement_version
    if enforcement_version(run) is None:
        return []
    context = {'root': str(root), 'run_id': run.get('id')}
    return [{**_problem('VERIFICATION_COMMAND_UNDECLARED', {'item_id': item['id']},
                        f"Work item {item['id']} declares no verification_command, so no dry run checked its runner. RED needs a "
                        f'runner that emits devflow-test-report-v2 rows with failure_phase, or JUnit assertion markers; see {REPORT_DOC}.',
                        context, doc=REPORT_DOC), 'severity': 'warn'}
            for item in (run.get('plan') or {}).get('work_items', [])
            if isinstance(item, dict) and item.get('kind') == 'code' and item.get('verification_command') is None]


GOVERNING_NOTE = 'no governing inputs (project-only)'


def governing_inputs_advisory(run: dict) -> dict | None:
    """Task 27i-2 (CX4-O1, ruling IB4): a run started with no governing inputs (its governing digest is null) applies no
    organization or project policy documents. That is allowed; the run start says so, and nothing refuses."""
    if not isinstance(run, dict) or 'governing_digest' not in run or run['governing_digest'] is not None:
        return None
    return {'code': 'GOVERNING_INPUTS_ABSENT', 'severity': 'info', 'run_id': run.get('id'),
            'detail': 'This run has ' + GOVERNING_NOTE + ': no governing documents apply to it. That is allowed. To apply '
                      'organization or project policy, resolve and approve governing documents (project-context), '
                      'validate the plan again and start a new run.',
            'doc': 'skills/project-context/GUIDE.md#git-backed-governing-documents'}


def report(problems: list[dict]) -> dict:
    blocking = any(p['severity'] == 'block' for p in problems)
    return {'status': 'block' if blocking else 'warn' if problems else 'ok', 'problems': problems}


def preflight(root: Path, data: dict, run: dict, *, parts: tuple[str, ...] = PARTS) -> dict:
    """Every item, gate and protected path of ``run`` in one pass. ``parts`` selects 'items', 'gates' and 'protected'."""
    context = {'root': str(root), 'run_id': run.get('id')}
    problems = []
    if 'items' in parts:
        problems += item_problems(data, run, context)
    if 'gates' in parts:
        problems += run_gate_problems(data, run, context)
    if 'protected' in parts:
        problems += protected_problems(data, run, context)
    return report(problems)


def refuse_if_blocked(result: dict) -> None:
    """Raise the refusal for a blocking report: the first problem's code, every problem and recovery in the details."""
    blocking = [p for p in result['problems'] if p['severity'] == 'block']
    if not blocking:
        return
    from .recovery import cap
    recovery = cap([entry for problem in blocking for entry in problem['recovery']], {'run_id': blocking[0].get('run_id')})
    first = blocking[0]
    raise WorkflowError(first['code'], first['detail'],
                        {'status': 'block', 'problems': result['problems'], 'recovery': recovery,
                         **{k: first[k] for k in ('item_id', 'gate_id', 'repo_id', 'paths') if k in first}})


def declared_report_warnings(project: Path) -> list[dict]:
    """RUNNER_REPORT_UNSTRUCTURED warnings for the ``verification_command``s declared in the project's ``docs/plans/*.json``.

    ``setup ground-check`` adds these to its report. A plan file that cannot be read or has no declared command is skipped;
    a command that fails the declared-command checks is left to plan validation and run start."""
    from .evidence import refuse_inline_interpreter
    from .subprocess_env import minimal_env, validate_env_allow
    project = Path(project)
    warnings = []
    for path in sorted((project / 'docs' / 'plans').glob('*.json')):
        try:
            plan = json.loads(path.read_text(encoding='utf-8'))
        except (OSError, UnicodeError, ValueError):
            continue
        for item in (plan.get('work_items') if isinstance(plan, dict) else None) or []:
            declared = item.get('verification_command') if isinstance(item, dict) else None
            argv = declared.get('argv') if isinstance(declared, dict) else None
            if not (isinstance(argv, list) and argv and all(isinstance(a, str) for a in argv)):
                continue
            try:
                allow = validate_env_allow(declared.get('env_allow', []))
                refuse_inline_interpreter(argv, None, interpreter_locator(argv, project, minimal_env(allow=allow)))
            except (OSError, WorkflowError):
                continue
            if dry_runner_report(argv, project, allow) == 'unstructured':
                relative = path.relative_to(project).as_posix()
                warnings.append({'code': 'RUNNER_REPORT_UNSTRUCTURED', 'item_id': item.get('id'), 'plan': relative,
                                 'severity': 'warn', 'doc': REPORT_DOC,
                                 'detail': f"A dry run of {item.get('id')}'s verification_command emitted neither "
                                           'devflow-test-report-v2 rows with failure_phase nor JUnit failures matching the '
                                           f'assertion markers. See {REPORT_DOC} (runner requirements: {RUNNER_DOC}).'})
    return warnings
