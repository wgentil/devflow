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


def _required(kind, subject, detail=''):
    key = approval_key(kind, subject) if isinstance(subject, dict) else ''
    return WorkflowError('HUMAN_APPROVAL_REQUIRED', (MESSAGE + ' ' + detail).strip(),
                         {'approval_kind': kind, 'subject_hash': key, **({'subject': deepcopy(subject)} if kind == 'amend-item' and isinstance(subject, dict) else {})})


def _invalid(kind, subject, reason, detail):
    key = approval_key(kind, subject) if isinstance(subject, dict) else ''
    return WorkflowError('HUMAN_APPROVAL_INVALID',
                         'The submitted approval was refused and nothing was recorded. ' + detail,
                         {'approval_kind': kind, 'subject_hash': key, 'reason': reason})


def _check_subject(run, kind, subject):
    if kind != 'limit-override':
        return
    from .limits import LIMITS
    if (set(subject) != {'run_id', 'limit', 'value'} or subject.get('run_id') != run.get('id')
            or subject.get('limit') not in LIMITS or type(subject.get('value')) is not int):
        raise _invalid(kind, subject, 'SUBJECT_INVALID',
                       'Supply subject {run_id: <this run>, limit: <registered limit name>, value: <integer>}.')


def record_human_approval(run: dict, record: dict) -> dict:
    from .finding_closure import validate_user_authority
    kind, subject, actor = record.get('kind'), record.get('subject'), record.get('actor_id')
    if kind not in KINDS or not isinstance(subject, dict) or not subject:
        raise _invalid(kind, subject, 'KIND_OR_SUBJECT_INVALID',
                       f'Supply a kind from {list(KINDS)} and a subject object.')
    _check_subject(run, kind, subject)
    if not isinstance(actor, str) or not actor.strip():
        raise _invalid(kind, subject, 'ACTOR_MISSING', 'Supply the approving human as a non-empty actor_id.')
    reviewers = {r.get('actor_id') for rows in run.get('reviews', {}).values() for r in rows}
    if actor in reviewers:
        raise _invalid(kind, subject, 'ACTOR_IS_REVIEWER',
                       'An actor who reviewed this run cannot approve; the user must supply their own actor_id.')
    try:
        validate_user_authority(run, record)
    except WorkflowError as exc:
        raise _invalid(kind, subject, exc.code,
                       "The user must supply an actor independent of the run and provenance "
                       "{kind: 'user-message', ref} naming their message. " + str(exc)) from exc
    updated = deepcopy(run)
    updated.setdefault('human_approvals', {})[approval_key(kind, subject)] = {
        'kind': kind, 'subject': deepcopy(subject), 'actor_id': actor, 'provenance': deepcopy(record['provenance'])}
    return updated


def require_human_approval(run: dict, kind: str, subject: dict) -> dict:
    found = (run.get('human_approvals') or {}).get(approval_key(kind, subject))
    if not found:
        raise _required(kind, subject, 'Record one with `run approve`.')
    return found
