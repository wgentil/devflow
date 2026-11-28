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

    def test_reference_scope_preparation_refusals_still_block(self):
        for code in ('HOOK_REFERENCE_INVALID', 'CONTEXT_SCOPE_CHANGED', 'CONTEXT_PREPARATION_STALE'):
            with self.subTest(code=code):
                exit_code, out, err = self.run_adapter('UserPromptSubmit',
                                                       reply={'status': 'block', 'reason_code': code, 'message': 'refused'})
                self.assertEqual((exit_code, out), (2, ''))
                self.assertIn(code, err)

    def test_malformed_or_oversized_helper_output_is_advisory(self):
        limit = LIMITS['claude_adapter.io_max_bytes'].default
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

    def helper(self, *argv):
        result = subprocess.run([sys.executable, '-B', str(RUN), *map(str, argv)], capture_output=True, text=True, encoding='utf-8')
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

    def run_entry(self, entry, fills):
        """Run one recovery entry as the helper command it names, with the placeholders the agent supplies."""
        argv = entry['then'] if entry['kind'] == 'settings-change' else entry['argv']
        return self.helper(*[fills.get(a, a) for a in argv])

    def test_recovery_sequence_needs_no_outside_terminal(self):
        f = self.large_project(80000)
        repo, root = f['repo'], f['root']
        self.scratch = tempfile.mkdtemp(dir=Path(root).parent)
        scratch = Path(self.scratch)
        spec = read_state(root)['data']['spec']
        digest = content_hash(spec)
        self.attach(repo, root, 'b1', 'current')
        state = read_state(root)
        transact(root, state['version'], 'unapproved', {'kind': 'fixture', 'payload': {'approval': None}})

        # SPEC_NOT_APPROVED: the human decision, recorded through the helper
        context, decision = self.prompt(repo, root)
        self.assertTrue(context.startswith('DevFlow advisory: SPEC_NOT_APPROVED.'), context)
        self.assertEqual(decision['recovery'][0]['argv'][:2], ['spec', 'approve'])
        self.run_entry(decision['recovery'][0], {'<content-hash>': digest, '<approving-human>': 'tester'})

        # CONTEXT_BUDGET_EXCEEDED: raise the setting through the entry's own key and value, then re-run
        context, decision = self.prompt(repo, root)
        self.assertTrue(context.startswith('DevFlow advisory: CONTEXT_BUDGET_EXCEEDED.'), context)
        entry = decision['recovery'][0]
        self.assertEqual(entry['kind'], 'settings-change')
        # The refusal reports serialized_bytes while the check also reserves decision overhead, so the entry's value
        # is a floor, not enough on its own (reported for the AUT-1 follow-up); the test adds a margin.
        commit_settings(repo, {entry['key'].removeprefix('limits.'): entry['value'] + 8192})
        self.assertEqual(self.raw_prompt(repo, 'SessionStart').returncode, 0)  # the session's own start, as a host sends it
        result = self.raw_prompt(repo)
        self.assertEqual((result.returncode, 'DevFlow:' in result.stderr), (0, False), result.stderr)

        # PLAN_STALE (the specification was amended after the run began): validate, start a new run, move the session
        state = read_state(root)
        runs = copy.deepcopy(state['data']['runs'])
        runs['current']['plan']['spec_hash'] = 'stale'
        transact(root, state['version'], 'amended', {'kind': 'fixture', 'payload': {'runs': runs}})
        context, decision = self.prompt(repo, root)
        self.assertTrue(context.startswith('DevFlow advisory: PLAN_STALE.'), context)
        self.assertEqual([e['argv'][:2] for e in decision['recovery']],
                         [['plan', 'validate'], ['run', 'start'], ['host', 'detach'], ['host', 'attach']])
        plan = copy.deepcopy(read_state(root)['data']['plan'])
        plan['spec_hash'] = digest
        (scratch / 'plan.json').write_text(json.dumps(plan), encoding='utf-8')
        (scratch / 'detach.json').write_text(json.dumps({'binding_id': 'b1', 'revision': 1}), encoding='utf-8')
        (scratch / 'attachment.json').write_text(json.dumps({'binding_id': 'b2', 'host': 'claude', 'session_id': 's1',
            'actor_id': 'a1', 'role': 'implementer', 'run_id': 'next', 'project_dir': str(repo), 'item_id': 'W1'}), encoding='utf-8')
        (scratch / 'release.json').write_text(json.dumps(release_descriptor()), encoding='utf-8')
        fills = {'<plan.json>': str(scratch / 'plan.json'), '<new-run-id>': 'next', '<detach.json>': str(scratch / 'detach.json'),
                 '<attachment.json>': str(scratch / 'attachment.json'), '<release>': str(scratch / 'release.json')}
        for entry in decision['recovery']:
            self.run_entry(entry, fills)
        # The session is on the new run: PLAN_STALE is gone. (A run started now needs its implementation contract,
        # which is a separate refusal with its own recovery.)
        self.assertNotIn('PLAN_STALE', self.raw_prompt(repo).stderr)
        self.assertEqual(read_state(root)['data']['host_bindings']['b2']['run_id'], 'next')

    def raw_prompt(self, repo, event='UserPromptSubmit'):
        return subprocess.run([sys.executable, '-B', str(HOOK)], capture_output=True, text=True, encoding='utf-8',
            input=json.dumps({'hook_event_name': event, 'session_id': 's1', 'cwd': str(repo)}))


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
