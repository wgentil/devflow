"""AUT-1: one registered brief budget on every brief path; the hook and the Claude adapter read the registry."""
import argparse
import contextlib
import copy
import importlib.util
import inspect
import io
import json
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/workflow/scripts'))
import run as entry  # noqa: E402
from large_context_fixtures import make_context_project  # noqa: E402
from workflow_lib.limits import LIMITS, effective_limit  # noqa: E402
from workflow_lib.store import WorkflowError, read_state, transact  # noqa: E402

SETTINGS = 'docs/devflow-settings.json'
HOOK = ROOT / 'adapters/claude-code/hook.py'


def _git(repo, *args):
    subprocess.run(['git', '-c', 'user.name=t', '-c', 'user.email=t@example.invalid', '-c', 'commit.gpgsign=false',
                    *args], cwd=repo, check=True, capture_output=True)


def commit_settings(repo, limits):
    path = Path(repo) / SETTINGS
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps({'schema_version': 1, 'limits': limits}), encoding='utf-8')
    _git(repo, 'add', SETTINGS)
    _git(repo, 'commit', '-q', '-m', 'raise a limit in committed settings')


class _Parsed(BaseException):
    pass


def parsed_namespace(argv):
    """The namespace the real command line parser builds for argv, without running the command."""
    original = argparse.ArgumentParser.parse_args

    def capture(self, args=None, namespace=None):
        parsed = original(self, args, namespace)
        raise _Parsed(parsed)

    with patch.object(argparse.ArgumentParser, 'parse_args', capture):
        try:
            entry.main(argv)
        except _Parsed as stop:
            return stop.args[0]
    raise AssertionError('the command line was not parsed')


class BriefDefaultTests(unittest.TestCase):
    def test_one_default_on_every_brief_path(self):
        from workflow_lib.context_preparation import _prepare_context
        from workflow_lib.host_completion import host_brief
        from workflow_lib.lifecycle_hooks import prepared_context
        from workflow_lib.limits import resolve_brief_budget
        from workflow_lib.task_views import build_task_view, prepare_task_view
        effective = effective_limit('context.brief_max_bytes')['value']
        self.assertEqual(effective, 65536)
        self.assertEqual(resolve_brief_budget(None), effective)
        for function in (prepared_context, _prepare_context, build_task_view, prepare_task_view, host_brief):
            default = inspect.signature(function).parameters['max_bytes'].default
            self.assertIsNone(default, function.__name__)
            self.assertEqual(resolve_brief_budget(default), effective, function.__name__)
        for argv in (['run', 'brief', '--root', 'r', '--run-id', 'x'], ['run', 'next', '--root', 'r', '--run-id', 'x'],
                     ['run', 'retry', '--root', 'r', '--run-id', 'x'],
                     ['run', 'reverify', '--root', 'r', '--run-id', 'x', '--item', 'W1'],
                     ['host', 'brief', '--root', 'r', '--binding-id', 'b', '--revision', '1']):
            self.assertEqual(resolve_brief_budget(parsed_namespace(argv).max_bytes), effective, argv)

    def test_default_budget_is_what_a_prepared_task_view_carries(self):
        from workflow_lib.task_views import prepare_task_view
        with tempfile.TemporaryDirectory() as tmp:
            f = make_context_project(Path(tmp) / 'project')
            view = prepare_task_view(f['root'], f['run'], {'run_id': 'current'}, ['W1'])
        self.assertEqual(view['budget']['max_bytes'], effective_limit('context.brief_max_bytes')['value'])


