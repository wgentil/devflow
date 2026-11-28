"""Owned app-server transcripts; fixture settings are not live provider evidence."""
import copy
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/workflow/scripts'))
from workflow_lib import native_models, native_runtime, hosts, store
from workflow_lib.adversarial_reviews import seal_actual_report, semantic_report_hash
import test_hosts as host_fixtures
from host_isolation import isolate_hosts
import test_hook_body_refs as report_fixtures

REPORT = {'verdict': 'pass', 'findings': [], 'reviewed_files': ['owned.py']}
FINAL = json.dumps(REPORT, ensure_ascii=False, separators=(',', ':'))
MISSING = object()


def item(identifier, text, phase=MISSING):
    value = {'id': identifier, 'type': 'agentMessage', 'text': text,
             'owned_extra': {'unicode': '保留', 'order': [2, 1]}}
    if phase is not MISSING:
        value['phase'] = phase
    return value


class Transcript:
    def __init__(self, items):
        self.items = copy.deepcopy(items)
        self.notifications = [
            {'method': 'item/completed', 'params': {'threadId': 'owned-thread', 'item': value}}
            for value in self.items]
        self.notifications.append({'method': 'turn/completed', 'params': {
            'threadId': 'owned-thread', 'turn': {'id': 'owned-turn', 'status': 'completed'}}})
        self.requests = []

    def request(self, method, params):
        self.requests.append((method, copy.deepcopy(params)))
        if method == 'config/read':
            return {'config': {}}
        if method == 'thread/start':
            return {'modelProvider': 'openai', 'model': 'candidate', 'reasoningEffort': 'medium',
                    'thread': {'id': 'owned-thread', 'sessionId': 'owned-session'}}
        return {'turn': {'id': 'owned-turn'}}

    def next(self, deadline):
        raise AssertionError('The owned transcript was unexpectedly exhausted.')

    def close(self):
        pass


def configured(items):
    rpc = Transcript(items)
    backend = native_models.CodexBackend(str(ROOT), rpc=rpc)
    backend.configured = {'thread_id': 'owned-thread', 'invocation_ref': 'codex://owned-thread',
                          'observed': {'provider': 'openai', 'model': 'candidate', 'effort': 'medium'},
                          'observation_source': 'host-effective-configuration'}
    return backend, rpc


