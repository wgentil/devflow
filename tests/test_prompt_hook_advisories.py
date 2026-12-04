"""AUT-2: the prompt hook never blocks the reply that would unblock it.

On UserPromptSubmit a refusal about project state reaches the agent as an advisory with its recovery. Authority
refusals still block, and TaskCompleted behaves exactly as before."""
import contextlib
import copy
import importlib.util
import io
import json
import shlex
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/workflow/scripts'))
from test_claude_hooks import HookTests
from test_limits_brief_paths import AdapterTests, LargeProject, commit_settings
from workflow_lib import recovery
from workflow_lib.limits import LIMITS
from workflow_lib.releases import release_descriptor
from workflow_lib.specs import content_hash
from workflow_lib.store import read_state, transact

HOOK = ROOT / 'adapters/claude-code/hook.py'
RUN = ROOT / 'skills/workflow/scripts/run.py'
STATE_CODES = ('SPEC_NOT_APPROVED', 'SPEC_APPROVAL_STALE', 'PLAN_STALE', 'CONTEXT_BUDGET_EXCEEDED',
               'BINDING_DETACHED', 'LOCATOR_BINDING_MISMATCH', 'PROJECT_BINDING_MISMATCH')
WIDENED_CODES = ('HOOK_OUTPUT_OVERFLOW', 'RUN_NOT_FOUND', 'STALE_BINDING', 'CONTEXT_TASK_MISSING', 'CONTEXT_STAGE_UNAVAILABLE')
STILL_BLOCKING = ('HOOK_REFERENCE_INVALID', 'CONTEXT_SCOPE_CHANGED', 'CONTEXT_PREPARATION_STALE', 'CONTEXT_SOURCE_CHANGED',
                  'CORRUPT_STATE', 'CONTEXT_ACCOUNTING_INVALID', 'HUMAN_APPROVAL_REQUIRED', 'HUMAN_APPROVAL_INVALID')
RECOVERY_TEXT = {'SPEC_NOT_APPROVED': 'devflow spec approve', 'SPEC_APPROVAL_STALE': 'devflow spec approve',
                 'PLAN_STALE': 'devflow plan validate', 'CONTEXT_BUDGET_EXCEEDED': 'context.brief_max_bytes',
                 'BINDING_DETACHED': 'devflow host attach', 'LOCATOR_BINDING_MISMATCH': 'devflow host attach',
                 'PROJECT_BINDING_MISMATCH': 'devflow host attach'}


def load_adapter(name):
    spec = importlib.util.spec_from_file_location(name, HOOK)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class AdapterHarness(unittest.TestCase):
    def setUp(self):
        self.adapter = load_adapter('aut2_adapter')
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.project = Path(self.temp.name).resolve() / 'project'
        self.project.mkdir()
        subprocess.run(['git', 'init', '-q', str(self.project)], check=True)

    def run_adapter(self, event, stdout=None, reply=None, returncode=0):
        """The real adapter with the host helper replaced by a fixed reply."""
        payload = {'hook_event_name': event, 'cwd': str(self.project), 'session_id': 's1', 'task_id': 'task'}
        stdin = io.TextIOWrapper(io.BytesIO(json.dumps(payload).encode()), encoding='utf-8')
        out, err = io.StringIO(), io.StringIO()
        body = stdout if stdout is not None else json.dumps(reply).encode()
        completed = subprocess.CompletedProcess([], returncode, body, b'')
        with patch.object(sys, 'stdin', stdin), patch.object(self.adapter.subprocess, 'run', return_value=completed), \
                patch.object(self.adapter, 'write_utf8', lambda text, stream=None: (stream or out).write(text)), \
                contextlib.redirect_stderr(err):
            code = self.adapter.main()
        return code, out.getvalue(), err.getvalue()


