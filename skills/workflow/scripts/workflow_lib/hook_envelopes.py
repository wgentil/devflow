"""Bounded body references; authority remains in verified full context."""
from copy import deepcopy
from pathlib import Path

from .context_artifacts import inspect_context_artifact
from .document_units import canonical, digest
from .implementation_contracts import scope_key
from .store import WorkflowError

OMITTED = frozenset({'task_view', 'budget', 'units', 'content', 'stdout', 'stderr'})
HOST_OMITTED = frozenset({'task_view', 'budget'})
HOST_MESSAGE = ('Load the complete context artifact before proceeding; '
                'this inline envelope contains control state only.')
FINDING_BODY_FIELDS = frozenset({'summary', 'description', 'failure_scenario',
    'impact', 'requested_correction', 'evidence_refs', 'path', 'line',
    'locations', 'evidence', 'details'})


class HookReferenceError(WorkflowError):
    def __init__(self,path=()):
        super().__init__('HOOK_REFERENCE_INVALID','Hook reference differs from verified parent/artifact authority.',
                         {'field':'.'.join(map(str,path))})


def _require(condition, path=()):
    if not condition:
        raise HookReferenceError(path)


def _legacy_project_control(value, *, omitted=OMITTED):
    """Preserve decisions; replace item, contract and finding bodies with refs."""
    result = {key: deepcopy(body) for key, body in value.items() if key not in omitted}
    findings = value.get('unresolved_findings')
    has_bodies = 'work_items' in value or 'implementation_contracts' in value or bool(findings)
    if not has_bodies:
        return result
    result['control_projection_version'] = 1
    if findings:
        _require(isinstance(findings, list) and all(isinstance(row, dict)
            and isinstance(row.get('id'), str) and row['id']
            and isinstance(row.get('severity'), str) and row['severity']
            and 'binding_hash' not in row for row in findings))
        _require(len({row['id'] for row in findings}) == len(findings))
        # Unknown fields stay inline. Only declared free-text/body fields move;
        # status, scope, obligations and lineage are never hidden by projection.
        result['unresolved_findings'] = [
            {**{key: deepcopy(body) for key, body in row.items()
                if key not in FINDING_BODY_FIELDS}, 'binding_hash': digest(row)}
            for row in findings]
    if 'work_items' in value:
        items = value['work_items']
        _require(isinstance(items, list) and all(isinstance(row, dict) and
                 isinstance(row.get('id'), str) and row['id'] for row in items))
        _require(len({row['id'] for row in items}) == len(items))
        result['work_items'] = [{'id': row['id'], 'binding_hash': digest(row)} for row in items]
        result['work_item_count'] = len(items)
    if 'implementation_contracts' in value:
        contracts = value['implementation_contracts']
        _require(isinstance(contracts, dict) and isinstance(contracts.get('records'), list))
        rows = []
        for contract in contracts['records']:
            _require(isinstance(contract, dict) and isinstance(contract.get('scope'), dict)
                     and isinstance(contract.get('contract_hash'), str) and contract['contract_hash'])
            identifier = scope_key(contract['scope'])
            _require(isinstance(identifier, str) and identifier)
            rows.append({'id': identifier, 'contract_hash': contract['contract_hash']})
        _require(len({row['id'] for row in rows}) == len(rows))
        result['implementation_contracts'] = {**deepcopy(contracts), 'records': rows, 'count': len(rows)}
    return result


COLLECTIONS = ('artifacts', 'context.provenance', 'context.values',
               'fix_rationales.records', 'unresolved_findings', 'reviewer_evidence.records')
LISTED = ('fix_rationales.records', 'unresolved_findings', 'reviewer_evidence.records')
SEVERITIES = ('critical', 'important', 'minor', 'info', 'other')
STATUSES = ('open', 'resolved', 'waived', 'rejected', 'deferred', 'active', 'issued',
            'verified', 'result_recorded', 'abandoned', 'expired', 'answered', 'superseded', 'other')


def _collections(value):
    for path in COLLECTIONS:
        parent = value
        parts = path.split('.')
        for part in parts[:-1]:
            if not isinstance(parent, dict) or part not in parent:
                break
            parent = parent[part]
        else:
            if isinstance(parent, dict) and parts[-1] in parent:
                yield path, parent, parts[-1]


def has_body_collections(value):
    return any(parent[key] for _, parent, key in _collections(value))


