"""Authorised additive regressions; locked phase targets remain untouched."""
import copy
import hashlib
import json
from pathlib import Path
import sys
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/workflow/scripts'))
from workflow_lib import native_models, native_runtime, review_dispatch, store, sqlite_store
from control_store_fixtures import legacy_root
import test_codex_report_phases as phases
import test_review_dispatch as review_fixtures
import test_hook_body_refs as reports


class CodexReportCorrectionTests(unittest.TestCase):
    def owned_review(self, initialize, values=None):
        helper = review_fixtures.ReviewDispatchTests()
        self.addCleanup(helper.doCleanups)
        original = store.transact
        def seed(root, *args, **kwargs):
            if not Path(root).exists():
                initialize(Path(root))
            return original(root, *args, **kwargs)
        with mock.patch.object(store, 'transact', side_effect=seed):
            root, project, request, old_backend = helper.native_fixture()
        if values is None:
            return helper, root, request, old_backend
        backend, rpc = phases.configured(values)
        original_request = rpc.request
        def request_rpc(method, params):
            value = original_request(method, params)
            if method == 'thread/start':
                value.update(modelProvider='openai', model='small-sounding-preferred', reasoningEffort='high')
            return value
        rpc.request = request_rpc
        backend.identity = lambda: old_backend.identity()
        backend.discover = lambda: old_backend.discover()
        backend.closed = False
        original_close = backend.close
        def close():
            backend.closed = True
            original_close()
        backend.close = close
        return helper, root, request, backend

    def call(self, fixture):
        helper, root, request, backend = fixture
        with mock.patch.object(native_runtime, 'policy', return_value=helper.policy()), \
             mock.patch.object(native_runtime, 'CodexBackend', return_value=backend):
            return review_dispatch.dispatch_workflow_review(root, request, 'specialist-op')

    def test_surrogate_commentary_retained_losslessly_with_valid_final(self):
        values = [phases.item('c', '\ud800', 'commentary'),
                  phases.item('f', phases.FINAL, 'final_answer')]
        values[0]['owned_extra']['surrogate'] = '\udfff'
        for initialize in (legacy_root, sqlite_store.initialize_store):
            with self.subTest(storage=initialize.__name__):
                fixture = self.owned_review(initialize, values)
                problem = None
                try:
                    receipt = self.call(fixture)
                except UnicodeError as exc:
                    problem = type(exc).__name__
                self.assertIsNone(problem, 'Decoded commentary must be retained without encoding failure.')
                self.assertEqual(receipt['status'], 'allow')
                root = fixture[1]
                raw = (root / receipt['agent_messages_ref']).read_bytes()
                evidence = json.loads(raw)
                self.assertEqual(evidence['items'], values, 'Never replace code units or discard items.')
                self.assertEqual(raw, json.dumps(evidence, sort_keys=True, ensure_ascii=True,
                    separators=(',', ':')).encode('utf-8'), 'Canonical ASCII escaping is deterministic and lossless.')
                self.assertEqual(hashlib.sha256(raw).hexdigest(), receipt['agent_messages_hash'])
                self.assertEqual(native_runtime.inspect_agent_messages(root, receipt), evidence)
                self.assertEqual((root / receipt['output_ref']).read_bytes(), phases.FINAL.encode('utf-8'))
                self.assertTrue(receipt['review_report_hash'])
                self.assertTrue(fixture[3].closed)
                self.assertTrue(self.call(fixture)['replayed'])

    def test_surrogate_final_is_terminal_unsealed_and_never_parsed(self):
        values = [phases.item('c', phases.FINAL, 'commentary'),
                  phases.item('f', '\ud800', 'final_answer')]
        from workflow_lib import adversarial_reviews
        for initialize in (legacy_root, sqlite_store.initialize_store):
            with self.subTest(storage=initialize.__name__):
                fixture = self.owned_review(initialize, values)
                problem = None
                with mock.patch.object(adversarial_reviews, 'seal_actual_report',
                                       wraps=adversarial_reviews.seal_actual_report) as parser:
                    try:
                        receipt = self.call(fixture)
                    except UnicodeError as exc:
                        problem = type(exc).__name__
                self.assertIsNone(problem, 'Invalid selected UTF-8 must reach a journaled refusal.')
                self.assertEqual(parser.call_count, 0, 'Never parse invalid final text or fall back to commentary.')
                self.assertEqual(receipt['status'], 'block')
                self.assertIsNone(receipt.get('review_report_hash'))
                root = fixture[1]
                run = store.read_state(root)['data']['runs']['run']
                invocation = run['native_invocations']['specialist']
                self.assertEqual(invocation['status'], 'interrupted')
                journaled = run['model_receipts']['specialist']
                # blocker_ids and recovery are display-only decoration added on the way out; never journaled.
                self.assertEqual(journaled,
                                 {key: value for key, value in receipt.items()
                                  if key not in {'next_action', 'blocker_ids', 'recovery'}})
                self.assertNotIn('recovery', journaled)
                self.assertNotIn('blocker_ids', journaled)
                self.assertIn('review-dispatch:UNENCODABLE_FINAL_ANSWER', receipt['blocker_ids'])
                redispatch = [entry for entry in receipt['recovery'] if entry.get('argv', [])[:2] == ['review', 'dispatch']]
                self.assertTrue(redispatch, 'The recovery re-dispatches the perspective.')
                self.assertEqual(redispatch[0]['inputs']['--input']['perspective'],
                                 journaled['scope']['perspective'])
                self.assertEqual(receipt['next_action'],
                                 'inspect-review-receipt-and-reconcile-if-uncertain')
                self.assertEqual(run['effects']['specialist']['status'], 'completed',
                                 'The owned completed transport is not an uncertain live worker.')
                evidence = native_runtime.inspect_agent_messages(root, receipt)
                self.assertEqual(evidence['items'], values)
                self.assertEqual(receipt['report_selection']['status'], 'refused')
                self.assertTrue(fixture[3].closed)
                replay = self.call(fixture)
                self.assertTrue(replay['replayed'])
                self.assertEqual(replay['status'], 'block')
                self.assertIsNone(replay.get('review_report_hash'))

    def changed_evidence(self, change):
        values = [phases.item('c', 'progress', 'commentary'),
                  phases.item('f', phases.FINAL, 'final_answer')]
        for initialize in (legacy_root, sqlite_store.initialize_store):
            with self.subTest(storage=initialize.__name__, change=change):
                fixture = self.owned_review(initialize, values)
                receipt = self.call(fixture)
                self.assertEqual(receipt['status'], 'allow')
                root = fixture[1]
                path = root / receipt['agent_messages_ref']
                raw = path.read_bytes()
                if change == 'deleted':
                    path.unlink()
                elif change == 'corrupted':
                    path.write_bytes(raw + b'corrupt')
                else:
                    foreign = copy.deepcopy(json.loads(raw))
                    foreign['scope']['binding_id'] = 'valid-looking-foreign-binding'
                    path.write_bytes(json.dumps(foreign, ensure_ascii=True, sort_keys=True,
                                               separators=(',', ':')).encode('utf-8'))
                try:
                    with self.assertRaises(store.WorkflowError) as caught:
                        self.call(fixture)
                    self.assertEqual(caught.exception.code, 'NATIVE_MESSAGE_EVIDENCE_INVALID')
                finally:
                    path.write_bytes(raw)
                self.assertTrue(self.call(fixture)['replayed'])

    def test_public_review_replay_refuses_deleted_evidence(self):
        self.changed_evidence('deleted')

    def test_public_review_replay_refuses_corrupted_evidence(self):
        self.changed_evidence('corrupted')

    def test_public_review_replay_refuses_substituted_evidence(self):
        self.changed_evidence('substituted')

    def test_legacy_public_review_receipt_without_evidence_is_preserved(self):
        for initialize in (legacy_root, sqlite_store.initialize_store):
            with self.subTest(storage=initialize.__name__):
                fixture = self.owned_review(initialize)
                receipt = self.call(fixture)
                self.assertEqual(receipt['status'], 'allow')
                for key in ('agent_messages_ref', 'agent_messages_hash', 'report_selection'):
                    self.assertNotIn(key, receipt)
                replay = self.call(fixture)
                self.assertTrue(replay.pop('replayed'))
                self.assertEqual(replay, receipt)
                fixture[3].invoke.assert_called_once()


if __name__ == '__main__':
    class Report(reports._Report):
        def key(self, test):
            return test.id().replace('__main__.', 'test_codex_report_phase_corrections.')
    suite = unittest.TestSuite([
        unittest.defaultTestLoader.loadTestsFromTestCase(phases.CodexReportPhaseTests),
        unittest.defaultTestLoader.loadTestsFromTestCase(CodexReportCorrectionTests)])
    result = unittest.TextTestRunner(stream=sys.stderr, resultclass=Report, verbosity=2).run(suite)
    print(json.dumps({'schema': 'devflow-test-report-v2', 'tests': list(result.rows.values())}))
    raise SystemExit(0 if result.wasSuccessful() else 1)
