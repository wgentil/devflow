"""Task 27f round 1, review F3. The inline budget was checked before reserve_dispatch against the inline review input
plus the host's raw prompt, but the final prompt also holds the scoped host brief (bounded by context.brief_max_bytes).
A package that fit the early check could fail after the effect was reserved, journaling a :native-abort that the
limit-approval rerun (same invocation id) would replay. The early check now bounds the whole final prompt."""
import json
import unittest
from unittest.mock import patch

import test_review_dispatch_scope as scoped_dispatch
from test_task27f_nested_sandbox import NESTED
from workflow_lib import store
from workflow_lib.native_runtime import inline_review_input
from workflow_lib.store import WorkflowError


class InlineBudget(unittest.TestCase):
    fixture = scoped_dispatch.ScopeDispatch.fixture
    scoped = scoped_dispatch.ScopeDispatch.scoped
    call = scoped_dispatch.ScopeDispatch.call

    def test_a_package_that_fits_beside_the_raw_prompt_but_not_the_brief_is_refused_before_reserve(self):
        root, request, backend, policy, package_hash = self.fixture()
        run = store.read_state(root)['data']['runs']['run']
        from workflow_lib.stored_records import require_package
        inline = inline_review_input(require_package(run['review_packages'][package_hash]))
        dispatch = self.scoped(request, package_hash, 'code', 'inline-gap-1')
        old_early = inline['record']['bytes'] + len(dispatch['prompt'].encode()) + 64  # what the round-0 check measured
        with patch.dict('os.environ', NESTED), patch('workflow_lib.native_runtime.sys.platform', 'darwin'):
            with patch('workflow_lib.native_runtime.inline_budget', return_value=old_early):
                with self.assertRaises(WorkflowError) as caught:
                    self.call(root, dispatch, backend, policy, 'inline-gap-1')
            self.assertEqual(caught.exception.code, 'NESTED_SANDBOX_UNAVAILABLE')
            run = store.read_state(root)['data']['runs']['run']
            self.assertNotIn('inline-gap-1', run.get('model_receipts', {}))
            self.assertNotIn('inline-gap-1', run.get('effects', {}))
            # After the person's approval raises the limit, the same request and invocation id dispatch (no replayed abort).
            result = self.call(root, dispatch, backend, policy, 'inline-gap-1')
        self.assertEqual(result['status'], 'allow', result)
        self.assertNotIn('replayed', result)
        self.assertIn(json.dumps(inline['record']['sha256'])[1:-1], backend.invoke.call_args[0][1])


if __name__ == '__main__':
    unittest.main()
