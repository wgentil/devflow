"""Task 27i-3 item 5 (ruling: the redispatch names the prior invocation_id).

When `review record` refuses a reviewer's report on a mechanical field and names the expected value (ORACLE_REVIEW_REQUIRED,
REVIEW_REPORT_INVALID), the host used to relay that value in its own prompt. Now the redispatch input names the refused
report's invocation in `correction_of`; DevFlow reloads that receipt, revalidates it exactly as `review record` does, and
appends its own correction note (the field, the rule and the expected value) to the fixed brief. The host never relays the
value, the receipt records the correction, and a `correction_of` that names no such refusal refuses before any effect."""
import hashlib
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/workflow/scripts'))
sys.path.insert(1, str(ROOT / 'tests'))
import test_review_dispatch_scope as scoped_dispatch  # noqa: E402
from test_refusal_recovery import assert_entry_parses  # noqa: E402
from workflow_lib import store  # noqa: E402
from workflow_lib.adversarial_reviews import specialist_prompt  # noqa: E402
from workflow_lib.recovery import attach  # noqa: E402
from workflow_lib.store import WorkflowError  # noqa: E402

BRIEFS = ROOT / 'definitions/reviewer-briefs.json'


def brief(key):
    return json.loads(BRIEFS.read_text(encoding='utf-8'))['briefs'][key]


class Correction(unittest.TestCase):
    fixture = scoped_dispatch.ScopeDispatch.fixture
    scoped = scoped_dispatch.ScopeDispatch.scoped
    call = scoped_dispatch.ScopeDispatch.call

    def refused_first(self):
        """The fixture reviewer's report omits package_hash, which `review record` refuses naming the expected value."""
        root, request, backend, policy, package_hash = self.fixture()
        first = self.call(root, self.scoped(request, package_hash, 'code', 'first'), backend, policy, 'first')
        self.assertEqual(first['status'], 'allow', first)
        return root, request, backend, policy, package_hash

    def test_a_redispatch_naming_the_refused_report_gets_devflows_own_correction_note(self):
        root, request, backend, policy, package_hash = self.refused_first()
        again = {**self.scoped(request, package_hash, 'code', 'second'), 'correction_of': 'first'}
        result = self.call(root, again, backend, policy, 'second')
        self.assertEqual(result['status'], 'allow', result)
        task = backend.invoke.call_args[0][1].split('\nTask:\n', 1)[1]
        fixed = brief('branch/code')
        self.assertTrue(task.startswith(fixed), task[:200])
        self.assertTrue(task.endswith(specialist_prompt('')), task[-300:])
        note = task[len(fixed):len(task) - len(specialist_prompt(''))]
        self.assertIn('package_hash', note)
        self.assertIn(package_hash, note, 'DevFlow states the expected value itself')
        self.assertIn('first', note)
        receipt = store.read_state(root)['data']['runs']['run']['model_receipts']['second']
        correction = receipt['review_correction']
        self.assertEqual((correction['of'], correction['reason_code'], correction['field']),
                         ('first', 'REVIEW_REPORT_INVALID', 'package_hash'))
        expected = json.dumps({'package_hash': package_hash}, sort_keys=True, ensure_ascii=False, separators=(',', ':'))
        self.assertEqual(correction['expected_sha256'], hashlib.sha256(expected.encode('utf-8')).hexdigest())

    def test_a_correction_of_that_names_no_refused_report_refuses_before_any_effect(self):
        root, request, backend, policy, package_hash = self.refused_first()
        for name, target in (('unknown', 'no-such-invocation'), ('other-perspective', None)):
            with self.subTest(name=name):
                if target is None:
                    self.call(root, self.scoped(request, package_hash, 'test', 'test-1'), backend, policy, 'test-1')
                    target = 'test-1'
                calls = backend.invoke.call_count
                again = {**self.scoped(request, package_hash, 'code', 'retry-' + name), 'correction_of': target}
                with self.assertRaises(WorkflowError) as caught:
                    self.call(root, again, backend, policy, 'retry-' + name)
                self.assertEqual(caught.exception.code, 'REVIEW_CORRECTION_UNAVAILABLE')
                self.assertEqual(backend.invoke.call_count, calls)
                run = store.read_state(root)['data']['runs']['run']
                self.assertNotIn('retry-' + name, run.get('native_invocations', {}))
                self.assertNotIn('retry-' + name, run.get('effects', {}))
                argv = ['review', 'dispatch', '--root', str(root), '--run-id', 'run', '--input', 'd.json',
                        '--operation-id', 'retry-' + name]
                recovery = attach(caught.exception.code, caught.exception.details,
                                  {'root': str(root), 'run_id': 'run', 'argv': argv})['recovery']
                self.assertTrue(recovery)
                for entry in recovery:
                    assert_entry_parses(self, entry)


class Recovery(unittest.TestCase):
    CTX = {'root': '/control', 'run_id': 'run',
           'argv': ['review', 'record', '--root', '/control', '--run-id', 'run', '--package-hash', 'pkg', '--actor-id', 'rev',
                    '--invocation-ref', 'ref', '--model-invocation-id', 'refused-inv', '--report-from-receipt']}

    def test_a_field_refusal_names_the_refused_invocation_and_never_relays_the_expected_value(self):
        details = {'field': 'test_oracles[0].clarification_binding', 'rule': "exactly the GREEN contract's clarification_binding",
                   'perspective': 'test', 'expected': 'a' * 64, 'package_hash': 'pkg'}
        recovery = attach('ORACLE_REVIEW_REQUIRED', details, self.CTX)['recovery']
        dispatch = recovery[0]
        self.assertEqual(dispatch['argv'][:2], ['review', 'dispatch'])
        self.assertEqual(dispatch['inputs']['--input']['correction_of'], 'refused-inv')
        self.assertNotIn('a' * 64, json.dumps(recovery))
        self.assertNotIn('in the prompt', dispatch.get('note', ''))
        for entry in recovery:
            assert_entry_parses(self, entry)


if __name__ == '__main__':
    unittest.main()
