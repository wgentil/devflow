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
    'REUSE_RUN_CONFIG_UNAVAILABLE': {'run_id': 'run'},
    'ACTOR_REQUIRED': {'run_id': 'run'},
    'REVIEW_AUTHORIZATION_BLOCKED': {}, 'WORKER_BACKEND_CHANGED': {}, 'BACKEND_PIN_SUPERSEDED': {},
    'HUMAN_APPROVAL_REQUIRED': {'approval_kind': 'limit-override', 'subject_hash': 'a' * 64},
    'HUMAN_APPROVAL_INVALID': {'approval_kind': 'amend-item', 'subject_hash': 'b' * 64, 'reason': 'ACTOR_MISSING'},
    'TEST_EXTENSION_BLOCKED': {'reason': 'ACTOR_MISSING'},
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


def assert_entry_parses(testcase, entry):
    """``entry``'s argv (and ``then``) are accepted by run.py's parser. Shared by every recovery test."""
    parser = devflow_run.build_parser()
    argvs = [entry['argv']] if 'argv' in entry else []
    if isinstance(entry.get('then'), list):
        argvs.append(entry['then'])
    if entry['kind'] == 'settings-change':
        testcase.assertIn(entry['key'].split('.')[0], ('limits', 'review', 'schema_version'))
    testcase.assertTrue(argvs, entry)
    for argv in argvs:
        testcase.assertTrue(argv and all(isinstance(a, str) for a in argv), entry)
        try:
            parser.parse_args(argv)
        except SystemExit:
            testcase.fail('argv does not parse: ' + repr(argv))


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
            write_task_index(project, 'claude', 's3', Path(temporary) / 'gone', ['task-1'])
            (project / '.devflow').mkdir(exist_ok=True)
            gone = evaluate(str(project), 's3', 'TaskCompleted', 'task-1')
            self.assertEqual(gone['status'], 'block', gone)
            self.assertEqual(gone['reason_code'], 'CONTROL_ROOT_UNAVAILABLE')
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
        # An advisory prompt reason exits 0 but still prints its blockers and next step.
        with tempfile.TemporaryDirectory() as temporary:
            stub = Path(temporary) / 'stub.py'
            stub.write_text("import json,sys\nprint(json.dumps({'status':'block','reason_code':'HOOK_INTERNAL_ERROR','message':'helper fault'}))\n", encoding='utf-8')
            source = HOOK.read_text(encoding='utf-8')
            copy = Path(temporary) / 'hook_copy.py'
            copy.write_text(source.replace("ROOT=Path(__file__).resolve().parents[2]", f"ROOT=Path({str(ROOT)!r})")
                            .replace("str(ROOT/'skills/workflow/scripts/run.py')", repr(str(stub))), encoding='utf-8')
            payload = {'hook_event_name': 'UserPromptSubmit', 'session_id': 's1', 'cwd': temporary}
            result = subprocess.run([sys.executable, '-B', str(copy)], input=json.dumps(payload), text=True,
                                    encoding='utf-8', capture_output=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn('HOOK_INTERNAL_ERROR', result.stderr)
            self.assertIn('Blockers: hook:HOOK_INTERNAL_ERROR', result.stderr)
            self.assertIn('Run: devflow host check', result.stderr)

    def test_context_budget_recovery_is_a_settings_change(self):
        # Task 27h (W7-F3, M4-F1): with a run the person's run-scoped approval comes first; the setting is the last entry.
        entries = recovery_for('CONTEXT_BUDGET_EXCEEDED', SAMPLES['CONTEXT_BUDGET_EXCEEDED'], CTX)
        self.assertEqual((entries[0]['kind'], entries[0]['decision']), ('human-decision', 'limit-override-approval'))
        entry = entries[-1]
        self.assertEqual(entry['kind'], 'settings-change')
        self.assertEqual(entry['file'], 'docs/devflow-settings.json')
        self.assertEqual(entry['key'], 'limits.context.brief_max_bytes')
        self.assertEqual(entry['value'], 70000)
        self.assertEqual(entry['then'], CTX['argv'])
        self.assert_entry_parses(entry)

    def assert_entry_parses(self, entry):
        assert_entry_parses(self, entry)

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

    def test_worker_backend_recovery_offers_repin_only_for_a_same_path_update(self):
        path = '/opt/host/bin/codex'
        update = {'host': 'codex', 'path': path, 'same_path': True, 'version_same': False, 'repinnable': True,
                  'previous': {'path': path, 'sha256': 'a' * 64, 'version': '1.0.0'}, 'current': {'path': path, 'sha256': 'b' * 64}}
        entries = recovery_for('WORKER_BACKEND_CHANGED', update, CTX)
        self.assertEqual([e['argv'][:2] for e in entries], [['host', 'backend-repin']])
        for entry in entries:
            self.assert_entry_parses(entry)
        self.assertIn(path, entries[0]['note'])
        self.assertIn('1.0.0', entries[0]['note'])
        for swapped in ({**update, 'version_same': True, 'repinnable': False},
                        {**update, 'same_path': False, 'repinnable': False}, {}):
            entries = recovery_for('WORKER_BACKEND_CHANGED', swapped, CTX)
            self.assertEqual([e['argv'][:2] for e in entries], [['run', 'start']], swapped)
            for entry in entries:
                self.assert_entry_parses(entry)

    def test_worker_backend_recovery_inside_an_attempt_is_abandon_then_retry(self):
        details = {'host': 'codex', 'path': '/opt/host/bin/codex', 'same_path': True, 'version_same': False, 'repinnable': True,
                   'previous': {'version': '1.0.0', 'sha256': 'a' * 64}, 'current': {'sha256': 'b' * 64},
                   'attempt': {'attempt_id': 'tok', 'item_id': 'W1', 'run_id': 'run'}}
        entries = recovery_for('WORKER_BACKEND_CHANGED', details, CTX)
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]['argv'][:2], ['run', 'abandon'])
        self.assertEqual(entries[0]['then'][:2], ['run', 'retry'])
        self.assertNotIn('backend-repin', entries[0]['argv'] + entries[0]['then'])
        self.assert_entry_parses(entries[0])
        # A refusal that is not re-pinnable never gets it, active attempt or not.
        entries = recovery_for('WORKER_BACKEND_CHANGED', {**details, 'repinnable': False}, CTX)
        self.assertEqual(entries[0]['argv'][:2], ['run', 'start'])

    def test_limit_recovery_shapes(self):
        above = recovery_for('LIMIT_ABOVE_EFFECTIVE', SAMPLES['LIMIT_ABOVE_EFFECTIVE'], CTX)
        self.assertEqual([e['kind'] for e in above], ['human-decision', 'command'])
        self.assertEqual(above[0]['decision'], 'limit-override-approval')
        self.assertEqual(above[1]['argv'][:2], ['run', 'set-limit'])
        self.assertEqual(above[1]['argv'][above[1]['argv'].index('--value') + 1], '70000')
        record = recovery_for('REVIEW_RECORD_LIMIT', SAMPLES['REVIEW_RECORD_LIMIT'], CTX)
        self.assertEqual(record[-1]['argv'][:2], ['run', 'set-limit'])
        self.assertEqual(record[-1]['argv'][record[-1]['argv'].index('--limit') + 1], 'review.record_max_bytes')
        # Task 27f G4 (ruling AX5): with a run, the prompt limit offers the run-scoped approval first, the setting after.
        prompt = recovery_for('NATIVE_PROMPT_OVER_LIMIT', SAMPLES['NATIVE_PROMPT_OVER_LIMIT'], CTX)
        self.assertEqual([e['kind'] for e in prompt], ['human-decision', 'command', 'settings-change'])
        self.assertEqual(prompt[-1]['key'], 'limits.' + SAMPLES['NATIVE_PROMPT_OVER_LIMIT']['limit'])
        self.assertEqual(recovery_for('NATIVE_PROMPT_OVER_LIMIT', SAMPLES['NATIVE_PROMPT_OVER_LIMIT'],
                                      {**CTX, 'run_id': None})[0]['kind'], 'settings-change')
        # Task 27h (W7-F3): NATIVE_CONTEXT_OVERFLOW, like the prompt limit, offers the run-scoped approval first.
        overflow = recovery_for('NATIVE_CONTEXT_OVERFLOW', SAMPLES['NATIVE_CONTEXT_OVERFLOW'], CTX)
        self.assertEqual([e['kind'] for e in overflow], ['human-decision', 'command', 'settings-change'])
        self.assertEqual(overflow[-1]['key'], 'limits.' + SAMPLES['NATIVE_CONTEXT_OVERFLOW']['limit'])
        for code in ('SPEC_PAIR_OVER_LIMIT', 'CONTEXT_SOURCE_OVER_LIMIT',
                     'INVALID_GOVERNING_DOCS', 'HOOK_INPUT_OVER_LIMIT'):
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
                             'required_bytes': value}, CTX)[-1]['kind'], 'settings-change')  # task 27h: approval first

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

    def test_operation_ids_are_distinct_within_one_denial(self):
        from workflow_lib.action_policy import evaluate_action
        for blockers in (['q1', 'q2'], ['contract:A', 'contract:B'], ['effect:e1', 'effect:e2'],
                         ['effect:tool:t1', 'effect:tool:t2'], ['contract:FIX_RATIONALE_REQUIRED', 'contract:X']):
            decision = evaluate_action('dispatch', {'item_id': 'W1'}, {'policy_version': 1, 'state_version': 3,
                                       'required_evidence': blockers, 'evidence': {}}, run_id='run')
            argvs = [e['argv'] for e in decision['recovery']]
            ops = [a[a.index('--operation-id') + 1] for a in argvs]
            self.assertEqual(len(set(map(tuple, argvs))), len(blockers), blockers)
            self.assertEqual(len(set(ops)), len(blockers), ops)
            for entry in decision['recovery']:
                self.assert_entry_parses(entry)
        odd = recovery.action_recovery(['a b/c', 'a-b-c'], [], {'run_id': 'run'})
        self.assertEqual(len({e['argv'][-1] for e in odd}), 2)
        self.assertTrue(all(' ' not in e['argv'][-1] and '/' not in e['argv'][-1] for e in odd))

    def test_missing_context_makes_the_whole_operation_id_a_placeholder(self):
        entries = recovery.action_recovery(['q1'], [], {})
        self.assertEqual(entries[0]['argv'][entries[0]['argv'].index('--operation-id') + 1], '<operation-id>')
        for entry in recovery_for('SETTINGS_UNAVAILABLE', {}, {}) + recovery_for('GATE_RUNNER_CHANGED', {}, {}):
            op = entry['argv'][entry['argv'].index('--operation-id') + 1]
            self.assertNotIn('<run-id>', op.replace('<operation-id>', ''))

    def test_iac_plan_stale_reruns_the_iac_plan_verification(self):
        iac = recovery_for('PLAN_STALE', {'plan_kind': 'iac'}, CTX)[0]
        self.assertEqual(iac['argv'][:2], ['build', 'verify-iac-plan'])
        self.assert_entry_parses(iac)
        work = recovery_for('PLAN_STALE', {}, CTX)[0]
        self.assertEqual(work['argv'][:2], ['plan', 'validate'])
        import inspect
        from commands import build
        self.assertEqual(inspect.getsource(build).count('"plan_kind": "iac"'), 2)

    def test_test_integrity_kinds_have_their_own_next_step(self):
        red = recovery_for('TEST_INTEGRITY_BLOCKED', {}, CTX)
        self.assertEqual(red[0]['argv'][:2], ['build', 'verify'])
        locked = recovery_for('TEST_INTEGRITY_BLOCKED', {'integrity': 'locked-inputs'}, CTX)
        self.assertEqual([e['argv'][:3] for e in locked], [['build', 'test-change', 'list'], ['build', 'test-change', 'propose'],
                                                           ['build', 'test-change', 'approve'], ['build', 'test-change', 'apply']])
        self.assertEqual([e['kind'] for e in locked], ['command', 'command', 'human-decision', 'command'])
        self.assertEqual(locked[2]['decision'], 'protected-change-approval')
        self.assertEqual(locked[1]['then'], locked[2]['argv'])
        self.assertEqual(locked[2]['then'], locked[3]['argv'])
        self.assertIn('Restore', locked[0]['note'])
        for entry in locked:
            self.assert_entry_parses(entry)
        sites = {'store.py': 0, 'test_integrity.py': 2}
        for name, count in sites.items():
            source = (ROOT / 'skills/workflow/scripts/workflow_lib' / name).read_text(encoding='utf-8')
            self.assertEqual(source.count("{'integrity': 'locked-inputs'}"), count, name)

    def test_proof_binding_refusal_recaptures_red_and_green(self):
        binding = recovery_for('TEST_INTEGRITY_BLOCKED', {'field': 'target_outcomes', 'item_id': 'W1'}, CTX)
        self.assertEqual([e['argv'][:2] for e in binding], [['build', 'verify']] * 2)
        self.assertIn('red', binding[0]['argv'])
        self.assertIn('green', binding[1]['argv'])
        self.assertIn('--red-proof-id', binding[1]['argv'])
        self.assertIn('--red-run-id', binding[1]['argv'])
        for entry in binding:
            self.assert_entry_parses(entry)

    def test_human_decisions_name_the_command_to_run_after(self):
        required = recovery_for('HUMAN_APPROVAL_REQUIRED', SAMPLES['HUMAN_APPROVAL_REQUIRED'],
                                {**CTX, 'argv': ['run', 'set-limit', '--root', '/control', '--run-id', 'run', '--limit',
                                                 'context.brief_max_bytes', '--value', '70000']})
        self.assertEqual(required[0]['then'][:2], ['run', 'set-limit'])
        above = recovery_for('LIMIT_ABOVE_EFFECTIVE', SAMPLES['LIMIT_ABOVE_EFFECTIVE'], CTX)
        self.assertEqual(above[0]['then'], above[1]['argv'])
        self.assertEqual(above[1]['then'], CTX['argv'])
        for entry in required + above:
            self.assert_entry_parses(entry)

    def test_large_denials_are_capped_and_say_more_exist(self):
        from workflow_lib.action_policy import evaluate_action
        ids = ['q%03d' % i for i in range(100)]
        decision = evaluate_action('dispatch', {'item_id': 'W1'}, {'policy_version': 1, 'state_version': 3,
                                   'required_evidence': ids, 'evidence': {}}, run_id='run')
        self.assertLessEqual(len(decision['recovery']), recovery.MAX_ENTRIES)
        last = decision['recovery'][-1]
        self.assertEqual(last['argv'][:2], ['run', 'inspect'])
        self.assertIn('more blockers', last['note'])
        self.assertEqual(len(decision['blocker_ids']), 100)
        self.assert_entry_parses(last)

    def test_recovery_does_not_change_what_a_replay_compares(self):
        from workflow_lib.action_policy import evaluate_action
        from workflow_lib.document_units import digest
        scope, context = {'item_id': 'W1'}, {'policy_version': 1, 'state_version': 3,
                                             'required_evidence': ['q1'], 'evidence': {}}
        decision = evaluate_action('dispatch', scope, context, run_id='run')
        self.assertEqual(decision['context_hash'], digest({'action': 'dispatch', 'scope': scope, 'context': context}))
        self.assertEqual((decision['status'], decision['reason_codes'], decision['blocker_ids']),
                         ('block', ['REQUIRED_EVIDENCE_MISSING'], ['q1']))
        # Gate status and repair decisions are computed live and never journaled with the decision, so no replay compares them.
        for name in ('gates.py', 'repair.py'):
            source = (ROOT / 'skills/workflow/scripts/workflow_lib' / name).read_text(encoding='utf-8')
            self.assertNotIn("'action_decision'] ==", source)


