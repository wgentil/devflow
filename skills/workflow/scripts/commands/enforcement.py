"""Explicit enforcement adoption and read-only policy diagnostics."""
from workflow_lib.cli_input import cli_json_file
from pathlib import Path
from .journal import add_journal_options, commit
from workflow_lib.action_policy import subject_decision
from workflow_lib.storage_access import read_current
from workflow_lib.store import WorkflowError


def register_commands(parser):
    group = parser.add_parser('enforcement')
    actions = group.add_subparsers(dest='enforcement_command', required=True)
    for name in ('decide', 'adopt', 'question', 'answer', 'propose-fix', 'close-finding', 'close-canonical', 'import-finding', 'consolidate-findings', 'split-findings', 'finding-disposition', 'configure-effects', 'extend-effects', 'claim', 'effect-transition', 'observe-source', 'protect-inventory', 'reconcile-tool', 'propose-protected-change', 'approve-protected-change'):
        command = actions.add_parser(name)
        add_journal_options(command)
        command.add_argument('--input', required=True)
        if name == 'import-finding':
            command.add_argument('--source-root', required=True)
    for name in ('session-verify','session-prepare','session-review','session-complete','session-protect-inventory','session-reconcile'):
        command=actions.add_parser(name)
        command.add_argument('--session',required=True)
        command.add_argument('--operation-id',required=True)
        if name in {'session-verify','session-review','session-protect-inventory','session-reconcile'}:command.add_argument('--input',required=True)
    # Task 27i (P-F1, ruling IA5): read-only; prints the canonical protect-inventory and its hash, so a host never imports
    # workflow_lib to compute the authorization it shows the person.
    command = actions.add_parser('inventory-hash')
    command.add_argument('--root', required=True)
    command.add_argument('--input', required=True)
    for name in ('session-init', 'session-event', 'session-status'):
        command = actions.add_parser(name)
        command.add_argument('--session', required=True)
        if name != 'session-status': command.add_argument('--input', required=True)
        if name == 'session-event':
            command.add_argument('--operation-id', required=True)
            command.add_argument('--expected-version', required=True, type=int)


def import_root_preflight(parsed):
    """Refuse an overlapping import before run.py's binding read or any root access, and return the
    request read exactly once, after its location was checked against both roots."""
    from workflow_lib.finding_import import normalize_root, require_distinct_roots, require_input_outside
    if not getattr(parsed, 'root', None): raise WorkflowError('CONTROL_ROOT_REQUIRED', 'mutations require --root')
    parsed.root = str(normalize_root(parsed.root))
    source = getattr(parsed, 'source_root', None)
    if not isinstance(source, str) or not Path(source).is_absolute():
        raise WorkflowError('FINDING_IMPORT_BLOCKED', 'An absolute --source-root naming the bound source is required.')
    require_distinct_roots(parsed.root, {'source_root': source})
    request_path = normalize_root(parsed.input)  # Resolved once (~ expanded); this exact path is checked and opened.
    parsed.input = str(request_path)
    require_input_outside(request_path, parsed.root, source)  # Both roots are known before the request file is opened.
    request = cli_json_file(request_path)
    record = request.get('record') if isinstance(request, dict) else None
    if not isinstance(record, dict) or record.get('source_root') != source:
        raise WorkflowError('FINDING_IMPORT_BLOCKED', 'record.source_root must equal --source-root exactly.')
    require_distinct_roots(parsed.root, record)
    return request


def dispatch(parsed):
    """Task 27f G6: a refusal of a run-scoped enforcement command names the run its input names, so the stop is
    attributed (the command has no --run-id; the run is inside --input)."""
    holder = {}
    try:
        return _dispatch(parsed, holder)
    except WorkflowError as exc:
        request = holder.get('request')
        run_id = request.get('run_id') if isinstance(request, dict) else None
        if isinstance(run_id, str) and run_id and not (exc.details or {}).get('run_id'):
            exc.details = {**(exc.details or {}), 'run_id': run_id}
        raise