class AdvisoryTests(AdapterHarness):
    def test_state_refusals_reach_the_agent_as_advisories(self):
        for code in STATE_CODES:
            with self.subTest(code=code):
                reply = {'status': 'block', 'reason_code': code, 'message': 'refused here'}
                exit_code, out, err = self.run_adapter('UserPromptSubmit', reply=reply)
                self.assertEqual(exit_code, 0, err)
                wire = json.loads(out)
                self.assertEqual(set(wire), {'hookSpecificOutput'})
                self.assertEqual(wire['hookSpecificOutput']['hookEventName'], 'UserPromptSubmit')
                context = wire['hookSpecificOutput']['additionalContext']
                self.assertTrue(context.startswith(f'DevFlow advisory: {code}. refused here Recovery: '), context)
                self.assertIn(RECOVERY_TEXT[code], context)
                steps = recovery.render(recovery.hook_attach(code, reply, {'project_dir': str(self.project), 'session_id': 's1',
                                                                          'task_id': 'task'})['recovery'])
                self.assertTrue(steps)
                self.assertTrue(context.endswith(' Recovery: ' + steps), context)
                self.assertIn(code, err, 'the stderr diagnostic is kept')

    def test_evidence_and_state_refusals_of_the_widened_set_are_advisories(self):
        cases = [(code, {'status': 'block', 'reason_code': code, 'message': 'refused here'}) for code in WIDENED_CODES]
        cases.append(('ACTION_BLOCKED', {'status': 'block', 'reason_code': 'ACTION_BLOCKED', 'reason_codes': ['REQUIRED_EVIDENCE_MISSING'],
                                          'message': 'REQUIRED_EVIDENCE_MISSING: contract:IMPLEMENTATION_CONTRACT_MISSING_OR_STALE',
                                          'blocker_ids': ['contract:IMPLEMENTATION_CONTRACT_MISSING_OR_STALE'],
                                          'recovery': [recovery.command(['review', 'contract', '--root', '/control', '--run-id', 'run',
                                                                         '--input', '<contract.json>'], {})]}))
        for code, reply in cases:
            with self.subTest(code=code):
                exit_code, out, err = self.run_adapter('UserPromptSubmit', reply=reply)
                self.assertEqual(exit_code, 0, err)
                context = json.loads(out)['hookSpecificOutput']['additionalContext']
                self.assertTrue(context.startswith(f'DevFlow advisory: {code}.'), context)
                self.assertIn(' Recovery: ', context)
                if code == 'ACTION_BLOCKED':
                    self.assertIn('devflow review contract', context)
                    self.assertIn('Blockers: contract:IMPLEMENTATION_CONTRACT_MISSING_OR_STALE', err)
                completed = self.run_adapter('TaskCompleted', reply=reply)
                self.assertEqual(completed[:2], (2, ''), 'TaskCompleted still blocks')

    def test_unsupported_or_unknown_action_refusals_and_authority_codes_still_block(self):
        cases = [(code, {'status': 'block', 'reason_code': code, 'message': 'refused'}) for code in STILL_BLOCKING]
        for codes in (['UNSUPPORTED_POLICY'], ['UNSUPPORTED_ACTION'], ['REQUIRED_EVIDENCE_MISSING', 'UNSUPPORTED_POLICY'], [], None):
            reply = {'status': 'block', 'reason_code': 'ACTION_BLOCKED', 'message': 'refused'}
            if codes is not None:
                reply['reason_codes'] = codes
            cases.append(('ACTION_BLOCKED ' + repr(codes), reply))
        for label, reply in cases:
            with self.subTest(case=label):
                exit_code, out, err = self.run_adapter('UserPromptSubmit', reply=reply)
                self.assertEqual((exit_code, out), (2, ''))
                self.assertIn(reply['reason_code'], err)

    def test_advisory_output_fits_the_wire_bound(self):
        reply = {'status': 'block', 'reason_code': 'SPEC_NOT_APPROVED', 'message': 'long é ' * 5000}
        exit_code, out, err = self.run_adapter('UserPromptSubmit', reply=reply)
        self.assertEqual(exit_code, 0)
        self.assertLessEqual(len(out.encode('utf-8')), LIMITS['hook.wire_max_bytes'].default)
        context = json.loads(out)['hookSpecificOutput']['additionalContext']
        self.assertTrue(context.startswith('DevFlow advisory: SPEC_NOT_APPROVED.') and '...' in context, context[-40:])

    def test_an_oversized_message_still_ends_with_the_complete_recovery(self):
        reply = {'status': 'block', 'reason_code': 'SPEC_NOT_APPROVED', 'message': 'long é ' * 5000}
        exit_code, out, err = self.run_adapter('UserPromptSubmit', reply=reply)
        context = json.loads(out)['hookSpecificOutput']['additionalContext']
        steps = recovery.render(recovery.hook_attach('SPEC_NOT_APPROVED', reply, {'project_dir': str(self.project), 'session_id': 's1',
                                                                                  'task_id': 'task'})['recovery'])
        self.assertTrue(steps)
        self.assertTrue(context.endswith(' Recovery: ' + steps), context[-200:])
        self.assertIn('...', context)

    def test_a_recovery_too_long_for_the_wire_keeps_its_first_entry_and_a_run_inspect(self):
        entries = [recovery.command(['spec', 'approve', '--root', '/control', '--run-id', 'run', '--note', 'n'], {})]
        entries += [recovery.command(['plan', 'validate', '--root', '/control', '--file', 'f' * 3000], {}) for _ in range(4)]
        reply = {'status': 'block', 'reason_code': 'PLAN_STALE', 'message': 'refused', 'blocker_ids': ['plan:PLAN_STALE'],
                 'recovery': entries}
        exit_code, out, err = self.run_adapter('UserPromptSubmit', reply=reply)
        self.assertEqual(exit_code, 0)
        self.assertLessEqual(len(out.encode('utf-8')), LIMITS['hook.wire_max_bytes'].default)
        context = json.loads(out)['hookSpecificOutput']['additionalContext']
        self.assertIn(recovery.render(entries[:1]), context)
        self.assertIn('devflow run inspect --root /control --run-id run', context)
        self.assertNotIn('f' * 100, context)

    def test_adapter_overflow_on_a_prompt_is_an_advisory_without_a_settings_entry(self):
        fixture = HookTests('test_inactive_no_files_or_shell_effect')
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        fixture.attach()
        self.assertEqual(fixture.call(event='SessionStart').returncode, 0)
        state = read_state(fixture.root)
        runs = copy.deepcopy(state['data']['runs'])
        runs['run']['plan']['work_items'][0]['title'] = 'changed after the first brief'
        transact(fixture.root, state['version'], 'change-plan', {'kind': 'fixture', 'payload': {'runs': runs}})
        for event, want in (('UserPromptSubmit', 0), ('SessionStart', 1)):
            with self.subTest(event=event):
                payload = {'hook_event_name': event, 'cwd': str(fixture.project), 'session_id': 's1', 'task_id': 'task'}
                stdin = type('Stdin', (), {'buffer': io.BytesIO(json.dumps(payload).encode())})()
                out, err = io.StringIO(), io.StringIO()
                adapter = load_adapter('aut2_overflow_adapter')
                with patch.object(sys, 'stdin', stdin), patch('workflow_lib.context_budget.reserved_wire_bytes', lambda *a, **k: 10 ** 6), \
                        patch.object(adapter, 'write_utf8', lambda text, stream=None: (stream or out).write(text)), contextlib.redirect_stderr(err):
                    code = adapter.main()
                self.assertEqual(code, want, err.getvalue())
                self.assertIn('HOOK_OUTPUT_OVERFLOW', err.getvalue())
                if event == 'UserPromptSubmit':
                    context = json.loads(out.getvalue())['hookSpecificOutput']['additionalContext']
                    self.assertTrue(context.startswith('DevFlow advisory: HOOK_OUTPUT_OVERFLOW.'), context)
                    self.assertIn(' Recovery: ', context)
                    self.assertNotIn('Set limits.', context)
                    self.assertNotIn('settings-change', context)
                else:
                    self.assertEqual(out.getvalue(), '')

    def test_reference_scope_preparation_refusals_still_block(self):
        for code in ('HOOK_REFERENCE_INVALID', 'CONTEXT_SCOPE_CHANGED', 'CONTEXT_PREPARATION_STALE'):
            with self.subTest(code=code):
                exit_code, out, err = self.run_adapter('UserPromptSubmit',
                                                       reply={'status': 'block', 'reason_code': code, 'message': 'refused'})
                self.assertEqual((exit_code, out), (2, ''))
                self.assertIn(code, err)

    def test_malformed_or_oversized_helper_output_is_advisory(self):
        limit = LIMITS['claude_adapter.io_max_bytes'].default
        exit_code, out, err = self.run_adapter('SessionStart', stdout=b'[1]')
        # Deliberate: this was an uncaught AttributeError (exit 1); SessionStart now exits 0 like other malformed output.
        self.assertEqual((exit_code, out), (0, ''))
        cases = {'oversized': b'{"status":"inactive","pad":"' + b'x' * (limit + 1 - 30) + b'"}' + b' ' * 0,
                 'non-json': b'not JSON', 'not an object': b'[1]'}
        cases['oversized'] = cases['oversized'].ljust(limit + 1, b' ')
        self.assertEqual(len(cases['oversized']), 65537)
        for label, body in cases.items():
            for event, want in (('UserPromptSubmit', 0), ('TaskCompleted', 2)):
                with self.subTest(case=label, event=event):
                    exit_code, out, err = self.run_adapter(event, stdout=body)
                    self.assertEqual((exit_code, out), (want, ''))
                    self.assertTrue(err)
                    self.assertLess(len(err), 2000)

    def test_adapter_failures_that_are_not_helper_output_still_block(self):
        raw = json.dumps({'hook_event_name': 'UserPromptSubmit', 'session_id': 's1', 'cwd': str(self.project), 'prompt': 'x' * 70000})
        stdin = type('Stdin', (), {'buffer': io.BytesIO(raw.encode())})()
        with patch.object(sys, 'stdin', stdin), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(self.adapter.main(), 2)