def project_control(value, *, omitted=OMITTED):
    """Bind complete collections; decision/permission records remain inline."""
    result = _legacy_project_control(value, omitted=omitted)
    for path, parent, key in _collections(value):
        records = parent[key]
        _require(isinstance(records, list if path in LISTED else dict))
        if not records:
            continue
        row = dict(name=path, record_count=len(records), binding_hash=digest(records))
        if path in ('unresolved_findings', 'fix_rationales.records'):
            _require(all(isinstance(record, dict) for record in records))
            fields = [('status', STATUSES)]
            if path == 'unresolved_findings':
                fields.insert(0, ('severity', SEVERITIES))
            for field, keys in fields:
                counts = dict.fromkeys(keys, 0)
                for record in records:
                    name = record.get(field)
                    counts[name if isinstance(name, str) and name in counts else 'other'] += 1
                row[field + '_counts'] = counts
        target = result
        for part in path.split('.')[:-1]:
            target = target[part]
        target[key] = row
        result.update(control_projection_version=1, collection_projection_version=1)
    return result


def _historical_collections(value, marker):
    for path, parent, key in _collections(value):
        records = parent[key]
        listed = path in LISTED
        _require(isinstance(records, list if listed else dict))
        for row in records if listed else (records,):
            _require(isinstance(row, dict))
            # Only the exact historical per-finding format may use this key.
            allowed = {'binding_hash'} if path == 'unresolved_findings' and marker == 1 else set()
            _require(not any(not isinstance(k, str) or k not in allowed and (k in {'name', 'record_count', 'binding_hash'}
                or k.endswith('_counts')) for k in row))
            if listed:
                fields = {'unresolved_findings': ('id', 'severity'), 'fix_rationales.records': ('finding_id', 'rationale_hash'),
                          'reviewer_evidence.records': ('invocation_id', 'evidence_class')}[path]
                _require(all(isinstance(row.get(k), str) and row[k] for k in fields))


def _inspect_control(root, envelope):
    """Verify artifact bytes, then exact reference/decision correspondence."""
    marker = envelope.get('control_projection_version')
    collection_marker = envelope.get('collection_projection_version')
    _require(collection_marker is None or type(collection_marker) is int and collection_marker == 1)
    if collection_marker is None:
        _historical_collections(envelope, marker)
    lifecycle = 'full_result_artifact_id' in envelope
    findings = envelope.get('unresolved_findings')
    finding_refs = isinstance(findings, list) and any(
        isinstance(row, dict) and 'binding_hash' in row for row in findings)
    host_ref = isinstance(envelope.get('artifact_ref'), dict)
    host = host_ref and (marker is not None or finding_refs or collection_marker is not None)
    if not lifecycle and not host_ref:
        _require(marker is None and collection_marker is None and not finding_refs)
        return envelope, False
    identifier = envelope['full_result_artifact_id'] if lifecycle else envelope['artifact_ref'].get('artifact_id')
    try:full = inspect_context_artifact(root, identifier)
    except WorkflowError as exc:raise HookReferenceError(('artifact',)) from exc
    omitted = OMITTED if lifecycle else HOST_OMITTED
    if marker is None:
        # Retained legacy projections still use complete bodies. Never treat a
        # markerless reference row as that historical representation.
        _require(collection_marker is None and not finding_refs and 'work_item_count' not in envelope and not
                 (isinstance(envelope.get('implementation_contracts'), dict) and
                  'count' in envelope['implementation_contracts']))
        expected = {k: deepcopy(v) for k, v in full.items() if k not in omitted}
    else:
        _require(type(marker) is int and marker == 1)
        projector = project_control if collection_marker is not None else _legacy_project_control
        expected = projector(full, omitted=omitted)
    if lifecycle:
        expected['full_result_artifact_id'] = identifier
    else:
        expected.update(artifact_ref={'artifact_id': identifier,
            'artifact_ref': str(Path(root).resolve() / 'context-artifacts' / (identifier + '.json')),
            'content_bytes': len(canonical(full))}, reason_code='FULL_CONTEXT_REFERENCE',
            context_complete=False, message=HOST_MESSAGE)
    # Canonical bytes distinguish booleans/floats from integer counts as well
    # as checking every ID, order, hash, binding and remaining decision field.
    from .retained_authority import compare
    compare(envelope,expected)
    return full if lifecycle or host_ref else envelope, host_ref

