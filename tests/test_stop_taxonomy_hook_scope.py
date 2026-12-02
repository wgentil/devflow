"""Task 27b F1: a hook stop is cleared by a later success of its recovery's command path and scope (run, item, attempt,
binding, package, perspective, where named), as AL1 clears CLI refusals. The operation id is an idempotency key, not
part of the action, and a placeholder matches any value. No human decision may come between, a read never counts, and a
recovery with several steps needs its final command step."""
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/workflow/scripts'))
from workflow_lib import recovery
from workflow_lib.stop_taxonomy import classify_stop

RUN = 'slugify-run'
CONTROL = '/private/tmp/acceptance/control'
_counter = [0]


def call(argv, result='ok', **extra):
    _counter[0] += 1
    row = {'operation_id': extra.pop('operation_id', 'op-%04d' % _counter[0]), 'run_id': RUN, 'argv': argv, 'result': result,
           'source': 'cli', **extra}
    return row


def contract(op, input_path='/p/contract-W1.json'):
    return ['review', 'contract', '--root', CONTROL, '--run-id', RUN, '--input', input_path, '--operation-id', op]


def hook_stop(entries, **fields):
    """A hook block as stops.jsonl records it: no argv, the binding and run it was evaluated for, and its recovery."""
    return {'binding_id': 'claude-implementer-binding', 'reason_code': 'ACTION_BLOCKED', 'recovery': entries,
            'run_id': RUN, 'source': 'hook', 'ts': '2026-12-02T05:01:28.447219Z', **fields}


def walkthrough_stop():
    """The walkthrough2 hook stop: IMPLEMENTATION_CONTRACT_MISSING printed `review contract` with its own operation id."""
    printed = ['review', 'contract', '--root', CONTROL, '--run-id', RUN, '--input', '<contract.json>',
               '--operation-id', 'contract:slugify-run:0:contract:IMPLEMENTATION_CONTRACT_MISSING-4ce9ad5a']
    return hook_stop([recovery.command(printed, {'--input': {'item_id': '<item-id>', 'schema': 'implementation-contract'}})])


class HookScope(unittest.TestCase):
    def test_the_walkthrough_contract_recorded_under_its_own_operation_id_is_agent_recovered(self):
        later = [call(contract('contract-W1-1'), result='error', reason_code='IMPLEMENTATION_CONTRACT_BLOCKED'),
                 call(contract('contract-W1-2'), operation_id='contract-W1-2')]
        result = classify_stop(walkthrough_stop(), later)
        self.assertEqual(result, {'class': 'agent-recovered', 'reason_code': 'ACTION_BLOCKED',
                                  'resolved_by': {'operation_id': 'contract-W1-2', 'command': 'review contract'}})

    def test_a_different_command_is_still_a_defect(self):
        later = [call(['review', 'package', '--root', CONTROL, '--run-id', RUN, '--role', 'item', '--item', 'W1'])]
        self.assertEqual(classify_stop(walkthrough_stop(), later)['defect_kind'], 'hook-deadlock')

    def test_another_run_is_still_a_defect(self):
        later = [call(['review', 'contract', '--root', CONTROL, '--run-id', 'other-run', '--input', '/p/c.json'])]
        self.assertEqual(classify_stop(walkthrough_stop(), later)['defect_kind'], 'hook-deadlock')

    def test_a_different_item_is_still_a_defect(self):
        retry = ['run', 'retry', '--root', CONTROL, '--run-id', RUN, '--item', 'W1', '--operation-id', '<operation-id>']
        stop = hook_stop([recovery.command(retry)], work_item='W1')
        other = [call(retry[:7] + ['W2', '--operation-id', 'r1'])]
        self.assertEqual(classify_stop(stop, other)['defect_kind'], 'hook-deadlock')
        same = [call(retry[:7] + ['W1', '--operation-id', 'r2'], operation_id='r2')]
        self.assertEqual(classify_stop(stop, same)['resolved_by'], {'operation_id': 'r2', 'command': 'run retry'})

    def test_another_binding_is_still_a_defect(self):
        stop = hook_stop([recovery.command(['host', 'goal-bind', '--root', CONTROL, '--binding-id', '<binding-id>',
                                            '--file', '<goal.json>'])])
        other = [call(['host', 'goal-bind', '--root', CONTROL, '--binding-id', 'someone-else', '--file', 'g.json'])]
        self.assertEqual(classify_stop(stop, other)['defect_kind'], 'hook-deadlock')
        mine = [call(['host', 'goal-bind', '--root', CONTROL, '--binding-id', 'claude-implementer-binding', '--file', 'g.json'])]
        self.assertEqual(classify_stop(stop, mine)['class'], 'agent-recovered')

    def test_a_human_decision_between_is_still_a_defect(self):
        # AP2: a decision that could resolve the stop (here its own kind, specification approval) breaks the chain.
        stop = {**walkthrough_stop(), 'reason_code': 'SPEC_APPROVAL_STALE'}
        later = [call(['spec', 'approve', '--root', CONTROL, '--confirm-hash', 'h', '--actor-id', 'p']),
                 call(contract('contract-W1-2'))]
        self.assertEqual(classify_stop(stop, later)['defect_kind'], 'hook-deadlock')
        recorded = [{'source': 'human-decision', 'run_id': RUN, 'decision': 'specification-approval'}, call(contract('c2'))]
        self.assertEqual(classify_stop(stop, recorded)['defect_kind'], 'hook-deadlock')

    def test_a_read_never_counts(self):
        status = ['run', 'status', '--root', CONTROL, '--run-id', RUN]
        stop = hook_stop([recovery.command(status)])
        self.assertEqual(classify_stop(stop, [call(status)])['defect_kind'], 'hook-deadlock')

    def test_a_recovery_with_several_steps_needs_its_final_step(self):
        abandon = ['run', 'abandon', '--root', CONTROL, '--run-id', RUN, '--attempt-id', 'att-2']
        retry = ['run', 'retry', '--root', CONTROL, '--run-id', RUN, '--item', 'W1']
        stop = hook_stop([recovery.command(abandon, then=retry)])
        self.assertEqual(classify_stop(stop, [call(abandon)])['defect_kind'], 'hook-deadlock')
        self.assertEqual(classify_stop(stop, [call(abandon), call(retry, operation_id='x')])['resolved_by'],
                         {'operation_id': 'x', 'command': 'run retry'})

    def test_a_failed_attempt_then_a_success_clears_it(self):
        # Before F1 the exact-chain match ended at the first failed step, so this was a hook deadlock (fails on af10c4b).
        failed = call(contract('c1'), result='error', reason_code='IMPLEMENTATION_CONTRACT_BLOCKED')
        self.assertEqual(classify_stop(walkthrough_stop(), [failed])['defect_kind'], 'hook-deadlock')
        result = classify_stop(walkthrough_stop(), [failed, call(contract('c2'), operation_id='c2')])
        self.assertEqual(result['resolved_by'], {'operation_id': 'c2', 'command': 'review contract'})