class TaskCompletedStateTests(unittest.TestCase):
    """TaskCompleted is unchanged: (exit code, reason code) per state, recorded at 184bbe0. A mapped task is refused
    on the active attempt for the project states and on the code itself for binding states; an unmapped task passes."""
    EXPECTED = {
        'SPEC_NOT_APPROVED': ((2, 'ACTIVE_ATTEMPT'), (0, None)),
        'SPEC_APPROVAL_STALE': ((2, 'ACTIVE_ATTEMPT'), (0, None)),
        'PLAN_STALE': ((2, 'ACTIVE_ATTEMPT'), (0, None)),
        'CONTEXT_BUDGET_EXCEEDED': ((2, 'ACTIVE_ATTEMPT'), (0, None)),
        'BINDING_DETACHED': ((2, 'BINDING_DETACHED'), (0, None)),
        'LOCATOR_BINDING_MISMATCH': ((2, 'LOCATOR_BINDING_MISMATCH'), (0, None)),
        'PROJECT_BINDING_MISMATCH': ((2, 'PROJECT_BINDING_MISMATCH'), (0, None)),
    }

    @staticmethod
    def scenario(code, data):
        runs, bindings = copy.deepcopy(data['runs']), copy.deepcopy(data['host_bindings'])
        if code == 'SPEC_NOT_APPROVED':
            return {'approval': None}
        if code == 'SPEC_APPROVAL_STALE':
            return {'approval': {'confirmed': True, 'content_hash': '0' * 64}}
        if code == 'PLAN_STALE':
            runs['run']['plan']['spec_hash'] = 'stale'
            return {'runs': runs}
        if code == 'CONTEXT_BUDGET_EXCEEDED':
            spec = copy.deepcopy(data['spec'])
            spec['requirements'][0]['text'] = 'X' * 80000
            digest = content_hash(spec)
            runs['run']['plan']['spec_hash'] = digest
            return {'spec': spec, 'approval': {'confirmed': True, 'content_hash': digest}, 'runs': runs}
        if code == 'BINDING_DETACHED':
            bindings['b1']['status'] = 'detached'
        elif code == 'LOCATOR_BINDING_MISMATCH':
            bindings['b1']['session_id'] = 'other'
        else:
            bindings['b1']['project_dir'] = '/tmp/other-project'
        return {'host_bindings': bindings}

    def outcome(self, fixture, task):
        result = fixture.call(event='TaskCompleted', task=task)
        reason = None
        for token in ('ACTIVE_ATTEMPT', 'BINDING_DETACHED', 'LOCATOR_BINDING_MISMATCH', 'PROJECT_BINDING_MISMATCH'):
            if f'DevFlow: {token}' in result.stderr:
                reason = token
        return result.returncode, reason

    def test_task_completed_states_still_block(self):
        for code, (mapped, unmapped) in self.EXPECTED.items():
            with self.subTest(code=code):
                fixture = HookTests('test_inactive_no_files_or_shell_effect')
                fixture.setUp()
                self.addCleanup(fixture.doCleanups)
                fixture.attach()
                state = read_state(fixture.root)
                transact(fixture.root, state['version'], 'state', {'kind': 'fixture', 'payload': self.scenario(code, state['data'])})
                self.assertEqual(self.outcome(fixture, 'task'), mapped)
                self.assertEqual(self.outcome(fixture, 'ordinary'), unmapped)

    def test_real_prompt_states_are_advisories_for_project_state(self):
        for code, wanted in (('SPEC_NOT_APPROVED', 'SPEC_NOT_APPROVED'), ('PLAN_STALE', 'PLAN_STALE'),
                             ('CONTEXT_BUDGET_EXCEEDED', 'CONTEXT_BUDGET_EXCEEDED')):
            with self.subTest(code=code):
                fixture = HookTests('test_inactive_no_files_or_shell_effect')
                fixture.setUp()
                self.addCleanup(fixture.doCleanups)
                fixture.attach()
                state = read_state(fixture.root)
                transact(fixture.root, state['version'], 'state', {'kind': 'fixture', 'payload': self.scenario(code, state['data'])})
                result = fixture.call(event='UserPromptSubmit')
                self.assertEqual(result.returncode, 0, result.stderr)
                context = json.loads(result.stdout)['hookSpecificOutput']['additionalContext']
                self.assertTrue(context.startswith('DevFlow advisory: ' + wanted + '.'), context)
                self.assertIn(' Recovery: ', context)