class InputFileRefusalTests(RecoveryBase):
    """AUT-9: a JSON-file argument that cannot be read names the option, the value and what it expects (task 27a, D1)."""

    def refusal(self, *args):
        result, error = self.command(*args)
        self.assertEqual(result.returncode, 2, error)
        self.assertEqual(error['error'], 'INVALID_INPUT', error)
        return error

    def assert_names_option(self, error, option, value):
        self.assertIn(option, error['message'])
        self.assertIn(value, error['message'])
        self.assertEqual((error['option'], error['value']), (option, value))
        self.assertTrue(error['expects'])
        self.assertTrue(error['reason'])
        self.assertTrue(error['blocker_ids'])
        self.assertTrue(all(isinstance(b, str) and b for b in error['blocker_ids']))
        self.assertIn('input:' + option, error['blocker_ids'])
        self.assertTrue(error['recovery'])
        for entry in error['recovery']:
            assert_entry_parses(self, entry)
            self.assertTrue(render([entry]))
        self.assertEqual(error['recovery'][-1]['kind'], 'command')
        self.assertIn(option, error['recovery'][-1]['inputs'])

    def test_release_hash_for_loaded_release_names_the_version_command(self):
        with tempfile.TemporaryDirectory() as temporary:
            attach_file = Path(temporary) / 'a.json'
            attach_file.write_text('{}', encoding='utf-8')
            error = self.refusal('host', 'attach', '--root', str(Path(temporary) / 'control'), '--file', str(attach_file),
                                 '--loaded-release', 'abc123')
            self.assert_names_option(error, '--loaded-release', 'abc123')
            self.assertEqual(error['reason'], 'missing')
            self.assertIn('run.py version > release.json', ' '.join(e.get('note', '') for e in error['recovery']))
            self.assertEqual(error['recovery'][0]['argv'], ['version'])
            self.assertEqual(error['recovery'][-1]['argv'][error['recovery'][-1]['argv'].index('--loaded-release') + 1],
                             'release.json')

    def test_each_unreadable_state_gets_its_own_reason(self):
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            folder = base / 'folder'
            folder.mkdir()
            bad_utf8 = base / 'bad.json'
            bad_utf8.write_bytes(b'{"a":"\xff"}')
            malformed = base / 'malformed.json'
            malformed.write_text('{not json', encoding='utf-8')
            for path, reason in ((base / 'absent.json', 'missing'), (folder, 'not-a-file'),
                                 (bad_utf8, 'not-utf-8'), (malformed, 'not-json')):
                with self.subTest(reason=reason):
                    error = self.refusal('review', 'coverage', '--root', str(base / 'control'), '--run-id', 'run',
                                         '--input', str(path))
                    self.assert_names_option(error, '--input', str(path))
                    self.assertEqual(error['reason'], reason)

    def test_a_path_is_shown_as_given_with_no_escaping(self):
        """A backslash is a path separator on Windows: the message must hold the path the user can copy, never repr's doubled form."""
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            path = base / 'back\\slash.json'  # a literal backslash in the file name is legal on POSIX
            error = self.refusal('review', 'coverage', '--root', str(base / 'control'), '--run-id', 'run', '--input', str(path))
            self.assertIn(f"--input '{path}': ", error['message'])
            self.assertEqual(error['value'], str(path))

    def test_a_directory_refused_with_permission_denied_is_still_not_a_file(self):
        """Windows raises PermissionError(13) when a directory is opened as a file; it is still a directory, not an unreadable file."""
        from unittest import mock
        from workflow_lib import cli_input
        with tempfile.TemporaryDirectory() as temporary:
            with mock.patch.object(Path, 'read_text', side_effect=PermissionError(13, 'Permission denied', temporary)):
                with self.assertRaises(cli_input.CliInputError) as caught:
                    cli_input.cli_json_file(temporary)
            self.assertEqual(caught.exception.reason, 'not-a-file')
            file = Path(temporary) / 'locked.json'
            file.write_text('{}', encoding='utf-8')
            with mock.patch.object(Path, 'read_text', side_effect=PermissionError(13, 'Permission denied', str(file))):
                with self.assertRaises(cli_input.CliInputError) as caught:
                    cli_input.cli_json_file(file)
            self.assertEqual(caught.exception.reason, 'unreadable')

    def test_other_json_file_options_are_covered_by_the_same_boundary(self):
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            valid = base / 'valid.json'
            valid.write_text('{}', encoding='utf-8')
            gone = str(base / 'gone.json')
            for argv, option in ((['docs', '--catalog', str(valid), '--profiles', gone], '--profiles'),
                                 (['ingest', '--scope', '.', '--profile-json', gone, '--repo-json', str(valid)], '--profile-json'),
                                 (['host', 'task-bind', '--root', str(base / 'control'), '--file', gone], '--file'),
                                 (['issues', 'capture', '--root', str(base / 'control'), '--input', gone], '--input')):
                with self.subTest(option=option):
                    self.assert_names_option(self.refusal(*argv), option, gone)

    def test_the_option_is_the_destination_argparse_bound_not_the_first_matching_text(self):
        with tempfile.TemporaryDirectory() as temporary:
            attach_file = Path(temporary) / 'a.json'
            attach_file.write_text('{}', encoding='utf-8')
            root = str(Path(temporary) / 'abc123')  # the control root has the same text as the bad release value
            error = self.refusal('host', 'attach', '--root', root, '--file', str(attach_file), '--loaded-release', root)
            self.assert_names_option(error, '--loaded-release', root)
            self.assertEqual(error['recovery'][0]['argv'], ['version'])
            error = self.refusal('host', 'attach', '--root', root, '--file', str(attach_file), '--loaded-release=' + root)
            self.assertEqual(error['option'], '--loaded-release')

    def test_the_loaded_release_recovery_prefers_the_descriptor_captured_at_session_start(self):
        with tempfile.TemporaryDirectory() as temporary:
            valid = Path(temporary) / 'a.json'
            valid.write_text('{}', encoding='utf-8')
            error = self.refusal('host', 'attach', '--root', temporary, '--file', str(valid), '--loaded-release', 'abc123')
            notes = ' '.join(e.get('note', '') for e in error['recovery'])
            self.assertIn('captured when the skill instructions were loaded', notes)
            self.assertIn('Only if none was captured', notes)
            self.assertIn('reflects the current install', notes)

    @unittest.skipUnless(hasattr(os, 'mkfifo'), 'POSIX named pipes')
    def test_a_named_pipe_is_still_read(self):
        import threading
        with tempfile.TemporaryDirectory() as temporary:
            pipe = Path(temporary) / 'pipe.json'
            os.mkfifo(pipe)
            threading.Thread(target=lambda: pipe.write_text('{"a": 1}', encoding='utf-8'), daemon=True).start()
            from workflow_lib.cli_input import cli_json_file
            self.assertEqual(cli_json_file(pipe), {'a': 1})

    def test_inline_json_failures_get_the_same_named_refusal(self):
        error = self.refusal('build', 'verify', '--root', '/control', '--run-id', 'run', '--attempt-id', 'a1', '--phase', 'red',
                             '--argv-json', '[bad', '--test-path', 't.py', '--target-id', 'T1', '--operation-id', 'op')
        self.assertEqual((error['option'], error['reason']), ('--argv-json', 'not-json'))
        self.assertIn('--argv-json', error['message'])
        self.assertIn('input:--argv-json', error['blocker_ids'])
        self.assertTrue(error['recovery'])
        for entry in error['recovery']:
            assert_entry_parses(self, entry)

    def test_a_malformed_inline_argument_is_never_echoed(self):
        secret = 'sk-secret-value-1234'
        error = self.refusal('build', 'verify', '--root', '/control', '--run-id', 'run', '--attempt-id', 'a1', '--phase', 'red',
                             '--argv-json', '[' + secret, '--env-allow-json', '{"TOKEN": "' + secret + '"}', '--test-path', 't.py',
                             '--target-id', 'T1', '--operation-id', 'op')
        self.assertNotIn(secret, json.dumps(error))
        self.assertEqual(error['recovery'][0]['argv'][error['recovery'][0]['argv'].index('--argv-json') + 1], '<json-value>')
        self.assertEqual(error['option'], '--argv-json')
        self.assertTrue(error['blocker_ids'])
        for entry in error['recovery']:
            assert_entry_parses(self, entry)

    def test_every_registered_json_option_goes_through_the_named_refusal(self):
        """Walk the argparse tree: each registered destination is a real option, each source call site is registered, and
        a missing path for each one gets the named refusal, so a caller that bypasses the boundary fails here."""
        import re
        from workflow_lib.cli_input import JSON_FILE_DESTS, JSON_INLINE_DESTS
        parser = devflow_run.build_parser()
        flags = {}

        def walk(current):
            for action in current._actions:
                if action.option_strings and action.dest in JSON_FILE_DESTS | JSON_INLINE_DESTS:
                    flags.setdefault(action.dest, action.option_strings[0])
                for sub in (action.choices.values() if isinstance(getattr(action, 'choices', None), dict) else ()):
                    walk(sub)
        walk(parser)
        self.assertEqual(set(flags), JSON_FILE_DESTS | JSON_INLINE_DESTS)
        used = set()
        for path in (ROOT / 'skills/workflow/scripts').rglob('*.py'):
            used |= set(re.findall(r'(?:cli_json_file|_json_file|cli_json)\(parsed\.(\w+)\)', path.read_text(encoding='utf-8')))
        self.assertEqual(used - JSON_FILE_DESTS - JSON_INLINE_DESTS, set(), 'a JSON option is read outside the registry')
        from workflow_lib.cli_input import CliInputError, input_refusal, option_of
        from types import SimpleNamespace
        for dest, flag in sorted(flags.items()):
            inline = dest in JSON_INLINE_DESTS
            error = CliInputError('boom')
            error.value, error.inline, error.reason = 'missing-thing', inline, 'not-json' if inline else 'missing'
            self.assertEqual(option_of(parser, SimpleNamespace(**{dest: 'missing-thing'}), error), flag, dest)
            message, details = input_refusal(error, ['x', flag, 'missing-thing'], flag)
            self.assertIn(flag, message)
            self.assertEqual(details['blocker_ids'], ['input:' + flag])
            self.assertTrue(details['recovery'])

    def test_attach_without_project_dir_is_a_named_refusal_not_a_traceback(self):
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            (base / 'a.json').write_text(json.dumps({'binding_id': 'b1'}), encoding='utf-8')
            from workflow_lib.releases import release_descriptor
            (base / 'release.json').write_text(json.dumps(release_descriptor()), encoding='utf-8')
            error = self.refusal('host', 'attach', '--root', str(base / 'control'), '--file', str(base / 'a.json'),
                                 '--loaded-release', str(base / 'release.json'), '--operation-id', 'attach-1')
            self.assertEqual(error['field'], 'project_dir')
            self.assertIn('project_dir', error['message'])
            self.assertTrue(error['blocker_ids'])
            for entry in error['recovery']:
                assert_entry_parses(self, entry)

    def test_valid_input_files_are_unaffected(self):
        from workflow_lib.cli_input import cli_json_file
        with tempfile.TemporaryDirectory() as temporary:
            good = Path(temporary) / 'good.json'
            good.write_text('{"a": [1]}', encoding='utf-8')
            self.assertEqual(cli_json_file(good), {'a': [1]})
            self.assertEqual(cli_json_file(str(good)), {'a': [1]})