def inventory_hash(parsed):
    """``{run_id, repo_id, paths}`` -> the inventory to send to `enforcement protect-inventory` (its paths, in the order
    given, and the run's governing digest), its ``inventory_hash`` and the ``governing_digest`` the person's authorization
    names. Read-only: nothing is journaled and nothing is authorized."""
    from workflow_lib.document_units import digest
    request = cli_json_file(parsed.input)
    paths = request.get('paths') if isinstance(request, dict) else None
    if (not isinstance(request, dict) or not isinstance(request.get('run_id'), str) or not isinstance(request.get('repo_id'), str)
            or not isinstance(paths, list) or not paths or not all(isinstance(p, str) and p for p in paths)):
        raise WorkflowError('INVALID_INPUT', 'Supply {run_id, repo_id, paths: [repository-relative protected paths]}.',
                            {'reason': 'INVENTORY_REQUEST_INVALID'})
    state = read_current(Path(parsed.root), run_id=request['run_id'])
    run = state['data'].get('runs', {}).get(request['run_id'])
    if not run: raise WorkflowError('RUN_UNAVAILABLE', 'Known run required.')
    if request['repo_id'] not in (run.get('repositories') or {}):
        raise WorkflowError('INVALID_INPUT', 'repo_id must name a repository of the run.', {'reason': 'INVENTORY_REQUEST_INVALID'})
    inventory = {'paths': list(paths), 'governing_digest': run.get('governing_digest')}
    # Task 27j item 4: name the paths protect-inventory would refuse as uncommitted, before the person authorizes them.
    from workflow_lib.run_preflight import uncommitted_paths
    location = (run.get('repositories') or {}).get(request['repo_id'], {}).get('location')
    try:
        dirty = uncommitted_paths(Path(location), list(paths)) if location else []
    except WorkflowError:
        dirty = None
    out = {'run_id': request['run_id'], 'repo_id': request['repo_id'], 'inventory': inventory,
           'inventory_hash': digest(inventory), 'governing_digest': run.get('governing_digest'),
           'authorization_needs': ['approved: true', 'actor_id', 'reason', 'inventory_hash', 'governing_digest'],
           'uncommitted_paths': dirty if dirty is not None else list(paths)}
    if dirty is None or dirty:
        out['advisory'] = ('commit before protect-inventory: ' + ', '.join(out['uncommitted_paths'])
                           + (' (git could not tell whether they are committed)' if dirty is None else ''))
    return out


