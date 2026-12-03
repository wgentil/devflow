"""Task 27f G1-a (ruling AX1, GitHub #16). A `request-changes` item review reopens the item, so the other perspectives'
reports on the same package can no longer count. multi-item2 lost three reviewer invocations: dispatch did not stop
them, and `review record` refused each with a bare ValueError and no recovery. Now both refuse ITEM_REVIEW_SUPERSEDED,
naming why (item-reopened, attempt-changed, governing-changed or not-review-candidate) and the re-review path."""
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/workflow/scripts'))
sys.path.insert(0, str(ROOT / 'tests'))
from test_hosts import host_state  # noqa: E402
from test_refusal_recovery import assert_entry_parses  # noqa: E402
from workflow_lib.recovery import attach  # noqa: E402
from workflow_lib.review_dispatch import dispatch_workflow_review  # noqa: E402
from workflow_lib.reviews import validate_item_review_scope  # noqa: E402
from workflow_lib.store import WorkflowError, read_state, transact  # noqa: E402

PACKAGE = {'schema_version': 2, 'role': 'item', 'item_id': 'W1', 'package_hash': 'pkg', 'item_attempt_token': 't',
           'governing_digest': 'gov'}


def reopened_run():
    """W1 complete on attempt t, then a code-perspective request-changes review on package pkg reopened it."""
    run = host_state()['runs']['run']
    run.update(governing_digest='gov', active_attempt=None, review_packages={'pkg': dict(PACKAGE)},
               items={'W1': {'status': 'pending', 'attempts': [{'token': 't', 'status': 'verified'}]}},
               reviews={'item': [{'review_id': 'rev-code-1', 'item_id': 'W1', 'perspective': 'code', 'package_hash': 'pkg',
                                  'verdict': 'request-changes', 'fresh': False}]})
    return run


CTX = {'root': '/control', 'run_id': 'run', 'state_version': 9,
       'argv': ['review', 'record', '--root', '/control', '--run-id', 'run', '--package-hash', 'pkg',
                '--actor-id', 'rev-test', '--invocation-ref', 'ref', '--model-invocation-id', 'inv', '--report-from-receipt']}


class RecordTime(unittest.TestCase):
    def refusal(self, run, package=PACKAGE):
        with self.assertRaises(WorkflowError) as caught:
            validate_item_review_scope(run, dict(package), {'item_id': 'W1'})
        self.assertEqual(caught.exception.code, 'ITEM_REVIEW_SUPERSEDED')
        self.assertIsInstance(caught.exception, ValueError)  # the reducer still wraps it as INVALID_EVENT on replay
        return caught.exception

    def test_reopened_item_names_the_reopening_review_and_the_re_review_path(self):
        error = self.refusal(reopened_run())
        self.assertEqual(error.details['reason'], 'item-reopened')
        self.assertEqual(error.details['reopened_by_review_id'], 'rev-code-1')
        self.assertEqual((error.details['item_id'], error.details['package_hash']), ('W1', 'pkg'))
        recovery = attach(error.code, error.details, CTX)['recovery']
        self.assertTrue(recovery)
        self.assertEqual(recovery[0]['argv'][:2], ['run', 'retry'])
        self.assertIn('W1', recovery[0]['argv'])
        self.assertIn('review package', recovery[0]['note'])
        for entry in recovery:
            assert_entry_parses(self, entry)

    def test_attempt_and_governing_changes_are_named(self):
        run = reopened_run()
        run['items']['W1'] = {'status': 'complete', 'attempts': [{'token': 't'}, {'token': 't2'}]}
        error = self.refusal(run)
        self.assertEqual(error.details['reason'], 'attempt-changed')
        self.assertEqual((error.details['package_attempt_token'], error.details['current_attempt_token']), ('t', 't2'))
        run = reopened_run()
        run['items']['W1']['status'] = 'complete'
        run['governing_digest'] = 'gov-2'
        error = self.refusal(run)
        self.assertEqual(error.details['reason'], 'governing-changed')
        for reason_run in (run,):
            for entry in attach(error.code, error.details, CTX)['recovery']:
                assert_entry_parses(self, entry)

    def test_a_current_complete_item_is_still_accepted(self):
        run = reopened_run()
        run['items']['W1']['status'] = 'complete'
        validate_item_review_scope(run, dict(PACKAGE), {'item_id': 'W1'})


class DispatchTime(unittest.TestCase):
    def test_dispatch_on_a_reopened_item_refuses_before_any_binding_or_effect(self):
        with tempfile.TemporaryDirectory() as temporary:
            project = Path(temporary) / 'project'
            project.mkdir()
            subprocess.run(['git', 'init', '-q', str(project)], check=True)
            control = Path(temporary) / 'control'
            state = host_state(str(project))
            state['runs']['run'] = {**reopened_run(), 'repositories': {'repo': {'location': str(project)}}}
            transact(control, 0, 'fixture', {'kind': 'fixture', 'payload': state})
            before = read_state(control)
            request = {'run_id': 'run', 'role': 'item', 'item_id': 'W1', 'package_hash': 'pkg', 'perspective': 'test',
                       'invocation_id': 'dispatch-W1-test-1', 'host': 'codex'}
            with self.assertRaises(WorkflowError) as caught:
                dispatch_workflow_review(control, request, 'dispatch-W1-test-1')
            self.assertEqual(caught.exception.code, 'ITEM_REVIEW_SUPERSEDED')
            self.assertEqual(caught.exception.details['reason'], 'item-reopened')
            after = read_state(control)
            self.assertEqual(after['version'], before['version'])
            self.assertFalse(after['data'].get('host_bindings'))


if __name__ == '__main__':
    unittest.main()
