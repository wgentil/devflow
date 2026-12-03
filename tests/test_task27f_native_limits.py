"""Task 27f G4 (rulings AX4, AX5), codex1. LIMIT_ABOVE_EFFECTIVE was found after the dispatch effect was reserved, so an
aborted reservation was journaled and the printed rerun replayed it (SPECIALIST_NOT_DISPATCHED). The limit check now
runs before reserve_dispatch. NATIVE_PROMPT_OVER_LIMIT offers the run-scoped approval first; NATIVE_UNAVAILABLE keeps the
server's error text and does not say "install" when the CLI resolved; REVIEW_REPORT_INVALID surfaces the reviewer's own
stated blocker and recovers a receipt-recorded report by redispatch, never by a host-written --report-json."""
import unittest

import test_review_dispatch_scope as scoped_dispatch
from test_refusal_recovery import assert_entry_parses
from workflow_lib import store
from workflow_lib.recovery import attach
from workflow_lib.store import WorkflowError


class LimitBeforeReserve(unittest.TestCase):
    fixture = scoped_dispatch.ScopeDispatch.fixture
    scoped = scoped_dispatch.ScopeDispatch.scoped
    call = scoped_dispatch.ScopeDispatch.call

    def test_a_brief_budget_refusal_reserves_and_journals_nothing(self):
        root, request, backend, policy, package_hash = self.fixture()
        big = self.scoped(request, package_hash, 'code', 'dispatch-textkit-W1-code-2')
        big['context_max_bytes'] = 262144
        with self.assertRaises(WorkflowError) as caught:
            self.call(root, big, backend, policy, 'dispatch-textkit-W1-code-2')
        self.assertEqual(caught.exception.code, 'LIMIT_ABOVE_EFFECTIVE')
        run = store.read_state(root)['data']['runs']['run']
        self.assertNotIn('dispatch-textkit-W1-code-2', run.get('model_receipts', {}))
        self.assertNotIn('dispatch-textkit-W1-code-2', run.get('effects', {}))
        # The identical request within the effective limit then dispatches under the same invocation id.
        big['context_max_bytes'] = 32768
        result = self.call(root, big, backend, policy, 'dispatch-textkit-W1-code-2')
        self.assertEqual(result['status'], 'allow', result)


CTX = {'root': '/control', 'run_id': 'textkit-helpers', 'state_version': 70,
       'argv': ['review', 'dispatch', '--root', '/control', '--run-id', 'textkit-helpers', '--input', 'd.json',
                '--operation-id', 'dispatch-textkit-W2-code-1']}


class Recoveries(unittest.TestCase):
    def test_prompt_over_limit_offers_the_run_scoped_approval_first(self):
        from workflow_lib.limits import native_prompt_check
        with self.assertRaises(WorkflowError) as caught:
            native_prompt_check(80833, settings={}, run={})
        recovery = attach(caught.exception.code, caught.exception.details, CTX)['recovery']
        self.assertEqual((recovery[0]['kind'], recovery[0]['decision']), ('human-decision', 'limit-override-approval'))
        self.assertIn('settings-change', [entry['kind'] for entry in recovery[1:]])
        for entry in recovery:
            assert_entry_parses(self, entry)
        from workflow_lib.stop_taxonomy import classify_stop
        stop = {'reason_code': 'NATIVE_PROMPT_OVER_LIMIT', 'recovery': recovery, 'argv': CTX['argv']}
        self.assertEqual(classify_stop(stop, [])['class'], 'human-approval')

    def test_unavailable_keeps_the_server_error_and_does_not_say_install(self):
        from workflow_lib.native_models import protocol_error
        error = protocol_error({'code': -32000, 'message': 'Read-only file system: /codex-home/sessions'})
        self.assertEqual(error.code, 'NATIVE_UNAVAILABLE')
        self.assertIn('Read-only file system', str(error))
        self.assertEqual(error.details['phase'], 'protocol')
        recovery = attach(error.code, error.details, CTX)['recovery']
        text = str(recovery).lower()
        self.assertNotIn('install', text)
        self.assertIn('read-only file system', text)
        for entry in recovery:
            assert_entry_parses(self, entry)
        # An executable that could not be resolved keeps the install advice.
        self.assertIn('install', str(attach('NATIVE_UNAVAILABLE', {}, CTX)['recovery']).lower())

    def test_report_invalid_surfaces_the_reviewer_blocker_and_redispatches(self):
        from workflow_lib.reviews import report_invalid
        blocker = ('Required review artifact could not be read. Both filesystem read attempts failed with: sandbox-exec: '
                   'sandbox_apply: Operation not permitted')
        error = report_invalid('review report must bind the package and use a supported verdict',
                               field=['package_hash', 'verdict'], expected={'package_hash': 'p', 'verdict': ['pass']},
                               package_hash='p', reviewer_blockers=[blocker])
        self.assertEqual(error.details['reviewer_blockers'], [blocker])
        context = {'root': '/control', 'run_id': 'textkit-helpers', 'state_version': 64,
                   'argv': ['review', 'record', '--root', '/control', '--run-id', 'textkit-helpers', '--package-hash', 'p',
                            '--actor-id', 'r', '--invocation-ref', 'ref', '--model-invocation-id', 'dispatch-textkit-W1-code-1',
                            '--report-from-receipt', '--operation-id', 'record-textkit-W1-code-1']}
        recovery = attach(error.code, error.details, context)['recovery']
        self.assertEqual(recovery[0]['argv'][:2], ['review', 'dispatch'])
        self.assertNotIn('--report-json', str(recovery))
        self.assertIn('sandbox_apply', recovery[0]['note'])
        for entry in recovery:
            assert_entry_parses(self, entry)


if __name__ == '__main__':
    unittest.main()
