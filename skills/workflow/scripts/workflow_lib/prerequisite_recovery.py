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


def decorate(result: dict, root, run_id: str) -> dict:
    if not isinstance(result, dict) or result.get('status') != 'block' or not result.get('reason_codes'):
        return result
    root, run = str(root), str(run_id)
    codes = list(result['reason_codes'])
    checks, ids, entries = [], [], []
    for code in codes:
        checks.append({'check': code, 'detail': DETAIL.get(code, code)})
        ids.append('prerequisite:' + code)
    for question in result.get('questions') or []:
        qid = str(question.get('id'))
        ids.append('question:' + qid)
        entries.append(human('reviewer-question-answer',
                             ['enforcement', 'answer', '--root', root, '--input', '<answer.json>', '--operation-id', f'answer-{qid}'],
                             inputs={'--input': {'schema': 'clarification-answer', 'run_id': run, 'id': qid,
                                                 'question_version': question.get('version'),
                                                 'needs': 'the person\'s answer, material true or false, and their user-message provenance'}},
                             note=f'Pending question {qid}: only the person answers it.',
                             then=['review', 'prerequisites', '--root', root, '--run-id', run, '--input', '<scope.json>']))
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
            entries.append(command(['build', 'verify', '--root', root, '--run-id', run, '--attempt-id', '<attempt-id>', '--phase', 'green',
                                    '--argv-json', '<argv-json>', '--test-path', '<test-path>', '--target-id', '<target-id>'],
                                   {'--argv-json': {'needs': 'the item\'s focused test command as a JSON array'}},
                                   note=f'Record a current passing GREEN proof ({check}) for the item, then check prerequisites again.'))
        else:
            entries.append(command(['harden', 'gate', '--root', root, '--input', '<gate.json>', '--operation-id', f'gate-{check}'],
                                   {'--input': {'schema': 'harden-gate', 'run_id': run, 'identifier': str(check)}},
                                   note=f'Run the configured pre-review check {check}, then check prerequisites again.',
                                   then=['review', 'prerequisites', '--root', root, '--run-id', run, '--input', '<scope.json>']))
    if not entries:
        entries.append(command(['run', 'status', '--root', root, '--run-id', run], {}, note='Read the run state for the blocked scope.'))
    return {**result, 'reason_code': codes[0], 'checks': checks, 'blocker_ids': ids, 'recovery': entries}