FIELDS=frozenset('run_id stage attempt_id active_attempt latest_attempts status state_version '
 'blocked_items completed_items pending_items unavailable_gates gate_status work_items context '
 'instructions artifacts authorization_scope unresolved_findings implementation_contracts '
 'preparation budget task_view clarifications specialist review_input fix_rationales '
 'fingerprint binding_id revision role mapped_tasks unmapped_tasks blockers package_hash evidence_refs '
 'checkpoint context_mode next_action units content stdout stderr schema_version passed problems observed policy '
 'baseline_scope measurement_limits invalidated retained reasons reason_code scope retained_entries '
 'focused_check_ids required_check_ids outstanding_check_ids grants_gate_pass configuration_hash '
 'source_hash source_hashes selection_mode unmapped_paths original_result counts affected_ids groups '
 'artifact_refs omissions purpose error message details required_bytes max_bytes component_bytes action '
 'phase hook elapsed_ms output_bytes limits request_hash affected_scope affected_ids_complete reviewer_evidence'.split())

def _host_controls(full):
    return {**project_control(full,omitted=HOST_OMITTED),'reason_code':'FULL_CONTEXT_REFERENCE',
            'context_complete':False,'message':HOST_MESSAGE}

def _scope(root,full,*,expected=None,required_scope=None):
    """Enumerate allowed current journal scopes, independently of IPC fields."""
    from .storage_access import read_current
    from .hosts import validate_binding
    from .context_parent_inputs import collect_retired
    chosen=deepcopy(required_scope)
    if chosen is None and expected is not None:
        chosen={k:expected[k] for k in ('run_id','binding_id','revision','role') if k in expected}
    state=read_current(root,run_id=(chosen or {}).get('run_id'),active_runs=chosen is None,namespaces=('host_bindings',))
    collect_retired(root,state)
    if chosen is None:
        runs=[r for r in state['data'].get('runs',{}).values() if r.get('status') not in {'delivered','discarded'}]
        _require(len(runs)==1,('scope','run_id'))
        scopes=[{'run_id':runs[0]['id'],'binding_id':None,'revision':None}]
        owners=[row for row in state['data'].get('host_bindings',{}).values() if row.get('status')=='active' and row.get('run_id')==runs[0]['id'] and row.get('role')=='implementer']
        _require(len(owners)<=1,('scope','binding_id'))
        scopes.extend({k:row[k] for k in ('run_id','binding_id','revision','role')} for row in owners)
        _require(full.get('run_id')==runs[0]['id'],('scope','run_id'))
        return state,scopes
    chosen.setdefault('binding_id',None);chosen.setdefault('revision',None)
    _require(full.get('run_id')==chosen.get('run_id'),('scope','run_id'))
    if chosen['binding_id'] is not None:
        binding=state['data'].get('host_bindings',{}).get(chosen['binding_id'])
        _require(isinstance(binding,dict),('scope','binding_id'))
        _require(binding.get('revision')==chosen['revision'],('scope','revision'))
        try:validate_binding(state['data'],chosen['binding_id'],chosen['revision'])
        except WorkflowError as exc:raise HookReferenceError(('scope','binding_id')) from exc
        for key in ('run_id','role','session_id','project_dir'):
            if key in chosen:_require(binding.get(key)==chosen[key],('scope',key))
    for key in ('binding_id','revision','role'):
        if key in chosen:_require(full.get(key)==chosen[key],('scope',key))
    return state,[chosen]

def _retained_parent(root,full,state,scopes,*,expected=None,finished=None,parent_authority=None):
    from .context_parent_inputs import records,PATH
    from .context_preparation import assert_preparation_current
    from .retained_authority import compare
    candidates=records(root,state,scopes);matches=[];primary=[];secondary=[]
    for parent in candidates:
        identity_matched=False
        try:
            # The dispatching parent may additionally require its own complete
            # preparation identity. This authority never comes from IPC.
            if parent_authority is not None:_require(parent.binding_hash==parent_authority.binding_hash,PATH+('identity',))
            prep=full.get('preparation',{})
            is_finished=(prep.get('binding_hash')!='0'*64) if finished is None else finished
            _require(prep.get('journal_version')==parent.journal_version,('preparation','journal_version'))
            _require(prep.get('binding_hash')==(parent.binding_hash if is_finished else '0'*64),('preparation','binding_hash'))
            _require(full.get('budget',{}).get('max_bytes')==parent.scope['context_max_bytes'],('budget','max_bytes'))
            identity_matched=True
            assert_preparation_current(root,parent,state)
            _verify_generated(root,parent,full,finished=is_finished,checkpoint_pending=parent_authority is not None)
            matches.append(parent)
        except HookReferenceError as exc:(primary if identity_matched else secondary).append(exc)
        except WorkflowError as exc:
            field=exc.details.get('field') if exc.code=='HOOK_REFERENCE_INVALID' else None
            primary.append(HookReferenceError(tuple(field.split('.')) if field else PATH+('source_bindings',)))
    if not matches:
        if primary:raise primary[0]
        raise HookReferenceError(PATH+('no_match',))
    _require(len(matches)==1,PATH+('ambiguous',))
    return matches[0]

