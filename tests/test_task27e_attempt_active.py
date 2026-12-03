"""Task 27e M1-F2: ATTEMPT_ACTIVE at `run reverify`.

The one-active-attempt rule stays. The refusal names the active attempt, and its recovery finishes that attempt (GREEN,
then `run result`) before the refused command runs again; it never discards the attempt with `run abandon`. A refused
command that carries the parser's leading global options (`--binding-id`, `--binding-revision`) is matched on its command
words, not on those options' values (multi-item1, offload lines 99-104)."""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/workflow/scripts'))
sys.path.insert(0, str(ROOT / 'tests'))
from test_refusal_recovery import assert_entry_parses  # noqa: E402
from workflow_lib import stop_taxonomy  # noqa: E402
from workflow_lib.recovery import attach  # noqa: E402
from workflow_lib.reverification import validate_reverification  # noqa: E402
from workflow_lib.stop_taxonomy import classify_stop  # noqa: E402
from workflow_lib.store import WorkflowError  # noqa: E402

RUN = 'multi-item1'
BINDING = ['--binding-id', 'claude-implementer-913a9640', '--binding-revision', '1']


def reverify(item, op):
    return BINDING + ['run', 'reverify', '--root', '/control', '--run-id', RUN, '--item', item, '--operation-id', op]


def run_with_active_reverify():
    """W1's reverify attempt is active; W1 and W2 are complete code items (W2 depends on W1)."""
    plan = {'work_items': [{'id': 'W1', 'kind': 'code', 'dependencies': []},
                           {'id': 'W2', 'kind': 'code', 'dependencies': ['W1']}]}
    active = {'token': 'tok-w1-reverify', 'item_id': 'W1', 'state_version': 7, 'status': 'active', 'result': None,
              'mode': 'reverify'}
    return {'id': RUN, 'status': 'active', 'plan': plan, 'active_attempt': active,
            'items': {'W1': {'status': 'pending', 'attempts': [{'token': 'old-w1'}, active]},
                      'W2': {'status': 'complete', 'attempts': [{'token': 'old-w2'}]}}}


def refusal():
    try:
        validate_reverification(run_with_active_reverify(), 'W2')
    except WorkflowError as exc:
        return exc
    raise AssertionError('reverify with an active attempt was not refused')


def context(argv):
    return {'root': '/control', 'run_id': RUN, 'item_id': 'W2', 'binding_id': 'claude-implementer-913a9640',
            'revision': 1, 'argv': argv}


class ReverifyRefusal(unittest.TestCase):
    def test_refusal_names_the_active_attempt(self):
        exc = refusal()
        self.assertEqual(exc.code, 'ATTEMPT_ACTIVE')
        self.assertEqual(exc.details.get('active_attempt'), 'tok-w1-reverify')
        self.assertEqual(exc.details.get('item_id'), 'W1')
        self.assertEqual(exc.details.get('mode'), 'reverify')

    def test_recovery_finishes_the_active_attempt_and_never_abandons_it(self):
        exc = refusal()
        argv = reverify('W2', 'reverify-W2-v2')
        recovery = attach(exc.code, exc.details, context(argv))['recovery']
        self.assertTrue(recovery)
        for entry in recovery:
            assert_entry_parses(self, entry)
            for step in (entry.get('argv') or [], entry.get('then') or []):
                self.assertNotIn('abandon', step, entry)
        first = recovery[0]
        self.assertEqual(first['argv'][:2], ['build', 'verify'])
        self.assertEqual(first['argv'][first['argv'].index('--attempt-id') + 1], 'tok-w1-reverify')
        self.assertEqual(first['argv'][first['argv'].index('--phase') + 1], 'green')
        self.assertIn('W1', first.get('note', ''))
        result = recovery[1]
        self.assertEqual(result['argv'][:2], ['run', 'result'])
        self.assertEqual(result['argv'][result['argv'].index('--attempt-id') + 1], 'tok-w1-reverify')
        self.assertEqual(recovery[-1]['then'], argv, 'the refused command runs again last')


class BindingPrefixedClassification(unittest.TestCase):
    def test_words_and_path_skip_the_leading_global_options(self):
        argv = reverify('W2', 'x')
        self.assertEqual(stop_taxonomy._words(argv), ('run', 'reverify'))
        self.assertEqual(stop_taxonomy._path(argv), ('run', 'reverify'))
        self.assertEqual(stop_taxonomy._path(['--binding-id=b', '--binding-revision=2', 'run', 'next', '--root', 'r']),
                         ('run', 'next'))

    def stop(self):
        argv = reverify('W2', 'reverify-W2-v2')
        exc = refusal()
        attached = attach(exc.code, exc.details, context(argv))
        return {'source': 'cli', 'operation_id': 'reverify-W2-v2', 'run_id': RUN, 'work_item': 'W2',
                'reason_code': 'ATTEMPT_ACTIVE', 'argv': argv, 'recovery': attached['recovery'], 'result': 'error'}

    def test_a_later_reverify_of_the_same_item_recovers_it(self):
        later = [{'operation_id': 'green-W1', 'run_id': RUN, 'result': 'ok',
                  'argv': BINDING + ['build', 'verify', '--root', '/control', '--run-id', RUN, '--attempt-id', 'tok-w1-reverify',
                                     '--phase', 'green', '--operation-id', 'green-W1']},
                 {'operation_id': 'reverify-W2-v3', 'run_id': RUN, 'result': 'ok', 'argv': reverify('W2', 'reverify-W2-v3')}]
        result = classify_stop(self.stop(), later)
        self.assertEqual(result['class'], 'agent-recovered', result)
        self.assertEqual(result['resolved_by'], {'operation_id': 'reverify-W2-v3', 'command': 'run reverify'})

    def test_a_reverify_of_another_item_does_not_clear_it(self):
        later = [{'operation_id': 'reverify-W1-v3', 'run_id': RUN, 'result': 'ok', 'argv': reverify('W1', 'reverify-W1-v3')}]
        self.assertEqual(classify_stop(self.stop(), later)['class'], 'defect')

    def test_a_prefixed_recovery_from_the_old_catalog_shape_is_matched_too(self):
        """The printed recovery of the multi-item1 run itself: abandon, then the binding-prefixed rerun."""
        argv = reverify('W2', 'reverify-W2-v2')
        stop = {'source': 'cli', 'operation_id': 'reverify-W2-v2', 'run_id': RUN, 'reason_code': 'ATTEMPT_ACTIVE',
                'argv': argv, 'result': 'error',
                'recovery': [{'kind': 'command', 'cli': 'devflow', 'inputs': {}, 'then': argv,
                              'argv': ['run', 'abandon', '--root', '/control', '--run-id', RUN, '--attempt-id', '<attempt-id>',
                                       '--operation-id', 'abandon:W2:1']}]}
        later = [{'operation_id': 'reverify-W2-v3', 'run_id': RUN, 'result': 'ok', 'argv': reverify('W2', 'reverify-W2-v3')}]
        self.assertEqual(classify_stop(stop, later)['class'], 'agent-recovered')


if __name__ == '__main__':
    unittest.main()