class LargeProject:
    def large_project(self, size, requirements=1):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        f = make_context_project(Path(temp.name) / 'project')
        spec = copy.deepcopy(f['state']['data']['spec'])
        for requirement in spec['requirements'][:requirements]:
            requirement['text'] = 'X' * size
        from workflow_lib.repo_specs import write_spec_pair
        from workflow_lib.specs import content_hash
        pair = {'repo_id': 'app', **write_spec_pair(f['repo'], 'docs/spec.json', spec, overwrite=True)}
        runs = copy.deepcopy(f['state']['data']['runs'])
        runs['current']['plan']['spec_hash'] = content_hash(spec)
        runs['current']['plan']['work_items'][0]['requirement_ids'] = [r['id'] for r in spec['requirements'][:requirements]]
        transact(f['root'], f['state']['version'], 'large-spec', {'kind': 'fixture', 'payload': {
            'spec': spec, 'spec_pair': pair, 'approval': {**pair, 'confirmed': True}, 'runs': runs}})
        _git(f['repo'], 'add', '.')
        _git(f['repo'], 'commit', '-q', '-m', 'large specification')
        return f

    def prepare(self, f):
        from workflow_lib.task_views import prepare_task_view
        state = read_state(f['root'])
        return prepare_task_view(f['root'], state['data']['runs']['current'], {'run_id': 'current'}, ['W1'], state=state)


class RaisedSettingTests(LargeProject, unittest.TestCase):
    def check_refusal_then_raise(self, f, call):
        with self.assertRaises(WorkflowError) as caught:
            call()
        self.assertEqual(caught.exception.code, 'CONTEXT_BUDGET_EXCEEDED')
        details = caught.exception.details
        self.assertEqual((details['setting'], details['source'], details['limit']), ('context.brief_max_bytes', 'default', 'context.brief_max_bytes'))
        self.assertEqual(details['effective'], 65536)
        self.assertGreater(details['measured'], 65536)
        commit_settings(f['repo'], {'context.brief_max_bytes': 131072})
        return call()

    def test_43kb_project_passes_prepare_context_after_raising_setting(self):
        # Two 43,000-byte requirements: one alone is 60 KB with its envelope, under the single 65,536-byte default.
        f = self.large_project(43000, requirements=2)
        view = self.check_refusal_then_raise(f, lambda: self.prepare(f))
        self.assertEqual(view['budget']['max_bytes'], 131072)

    def test_80kb_project_passes_host_hook_after_raising_setting(self):
        from workflow_lib.context_preparation import read_context_state
        from workflow_lib.host_completion import host_brief
        from workflow_lib.host_hook import evaluate
        from workflow_lib.host_locators import write_locator
        f = self.large_project(80000)
        binding = {'binding_id': 'b1', 'host': 'claude', 'session_id': 's1', 'actor_id': 'a1', 'role': 'implementer',
                   'run_id': 'current', 'project_dir': str(f['repo']), 'status': 'active', 'revision': 1, 'item_id': 'W1'}
        transact(f['root'], read_state(f['root'])['version'], 'bind', {'kind': 'fixture', 'payload': {'host_bindings': {'b1': binding}}})
        write_locator(f['repo'], 'claude', 's1', f['root'], 'b1')

        def call():
            state = read_context_state(f['root'], binding_id='b1')
            return host_brief(state['data'], state['data']['host_bindings']['b1'], control_root=f['root'], authoritative_state=state)

        def hook():
            return evaluate(str(f['repo']), 's1', 'SessionStart')

        refused = hook()
        self.assertEqual((refused['status'], refused['reason_code']), ('block', 'CONTEXT_BUDGET_EXCEEDED'))
        self.assertEqual((refused['limit'], refused['source'], refused['effective'], refused['setting']),
                         ('context.brief_max_bytes', 'default', 65536, 'context.brief_max_bytes'))
        self.assertGreater(refused['measured'], 65536)
        commit_settings(f['repo'], {'context.brief_max_bytes': 131072})
        self.assertEqual(call()['budget']['max_bytes'], 131072)
        decision = hook()
        self.assertEqual(decision['status'], 'allow', decision)


class HookOverflowTests(unittest.TestCase):
    def test_hook_overflow_names_limit(self):
        from workflow_lib.lifecycle_hooks import run_lifecycle_hook
        with tempfile.TemporaryDirectory() as tmp:
            worker = Path(tmp) / 'big.py'
            output = json.dumps({'status': 'block', 'reason_code': 'WORKER_REFUSED', 'details': {'note': 'é' * 9000}})
            worker.write_text('import sys\nsys.stdin.readline()\nprint(' + repr(output) + ')\n')
            with patch('workflow_lib.lifecycle_hooks.WORKER_PATH', worker):
                result = run_lifecycle_hook('invalidate-context', {'root': tmp, 'observed_sources': {}, 'policy_hash': 'x'}, required=True)
        self.assertEqual((result['status'], result['reason_code']), ('block', 'HOOK_OUTPUT_OVERFLOW'))
        details = result['details']
        self.assertEqual((details['limit'], details['effective'], details['source'], details['setting']),
                         ('hook.wire_max_bytes', 8192, 'default', 'hook.wire_max_bytes'))
        self.assertGreater(details['measured'], 8192)