def _read_checkpoint(root,identifier,field):
    """Confine a content-addressed snapshot before reading any returned path."""
    from re import fullmatch
    from .storage_format import confined_path
    from .context_artifacts import _read
    _require(isinstance(identifier,str) and fullmatch('[0-9a-f]{64}',identifier) is not None,('checkpoint',field))
    try:
        path=confined_path(Path(root),'context-checkpoints/'+identifier+'.json')
        value=_read(path)
        _require(digest(value)==identifier,('checkpoint',field))
        return value
    except (WorkflowError,OSError,ValueError,KeyError,TypeError) as exc:
        raise HookReferenceError(('checkpoint',field)) from exc


def _verify_generated(root,p,full,*,finished,checkpoint_pending=False):
    """Verify checkpoint reconstruction and host supplements without composition."""
    from .retained_authority import verify_prepared,compare
    def parent_fingerprint(value):
        value=deepcopy(value)
        if 'binding_id' in value and 'fingerprint' in value and value['fingerprint']!=p.payload['envelope'].get('fingerprint'):
            expected_fingerprint=digest({'envelope':p.payload['envelope']['fingerprint'],'context':{
                k:value['task_view'].get(k) for k in ('units','dependencies','source_hashes','source_provenance','required_ids','governing')}})
            _require(value['fingerprint']==expected_fingerprint,('fingerprint',))
            value['fingerprint']=p.payload['envelope']['fingerprint']
        return value
    operation=p.scope.get('checkpoint_operation')
    current=None
    base=None
    if (operation is not None and not checkpoint_pending) or 'checkpoint' in full or 'context_mode' in full:
        _require(isinstance(operation,dict),('checkpoint',))
        mode='delta' if operation['base_id'] is not None else 'full'
        compare(full.get('context_mode'),mode,('context_mode',))
        checkpoint=full.get('checkpoint')
        _require(isinstance(checkpoint,dict),('checkpoint',))
        keys={'id','scope_hash','base_id','reason_code'}
        if mode=='delta':keys.update(('base_document_hash','current_document_hash'))
        for key in sorted(set(checkpoint)^keys):_require(False,('checkpoint',key))
        current=_read_checkpoint(root,checkpoint['id'],'id')
        _require(isinstance(current,dict) and current.get('scope')==operation['scope'],('checkpoint','scope_hash'))
        _require(isinstance(current.get('view'),dict) and isinstance(current['view'].get('task_view'),dict),('checkpoint','view'))
        # Authenticate the complete saved view against retained parent inputs
        # before it supplies any generated operation-control expectation.
        verify_prepared(root,p,parent_fingerprint(current['view']),finished=finished)
        expected={'id':digest({'schema_version':1,'scope':operation['scope'],'view':current['view']}),
                  'scope_hash':digest(operation['scope']),'base_id':operation['base_id'],
                  'reason_code':operation['reason_code']}
        if mode=='delta':
            base=_read_checkpoint(root,operation['base_id'],'base_id')
            _require(base['scope']==operation['scope'],('checkpoint','base_id'))
            expected.update(base_document_hash=digest(base['view']['task_view']),
                            current_document_hash=digest(current['view']['task_view']))
            compare(expected['base_document_hash'],operation['base_document_hash'],('checkpoint','base_document_hash'))
        compare(checkpoint,expected,('checkpoint',))
    value=deepcopy(full)
    if current is not None and base is None:
        # A full checkpoint is also returned as-is; bound its actual bytes.
        from .context_budget import decision_bytes
        _require(decision_bytes(full)<=p.scope['context_max_bytes'],('budget','serialized_bytes'))
    if base is not None:
        _require('units' not in full['task_view'],('task_view','units'))
        # Bound the actual returned sparse document, not only its reconstruction.
        from .context_budget import decision_bytes
        _require(decision_bytes(full)<=p.scope['context_max_bytes'],('budget','serialized_bytes'))
        # These snapshots are independently bound to the captured operation;
        # reconstruction alone would silently discard redundant sparse entries.
        old={unit['id']:unit for unit in base['view']['task_view']['units']}
        new={unit['id']:unit for unit in current['view']['task_view']['units']}
        sparse={'changed_units':[new[key] for key in new if old.get(key)!=new[key]],
                'removed_ids':sorted(old.keys()-new.keys()),'unit_order':list(new)}
        for key,expected in sparse.items():
            compare(full['task_view'].get(key),expected,('task_view',key))
        from .context_checkpoints import apply_context_delta
        try:
            prior=deepcopy(base['view'])
            prior['checkpoint']={'id':operation['base_id'],'scope_hash':digest(base['scope'])}
            value=apply_context_delta(prior,full)
        except (WorkflowError,OSError,ValueError,KeyError,TypeError) as exc:raise HookReferenceError(('checkpoint','base_document_hash')) from exc
    value=parent_fingerprint(value)
    if current is not None:
        underlying=deepcopy(value);underlying.pop('checkpoint',None);underlying.pop('context_mode',None)
        # Checkpoint accounting replaces the budget, but the parent context's
        # exact budget is independently recomputed from its verified inputs.
        from .task_views import _measure_view
        underlying=_measure_view({k:v for k,v in underlying.items() if k!='task_view'},underlying['task_view'],p.scope['context_max_bytes'],full['budget']['optional_omitted'],optional_slices=p.payload['selection'].get('optional_slices',[]))
        verify_prepared(root,p,underlying,finished=finished)
        snapshot=deepcopy(underlying);snapshot['fingerprint']=full['fingerprint']
        compare(current['view'],snapshot,('checkpoint','view'))
        from .briefs import _size_and_estimate
        measured=_size_and_estimate(deepcopy(full),p.scope['context_max_bytes'],full['budget']['optional_omitted'])
        compare(full['budget'],measured['budget'],('budget',))
    else:verify_prepared(root,p,value,finished=finished)


