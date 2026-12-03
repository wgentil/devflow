"""Task 27c F8: after a run's first gate configuration, a configuration with another config_hash needs a recorded human
`gate-change` approval bound to the run and both hashes. An identical configuration and the AUT-11 `--reuse-run-config`
re-pin need none."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_journal_integration as journal  # noqa: E402
from workflow_lib.store import read_state, transact  # noqa: E402
from platform_runners import make_runner  # noqa: E402
import run as devflow_run  # noqa: E402

ENTRY = journal.ENTRY
USER = {'kind': 'user-message', 'ref': 'message-7'}
ENFORCEMENT = {'protocol': 'devflow.python-enforcement/v1', 'policy_version': 1}


class GateChangeApprovalTests(unittest.TestCase):
    setUp = journal.ExecutionIntegrationTests.setUp
    tearDown = journal.ExecutionIntegrationTests.tearDown

    def seed(self, enforced=True):
        self.repo = Path(self.temp.name) / 'repo'
        self.repo.mkdir()
        (self.repo / 'app.py').write_text('x=1\n')
        subprocess.run(['git', 'init', '-q'], cwd=self.repo, check=True)
        subprocess.run(['git', 'add', '.'], cwd=self.repo, check=True)
        subprocess.run(['git', '-c', 'user.name=fixture', '-c', 'user.email=fixture@test', 'commit', '-qm', 'base'],
                       cwd=self.repo, check=True)
        run = {'id': 'run', 'status': 'active', 'plan': {'work_items': [{'id': 'W1', 'repo_id': 'r'}]},
               'actors': {'implementer': 'agent-1'}, 'implementer_actors': ['agent-1']}
        if enforced:
            run['enforcement'] = dict(ENFORCEMENT)
        transact(self.root, 0, 'fixture', {'kind': 'fixture', 'payload': {
            'repositories': {'r': {'location': str(self.repo)}}, 'runs': {'run': run}}})
        tools = Path(self.temp.name) / 'tools'
        self.runner = make_runner(tools, 'gate-a', stdout='ok\n')

    def call(self, *args):
        result = subprocess.run([sys.executable, '-B', str(ENTRY), *map(str, args)], capture_output=True, text=True)
        return result.returncode, json.loads(result.stdout)

    def configure(self, gates, op, actor='agent-1'):
        path = Path(self.temp.name) / (op + '.json')
        path.write_text(json.dumps({'run_id': 'run', 'actor_id': actor, 'gates': gates}))
        return self.call('harden', 'configure', '--root', self.root, '--input', path, '--operation-id', op)

    def gates(self, **extra):
        return {'unit': {'repo_id': 'r', 'command': [str(self.runner)], 'pre_review': True, 'item_ids': ['W1'], **extra}}

    def approve(self, subject, op='approve-1', actor='wayne'):
        path = Path(self.temp.name) / (op + '.json')
        path.write_text(json.dumps({'kind': 'gate-change', 'subject': subject, 'actor_id': actor, 'provenance': USER}))
        return self.call('run', 'approve', '--root', self.root, '--run-id', 'run', '--input', path, '--operation-id', op)

    def run_state(self):
        return read_state(self.root)['data']['runs']['run']

    def test_first_configuration_needs_no_approval(self):
        self.seed()
        code, out = self.configure(self.gates(), 'config-1')
        self.assertEqual(code, 0, out)

    def test_implementer_reconfigure_is_refused_with_a_human_decision_naming_both_hashes(self):
        self.seed()
        self.assertEqual(self.configure(self.gates(), 'config-1')[0], 0)
        old = self.run_state()['hardening_config_hash']
        loosened = {'unit': {'repo_id': 'r', 'command': [str(self.runner)]}}  # drops pre_review and item_ids
        before = read_state(self.root)['version']
        code, error = self.configure(loosened, 'config-2')
        self.assertNotEqual(code, 0)
        self.assertEqual(error['error'], 'HUMAN_APPROVAL_REQUIRED', error)
        self.assertEqual(error['approval_kind'], 'gate-change')
        self.assertEqual(read_state(self.root)['version'], before)
        self.assertEqual(self.run_state()['hardening_config_hash'], old)
        entry = error['recovery'][0]
        self.assertEqual(entry['kind'], 'human-decision', entry)
        self.assertEqual(entry['decision'], 'gate-change-approval')
        self.assertEqual(entry['argv'][:2], ['run', 'approve'])
        subject = entry['inputs']['--input']['subject']
        self.assertEqual(subject['run_id'], 'run')
        self.assertEqual(subject['old_config_hash'], old)
        self.assertTrue(subject['new_config_hash'] and subject['new_config_hash'] != old)
        self.assertEqual(entry['then'][:2], ['harden', 'configure'])
        parser = devflow_run.build_parser()
        parser.parse_args(entry['argv'])
        parser.parse_args(entry['then'])

    def test_additions_and_removals_also_need_approval(self):
        self.seed()
        self.assertEqual(self.configure(self.gates(), 'config-1')[0], 0)
        other = make_runner(Path(self.temp.name) / 'tools', 'gate-b', stdout='ok\n')
        added = {**self.gates(), 'lint': {'repo_id': 'r', 'command': [str(other)]}}
        code, error = self.configure(added, 'config-add')
        self.assertEqual(error.get('error'), 'HUMAN_APPROVAL_REQUIRED', error)

    def test_approved_reconfigure_succeeds(self):
        self.seed()
        self.assertEqual(self.configure(self.gates(), 'config-1')[0], 0)
        loosened = {'unit': {'repo_id': 'r', 'command': [str(self.runner)]}}
        code, error = self.configure(loosened, 'config-2')
        subject = error['recovery'][0]['inputs']['--input']['subject']
        code, out = self.approve(subject)
        self.assertEqual(code, 0, out)
        code, out = self.configure(loosened, 'config-3')
        self.assertEqual(code, 0, out)
        self.assertEqual(self.run_state()['hardening_config_hash'], subject['new_config_hash'])

    def test_approval_bound_to_other_hashes_is_refused(self):
        self.seed()
        self.assertEqual(self.configure(self.gates(), 'config-1')[0], 0)
        loosened = {'unit': {'repo_id': 'r', 'command': [str(self.runner)]}}
        code, error = self.configure(loosened, 'config-2')
        subject = error['recovery'][0]['inputs']['--input']['subject']
        for wrong in ({**subject, 'new_config_hash': 'f' * 64}, {**subject, 'old_config_hash': 'e' * 64}):
            with self.subTest(wrong=wrong):
                self.assertEqual(self.approve(wrong, op='approve-' + wrong['new_config_hash'][:4] + wrong['old_config_hash'][:4])[0], 0)
        code, error = self.configure(loosened, 'config-3')
        self.assertEqual(error.get('error'), 'HUMAN_APPROVAL_REQUIRED', error)

    def test_implementer_cannot_approve_the_change(self):
        self.seed()
        self.assertEqual(self.configure(self.gates(), 'config-1')[0], 0)
        loosened = {'unit': {'repo_id': 'r', 'command': [str(self.runner)]}}
        code, error = self.configure(loosened, 'config-2')
        subject = error['recovery'][0]['inputs']['--input']['subject']
        code, out = self.approve(subject, actor='agent-1')
        self.assertNotEqual(code, 0)
        self.assertEqual(out['error'], 'HUMAN_APPROVAL_INVALID', out)

    def test_approval_subject_must_name_this_run_and_both_hashes(self):
        self.seed()
        code, out = self.approve({'run_id': 'run', 'old_config_hash': 'a' * 64})
        self.assertEqual(out.get('error'), 'HUMAN_APPROVAL_INVALID', out)
        code, out = self.approve({'run_id': 'other', 'old_config_hash': 'a' * 64, 'new_config_hash': 'b' * 64}, op='a2')
        self.assertEqual(out.get('error'), 'HUMAN_APPROVAL_INVALID', out)

    def test_identical_repin_needs_no_approval(self):
        self.seed()
        self.assertEqual(self.configure(self.gates(), 'config-1')[0], 0)
        code, out = self.configure(self.gates(), 'config-same')
        self.assertEqual(code, 0, out)
        make_runner(self.runner.parent, self.runner.name, stdout='replaced\n')
        code, out = self.call('harden', 'configure', '--root', self.root, '--reuse-run-config', 'run', '--actor-id', 'agent-1',
                              '--operation-id', 'reuse')
        self.assertEqual(code, 0, out)

    def test_unenforced_run_keeps_reconfiguring_freely(self):
        self.seed(enforced=False)
        self.assertEqual(self.configure(self.gates(), 'config-1')[0], 0)
        code, out = self.configure({'unit': {'repo_id': 'r', 'command': [str(self.runner)]}}, 'config-2')
        self.assertEqual(code, 0, out)


class GateChangeAcceptanceTests(unittest.TestCase):
    def test_taxonomy_registers_the_decision(self):
        from workflow_lib.stop_taxonomy import EXTRA_APPROVALS, RUN_LEVEL, APPROVAL_KINDS, classify_stop
        from workflow_lib.recovery import DECISIONS, recovery_for
        self.assertEqual(EXTRA_APPROVALS['gate-change-approval'], frozenset({'HUMAN_APPROVAL_REQUIRED'}))
        self.assertIn('gate-change-approval', RUN_LEVEL)
        self.assertIn('gate-change-approval', DECISIONS)
        self.assertEqual(APPROVAL_KINDS['gate-change-approval'], 'gate-change')
        subject = {'run_id': 'run', 'old_config_hash': 'a' * 64, 'new_config_hash': 'b' * 64}
        recovery = recovery_for('HUMAN_APPROVAL_REQUIRED', {'approval_kind': 'gate-change', 'subject_hash': 'c' * 64,
                                                            'subject': subject}, {'root': '/control', 'run_id': 'run'})
        stop = {'run_id': 'run', 'reason_code': 'HUMAN_APPROVAL_REQUIRED', 'approval_kind': 'gate-change',
                'result': 'error', 'recovery': recovery}
        self.assertEqual(classify_stop(stop, []).get('class'), 'human-approval')
        self.assertEqual(classify_stop(stop, []).get('decision'), 'gate-change-approval')

    def test_report_counts_the_recorded_approval_under_run(self):
        from workflow_lib import stop_taxonomy
        from unittest import mock
        subject = {'run_id': 'run', 'old_config_hash': 'a' * 64, 'new_config_hash': 'b' * 64}
        state = {'data': {'runs': {'run': {}}}, 'operations': {'op-1': {
            'kind': 'run.approval.recorded', 'sequence': 4, 'operation_id': 'op-1',
            'payload': {'run_id': 'run', 'approval': {'kind': 'gate-change', 'subject': subject, 'actor_id': 'wayne',
                                                      'provenance': USER}}}}}
        with mock.patch('workflow_lib.store.read_state', return_value=state):
            records = stop_taxonomy.journal_records(Path('/nowhere'), 'run')
        self.assertEqual([(r['kind'], r['item']) for r in records], [('gate-change-approval', '(run)')])

    def test_acceptance_reference_lists_the_decision(self):
        text = (Path(__file__).resolve().parents[1] / 'docs' / 'reference' / 'autonomy-acceptance.md').read_text(encoding='utf-8')
        self.assertIn('gate-change-approval', text)
        notes = (Path(__file__).resolve().parents[1] / 'docs' / 'releases' / 'v0.3.21.md').read_text(encoding='utf-8')
        self.assertIn('gate-change', notes)


if __name__ == '__main__':
    unittest.main()
