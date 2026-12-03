"""Task 27d W4-F3 (AUT-8, AUT-9): a fenced reviewer output is recorded from its dispatch receipt, inside DevFlow.

Walkthrough4: the acceptance reviewer wrapped its JSON in one code fence. The seal (computed by DevFlow at dispatch)
strips that fence, but `review record --report-json` parsed the text strictly, so the host rewrote the reviewer's bytes
to record it. `review record --report-from-receipt` now reads the receipt's own output_ref and applies exactly the
seal's fence rule; the host never handles the bytes. The seal comparison is unchanged."""
import copy
import json
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/workflow/scripts'))
sys.path.insert(0, str(ROOT / 'tests'))
import test_review_dispatch as fixtures  # noqa: E402
from test_review_authorizations import selection  # noqa: E402
from test_refusal_recovery import assert_entry_parses  # noqa: E402
from workflow_lib import store  # noqa: E402

ENTRY = ROOT / 'skills/workflow/scripts/run.py'


def fence(report):
    return '```json\n' + json.dumps(report, indent=1) + '\n```'


class ReportFromReceipt(unittest.TestCase):
    def acceptance(self, output_of):
        """A controlled acceptance dispatched with the reviewer output ``output_of(report)``: (root, report, receipt)."""
        from workflow_lib.adversarial_reviews import review_input_id
        from workflow_lib.reviews import prepare_review
        from workflow_lib.review_dispatch import dispatch_workflow_review
        from workflow_lib.stored_records import require_package
        fixture = fixtures.ReviewDispatchTests()
        self.addCleanup(fixture.doCleanups)
        original_root, repo, request, backend = fixture.native_fixture()
        data = store.read_state(original_root)['data']
        run = data['runs']['run']
        run['verification_proofs'] = {'synthetic-green': {'id': 'synthetic-green', 'passed': True, 'kind': 'code',
            'phase': 'GREEN', 'source_identity': run['source_identity'], 'item_id': 'W1', 'token': 't', 'fresh': True}}
        # A run that reached acceptance has a finding index (its item reviews created it); the bare fixture has none.
        run['finding_index'] = {'schema_version': 1, 'canonical': {}, 'aliases': {}, 'members': {}, 'original_records': {},
                                'history': [], 'verified_history': []}
        head = require_package(next(iter(run['review_packages'].values())))['repositories']['repo']['head']
        package = prepare_review(run, 'acceptance', {'repo': {'location': str(repo), 'base': head, 'head': head}})
        run['review_packages'] = {package['package_hash']: package}
        binding = data['host_bindings']['review']
        binding.update(package_hash=package['package_hash'], role='acceptance-reviewer')
        binding.pop('perspective', None)
        request.pop('perspective', None)
        root = original_root.parent / 'v2'
        store.transact(root, 0, 'fixture', {'kind': 'fixture', 'payload': data})
        self.root, self.repo, self.head, self.package = root, repo, head, package
        proposed = self.cli('review', 'model-proposal', '--root', root, '--run-id', 'run',
                            '--input', self.write({**selection(), 'model': 'small-sounding-preferred'}))[1]
        self.cli('review', 'authorize-model', '--root', root, '--run-id', 'run', '--operation-id', 'consent',
                 '--input', self.write({'proposal': proposed, 'confirmed_hash': proposed['proposal_hash'],
                                        'actor_id': 'fixture-human',
                                        'provenance': {'kind': 'user-message', 'ref': 'synthetic:consent'}}))
        report = {'package_hash': package['package_hash'], 'verdict': 'pass', 'findings': [],
                  'review_input_ref': review_input_id(package), 'reviewed_inputs': copy.deepcopy(package['review_inputs']),
                  'requirements': [{'id': 'R1', 'verdict': 'MET', 'citations': [{'repo_id': 'repo', 'path': 'code.py', 'line': 1}],
                                    'rationale': 'Synthetic fixture requirement.'}]}
        backend.invoke.return_value['output'] = output_of(report)
        request.update(review_authorization_hash=proposed['proposal_hash'], diagnostic=False, context_max_bytes=32768)
        policy = fixture.policy()
        policy['hosts'] = {'codex': {}}
        policy['stages']['acceptance'] = 'deep-reasoning'
        with patch('workflow_lib.native_runtime.policy', return_value=policy), \
                patch('workflow_lib.native_runtime.CodexBackend', return_value=backend):
            receipt = dispatch_workflow_review(root, request, 'acceptance-dispatch')
        self.assertEqual(receipt['status'], 'allow', receipt)
        return report, receipt

    def write(self, value, name='cli-input.json'):
        path = self.root.parent / name
        path.write_text(json.dumps(value))
        return path

    def cli(self, *args):
        result = subprocess.run([sys.executable, '-B', str(ENTRY), *map(str, args)], capture_output=True, text=True,
                                encoding='utf-8', timeout=120)
        self.assertTrue(result.stdout.strip(), result.stderr)
        return result.returncode, json.loads(result.stdout)

    def record(self, receipt, *report_args, operation='acceptance-record'):
        return self.cli('review', 'record', '--root', self.root, '--run-id', 'run', '--package-hash',
                        self.package['package_hash'], '--actor-id', 'independent', '--invocation-ref',
                        receipt['invocation_ref'], '--model-invocation-id', receipt['invocation_id'], '--tool-available',
                        '--operation-id', operation, *report_args)

    def test_the_walkthrough4_shape_records_from_the_receipt_and_run_accept_succeeds(self):
        report, receipt = self.acceptance(fence)
        code, saved = self.record(receipt, '--report-from-receipt')
        self.assertEqual(code, 0, saved)
        self.assertEqual(saved['verdict'], 'pass')
        self.assertEqual(saved['requirements'], report['requirements'])
        stored = store.read_state(self.root)['data']['runs']['run']['reviews']['acceptance'][-1]
        self.assertEqual(stored['requirements'], report['requirements'])
        # run accept's checks with the payload built from the reviewer's own report. The fixture run has no completed
        # items or gates and its proof is synthetic, so the stage computation is stubbed and the acceptance event is not
        # committed; the acceptance payload, review evidence, package currency and snapshot checks all run.
        from workflow_lib.gates import accept_requirements
        payload = {'package_hash': self.package['package_hash'], 'requirements': report['requirements']}
        run = store.read_state(self.root)['data']['runs']['run']
        with patch('workflow_lib.gates.gate_status', return_value={'stage': 'acceptance'}):
            acceptance = accept_requirements(run, payload, {'repo': {'location': str(self.repo), 'base': self.head,
                                                                     'head': self.head}}, control_root=self.root)
        self.assertEqual(acceptance['package_hash'], self.package['package_hash'])

    def test_a_fenced_report_json_is_refused_with_a_recovery_naming_the_receipt_route(self):
        report, receipt = self.acceptance(fence)
        code, error = self.record(receipt, '--report-json', fence(report))
        self.assertNotEqual(code, 0, error)
        self.assertEqual(error['error'], 'INVALID_INPUT')
        first = error['recovery'][0]
        self.assertIn('--report-from-receipt', first['argv'])
        self.assertNotIn('--report-json', first['argv'])
        self.assertEqual(first['argv'][first['argv'].index('--model-invocation-id') + 1], receipt['invocation_id'])
        for entry in error['recovery']:
            assert_entry_parses(self, entry)

    def test_a_host_edited_report_is_still_refused_against_the_seal(self):
        report, receipt = self.acceptance(json.dumps)
        edited = copy.deepcopy(report)
        edited['requirements'][0]['verdict'] = 'NOT MET'
        code, error = self.record(receipt, '--report-json', json.dumps(edited))
        self.assertNotEqual(code, 0, error)
        self.assertEqual(store.read_state(self.root)['data']['runs']['run'].get('reviews', {}).get('acceptance', []), [])

    def test_output_with_trailing_prose_is_not_a_report_from_the_receipt(self):
        _, receipt = self.acceptance(lambda report: fence(report) + '\nLet me know if you need more.')
        code, error = self.record(receipt, '--report-from-receipt')
        self.assertNotEqual(code, 0, error)
        self.assertEqual(store.read_state(self.root)['data']['runs']['run'].get('reviews', {}).get('acceptance', []), [])
        for entry in error.get('recovery', []):
            assert_entry_parses(self, entry)

    def test_the_receipt_route_needs_a_receipt(self):
        import run as devflow_run
        parser = devflow_run.build_parser()
        base = ['review', 'record', '--root', 'r', '--run-id', 'run', '--package-hash', 'p', '--actor-id', 'a',
                '--invocation-ref', 'i']
        self.assertTrue(parser.parse_args(base + ['--report-from-receipt', '--model-invocation-id', 'x']).report_from_receipt)
        with self.assertRaises(SystemExit), patch('sys.stderr'):
            parser.parse_args(base + ['--report-from-receipt', '--report-json', '{}'])


if __name__ == '__main__':
    unittest.main()
