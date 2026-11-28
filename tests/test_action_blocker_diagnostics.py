"""CODE-9: real CLI and hook denials expose actionable policy evidence."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/workflow/scripts'))
sys.path.insert(0, str(ROOT / 'tests'))
from test_hosts import host_state, attachment
from workflow_lib.store import transact
from workflow_lib.review_policy import new_review_policy
from workflow_lib.hosts import apply_host_event
from workflow_lib.host_locators import write_locator, write_task_index
from workflow_lib.clarifications import record_question
from workflow_lib.host_hook import evaluate


class HardeningTests(unittest.TestCase):
    def fixture(self, temporary):
        project = Path(temporary) / 'project'
        project.mkdir()
        subprocess.run(['git', 'init', '-q', str(project)], check=True)
        control = Path(temporary) / 'control'
        state = host_state(str(project))
        run = state['runs']['run']
        run['enforcement'] = {'protocol': 'devflow.python-enforcement/v1', 'policy_version': 1}
        run['review_policy'] = new_review_policy()
        run['state_version'] = 0
        return project, control, state

    def command(self, *args):
        result = subprocess.run([sys.executable, '-B', str(ROOT / 'skills/workflow/scripts/run.py'), *args],
                                capture_output=True, text=True, encoding='utf-8', check=False)
        self.assertTrue(result.stdout.strip(), result.stderr)
        return result, json.loads(result.stdout)

    def assert_diagnostic(self, decision, blocker):
        self.assertIn(blocker, decision.get('blocker_ids', []))
        self.assertTrue(decision.get('recovery'))
        reason = 'REQUIRED_EVIDENCE_MISSING'
        expected = reason + ': ' + ', '.join(decision['blocker_ids'])
        self.assertTrue(decision.get('message', '').startswith(expected), decision)
        self.assertIn('\n', decision['message'])
        from workflow_lib.recovery import render
        self.assertIn(render([decision['recovery'][0]]), decision['message'])

    def test_run_next_names_missing_contract(self):
        with tempfile.TemporaryDirectory() as temporary:
            project, control, state = self.fixture(temporary)
            state['runs']['run']['active_attempt'] = None
            state['runs']['run']['items']['W1']['attempts'] = []
            transact(control, 0, 'fixture', {'kind': 'fixture', 'payload': state})
            result, decision = self.command('run', 'next', '--root', str(control), '--run-id', 'run',
                                            '--item', 'W1', '--operation-id', 'missing-contract')
            self.assertEqual(result.returncode, 2)
            self.assertEqual(decision['error'], 'ACTION_BLOCKED')
            self.assert_diagnostic(decision, 'contract:IMPLEMENTATION_CONTRACT_MISSING_OR_STALE')

    def pending_completion(self, temporary):
        project, control, state = self.fixture(temporary)
        run = state['runs']['run']
        run['source_identity'] = 'fixture-source'
        state['runs']['run'] = record_question(run, {'id': 'business-decision', 'text': 'Which behavior is authorized?',
            'scope': ['W1'], 'source_identity': 'fixture-source', 'spec_hash': run['plan']['spec_hash']})
        apply_host_event(state, 'attach', attachment(str(project), host='claude'))
        apply_host_event(state, 'task-bind', {'binding_id': 'b1', 'revision': 1, 'task_id': 'task-1',
                                              'scope': 'item', 'item_id': 'W1', 'token': 't'})
        transact(control, 0, 'fixture', {'kind': 'fixture', 'payload': state})
        write_locator(project, 'claude', 's1', control, 'b1')
        write_task_index(project, 'claude', 's1', control, ['task-1'])
        return project, control

    def test_host_check_lifts_policy_recovery(self):
        with tempfile.TemporaryDirectory() as temporary:
            project, control = self.pending_completion(temporary)
            result, decision = self.command('host', 'check', '--root', str(control), '--binding-id', 'b1', '--task-id', 'task-1')
            self.assertEqual(decision['reason_code'], 'ACTION_BLOCKED')
            self.assertEqual(decision['status'], 'block')
            self.assert_diagnostic(decision, 'business-decision')

    def test_task_completed_lifts_policy_recovery(self):
        with tempfile.TemporaryDirectory() as temporary:
            project, control = self.pending_completion(temporary)
            decision = evaluate(str(project), 's1', 'TaskCompleted', 'task-1')
            self.assertEqual(decision['status'], 'block')
            self.assert_diagnostic(decision, 'business-decision')


if __name__ == '__main__':
    class RecordedResult(unittest.TextTestResult):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self.records = []
        def addSuccess(self, test):
            super().addSuccess(test)
            self.records.append({'id': test.id().replace('__main__.', 'test_action_blocker_diagnostics.'), 'outcome': 'passed'})
        def addFailure(self, test, err):
            super().addFailure(test, err)
            self.records.append({'id': test.id().replace('__main__.', 'test_action_blocker_diagnostics.'), 'outcome': 'failed', 'failure_phase': 'test-assertion'})
        def addError(self, test, err):
            super().addError(test, err)
            self.records.append({'id': test.id().replace('__main__.', 'test_action_blocker_diagnostics.'), 'outcome': 'error'})
    suite = unittest.defaultTestLoader.loadTestsFromName('test_run_next_names_missing_contract', HardeningTests)
    result = unittest.TextTestRunner(stream=sys.stderr, resultclass=RecordedResult).run(suite)
    print(json.dumps({'schema': 'devflow-test-report-v2', 'tests': result.records}))
    sys.exit(0 if result.wasSuccessful() else 1)