class AdapterTests(unittest.TestCase):
    def project(self, settings=None):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        repo = Path(temp.name).resolve() / 'project'
        repo.mkdir()
        _git(repo, 'init', '-q')
        (repo / 'README.md').write_text('x\n', encoding='utf-8')
        _git(repo, 'add', '.')
        _git(repo, 'commit', '-q', '-m', 'init')
        if settings:
            commit_settings(repo, settings)
        return repo

    def payload(self, repo, event='TaskCompleted', padding=0):
        return json.dumps({'hook_event_name': event, 'session_id': 's1', 'cwd': str(repo), 'task_id': 't1', 'pad': 'p' * padding})

    def test_adapter_reads_io_cap_and_timeout_from_registry(self):
        spec = importlib.util.spec_from_file_location('registry_adapter', HOOK)
        adapter = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(adapter)
        repo = self.project({'claude_adapter.helper_timeout_seconds': 6})
        reads, timeouts = [], []

        class Stdin:
            buffer = None

        stdin = Stdin()
        data = io.BytesIO(self.payload(repo, 'SessionStart').encode())

        class Recording(io.BytesIO):
            def read(self, size=-1):
                reads.append(size)
                return super().read(size)

        stdin.buffer = Recording(data.getvalue())

        real_run = subprocess.run

        def helper(argv, *args, **kwargs):
            if 'hook-evaluate' not in argv:
                return real_run(argv, *args, **kwargs)
            timeouts.append(kwargs.get('timeout'))
            return subprocess.CompletedProcess(argv, 0, stdout=b'{"status":"inactive"}', stderr=b'')

        with patch.object(adapter.sys, 'stdin', stdin), patch.object(adapter.subprocess, 'run', helper):
            self.assertEqual(adapter.main(), 0)
        self.assertEqual(reads, [LIMITS['claude_adapter.io_max_bytes'].hard_max + 1])
        self.assertEqual(timeouts, [6])
        timeouts.clear()
        other = self.project()
        stdin.buffer = Recording(self.payload(other, 'SessionStart').encode())
        with patch.object(adapter.sys, 'stdin', stdin), patch.object(adapter.subprocess, 'run', helper):
            self.assertEqual(adapter.main(), 0)
        self.assertEqual(timeouts, [LIMITS['claude_adapter.helper_timeout_seconds'].default])

    def run_adapter(self, raw):
        return subprocess.run([sys.executable, '-B', str(HOOK)], input=raw, text=True, encoding='utf-8',
                              capture_output=True, timeout=20)

    def diagnostic_fields(self, result):
        self.assertIn('{', result.stderr, result.stderr)
        return json.loads(result.stderr[result.stderr.index('{'):result.stderr.rindex('}') + 1])

    def test_adapter_refuses_input_over_effective_cap_with_limit_fields(self):
        repo = self.project({'claude_adapter.io_max_bytes': 32768})
        raw = self.payload(repo)
        raw = self.payload(repo, padding=40000 - len(raw))
        self.assertEqual(len(raw.encode()), 40000)
        result = self.run_adapter(raw)
        self.assertEqual(result.returncode, 2, result.stderr)
        fields = self.diagnostic_fields(result)
        self.assertEqual((fields['limit'], fields['measured'], fields['effective'], fields['source'], fields['setting']),
                         ('claude_adapter.io_max_bytes', 40000, 32768, 'project', 'claude_adapter.io_max_bytes'))
        under = self.run_adapter(self.payload(repo, padding=1000))
        self.assertNotIn('claude_adapter.io_max_bytes', under.stderr)

    def test_adapter_refuses_input_over_hard_bound(self):
        repo = self.project()
        hard = LIMITS['claude_adapter.io_max_bytes'].hard_max
        result = self.run_adapter(self.payload(repo, padding=hard + 10))
        self.assertEqual(result.returncode, 2, result.stderr)
        fields = self.diagnostic_fields(result)
        self.assertEqual((fields['limit'], fields['effective'], fields['source']), ('claude_adapter.io_max_bytes', hard, 'hard-bound'))