def _dispatch(parsed, holder):
    if parsed.enforcement_command == 'inventory-hash':
        return inventory_hash(parsed)
    if parsed.enforcement_command.startswith('session-'):
        from workflow_lib.review_sessions import initialize_session, read_session, transact_session
        path = Path(parsed.session)
        if parsed.enforcement_command in {'session-verify','session-prepare','session-review','session-complete','session-protect-inventory','session-reconcile'}:
            from workflow_lib.session_evidence import capture,prepare,record_review,complete
            name=parsed.enforcement_command
            if name=='session-prepare':return prepare(path,parsed.operation_id)
            if name=='session-complete':return complete(path,parsed.operation_id)
            request=cli_json_file(parsed.input)
            if name=='session-verify':return capture(path,request['phase'],parsed.operation_id,request.get('timeout_seconds'))
            if name=='session-review':return record_review(path,request,parsed.operation_id)
            if name=='session-reconcile':
                from workflow_lib.enforcement_recovery import reconcile_session
                return reconcile_session(path,request['execution_id'],request['worker_stop_confirmation'],parsed.operation_id)
            from workflow_lib.session_evidence import _retry,_commit
            prior=_retry(path,parsed.operation_id,'inventory',request)
            if prior:return prior
            state=read_session(path);subject=state['subject']
            from workflow_lib.protected_changes import snapshot_protected
            record={**request,'baseline':snapshot_protected(Path(subject['repositories'][request['repo_id']]['location']),request['inventory'])}
            return _commit(path,state,parsed.operation_id,'protect-inventory',record,client=request,kind='inventory')
        if parsed.enforcement_command == 'session-status': return read_session(path)
        request = cli_json_file(parsed.input)
        if parsed.enforcement_command == 'session-init': return initialize_session(path, request)
        if isinstance(request, dict) and request.get('action') == 'approve-protected-change' and isinstance(request.get('record'), dict):
            from workflow_lib.protected_changes import protected_content_hash
            proposal = read_session(path)['subject'].get('protected_change_proposals', {}).get(request['record'].get('observation_hash'), {})
            if isinstance(proposal.get('observation'), dict):  # fixed at record time from the retained proposal
                request = {**request, 'record': {**request['record'], 'protected_content_hash': protected_content_hash(proposal['observation'])}}
        return transact_session(path, parsed.expected_version, parsed.operation_id, request)

    if parsed.enforcement_command == 'import-finding':  # The request checked by the preflight, never a second read.
        request = getattr(parsed, 'checked_import_request', None) or import_root_preflight(parsed)
    else:
        request = cli_json_file(parsed.input)
    holder['request'] = request
    if parsed.enforcement_command == 'propose-fix' and parsed.root and isinstance(request, dict):
        from workflow_lib.storage_access import operation_lookup
        if not operation_lookup(Path(parsed.root), parsed.operation_id):  # an exact retry replays what was recorded
            from workflow_lib.finding_closure import require_fix_proofs
            subject = read_current(Path(parsed.root), run_id=request.get('run_id'))['data'].get('runs', {}).get(request.get('run_id'))
            if isinstance(subject, dict):
                require_fix_proofs(subject, request.get('record'))
    if parsed.enforcement_command=='reconcile-tool':
        from workflow_lib.enforcement_recovery import reconcile_tool
        return reconcile_tool(Path(parsed.root),request['run_id'],request['record']['execution_id'],request['record']['worker_stop_confirmation'],parsed.operation_id)
    if parsed.enforcement_command in {'close-finding','close-canonical','consolidate-findings','split-findings','finding-disposition'}:
        if not parsed.root:
            raise WorkflowError('CONTROL_ROOT_REQUIRED', 'mutations require --root')
        if not getattr(parsed, 'operation_id_explicit', False):
            raise WorkflowError('OPERATION_ID_REQUIRED', 'mutations require --operation-id for safe retry')
        from workflow_lib.storage_access import operation_lookup
        if operation_lookup(Path(parsed.root), parsed.operation_id):
            return commit(parsed, 'domain.enforcement.'+parsed.enforcement_command, request)
        state = read_current(Path(parsed.root), run_id=request['run_id'])
        if parsed.expected_version is not None and parsed.expected_version != state['version']:
            raise WorkflowError('STATE_VERSION_CONFLICT', 'Re-read current closure inputs before retrying.')
        subject = state['data'].get('runs', {}).get(request['run_id'])
        if not subject: raise WorkflowError('RUN_UNAVAILABLE', 'Known run required.')
        from workflow_lib.finding_closure import validate_closure
        from workflow_lib.enforcement_live import assert_source_current, assert_protection_current
        from workflow_lib.host_completion import package_current
        from workflow_lib.finding_index import validate_canonical_closure
        action=parsed.enforcement_command
        closure=(validate_canonical_closure(subject,request['record']) if action=='close-canonical' else
            validate_closure(subject,request['record']) if action=='close-finding' else {'review_ids':[request['record']['review_id']]})
        assert_source_current(subject)
        protection_receipts = assert_protection_current(subject)
        member_ids=(list(closure['members']) if action=='close-canonical' else [request['record'].get('finding_id')])
        candidate = {'proof_ids':[pid for fid in member_ids for pid in subject.get('corrections',{}).get(fid,{}).get('proof_ids',[])]}
        for proof_id in candidate.get('proof_ids', []):
            verifier = subject.get('verifier_proofs', {}).get(proof_id, {})
            evidence = subject.get('verification_proofs', {}).get(verifier.get('evidence_id'), {})
            if evidence.get('kind') == 'code' and evidence.get('protection_receipts') != protection_receipts:
                raise WorkflowError('FINDING_CLOSURE_BLOCKED', 'Renew code proof after a protected verification-context change.')
        for review in (r for rows in subject.get('reviews',{}).values() for r in rows if r.get('review_id') in closure['review_ids']):
            package=subject.get('review_packages',{}).get(review['package_hash'])
            if not package or not package_current(subject,package):
                raise WorkflowError('FINDING_CLOSURE_BLOCKED','Current actual review inputs required before closing the finding.')
        parsed.expected_version = state['version']
    if parsed.enforcement_command == 'import-finding':
        from workflow_lib.finding_import import prepare_import
        from workflow_lib.storage_access import operation_lookup
        from workflow_lib.finding_import import require_distinct_roots
        if not parsed.root: raise WorkflowError('CONTROL_ROOT_REQUIRED', 'mutations require --root')
        require_distinct_roots(parsed.root, request.get('record'))  # Before any destination read, lock or commit.
        prior = operation_lookup(Path(parsed.root), parsed.operation_id)
        if prior:
            previous = prior.get('payload', {}).get('request', {})
            if (prior.get('kind') != 'domain.enforcement.import-finding' or previous.get('run_id') != request.get('run_id')
                    or previous.get('record', {}).get('binding') != request.get('record')):
                raise WorkflowError('OPERATION_CONFLICT', 'Operation belongs to a different finding import.')
            return commit(parsed, prior['kind'], previous)  # Exact retry: no second source read.
        state = read_current(Path(parsed.root), run_id=request['run_id'])
        subject = state['data'].get('runs', {}).get(request['run_id'])
        if not subject: raise WorkflowError('RUN_UNAVAILABLE', 'Known run required.')
        request = {'run_id': request['run_id'], 'record': prepare_import(subject, request.get('record'))}
        parsed.expected_version = state['version']
    if parsed.enforcement_command == 'protect-inventory':
        from workflow_lib.protected_changes import snapshot_protected
        from workflow_lib.storage_access import operation_lookup
        prior = operation_lookup(Path(parsed.root), parsed.operation_id)
        if prior:
            previous = prior.get('payload', {}).get('request', {})
            previous_record = {k:v for k,v in previous.get('record', {}).items() if k != 'baseline'}
            current_record = {k:v for k,v in request.get('record', {}).items() if k != 'baseline'}
            if (prior.get('kind') != 'domain.enforcement.protect-inventory'
                    or previous.get('run_id') != request.get('run_id') or previous_record != current_record):
                raise WorkflowError('OPERATION_CONFLICT', 'Operation belongs to a different protection request.')
            return commit(parsed, prior['kind'], previous)
        state = read_current(Path(parsed.root), run_id=request['run_id'])
        subject = state['data']['runs'][request['run_id']]
        record = request['record']
        repo = subject['repositories'][record['repo_id']]
        from workflow_lib.run_preflight import protected_problem, refuse_if_blocked, report
        dirty = protected_problem(record['repo_id'], Path(repo['location']), [p for p in (record.get('inventory') or {}).get('paths', []) if isinstance(p, str)],
                                  {'root': parsed.root, 'run_id': request['run_id']}, stage='before-protection')
        refuse_if_blocked(report([dirty] if dirty else []))  # AUT-4: committed before it is protected, before any journal write
        request = {**request, 'record': {**record, 'baseline': snapshot_protected(Path(repo['location']), record['inventory'])}}
        parsed.expected_version = state['version']
    if parsed.enforcement_command == 'propose-protected-change':
        from workflow_lib.protected_changes import observe_protected_changes
        from workflow_lib.storage_access import operation_lookup
        prior = operation_lookup(Path(parsed.root), parsed.operation_id)
        if prior:
            previous = prior.get('payload', {}).get('request', {})
            if (prior.get('kind') != 'domain.enforcement.propose-protected-change'
                    or previous.get('run_id') != request.get('run_id')
                    or previous.get('record', {}).get('repo_id') != request.get('record', {}).get('repo_id')):
                raise WorkflowError('OPERATION_CONFLICT', 'Operation belongs to another protected-change proposal.')
            return commit(parsed, prior['kind'], previous)
        state = read_current(Path(parsed.root), run_id=request['run_id'])
        subject = state['data']['runs'][request['run_id']]
        repo_id = request['record']['repo_id']
        protection = subject.get('protected_inventories', {}).get(repo_id)
        if not protection: raise WorkflowError('PROTECTION_INVENTORY_REQUIRED', 'Declare governing inventory first.')
        observation = observe_protected_changes(Path(subject['repositories'][repo_id]['location']),
            protection['inventory'], protection['baseline'])
        request = {'run_id': request['run_id'], 'record': {'repo_id': repo_id, 'observation': observation, 'proposal_version': 2}}
        parsed.expected_version = state['version']
    if parsed.enforcement_command == 'approve-protected-change':
        from workflow_lib.protected_changes import protected_content_hash
        from workflow_lib.storage_access import operation_lookup
        prior = operation_lookup(Path(parsed.root), parsed.operation_id)
        if prior:
            previous = prior.get('payload', {}).get('request', {})
            # The recorded hash is entry-point owned: a retry is compared without it, whether or not it supplies one.
            stripped = {k: v for k, v in previous.get('record', {}).items() if k != 'protected_content_hash'}
            requested = {k: v for k, v in request.get('record', {}).items() if k != 'protected_content_hash'}
            if (prior.get('kind') != 'domain.enforcement.approve-protected-change'
                    or previous.get('run_id') != request.get('run_id') or stripped != requested):
                raise WorkflowError('OPERATION_CONFLICT', 'Operation belongs to another protected-change approval.')
            return commit(parsed, prior['kind'], previous)
        state = read_current(Path(parsed.root), run_id=request['run_id'])
        subject = state['data'].get('runs', {}).get(request['run_id'])
        if not subject: raise WorkflowError('RUN_UNAVAILABLE', 'Known run required.')
        record = request.get('record', {})
        proposal = subject.get('protected_change_proposals', {}).get(record.get('observation_hash'), {})
        if isinstance(proposal.get('observation'), dict):
            # The approved content is the proposed observation's; fixed here, never recomputed by a reducer.
            request = {**request, 'record': {**record, 'protected_content_hash': protected_content_hash(proposal['observation'])}}
        parsed.expected_version = state['version']
    if parsed.enforcement_command == 'observe-source':
        from workflow_lib.enforcement_live import source_observation
        from workflow_lib.storage_access import operation_lookup
        prior = operation_lookup(Path(parsed.root), parsed.operation_id)
        if prior and prior.get('kind') == 'domain.enforcement.observe-source' and prior['payload']['request'].get('run_id') == request.get('run_id'):
            return commit(parsed, prior['kind'], prior['payload']['request'])
        state = read_current(Path(parsed.root), run_id=request['run_id'])
        subject = state['data'].get('runs', {}).get(request['run_id'])
        if not subject: raise WorkflowError('RUN_UNAVAILABLE', 'Known run required.')
        request = {'run_id': request['run_id'], 'record': source_observation(subject)}
        parsed.expected_version = state['version']
    if parsed.enforcement_command != 'decide':
        return commit(parsed, 'domain.enforcement.' + parsed.enforcement_command, request)
    if not parsed.root:
        raise WorkflowError('CONTROL_ROOT_REQUIRED', 'decision diagnostics require --root')
    state = read_current(Path(parsed.root), run_id=request['run_id'])
    run = state['data'].get('runs', {}).get(request['run_id'])
    if run is None:
        raise WorkflowError('RUN_UNAVAILABLE', 'known run required')
    return subject_decision(run, request['action'], request.get('scope', {}))
