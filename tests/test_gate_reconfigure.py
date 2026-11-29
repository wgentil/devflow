"""AUT-11: harden configure, run again after GATE_RUNNER_CHANGED, keeps the proofs of gates that did not change."""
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
from workflow_lib import store
from workflow_lib.journal_domains import digest
from workflow_lib.recovery import recovery_for
from workflow_lib.store import read_state
import run as devflow_run
from platform_runners import make_runner


def reduced(proofs, config, request, interpreter_allow=None):
    """Apply one configure event to a run that already holds `config` and `proofs`; return the run."""
    state = store._empty()
    run = {'id': 'run', 'status': 'active', 'plan': {'work_items': [{'id': 'w', 'repo_id': 'r'}]},
           'hardening_config': config, 'hardening_proofs': proofs, 'hardening_config_hash': 'old-hash'}
    if interpreter_allow is not None:
        run['verify_interpreter_allow'] = list(interpreter_allow)
    state['data'] = {'repositories': {'r': {'location': '/repo'}}, 'runs': {'run': run}}
    store._apply_event(state, {'operation_id': 'op', 'kind': 'domain.harden.configure', 'payload': {'request': request}})
    return state['data']['runs']['run']


GATE = {'repo_id': 'r', 'command': ['check'], 'contract': {'kind': 'exit-status'},
        'runner': {'which': '/bin/check', 'sha256': 'a' * 64}}


def proof_of(config):
    return {'passed': True, 'config_hash': 'old-hash', 'gate_config_hash': digest(config), 'repo_id': 'r'}


class ConfigureReducerTests(unittest.TestCase):
    def request(self, gates, **extra):
        return {'run_id': 'run', 'actor_id': 'human', 'gates': gates, **extra}

    def test_earlier_configure_events_replay_unchanged(self):
        # A journal recorded before this release has no retain_unchanged_proofs: every proof is cleared, as it was.
        run = reduced({'g': proof_of(GATE)}, {'g': GATE}, self.request({'g': GATE}))
        self.assertEqual(run['hardening_proofs'], {})
        run = reduced({'g': proof_of(GATE)}, {'g': GATE}, self.request({'g': GATE}, retain_unchanged_proofs=False))
        self.assertEqual(run['hardening_proofs'], {})

    def test_retained_proof_is_restamped_with_the_new_config_hash(self):
        run = reduced({'g': proof_of(GATE)}, {'g': GATE}, self.request({'g': GATE}, retain_unchanged_proofs=True))
        self.assertEqual(run['hardening_proofs']['g']['config_hash'], run['hardening_config_hash'])
        self.assertNotEqual(run['hardening_config_hash'], 'old-hash')
        self.assertTrue(run['hardening_proofs']['g']['passed'])

    def test_a_proof_without_gate_config_hash_is_cleared(self):
        # Recorded before this release: nothing proves which configuration it ran under, so it fails closed.
        legacy = {k: v for k, v in proof_of(GATE).items() if k != 'gate_config_hash'}
        run = reduced({'g': legacy}, {'g': GATE}, self.request({'g': GATE}, retain_unchanged_proofs=True))
        self.assertEqual(run['hardening_proofs'], {})

    def test_every_gate_field_is_part_of_the_comparison(self):
        changes = {'argv': {'command': ['check', '--strict']},
                   'runner path': {'runner': {'which': '/other/check', 'sha256': 'a' * 64}},
                   'runner sha': {'runner': {'which': '/bin/check', 'sha256': 'b' * 64}},
                   'timeout': {'timeout_seconds': 30}, 'env_allow': {'env_allow': ['HOME']},
                   'contract': {'contract': {'kind': 'json-report', 'version': 1}},
                   'repository': {'repo_id': 'r2'}, 'other field': {'note': 'x'}}
        for name, change in changes.items():
            with self.subTest(name):
                state = store._empty()
                new = {**GATE, **change}
                run = {'id': 'run', 'status': 'active', 'plan': {'work_items': [{'id': 'w', 'repo_id': 'r'}, {'id': 'x', 'repo_id': 'r2'}]},
                       'hardening_config': {'g': GATE}, 'hardening_proofs': {'g': proof_of(GATE)}}
                state['data'] = {'repositories': {'r': {'location': '/repo'}, 'r2': {'location': '/repo2'}}, 'runs': {'run': run}}
                store._apply_event(state, {'operation_id': 'op', 'kind': 'domain.harden.configure', 'payload': {
                    'request': self.request({'g': new}, retain_unchanged_proofs=True)}})
                self.assertEqual(state['data']['runs']['run']['hardening_proofs'], {})

    def test_a_changed_interpreter_allow_clears_every_proof(self):
        for before, after in ((None, ['bash']), (['bash'], None), (['bash'], ['sh'])):
            with self.subTest(before=before, after=after):
                extra = {} if after is None else {'interpreter_allow': after}
                run = reduced({'g': proof_of(GATE)}, {'g': GATE},
                              self.request({'g': GATE}, retain_unchanged_proofs=True, **extra), before)
                self.assertEqual(run['hardening_proofs'], {})
        run = reduced({'g': proof_of(GATE)}, {'g': GATE},
                      self.request({'g': GATE}, retain_unchanged_proofs=True, interpreter_allow=['bash']), ['bash'])
        self.assertIn('g', run['hardening_proofs'])

    def test_a_dropped_gate_loses_its_proof(self):
        other = {**GATE, 'command': ['other']}
        run = reduced({'g': proof_of(GATE), 'h': proof_of(other)}, {'g': GATE, 'h': other},
                      self.request({'g': GATE}, retain_unchanged_proofs=True))
        self.assertEqual(sorted(run['hardening_proofs']), ['g'])

    def test_a_proof_whose_hash_names_another_config_is_cleared(self):
        stale = {**proof_of(GATE), 'gate_config_hash': digest({**GATE, 'command': ['older']})}
        run = reduced({'g': stale}, {'g': GATE}, self.request({'g': GATE}, retain_unchanged_proofs=True))
        self.assertEqual(run['hardening_proofs'], {})