class MutatingHelperTests(LargeProject, unittest.TestCase):
    """Enforcement stays where it was: the mutating helpers refuse exactly as at 184bbe0."""

    def cli(self, *argv):
        result = subprocess.run([sys.executable, '-B', str(RUN), *map(str, argv)], capture_output=True, text=True, encoding='utf-8')
        body = json.loads(result.stdout)
        return result.returncode, body.get('error')

    def commands(self, root):
        return {'run next': ['run', 'next', '--root', root, '--run-id', 'current'],
                'build verify': ['build', 'verify', '--root', root, '--run-id', 'current', '--attempt-id', 'x', '--phase', 'red',
                                 '--argv-json', '["true"]', '--test-path', 't', '--target-id', 'x'],
                'review record': ['review', 'record', '--root', root, '--run-id', 'current', '--package-hash', 'h', '--actor-id', 'a',
                                  '--invocation-ref', 'x', '--tool-available', '--report-json', '{}'],
                'delivery prepare': ['delivery', 'prepare', '--root', root, '--run-id', 'current', '--repositories-json', '{}',
                                     '--outcome', 'local-merge']}

    def test_mutating_helpers_still_refuse_same_codes(self):
        expected = {'unapproved': {'run next': 'SPEC_NOT_APPROVED', 'build verify': 'SPEC_NOT_APPROVED',
                                   'review record': 'SPEC_NOT_APPROVED', 'delivery prepare': 'SPEC_NOT_APPROVED'},
                    # recorded at 184bbe0: only run next reaches the plan check; the others refuse earlier, unchanged
                    'stale': {'run next': 'PLAN_STALE', 'build verify': 'ATTEMPT_TOKEN_INVALID',
                              'review record': 'REQUEST_REJECTED', 'delivery prepare': 'REQUEST_REJECTED'}}
        for label, expectations in expected.items():
            f = self.large_project(1000)
            state = read_state(f['root'])
            if label == 'unapproved':
                payload = {'approval': None}
            else:
                runs = copy.deepcopy(state['data']['runs'])
                runs['current']['plan']['spec_hash'] = 'stale'
                payload = {'runs': runs}
            transact(f['root'], state['version'], label, {'kind': 'fixture', 'payload': payload})
            for name, argv in self.commands(f['root']).items():
                with self.subTest(state=label, command=name):
                    self.assertEqual(self.cli(*argv), (2, expectations[name]))