class CodexReportPhaseTests(unittest.TestCase):
    def setUp(self):
        isolate_hosts(self)

    def invoke(self, items):
        backend, rpc = configured(items)
        result = backend.invoke({'provider': 'openai', 'model': 'candidate', 'effort': 'medium'},
                                'Owned fixture, no live model.', 'owned-actor')
        self.assertNotIn('outputSchema', rpc.requests[-1][1], 'Optional outputSchema is not approved.')
        return result

    def test_commentary_partial_then_final_selects_exact_final_text(self):
        result = self.invoke([item('c', 'progress', 'commentary'),
                              item('p', 'intermediate', 'partial_answer'),
                              item('f', FINAL, 'final_answer')])
        self.assertEqual(result['output'], FINAL)
        self.assertEqual(seal_actual_report(result['output']), semantic_report_hash(REPORT))

    def test_missing_final_never_seals_json_commentary(self):
        for phase in ('commentary', 'partial_answer'):
            with self.subTest(phase=phase):
                result = self.invoke([item('not-final', FINAL, phase)])
                self.assertIsNone(seal_actual_report(result['output']),
                                  'Structured commentary is not a final report.')
                self.assertEqual(result['output'], '')

    def test_duplicate_final_answers_remain_unsealed(self):
        for ids in (('first', 'second'), ('same', 'same')):
            with self.subTest(ids=ids):
                result = self.invoke([item(ids[0], FINAL, 'final_answer'),
                                      item(ids[1], FINAL, 'final_answer')])
                self.assertIsNone(seal_actual_report(result['output']), 'Never pick or deduplicate a final.')

    def test_all_null_and_missing_phases_preserve_legacy_join(self):
        for values in ([item('a', 'first', None), item('b', 'second')],
                       [item('only', FINAL)], [item('only', FINAL, None)]):
            with self.subTest(values=values):
                result = self.invoke(values)
                self.assertEqual(result['output'], '\n'.join(row['text'] for row in values))
                if len(values) == 1:
                    self.assertEqual(seal_actual_report(result['output']), semantic_report_hash(REPORT))

    def test_mixed_null_items_cannot_replace_the_final_answer(self):
        for values in ([item('legacy', FINAL, None), item('f', FINAL, 'final_answer')],
                       [item('legacy', FINAL), item('c', '', 'commentary')]):
            with self.subTest(values=values):
                result = self.invoke(values)
                expected = FINAL if any(v.get('phase') == 'final_answer' for v in values) else ''
                self.assertEqual(result['output'], expected)

    def test_unknown_phase_fails_closed(self):
        for phase in ('future-phase', 7, {'forged': 'final_answer'}):
            with self.subTest(phase=phase):
                result = self.invoke([item('unknown', FINAL, phase)])
                self.assertIsNone(seal_actual_report(result['output']))
                self.assertEqual(result['output'], '')

    def runtime(self, root, project, values):
        data = host_fixtures.host_state(str(project))
        hosts.apply_host_event(data, 'attach', host_fixtures.attachment(str(project)))
        hosts.apply_host_event(data, 'model-override', {'binding_id': 'b1', 'revision': 1,
                               'pin': 'candidate', 'allow_unvalidated': True})
        store.transact(root, 0, 'owned-seed', {'kind': 'fixture', 'payload': data})
        backend, _ = configured(values)
        backend.identity = lambda: {'account_key': 'owned-account', 'cacheable': True}
        backend.discover = lambda: {'capabilities': {'configure': True, 'observe': True,
            'models': ['candidate'], 'efforts': ['medium'], 'model_efforts': {'candidate': ['medium']}},
            'discovery': {'models': {'candidate': 'available'}}}
        request = {'binding_id': 'b1', 'revision': 1, 'invocation_id': 'owned-invocation',
                   'stage': 'implementation', 'prompt': 'Owned synthetic native protocol fixture.'}
        with mock.patch.object(native_runtime, 'CodexBackend', return_value=backend):
            receipt = native_runtime.invoke(root, request, 'owned-dispatch')
        self.assertEqual(receipt['status'], 'allow', receipt)
        return request, receipt

    def test_all_original_items_are_bound_raw_evidence_through_receipt_replay(self):
        from workflow_lib import sqlite_store
        from control_store_fixtures import legacy_root
        values = [item('c', 'progress', 'commentary'), item('p', 'partial', 'partial_answer'),
                  item('n', 'legacy-extra', None), item('f', FINAL, 'final_answer')]
        for initialize in (legacy_root, sqlite_store.initialize_store):
            with self.subTest(storage=initialize.__name__), tempfile.TemporaryDirectory() as tmp:
                project = Path(tmp) / 'project'; project.mkdir()
                subprocess.run(['git', 'init', '-q', str(project)], check=True, capture_output=True)
                root = Path(tmp) / 'control'; initialize(root)
                request, receipt = self.runtime(root, project, values)
                ref = receipt.get('agent_messages_ref')
                self.assertIsInstance(ref, str, 'The actual runtime receipt must retain bound raw messages.')
                raw = (root / ref).read_bytes()
                self.assertEqual(hashlib.sha256(raw).hexdigest(), receipt.get('agent_messages_hash'))
                evidence = json.loads(raw)
                self.assertEqual(evidence['items'], values)
                self.assertEqual(evidence['scope'], receipt['scope'])
                self.assertEqual(evidence['invocation_id'], receipt['invocation_id'])
                self.assertEqual(evidence['invocation_ref'], receipt['invocation_ref'])
                self.assertEqual(receipt['report_selection']['phase_counts'], {
                    'commentary': 1, 'partial_answer': 1, 'final_answer': 1, 'null': 1, 'unknown': 0})
                stored = store.read_state(root)['data']['runs']['run']['model_receipts']['owned-invocation']
                self.assertEqual(stored, receipt)
                inspect = getattr(native_runtime, 'inspect_agent_messages', None)
                self.assertTrue(callable(inspect), 'Inspect the bound evidence, never trust an unverified raw file.')
                self.assertEqual(inspect(root, receipt), evidence)
                replayed = native_runtime.invoke(root, request, 'owned-dispatch')
                self.assertTrue(replayed['replayed'])
                self.assertEqual(replayed['agent_messages_ref'], ref)
                for change in ('missing', 'corrupt', 'substituted'):
                    with self.subTest(change=change):
                        if change == 'missing': (root / ref).unlink()
                        elif change == 'corrupt': (root / ref).write_bytes(raw + b'corrupt')
                        else:
                            changed = copy.deepcopy(evidence); changed['scope']['binding_id'] = 'foreign'
                            (root / ref).write_text(json.dumps(changed))
                        with self.assertRaises(store.WorkflowError) as caught:
                            native_runtime.invoke(root, request, 'owned-dispatch')
                        self.assertEqual(caught.exception.code, 'NATIVE_MESSAGE_EVIDENCE_INVALID')
                        (root / ref).write_bytes(raw)

    def test_selected_text_uses_unchanged_parser_seal_and_semantic_hash(self):
        report = {**REPORT, 'blockers': [{'reason': '保留', 'next_action': 'Inspect original source.'}]}
        raw = json.dumps(report, ensure_ascii=False, indent=2) + '\n'
        result = self.invoke([item('c', FINAL, 'commentary'), item('f', raw, 'final_answer')])
        self.assertEqual(result['output'], raw, 'No normalization or extraction inside the selected final.')
        self.assertEqual(seal_actual_report(result['output']), semantic_report_hash(report))
        self.assertIsNone(seal_actual_report(self.invoke([item('c', FINAL, 'commentary'),
            item('f', 'not JSON', 'final_answer')])['output']), 'No fallback to parseable commentary.')


if __name__ == '__main__':
    class Report(report_fixtures._Report):
        def key(self, test):
            return test.id().replace('__main__.', 'test_codex_report_phases.')
    result = unittest.TextTestRunner(stream=sys.stderr, resultclass=Report, verbosity=2).run(
        unittest.defaultTestLoader.loadTestsFromTestCase(CodexReportPhaseTests))
    print(json.dumps({'schema': 'devflow-test-report-v2', 'tests': list(result.rows.values())}))
    raise SystemExit(0 if result.wasSuccessful() else 1)
