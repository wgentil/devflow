"""Human approvals recorded on a run (limit overrides, item amendments, gate changes).

The authority check is the one review authorizations use: ``finding_closure.validate_user_authority`` plus the
rule that an actor who already reviewed the run cannot approve. Agents cannot approve themselves.
"""
from copy import deepcopy

from .document_units import digest
from .store import WorkflowError

KINDS = ('limit-override', 'amend-item', 'gate-change', 'red-evidence-decision')
# Task 27i (ruling IA2): the person's red-evidence decision for one behavior of an item. It stays a failing stop outside
# the AUT-10 list; only accept-without-red lets a test review accept that behavior, disclosed as "accepted without RED".
RED_CHOICES = ('stop', 'new-run', 'restructure', 'accept-without-red')
RED_SUBJECT = frozenset({'run_id', 'item_id', 'behavior_id', 'target_ids', 'choice'})
# Kinds whose refusal prints the exact subject, so the person approves what the recovery names.
SHOWN_SUBJECT = ('amend-item', 'gate-change')
MESSAGE = 'A human approval with user-message provenance is required; agents cannot approve themselves.'


def approval_key(kind, subject) -> str:
    return digest({'kind': kind, 'subject': subject})


def _required(kind, subject, detail=''):
    key = approval_key(kind, subject) if isinstance(subject, dict) else ''
    return WorkflowError('HUMAN_APPROVAL_REQUIRED', (MESSAGE + ' ' + detail).strip(),
                         {'approval_kind': kind, 'subject_hash': key, **({'subject': deepcopy(subject)} if kind in SHOWN_SUBJECT and isinstance(subject, dict) else {})})


def _invalid(kind, subject, reason, detail):
    key = approval_key(kind, subject) if isinstance(subject, dict) else ''
    return WorkflowError('HUMAN_APPROVAL_INVALID',
                         'The submitted approval was refused and nothing was recorded. ' + detail,
                         {'approval_kind': kind, 'subject_hash': key, 'reason': reason})


def _check_subject(run, kind, subject):
    if kind == 'gate-change':
        # Task 27c F8: bound to this run and to the configuration hash before and after the change.
        if (set(subject) != {'run_id', 'old_config_hash', 'new_config_hash'} or subject.get('run_id') != run.get('id')
                or not all(isinstance(subject.get(k), str) and subject[k] for k in ('old_config_hash', 'new_config_hash'))
                or subject['old_config_hash'] == subject['new_config_hash']):
            raise _invalid(kind, subject, 'SUBJECT_INVALID',
                           'Supply subject {run_id: <this run>, old_config_hash: <current hardening_config_hash>, '
                           'new_config_hash: <the hash harden configure reported>}.')
        return
    if kind == 'red-evidence-decision':
        items = {i.get('id') for i in (run.get('plan') or {}).get('work_items', []) if isinstance(i, dict)}
        targets = subject.get('target_ids')
        if (set(subject) != RED_SUBJECT or subject.get('run_id') != run.get('id') or subject.get('item_id') not in items
                or not isinstance(subject.get('behavior_id'), str) or not subject['behavior_id']
                or not isinstance(targets, list) or not all(isinstance(t, str) and t for t in targets)
                or subject.get('choice') not in RED_CHOICES):
            raise _invalid(kind, subject, 'SUBJECT_INVALID',
                           'Supply subject {run_id: <this run>, item_id, behavior_id, target_ids: [the behavior\'s targets], '
                           'choice: one of ' + ', '.join(RED_CHOICES) + '}.')
        return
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


def red_evidence_decision(run: dict, item_id: str, behavior_id: str, choices=('accept-without-red',), targets=None):
    """Task 27i (ruling IA2): (approval key, record) of the person's recorded red-evidence decision for this behavior with
    one of ``choices`` (and, given ``targets``, exactly those target ids: review M1), or None."""
    for key, found in (run.get('human_approvals') or {}).items():
        subject = found.get('subject') if isinstance(found, dict) and isinstance(found.get('subject'), dict) else {}
        if (found.get('kind') == 'red-evidence-decision' and subject.get('item_id') == item_id
                and subject.get('behavior_id') == behavior_id and subject.get('choice') in choices
                and (targets is None or sorted(subject.get('target_ids') or []) == sorted(targets))):
            return key, found
    return None


def require_human_approval(run: dict, kind: str, subject: dict) -> dict:
    found = (run.get('human_approvals') or {}).get(approval_key(kind, subject))
    if not found or found.get('consumed'):  # a gate-change approval is single-use (task 27c round 1 M1)
        raise _required(kind, subject, 'Record one with `run approve`.')
    return found
