"""Task 27g F2 and F3: AUT-10 attribution of a preflight report and of a harden step.

F2: `run preflight` returns a report (`status: block` with `problems`, each with its own recovery) and no top-level code;
it is a report, not a stop. A genuine block with reason_codes stays a stop.
F3: `harden gate` and `harden configure` results carry the run_id of their request, and the harden-gate entry of a
blocked `review prerequisites` names `review prerequisites` as its next step, so walkthrough6's sequence (prerequisites
block, contract, gate, prerequisites pass) classifies as agent-recovered."""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/workflow/scripts'))
sys.path.insert(0, str(ROOT / 'tests'))

PREFLIGHT = {'status': 'block', 'run_id': 'run-1', 'problems': [
    {'code': 'VERIFICATION_DECLARATION_MISSING', 'item_id': 'W1', 'message': 'W1 declares no verification inputs.',
     'recovery': [{'kind': 'command', 'cli': 'devflow', 'argv': ['build', 'extend-tests', '--root', '/c', '--run-id', 'run-1',
                                                                   '--item', 'W1', '--input', '<extension.json>'], 'inputs': {}}]}]}


class PreflightReport(unittest.TestCase):
    def test_a_preflight_report_is_not_a_stop(self):
        from run import _stop_facts
        parsed = SimpleNamespace(command='run', run_command='preflight')
        self.assertIsNone(_stop_facts(parsed, PREFLIGHT))

    def test_the_measured_preflight_row_carries_no_reason_code(self):
        import run as devflow_run
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            parsed = devflow_run.build_parser().parse_args(['run', 'preflight', '--root', str(root), '--run-id', 'run-1'])
            parsed.measured_argv = ['run', 'preflight', '--root', str(root), '--run-id', 'run-1']
            parsed.operation_id = 'pre-1'
            devflow_run._measure_cli(parsed, PREFLIGHT, 'ok', 0.0, 10, 0)
            rows = [json.loads(line) for line in (root / 'offload.jsonl').read_text().splitlines()]
        self.assertEqual(len(rows), 1)
        self.assertNotIn('reason_code', rows[0])

    def test_a_block_with_reason_codes_is_still_a_stop(self):
        from run import _stop_facts
        parsed = SimpleNamespace(command='host', host_command='check')
        for result in ({'status': 'block', 'reason_codes': ['ACTION_BLOCKED'], 'recovery': []},
                       {'status': 'block', 'reason_codes': ['ACTION_BLOCKED'], 'problems': [{'code': 'X'}], 'recovery': []},
                       {'status': 'block', 'reason_code': 'ACTION_BLOCKED', 'problems': [{'code': 'X'}]},
                       {'error': 'RUN_NOT_FOUND', 'problems': [{'code': 'X'}]}):
            with self.subTest(result=result):
                self.assertIsNotNone(_stop_facts(parsed, result))
        self.assertEqual(_stop_facts(parsed, {'status': 'block'})['reason_code'], 'HOST_CHECK_FAILED')


class HardenAttribution(unittest.TestCase):
    def test_harden_configure_result_carries_the_request_run_id(self):
        from commands import harden
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'gates.json'
            path.write_text(json.dumps({'run_id': 'run-1', 'actor_id': 'person',
                                        'gates': {'g': {'repo_id': 'r', 'command': ['check'], 'contract': {'kind': 'exit-status'}}}}))
            parsed = SimpleNamespace(operation='configure', input=str(path), reuse_run_config=None, actor_id=None,
                                     root=folder, operation_id='cfg-1', operation_id_explicit=True, gate_env_stdin=False)
            with mock.patch.object(harden, '_configure_runners', side_effect=lambda p, r, t=None: r), \
                    mock.patch.object(harden, '_gate_timeouts', return_value=None), \
                    mock.patch.object(harden, '_require_gate_change_approval', return_value=None), \
                    mock.patch.object(harden, 'commit', return_value={'operation_id': 'cfg-1', 'replayed': False}):
                result = harden.dispatch(parsed)
        self.assertEqual(result['run_id'], 'run-1')

    def test_the_w6_prerequisite_sequence_is_agent_recovered(self):
        from workflow_lib.prerequisite_recovery import decorate
        from workflow_lib.stop_taxonomy import classify_stop
        run, root = 'run-acc-1', '/control'
        blocked = decorate({'status': 'block', 'reason_codes': ['IMPLEMENTATION_CONTRACT_MISSING_OR_STALE', 'PRE_REVIEW_CHECKS_REQUIRED'],
                            'missing_checks': ['lint']}, root, run)
        gate = [e for e in blocked['recovery'] if e['argv'][:2] == ['harden', 'gate']]
        self.assertEqual(len(gate), 1)
        self.assertEqual(gate[0]['then'][:2], ['review', 'prerequisites'])
        prereq = ['review', 'prerequisites', '--root', root, '--run-id', run, '--input', 'scope.json']
        stop = {'source': 'cli', 'operation_id': 'op-33', 'run_id': run, 'work_item': 'W1', 'argv': prereq,
                'reason_code': blocked['reason_code'], 'recovery': blocked['recovery'], 'result': 'error'}
        later = [{'operation_id': 'op-36', 'run_id': run, 'result': 'ok',
                  'argv': ['review', 'contract', '--root', root, '--run-id', run, '--input', 'c.json', '--operation-id', 'contract-1']},
                 {'operation_id': 'op-37', 'run_id': run, 'result': 'ok',
                  'argv': ['harden', 'gate', '--root', root, '--input', 'gate.json', '--operation-id', 'gate-lint']},
                 {'operation_id': 'op-38', 'run_id': run, 'result': 'ok', 'argv': prereq}]
        self.assertEqual(classify_stop(stop, later)['class'], 'agent-recovered')

    def test_harden_gate_result_carries_the_request_run_id_after_its_projection(self):
        """Round 1 minor 8: the gate path projects the verification digest first, then adds run_id."""
        from commands import harden

        def gate(parsed):
            parsed.request_run_id = 'run-1'
            return {'operation_id': 'gate-1', 'proof': {'passed': True}}
        parsed = SimpleNamespace(operation='gate', root='/control', gate_env_stdin=False)
        with mock.patch.object(harden, '_dispatch', side_effect=gate), \
                mock.patch('workflow_lib.lifecycle_hooks.verification_projection',
                           side_effect=lambda root, result: {**result, 'failure_digest': {}}):
            result = harden.dispatch(parsed)
        self.assertEqual((result['run_id'], 'failure_digest' in result), ('run-1', True))


if __name__ == '__main__':
    unittest.main()