class RecoverySequenceTests(LargeProject, unittest.TestCase):
    """One session recovers from three advisories using only helper commands, with no terminal outside it."""

    def helper(self, *argv, cwd=None):
        result = subprocess.run([sys.executable, '-B', str(RUN), *map(str, argv)], capture_output=True, text=True, encoding='utf-8', cwd=cwd)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return json.loads(result.stdout)

    def prompt(self, repo, root):
        payload = json.dumps({'hook_event_name': 'UserPromptSubmit', 'session_id': 's1', 'cwd': str(repo)})
        result = subprocess.run([sys.executable, '-B', str(HOOK)], input=payload, capture_output=True, text=True, encoding='utf-8')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(result.stdout, 'a refused state must reach the agent as an advisory')
        context = json.loads(result.stdout)['hookSpecificOutput']['additionalContext']
        decision = subprocess.run([sys.executable, '-B', str(RUN), 'host', 'hook-evaluate', '--project-dir', str(repo),
                                   '--session-id', 's1', '--event', 'UserPromptSubmit'], capture_output=True, text=True, encoding='utf-8')
        return context, json.loads(decision.stdout)

    def attach(self, repo, root, binding, run):
        folder = Path(self.scratch)
        (folder / f'{binding}.json').write_text(json.dumps({'binding_id': binding, 'host': 'claude', 'session_id': 's1',
            'actor_id': 'a1', 'role': 'implementer', 'run_id': run, 'project_dir': str(repo), 'item_id': 'W1'}), encoding='utf-8')
        (folder / 'release.json').write_text(json.dumps(release_descriptor()), encoding='utf-8')
        return self.helper('host', 'attach', '--root', root, '--file', folder / f'{binding}.json',
                           '--loaded-release', folder / 'release.json', '--operation-id', 'attach-' + binding)

    def run_entry(self, entry, fills, cwd=None):
        """Run one recovery entry as the helper command it names, with the placeholders the agent supplies."""
        argv = entry['then'] if entry['kind'] == 'settings-change' else entry['argv']
        return self.helper(*[fills.get(a, a) for a in argv], cwd=cwd)

    def stale_session(self, size):
        """A session on a run whose plan predates the specification, with the specification unapproved."""
        f = self.large_project(size)
        repo, root = f['repo'], f['root']
        self.scratch = Path(tempfile.mkdtemp(dir=Path(root).parent))
        self.digest = content_hash(read_state(root)['data']['spec'])
        self.attach(repo, root, 'b1', 'current')
        state = read_state(root)
        runs = copy.deepcopy(state['data']['runs'])
        runs['current']['plan']['spec_hash'] = 'stale'
        transact(root, state['version'], 'amended', {'kind': 'fixture', 'payload': {'approval': None, 'runs': runs}})
        return repo, root

    def plan_fills(self, repo):
        scratch = self.scratch
        plan = copy.deepcopy(read_state(self.root)['data']['plan'])
        plan['spec_hash'] = self.digest
        (scratch / 'plan.json').write_text(json.dumps(plan), encoding='utf-8')
        (scratch / 'detach.json').write_text(json.dumps({'binding_id': 'b1', 'revision': 1}), encoding='utf-8')
        (scratch / 'observe-source.json').write_text(json.dumps({'run_id': 'next'}), encoding='utf-8')
        (scratch / 'attachment.json').write_text(json.dumps({'binding_id': 'b2', 'host': 'claude', 'session_id': 's1',
            'actor_id': 'a1', 'role': 'implementer', 'run_id': 'next', 'project_dir': str(repo), 'item_id': 'W1'}), encoding='utf-8')
        (scratch / 'release.json').write_text(json.dumps(release_descriptor()), encoding='utf-8')
        return {'<plan.json>': str(scratch / 'plan.json'), '<new-run-id>': 'next', '<detach.json>': str(scratch / 'detach.json'),
                '<observe-source.json>': str(scratch / 'observe-source.json'), '<contract.json>': str(scratch / 'contract.json'),
                '<attachment.json>': str(scratch / 'attachment.json'), '<release>': str(scratch / 'release.json')}

    def write_contract(self):
        run = read_state(self.root)['data']['runs']['next']
        contract = {'scope': {'role': 'item', 'item_id': 'W1'}, 'source_identity': run['source_identity'],
                    'behaviors': [{'id': 'b1', 'text': 'Return the scoped value for requirement one.',
                                   'authority_refs': ['spec:' + self.digest + '#R1'], 'incorrect_behaviors': []}],
                    'invariants': ['Keep every evidence gate.'], 'non_goals': ['No external effects.'], 'interfaces': ['Scoped value.'],
                    'neighboring_disposition': {'applicability': 'not-applicable', 'reason': 'Isolated fixture.',
                                                'evidence_refs': ['docs/spec.json']}, 'checks': []}
        (self.scratch / 'contract.json').write_text(json.dumps(contract), encoding='utf-8')

    def run_plan_recovery(self, repo, decision, *, until=None):
        fills = self.plan_fills(repo)
        for entry in decision['recovery']:
            if until and entry['argv'][:2] == until:
                break
            if entry['argv'][:2] == ['review', 'contract']:
                self.write_contract()
            self.run_entry(entry, fills, cwd=repo)

    def test_recovery_sequence_needs_no_outside_terminal(self):
        repo, root = self.stale_session(80000)
        self.root = root

        # SPEC_NOT_APPROVED: the human decision, recorded through the helper
        context, decision = self.prompt(repo, root)
        self.assertTrue(context.startswith('DevFlow advisory: SPEC_NOT_APPROVED.'), context)
        self.assertEqual(decision['recovery'][0]['argv'][:2], ['spec', 'approve'])
        self.run_entry(decision['recovery'][0], {'<content-hash>': self.digest, '<approving-human>': 'tester'})

        # PLAN_STALE: the run's plan is fixed at its start, so the recovery starts a new run and moves the session to it
        context, decision = self.prompt(repo, root)
        self.assertTrue(context.startswith('DevFlow advisory: PLAN_STALE.'), context)
        self.assertNotIn('SPEC_NOT_APPROVED', context)
        self.assertEqual([e['argv'][:2] for e in decision['recovery']],
                         [['plan', 'validate'], ['run', 'start'], ['enforcement', 'observe-source'], ['review', 'contract'],
                          ['host', 'detach'], ['host', 'attach']])
        self.run_plan_recovery(repo, decision)

        # CONTEXT_BUDGET_EXCEEDED: the entry's own key and value, committed as given
        context, decision = self.prompt(repo, root)
        self.assertTrue(context.startswith('DevFlow advisory: CONTEXT_BUDGET_EXCEEDED.'), context)
        self.assertNotIn('PLAN_STALE', context)
        # Task 27h: the run-scoped approval comes first; the committed setting is the settings-change entry.
        entry = next(e for e in decision['recovery'] if e['kind'] == 'settings-change')
        self.assertEqual(entry['kind'], 'settings-change')
        commit_settings(repo, {entry['key'].removeprefix('limits.'): entry['value']})
        result = self.raw_prompt(repo)
        self.assertEqual((result.returncode, 'DevFlow:' in result.stderr), (0, False), result.stderr)
        self.assertEqual(read_state(root)['data']['host_bindings']['b2']['run_id'], 'next')

    def test_new_run_without_a_contract_is_an_advisory_naming_the_contract(self):
        repo, root = self.stale_session(1000)
        self.root = root
        self.run_entry(self.prompt(repo, root)[1]['recovery'][0], {'<content-hash>': self.digest, '<approving-human>': 'tester'})
        context, decision = self.prompt(repo, root)
        self.assertTrue(context.startswith('DevFlow advisory: PLAN_STALE.'), context)
        self.run_plan_recovery(repo, decision, until=['review', 'contract'])
        for entry in decision['recovery'][4:]:
            self.run_entry(entry, self.plan_fills(repo))
        context, decision = self.prompt(repo, root)
        self.assertTrue(context.startswith('DevFlow advisory: ACTION_BLOCKED.'), context)
        self.assertIn('contract:IMPLEMENTATION_CONTRACT_MISSING_OR_STALE', decision['blocker_ids'])
        self.assertEqual(decision['recovery'][0]['argv'][:2], ['review', 'contract'])
        self.assertIn('devflow review contract', context)
        self.write_contract()
        self.run_entry(decision['recovery'][0], self.plan_fills(repo))
        result = self.raw_prompt(repo)
        self.assertEqual((result.returncode, 'DevFlow:' in result.stderr), (0, False), result.stderr)

    def test_prompt_after_a_refused_session_start_refreshes_cleanly(self):
        fixture = HookTests('test_inactive_no_files_or_shell_effect')
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        fixture.attach()
        state = read_state(fixture.root)
        transact(fixture.root, state['version'], 'unapproved', {'kind': 'fixture', 'payload': {'approval': None}})
        self.assertEqual(fixture.call(event='SessionStart').returncode, 0)
        self.assertIn('DevFlow advisory', json.loads(fixture.call(event='UserPromptSubmit').stdout)['hookSpecificOutput']['additionalContext'])
        state = read_state(fixture.root)
        transact(fixture.root, state['version'], 'approved', {'kind': 'fixture', 'payload': {'approval': {'confirmed': True, 'content_hash': content_hash(state['data']['spec'])}}})
        result = fixture.call(event='UserPromptSubmit')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn('DevFlow:', result.stderr)

    def test_a_suggested_budget_value_is_enough_when_committed_as_given(self):
        repo, root = self.stale_session(80000)
        self.root = root
        self.run_entry(self.prompt(repo, root)[1]['recovery'][0], {'<content-hash>': self.digest, '<approving-human>': 'tester'})
        self.run_plan_recovery(repo, self.prompt(repo, root)[1])
        decision = self.prompt(repo, root)[1]
        self.assertEqual(decision['reason_code'], 'CONTEXT_BUDGET_EXCEEDED')
        self.assertGreaterEqual(decision['required_setting_bytes'], decision['required_bytes'])
        entry = next(e for e in decision['recovery'] if e['kind'] == 'settings-change')  # task 27h: approval first
        self.assertEqual(entry['value'], decision['required_setting_bytes'])
        commit_settings(repo, {entry['key'].removeprefix('limits.'): entry['value']})
        self.assertEqual(self.raw_prompt(repo).returncode, 0)
        after = subprocess.run([sys.executable, '-B', str(RUN), 'host', 'hook-evaluate', '--project-dir', str(repo), '--session-id', 's1',
                                '--event', 'UserPromptSubmit'], capture_output=True, text=True, encoding='utf-8')
        self.assertNotEqual(json.loads(after.stdout).get('reason_code'), 'CONTEXT_BUDGET_EXCEEDED')

    def raw_prompt(self, repo, event='UserPromptSubmit'):
        return subprocess.run([sys.executable, '-B', str(HOOK)], capture_output=True, text=True, encoding='utf-8',
            input=json.dumps({'hook_event_name': event, 'session_id': 's1', 'cwd': str(repo)}))


