"""Configured gate execution with durable attempt and result records."""
from workflow_lib.cli_input import cli_json_file
from pathlib import Path
from workflow_lib.storage_access import read_command, read_current, operation_lookup, read_history, read_entity
from uuid import uuid4
from .journal import add_journal_options, commit
from workflow_lib.hardening import verify_gate, repository_schedule, resolve_gate_runner
from workflow_lib.evidence import repository_fingerprint
from workflow_lib.gate_reports import normalize_contract
from workflow_lib.journal_domains import digest
from workflow_lib.limits import LIMITS, bound_error, effective_limit, limit_at
from workflow_lib.store import WorkflowError, unresolved_gate_runner
from workflow_lib.subprocess_env import gate_env, is_noop_command, minimal_env, resolve_command, runner_identity


def register_commands(parser):
    command = parser.add_parser('harden')
    command.add_argument('operation', choices=['configure','gate','schedule'])
    command.add_argument('--input')
    # AUT-11: configure again from the configuration the run already holds, recording the runners as they are now.
    command.add_argument('--reuse-run-config', metavar='RUN_ID')
    command.add_argument('--actor-id')  # with --reuse-run-config: who asked to record the current runners
    # Auto-repair's channel for env_allow values: a JSON object on stdin, never this process's environment.
    command.add_argument('--gate-env-stdin', action='store_true')
    add_journal_options(command)


def _read_gate_env(parsed):
    """The env_allow values sent as data on stdin (read once), or None."""
    if parsed.operation != 'gate' or not getattr(parsed, 'gate_env_stdin', False):
        return None
    import sys
    from workflow_lib.cli_input import cli_json
    raw = sys.stdin.read((1 << 20) + 1)
    values = cli_json(raw) if len(raw) <= 1 << 20 else None
    if not isinstance(values, dict):
        raise WorkflowError('INVALID_GATE_ENV', 'gate environment values must be one JSON object of strings')
    return values


def dispatch(parsed):
    parsed.gate_env = _read_gate_env(parsed)
    parsed.request_run_id = None
    result = _dispatch(parsed)
    if parsed.operation == 'gate':
        from workflow_lib.lifecycle_hooks import verification_projection
        result = verification_projection(Path(parsed.root), result)
    return _with_run_id(parsed, result)


def _with_run_id(parsed, result):
    """Task 27g F3: a gate or configure result names the run of its request, so its measurement belongs to that run."""
    run_id = getattr(parsed, 'request_run_id', None)
    if (parsed.operation in ('configure', 'gate') and isinstance(result, dict) and isinstance(run_id, str) and run_id
            and not result.get('run_id')):
        return {**result, 'run_id': run_id}
    return result


GATE_TIMEOUT = 'gate.timeout_seconds'


def _gate_timeouts(parsed, request):
    """Check each gate's ``timeout_seconds`` here, at the entry point, and say which value to record.

    A given value must be an integer from 1 to the hard bound (the effective value is the default for a gate that
    gives none, not a ceiling). A gate that gives none and whose effective value comes from a project setting or a
    run override records that value in the request, so replay never reads the settings again. The journal reducer
    keeps only the fixed 1 to 1,200 shape check. A malformed committed settings file refuses (SETTINGS_INVALID);
    settings that are unavailable or uncommitted leave the default."""
    repositories = {}
    if parsed.root:
        try:
            repositories = read_command(Path(parsed.root), parsed, family='harden', request=request)['data'].get('repositories', {})
        except WorkflowError:
            repositories = {}
    recorded = {}
    for identifier, config in request['gates'].items():
        location = repositories.get(config.get('repo_id'), {}).get('location')
        effective = limit_at(GATE_TIMEOUT, Path(location)) if location else effective_limit(GATE_TIMEOUT)
        if 'timeout_seconds' in config:
            value = config['timeout_seconds']
            if type(value) is not int or not 1 <= value <= LIMITS[GATE_TIMEOUT].hard_max:
                raise bound_error('INVALID_GATE_TIMEOUT', GATE_TIMEOUT, value, effective,
                                  f'timeout_seconds must be an integer from 1 through {LIMITS[GATE_TIMEOUT].hard_max}')
        elif effective['source'] != 'default':
            recorded[identifier] = effective['value']
    return recorded


