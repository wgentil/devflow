"""Codex 7: a configured gate runs only the runner recorded by harden configure."""
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_journal_integration as journal
ENTRY = journal.ENTRY
from workflow_lib.store import read_state, transact


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


class GateRunnerIdentityTests(unittest.TestCase):
    setUp = journal.ExecutionIntegrationTests.setUp
    tearDown = journal.ExecutionIntegrationTests.tearDown
    seed_repo = journal.ExecutionIntegrationTests.seed_repo

    def cli(self, group, operation, data, op, expect_ok=True, env=None):
        self.input.write_text(json.dumps(data))
        result = subprocess.run([sys.executable, str(ENTRY), group, operation, '--root', str(self.root),
                                 '--input', str(self.input), '--operation-id', op],
                                capture_output=True, text=True, env=env)
        if expect_ok:
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return json.loads(result.stdout)

    def script(self, directory, name, body):
        directory.mkdir(exist_ok=True)
        path = directory / name
        path.write_text('#!/bin/sh\n' + body)
        path.chmod(0o755)
        return path

    def configure(self, command):
        self.cli('harden', 'configure', {'run_id': 'run', 'actor_id': 'human',
                 'gates': {'security': {'repo_id': 'r', 'command': command}}}, 'config')

    def gate(self, op='gate', env=None):
        return self.cli('harden', 'gate', {'run_id': 'run', 'gate_id': 'security'}, op, expect_ok=False, env=env)

    def test_runner_swapped_after_configure_is_refused(self):
        self.seed_repo()
        tool = self.script(self.repo / 'tools', 'check', 'echo ok\n')
        self.configure(['./tools/check'])
        tool.write_text('#!/bin/sh\necho swapped\n')
        result = self.gate()
        self.assertEqual(result.get('error'), 'GATE_RUNNER_CHANGED', result)
        self.assertIn('harden configure', result['message'])
        self.assertIn(str(tool.resolve()), result['message'])

    def test_path_change_resolving_other_binary_is_refused(self):
        self.seed_repo()
        first = self.script(Path(self.temp.name) / 'bin1', 'devflow-check', 'echo one\n')
        second = self.script(Path(self.temp.name) / 'bin2', 'devflow-check', 'echo two\n')
        base = {**os.environ}
        self.input.write_text(json.dumps({'run_id': 'run', 'actor_id': 'human',
                              'gates': {'security': {'repo_id': 'r', 'command': ['devflow-check']}}}))
        configured = subprocess.run([sys.executable, str(ENTRY), 'harden', 'configure', '--root', str(self.root),
                                     '--input', str(self.input), '--operation-id', 'config'],
                                    capture_output=True, text=True, env={**base, 'PATH': f'{first.parent}{os.pathsep}{base["PATH"]}'})
        self.assertEqual(configured.returncode, 0, configured.stdout + configured.stderr)
        result = self.gate(env={**base, 'PATH': f'{second.parent}{os.pathsep}{base["PATH"]}'})
        self.assertEqual(result.get('error'), 'GATE_RUNNER_CHANGED', result)
        ok = self.gate('gate-ok', env={**base, 'PATH': f'{first.parent}{os.pathsep}{base["PATH"]}'})
        self.assertTrue(ok['proof']['passed'], ok)

    def test_unchanged_runner_passes_and_proof_records_identity(self):
        self.seed_repo()
        tool = self.script(self.repo / 'tools', 'check', 'echo ok\n')
        self.configure(['./tools/check'])
        result = self.gate()
        self.assertTrue(result['proof']['passed'], result)
        self.assertEqual(result['proof']['runner'], {'path': str(tool.resolve()), 'sha256': sha(tool)})
        replayed = self.gate()
        self.assertTrue(replayed['replayed'])

    def test_legacy_config_without_runner_behaves_as_before(self):
        self.seed_repo()
        tool = self.script(self.repo / 'tools', 'check', 'echo ok\n')
        state = read_state(self.root)
        run = state['data']['runs']['run']
        legacy = {'repo_id': 'r', 'command': ['./tools/check'], 'contract': {'kind': 'exit-status'}}
        request = {'run_id': 'run', 'actor_id': 'human', 'gates': {'security': legacy}}
        transact(self.root, state['version'], 'legacy-cfg', {'kind': 'domain.harden.configure', 'payload': {'request': request}})
        self.assertNotIn('runner', read_state(self.root)['data']['runs']['run']['hardening_config']['security'])
        tool.write_text('#!/bin/sh\necho changed\n')
        result = self.gate()
        self.assertTrue(result['proof']['passed'], result)


if __name__ == '__main__':
    unittest.main()
