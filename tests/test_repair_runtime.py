import sys
import tempfile
import unittest
import subprocess
import json
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'skills/workflow/scripts'))

from workflow_lib.repair_runtime import run_repair
from workflow_lib.repair_runtime import _run_gate
from workflow_lib.store import read_state, transact



def _python_runner():
    """The runner identity harden configure records for an absolute sys.executable command (fresh configs need one)."""
    import hashlib
    return {'which': sys.executable, 'sha256': hashlib.sha256(Path(sys.executable).read_bytes()).hexdigest()}

class RepairRuntimeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        run = {'id': 'r', 'status': 'active', 'actors': {'implementer': 'worker'},
               'plan': {'work_items': []}, 'items': {},
               'required_hardening_gates': ['security'], 'hardening_config_hash': 'cfg',
               'hardening_proofs': {'security': {'passed': False, 'config_hash': 'cfg'}},
               'unresolved_findings': [], 'repair_cycles': [],
               'repair_policy': {'enabled': True, 'max_attempts': 3, 'max_elapsed_ms': 100000,
                                 'max_estimated_cost': 10, 'no_progress_window': 2}}
        binding = {'binding_id': 'b', 'revision': 1, 'run_id': 'r', 'role': 'implementer',
                   'status': 'active', 'actor_id': 'worker'}
        transact(self.root, 0, 'fixture', {'kind': 'fixture', 'payload': {
            'runs': {'r': run}, 'host_bindings': {'b': binding}}})

    def tearDown(self):
        self.temp.cleanup()

    def run_cycle(self, operation_id, cost=1):
        with patch('workflow_lib.repair_runtime._preflight_worker',
                   return_value={'status': 'allow', 'resolved': {'model': 'test'}}):
            return run_repair(self.root, 'r', operation_id, cost)

    def test_one_worker_one_gate_and_replay_no_second_launch(self):
        with patch('workflow_lib.repair_runtime.invoke', return_value={'status': 'allow'}) as worker, \
             patch('workflow_lib.repair_runtime._run_gate', return_value={'proof_id': 'proof'}) as gate:
            first = self.run_cycle('op')
            replay = self.run_cycle('op')
        self.assertEqual(first['status'], 'recorded')
        self.assertTrue(replay['replayed'])
        self.assertEqual(worker.call_count, 1)
        self.assertEqual(gate.call_count, 1)
        self.assertEqual(len(read_state(self.root)['data']['runs']['r']['repair_cycles']), 1)

    def test_unknown_price_and_unavailable_worker_do_not_change_attempt(self):
        self.assertEqual(run_repair(self.root, 'r', 'unknown')['reason_code'], 'PRICE_UNKNOWN')
        self.assertEqual(read_state(self.root)['data']['runs']['r']['repair_cycles'], [])
        with patch('workflow_lib.repair_runtime.invoke', return_value={'status': 'block',
                                                                        'reason_code': 'MODEL_UNAVAILABLE'}):
            result = self.run_cycle('blocked')
        self.assertEqual(result['reason_code'], 'MODEL_UNAVAILABLE')
        self.assertEqual(read_state(self.root)['data']['runs']['r']['repair_cycles'][0]['status'], 'aborted')
        self.assertIsNone(read_state(self.root)['data']['runs']['r'].get('active_attempt'))
        self.assertEqual(self.run_cycle('blocked')['reason_code'], 'REPAIR_ALREADY_CLAIMED')

    def test_gate_runner_error_aborts_cycle_with_remaining_failures(self):
        with patch('workflow_lib.repair_runtime.invoke', return_value={'status': 'allow'}), \
             patch('workflow_lib.repair_runtime._run_gate',
                   side_effect=RuntimeError('runner failed')):
            result = self.run_cycle('gate-error')
        self.assertEqual(result['reason_code'], 'REPAIR_VERIFICATION_FAILED')
        run = read_state(self.root)['data']['runs']['r']
        self.assertEqual(run['repair_cycles'][0]['status'], 'aborted')
        self.assertEqual(run['repair_stop']['remaining_failures']['gate_ids'], ['security'])

    def test_failed_validation_leaves_failure_delta(self):
        with patch('workflow_lib.repair_runtime.invoke', return_value={'status': 'allow'}), \
             patch('workflow_lib.repair_runtime._run_gate', return_value={'passed': False}):
            result = self.run_cycle('fail')
        self.assertEqual(result['remaining_failures']['gate_ids'], ['security'])

    def test_reviewer_cannot_repair_own_finding(self):
        state = read_state(self.root)
        reviewer = {'binding_id': 'reviewer', 'revision': 1, 'run_id': 'r',
                    'role': 'branch-reviewer', 'status': 'active', 'actor_id': 'worker'}
        transact(self.root, state['version'], 'reviewer', {'kind': 'fixture',
                 'payload': {'host_bindings': {'reviewer': reviewer}}})
        state = read_state(self.root)
        # A reviewer binding is never a repair dispatcher, even if it shares the actor ID.
        with patch('workflow_lib.repair_runtime.invoke') as worker:
            result = run_repair(self.root, 'r', 'review-only', 1)
        self.assertEqual(result['reason_code'], 'IMPLEMENTER_UNAVAILABLE')
        worker.assert_not_called()

    def test_ineligible_model_does_not_claim_or_launch(self):
        with patch('workflow_lib.repair_runtime._preflight_worker',
                   return_value={'status': 'block', 'reason_code': 'MODEL_UNAVAILABLE'}), \
             patch('workflow_lib.repair_runtime.invoke') as worker:
            result = run_repair(self.root, 'r', 'ineligible', 1)
        self.assertEqual(result['reason_code'], 'MODEL_UNAVAILABLE')
        self.assertEqual(read_state(self.root)['data']['runs']['r']['repair_cycles'], [])
        worker.assert_not_called()

    def test_configured_report_gate_fails_then_passes_after_repair(self):
        repo = self.root / 'app'
        repo.mkdir()
        subprocess.run(['git', 'init', '-q', str(repo)], check=True)
        subprocess.run(['git', '-C', str(repo), 'config', 'user.email', 'test@example.invalid'], check=True)
        subprocess.run(['git', '-C', str(repo), 'config', 'user.name', 'Test'], check=True)
        (repo / 'flag.txt').write_text('FAIL')
        subprocess.run(['git', '-C', str(repo), 'add', 'flag.txt'], check=True)
        subprocess.run(['git', '-C', str(repo), 'commit', '-qm', 'fixture'], check=True)
        state = read_state(self.root)
        run = state['data']['runs']['r']
        run['plan']['work_items'] = [{'id': 'W1', 'repo_id': 'app'}]
        transact(self.root, state['version'], 'repo', {'kind': 'fixture', 'payload': {
            'repositories': {'app': {'location': str(repo)}}, 'runs': {'r': run}}})
        script = ("import json,pathlib; print(json.dumps({'findings': [] if "
                  "pathlib.Path('flag.txt').read_text(encoding='utf-8') == 'PASS' else [{'id':'F'}]}))")
        request = {'run_id': 'r', 'actor_id': 'worker', 'gates': {'security': {
            'repo_id': 'app', 'command': [sys.executable, '-c', script], 'runner': _python_runner(),
            'contract': {'kind': 'json-report', 'version': 1}}}}
        state = read_state(self.root)
        transact(self.root, state['version'], 'config',
                 {'kind': 'domain.harden.configure', 'payload': {'request': request}})
        failed = _run_gate(self.root, 'r', 'security', 'initial-gate')
        self.assertFalse(failed['proof']['passed'])

        def fix(*_args):
            (repo / 'flag.txt').write_text('PASS')
            return {'status': 'allow'}

        with patch('workflow_lib.repair_runtime.invoke', side_effect=fix):
            result = self.run_cycle('real-gate')
        self.assertEqual(result['remaining_failures']['gate_ids'], [])
        self.assertEqual(read_state(self.root)['data']['runs']['r']['hardening_proofs']['security']['passed'], True)

    def test_repair_gate_forwards_env_allow(self):
        import os
        repo = self.root / 'app'
        repo.mkdir()
        subprocess.run(['git', 'init', '-q', str(repo)], check=True)
        subprocess.run(['git', '-C', str(repo), 'config', 'user.email', 'test@example.invalid'], check=True)
        subprocess.run(['git', '-C', str(repo), 'config', 'user.name', 'Test'], check=True)
        (repo / 'f.txt').write_text('x')
        subprocess.run(['git', '-C', str(repo), 'add', 'f.txt'], check=True)
        subprocess.run(['git', '-C', str(repo), 'commit', '-qm', 'fixture'], check=True)
        state = read_state(self.root)
        run = state['data']['runs']['r']
        run['plan']['work_items'] = [{'id': 'W1', 'repo_id': 'app'}]
        transact(self.root, state['version'], 'repo', {'kind': 'fixture', 'payload': {
            'repositories': {'app': {'location': str(repo)}}, 'runs': {'r': run}}})
        script = ("import os,sys; sys.exit(0 if os.environ.get('DF_PROBE')=='1' and "
                  "'DF_OTHER' not in os.environ else 1)")
        request = {'run_id': 'r', 'actor_id': 'worker', 'gates': {'security': {
            'repo_id': 'app', 'command': [sys.executable, '-c', script], 'runner': _python_runner(), 'env_allow': ['DF_PROBE']}}}
        state = read_state(self.root)
        transact(self.root, state['version'], 'config',
                 {'kind': 'domain.harden.configure', 'payload': {'request': request}})
        with patch.dict(os.environ, {'DF_PROBE': '1', 'DF_OTHER': '1'}):
            proof = _run_gate(self.root, 'r', 'security', 'env-gate')
        self.assertIs(proof['proof']['passed'], True, proof)


    def _env_gate_fixture(self, env_allow, script):
        repo = self.root / 'app'
        repo.mkdir()
        subprocess.run(['git', 'init', '-q', str(repo)], check=True)
        subprocess.run(['git', '-C', str(repo), 'config', 'user.email', 'test@example.invalid'], check=True)
        subprocess.run(['git', '-C', str(repo), 'config', 'user.name', 'Test'], check=True)
        (repo / 'f.txt').write_text('x')
        subprocess.run(['git', '-C', str(repo), 'add', 'f.txt'], check=True)
        subprocess.run(['git', '-C', str(repo), 'commit', '-qm', 'fixture'], check=True)
        state = read_state(self.root)
        run = state['data']['runs']['r']
        run['plan']['work_items'] = [{'id': 'W1', 'repo_id': 'app'}]
        transact(self.root, state['version'], 'repo', {'kind': 'fixture', 'payload': {
            'repositories': {'app': {'location': str(repo)}}, 'runs': {'r': run}}})
        request = {'run_id': 'r', 'actor_id': 'worker', 'gates': {'security': {
            'repo_id': 'app', 'command': [sys.executable, '-c', script], 'runner': _python_runner(), 'env_allow': env_allow}}}
        state = read_state(self.root)
        transact(self.root, state['version'], 'config',
                 {'kind': 'domain.harden.configure', 'payload': {'request': request}})

    def test_internal_cli_never_gets_gate_env_allow_variables(self):
        """Re-review 5: PYTHONPATH and LD_PRELOAD on env_allow reach the gate, never DevFlow's own CLI."""
        import os
        site = self.root / 'site'
        site.mkdir()
        marker = self.root / 'loaded.txt'
        # Any Python started with this PYTHONPATH runs sitecustomize first and records its argv.
        (site / 'sitecustomize.py').write_text(
            'import sys\nwith open(%r, "a", encoding="utf-8") as f: f.write(" ".join(sys.argv) + "\\n")\n' % str(marker))
        preload = str(self.root / 'absent-preload.so')
        script = ("import os,sys; sys.exit(0 if os.environ.get('PYTHONPATH')==%r and "
                  "os.environ.get('LD_PRELOAD')==%r else 1)" % (str(site), preload))
        self._env_gate_fixture(['PYTHONPATH', 'LD_PRELOAD'], script)
        launches = []
        real_run = subprocess.run

        def spy(*args, **kwargs):
            launches.append(kwargs.get('env'))
            return real_run(*args, **kwargs)

        with patch.dict(os.environ, {'PYTHONPATH': str(site), 'LD_PRELOAD': preload}), \
             patch('workflow_lib.repair_runtime.subprocess.run', side_effect=spy):
            proof = _run_gate(self.root, 'r', 'security', 'env-boundary-gate')
        self.assertEqual(len(launches), 1)
        self.assertIsNotNone(launches[0])
        self.assertNotIn('PYTHONPATH', launches[0])
        self.assertNotIn('LD_PRELOAD', launches[0])
        loaded = marker.read_text(encoding='utf-8') if marker.exists() else ''
        self.assertNotIn('run.py', loaded)
        self.assertIs(proof['proof']['passed'], True, proof)

    def test_gate_env_data_channel_refuses_names_not_on_env_allow(self):
        """Values sent as data are applied only for names on the gate's env_allow."""
        import os
        script = "import os,sys; sys.exit(0 if 'DF_OTHER' not in os.environ else 1)"
        self._env_gate_fixture(['DF_PROBE'], script)
        path = self.root / 'gate.json'
        path.write_text(json.dumps({'run_id': 'r', 'gate_id': 'security'}))
        entry = Path(__file__).resolve().parents[1] / 'skills/workflow/scripts/run.py'
        result = subprocess.run([sys.executable, '-B', str(entry), 'harden', 'gate', '--root', str(self.root),
                                 '--input', str(path), '--operation-id', 'smuggle', '--gate-env-stdin'],
                                input=json.dumps({'DF_PROBE': '1', 'DF_OTHER': '1'}), capture_output=True,
                                text=True, encoding='utf-8', env={k: v for k, v in os.environ.items()
                                                                 if k not in ('DF_PROBE', 'DF_OTHER')})
        try:
            payload = json.loads(result.stdout)
        except ValueError:
            payload = {}
        self.assertEqual(payload.get('error'), 'GATE_ENV_NOT_ALLOWED', result.stderr)
        self.assertEqual(payload.get('names'), ['DF_OTHER'])
        self.assertNotIn('smuggle:start', read_state(self.root)['operations'])


    def _gate_cli(self, operation_id, gate_id, values):
        import os
        path = self.root / (operation_id + '.json')
        path.write_text(json.dumps({'run_id': 'r', 'gate_id': gate_id}))
        entry = Path(__file__).resolve().parents[1] / 'skills/workflow/scripts/run.py'
        result = subprocess.run([sys.executable, '-B', str(entry), 'harden', 'gate', '--root', str(self.root),
                                 '--input', str(path), '--operation-id', operation_id, '--gate-env-stdin'],
                                input=json.dumps(values), capture_output=True, text=True, encoding='utf-8',
                                env={k: v for k, v in os.environ.items() if k != 'DF_PROBE'})
        try:
            return json.loads(result.stdout), result.stderr
        except ValueError:
            return {}, result.stderr

    def test_gate_env_value_with_nul_is_refused_before_any_record(self):
        self._env_gate_fixture(['DF_PROBE'], 'import sys; sys.exit(0)')
        payload, stderr = self._gate_cli('nul', 'security', {'DF_PROBE': 'a\x00b'})
        self.assertEqual(payload.get('error'), 'INVALID_GATE_ENV', (payload, stderr))
        operations = read_state(self.root)['operations']
        self.assertNotIn('nul:start', operations)
        self.assertNotIn('nul', operations)

    def test_gate_env_on_unconfigured_gate_reports_gate_not_configured(self):
        payload, stderr = self._gate_cli('unconfigured', 'missing', {'DF_PROBE': '1'})
        self.assertEqual(payload.get('error'), 'GATE_NOT_CONFIGURED', (payload, stderr))
        self.assertNotIn('unconfigured:start', read_state(self.root)['operations'])


if __name__ == '__main__':
    unittest.main()