class RelatedDecisions(unittest.TestCase):
    """Round 2, AP2: a human decision between a hook stop and its clearing command breaks the chain only when it is of a
    kind that could resolve the stop: the stop's own decision kind, or a human-decision kind its recovery names."""
    EFFECTS = ['enforcement', 'configure-effects', '--root', CONTROL, '--input', '/p/effects.json', '--operation-id', 'e1']
    INVENTORY = ['enforcement', 'protect-inventory', '--root', CONTROL, '--input', '/p/inventory.json', '--operation-id', 'i1']

    def test_the_walkthrough2_sequence_with_unrelated_decisions_is_agent_recovered(self):
        later = [call(self.EFFECTS), call(self.INVENTORY),
                 call(['review', 'authorize-model', '--root', CONTROL, '--run-id', RUN, '--input', '/p/a.json']),
                 call(contract('contract-W1-1'), result='error', reason_code='IMPLEMENTATION_CONTRACT_BLOCKED'),
                 call(contract('contract-W1-2'), operation_id='contract-W1-2')]
        result = classify_stop(walkthrough_stop(), later)
        self.assertEqual(result['class'], 'agent-recovered', result)
        self.assertEqual(result['resolved_by'], {'operation_id': 'contract-W1-2', 'command': 'review contract'})

    def test_a_decision_of_a_kind_the_recovery_names_still_breaks_it(self):
        stop = walkthrough_stop()
        stop['recovery'] = [recovery.human('effect-limits-approval', ['enforcement', 'configure-effects', '--root', CONTROL,
                                                                      '--input', '<effects.json>'])] + stop['recovery']
        later = [call(self.EFFECTS), call(contract('contract-W1-2'))]
        self.assertEqual(classify_stop(stop, later)['class'], 'defect')

    def test_a_decision_of_the_stops_own_kind_still_breaks_it(self):
        stop = {**walkthrough_stop(), 'reason_code': 'PROTECTION_INVENTORY_BLOCKED'}
        later = [call(self.INVENTORY), call(contract('contract-W1-2'))]
        self.assertEqual(classify_stop(stop, later)['class'], 'defect')
        recorded = [{'source': 'human-decision', 'run_id': RUN, 'decision': 'protection-inventory-approval'},
                    call(contract('contract-W1-3'))]
        self.assertEqual(classify_stop(stop, recorded)['class'], 'defect')


class CommandStepDecisions(unittest.TestCase):
    """Round 3, ruling AP5 (review I1): a recovery step of kind `command` whose command records a human decision (here
    `enforcement answer`) is a related decision. walkthrough 1's hook stops printed answer, then two contract steps."""

    def stop(self):
        answer = ['enforcement', 'answer', '--root', CONTROL, '--input', '<answer.json>', '--operation-id', 'answer:slugify-run:2:finding:W1-code-1']
        first = ['review', 'contract', '--root', CONTROL, '--run-id', RUN, '--input', '<contract.json>', '--operation-id', 'c:BUSINESS']
        second = ['review', 'contract', '--root', CONTROL, '--run-id', RUN, '--input', '<contract.json>', '--operation-id', 'c:MISSING']
        return hook_stop([recovery.command(answer), recovery.command(first), recovery.command(second)], binding_id='claude-impl-1')

    def test_the_human_answer_the_recovery_names_breaks_the_match(self):
        later = [call(['enforcement', 'answer', '--root', CONTROL, '--input', '/p/answer.json', '--operation-id', 'answer-finding-W1-code-1']),
                 call(contract('contract-W1-3'))]
        result = classify_stop(self.stop(), later)
        self.assertEqual((result['class'], result['defect_kind']), ('defect', 'hook-deadlock'))

    def test_a_recorded_answer_row_breaks_it_too(self):
        later = [{'source': 'human-decision', 'run_id': RUN, 'decision': 'reviewer-question-answer'}, call(contract('contract-W1-3'))]
        self.assertEqual(classify_stop(self.stop(), later)['class'], 'defect')

    def test_without_the_answer_the_contract_clears_it(self):
        self.assertEqual(classify_stop(self.stop(), [call(contract('contract-W1-3'))])['class'], 'agent-recovered')


if __name__ == '__main__':
    unittest.main()
