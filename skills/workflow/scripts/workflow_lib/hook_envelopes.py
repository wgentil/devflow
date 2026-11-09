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


def _require(condition):
    if not condition:
        raise WorkflowError('HOOK_REFERENCE_INVALID', 'Hook body references differ from the verified complete artifact.')


def project_control(value, *, omitted=OMITTED):
    """Preserve decisions; replace only item/contract bodies with bound rows."""
    result = {key: deepcopy(body) for key, body in value.items() if key not in omitted}
    has_bodies = 'work_items' in value or 'implementation_contracts' in value
    if not has_bodies:
        return result
    result['control_projection_version'] = 1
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


def load_control(root, envelope, *, expected=None):
    """Verify artifact bytes, then exact reference/decision correspondence."""
    marker = envelope.get('control_projection_version')
    lifecycle = 'full_result_artifact_id' in envelope
    host = isinstance(envelope.get('artifact_ref'), dict) and marker is not None
    if not lifecycle and not host:
        _require(marker is None)
        return envelope
    identifier = envelope['full_result_artifact_id'] if lifecycle else envelope['artifact_ref'].get('artifact_id')
    full = inspect_context_artifact(root, identifier)
    if marker is None:
        # Retained legacy projections still use complete bodies. Never treat a
        # markerless reference row as that historical representation.
        _require('work_item_count' not in envelope and not
                 (isinstance(envelope.get('implementation_contracts'), dict) and
                  'count' in envelope['implementation_contracts']))
        return full
    _require(type(marker) is int and marker == 1)
    authority = expected
    expected = project_control(full, omitted=OMITTED if lifecycle else HOST_OMITTED)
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
    return full