class PrerequisiteRecoveryTests(RecoveryBase):
    """AUT-9 (task 27a round 1, E2): a blocked `review prerequisites` names each failing check with detail and recovery."""

    def test_blocked_prerequisites_name_checks_blockers_and_recovery(self):
        with tempfile.TemporaryDirectory() as temporary:
            project, control = self.missing_contract(temporary)
            scope = Path(temporary) / 'scope.json'
            scope.write_text(json.dumps({'role': 'item', 'item_id': 'W1'}), encoding='utf-8')
            result, value = self.command('review', 'prerequisites', '--root', str(control), '--run-id', 'run', '--input', str(scope))
            self.assertEqual(value['status'], 'block')
            self.assertEqual(value['reason_code'], 'IMPLEMENTATION_CONTRACT_MISSING_OR_STALE')
            self.assertEqual([c['check'] for c in value['checks']], value['reason_codes'])
            self.assertTrue(all(c['detail'] for c in value['checks']))
            self.assertIn('check:focused-test:W1', value['blocker_ids'])
            self.assertEqual(value['recovery'][0]['argv'][:2], ['review', 'contract'])
            self.assertIn(['build', 'verify'], [e['argv'][:2] for e in value['recovery']])
            for entry in value['recovery']:
                assert_entry_parses(self, entry)
            from run import _stop_facts
            from types import SimpleNamespace
            self.assertEqual(_stop_facts(SimpleNamespace(), value)['reason_code'], 'IMPLEMENTATION_CONTRACT_MISSING_OR_STALE')

    def test_a_pending_question_is_a_human_answer_naming_its_id(self):
        from workflow_lib.prerequisite_recovery import decorate
        result = {'status': 'block', 'reason_codes': ['BUSINESS_CLARIFICATION_REQUIRED'], 'questions': [{'id': 'q1', 'version': 2}],
                  'missing_checks': []}
        out = decorate(result, '/control', 'run')
        self.assertIn('question:q1', out['blocker_ids'])
        entry = out['recovery'][0]
        self.assertEqual((entry['kind'], entry['decision']), ('human-decision', 'reviewer-question-answer'))
        self.assertEqual(entry['inputs']['--input']['id'], 'q1')
        self.assertEqual(entry['argv'][:2], ['enforcement', 'answer'])
        assert_entry_parses(self, entry)
        self.assertEqual(decorate({'status': 'allow'}, '/c', 'r'), {'status': 'allow'})


if __name__ == '__main__':
    unittest.main()
