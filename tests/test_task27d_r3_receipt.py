"""Task 27d round 3, M3 and M4: the receipt route end to end.

M3: `receipt_report` unwraps a top-level {"review": {...}} exactly as the seal functions do. M4 (closes parked C4): on a
complete owned workflow (real RED/GREEN, item and branch reviews dispatched natively), a controlled acceptance with
fenced output is recorded with `review record --report-from-receipt`, that record replays through the CLI, and the real
`run accept` CLI succeeds with no stub. The earlier stubbed test used the bare dispatch fixture, whose run lacks the
fields a CLI replay summary reads (`state_version`, `unavailable_gates`); the fix is this complete fixture."""
import copy
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/workflow/scripts'))
sys.path.insert(0, str(ROOT / 'tests'))
ENTRY = ROOT / 'skills/workflow/scripts/run.py'
REPORT = {'verdict': 'pass', 'findings': []}


class ReviewEnvelope(unittest.TestCase):
    def test_a_review_envelope_is_unwrapped_like_the_seal(self):
        from workflow_lib.adversarial_reviews import seal_actual_report, semantic_report_hash
        from workflow_lib.evidence import _blob
        from workflow_lib.review_report_text import receipt_report
        with tempfile.TemporaryDirectory(prefix='devflow 27d m3 ') as temp:
            root = Path(temp)
            for output in ('```json\n' + json.dumps({'review': REPORT}) + '\n```', json.dumps({'review': REPORT})):
                with self.subTest(output=output[:12]):
                    run = {'model_receipts': {'x': {'output_ref': _blob(root, output), 'scope': {}}}}
                    report = receipt_report(root, run, 'x')
                    self.assertEqual(report, REPORT)
                    self.assertEqual(semantic_report_hash(report), seal_actual_report(output))