def _gate_dry_check(parsed, request, repositories):
    """AUT-4: every gate's runner is resolved (never launched) before any journal write, and all problems come at once.

    A gate that gives a ``runner`` {which, sha256} pins it: a different current runner is GATE_RUNNER_HASH_DIFFERS.
    Without a pin the current runner is simply recorded, which is how a changed runner is accepted."""
    from workflow_lib.run_preflight import gate_problems, refuse_if_blocked, report
    gates = {}
    for identifier, config in request['gates'].items():
        location = repositories.get(config.get('repo_id'), {}).get('location')
        pin = config.get('runner') if isinstance(config.get('runner'), dict) else None
        gates[identifier] = {'command': config.get('command'), 'env_allow': config.get('env_allow'),
                             'location': location, 'runner': pin}
    problems = gate_problems(gates, {'root': parsed.root, 'run_id': request.get('run_id')})
    refuse_if_blocked(report(problems))


def _configure_runners(parsed, request, recorded=None):
    """Refuse no-op gates and record which command[0] resolves to and its sha256 (GATE-3).

    A command that does not resolve to a readable file is refused (GATE_RUNNER_UNRESOLVED); the shared append
    guard refuses any fresh configuration without a complete runner. An operation recorded before runner
    identities existed replays with its stored request.
    """
    for config in request['gates'].values():
        command = config.get('command')
        if isinstance(command, list) and command and all(isinstance(a, str) for a in command) and is_noop_command(command):
            raise WorkflowError('GATE_COMMAND_NOOP', 'A gate command must check something; true, : and exit 0 do not.',
                                {'command': command})
    recorded = recorded or {}

    def accepted(identifier, config):
        return {**config, 'timeout_seconds': recorded[identifier]} if identifier in recorded else config
    if not parsed.root or not getattr(parsed, 'operation_id_explicit', False):
        if parsed.root:  # without an operation ID there is no replay to compare: the full dry check still reports every problem
            repositories = read_command(Path(parsed.root), parsed, family='harden', request=request)['data'].get('repositories', {})
            _gate_dry_check(parsed, request, repositories)
        return {**request, 'gates': {identifier: accepted(identifier, config) for identifier, config in request['gates'].items()}}
    state = read_command(Path(parsed.root), parsed, family='harden', request=request)
    previous = state['operations'].get(parsed.operation_id)
    if previous is not None and previous['kind'] == 'domain.harden.configure':
        stored = previous['payload'].get('request', {})
        # The runner and a timeout the entry point recorded from the settings are not part of what the caller sent.
        given = {k: c for k, c in request['gates'].items()}
        bare = {**stored, 'gates': {k: {f: v for f, v in c.items()
                                        if f != 'runner' and not (f == 'timeout_seconds' and 'timeout_seconds' not in given.get(k, {}))}
                                    for k, c in stored.get('gates', {}).items()}}
        # A configure recorded before the retain flag existed compares without it.
        comparable = request if 'retain_unchanged_proofs' in stored else {k: v for k, v in request.items() if k != 'retain_unchanged_proofs'}
        if bare == comparable:
            return stored
    repositories = state['data'].get('repositories', {})
    if previous is None:
        _gate_dry_check(parsed, request, repositories)
    gates = {}
    for identifier, config in request['gates'].items():
        runner = {'which': None, 'sha256': None}
        location = repositories.get(config.get('repo_id'), {}).get('location')
        command = config.get('command')
        if location and isinstance(command, list) and command and isinstance(command[0], str):
            argv = resolve_command(command, Path(location), minimal_env(allow=config.get('env_allow')))
            try:
                identity = runner_identity(argv[0]) if argv is not None else None
            except OSError:
                identity = None
            if identity is not None:
                runner = {'which': identity['path'], 'sha256': identity['sha256']}
            elif previous is None:
                # Without an identity the gate would never be compared, so any later runner would pass.
                raise unresolved_gate_runner(identifier, command)
        gates[identifier] = {**accepted(identifier, config), 'runner': runner}
    return {**request, 'gates': gates}


