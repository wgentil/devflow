"""Every block a workflow review dispatch can return names a specific recovery (AUT-9, task 27a round 4)."""
import ast
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
LIB = ROOT / 'skills/workflow/scripts/workflow_lib'
sys.path.insert(0, str(ROOT / 'skills/workflow/scripts'))
from workflow_lib import review_dispatch
from workflow_lib.recovery import RECOVERY, recovery_for

# The closed dispatch path: dispatch's own checks, the route it selects, native invoke, and the receipt reducers.
SCANNED = {
    'review_dispatch': ['select_review_route', 'resolve_workflow_review', '_dispatch_workflow_review'],
    'model_policy': ['resolve_profile', 'check_model_receipt', 'check_declared_receipt'],
    'review_authorizations': ['resolve_authorized_review'],
    'native_runtime': ['invoke'],
    'hosts': ['apply_native_event'],
}
# Codes those functions name that never reach a review dispatch as a block.
NOT_DISPATCH_BLOCKS = {
    'DETERMINISTIC', 'ADVISORY', 'MODEL_OBSERVED', 'MODEL_OBSERVED_EFFORT_DECLARED',  # allow results
    # task-routing only: invoke refuses task classification for a specialist review before these are reached
    'ROUTING_CONTROLS_*', 'ROUTING_ESCALATION_CONTROLS', 'ROUTING_CONFIGURATION_CHANGED',
    'ESCALATION_PREDECESSOR_MISMATCH', 'WORKER_PARTIAL',
}


def _default(call):
    if isinstance(call, ast.Call) and getattr(call.func, 'attr', None) == 'get' and len(call.args) > 1 \
            and isinstance(call.args[1], ast.Constant):
        return call.args[1].value
    return None


def _codes(node):
    found = set()
    for n in ast.walk(node):
        values = []
        if isinstance(n, ast.Dict):
            values = [v for k, v in zip(n.keys, n.values) if isinstance(k, ast.Constant) and k.value == 'reason_code']
        elif isinstance(n, ast.keyword) and n.arg == 'reason_code':
            values = [n.value]
        for v in values:
            if isinstance(v, ast.Constant) and isinstance(v.value, str):
                found.add(v.value)
            elif isinstance(v, ast.BinOp) and isinstance(v.left, ast.Constant):
                found.add(v.left.value + '*')
            elif _default(v):
                found.add(_default(v))
    return found


def _functions(module):
    tree = ast.parse((LIB / (module + '.py')).read_text())
    return tree, {n.name: n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)}


def scanned_codes():
    codes = set()
    for module, names in SCANNED.items():
        _, functions = _functions(module)
        for name in names:
            codes |= _codes(functions[name])
    # The native-abort receipt (an unlaunched specialist) and its default code.
    _, functions = _functions('hosts')
    for n in ast.walk(functions['apply_host_event']):
        if isinstance(n, ast.If) and isinstance(n.test, ast.Compare) and any(
                isinstance(c, ast.Constant) and c.value == 'native-abort' for c in n.test.comparators):
            codes |= _codes(n)
    # NativeError('<kind>') becomes NATIVE_<KIND>; error_kind() classifies host messages into the same kinds.
    tree, functions = _functions('native_models')
    kinds = {n.args[0].value for n in ast.walk(tree) if isinstance(n, ast.Call) and getattr(n.func, 'id', None) == 'NativeError'
             and n.args and isinstance(n.args[0], ast.Constant)}
    for n in ast.walk(functions['error_kind']):
        if isinstance(n, ast.Tuple) and len(n.elts) == 2 and isinstance(n.elts[0], ast.Constant) and isinstance(n.elts[1], ast.Tuple):
            kinds.add(n.elts[0].value)
    codes |= {'NATIVE_' + kind.upper().replace('-', '_') for kind in kinds}
    return codes


class DispatchBlockCodes(unittest.TestCase):
    def test_the_list_is_complete(self):
        found = scanned_codes() - NOT_DISPATCH_BLOCKS
        self.assertEqual(found - review_dispatch.DISPATCH_BLOCK_CODES, set(),
                         'A dispatch path returns a block code the list does not name.')
        self.assertEqual(review_dispatch.DISPATCH_BLOCK_CODES - found, set(), 'The list names a code no path returns.')

    def test_every_code_has_a_specific_catalog_recovery(self):
        context = {'root': '/control', 'run_id': 'run', 'binding_id': 'binding', 'revision': 1,
                   'argv': ['review', 'dispatch', '--root', '/control', '--run-id', 'run']}
        details = {'scope': {'perspective': 'code', 'package_hash': 'a' * 64}}
        for code in sorted(review_dispatch.DISPATCH_BLOCK_CODES):
            with self.subTest(code=code):
                self.assertIn(code, RECOVERY)
                entries = recovery_for(code, {'reason_code': code, **details}, context)
                self.assertTrue(entries, 'An empty recovery reaches users.')
                self.assertNotEqual([e.get('argv', [])[:2] for e in entries], [['run', 'status']],
                                    'A generic run status is not the next step.')

    def test_an_unencodable_final_answer_redispatches_that_perspective(self):
        context = {'root': '/control', 'run_id': 'run'}
        entries = recovery_for('UNENCODABLE_FINAL_ANSWER',
                               {'scope': {'perspective': 'security', 'package_hash': 'b' * 64}}, context)
        self.assertEqual(entries[0]['argv'][:2], ['review', 'dispatch'])
        self.assertEqual(entries[0]['inputs']['--input']['perspective'], 'security')
        self.assertEqual(entries[0]['inputs']['--input']['package_hash'], 'b' * 64)


class UnknownCodeFallback(unittest.TestCase):
    def call(self, block):
        with mock.patch.object(review_dispatch, '_dispatch_workflow_review', return_value=block):
            return review_dispatch.dispatch_workflow_review(tempfile.gettempdir(), {'run_id': 'run'}, 'op')

    def test_an_unregistered_code_returns_the_block_named_never_raises(self):
        out = self.call({'status': 'block', 'reason_code': 'SOME_FUTURE_CODE'})
        self.assertEqual(out['status'], 'block')
        self.assertEqual(out['blocker_ids'], ['review-dispatch:SOME_FUTURE_CODE'])
        self.assertEqual(out['recovery'][0]['argv'][:2], ['run', 'status'])
        self.assertIn('SOME_FUTURE_CODE', out['recovery'][0]['note'])

    def test_the_fallback_names_the_next_action_when_present(self):
        out = self.call({'status': 'block', 'reason_code': 'SOME_FUTURE_CODE', 'next_action': 'inspect-review-receipt-and-reconcile-if-uncertain'})
        self.assertIn('inspect-review-receipt-and-reconcile-if-uncertain', out['recovery'][0]['note'])
        self.assertIn('SOME_FUTURE_CODE', out['recovery'][0]['note'])


if __name__ == '__main__':
    unittest.main()