def malformed_settings(repo, content='{"schema_version": 1, "limits": {"nope": 1}}'):
    path = Path(repo) / SETTINGS
    path.parent.mkdir(exist_ok=True)
    path.write_text(content, encoding='utf-8')
    _git(repo, 'add', SETTINGS)
    _git(repo, 'commit', '-q', '-m', 'settings')


class MalformedSettingsHookTests(unittest.TestCase):
    """A hook never blocks on settings: every event keeps its outcome and gains an advisory."""
    from test_claude_hooks import HookTests as _Hook
    setUp = _Hook.setUp
    call = _Hook.call
    attach = _Hook.attach

    def outcomes(self, malformed):
        self.setUp()
        self.attach()
        if malformed:
            malformed_settings(self.project)
        rows = []
        for event, task in (('SessionStart', 'task'), ('UserPromptSubmit', 'task'), ('TaskCompleted', 'task'),
                            ('TaskCompleted', 'ordinary'), ('Stop', 'task')):
            result = self.call(event=event, task=task)
            rows.append((event, task, result.returncode, bool(result.stdout), 'ACTIVE_ATTEMPT' in result.stderr, result.stderr))
        return rows

    def test_every_event_keeps_its_outcome_and_names_the_settings_problem(self):
        before = self.outcomes(False)
        after = self.outcomes(True)
        self.assertEqual([row[:5] for row in before], [row[:5] for row in after])
        for event, task, code, out, active, stderr in after:
            if event == 'Stop':
                self.assertNotIn('advisory', stderr)
                continue
            self.assertIn('DevFlow advisory', stderr, (event, task, stderr))
            self.assertIn('devflow-settings.json', stderr)
            self.assertIn('limits.nope', stderr)
        self.assertEqual(after[1][2], 0)
        self.assertEqual(after[2][2], 2)

    def test_adapter_fallbacks_for_missing_repository_and_uncommitted_file(self):
        helper = AdapterTests()
        helper.addCleanup = self.addCleanup
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        plain = Path(tmp.name).resolve()
        raw = helper.payload(plain, padding=70000)
        refused = helper.run_adapter(raw)
        self.assertEqual(refused.returncode, 2, refused.stderr)
        fields = helper.diagnostic_fields(refused)
        self.assertEqual((fields['source'], fields['effective']), ('default', 65536))
        self.assertIn('claude_adapter.io_max_bytes', refused.stderr)
        ok = helper.run_adapter(helper.payload(plain, padding=40000))
        self.assertNotIn('claude_adapter.io_max_bytes', ok.stderr)
        repo = helper.project()
        (repo / 'docs').mkdir()
        (repo / SETTINGS).write_text(json.dumps({'schema_version': 1, 'limits': {'claude_adapter.io_max_bytes': 32768}}))
        uncommitted = helper.run_adapter(helper.payload(repo, padding=40000))
        self.assertNotIn('claude_adapter.io_max_bytes', uncommitted.stderr)
        (repo / SETTINGS).unlink()
        malformed_settings(repo)
        invalid = helper.run_adapter(helper.payload(repo, padding=40000))
        self.assertIn('DevFlow advisory', invalid.stderr)
        self.assertNotIn('claude_adapter.io_max_bytes', invalid.stderr.replace('limits.nope', ''))


