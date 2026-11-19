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


def _require(condition):
    if not condition:
        raise WorkflowError('HOOK_REFERENCE_INVALID', 'Hook body references differ from the verified complete artifact.')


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
               'fix_rationales.records', 'unresolved_findings')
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
        _require(isinstance(records, list if path in
                 ('fix_rationales.records', 'unresolved_findings') else dict))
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
        listed = path in ('unresolved_findings', 'fix_rationales.records')
        _require(isinstance(records, list if listed else dict))
        for row in records if listed else (records,):
            _require(isinstance(row, dict))
            # Only the exact historical per-finding format may use this key.
            allowed = {'binding_hash'} if path == 'unresolved_findings' and marker == 1 else set()
            _require(not any(not isinstance(k, str) or k not in allowed and (k in {'name', 'record_count', 'binding_hash'}
                or k.endswith('_counts')) for k in row))
            if listed:
                fields = ('id', 'severity') if path == 'unresolved_findings' else ('finding_id', 'rationale_hash')
                _require(all(isinstance(row.get(k), str) and row[k] for k in fields))


def load_control(root, envelope, *, expected=None):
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
        return envelope
    identifier = envelope['full_result_artifact_id'] if lifecycle else envelope['artifact_ref'].get('artifact_id')
    full = inspect_context_artifact(root, identifier)
    authority = expected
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
    _require(canonical(envelope) == canonical(expected))
    if authority is not None:
        # The parent owns these original control/body facts. Optional context
        # slices, measured budgets and elapsed preparation fields may vary.
        for key, value in authority.items():
            if key not in OMITTED | {'context', 'preparation'}:
                _require(key in full and canonical(full[key]) == canonical(value))
    return envelope if host_ref and not host and not lifecycle else full
