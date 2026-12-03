"""Task 27f G4-a (ruling AX4), codex1 W1-code-1. A Codex host's commands run under macOS Seatbelt, which cannot be nested,
so the nested Codex reviewer could not read the review input artifact and returned a blocker. When DevFlow detects that
case (host codex, darwin, CODEX_SANDBOX set in its own environment) it delivers the review input inline itself, as the
exact canonical bytes of the published artifact value, hash-bound in the receipt and under its own budget
(review.reviewer_prompt_max_bytes). The seal is unchanged. Over that budget it refuses before any effect."""
import hashlib
import json
import unittest
from unittest.mock import patch

import test_review_dispatch_scope as scoped_dispatch
from workflow_lib import store
from workflow_lib.store import WorkflowError

NESTED = {'CODEX_SANDBOX': 'seatbelt'}


class NestedSandbox(unittest.TestCase):
    fixture = scoped_dispatch.ScopeDispatch.fixture
    scoped = scoped_dispatch.ScopeDispatch.scoped
    call = scoped_dispatch.ScopeDispatch.call

    def dispatch(self, environment, invocation):
        root, request, backend, policy, package_hash = self.fixture()
        with patch.dict('os.environ', environment), patch('workflow_lib.native_runtime.sys.platform', 'darwin'):
            result = self.call(root, self.scoped(request, package_hash, 'code', invocation), backend, policy, invocation)
        return root, backend, package_hash, result

    def test_detected_nested_sandbox_inlines_the_hash_bound_review_input(self):
        root, backend, package_hash, result = self.dispatch(NESTED, 'nested-1')
        self.assertEqual(result['status'], 'allow', result)
        run = store.read_state(root)['data']['runs']['run']
        package = run['review_packages'][package_hash]
        inline = json.dumps({'package': package}, sort_keys=True, ensure_ascii=False, separators=(',', ':'))
        delivery = run['model_receipts']['nested-1']['review_input_delivery']
        self.assertEqual(delivery['mode'], 'inline')
        self.assertEqual(delivery['sha256'], hashlib.sha256(inline.encode('utf-8')).hexdigest())
        self.assertEqual(delivery['bytes'], len(inline.encode('utf-8')))
        prompt = backend.invoke.call_args[0][1]
        self.assertIn(inline, prompt)
        self.assertIn(delivery['sha256'], prompt)

    def test_without_detection_the_review_input_stays_by_reference(self):
        root, backend, _, result = self.dispatch({'CODEX_SANDBOX': ''}, 'plain-1')
        self.assertEqual(result['status'], 'allow', result)
        run = store.read_state(root)['data']['runs']['run']
        self.assertNotIn('review_input_delivery', run['model_receipts']['plain-1'])
        self.assertNotIn('"package":{', backend.invoke.call_args[0][1])

    def test_over_its_own_budget_refuses_before_any_effect(self):
        with patch('workflow_lib.native_runtime.inline_budget', return_value=100):
            with self.assertRaises(WorkflowError) as caught:
                self.dispatch(NESTED, 'nested-big')
        self.assertEqual(caught.exception.code, 'NESTED_SANDBOX_UNAVAILABLE')
        self.assertEqual(caught.exception.details['limit'], 'review.reviewer_prompt_max_bytes')
        from test_refusal_recovery import assert_entry_parses
        from workflow_lib.recovery import attach
        recovery = attach(caught.exception.code, caught.exception.details,
                          {'root': '/control', 'run_id': 'run', 'argv': ['review', 'dispatch', '--root', '/control',
                                                                        '--run-id', 'run', '--input', 'd.json',
                                                                        '--operation-id', 'nested-big']})['recovery']
        self.assertEqual(recovery[0]['decision'], 'limit-override-approval')
        for entry in recovery:
            assert_entry_parses(self, entry)


    def test_at_the_hard_bound_the_only_action_is_an_unsandboxed_review_host(self):
        """Review F10: the oversized input is DevFlow's own package, which the host cannot shrink."""
        from test_refusal_recovery import assert_entry_parses
        from workflow_lib.recovery import attach
        details = {'host': 'codex', 'limit': 'review.reviewer_prompt_max_bytes', 'measured': 900000, 'effective': 262144}
        argv = ['review', 'dispatch', '--root', '/control', '--run-id', 'run', '--input', 'd.json', '--operation-id', 'x']
        recovery = attach('NESTED_SANDBOX_UNAVAILABLE', details, {'root': '/control', 'run_id': 'run', 'argv': argv})['recovery']
        self.assertEqual([entry['kind'] for entry in recovery], ['command'])
        self.assertEqual(recovery[0]['argv'], argv)
        self.assertIn('Codex sandbox', recovery[0]['inputs']['environment']['do'])
        for entry in recovery:
            assert_entry_parses(self, entry)


if __name__ == '__main__':
    unittest.main()