class HookSettingsTests(LargeProject, unittest.TestCase):
    def test_host_hook_keeps_its_decision_with_malformed_settings(self):
        from workflow_lib.host_hook import evaluate
        from workflow_lib.host_locators import write_locator
        f = self.large_project(1000)
        transact(f['root'], read_state(f['root'])['version'], 'bind', {'kind': 'fixture', 'payload': {'host_bindings': {'b1': {
            'binding_id': 'b1', 'host': 'claude', 'session_id': 's1', 'actor_id': 'a1', 'role': 'implementer',
            'run_id': 'current', 'project_dir': str(f['repo']), 'status': 'active', 'revision': 1, 'item_id': 'W1'}}}})
        write_locator(f['repo'], 'claude', 's1', f['root'], 'b1')
        malformed_settings(f['repo'])
        decision = evaluate(str(f['repo']), 's1', 'SessionStart')
        self.assertEqual(decision['status'], 'allow', decision)
        self.assertIn('limits.nope', decision['advisory'])
        self.assertIn('devflow-settings.json', decision['advisory'])

    def test_single_43kb_requirement_passes_at_the_default_without_settings(self):
        view = self.prepare(self.large_project(43000))
        self.assertEqual(view['budget']['max_bytes'], 65536)

    def test_build_task_view_honours_committed_settings(self):
        from workflow_lib.context_preparation import prepare_context
        from workflow_lib.task_views import build_task_view
        f = self.large_project(1000)
        state = read_state(f['root'])
        prepared = prepare_context(f['root'], state['data']['runs']['current'], {'run_id': 'current'}, ['W1'], stage='implementation', state=state)
        self.addCleanup(prepared.release)
        p = prepared.payload
        commit_settings(f['repo'], {'context.brief_max_bytes': 131072})
        view = build_task_view(p['run'], p['envelope'], p['selection'], p['sources'], p['policy'], root=Path(p['root']),
                               max_bytes=None, data=state['data'])
        self.assertEqual(view['budget']['max_bytes'], 131072)

    def test_adapter_and_host_hook_read_the_spec_pair_repository(self):
        from workflow_lib.host_locators import write_locator
        f = self.large_project(1000)
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        cwd = Path(temp.name).resolve() / 'cwd'
        cwd.mkdir()
        _git(cwd, 'init', '-q')
        (cwd / 'README.md').write_text('x\n')
        _git(cwd, 'add', '.')
        _git(cwd, 'commit', '-q', '-m', 'init')
        transact(f['root'], read_state(f['root'])['version'], 'bind', {'kind': 'fixture', 'payload': {'host_bindings': {'b1': {
            'binding_id': 'b1', 'host': 'claude', 'session_id': 's1', 'actor_id': 'a1', 'role': 'implementer',
            'run_id': 'current', 'project_dir': str(cwd), 'status': 'active', 'revision': 1, 'item_id': 'W1'}}}})
        write_locator(cwd, 'claude', 's1', f['root'], 'b1')
        commit_settings(f['repo'], {'claude_adapter.io_max_bytes': 32768})
        adapter = AdapterTests()
        raw = adapter.payload(cwd, padding=40000)
        refused = adapter.run_adapter(raw)
        self.assertEqual(refused.returncode, 2, refused.stderr)
        fields = adapter.diagnostic_fields(refused)
        self.assertEqual((fields['effective'], fields['source']), (32768, 'project'))
        other = adapter.run_adapter(raw.replace('"s1"', '"s2"'))
        self.assertNotIn('claude_adapter.io_max_bytes', other.stderr)
        state = read_state(f['root'])
        runs = copy.deepcopy(state['data']['runs'])
        runs['current']['limit_overrides'] = {'claude_adapter.io_max_bytes': 100000}
        transact(f['root'], state['version'], 'override', {'kind': 'fixture', 'payload': {'runs': runs}})
        allowed = adapter.run_adapter(raw)
        self.assertNotIn('claude_adapter.io_max_bytes', allowed.stderr)


