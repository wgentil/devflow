"""Human approvals recorded on a run (limit overrides, item amendments).

The authority check is the one review authorizations use: ``finding_closure.validate_user_authority`` plus the
rule that an actor who already reviewed the run cannot approve. Agents cannot approve themselves.
"""
from copy import deepcopy

from .document_units import digest
from .store import WorkflowError

KINDS = ('limit-override', 'amend-item')
MESSAGE = 'A human approval with user-message provenance is required; agents cannot approve themselves.'


def approval_key(kind, subject) -> str:
    return digest({'kind': kind, 'subject': subject})


def _refuse(kind, subject, detail=''):
    key = approval_key(kind, subject) if isinstance(subject, dict) else ''
    return WorkflowError('HUMAN_APPROVAL_REQUIRED', (MESSAGE + ' ' + detail).strip(),
                         {'approval_kind': kind, 'subject_hash': key})


def record_human_approval(run: dict, record: dict) -> dict:
    from .finding_closure import validate_user_authority
    kind, subject, actor = record.get('kind'), record.get('subject'), record.get('actor_id')
    if kind not in KINDS or not isinstance(subject, dict) or not subject:
        raise _refuse(kind, subject, f'The approval kind must be one of {list(KINDS)} with a subject object.')
    reviewers = {r.get('actor_id') for rows in run.get('reviews', {}).values() for r in rows}
    if not isinstance(actor, str) or not actor.strip() or actor in reviewers:
        raise _refuse(kind, subject)
    try:
        validate_user_authority(run, record)
    except WorkflowError as exc:
        raise _refuse(kind, subject, str(exc)) from exc
    updated = deepcopy(run)
    updated.setdefault('human_approvals', {})[approval_key(kind, subject)] = {
        'kind': kind, 'subject': deepcopy(subject), 'actor_id': actor, 'provenance': deepcopy(record['provenance'])}
    return updated


def require_human_approval(run: dict, kind: str, subject: dict) -> dict:
    found = (run.get('human_approvals') or {}).get(approval_key(kind, subject))
    if not found:
        raise _refuse(kind, subject, 'Record one with `run approve`.')
    return found