def _reuse_run_config_request(parsed):
    """The configure request rebuilt from the configuration the run already holds, with every runner stripped.

    ``_configure_runners`` then records the runners as they resolve now, so a changed runner is accepted and a gate whose
    runner and configuration are unchanged keeps its proof. A run with no recorded configuration is refused."""
    run_id = parsed.reuse_run_config
    if not parsed.root:
        raise WorkflowError('CONTROL_ROOT_REQUIRED', '--reuse-run-config requires --root')
    actor = getattr(parsed, 'actor_id', None)
    if not isinstance(actor, str) or not actor.strip():
        raise WorkflowError('ACTOR_REQUIRED', 'Name the person who asks to record the current runners with --actor-id.',
                            {'run_id': run_id})
    state = read_command(Path(parsed.root), parsed, family='harden', request={'run_id': run_id})
    run = state['data'].get('runs', {}).get(run_id) or {}
    config = run.get('hardening_config')
    if not isinstance(config, dict) or not config:
        raise WorkflowError('REUSE_RUN_CONFIG_UNAVAILABLE',
                            f'Run {run_id} has no recorded hardening configuration to reuse; record one with harden configure --input.',
                            {'run_id': run_id})
    request = {'run_id': run_id, 'actor_id': actor,
               'gates': {identifier: {k: v for k, v in gate.items() if k != 'runner'} for identifier, gate in config.items()}}
    if run.get('verify_interpreter_allow') is not None:
        request['interpreter_allow'] = list(run['verify_interpreter_allow'])
    return request


def _without_runners(gates):
    return {identifier: {k: v for k, v in gate.items() if k != 'runner'} for identifier, gate in (gates or {}).items()
            if isinstance(gate, dict)}


def _require_gate_change_approval(parsed, request, *, reuse=False):
    """Task 27c F8: on an enforced run, a configuration after the first one whose config_hash differs needs a recorded
    human `gate-change` approval bound to the run and both hashes, whether it adds, loosens or removes gates. An identical
    configuration needs none, and neither does the AUT-11 `--reuse-run-config` re-pin while only the runner identities
    change (round 1 C1: a reuse that changes anything else, such as a timeout read from committed settings, needs the
    approval too). The request names the approval it uses (``gate_change``); the reducer checks the old hash is still
    current and consumes it (round 1 M1). Journals recorded before this rule carry no ``gate_change`` and replay unchanged."""
    if not parsed.root:
        return
    from workflow_lib.action_policy import enforcement_version
    from workflow_lib.human_approvals import approval_key, require_human_approval
    from workflow_lib.journal_domains import hardening_config_hash
    run_id = request.get('run_id')
    state = read_command(Path(parsed.root), parsed, family='harden', request={'run_id': run_id})
    previous = (state.get('operations') or {}).get(getattr(parsed, 'operation_id', None))
    if previous is not None and previous.get('kind') == 'domain.harden.configure':
        stored = (previous.get('payload') or {}).get('request') or {}
        for key in ('gate_change', 'expected_config_hash'):  # an exact retry carries what its first attempt checked
            if key in stored:
                request[key] = stored[key]
        return
    run = state['data'].get('runs', {}).get(run_id) or {}
    old = run.get('hardening_config_hash')
    if enforcement_version(run) is None or not isinstance(request.get('gates'), dict):
        return
    if not old:
        # Round 3 S2: the run's first configuration was checked against none; a first configure that commits after
        # another one is stale, and run again it needs the gate-change approval if it differs.
        request['expected_config_hash'] = None
        return
    # Round 2 R4: every configure after the first names the configuration it was checked against; the reducer refuses
    # it as stale if another configure (an approved change, say) landed in between.
    request['expected_config_hash'] = old
    new = hardening_config_hash(request['gates'], request.get('interpreter_allow'))
    if new == old:
        return
    if reuse and _without_runners(request['gates']) == _without_runners(run.get('hardening_config')) \
            and request.get('interpreter_allow') == run.get('verify_interpreter_allow'):
        return
    subject = {'run_id': run_id, 'old_config_hash': old, 'new_config_hash': new}
    require_human_approval(run, 'gate-change', subject)
    request['gate_change'] = {'approval_key': approval_key('gate-change', subject), **subject}


