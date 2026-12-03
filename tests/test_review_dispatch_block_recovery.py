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
    'review_dispatch': ['select_review_route', 'resolve_workflow_review', '_dispatch_workflow_review',
                        'unsealed_report_block'],  # task 27f G5: a completed review with no report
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


def cli(argv):
    import contextlib, io, json
    import run as devflow_run
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = devflow_run.main([str(a) for a in argv])
    return code, json.loads(out.getvalue().strip().splitlines()[-1])


class DispatchBoundary(unittest.TestCase):
    """The agent sees blocker ids and the specific recovery at the CLI; the library and the journal stay undecorated."""

    def setUp(self):
        from host_isolation import isolate_hosts
        isolate_hosts(self)  # fake codex/claude on PATH; a real host start fails the test

    def dispatch(self, root, request, operation):
        import json
        path = Path(tempfile.mkdtemp()) / 'dispatch.json'
        self.addCleanup(lambda: path.unlink(missing_ok=True))
        path.write_text(json.dumps(request))
        return cli(['review', 'dispatch', '--root', root, '--run-id', request.get('run_id', 'run'), '--input', path,
                    '--operation-id', operation])

    def test_an_unencodable_final_answer_prints_the_redispatch_and_journals_nothing_extra(self):
        import test_codex_report_phase_corrections as corrections
        import test_codex_report_phases as phases
        from workflow_lib import native_runtime, store, sqlite_store
        values = [phases.item('c', phases.FINAL, 'commentary'), phases.item('f', '\ud800', 'final_answer')]
        for initialize in (corrections.legacy_root, sqlite_store.initialize_store):
            with self.subTest(storage=initialize.__name__):
                owner = corrections.CodexReportCorrectionTests()
                self.addCleanup(owner.doCleanups)
                helper, root, request, backend = owner.owned_review(initialize, values)
                with mock.patch.object(native_runtime, 'policy', return_value=helper.policy()), \
                     mock.patch.object(native_runtime, 'CodexBackend', return_value=backend):
                    request = {**request, 'run_id': 'run'}  # what the CLI sends, so the CLI call replays this one
                    library = review_dispatch.dispatch_workflow_review(root, request, 'specialist-op')
                    code, out = self.dispatch(root, request, 'specialist-op')
                self.assertEqual((code, out['status'], out['reason_code']), (0, 'block', 'UNENCODABLE_FINAL_ANSWER'))
                self.assertIn('review-dispatch:UNENCODABLE_FINAL_ANSWER', out['blocker_ids'])
                journaled = store.read_state(root)['data']['runs']['run']['model_receipts']['specialist']
                self.assertEqual(out['recovery'][0]['argv'][:2], ['review', 'dispatch'])
                self.assertEqual(out['recovery'][0]['inputs']['--input']['perspective'], journaled['scope']['perspective'])
                # The library return is the journaled receipt; nothing decorates either.
                self.assertEqual({k: v for k, v in library.items() if k != 'next_action'}, journaled)
                for value in (library, journaled):
                    self.assertNotIn('recovery', value)
                    self.assertNotIn('blocker_ids', value)

    def test_an_unregistered_code_prints_the_named_fallback_never_raises(self):
        import test_review_dispatch as fixtures
        helper = fixtures.ReviewDispatchTests()
        self.addCleanup(helper.doCleanups)
        root, _, request, _ = helper.native_fixture()
        for next_action in (None, 'inspect-review-receipt-and-reconcile-if-uncertain'):
            block = {'status': 'block', 'reason_code': 'SOME_FUTURE_CODE', **({'next_action': next_action} if next_action else {})}
            with self.subTest(next_action=next_action), \
                 mock.patch.object(review_dispatch, '_dispatch_workflow_review', return_value=dict(block)):
                self.assertEqual(review_dispatch.dispatch_workflow_review(root, request, 'x'), block, 'The library never decorates.')
                code, out = self.dispatch(root, request, 'future-' + str(bool(next_action)))
                self.assertEqual((code, out['status'], out['blocker_ids']), (0, 'block', ['review-dispatch:SOME_FUTURE_CODE']))
                self.assertEqual(out['recovery'][0]['argv'][:2], ['run', 'status'])
                self.assertIn('SOME_FUTURE_CODE', out['recovery'][0]['note'])
                if next_action:
                    self.assertIn(next_action, out['recovery'][0]['note'])


if __name__ == '__main__':
    unittest.main()