class LifecycleLimitTests(LargeProject, unittest.TestCase):
    def test_committed_wire_limit_and_deadline_change_the_lifecycle_hook(self):
        from workflow_lib.lifecycle_hooks import _hook_limits, run_lifecycle_hook
        f = self.large_project(1000)
        request = {'root': str(f['root']), 'run_id': 'current', 'observed_sources': {}, 'policy_hash': 'x'}
        self.assertEqual(_hook_limits(request)['wire'], 8192)
        commit_settings(f['repo'], {'hook.wire_max_bytes': 4096, 'hook.worker_deadline_seconds': 3, 'hook.wire_reserve_bytes': 512})
        limits = _hook_limits(request)
        self.assertEqual((limits['wire'], limits['deadline'], limits['reserve'], limits['wire_source']), (4096, 3, 512, 'project'))
        worker = Path(f['root']).parent / 'big.py'
        output = json.dumps({'status': 'block', 'reason_code': 'WORKER_REFUSED', 'details': {'note': 'é' * 3000}})
        worker.write_text('import sys\nsys.stdin.readline()\nprint(' + repr(output) + ')\n')
        with patch('workflow_lib.lifecycle_hooks.WORKER_PATH', worker):
            result = run_lifecycle_hook('invalidate-context', request, required=True)
        self.assertEqual(result['reason_code'], 'HOOK_OUTPUT_OVERFLOW')
        self.assertEqual((result['details']['effective'], result['details']['source']), (4096, 'project'))
        self.assertEqual(result['limits'], {'deadline_seconds': 3, 'max_bytes': 4096})

    def test_malformed_settings_leave_lifecycle_defaults(self):
        from workflow_lib.lifecycle_hooks import _hook_limits
        f = self.large_project(1000)
        malformed_settings(f['repo'])
        limits = _hook_limits({'root': str(f['root']), 'run_id': 'current'})
        self.assertEqual((limits['wire'], limits['deadline'], limits['reserve']), (8192, 5, 768))


class ExplicitBudgetTests(LargeProject, unittest.TestCase):
    def brief(self, f, value):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = entry.main(['run', 'brief', '--root', str(f['root']), '--run-id', 'current', '--item', 'W1', '--max-bytes', str(value)])
        return code, json.loads(out.getvalue())

    def test_explicit_budget_is_checked_against_hard_bound_and_effective_limit(self):
        f = self.large_project(1000)
        code, value = self.brief(f, 50000)
        self.assertEqual(code, 0, value)
        code, value = self.brief(f, 70000)
        self.assertNotEqual(code, 0)
        self.assertEqual(value['error'], 'LIMIT_ABOVE_EFFECTIVE')
        details = value
        self.assertEqual((details['limit'], details['measured'], details['effective'], details['source']),
                         ('context.brief_max_bytes', 70000, 65536, 'default'))
        self.assertEqual(details['recovery_hint'], 'run set-limit --limit context.brief_max_bytes --value 70000')
        code, value = self.brief(f, 2000000)
        self.assertEqual(value['error'], 'LIMIT_ABOVE_HARD_BOUND')
        commit_settings(f['repo'], {'context.brief_max_bytes': 131072})
        code, value = self.brief(f, 100000)
        self.assertEqual(code, 0, value)


class SlowGitTests(AdapterTests):
    def test_slow_git_falls_back_with_an_advisory_and_shrinks_the_helper_timeout(self):
        spec = importlib.util.spec_from_file_location('slow_git_adapter', HOOK)
        adapter = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(adapter)
        repo = self.project({'claude_adapter.io_max_bytes': 32768})
        real_run = subprocess.run

        def slow(argv, **kwargs):
            time.sleep(0.7)
            return real_run(argv, **kwargs)

        adapter.GIT_RUN = slow
        adapter.SETTINGS_BUDGET = 1.0
        adapter.HOOK_TIMEOUT = 4
        timeouts = []

        def helper(argv, *args, **kwargs):
            if 'hook-evaluate' not in argv:
                return real_run(argv, *args, **kwargs)
            timeouts.append(kwargs['timeout'])
            return subprocess.CompletedProcess(argv, 0, stdout=b'{"status":"inactive"}', stderr=b'')

        stdin = type('Stdin', (), {'buffer': io.BytesIO(self.payload(repo, 'SessionStart', padding=40000).encode())})()
        err = io.StringIO()
        with patch.object(adapter.sys, 'stdin', stdin), patch.object(adapter.subprocess, 'run', helper), \
                contextlib.redirect_stderr(err):
            self.assertEqual(adapter.main(), 0)
        self.assertIn('DevFlow advisory', err.getvalue())
        self.assertLess(timeouts[0], LIMITS['claude_adapter.helper_timeout_seconds'].default)
        self.assertLessEqual(timeouts[0], 3 - 0.7)