def _gate_runner_refusal(exc, state, run_id, gates, resolve_other):
    """GATE_RUNNER_CHANGED naming every gate of the run whose runner changed, the run and the state it was read at."""
    if exc.code != 'GATE_RUNNER_CHANGED':
        return exc
    changed = set(exc.details.get('gate_ids') or [])
    for identifier, config in gates.items():
        if identifier in changed:
            continue
        try:
            resolve_other(identifier, config)
        except WorkflowError as other:
            if other.code == 'GATE_RUNNER_CHANGED':
                changed.add(identifier)
        except (OSError, KeyError):  # an unreadable runner or an unregistered repository is reported when that gate runs
            pass
    exc.details = {**exc.details, 'gate_ids': sorted(changed), 'run_id': run_id, 'state_version': state['version']}
    return exc


def _dispatch(parsed):
    parsed.reuse_run_config = getattr(parsed, 'reuse_run_config', None)  # a namespace built without the option
    if getattr(parsed, 'actor_id', None) is not None and not (parsed.operation == 'configure' and parsed.reuse_run_config is not None):
        raise WorkflowError('INVALID_ARGUMENTS', '--actor-id belongs to harden configure --reuse-run-config; '
                            'with --input the actor is named in the input file, and a gate run records none')
    if parsed.operation != 'configure' and parsed.reuse_run_config is not None:
        raise WorkflowError('INVALID_ARGUMENTS', '--reuse-run-config belongs to harden configure')
    if parsed.operation == 'configure':
        if (getattr(parsed, 'input', None) is None) == (parsed.reuse_run_config is None):
            raise WorkflowError('INVALID_ARGUMENTS', 'harden configure takes exactly one of --input and --reuse-run-config')
    elif getattr(parsed, 'input', None) is None:
        raise WorkflowError('INVALID_ARGUMENTS', f'harden {parsed.operation} requires --input')
    request = _reuse_run_config_request(parsed) if parsed.reuse_run_config is not None else cli_json_file(parsed.input)
    parsed.request_run_id = request.get('run_id') if isinstance(request, dict) else None
    if parsed.operation == 'schedule':
        return repository_schedule(request['plan'], request['repositories'])
    if parsed.operation == 'configure':
        request['retain_unchanged_proofs'] = True
        request['gates'] = {identifier: {**config, 'contract': normalize_contract(config)}
                            for identifier, config in request['gates'].items()}
        request = _configure_runners(parsed, request, _gate_timeouts(parsed, request))
        _require_gate_change_approval(parsed, request, reuse=parsed.reuse_run_config is not None)
        return commit(parsed, 'domain.harden.configure', request)
    if not parsed.root or not parsed.operation_id_explicit:
        raise WorkflowError('OPERATION_ID_REQUIRED', 'gate execution requires --root and --operation-id')
    state = read_command(Path(parsed.root), parsed, family='harden', request=request)
    previous = state['operations'].get(parsed.operation_id)
    if previous is not None:
        stored = previous['payload'].get('request', {})
        if previous['kind'] != 'domain.harden.record' or stored.get('execution') != request:
            raise WorkflowError('OPERATION_CONFLICT', 'gate operation ID belongs to another request')
        return {**state['data']['domain_receipts'][parsed.operation_id], 'replayed': True, 'state_version': state['version']}
    supplied = getattr(parsed, 'gate_env', None)
    supplied_config = (state['data'].get('runs', {}).get(request.get('run_id'), {}).get('hardening_config', {})
                       .get(request.get('gate_id')))
    if supplied and supplied_config is not None:
        # Refused before any claim or start record: only names on the gate's env_allow may be supplied.
        # An unconfigured gate skips this check so GATE_NOT_CONFIGURED is reported below.
        gate_env(supplied_config.get('env_allow'), supplied)
    from workflow_lib.review_policy import review_version
    from workflow_lib.tool_execution import CURRENT_TOOL,execution
    subject=state['data'].get('runs',{}).get(request.get('run_id'),{})
    if review_version(subject)==1 and CURRENT_TOOL.get() is None:
        with execution(Path(parsed.root),request['run_id'],None,parsed.operation_id,gate_id=request['gate_id'],expected_version=parsed.expected_version) as tool:
            parsed.expected_version=tool['claim_version']
            result=_dispatch(parsed);tool['result']=result.get('proof',result)
            return result
    start_id = parsed.operation_id + ':start'
    if start_id in state['operations']:
        raise WorkflowError('EXECUTION_INTERRUPTED', 'gate execution was interrupted; use a new operation ID for fresh evidence')
    run = state['data'].get('runs', {}).get(request.get('run_id'), {})
    config = run.get('hardening_config', {}).get(request.get('gate_id'))
    if config is None:
        raise WorkflowError('GATE_NOT_CONFIGURED', 'record the gate configuration before running it')
    repo = Path(state['data']['repositories'][config['repo_id']]['location'])
    contract = normalize_contract(config)
    contract_hash = digest(contract)
    # The gate's only lookup; verify_gate executes, hashes and records this argv without resolving the name again.
    def other_gate(identifier, other):
        location = Path(state['data']['repositories'][other['repo_id']]['location'])
        resolve_gate_runner(location, other['command'], other.get('env_allow'), other.get('runner'), None, gate_id=identifier)
    try:
        argv = resolve_gate_runner(repo, config['command'], config.get('env_allow'), config.get('runner'), supplied, gate_id=request['gate_id'])
    except WorkflowError as exc:
        raise _gate_runner_refusal(exc, state, request['run_id'], run.get('hardening_config', {}), other_gate)
    # Resolved before the start record, so settings that cannot be read refuse here and strand nothing.
    timeout_seconds = config.get('timeout_seconds')
    if timeout_seconds is None:
        timeout_seconds = limit_at(GATE_TIMEOUT, repo)['value']
    fingerprint = repository_fingerprint(repo)
    token = uuid4().hex
    original_id = parsed.operation_id
    parsed.operation_id = start_id
    parsed.expected_version = state['version'] if parsed.expected_version is None else parsed.expected_version
    started = commit(parsed, 'domain.harden.started', {'run_id': request['run_id'], 'gate_id': request['gate_id'],
                    'token': token, 'config_hash': run['hardening_config_hash'], 'contract_hash': contract_hash,
                    'repository_fingerprint': fingerprint})
    if started['replayed']:
        raise WorkflowError('EXECUTION_INTERRUPTED', 'another process reserved this gate execution')
    try:
        proof = verify_gate(repo, request['run_id'], request['gate_id'], config['command'], contract, artifacts_root=Path(parsed.root), timeout_seconds=timeout_seconds, env_allow=config.get('env_allow'), expected_runner=config.get('runner'), resolved=argv, env_values=supplied)
    except WorkflowError as exc:
        raise _gate_runner_refusal(exc, state, request['run_id'], run.get('hardening_config', {}), other_gate)
    proof['argv'] = config['command']
    # AUT-11: harden configure keeps this proof only while the gate's whole configuration is still this one.
    proof['gate_config_hash'] = digest(config)
    proof['contract_hash'] = contract_hash
    if review_version(run)==1:
        from workflow_lib.tool_execution import proof_context
        current=read_current(Path(parsed.root),run_id=request['run_id'])['data']['runs'][request['run_id']]
        proof.update(proof_context(current))
        from workflow_lib.implementation_contracts import contract_binding
        proof['contract_binding']=contract_binding(current,{'role':'branch'})
    if proof['passed'] and repository_fingerprint(repo) != fingerprint:
        proof.update(passed=False, failure='STALE_CONFIGURATION')
    parsed.operation_id = original_id
    # No live data is re-read during journal recovery; execution happened above.
    parsed.expected_version = read_command(Path(parsed.root), parsed, family='harden', request=request)['version']
    return commit(parsed, 'domain.harden.record', {'run_id': request['run_id'], 'gate_id': request['gate_id'],
                  'token': token, 'config_hash': run['hardening_config_hash'], 'proof': proof, 'execution': request})
