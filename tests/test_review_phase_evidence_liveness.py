"""Live boundary regressions; owned transports and source proofs are synthetic."""
import argparse
import copy
import json
from pathlib import Path
import subprocess
import sys
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/workflow/scripts'))
from workflow_lib import store, sqlite_store, native_runtime, review_dispatch
from workflow_lib import adversarial_reviews, reviews, hosts, host_completion
from control_store_fixtures import legacy_root
import test_review_dispatch as fixtures
import test_codex_report_phases as phases
import test_hook_body_refs as reports


class PhaseEvidenceLivenessTests(unittest.TestCase):
    def fixture(self, initialize, phased=True):
        helper = fixtures.ReviewDispatchTests()
        self.addCleanup(helper.doCleanups)
        original, repo, request, backend = helper.native_fixture()
        data = store.read_state(original)['data']
        run = data['runs']['run']
        run['review_ids'] = []
        run['verification_proofs'] = {'owned-green': {'id': 'owned-green', 'passed': True,
            'kind': 'code', 'phase': 'GREEN', 'source_identity': run['source_identity'],
            'item_id': 'W1', 'token': 't', 'fresh': True}}
        old = next(iter(run['review_packages'].values()))
        head = old['repositories']['repo']['head']
        package = reviews.prepare_review(run, 'branch', {
            'repo': {'location': str(repo), 'base': head, 'head': head}})
        run['review_packages'] = {package['package_hash']: package}
        data['host_bindings']['review']['package_hash'] = package['package_hash']
        root = original.parent / ('owned-' + initialize.__name__)
        initialize(root)
        store.transact(root, 0, 'owned-fixture', {'kind': 'fixture', 'payload': data})
        report = {'package_hash': package['package_hash'], 'verdict': 'pass', 'findings': [],
                  'perspective': 'security', 'review_input_ref': adversarial_reviews.review_input_id(package),
                  'reviewed_inputs': copy.deepcopy(package['review_inputs'])}
        output = json.dumps(report, ensure_ascii=False)
        backend.configured = {'thread_id': 'owned-phase-thread', 'invocation_ref': 'codex://owned-phase-thread'}
        backend.agent_messages = ([phases.item('progress', 'Inspecting owned source.', 'commentary'),
                                   phases.item('final', output, 'final_answer')] if phased else None)
        backend.invoke.return_value.update(output=output, invocation_ref='codex://owned-phase-thread')
        request.update(diagnostic=False, context_max_bytes=32768)
        with mock.patch.object(native_runtime, 'policy', return_value=helper.policy()), \
             mock.patch.object(native_runtime, 'CodexBackend', return_value=backend):
            receipt = review_dispatch.dispatch_workflow_review(root, request, 'owned-dispatch')
        self.assertEqual(receipt['status'], 'allow', receipt)
        self.assertTrue(receipt['review_report_hash'])
        evidence = native_runtime.inspect_agent_messages(root, receipt)
        self.assertEqual(evidence is not None, phased)
        return root, package, report, receipt

    def command(self, root, command, *extra):
        if command in ('reuse', 'record'):
            # Exercise the real public handler/domain, separately from the existing
            # SQLite CLI-output serialization / synthetic run-summary paths. No verdict stub.
            from commands import review as command_review
            parser = argparse.ArgumentParser()
            command_review.register_commands(parser.add_subparsers(dest='command'))
            parsed = parser.parse_args(['review', command, '--root', str(root), '--run-id', 'run', *extra])
            parsed.operation_id_explicit = True
            try:
                return 0, command_review.dispatch(parsed)
            except store.WorkflowError as exc:
                return 2, {'error': exc.code, 'message': exc.message, **exc.details}
        entry = Path(native_runtime.__file__).resolve().parents[1] / 'run.py'
        result = subprocess.run([sys.executable, '-B', str(entry), 'review', command,
            '--root', str(root), '--run-id', 'run', *extra], capture_output=True, text=True, timeout=30)
        if not result.stdout:
            raise RuntimeError('Owned CLI returned no JSON: ' + result.stderr)
        return result.returncode, json.loads(result.stdout)

    def admit(self, fixture, operation='owned-admission'):
        root, package, report, receipt = fixture
        return self.command(root, 'record', '--package-hash', package['package_hash'],
            '--actor-id', 'independent', '--invocation-ref', receipt['invocation_ref'],
            '--model-invocation-id', receipt['invocation_id'], '--tool-available',
            '--report-json', json.dumps(report), '--operation-id', operation)

    def damage(self, fixture, change):
        root, _, _, receipt = fixture
        path = root / receipt['agent_messages_ref']
        raw = path.read_bytes()
        if change == 'missing':
            path.unlink()
        elif change == 'corrupt':
            path.write_bytes(raw + b'corrupt')
        else:
            value = json.loads(raw)
            value['scope']['binding_id'] = 'foreign-binding'
            path.write_text(json.dumps(value, sort_keys=True, ensure_ascii=True))
        with self.assertRaises(store.WorkflowError) as caught:
            native_runtime.inspect_agent_messages(root, receipt)
        self.assertEqual(caught.exception.code, 'NATIVE_MESSAGE_EVIDENCE_INVALID')

    def cases(self):
        for initialize in (legacy_root, sqlite_store.initialize_store):
            for change in ('missing', 'corrupt', 'substituted'):
                yield initialize, change

    def test_admission_refuses_changed_phase_evidence(self):
        for initialize, change in self.cases():
            with self.subTest(storage=initialize.__name__, change=change):
                fixture = self.fixture(initialize)
                self.damage(fixture, change)
                root = fixture[0]
                before = store.read_state(root)
                code, response = self.admit(fixture)
                self.assertNotEqual(code, 0, 'Admission must inspect live phase evidence before recording the sealed report.')
                self.assertEqual(response['error'], 'NATIVE_MESSAGE_EVIDENCE_INVALID')
                self.assertEqual(store.read_state(root), before, 'A refused admission writes no report or journal event.')

    def test_replayed_admission_returns_committed_facts(self):
        for initialize, change in self.cases():
            with self.subTest(storage=initialize.__name__, change=change):
                fixture = self.fixture(initialize)
                code, saved = self.admit(fixture)
                self.assertEqual(code, 0, saved)
                self.damage(fixture, change)
                before = store.read_state(fixture[0])
                code, response = self.admit(fixture)
                self.assertEqual(code, 0, response)
                self.assertTrue(response['replayed'])
                self.assertEqual(response['review_id'], saved['review_id'])
                self.assertEqual(store.read_state(fixture[0]), before)

    def test_reuse_refuses_changed_phase_evidence(self):
        for initialize, change in self.cases():
            with self.subTest(storage=initialize.__name__, change=change):
                fixture = self.fixture(initialize)
                code, saved = self.admit(fixture)
                self.assertEqual(code, 0, saved)
                root = fixture[0]
                path = root.parent / 'owned-reuse.json'
                path.write_text(json.dumps({'id': 'owned-reuse', 'review_id': saved['review_id']}))
                self.damage(fixture, change)
                before = store.read_state(root)
                code, response = self.command(root, 'reuse', '--input', str(path), '--operation-id', 'owned-reuse')
                self.assertNotEqual(code, 0, 'Reuse must inspect live phase evidence, without dispatch or historical resealing.')
                self.assertEqual(response['error'], 'NATIVE_MESSAGE_EVIDENCE_INVALID')
                self.assertEqual(store.read_state(root), before)

    def test_coverage_excludes_changed_phase_evidence(self):
        for initialize, change in self.cases():
            with self.subTest(storage=initialize.__name__, change=change):
                fixture = self.fixture(initialize)
                code, saved = self.admit(fixture)
                self.assertEqual(code, 0, saved)
                root = fixture[0]
                path = root.parent / 'owned-scope.json'
                path.write_text(json.dumps({'role': 'branch'}))
                code, valid = self.command(root, 'coverage', '--input', str(path))
                self.assertEqual(code, 0, valid)
                self.assertIn('security', valid['effective_reviews'])
                self.damage(fixture, change)
                before = store.read_state(root)
                code, response = self.command(root, 'coverage', '--input', str(path))
                self.assertEqual(code, 0, response)
                self.assertNotIn('security', response['effective_reviews'], 'Invalid live evidence cannot supply effective review coverage.')
                self.assertFalse(response['complete'])
                self.assertIn('NATIVE_MESSAGE_EVIDENCE_INVALID', json.dumps(response))
                self.assertEqual(store.read_state(root), before)

    def test_host_completion_blocks_changed_phase_evidence(self):
        for initialize, change in self.cases():
            with self.subTest(storage=initialize.__name__, change=change):
                fixture = self.fixture(initialize)
                code, saved = self.admit(fixture)
                self.assertEqual(code, 0, saved)
                root, package, _, receipt = fixture
                data = store.read_state(root)['data']
                binding = data['host_bindings']['review']
                hosts.apply_host_event(data, 'task-bind', {'binding_id': 'review', 'revision': 1,
                    'task_id': 'owned-review-complete', 'scope': 'review',
                    'package_hash': package['package_hash'], 'invocation_id': receipt['invocation_id']})
                valid = host_completion.check_completion(data, binding, 'owned-review-complete', control_root=root)
                self.assertEqual(valid['status'], 'allow', valid)
                self.damage(fixture, change)
                decision = host_completion.check_completion(data, binding, 'owned-review-complete', control_root=root)
                self.assertEqual(decision['status'], 'block', 'A live completion gate cannot authorize a review with unavailable phase evidence.')
                self.assertIn('NATIVE_MESSAGE_EVIDENCE_INVALID', json.dumps(decision))


    def test_intact_and_legacy_evidence_keep_original_behavior(self):
        for initialize in (legacy_root, sqlite_store.initialize_store):
            for phased in (True, False):
                with self.subTest(storage=initialize.__name__, phased=phased):
                    fixture = self.fixture(initialize, phased)
                    root, package, _, receipt = fixture
                    before_receipt = copy.deepcopy(receipt)
                    code, saved = self.admit(fixture)
                    self.assertEqual(code, 0, saved)
                    path = root.parent / 'preserved-reuse.json'
                    path.write_text(json.dumps({'id': 'preserved-reuse', 'review_id': saved['review_id']}))
                    code, result = self.command(root, 'reuse', '--input', str(path), '--operation-id', 'preserved-reuse')
                    self.assertEqual(code, 0, result)
                    state = store.read_state(root)
                    run = state['data']['runs']['run']
                    self.assertEqual(run['model_receipts'][receipt['invocation_id']], before_receipt)
                    self.assertEqual(len(run['review_reuse_records']), 1)
                    path.write_text(json.dumps({'role': 'branch'}))
                    code, coverage = self.command(root, 'coverage', '--input', str(path))
                    self.assertEqual(code, 0, coverage)
                    self.assertIn('security', coverage['effective_reviews'])
                    if not phased:
                        self.assertFalse(any(k in before_receipt for k in (
                            'agent_messages_ref', 'agent_messages_hash', 'report_selection')))


class Report(reports._Report):
    def key(self, test):
        return test.id().replace('__main__.', 'test_review_phase_evidence_liveness.')


if __name__ == '__main__':
    result = unittest.TextTestRunner(stream=sys.stderr, resultclass=Report, verbosity=2).run(
        unittest.defaultTestLoader.loadTestsFromTestCase(PhaseEvidenceLivenessTests))
    print(json.dumps({'schema': 'devflow-test-report-v2', 'tests': list(result.rows.values())}))
    raise SystemExit(0 if result.wasSuccessful() else 1)
