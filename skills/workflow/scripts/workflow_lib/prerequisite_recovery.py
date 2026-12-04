"""AUT-9: a blocked ``review prerequisites`` names the failing checks, their blocker ids and the exact next steps.

Pure data. The blocked result already lists ``reason_codes``, ``questions`` and ``missing_checks``; this adds ``reason_code``
(the first), ``checks`` (each failing check with its detail), ``blocker_ids`` and ``recovery``.
"""
from .recovery import command, human

DETAIL = {
    'BUSINESS_CLARIFICATION_REQUIRED': 'A reviewer or business question is pending and blocks this scope.',
    'IMPLEMENTATION_CONTRACT_MISSING_OR_STALE': 'The implementation contract for this scope is missing or no longer current.',
    'NEIGHBORING_BEHAVIOR_UNASSESSED': 'The implementation contract does not assess neighboring behavior (rows with evidence, or a not-applicable disposition).',
    'PRE_REVIEW_CHECKS_REQUIRED': 'A focused test or configured pre-review check has no current passing proof.',
}


def question_answer(root, run: str, qid: str, version) -> dict:
    """The person's answer to a pending question, then the prerequisites again."""
    root, run = str(root), str(run)
    return human('reviewer-question-answer',
                 ['enforcement', 'answer', '--root', root, '--input', '<answer.json>', '--operation-id', f'answer-{qid}'],
                 inputs={'--input': {'schema': 'clarification-answer', 'run_id': run, 'id': qid,
                                     'question_version': version,
                                     'needs': 'the person\'s answer, material true or false, and their user-message provenance'}},
                 note=f'Pending question {qid}: only the person answers it.',
                 then=['review', 'prerequisites', '--root', root, '--run-id', run, '--input', '<scope.json>'])


def _focused_test(root: str, run: str, check: str, state) -> dict:
    """A missing focused test: GREEN on the item's active attempt (named when the run is given). Task 27g: an item with no
    active attempt whose last attempt is settled is verified again through `run reverify` first."""
    item = check.split(':', 1)[1]
    token = '<attempt-id>'
    active = (state or {}).get('active_attempt') if isinstance((state or {}).get('active_attempt'), dict) else None
    attempts = ((state or {}).get('items', {}).get(item) or {}).get('attempts') or []
    if active and active.get('item_id') == item and isinstance(active.get('token'), str):
        token = active['token']
    verify = ['build', 'verify', '--root', root, '--run-id', run, '--attempt-id', token, '--phase', 'green',
              '--argv-json', '<argv-json>', '--test-path', '<test-path>', '--target-id', '<target-id>']
    inputs = {'--argv-json': {'needs': 'the item\'s focused test command as a JSON array'}}
    complete = ((state or {}).get('items', {}).get(item) or {}).get('status') == 'complete'  # `run reverify` needs it
    if state is not None and active is None and complete and attempts and isinstance(attempts[-1], dict) and attempts[-1].get('status') != 'active':
        return command(['run', 'reverify', '--root', root, '--run-id', run, '--item', item, '--operation-id', f'reverify-{item}'], {},
                       then=verify, note=f'{item} has no active attempt and its last attempt is settled: `run reverify` issues '
                                         f'one; then record a current passing GREEN proof ({check}) with that attempt id, and '
                                         'check prerequisites again.')
    return command(verify, inputs, note=f'Record a current passing GREEN proof ({check}) for the item, then check prerequisites again.')


def questions_opened(before: dict, after: dict, root, run_id: str) -> list:
    """Task 27g F4 (ruling BX4): the questions a review opened (pending now, new or at a new version), each with the
    person's answer as its recovery and the evidence it made stale. Read-only; empty when none."""
    before = before if isinstance(before, dict) else {}
    after = after if isinstance(after, dict) else {}
    was = before.get('clarifications') or {}
    stale = lambda subject, key: {k for k, row in (subject.get(key) or {}).items() if isinstance(row, dict) and row.get('fresh') is False}
    proofs = sorted((stale(after, 'verification_proofs') - stale(before, 'verification_proofs'))
                    | (stale(after, 'verifier_proofs') - stale(before, 'verifier_proofs')))
    def stale_reviews(subject):
        return {row.get('review_id') for rows in (subject.get('reviews') or {}).values() for row in rows or []
                if isinstance(row, dict) and row.get('fresh') is False and row.get('review_id')}
    reviews = sorted(stale_reviews(after) - stale_reviews(before))
    opened = []
    for qid, question in sorted((after.get('clarifications') or {}).items()):
        if not isinstance(question, dict) or question.get('status') != 'pending':
            continue
        prior = was.get(qid)
        if isinstance(prior, dict) and prior.get('version') == question.get('version'):
            continue
        opened.append({'id': qid, 'version': question.get('version'),
                       'item_ids': list(question['scope']) if isinstance(question.get('scope'), list) else None,
                       'invalidated': {'proofs': proofs, 'reviews': reviews},
                       'recovery': [question_answer(root, run_id, qid, question.get('version'))]})
    return opened


def decorate(result: dict, root, run_id: str, run: dict | None = None) -> dict:
    if not isinstance(result, dict) or result.get('status') != 'block' or not result.get('reason_codes'):
        return result
    state = run if isinstance(run, dict) else None
    root, run = str(root), str(run_id)
    codes = list(result['reason_codes'])
    checks, ids, entries = [], [], []
    for code in codes:
        checks.append({'check': code, 'detail': DETAIL.get(code, code)})
        ids.append('prerequisite:' + code)
    for question in result.get('questions') or []:
        qid = str(question.get('id'))
        ids.append('question:' + qid)
        entries.append(question_answer(root, run, qid, question.get('version')))
    if {'IMPLEMENTATION_CONTRACT_MISSING_OR_STALE', 'NEIGHBORING_BEHAVIOR_UNASSESSED'} & set(codes):
        entries.append(command(['review', 'contract', '--root', root, '--run-id', run, '--input', '<contract.json>',
                                '--operation-id', f'contract-{run}'],
                               {'--input': {'schema': 'implementation-contract',
                                            'needs': 'a current contract with neighboring behavior assessed'}},
                               note='Record the current implementation contract for this scope, then check prerequisites again.',
                               then=['review', 'prerequisites', '--root', root, '--run-id', run, '--input', '<scope.json>']))
    for check in result.get('missing_checks') or []:
        ids.append('check:' + str(check))
        if str(check).startswith('focused-test:'):
            entries.append(_focused_test(root, run, str(check), state))
        else:
            entries.append(command(['harden', 'gate', '--root', root, '--input', '<gate.json>', '--operation-id', f'gate-{check}'],
                                   {'--input': {'schema': 'harden-gate', 'run_id': run, 'identifier': str(check)}},
                                   note=f'Run the configured pre-review check {check}, then check prerequisites again.',
                                   then=['review', 'prerequisites', '--root', root, '--run-id', run, '--input', '<scope.json>']))
    if not entries:
        entries.append(command(['run', 'status', '--root', root, '--run-id', run], {}, note='Read the run state for the blocked scope.'))
    return {**result, 'reason_code': codes[0], 'checks': checks, 'blocker_ids': ids, 'recovery': entries}