class RequestBudgetTests(LargeProject, unittest.TestCase):
    """A request's context_max_bytes is checked like an explicit --max-bytes; an authorization never raises it."""

    def budget(self, f, value):
        from workflow_lib.limits import request_brief_budget
        state = read_state(f['root'])
        return request_brief_budget(value, data=state['data'], run=state['data']['runs']['current'])

    def refused(self, f, value, code):
        with self.assertRaises(WorkflowError) as caught:
            self.budget(f, value)
        self.assertEqual(caught.exception.code, code)
        return caught.exception.details

    def test_request_above_effective_limit_is_refused_with_recovery(self):
        f = self.large_project(1000)
        details = self.refused(f, 70000, 'LIMIT_ABOVE_EFFECTIVE')
        self.assertEqual((details['limit'], details['measured'], details['effective'], details['source']),
                         ('context.brief_max_bytes', 70000, 65536, 'default'))
        self.assertEqual(details['recovery'], 'run set-limit --limit context.brief_max_bytes --value 70000')
        self.assertEqual(self.budget(f, 65536), 65536)
        self.assertEqual(self.budget(f, None), 65536)

    def test_request_at_the_limit_after_committed_setting_is_accepted(self):
        f = self.large_project(1000)
        self.refused(f, 100000, 'LIMIT_ABOVE_EFFECTIVE')
        commit_settings(f['repo'], {'context.brief_max_bytes': 131072})
        self.assertEqual(self.budget(f, 100000), 100000)
        self.assertEqual(self.budget(f, 131072), 131072)
        self.refused(f, 131073, 'LIMIT_ABOVE_EFFECTIVE')

    def override(self, f, value):
        state = read_state(f['root'])
        runs = copy.deepcopy(state['data']['runs'])
        runs['current']['limit_overrides'] = {'context.brief_max_bytes': value}
        transact(f['root'], state['version'], 'override', {'kind': 'fixture', 'payload': {'runs': runs}})

    def test_request_is_accepted_after_an_approved_override(self):
        f = self.large_project(1000)
        self.override(f, 90000)
        self.assertEqual(self.budget(f, 80000), 80000)
        self.refused(f, 90001, 'LIMIT_ABOVE_EFFECTIVE')

    def test_request_above_the_hard_bound_is_refused_even_with_settings_and_override(self):
        f = self.large_project(1000)
        commit_settings(f['repo'], {'context.brief_max_bytes': 1048576})
        self.override(f, 1048576)
        self.assertEqual(self.budget(f, 1048576), 1048576)
        details = self.refused(f, 2000000, 'LIMIT_ABOVE_HARD_BOUND')
        self.assertEqual(details['hard_max'], 1048576)

    def test_unavailable_or_malformed_settings_fall_back_to_the_default(self):
        f = self.large_project(1000)
        state = read_state(f['root'])
        data = copy.deepcopy(state['data'])
        data['repositories']['app']['location'] = str(Path(f['repo']) / 'missing')
        from workflow_lib.limits import request_brief_budget
        self.assertEqual(request_brief_budget(50000, data=data), 50000)
        with self.assertRaises(WorkflowError) as caught:
            request_brief_budget(70000, data=data)
        self.assertEqual(caught.exception.code, 'LIMIT_ABOVE_EFFECTIVE')
        malformed_settings(f['repo'])
        self.assertEqual(self.budget(f, 50000), 50000)
        self.refused(f, 70000, 'LIMIT_ABOVE_EFFECTIVE')

    def test_hook_request_above_the_limit_takes_the_existing_block_path(self):
        from workflow_lib.lifecycle_hooks import run_lifecycle_hook
        f = self.large_project(1000)
        request = {'root': str(f['root']), 'run_id': 'current', 'envelope': {'run_id': 'current'}, 'item_ids': ['W1'],
                   'stage': 'implementation', 'context_max_bytes': 70000}
        refused = run_lifecycle_hook('prepare-context', request, required=True)
        self.assertEqual((refused['status'], refused['reason_code']), ('block', 'LIMIT_ABOVE_EFFECTIVE'))
        commit_settings(f['repo'], {'context.brief_max_bytes': 131072})
        allowed = run_lifecycle_hook('prepare-context', request, required=True)
        self.assertEqual(allowed['status'], 'allow', allowed)


if __name__ == '__main__':
    unittest.main()
