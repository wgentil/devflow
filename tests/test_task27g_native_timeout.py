"""Task 27g CX2-F3: a native invocation that runs past its deadline is NATIVE_TIMEOUT, not NATIVE_NETWORK.

codex2's dispatch-branch-test-1 and dispatch-W3-test-7 ran 302.8s and 302.9s against review.invoke_timeout_seconds 300 and
ended NATIVE_NETWORK ("The host could not reach its service") with no network error. A deadline is its own code, and its
recovery is the person's run-scoped review.invoke_timeout_seconds approval, `run set-limit`, then the dispatch again."""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/workflow/scripts'))
from workflow_lib.store import WorkflowError  # noqa: E402
import run as devflow_run  # noqa: E402

RUN = 'run-1'
DISPATCH = ['review', 'dispatch', '--root', '/control', '--run-id', RUN, '--input', 'd.json', '--operation-id', 'dispatch-W3-test-7']


class NativeTimeout(unittest.TestCase):
    def test_a_deadline_is_native_timeout(self):
        from workflow_lib.native_models import run_bounded
        with self.assertRaises(WorkflowError) as caught:
            run_bounded([sys.executable, '-c', 'import time; time.sleep(5)'], str(ROOT), timeout=1)
        self.assertEqual((caught.exception.code, caught.exception.error_kind), ('NATIVE_TIMEOUT', 'timeout'))

    def test_a_connection_failure_stays_native_network(self):
        from workflow_lib.native_models import error_kind
        self.assertEqual(error_kind('connection reset by peer'), 'network')

    def test_an_interruption_by_timeout_is_recorded_and_not_retried_blindly(self):
        from workflow_lib.model_policy import interruption
        record = interruption({'invocation_id': 'i'}, 'timeout', 0)
        self.assertEqual((record['error_kind'], record['retry_allowed']), ('timeout', False))
        interruption({'invocation_id': 'i'}, 'network', 0)  # earlier journals replay unchanged

    def test_the_recovery_is_the_run_scoped_timeout_approval_then_redispatch(self):
        from workflow_lib.recovery import attach
        stop = attach('NATIVE_TIMEOUT', {'status': 'interrupted', 'reason_code': 'NATIVE_TIMEOUT'},
                      {'root': '/control', 'run_id': RUN, 'argv': DISPATCH})
        entries = stop['recovery']
        self.assertEqual((entries[0]['kind'], entries[0]['decision']), ('human-decision', 'limit-override-approval'))
        subject = entries[0]['inputs']['--input']['subject']
        self.assertEqual((subject['run_id'], subject['limit']), (RUN, 'review.invoke_timeout_seconds'))
        set_limit = entries[1]['argv']
        self.assertEqual(set_limit[:2], ['run', 'set-limit'])
        self.assertEqual(set_limit[set_limit.index('--limit') + 1], 'review.invoke_timeout_seconds')
        then = entries[1]['then']
        self.assertEqual(then[:2], ['review', 'dispatch'])
        self.assertNotEqual(then[then.index('--operation-id') + 1], 'dispatch-W3-test-7', 'a new dispatch, not a replay')
        devflow_run.build_parser().parse_args(then)
        self.assertNotIn('network', ' '.join(e.get('note', '') for e in entries).lower())
        for entry in entries:
            devflow_run.build_parser().parse_args(entry['argv'])

    def test_a_dispatch_block_by_timeout_is_registered(self):
        from workflow_lib.review_dispatch import DISPATCH_BLOCK_CODES
        self.assertIn('NATIVE_TIMEOUT', DISPATCH_BLOCK_CODES)

    def test_the_stop_is_the_limit_override_approval(self):
        from workflow_lib.recovery import attach
        from workflow_lib.stop_taxonomy import classify_stop
        stop = {'source': 'cli', 'operation_id': 'op-1', 'run_id': RUN, 'argv': DISPATCH, 'reason_code': 'NATIVE_TIMEOUT',
                'result': 'ok', **attach('NATIVE_TIMEOUT', {}, {'root': '/control', 'run_id': RUN, 'argv': DISPATCH})}
        self.assertEqual(classify_stop(stop, [])['decision'], 'limit-override-approval')

    def test_a_probe_timeout_is_not_the_review_limit(self):
        from workflow_lib.recovery import attach
        probe = ['host', 'model-discover', '--root', '/control', '--binding-id', 'b1', '--revision', '1', '--refresh']
        entries = attach('NATIVE_TIMEOUT', {'timeout_seconds': 30}, {'root': '/control', 'run_id': RUN, 'argv': probe})['recovery']
        self.assertEqual([e['kind'] for e in entries], ['command'])
        self.assertEqual(entries[0]['argv'], probe)
        self.assertIn('30s', entries[0]['note'])

    def test_a_host_reported_timeout_names_both_causes(self):
        """Round 1 minor 5: a host that reports its own timeout is still NATIVE_NETWORK (it may be the connection), and the
        recovery says it may also be a slow service, so the person can raise the limit instead."""
        from workflow_lib.recovery import attach
        entries = attach('NATIVE_NETWORK', {}, {'root': '/control', 'run_id': RUN, 'argv': DISPATCH})['recovery']
        note = ' '.join(e.get('note', '') for e in entries)
        self.assertIn('review.invoke_timeout_seconds', note)


if __name__ == '__main__':
    unittest.main()
