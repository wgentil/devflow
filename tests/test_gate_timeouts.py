"""Additive v4 gate-timeout regressions; no real long-running command."""
import inspect
import json
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'skills/workflow/scripts'))
from workflow_lib.hardening import verify_gate
from workflow_lib.journal_domains import reduce_event
from workflow_lib.store import WorkflowError


class GateTimeoutTests(unittest.TestCase):
    def invoke(self, root, **kwargs):
        with patch('workflow_lib.evidence.repository_fingerprint', return_value={}), \
             patch('workflow_lib.tool_execution.before_command'), \
             patch('workflow_lib.tool_execution.started'), \
             patch('workflow_lib.tool_execution.ended'), \
             patch('workflow_lib.hardening.subprocess.run', return_value=subprocess.CompletedProcess([], 0, b'', b'')) as command:
            proof = verify_gate(root, 'r', 'g', [sys.executable], **kwargs)
        self.assertTrue(proof['passed'], proof)
        return command.call_args.kwargs, proof

    def test_absent_timeout_preserves_900_second_default(self):
        from workflow_lib.tool_execution import CURRENT_TOOL
        token = CURRENT_TOOL.set(None)
        try:
            with tempfile.TemporaryDirectory() as directory:
                arguments, _ = self.invoke(Path(directory))
            self.assertEqual(arguments['timeout'], 900)
        finally:
            CURRENT_TOOL.reset(token)

    def test_configuration_rejects_out_of_range_and_noninteger_timeouts(self):
        def configure(value):
            state = {'runs': {'r': {'status': 'active', 'plan': {'work_items': [{'repo_id': 'repo'}]}}},
                     'repositories': {'repo': {'location': '/owned'}}}
            request = {'run_id': 'r', 'actor_id': 'human', 'gates': {'g': {
                'repo_id': 'repo', 'command': [sys.executable], 'timeout_seconds': value}}}
            receipt = reduce_event(state, 'domain.harden.configure', {'request': request}, 0)
            return state, receipt
        for value in (1201, 0, -1, True, None, 1.5, '1200'):
            with self.subTest(value=value):
                observed = None
                try:
                    configure(value)
                except WorkflowError as error:
                    observed = error.code
                self.assertEqual(observed, 'INVALID_GATE_TIMEOUT')
        first, a = configure(900)
        second, b = configure(1200)
        self.assertNotEqual(a['config_hash'], b['config_hash'])
        self.assertEqual(second['runs']['r']['hardening_config']['g']['timeout_seconds'], 1200)

    def test_configured_timeout_reaches_subprocess_through_harden_command(self):
        from commands import harden
        from workflow_lib.tool_execution import CURRENT_TOOL
        token = CURRENT_TOOL.set(None)
        try:
            with tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                input_path = root / 'gate.json'
                input_path.write_text(json.dumps({'run_id': 'r', 'gate_id': 'g'}))
                config = {'repo_id': 'repo', 'command': [sys.executable], 'timeout_seconds': 1200}
                state = {'version': 0, 'operations': {}, 'data': {'runs': {'r': {
                    'hardening_config': {'g': config}, 'hardening_config_hash': 'bound-config'}},
                    'repositories': {'repo': {'location': str(root)}}}}
                arguments = SimpleNamespace(operation='gate', input=str(input_path), root=str(root),
                    operation_id='fresh-gate', operation_id_explicit=True, expected_version=None)
                recorded = []
                def commit(_parsed, kind, request):
                    recorded.append((kind, request))
                    return {'proof': request['proof']} if kind == 'domain.harden.record' else {'replayed': False}
                with patch.object(harden, 'read_command', return_value=state), \
                     patch.object(harden, 'repository_fingerprint', return_value={}), \
                     patch.object(harden, 'commit', side_effect=commit), \
                     patch('workflow_lib.evidence.repository_fingerprint', return_value={}), \
                     patch('workflow_lib.tool_execution.before_command'), \
                     patch('workflow_lib.tool_execution.started'), \
                     patch('workflow_lib.tool_execution.ended'), \
                     patch('workflow_lib.hardening.subprocess.run', return_value=subprocess.CompletedProcess([], 0, b'', b'')) as command:
                    result = harden._dispatch(arguments)
                self.assertEqual(command.call_args.kwargs['timeout'], 1200)
                self.assertEqual(result['proof']['timeout_seconds'], 1200)
                self.assertEqual(result['proof']['effective_timeout_seconds'], 1200)
                self.assertEqual(recorded[-1][1]['config_hash'], 'bound-config')
        finally:
            CURRENT_TOOL.reset(token)

    def test_remaining_run_budget_still_reduces_configured_timeout(self):
        from workflow_lib.tool_execution import CURRENT_TOOL
        self.assertIn('timeout_seconds', inspect.signature(verify_gate).parameters)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            token = CURRENT_TOOL.set({'root': root, 'run_id': 'r'})
            try:
                with patch('workflow_lib.storage_access.read_current', return_value={'data': {'runs': {'r': {}}}}), \
                     patch('workflow_lib.review_orchestration.remaining_seconds', return_value=75):
                    arguments, proof = self.invoke(root, timeout_seconds=1200)
                self.assertEqual(arguments['timeout'], 75)
                self.assertEqual(proof['timeout_seconds'], 1200)
                self.assertEqual(proof['effective_timeout_seconds'], 75)
            finally:
                CURRENT_TOOL.reset(token)


if __name__ == '__main__':
    unittest.main(verbosity=2)
