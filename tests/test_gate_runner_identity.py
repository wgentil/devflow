"""Codex 7: a configured gate runs only the runner recorded by harden configure."""
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
import contextlib
import io
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_journal_integration as journal
ENTRY = journal.ENTRY
from workflow_lib.store import read_state, transact, WorkflowError
from workflow_lib import hardening
import run as entry
from commands import harden as harden_command
import test_subprocess_env_hardening as subprocess_env_tests
from platform_runners import bare, make_runner, unreadable_to_others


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

    def script(self, directory, name, **options):
        return make_runner(Path(directory), name, **options)

    def configure(self, command):
        self.cli('harden', 'configure', {'run_id': 'run', 'actor_id': 'human',
                 'gates': {'security': {'repo_id': 'r', 'command': command}}}, 'config')

    def gate(self, op='gate', env=None):
        return self.cli('harden', 'gate', {'run_id': 'run', 'gate_id': 'security'}, op, expect_ok=False, env=env)

    def test_runner_swapped_after_configure_is_refused(self):
        self.seed_repo()
        tool = self.script(self.repo / 'tools', 'check', stdout='ok\n')
        self.configure([f'./tools/{tool.name}'])
        tool = make_runner(tool.parent, 'check', stdout='swapped\n')
        result = self.gate()
        self.assertEqual(result.get('error'), 'GATE_RUNNER_CHANGED', result)
        self.assertIn('harden configure', result['message'])
        self.assertIn(str(tool.resolve()), result['message'])

    def test_path_change_resolving_other_binary_is_refused(self):
        self.seed_repo()
        first = self.script(Path(self.temp.name) / 'bin1', 'devflow-check', stdout='one\n')
        second = self.script(Path(self.temp.name) / 'bin2', 'devflow-check', stdout='two\n')
        base = {**os.environ}
        self.input.write_text(json.dumps({'run_id': 'run', 'actor_id': 'human',
                              'gates': {'security': {'repo_id': 'r', 'command': [bare('devflow-check')]}}}))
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
        tool = self.script(self.repo / 'tools', 'check', stdout='ok\n')
        self.configure([f'./tools/{tool.name}'])
        result = self.gate()
        self.assertTrue(result['proof']['passed'], result)
        self.assertEqual(result['proof']['runner'], {'path': str(tool.resolve()), 'sha256': sha(tool)})
        replayed = self.gate()
        self.assertTrue(replayed['replayed'])

    def test_legacy_config_without_runner_behaves_as_before(self):
        self.seed_repo()
        tool = self.script(self.repo / 'tools', 'check', stdout='ok\n')
        state = read_state(self.root)
        run = state['data']['runs']['run']
        legacy = {'repo_id': 'r', 'command': [f'./tools/{tool.name}'], 'contract': {'kind': 'exit-status'}}
        request = {'run_id': 'run', 'actor_id': 'human', 'gates': {'security': legacy}}
        from workflow_lib import store  # a committed legacy event: fresh appends now need a runner
        with mock.patch.object(store, '_guard_fresh_markers'):
            transact(self.root, state['version'], 'legacy-cfg', {'kind': 'domain.harden.configure', 'payload': {'request': request}})
        self.assertNotIn('runner', read_state(self.root)['data']['runs']['run']['hardening_config']['security'])
        make_runner(tool.parent, 'check', stdout='changed\n')
        result = self.gate()
        self.assertTrue(result['proof']['passed'], result)

    def test_fresh_configure_of_an_unresolvable_runner_is_refused(self):
        # Codex re-review 2 finding 1: a fresh configuration that records no runner identity would skip the
        # comparison for good, so whichever runner later resolves (here via a changed PATH) would pass.
        self.seed_repo()
        base = {**os.environ}
        unreadable = self.script(Path(self.temp.name) / 'locked', 'devflow-locked-check', stdout='locked\n')
        # chmod 0o111 on POSIX; a byte-range lock on Windows, where chmod cannot take read access away.
        with unreadable_to_others(unreadable):
            cases = {'unhashable': (['devflow-locked-check'], f'{unreadable.parent}{os.pathsep}{base["PATH"]}'),
                     'missing': (['devflow-h1-check'], base['PATH'])}
            for name, (command, path) in cases.items():
                with self.subTest(name):
                    self.input.write_text(json.dumps({'run_id': 'run', 'actor_id': 'human',
                                          'gates': {'security': {'repo_id': 'r', 'command': command}}}))
                    configured = subprocess.run([sys.executable, str(ENTRY), 'harden', 'configure', '--root', str(self.root),
                                                 '--input', str(self.input), '--operation-id', 'config-' + name],
                                                capture_output=True, text=True, env={**base, 'PATH': path})
                    result = json.loads(configured.stdout)
                    self.assertEqual(result.get('error'), 'GATE_RUNNER_UNRESOLVED', result)
                    self.assertIn('harden configure', result['message'])
                    self.assertIn('resolvable', result['message'])
                    self.assertNotIn('hardening_config', read_state(self.root)['data']['runs']['run'])
        later = self.script(Path(self.temp.name) / 'later', 'devflow-h1-check', stdout='other\n')
        result = self.gate(env={**base, 'PATH': f'{later.parent}{os.pathsep}{base["PATH"]}'})
        self.assertNotIn('proof', result)
        self.assertEqual(result.get('error'), 'GATE_NOT_CONFIGURED', result)

    def test_committed_null_runner_configuration_still_runs(self):
        # A configuration committed with a null runner (before this check) replays and runs as before.
        self.seed_repo()
        tool = self.script(self.repo / 'tools', 'check', stdout='ok\n')
        state = read_state(self.root)
        config = {'repo_id': 'r', 'command': [f'./tools/{tool.name}'], 'contract': {'kind': 'exit-status'},
                  'runner': {'which': None, 'sha256': None}}
        request = {'run_id': 'run', 'actor_id': 'human', 'gates': {'security': config}}
        from workflow_lib import store
        with mock.patch.object(store, '_guard_fresh_markers'):
            transact(self.root, state['version'], 'legacy-null', {'kind': 'domain.harden.configure', 'payload': {'request': request}})
        self.assertEqual(read_state(self.root)['data']['runs']['run']['hardening_config']['security']['runner'],
                         {'which': None, 'sha256': None})
        from workflow_lib.storage_maintenance import verify_store
        verified = verify_store(self.root, full=True)
        self.assertTrue(verified['valid'], verified)
        make_runner(tool.parent, 'check', stdout='changed\n')
        result = self.gate()
        self.assertTrue(result['proof']['passed'], result)

    def switching_resolver(self, *paths):
        """Codex re-review 4 probe: each lookup of the gate command returns the next path (the last repeats)."""
        calls = []
        def resolve(command, root, env):
            calls.append(list(command))
            return [str(paths[min(len(calls), len(paths)) - 1]), *command[1:]]
        return resolve, calls

    def executed_runners(self, run_mock, *paths):
        names = {str(path) for path in paths}
        return [call.args[0][0] for call in run_mock.call_args_list if call.args and call.args[0] and call.args[0][0] in names]

    def test_verify_gate_resolves_once_so_a_switched_lookup_cannot_pass(self):
        self.seed_repo()
        evil = self.script(self.repo / 'evil', 'check', stdout='evil\n')
        approved = self.script(Path(self.temp.name) / 'trusted', 'check', stdout='approved\n')
        expected = {'which': str(approved), 'sha256': sha(approved)}
        resolve, calls = self.switching_resolver(evil, approved)
        with mock.patch.object(hardening, 'resolve_command', side_effect=resolve), \
             mock.patch.object(hardening.subprocess, 'run', wraps=subprocess.run) as run_mock:
            with self.assertRaises(WorkflowError) as raised:
                hardening.verify_gate(self.repo, 'run', 'security', ['check'], expected_runner=expected)
        self.assertEqual(raised.exception.code, 'GATE_RUNNER_CHANGED')
        self.assertEqual(len(calls), 1, calls)
        self.assertEqual(self.executed_runners(run_mock, evil, approved), [])

    def test_verify_gate_records_the_runner_it_executes(self):
        self.seed_repo()
        approved = self.script(Path(self.temp.name) / 'trusted', 'check', stdout='approved\n')
        evil = self.script(self.repo / 'evil', 'check', stdout='evil\n')
        expected = {'which': str(approved), 'sha256': sha(approved)}
        resolve, calls = self.switching_resolver(approved, evil)
        with mock.patch.object(hardening, 'resolve_command', side_effect=resolve), \
             mock.patch.object(hardening.subprocess, 'run', wraps=subprocess.run) as run_mock:
            try:
                proof = hardening.verify_gate(self.repo, 'run', 'security', ['check'], expected_runner=expected)
            except WorkflowError as exc:
                self.fail('the runner check looked the command up again: ' + exc.code)
        self.assertTrue(proof['passed'], proof)
        self.assertEqual(self.executed_runners(run_mock, evil, approved), [str(approved)])
        self.assertEqual(proof['runner'], {'path': str(approved), 'sha256': sha(approved)})
        self.assertEqual(len(calls), 1, calls)

    def test_harden_gate_looks_the_runner_up_once(self):
        self.seed_repo()
        approved = self.script(self.repo / 'tools', 'check', stdout='approved\n').resolve()
        evil = self.script(self.repo / 'evil', 'check', stdout='evil\n').resolve()
        self.configure([f'./tools/{approved.name}'])
        # Pre-start check, execution and identity check would each see a different answer if looked up again.
        resolve, calls = self.switching_resolver(approved, evil, approved)
        self.input.write_text(json.dumps({'run_id': 'run', 'gate_id': 'security'}))
        out = io.StringIO()
        with mock.patch.object(hardening, 'resolve_command', side_effect=resolve), \
             mock.patch.object(harden_command, 'resolve_command', side_effect=resolve), \
             mock.patch.object(hardening.subprocess, 'run', wraps=subprocess.run) as run_mock, \
             contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            entry.main(['harden', 'gate', '--root', str(self.root), '--input', str(self.input), '--operation-id', 'gate'])
        result = json.loads(out.getvalue().strip().splitlines()[-1])
        executed = self.executed_runners(run_mock, evil, approved)
        self.assertEqual(len(calls), 1, calls)
        self.assertEqual(executed, [str(approved)], result)
        self.assertTrue(result['proof']['passed'], result)
        self.assertEqual(result['proof']['runner']['path'], executed[0])
    def test_runner_swapped_before_the_fingerprint_is_refused(self):
        # Review G2 Minor 1: the runner is hashed after the repository fingerprint, so a swap between them is seen.
        self.seed_repo()
        tool = self.script(self.repo / 'tools', 'check', stdout='ok\n')
        expected = {'which': str(tool.resolve()), 'sha256': sha(tool)}
        from workflow_lib import evidence
        real_fingerprint = evidence.repository_fingerprint
        def swap_then_fingerprint(root):
            if b'evil' not in tool.read_bytes():
                make_runner(tool.parent, 'check', stdout='evil\n')
            return real_fingerprint(root)
        with mock.patch.object(evidence, 'repository_fingerprint', side_effect=swap_then_fingerprint), \
             mock.patch.object(hardening.subprocess, 'run', wraps=subprocess.run) as run_mock:
            try:
                proof = hardening.verify_gate(self.repo, 'run', 'security', [str(tool.resolve())], expected_runner=expected)
            except WorkflowError as exc:
                proof = {'error': exc.code}
        self.assertEqual(proof.get('error'), 'GATE_RUNNER_CHANGED', proof)
        self.assertEqual(self.executed_runners(run_mock, tool.resolve()), [])

    def test_symlink_retargeted_after_hashing_is_refused(self):
        # Review G2 Minor 1, ruling R47: the launch keeps argv[0] (symlinked venvs need it), so a symlink retargeted
        # after hashing is detected after the run and the gate fails GATE_RUNNER_CHANGED, even if the replacement passes.
        self.seed_repo()
        approved = self.script(Path(self.temp.name) / 'trusted', 'check')
        evil = self.script(Path(self.temp.name) / 'other', 'check')
        links = Path(self.temp.name) / 'links'
        links.mkdir()
        link = links / approved.name
        link.symlink_to(approved)
        expected = {'which': str(link), 'sha256': sha(approved)}
        from workflow_lib import tool_execution
        real_started = tool_execution.started
        def retarget_then_start():
            link.unlink()
            link.symlink_to(evil)
            return real_started()
        with mock.patch.object(tool_execution, 'started', side_effect=retarget_then_start):
            proof = hardening.verify_gate(self.repo, 'run', 'security', ['check'], expected_runner=expected, resolved=[str(link)])
        self.assertFalse(proof['passed'], proof)
        self.assertEqual(proof['failure'], 'GATE_RUNNER_CHANGED', proof)
        self.assertEqual(proof['runner'], {'path': str(link), 'sha256': sha(approved)})

    def test_symlinked_runner_is_launched_by_its_argv0_path(self):
        # Ruling R47: a venv's bin/python is a symlink whose prefix comes from the path it is exec'd as, so the
        # gate launches argv[0] as resolved, never its realpath.
        self.seed_repo()
        seen = Path(self.temp.name) / 'seen'
        real = self.script(Path(self.temp.name) / 'base', 'python', argv0_to=seen)
        venv = Path(self.temp.name) / 'venv' / 'bin'
        venv.mkdir(parents=True)
        link = venv / real.name
        link.symlink_to(real)
        expected = {'which': str(link), 'sha256': sha(real)}
        proof = hardening.verify_gate(self.repo, 'run', 'security', ['python'], expected_runner=expected, resolved=[str(link)])
        self.assertTrue(proof['passed'], proof)
        self.assertEqual(seen.read_text().strip(), str(link))

    def test_relative_venv_runner_configures_its_lexical_path_and_gate_passes(self):
        # Ruling R50: configure records the venv interpreter's own path (not its outside target), and the gate,
        # resolving the same command, matches it instead of reporting GATE_RUNNER_CHANGED.
        self.seed_repo()
        venv, python = subprocess_env_tests.make_venv(self, self.repo)
        subprocess_env_tests.commit_prefix_check(self.repo)
        seen = Path(self.temp.name) / 'seen-prefix'
        relative = './' + python.relative_to(self.repo).as_posix()
        self.configure([relative, 'check.py', str(seen), str(venv)])
        config = read_state(self.root)['data']['runs']['run']['hardening_config']['security']
        lexical = str(self.repo.resolve() / relative[2:])
        self.assertEqual(config['runner'], {'which': lexical, 'sha256': sha(os.path.realpath(python))})
        result = self.gate()
        self.assertTrue(result['proof']['passed'], result)
        self.assertEqual(result['proof']['runner'], {'path': lexical, 'sha256': config['runner']['sha256']})
        self.assertEqual(os.path.realpath(seen.read_text()), os.path.realpath(venv))

    def test_venv_reached_by_leaving_and_returning_to_the_repository_is_unresolved(self):
        # Codex re-review 4: a directory that leaves the repository and links back is refused at configure.
        self.seed_repo()
        venv, _ = subprocess_env_tests.make_venv(self, self.repo)
        subprocess_env_tests.commit_prefix_check(self.repo)
        command = subprocess_env_tests.bounce_topology(self.repo, Path(self.temp.name) / 'outside')
        self.input.write_text(json.dumps({'run_id': 'run', 'actor_id': 'human', 'gates': {'security': {
            'repo_id': 'r', 'command': [command, 'check.py', str(Path(self.temp.name) / 'seen'), str(venv)]}}}))
        result = subprocess.run([sys.executable, str(ENTRY), 'harden', 'configure', '--root', str(self.root),
                                 '--input', str(self.input), '--operation-id', 'config'], capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertEqual(json.loads(result.stdout)['error'], 'GATE_RUNNER_UNRESOLVED', result.stdout)


if __name__ == '__main__':
    unittest.main()
