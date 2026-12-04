"""Task 27g TEST_INTEGRITY_BLOCKED (multi-item3 op 788a836f): a RED passed a `--test-path` the item does not declare.

The equality check between the declared inputs and the verified paths is unchanged. The refusal now names the undeclared
and missing paths, and its recovery runs `build verify` again with exactly the declared `--test-path` set, then (only if
the extra file is meant to be an input) `build extend-tests` adding it. The RED that follows resolves the stop."""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/workflow/scripts'))
sys.path.insert(0, str(ROOT / 'tests'))
from workflow_lib.store import WorkflowError  # noqa: E402
import run as devflow_run  # noqa: E402

RUN = 'run-acc-1'
DECLARED = 'tests/test_whitespace.py'
EXTRA = 'tools/test_runner_v2.py'
RED = ['build', 'verify', '--root', '/control', '--run-id', RUN, '--attempt-id', 'att-1', '--phase', 'red',
       '--argv-json', 'argv.json', '--test-path', DECLARED, '--test-path', EXTRA, '--target-id', 'test_ws',
       '--operation-id', 'W1-red']


def refused(declared=(DECLARED,), given=(DECLARED, EXTRA)):
    from workflow_lib.test_integrity import verification_integrity_contract
    item = {'id': 'W1', 'verification_inputs': list(declared), 'verification_target_ids': ['test_ws']}
    try:
        verification_integrity_contract({}, item, {name: 'h' for name in given}, ['test_ws'], [], 'json', None)
    except WorkflowError as exc:
        return exc
    raise AssertionError('not refused')


def recovery(exc, argv=RED):
    from workflow_lib.recovery import attach
    return attach(exc.code, exc.details, {'root': '/control', 'run_id': RUN, 'item_id': 'W1', 'attempt_id': 'att-1', 'argv': argv})


class DeclaredPaths(unittest.TestCase):
    def test_the_refusal_names_the_undeclared_path(self):
        exc = refused()
        self.assertEqual((exc.code, exc.message), ('TEST_INTEGRITY_BLOCKED', 'Approved item must declare all verification inputs.'))
        self.assertEqual((exc.details.get('undeclared'), exc.details.get('missing'), exc.details.get('contract')),
                         ([EXTRA], [], 'declaration'))

    def test_the_recovery_verifies_again_with_exactly_the_declared_paths_then_offers_the_extension(self):
        entries = recovery(refused())['recovery']
        first = entries[0]['argv']
        self.assertEqual(first[:2], ['build', 'verify'])
        self.assertEqual([first[i + 1] for i, w in enumerate(first) if w == '--test-path'], [DECLARED])
        self.assertEqual(first[first.index('--phase') + 1], 'red')
        self.assertIn(EXTRA, entries[0]['note'])
        devflow_run.build_parser().parse_args(first)
        self.assertEqual(entries[1]['argv'][:2], ['build', 'extend-tests'])
        self.assertIn(EXTRA, entries[1]['inputs']['--input']['input_paths'])
        devflow_run.build_parser().parse_args(entries[1]['argv'])

    def test_the_red_that_follows_resolves_the_stop(self):
        from workflow_lib.stop_taxonomy import classify_stop
        stop = {'source': 'cli', 'operation_id': 'op-1', 'run_id': RUN, 'work_item': 'W1', 'argv': RED,
                'reason_code': 'TEST_INTEGRITY_BLOCKED', 'result': 'error', **recovery(refused())}
        fixed = [w for i, w in enumerate(RED) if not (w == EXTRA or (w == '--test-path' and RED[i + 1] == EXTRA))]
        later = [{'operation_id': 'op-2', 'run_id': RUN, 'argv': fixed, 'result': 'ok'}]
        self.assertEqual(classify_stop(stop, later)['class'], 'agent-recovered')

    def test_an_item_with_no_declarations_keeps_the_declaration_recovery(self):
        exc = refused(declared=())
        entries = recovery(exc)['recovery']
        self.assertNotIn('undeclared', exc.details)
        self.assertEqual(entries[0]['argv'][:2], ['build', 'extend-tests'])


if __name__ == '__main__':
    unittest.main()
