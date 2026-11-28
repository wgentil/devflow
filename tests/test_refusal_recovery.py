"""AUT-9: every refusal carries blocker IDs and the exact next step."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/workflow/scripts'))
sys.path.insert(0, str(ROOT / 'tests'))
from test_hosts import host_state, attachment
from workflow_lib import recovery
from workflow_lib.recovery import RECOVERY, GENERIC_TEXT, attach, recovery_for, render
from workflow_lib.limits import LIMITS
from workflow_lib.store import transact
from workflow_lib.review_policy import new_review_policy
from workflow_lib.hosts import apply_host_event
from workflow_lib.host_locators import write_locator, write_task_index
from workflow_lib.clarifications import record_question
from workflow_lib.host_hook import evaluate
import run as devflow_run

HOOK = ROOT / 'adapters/claude-code/hook.py'
CTX = {'root': '/control', 'run_id': 'run', 'item_id': 'W1', 'binding_id': 'b1', 'revision': 1,
       'project_dir': '/project', 'argv': ['run', 'brief', '--root', '/control', '--run-id', 'run']}
SAMPLES = {
    'SPEC_NOT_APPROVED': {}, 'SPEC_APPROVAL_STALE': {}, 'PLAN_STALE': {},
    'CONTEXT_BUDGET_EXCEEDED': {'required_bytes': 70000, 'max_bytes': 65536, 'limit': 'context.brief_max_bytes',
                                'source': 'default'},
    'BINDING_DETACHED': {}, 'HOOK_OUTPUT_OVERFLOW': {'limit': 'hook.wire_max_bytes', 'measured': 9000, 'source': 'hard-bound'},
    'HOOK_INPUT_OVER_LIMIT': {'limit': 'claude_adapter.io_max_bytes', 'measured': 70000, 'source': 'default'},
    'HOOK_OUTPUT_OVER_LIMIT': {'limit': 'claude_adapter.io_max_bytes', 'measured': 70000, 'source': 'default'},
    'TEST_INTEGRITY_BLOCKED': {}, 'PROTECTED_CHANGE_BLOCKED': {}, 'GATE_RUNNER_CHANGED': {},
    'REVIEW_AUTHORIZATION_BLOCKED': {}, 'WORKER_BACKEND_CHANGED': {},
    'HUMAN_APPROVAL_REQUIRED': {'approval_kind': 'limit-override', 'subject_hash': 'a' * 64},
    'HUMAN_APPROVAL_INVALID': {'approval_kind': 'amend-item', 'subject_hash': 'b' * 64, 'reason': 'ACTOR_MISSING'},
    'SETTINGS_INVALID': {'path': 'docs/devflow-settings.json', 'field': 'limits.context.brief_max_bytes'},
    'SETTINGS_UNAVAILABLE': {'reason': 'repository location is missing'},
    'LIMIT_ABOVE_HARD_BOUND': {'limit': 'context.brief_max_bytes', 'value': 2000000, 'hard_max': 1048576},
    'LIMIT_ABOVE_EFFECTIVE': {'limit': 'context.brief_max_bytes', 'measured': 70000, 'effective': 65536,
                              'source': 'default', 'recovery': 'run set-limit --limit context.brief_max_bytes --value 70000'},
    'NATIVE_PROMPT_OVER_LIMIT': {'limit': 'native.invoke_prompt_max_bytes', 'measured': 70000, 'source': 'default'},
    'REVIEW_RECORD_LIMIT': {'limit': 'review.record_max_bytes', 'measured': 300000, 'source': 'default'},
    'SPEC_PAIR_OVER_LIMIT': {'limit': 'repository.read_max_bytes', 'measured': 2000000, 'source': 'default'},
    'CONTEXT_SOURCE_OVER_LIMIT': {'limit': 'repository.read_max_bytes', 'measured': 2000000, 'source': 'default'},
    'INVALID_GOVERNING_DOCS': {'limit': 'repository.read_max_bytes', 'measured': 2000000, 'source': 'default'},
    'NATIVE_CONTEXT_OVERFLOW': {'limit': 'review.reviewer_prompt_max_bytes', 'measured': 300000, 'source': 'default'},
}


class RecoveryBase(unittest.TestCase):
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

    def missing_contract(self, temporary):
        project, control, state = self.fixture(temporary)
        state['runs']['run']['active_attempt'] = None
        state['runs']['run']['items']['W1']['attempts'] = []
        transact(control, 0, 'fixture', {'kind': 'fixture', 'payload': state})
        return project, control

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


class RefusalRecoveryTests(RecoveryBase):
    def test_run_next_missing_contract_names_review_contract_command(self):
        with tempfile.TemporaryDirectory() as temporary:
            project, control = self.missing_contract(temporary)
            result, decision = self.command('run', 'next', '--root', str(control), '--run-id', 'run',
                                            '--item', 'W1', '--operation-id', 'missing-contract')
            self.assertEqual(result.returncode, 2)
            self.assertEqual(decision['error'], 'ACTION_BLOCKED')
            self.assertIn('contract:IMPLEMENTATION_CONTRACT_MISSING_OR_STALE', decision['blocker_ids'])
            first = decision['recovery'][0]
            self.assertEqual(first['kind'], 'command')
            self.assertEqual(first['argv'][:2], ['review', 'contract'])
            self.assertEqual(first['argv'][first['argv'].index('--root') + 1], str(control))
            self.assertEqual(first['argv'][first['argv'].index('--run-id') + 1], 'run')
            self.assertEqual(first['inputs']['--input']['schema'], 'implementation-contract')
            self.assertEqual(first['inputs']['--input']['item_id'], 'W1')
            self.assertIn(render([first]), decision['message'])
            self.assertEqual(devflow_run.build_parser().parse_args(first['argv']).command, 'review')

    def test_generic_recovery_text_is_gone(self):
        for path in (ROOT / 'skills/workflow/scripts').rglob('*.py'):
            if path.name == 'recovery.py':
                continue
            self.assertNotIn(GENERIC_TEXT, path.read_text(encoding='utf-8'), path)
        self.assertEqual(GENERIC_TEXT, 'Supply current required evidence or resolve the reported policy/action error.')

    def test_cli_error_json_carries_blockers_and_recovery(self):
        with tempfile.TemporaryDirectory() as temporary:
            project, control = self.missing_contract(temporary)
            result, error = self.command('run', 'set-limit', '--root', str(control), '--run-id', 'run',
                                         '--limit', 'context.brief_max_bytes', '--value', '2000000',
                                         '--operation-id', 'too-big')
            self.assertEqual(result.returncode, 2)
            self.assertEqual(error['error'], 'LIMIT_ABOVE_HARD_BOUND')
            for key in ('message', 'limit', 'value', 'hard_max'):
                self.assertIn(key, error)
            self.assertEqual(error['blocker_ids'], ['limit:context.brief_max_bytes'])
            self.assertTrue(error['recovery'])
            self.assertNotIn('settings-change', [e['kind'] for e in error['recovery']])
            for entry in error['recovery']:
                self.assert_entry_parses(entry)
            result, error = self.command('run', 'set-limit', '--root', str(control), '--run-id', 'run',
                                         '--limit', 'context.brief_max_bytes', '--value', '70000',
                                         '--operation-id', 'needs-approval')
            self.assertEqual(error['error'], 'HUMAN_APPROVAL_REQUIRED')
            self.assertEqual(error['recovery'][0]['kind'], 'human-decision')
            self.assertEqual(error['recovery'][0]['decision'], 'limit-override-approval')
            self.assertEqual(error['recovery'][0]['argv'][:2], ['run', 'approve'])

    def test_host_block_decision_carries_recovery(self):
        with tempfile.TemporaryDirectory() as temporary:
            project, control = self.pending_completion(temporary)
            decision = evaluate(str(project), 's1', 'TaskCompleted', 'task-1')
            self.assertEqual(decision['status'], 'block')
            self.assertIn('business-decision', decision['blocker_ids'])
            self.assertEqual(decision['recovery'][0]['argv'][:2], ['enforcement', 'answer'])
            self.assert_entry_parses(decision['recovery'][0])
            write_task_index(project, 'claude', 's1', Path(temporary) / 'gone', ['task-1'])
            (project / '.devflow').exists()
            gone = evaluate(str(project), 's2', 'TaskCompleted', 'task-1')
            if gone['status'] == 'block':
                self.assertTrue(gone['blocker_ids'])
                self.assertTrue(gone['recovery'])
                for entry in gone['recovery']:
                    self.assert_entry_parses(entry)

    def test_every_hook_block_return_is_decorated(self):
        from workflow_lib import host_hook
        blocked = host_hook._with_recovery({'status': 'block', 'reason_code': 'CONTROL_ROOT_UNAVAILABLE'},
                                           {'root': '/control', 'project_dir': '/project'})
        self.assertTrue(blocked['blocker_ids'])
        self.assertTrue(blocked['recovery'])
        for entry in blocked['recovery']:
            self.assert_entry_parses(entry)
        self.assertEqual(host_hook._with_recovery({'status': 'allow'}, {}), {'status': 'allow'})

    def test_adapter_prints_recovery_for_block_and_advisory(self):
        with tempfile.TemporaryDirectory() as temporary:
            project, control = self.pending_completion(temporary)
            payload = {'hook_event_name': 'TaskCompleted', 'session_id': 's1', 'cwd': str(project), 'task_id': 'task-1'}
            result = subprocess.run([sys.executable, '-B', str(HOOK)], input=json.dumps(payload), text=True,
                                    encoding='utf-8', capture_output=True, timeout=30)
            self.assertEqual(result.returncode, 2, result.stderr)
            decision = evaluate(str(project), 's1', 'TaskCompleted', 'task-1')
            self.assertTrue(decision['recovery'])
            self.assertIn(render(decision['recovery']), result.stderr)
        sys.path.insert(0, str(HOOK.parent))
        spec = __import__('importlib.util').util.spec_from_file_location('claude_hook_adapter', HOOK)
        module = __import__('importlib.util').util.module_from_spec(spec)
        spec.loader.exec_module(module)
        for reason in ('HOOK_INTERNAL_ERROR', 'CONTEXT_BUDGET_EXCEEDED'):
            entries = module.recovery_text({'status': 'block', 'reason_code': reason, 'limit': 'context.brief_max_bytes',
                                            'required_bytes': 70000, 'source': 'default'},
                                           {'cwd': '/project', 'session_id': 's1'})
            self.assertTrue(entries, reason)

    def test_context_budget_recovery_is_a_settings_change(self):
        entry = recovery_for('CONTEXT_BUDGET_EXCEEDED', SAMPLES['CONTEXT_BUDGET_EXCEEDED'], CTX)[0]
        self.assertEqual(entry['kind'], 'settings-change')
        self.assertEqual(entry['file'], 'docs/devflow-settings.json')
        self.assertEqual(entry['key'], 'limits.context.brief_max_bytes')
        self.assertEqual(entry['value'], 70000)
        self.assertEqual(entry['then'], CTX['argv'])
        self.assert_entry_parses(entry)

    def assert_entry_parses(self, entry):
        parser = devflow_run.build_parser()
        argvs = [entry['argv']] if 'argv' in entry else []
        if entry['kind'] == 'settings-change':
            argvs.append(entry['then'])
            self.assertIn(entry['key'].split('.')[0], ('limits', 'review', 'schema_version'))
        self.assertTrue(argvs, entry)
        for argv in argvs:
            self.assertTrue(argv and all(isinstance(a, str) for a in argv), entry)
            try:
                parser.parse_args(argv)
            except SystemExit:
                self.fail('argv does not parse: ' + repr(argv))

    def test_every_builder_emits_parsing_entries(self):
        self.assertEqual(set(SAMPLES) - set(RECOVERY), set())
        for code, details in SAMPLES.items():
            entries = recovery_for(code, details, CTX)
            self.assertTrue(entries, code)
            for entry in entries:
                self.assertIn(entry['kind'], {'command', 'human-decision', 'settings-change'}, code)
                self.assert_entry_parses(entry)
                if entry['kind'] == 'command':
                    self.assertEqual(entry['cli'], 'devflow')
                    self.assertIsInstance(entry['inputs'], dict)
                self.assertTrue(render([entry]))
            attached = attach(code, details, CTX)
            self.assertTrue(attached['blocker_ids'], code)
            self.assertTrue(all(isinstance(b, str) and b for b in attached['blocker_ids']))
            self.assertEqual(attached['recovery'], entries)
            for key in details:
                if key != 'recovery':
                    self.assertEqual(attached[key], details[key])

    def test_limit_recovery_shapes(self):
        above = recovery_for('LIMIT_ABOVE_EFFECTIVE', SAMPLES['LIMIT_ABOVE_EFFECTIVE'], CTX)
        self.assertEqual([e['kind'] for e in above], ['human-decision', 'command'])
        self.assertEqual(above[0]['decision'], 'limit-override-approval')
        self.assertEqual(above[1]['argv'][:2], ['run', 'set-limit'])
        self.assertEqual(above[1]['argv'][above[1]['argv'].index('--value') + 1], '70000')
        record = recovery_for('REVIEW_RECORD_LIMIT', SAMPLES['REVIEW_RECORD_LIMIT'], CTX)
        self.assertEqual(record[-1]['argv'][:2], ['run', 'set-limit'])
        self.assertEqual(record[-1]['argv'][record[-1]['argv'].index('--limit') + 1], 'review.record_max_bytes')
        for code in ('NATIVE_PROMPT_OVER_LIMIT', 'SPEC_PAIR_OVER_LIMIT', 'CONTEXT_SOURCE_OVER_LIMIT',
                     'INVALID_GOVERNING_DOCS', 'NATIVE_CONTEXT_OVERFLOW', 'HOOK_INPUT_OVER_LIMIT'):
            entry = recovery_for(code, SAMPLES[code], CTX)[0]
            self.assertEqual(entry['kind'], 'settings-change', code)
            self.assertEqual(entry['key'], 'limits.' + SAMPLES[code]['limit'])
            self.assertEqual(entry['value'], SAMPLES[code]['measured'])
        for code in ('HOOK_OUTPUT_OVERFLOW', 'LIMIT_ABOVE_HARD_BOUND'):
            entries = recovery_for(code, SAMPLES[code], CTX)
            self.assertNotIn('settings-change', [e['kind'] for e in entries], code)
        hard = recovery_for('SPEC_PAIR_OVER_LIMIT', {**SAMPLES['SPEC_PAIR_OVER_LIMIT'], 'source': 'hard-bound'}, CTX)
        self.assertNotIn('settings-change', [e['kind'] for e in hard])
        above_hard = recovery_for('CONTEXT_BUDGET_EXCEEDED',
                                  {**SAMPLES['CONTEXT_BUDGET_EXCEEDED'], 'required_bytes': 5000000}, CTX)
        self.assertNotIn('settings-change', [e['kind'] for e in above_hard])
        for value in (LIMITS['context.brief_max_bytes'].hard_max,):
            self.assertEqual(recovery_for('CONTEXT_BUDGET_EXCEEDED', {**SAMPLES['CONTEXT_BUDGET_EXCEEDED'],
                             'required_bytes': value}, CTX)[0]['kind'], 'settings-change')

    def test_human_approval_invalid_names_the_reason(self):
        entry = recovery_for('HUMAN_APPROVAL_INVALID', SAMPLES['HUMAN_APPROVAL_INVALID'], CTX)[0]
        self.assertEqual(entry['decision'], 'amend-item-approval')
        self.assertIn('actor_id', entry['supply'])
        other = recovery_for('HUMAN_APPROVAL_INVALID', {**SAMPLES['HUMAN_APPROVAL_INVALID'], 'reason': 'ACTOR_IS_REVIEWER'}, CTX)[0]
        self.assertNotEqual(entry['supply'], other['supply'])

    def test_legacy_recovery_string_is_kept_as_a_hint(self):
        attached = attach('LIMIT_ABOVE_EFFECTIVE', SAMPLES['LIMIT_ABOVE_EFFECTIVE'], CTX)
        self.assertIsInstance(attached['recovery'], list)
        self.assertEqual(attached['recovery_hint'], 'run set-limit --limit context.brief_max_bytes --value 70000')

    def test_attach_is_pure_data_and_never_raises(self):
        self.assertEqual(attach('NO_SUCH_CODE', {'a': 1}, CTX), {'a': 1})
        for details in ({}, {'limit': 7, 'measured': 'x'}, {'limit': 'nope', 'measured': None}, {'reason': []}):
            for code in RECOVERY:
                attached = attach(code, details, {})
                self.assertIsInstance(attached, dict, code)
        source = Path(recovery.__file__).read_text(encoding='utf-8')
        for forbidden in ('subprocess', 'settings_for', 'load_project_settings', 'project_settings_at', 'read_state'):
            self.assertNotIn(forbidden, source)


if __name__ == '__main__':
    unittest.main()