def load_control(root,envelope,*,expected=None,prepared=None,finished=False,required_scope=None):
    """Hydrate exactly; a malformed worker shape is an authority failure, never an internal error."""
    try:return _load_control(root,envelope,expected=expected,prepared=prepared,finished=finished,required_scope=required_scope)
    except (KeyError,TypeError,AttributeError,IndexError,ValueError) as exc:
        raise HookReferenceError(('worker_result',)) from exc


def _load_control(root,envelope,*,expected=None,prepared=None,finished=False,required_scope=None):
    """Hydrate exactly; workflow consumers additionally require parent authority."""
    _require(isinstance(envelope,dict),('envelope',))
    full,host=_inspect_control(root,envelope)
    from .retained_authority import compare
    # A full caller-held value is transport correspondence, not independent
    # workflow authority. Actual producers pass prepared; adapters pass scope.
    if expected is not None and set(expected)==set(full) and expected.get('control_projection_version') is None and prepared is None and required_scope is None:
        compare(full,expected)
        # _inspect_control already checked every historical collection shape
        # and exact artifact correspondence. A nonempty legacy body collection
        # retains 8A's markerless transport wrapper; other full bodies hydrate.
        legacy_host = (host and envelope.get('control_projection_version') is None
                       and has_body_collections(envelope))
        return envelope if legacy_host else full
    for key in sorted(set(full)-FIELDS):_require(False,(key,))
    for record in full.get('implementation_contracts',{}).get('records',[]):
        _require(record['contract_hash']==digest({k:v for k,v in record.items() if k!='contract_hash'}),('implementation_contracts','contract_hash'))
    if expected is not None and expected.get('control_projection_version') is not None:
        projected=_host_controls(full) if host or expected.get('reason_code')=='FULL_CONTEXT_REFERENCE' else project_control(full)
        compare(projected,expected)
    if expected is not None and expected.get('control_projection_version') is None:
        from .prepared_authority import parent_controls
        parent_controls(full,expected)
    if prepared is not None:
        from .context_preparation import assert_preparation_current
        assert_preparation_current(root,prepared,prepared._state)
        _retained_parent(root,full,prepared._state,[prepared.scope],expected=expected,finished=finished,parent_authority=prepared)
    else:
        state,scopes=_scope(root,full,expected=expected,required_scope=required_scope)
        _retained_parent(root,full,state,scopes,expected=expected)
    return full
