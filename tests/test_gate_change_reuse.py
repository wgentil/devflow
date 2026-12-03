"""Task 27c round 1, C1 and M1: the F8 gate-change rule on the `--reuse-run-config` path, single-use approvals, and the
reducer's check that the approved old configuration is still the current one."""
import json
import subprocess
import unittest

import test_gate_change_approval as base
from workflow_lib import store
from workflow_lib.human_approvals import approval_key


class GateChangeReuse(unittest.TestCase):
    setUp = base.GateChangeApprovalTests.setUp
    tearDown = base.GateChangeApprovalTests.tearDown
    seed = base.GateChangeApprovalTests.seed
    call = base.GateChangeApprovalTests.call
    configure = base.GateChangeApprovalTests.configure
    gates = base.GateChangeApprovalTests.gates
    approve = base.GateChangeApprovalTests.approve
    run_state = base.GateChangeApprovalTests.run_state

    def reuse(self, op):
        return self.call('harden', 'configure', '--root', self.root, '--reuse-run-config', 'run', '--actor-id', 'agent-1',
                         '--operation-id', op)

    def commit_timeout(self, seconds=1000):
        path = self.repo / 'docs' / 'devflow-settings.json'
        path.parent.mkdir(exist_ok=True)
        path.write_text(json.dumps({'schema_version': 1, 'limits': {'gate.timeout_seconds': seconds}}))
        subprocess.run(['git', 'add', '.'], cwd=self.repo, check=True)
        subprocess.run(['git', '-c', 'user.name=f', '-c', 'user.email=f@t', 'commit', '-qm', 'raise'], cwd=self.repo, check=True)

    def test_a_reuse_that_changes_the_configuration_needs_approval(self):
        # The reviewer's probe: a committed timeout change picked up by a reuse.
        self.seed()
        self.assertEqual(self.configure(self.gates(), 'config-1')[0], 0)
        old = self.run_state()['hardening_config_hash']
        self.commit_timeout()
        code, error = self.reuse('reuse-1')
        self.assertNotEqual(code, 0, error)
        self.assertEqual((error['error'], error['approval_kind']), ('HUMAN_APPROVAL_REQUIRED', 'gate-change'))
        self.assertEqual(self.run_state()['hardening_config_hash'], old)
        entry = error['recovery'][0]
        self.assertEqual((entry['kind'], entry['decision']), ('human-decision', 'gate-change-approval'))
        subject = entry['inputs']['--input']['subject']
        self.assertEqual(subject['old_config_hash'], old)
        self.assertEqual(self.approve(subject)[0], 0)
        code, out = self.reuse('reuse-2')
        self.assertEqual(code, 0, out)
        run = self.run_state()
        self.assertEqual(run['hardening_config_hash'], subject['new_config_hash'])
        self.assertEqual(run['hardening_config']['unit']['timeout_seconds'], 1000)

    def test_a_runner_only_reuse_stays_free(self):
        self.seed()
        self.assertEqual(self.configure(self.gates(), 'config-1')[0], 0)
        from platform_runners import make_runner
        make_runner(self.runner.parent, self.runner.name, stdout='replaced\n')
        code, out = self.reuse('reuse-runner')
        self.assertEqual(code, 0, out)
        self.assertNotIn('human_approvals', self.run_state())

    def changed(self):
        self.seed()
        self.assertEqual(self.configure(self.gates(), 'config-1')[0], 0)
        loosened = {'unit': {'repo_id': 'r', 'command': [str(self.runner)]}}
        code, error = self.configure(loosened, 'config-2')
        return loosened, error['recovery'][0]['inputs']['--input']['subject']

    def test_an_approval_is_consumed_by_the_configure_it_authorized(self):
        loosened, subject = self.changed()
        self.assertEqual(self.approve(subject)[0], 0)
        self.assertEqual(self.configure(loosened, 'config-3')[0], 0)
        # Back to the first configuration (approved), then the same change again: it needs a new approval.
        back = {'run_id': 'run', 'old_config_hash': subject['new_config_hash'], 'new_config_hash': subject['old_config_hash']}
        self.assertEqual(self.approve(back, op='approve-back')[0], 0)
        self.assertEqual(self.configure(self.gates(), 'config-4')[0], 0)
        code, error = self.configure(loosened, 'config-5')
        self.assertEqual(error.get('error'), 'HUMAN_APPROVAL_REQUIRED', error)
        self.assertEqual(self.approve(subject, op='approve-again')[0], 0)
        self.assertEqual(self.configure(loosened, 'config-6')[0], 0)

    def test_an_exact_retry_of_the_approved_configure_replays(self):
        loosened, subject = self.changed()
        self.assertEqual(self.approve(subject)[0], 0)
        first = self.configure(loosened, 'config-3')
        again = self.configure(loosened, 'config-3')
        self.assertEqual(first[0], 0)
        self.assertEqual(again[0], 0, again[1])
        self.assertTrue(again[1]['replayed'])

    def test_the_reducer_refuses_an_approval_whose_old_configuration_is_no_longer_current(self):
        loosened, subject = self.changed()
        self.assertEqual(self.approve(subject)[0], 0)
        state = store.read_state(self.root)
        run = state['data']['runs']['run']
        key = approval_key('gate-change', subject)
        request = {'run_id': 'run', 'actor_id': 'agent-1', 'gates': run['hardening_config'],
                   'gate_change': {'approval_key': key, **subject}}
        run['hardening_config_hash'] = 'f' * 64  # a configure landed in between
        with self.assertRaises(store.WorkflowError):
            store._apply_event(state, {'operation_id': 'x', 'kind': 'domain.harden.configure', 'payload': {'request': request}})

    def test_a_consumed_approval_is_refused_by_the_reducer(self):
        loosened, subject = self.changed()
        self.assertEqual(self.approve(subject)[0], 0)
        self.assertEqual(self.configure(loosened, 'config-3')[0], 0)
        run = self.run_state()
        self.assertTrue(run['human_approvals'][approval_key('gate-change', subject)].get('consumed'))


    def test_a_free_configure_checked_before_an_approved_change_is_refused_as_stale(self):
        # Round 2 R4: two configures checked against A; the approved A->B commits first, then the free one (identical
        # to A) would put A back without approval. The reducer refuses it as stale state.
        self.seed()
        self.assertEqual(self.configure(self.gates(), 'config-1')[0], 0)
        first = self.run_state()['hardening_config_hash']
        same = self.configure(self.gates(), 'config-same')
        self.assertEqual(same[0], 0, same[1])
        stored = store.read_state(self.root)['operations']['config-same']['payload']['request']
        self.assertEqual(stored['expected_config_hash'], first)
        loosened, subject = None, None
        loosened = {'unit': {'repo_id': 'r', 'command': [str(self.runner)]}}
        code, error = self.configure(loosened, 'config-2')
        subject = error['recovery'][0]['inputs']['--input']['subject']
        self.assertEqual(self.approve(subject)[0], 0)
        self.assertEqual(self.configure(loosened, 'config-3')[0], 0)
        state = store.read_state(self.root)
        with self.assertRaises(store.WorkflowError) as raised:
            store._apply_event(state, {'operation_id': 'late', 'kind': 'domain.harden.configure',
                                       'payload': {'request': {**stored}}})
        self.assertEqual(raised.exception.code, 'STALE_STATE')
        from workflow_lib.recovery import attach
        steps = attach('STALE_STATE', raised.exception.details, {'root': str(self.root), 'run_id': 'run',
                                                                  'argv': ['harden', 'configure', '--root', str(self.root)]})['recovery']
        self.assertEqual(steps[-1]['argv'][:2], ['harden', 'configure'])

    def test_two_first_configures_race(self):
        # Round 3 S2: both were checked against "no configuration yet"; the one that commits second is stale and, run
        # again, needs the gate-change approval because its configuration differs.
        self.seed()
        self.assertEqual(self.configure(self.gates(), 'config-a')[0], 0)
        stored = store.read_state(self.root)['operations']['config-a']['payload']['request']
        self.assertIn('expected_config_hash', stored)
        self.assertIsNone(stored['expected_config_hash'])
        other = {**stored, 'gates': {'unit': {**stored['gates']['unit'], 'timeout_seconds': 30}}}
        state = store.read_state(self.root)
        with self.assertRaises(store.WorkflowError) as raised:
            store._apply_event(state, {'operation_id': 'config-b', 'kind': 'domain.harden.configure',
                                       'payload': {'request': other}})
        self.assertEqual(raised.exception.code, 'STALE_STATE')
        code, error = self.configure({'unit': {**self.gates()['unit'], 'timeout_seconds': 30}}, 'config-b-again')
        self.assertEqual(error.get('error'), 'HUMAN_APPROVAL_REQUIRED', error)

if __name__ == '__main__':
    unittest.main()