def adapter_hook_timeout():
    return 4  # the HOOK_TIMEOUT the deadline tests give the adapter


class DeadlineTests(AdapterTests):
    """The adapter always finishes before the host's own timeout, whatever is slow before the helper."""

    def invoke(self, event, *, read_delay, git_delay):
        adapter = load_adapter('aut2_deadline_adapter')
        repo = self.project()
        real_run = subprocess.run

        def slow_git(argv, **kwargs):
            time.sleep(git_delay)
            return real_run(argv, **kwargs)

        adapter.GIT_RUN = slow_git
        adapter.SETTINGS_BUDGET = 1.0
        adapter.HOOK_TIMEOUT = 4
        reads, helpers = [], []

        def slow_read(*args, **kwargs):
            reads.append(args)
            time.sleep(read_delay)
            return None

        def helper(argv, *args, **kwargs):
            if 'hook-evaluate' not in argv:
                return real_run(argv, *args, **kwargs)
            helpers.append(kwargs['timeout'])
            return subprocess.CompletedProcess(argv, 0, stdout=b'{"status":"inactive"}', stderr=b'')

        stdin = type('Stdin', (), {'buffer': io.BytesIO(self.payload(repo, event).encode())})()
        err, out = io.StringIO(), io.StringIO()
        started = time.monotonic()
        with patch.object(adapter.sys, 'stdin', stdin), patch.object(adapter.subprocess, 'run', helper), \
                patch('workflow_lib.host_locators.read_locator', slow_read), \
                contextlib.redirect_stderr(err), contextlib.redirect_stdout(out):
            code = adapter.main()
        return code, time.monotonic() - started, reads, helpers, err.getvalue(), adapter

    def test_slow_attached_state_read_and_slow_git_leave_the_hook_inside_its_deadline(self):
        for event in ('UserPromptSubmit', 'TaskCompleted'):
            with self.subTest(case='budget spent before the attached read', event=event):
                code, elapsed, reads, helpers, err, adapter = self.invoke(event, read_delay=2.5, git_delay=1.1)
                self.assertEqual(reads, [], 'a spent settings budget skips the attachment read')
                self.assertLess(elapsed, adapter.HOOK_TIMEOUT - adapter.DEADLINE_MARGIN)
                self.assertEqual(code, 0, err)
                self.assertEqual(len(helpers), 1)
                self.assertLessEqual(helpers[0], adapter.HOOK_TIMEOUT - adapter.DEADLINE_MARGIN)

    def test_a_read_that_starts_inside_the_budget_is_cut_off_at_it(self):
        for event in ('UserPromptSubmit', 'TaskCompleted'):
            with self.subTest(event=event):
                code, elapsed, reads, helpers, err, adapter = self.invoke(event, read_delay=adapter_hook_timeout() + 3, git_delay=0)
                self.assertEqual(len(reads), 1, 'the read started inside the budget')
                self.assertLess(elapsed, adapter.HOOK_TIMEOUT - adapter.DEADLINE_MARGIN)
                self.assertEqual(code, 0, err)
                self.assertIn('DevFlow advisory', err)
                self.assertEqual(len(helpers), 1)

    def test_no_time_left_skips_the_helper_and_takes_the_timeout_branch(self):
        for event, want in (('UserPromptSubmit', 0), ('TaskCompleted', 2)):
            with self.subTest(event=event):
                code, elapsed, reads, helpers, err, adapter = self.invoke(event, read_delay=0, git_delay=3.2)
                self.assertEqual(helpers, [], 'no time before the deadline: the helper is not started')
                self.assertEqual(code, want, err)
                self.assertLess(elapsed, adapter.HOOK_TIMEOUT)
                self.assertIn('timed out', err.lower())


if __name__ == '__main__':
    unittest.main()