class GateReconfigureTests(unittest.TestCase):
    setUp = journal.ExecutionIntegrationTests.setUp
    tearDown = journal.ExecutionIntegrationTests.tearDown
    seed_repo = journal.ExecutionIntegrationTests.seed_repo

    def run_cli(self, group, operation, *args):
        result = subprocess.run([sys.executable, '-B', str(ENTRY), group, operation, '--root', str(self.root), *args],
                                capture_output=True, text=True)
        return result, json.loads(result.stdout)

    def cli(self, operation, data, op, ok=True):
        self.input.write_text(json.dumps(data))
        result, out = self.run_cli('harden', operation, '--input', str(self.input), '--operation-id', op)
        if ok:
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return out

    def tools(self, **names):
        """Runners outside the repository, so replacing one does not change the repository fingerprint."""
        directory = Path(self.temp.name) / 'tools'
        return {key: make_runner(directory, name, stdout=f'{name}\n') for key, name in names.items()}

    def configure(self, runners, op='config', **extra):
        gates = {gate: {'repo_id': 'r', 'command': [str(path)], **extra.get(gate, {})} for gate, path in runners.items()}
        return self.cli('configure', {'run_id': 'run', 'actor_id': 'human', 'gates': gates}, op)

    def prove(self, gates, prefix='gate'):
        for gate in gates:
            out = self.cli('gate', {'run_id': 'run', 'gate_id': gate}, f'{prefix}-{gate}')
            self.assertTrue(out['proof']['passed'], out)

    def run_state(self):
        return read_state(self.root)['data']['runs']['run']

    def test_reconfigure_keeps_unchanged_gate_proofs_and_clears_changed(self):
        self.seed_repo()
        runners = self.tools(a='gate-a', b='gate-b')
        self.configure(runners)
        self.prove(['a', 'b'])
        kept = self.run_state()['hardening_proofs']['a']
        make_runner(runners['b'].parent, runners['b'].name, stdout='replaced\n')
        refused = self.cli('gate', {'run_id': 'run', 'gate_id': 'b'}, 'gate-b-again', ok=False)
        self.assertEqual(refused['error'], 'GATE_RUNNER_CHANGED', refused)
        self.configure(runners, op='config-again')
        run = self.run_state()
        self.assertEqual(sorted(run['hardening_proofs']), ['a'])
        self.assertEqual(run['hardening_proofs']['a']['config_hash'], run['hardening_config_hash'])
        self.assertEqual({k: v for k, v in run['hardening_proofs']['a'].items() if k != 'config_hash'},
                         {k: v for k, v in kept.items() if k != 'config_hash'})
        self.prove(['b'], prefix='gate-new')
        self.assertEqual(sorted(self.run_state()['hardening_proofs']), ['a', 'b'])

    def test_changed_config_or_runner_sha_clears_only_that_gate(self):
        self.seed_repo()
        runners = self.tools(a='gate-a', b='gate-b', c='gate-c', d='gate-d')
        self.configure(runners)
        self.prove(['a', 'b', 'c', 'd'])
        make_runner(runners['c'].parent, runners['c'].name, stdout='replaced\n')   # c: new runner sha256
        gates = {gate: {'repo_id': 'r', 'command': [str(path)]} for gate, path in runners.items()}
        gates['b']['command'] = [str(runners['b']), '--strict']                     # b: new argv
        gates['d']['timeout_seconds'] = 45                                          # d: new timeout
        self.cli('configure', {'run_id': 'run', 'actor_id': 'human', 'gates': gates}, 'config-changed')
        self.assertEqual(sorted(self.run_state()['hardening_proofs']), ['a'])

    def test_new_proofs_record_gate_config_hash_and_survive_an_identical_reconfigure(self):
        self.seed_repo()
        runners = self.tools(a='gate-a')
        self.configure(runners)
        self.prove(['a'])
        self.assertEqual(self.run_state()['hardening_proofs']['a']['gate_config_hash'],
                         digest(self.run_state()['hardening_config']['a']))
        self.configure(runners, op='config-same')
        self.assertEqual(sorted(self.run_state()['hardening_proofs']), ['a'])

    def test_gate_runner_changed_names_gates_and_exact_command(self):
        self.seed_repo()
        runners = self.tools(a='gate-a', b='gate-b', c='gate-c')
        self.configure(runners)
        for gate in ('a', 'c'):
            make_runner(runners[gate].parent, runners[gate].name, stdout='replaced\n')
        refused = self.cli('gate', {'run_id': 'run', 'gate_id': 'a'}, 'gate-a', ok=False)
        self.assertEqual(refused['error'], 'GATE_RUNNER_CHANGED', refused)
        self.assertEqual(refused['gate_ids'], ['a', 'c'])
        self.assertEqual(refused['run_id'], 'run')
        self.assertEqual(set(refused['configured']), {'path', 'sha256'})
        self.assertEqual(set(refused['current']), {'path', 'sha256'})
        entry = refused['recovery'][0]
        self.assertEqual(entry['kind'], 'command', entry)
        argv = entry['argv']
        self.assertEqual(argv[:2], ['harden', 'configure'])
        self.assertEqual(argv[argv.index('--reuse-run-config') + 1], 'run')
        self.assertEqual(argv[argv.index('--root') + 1], str(self.root))
        self.assertTrue(argv[argv.index('--operation-id') + 1].startswith('harden-reconfigure:'))
        self.assertNotIn('--input', argv)
        self.assertIn('The runner of gate a, c changed', entry['note'])
        parsed = devflow_run.build_parser().parse_args(argv)
        self.assertEqual(parsed.reuse_run_config, 'run')
        # The command it names is runnable as printed and clears the refusal.
        self.assertEqual(argv[argv.index('--actor-id') + 1], '<actor-id>')
        self.assertEqual(entry['inputs']['--actor-id']['needs'], 'your own actor id (the id this agent records for itself), for example the id this session already uses; do not ask a person for it')
        filled = [('alice' if a == '<actor-id>' else a) for a in argv]
        result = subprocess.run([sys.executable, '-B', str(ENTRY), *filled], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(read_state(self.root)['operations'][argv[argv.index('--operation-id') + 1]]['payload']['request']['actor_id'], 'alice')
        self.prove(['a', 'c'], prefix='gate-after')

    def test_recovery_builder_is_a_command_entry_for_the_exact_command(self):
        # harden configure is neither human-approval gated nor guarded on enforced runs (it only records the
        # configuration a run already holds), so the recovery is a command the agent runs itself.
        details = {'gate_ids': ['b', 'a'], 'run_id': 'run', 'state_version': 7}
        entries = recovery_for('GATE_RUNNER_CHANGED', details, {'root': '/control'})
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]['kind'], 'command')
        self.assertEqual(entries[0]['argv'], ['harden', 'configure', '--root', '/control', '--reuse-run-config', 'run',
                                              '--actor-id', '<actor-id>', '--operation-id', 'harden-reconfigure:run:7'])
        self.assertIn('a, b', entries[0]['note'])
        devflow_run.build_parser().parse_args(entries[0]['argv'])
        bare = recovery_for('GATE_RUNNER_CHANGED', {}, {})
        self.assertEqual(bare[0]['argv'][bare[0]['argv'].index('--operation-id') + 1], '<operation-id>')
        devflow_run.build_parser().parse_args(bare[0]['argv'])

    def test_reuse_run_config_records_current_runner(self):
        self.seed_repo()
        runners = self.tools(a='gate-a', b='gate-b')
        self.configure(runners, b={'timeout_seconds': 60})
        self.prove(['a', 'b'])
        make_runner(runners['b'].parent, runners['b'].name, stdout='replaced\n')
        new_sha = hashlib.sha256(runners['b'].read_bytes()).hexdigest()
        result, out = self.run_cli('harden', 'configure', '--reuse-run-config', 'run', '--actor-id', 'alice', '--operation-id', 'reuse')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        run = self.run_state()
        self.assertEqual(run['hardening_config']['b']['runner']['sha256'], new_sha)
        self.assertEqual(run['hardening_config']['b']['timeout_seconds'], 60)
        self.assertEqual(sorted(run['hardening_proofs']), ['a'])
        # The same operation again is a replay, and the changed runner is run by the gate now.
        again, replay = self.run_cli('harden', 'configure', '--reuse-run-config', 'run', '--actor-id', 'alice', '--operation-id', 'reuse')
        self.assertTrue(replay['replayed'], replay)
        self.prove(['b'], prefix='gate-new')

    def test_reuse_run_config_refuses_a_run_without_configuration(self):
        self.seed_repo()
        result, out = self.run_cli('harden', 'configure', '--reuse-run-config', 'run', '--actor-id', 'alice', '--operation-id', 'reuse')
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(out['error'], 'REUSE_RUN_CONFIG_UNAVAILABLE', out)
        entry = out['recovery'][0]
        self.assertEqual(entry['kind'], 'command')
        self.assertIn('--input', entry['argv'])
        self.assertEqual(entry['inputs']['--input'], {'schema': 'harden-configure', 'run_id': 'run'})
        self.assertEqual(entry['argv'][entry['argv'].index('--root') + 1], str(self.root))
        self.assertNotIn('<run-id>', json.dumps(entry))
        devflow_run.build_parser().parse_args(entry['argv'])
        missing, out = self.run_cli('harden', 'configure', '--reuse-run-config', 'nope', '--actor-id', 'alice', '--operation-id', 'reuse2')
        self.assertEqual(out['error'], 'REUSE_RUN_CONFIG_UNAVAILABLE', out)
        self.assertNotIn('hardening_config', self.run_state())

    def test_reuse_run_config_without_root_is_refused_accurately(self):
        self.seed_repo()
        result = subprocess.run([sys.executable, '-B', str(ENTRY), 'harden', 'configure', '--reuse-run-config', 'run',
                                 '--actor-id', 'alice', '--operation-id', 'noroot'], capture_output=True, text=True)
        out = json.loads(result.stdout)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(out['error'], 'CONTROL_ROOT_REQUIRED', out)
        self.assertIn('--root', out['message'])

    def test_reuse_run_config_journals_the_callers_actor_and_requires_one(self):
        self.seed_repo()
        runners = self.tools(a='gate-a')
        self.configure(runners)
        result, out = self.run_cli('harden', 'configure', '--reuse-run-config', 'run', '--operation-id', 'noactor')
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(out['error'], 'ACTOR_REQUIRED', out)
        entry = out['recovery'][0]
        self.assertEqual(entry['kind'], 'command')
        self.assertEqual(entry['argv'][entry['argv'].index('--reuse-run-config') + 1], 'run')
        self.assertIn('--actor-id', entry['argv'])
        devflow_run.build_parser().parse_args(entry['argv'])
        self.assertNotIn('noactor', read_state(self.root)['operations'])
        result, out = self.run_cli('harden', 'configure', '--reuse-run-config', 'run', '--actor-id', 'alice', '--operation-id', 'withactor')
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertEqual(read_state(self.root)['operations']['withactor']['payload']['request']['actor_id'], 'alice')

    def test_reuse_run_config_and_input_are_exclusive(self):
        self.seed_repo()
        self.input.write_text('{}')
        result, out = self.run_cli('harden', 'configure', '--input', str(self.input), '--reuse-run-config', 'run',
                                   '--operation-id', 'both')
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(out['error'], 'INVALID_ARGUMENTS', out)
        result, out = self.run_cli('harden', 'configure', '--operation-id', 'neither')
        self.assertEqual(out['error'], 'INVALID_ARGUMENTS', out)
        result, out = self.run_cli('harden', 'gate', '--reuse-run-config', 'run', '--operation-id', 'gate')
        self.assertEqual(out['error'], 'INVALID_ARGUMENTS', out)


if __name__ == '__main__':
    unittest.main()