class AcceptanceThroughTheReceiptRoute(unittest.TestCase):
    def cli(self, *args):
        result = subprocess.run([sys.executable, '-B', str(ENTRY), *map(str, args)], capture_output=True, text=True,
                                encoding='utf-8', timeout=180)
        self.assertTrue(result.stdout.strip(), result.stderr)
        return result.returncode, json.loads(result.stdout)

    def reach_acceptance(self):
        """The owned workflow driven by its orchestrator through item and branch review (stage acceptance)."""
        import test_review_driver as driver
        from workflow_lib.gates import gate_status
        from workflow_lib.storage_access import read_current
        helper = driver.ReviewDriverTests('test_workflow_format2_real_repair_preserves_final_gates')
        self.addCleanup(helper.doCleanups)
        base, repo, root, request = helper.owned_workflow(2)
        policy, Backend = helper.transport(root, base)

        class BranchAware(Backend):
            """The driver fixture answers item reviews; a branch reviewer gets the same report for the branch scope."""
            def invoke(self, resolved, prompt, actor, access, timeout):
                out = super().invoke(resolved, prompt, actor.removeprefix('branch-'), access, timeout)
                out['invocation_ref'] = 'fixture:actual-' + actor
                if actor.startswith('branch-') and out.get('output'):
                    from workflow_lib.implementation_contracts import contract_binding
                    report = json.loads(out['output'])
                    report.pop('item_id', None)
                    if 'test_quality' in report:
                        subject = read_current(root, run_id='run')['data']['runs']['run']
                        report['test_quality']['contract_binding'] = contract_binding(subject, {'role': 'branch'})
                        for behavior in report['test_quality']['behaviors']:
                            behavior['item_id'] = 'W1'
                    out['output'] = json.dumps(report)
                return out
        perspectives = ('code', 'test', 'architecture', 'security')
        request['reviewers'] = {
            'item': {p: {'host': 'codex', 'binding_id': 'review-' + p, 'actor_id': 'review-' + p,
                         'session_id': 'session-' + p, 'estimated_cost': 1} for p in perspectives},
            'branch': {p: {'host': 'codex', 'binding_id': 'branch-review-' + p, 'actor_id': 'branch-review-' + p,
                           'session_id': 'branch-session-' + p, 'estimated_cost': 1} for p in perspectives}}
        with patch('workflow_lib.native_runtime.policy', return_value=policy), \
                patch('workflow_lib.native_runtime.CodexBackend', BranchAware):
            helper.api().run_orchestration(root, request, 'owned-flow', 40)
        run = read_current(root, run_id='run')['data']['runs']['run']
        self.assertEqual(gate_status(run, control_root=root)['stage'], 'acceptance')
        return base, repo, root, request, policy, BranchAware, run

    def test_fenced_acceptance_records_from_the_receipt_replays_and_run_accept_succeeds(self):
        from test_hosts import attachment
        from workflow_lib import store
        from workflow_lib.adversarial_reviews import review_input_id
        from workflow_lib.gates import gate_status
        from workflow_lib.review_dispatch import dispatch_workflow_review
        from workflow_lib.storage_access import read_current
        base, repo, root, request, policy, Backend, run = self.reach_acceptance()
        head = subprocess.run(['git', 'rev-parse', 'HEAD'], cwd=repo, capture_output=True, text=True, check=True).stdout.strip()
        repositories = {'repo': {'location': str(repo.resolve()), 'base': request['repositories']['repo']['base'], 'head': head}}
        model = next(r for r in run['model_receipts'].values() if r.get('observed'))['observed']['model']
        selection = {'host': 'codex', 'provider': 'openai', 'model': model, 'profile': 'deep-reasoning', 'effort': 'high',
                     'roles': ['acceptance'], 'perspectives': []}
        path = Path(base) / 'selection.json'
        path.write_text(json.dumps(selection))
        code, proposal = self.cli('review', 'model-proposal', '--root', root, '--run-id', 'run', '--input', path)
        self.assertEqual(code, 0, proposal)
        path.write_text(json.dumps({'proposal': proposal, 'confirmed_hash': proposal['proposal_hash'], 'actor_id': 'fixture-human',
                                    'provenance': {'kind': 'user-message', 'ref': 'fixture:acceptance-consent'}}))
        code, value = self.cli('review', 'authorize-model', '--root', root, '--run-id', 'run', '--input', path,
                               '--operation-id', 'acceptance-consent')
        self.assertEqual(code, 0, value)
        code, package = self.cli('review', 'package', '--root', root, '--run-id', 'run', '--role', 'acceptance',
                                 '--repositories-json', json.dumps(repositories))
        self.assertEqual(code, 0, package)
        package = package['package']
        state = store.read_state(root)
        store.transact(root, state['version'], 'attach-acceptance-reviewer', {'kind': 'domain.host.attach', 'payload': {'request': attachment(
            project=str(repo.resolve()), binding_id='acceptance-review', session_id='acceptance-session',
            actor_id='acceptance-reviewer', role='acceptance-reviewer', package_hash=package['package_hash'])}})
        report = {'package_hash': package['package_hash'], 'verdict': 'pass', 'findings': [],
                  'review_input_ref': review_input_id(package), 'reviewed_inputs': copy.deepcopy(package['review_inputs']),
                  'requirements': [{'id': 'R1', 'verdict': 'MET', 'citations': [{'repo_id': 'repo', 'path': 'app.py', 'line': 1}],
                                    'rationale': 'VALUE is thirty.'}]}
        fenced = '```json\n' + json.dumps(report, indent=1) + '\n```'

        class Acceptance(Backend):
            def invoke(self, resolved, prompt, actor, access, timeout):
                return {'status': 'completed', 'observed': resolved, 'observation_source': 'host-invocation-metadata',
                        'invocation_ref': 'fixture:acceptance', 'output': fenced}
        policy['stages']['acceptance'] = 'deep-reasoning'
        dispatch = {'binding_id': 'acceptance-review', 'revision': 1, 'invocation_id': 'acceptance-1', 'prompt': 'Assess acceptance.',
                    'estimated_cost': 1, 'diagnostic': False, 'review_authorization_hash': proposal['proposal_hash'],
                    'context_max_bytes': 32768}
        with patch('workflow_lib.native_runtime.policy', return_value=policy), \
                patch('workflow_lib.native_runtime.CodexBackend', Acceptance):
            receipt = dispatch_workflow_review(root, dispatch, 'acceptance-dispatch')
        self.assertEqual(receipt['status'], 'allow', receipt)
        record = ['review', 'record', '--root', root, '--run-id', 'run', '--package-hash', package['package_hash'],
                  '--actor-id', 'acceptance-reviewer', '--invocation-ref', receipt['invocation_ref'],
                  '--model-invocation-id', receipt['invocation_id'], '--tool-available', '--report-from-receipt',
                  '--operation-id', 'acceptance-record']
        code, saved = self.cli(*record)
        self.assertEqual(code, 0, saved)
        self.assertEqual(saved['requirements'], report['requirements'])
        version = store.read_state(root)['version']
        code, again = self.cli(*record)  # the CLI replay of the receipt route
        self.assertEqual(code, 0, again)
        self.assertTrue(again['replayed'], again)
        self.assertEqual(store.read_state(root)['version'], version)
        code, accepted = self.cli('run', 'accept', '--root', root, '--run-id', 'run', '--report-json',
                                  json.dumps({'package_hash': package['package_hash'], 'requirements': report['requirements']}),
                                  '--repositories-json', json.dumps(repositories), '--operation-id', 'accept-1')
        self.assertEqual(code, 0, accepted)
        self.assertTrue(accepted['complete'])
        run = read_current(root, run_id='run')['data']['runs']['run']
        self.assertIn(gate_status(run, control_root=root)['stage'], ('hardening', 'delivery'))


if __name__ == '__main__':
    unittest.main()
