"""Task 27f G5 / W5-F2 (ruling AX6). multi-item2's W1 test reviewer wrote prose before its JSON report. The seal
refused it (review_report_hash None in the receipt), yet `review dispatch` returned ok and the refusal only came at
`review record`, where the host never redispatched on that package. A dispatch whose output is no sealable report now
returns a non-ok outcome (ADVERSARIAL_REVIEW_BLOCKED, reason OUTPUT_NOT_REPORT) with a redispatch recovery under a new
invocation id. The receipt and the seal are unchanged."""
import itertools
import unittest

import test_review_dispatch_scope as scoped_dispatch
from test_refusal_recovery import assert_entry_parses
from workflow_lib import store
from workflow_lib.review_dispatch import decorate_dispatch_block

PROSE = ("I'm checking that the Unicode test string really contains the characters its comment claims. Next I'll write "
         'the JSON review.\n{"verdict":"pass","findings":[]}')


class UnsealedDispatch(unittest.TestCase):
    fixture = scoped_dispatch.ScopeDispatch.fixture
    scoped = scoped_dispatch.ScopeDispatch.scoped
    call = scoped_dispatch.ScopeDispatch.call

    def prose_fixture(self):
        root, request, backend, policy, package_hash = self.fixture()
        refs = itertools.count(1)
        selected = {'provider': 'openai', 'model': 'small-sounding-preferred', 'effort': 'high'}
        backend.invoke.side_effect = lambda *a, **k: {
            'status': 'completed', 'observed': dict(selected), 'observation_source': 'host-invocation-metadata',
            'invocation_ref': 'fixture:prose-%d' % next(refs), 'output': PROSE}
        return root, request, backend, policy, package_hash

    def test_prose_output_is_a_redispatch_block_at_dispatch(self):
        root, request, backend, policy, package_hash = self.prose_fixture()
        dispatch = self.scoped(request, package_hash, 'test', 'dispatch-W1-test-1')
        result = self.call(root, dispatch, backend, policy, 'dispatch-W1-test-1')
        self.assertEqual(result['status'], 'block', result)
        self.assertEqual((result['reason_code'], result['reason']), ('ADVERSARIAL_REVIEW_BLOCKED', 'OUTPUT_NOT_REPORT'))
        receipt = store.read_state(root)['data']['runs']['run']['model_receipts'][result['invocation_id']]
        self.assertIsNone(receipt['review_report_hash'])  # the receipt keeps exactly what the seal said
        self.assertEqual(receipt['status'], 'allow')
        decorated = decorate_dispatch_block(result, root, dispatch)
        self.assertTrue(decorated['recovery'])
        first = decorated['recovery'][0]
        assert_entry_parses(self, first)
        self.assertEqual(first['argv'][:2], ['review', 'dispatch'])
        self.assertNotEqual(first['inputs']['--input'].get('invocation_id'), 'dispatch-W1-test-1')
        self.assertIn('invocation_id', first['inputs']['--input'])
        # An exact replay gives the same outcome, never ok.
        again = self.call(root, dispatch, backend, policy, 'dispatch-W1-test-1')
        self.assertEqual((again['status'], again['reason']), ('block', 'OUTPUT_NOT_REPORT'))

    def test_a_sealed_report_still_dispatches_ok(self):
        root, request, backend, policy, package_hash = self.fixture()
        result = self.call(root, self.scoped(request, package_hash, 'code', 'call-ok'), backend, policy, 'dispatch-ok')
        self.assertEqual(result['status'], 'allow', result)


if __name__ == '__main__':
    unittest.main()
