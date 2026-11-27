"""Codex re-review finding 3: every entry point that starts a backend pins it first.

`host model-discover`, handoff discovery, the repair preflight and standalone session reviews and
repairs resolve the host, refuse one inside a protected tree or a wrapper (rulings R40-R42) and compare
it with earlier receipts before any backend process (app-server, auth status, `--help` or `--version`)
starts. Stub executables and fake transports stand in for the host CLIs; the real `claude` and `codex`
are never run.
"""
import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/workflow/scripts'))
sys.path.insert(0, str(ROOT / 'scripts'))
from test_hosts import host_state, attachment
from test_backend_launch_binding import stub, launched, sha
from workflow_lib import native_models
from workflow_lib.hosts import apply_host_event
from workflow_lib.store import WorkflowError, transact

CHANGED = {'path': None, 'sha256': 'b' * 64, 'version': '1.0.0', 'host': 'codex'}


def outcome(call):
    try:
        return call()
    except Exception as exc:  # the refusal under test, or the base behaviour
        return exc


def code_of(value):
    if isinstance(value, dict):
        return value.get('reason_code') or value.get('error')
    return getattr(value, 'code', value)


class Recording:
    """A fake Codex backend that records the order of pinning and backend process starts."""
    events = None

    def __init__(self, project, *args):
        self.project = project

    def executable_identity(self, check=None):
        self.events.append('pin')
        identity = {'path': '/fixture/bin/codex', 'sha256': 'a' * 64}
        if check is not None:
            check(identity)
        return {**identity, 'version': '1.0.0'}

    def identity(self):
        self.events.append('identity')
        return {'account_key': 'fixture-account', 'cacheable': False}

    def discover(self):
        self.events.append('discover')
        return {'capabilities': {'configure': False, 'observe': False, 'models': [], 'efforts': []},
                'discovery': {'models': {}}}

    def close(self):
        pass


@unittest.skipIf(os.name == 'nt', 'POSIX stub executable')
class DiscoveryEntryPointTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name).resolve()
        self.project = self.base / 'project'; self.project.mkdir()
        self.root = self.base / 'control'
        native_models._BACKEND_CACHE.clear(); self.addCleanup(native_models._BACKEND_CACHE.clear)

    def seed(self, prior=None):
        state = host_state(str(self.project)); apply_host_event(state, 'attach', attachment(str(self.project)))
        apply_host_event(state, 'model-override', {'binding_id': 'b1', 'revision': 1, 'pin': 'candidate', 'allow_unvalidated': True})
        if prior is not None:
            state['runs']['run'].setdefault('model_receipts', {})['earlier'] = {'backend': prior}
        transact(self.root, 0, 'seed', {'kind': 'fixture', 'payload': state})
        return state

    def model_discover(self):
        import run
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            run.main(['host', 'model-discover', '--root', str(self.root), '--binding-id', 'b1', '--revision', '1'])
        return json.loads(out.getvalue())

    def handoff(self):
        from workflow_lib.native_runtime import handoff_preflight
        from workflow_lib.host_projection import read_host
        data = read_host(self.root, binding_id='b1')['data']
        target = attachment(str(self.project), binding_id='b2', session_id='s2', actor_id='a2')
        return handoff_preflight(self.root, data, target)

    def repair_preflight(self):
        from workflow_lib.repair_runtime import _preflight_worker
        from workflow_lib.host_projection import read_host
        data = read_host(self.root, binding_id='b1')['data']
        return _preflight_worker(self.root, data, data['host_bindings']['b1'])

    def entry_points(self):
        return {'model-discover': self.model_discover, 'handoff': self.handoff, 'repair-preflight': self.repair_preflight}

    def test_mocked_discovery_probe_pins_before_identity(self):
        # Codex's probe: discovery called backend.identity() with zero pinning calls.
        self.seed()
        for name, call in self.entry_points().items():
            with self.subTest(entry=name):
                events = []
                fake = type('Fake', (Recording,), {'events': events})
                with patch('workflow_lib.native_runtime.CodexBackend', fake):
                    outcome(call)
                self.assertTrue(events, 'the entry point must reach the backend')
                self.assertEqual(events[0], 'pin', 'no backend process may start before pinning: %r' % events)

    def test_changed_backend_is_refused_before_any_process_starts(self):
        codex = stub(self.base / 'bin/codex', '1.0.0', 'codex-cli', reads_stdin=False)
        self.seed({**CHANGED, 'path': str(codex)})
        for name, call in self.entry_points().items():
            with self.subTest(entry=name):
                native_models._BACKEND_CACHE.clear()
                with patch.dict(os.environ, {'PATH': str(codex.parent) + os.pathsep + '/usr/bin:/bin'}), \
                        patch.object(subprocess, 'Popen', wraps=subprocess.Popen) as spy:
                    result = outcome(call)
                self.assertEqual(launched(spy, codex), [], 'neither --version nor the app-server may run')
                self.assertEqual(code_of(result), 'WORKER_BACKEND_CHANGED')

    def test_backend_in_the_control_root_or_a_registered_repository_is_refused(self):
        other = self.base / 'other'; other.mkdir()
        state = host_state(str(self.project)); apply_host_event(state, 'attach', attachment(str(self.project)))
        apply_host_event(state, 'model-override', {'binding_id': 'b1', 'revision': 1, 'pin': 'candidate', 'allow_unvalidated': True})
        state['repositories']['other'] = {'location': str(other)}
        transact(self.root, 0, 'seed', {'kind': 'fixture', 'payload': state})
        for place in ('control', 'repository'):
            codex = stub((self.root if place == 'control' else other) / 'tools/codex', '1.0.0', 'codex-cli', reads_stdin=False)
            for name, call in self.entry_points().items():
                with self.subTest(place=place, entry=name):
                    native_models._BACKEND_CACHE.clear()
                    with patch.dict(os.environ, {'PATH': str(codex.parent) + os.pathsep + '/usr/bin:/bin'}), \
                            patch.object(subprocess, 'Popen', wraps=subprocess.Popen) as spy:
                        result = outcome(call)
                    self.assertEqual(launched(spy, codex), [], 'a host inside the %s must not run' % place)
                    self.assertEqual(code_of(result), 'NATIVE_UNAVAILABLE')
            codex.unlink()


def session_case(kind):
    import test_review_driver, test_review_dispatch, test_standalone_review
    cls = {'driver': test_review_driver.ReviewDriverTests, 'dispatch': test_review_dispatch.ReviewDispatchTests,
           'standalone': test_standalone_review.StandaloneReviewTests}[kind]
    return cls()


def codex_rpc(output):
    """An in-memory app-server: echoes the requested model and effort; never a process."""
    class RPC:
        calls = []
        def __init__(self):
            self.notifications = []
        def request(self, method, params):
            RPC.calls.append(method)
            if method == 'model/list':
                return {'data': [{'model': 'small-sounding-preferred', 'supportedReasoningEfforts': [{'reasoningEffort': 'high'}]}]}
            if method == 'config/read':
                return {'config': {}}
            if method == 'thread/start':
                return {'thread': {'id': 'owned-thread'}, 'modelProvider': 'openai', 'model': params['model'],
                        'reasoningEffort': params['config']['model_reasoning_effort']}
            if method == 'turn/start':
                self.notifications = [
                    {'method': 'item/completed', 'params': {'threadId': 'owned-thread', 'item': {'type': 'agentMessage', 'text': output}}},
                    {'method': 'turn/completed', 'params': {'threadId': 'owned-thread', 'turn': {'status': 'completed'}}}]
                return {}
            raise AssertionError(method)
        def close(self):
            pass
    return RPC


@unittest.skipIf(os.name == 'nt', 'POSIX stub executable')
class SessionReviewPinningTests(unittest.TestCase):
    def setUp(self):
        native_models._BACKEND_CACHE.clear(); self.addCleanup(native_models._BACKEND_CACHE.clear)
        self.case = session_case('standalone'); self.addCleanup(self.case.doCleanups)
        self.settings = session_case('dispatch'); self.addCleanup(self.settings.doCleanups)
        self.base, self.repo, self.path = self.case.model_fixture()
        self.tools = Path(tempfile.mkdtemp()).resolve(); self.addCleanup(__import__('shutil').rmtree, self.tools, True)

    def request(self, perspective):
        return {'perspective': perspective, 'host': 'codex', 'actor_id': 'reviewer-' + perspective, 'estimated_cost': 1, 'diagnostic': True}

    def dispatch(self, codex, perspective, operation):
        from workflow_lib.review_dispatch import dispatch_session_review
        rpc = codex_rpc('{"verdict":"block","findings":[],"diagnostic":true}')
        class Backend(native_models.CodexBackend):
            def __init__(self, project):
                super().__init__(project, rpc=rpc())
        native_models._BACKEND_CACHE.clear()
        with patch('workflow_lib.native_runtime.policy', return_value=self.settings.policy()), \
                patch('workflow_lib.session_models.CodexBackend', Backend), \
                patch.dict(os.environ, {'PATH': str(codex.parent) + os.pathsep + '/usr/bin:/bin'}), \
                patch.object(subprocess, 'Popen', wraps=subprocess.Popen) as spy:
            result = outcome(lambda: dispatch_session_review(self.path, self.request(perspective), operation))
        return result, launched(spy, codex), rpc.calls

    def test_session_receipt_records_backend_and_a_changed_backend_is_refused(self):
        from workflow_lib.review_sessions import read_session
        codex = stub(self.tools / 'bin/codex', '1.0.0', 'codex-cli', reads_stdin=False)
        first, _, _ = self.dispatch(codex, 'security', 'first')
        self.assertIsInstance(first, dict, first)
        receipt = read_session(self.path)['subject']['model_receipts']['first']
        self.assertEqual(receipt.get('backend'), {'path': str(codex), 'sha256': sha(codex), 'version': '1.0.0', 'host': 'codex',
                                                  'launch': [{'path': os.path.realpath(sys.executable), 'sha256': sha(os.path.realpath(sys.executable))},
                                                             {'path': str(codex), 'sha256': sha(codex)}]}, receipt)
        stub(codex, '1.0.0', 'codex-cli-changed', reads_stdin=False)
        second, processes, calls = self.dispatch(codex, 'code', 'second')
        self.assertEqual(processes, [], 'no backend process may start for a changed backend')
        self.assertEqual(calls, [])
        self.assertEqual(code_of(second), 'WORKER_BACKEND_CHANGED', second)
        self.assertFalse(second['dispatch'])

    def test_backend_inside_the_session_stores_or_repository_is_refused(self):
        from workflow_lib.review_sessions import read_session
        repository = Path(read_session(self.path)['subject']['repositories']['repo-1']['location'])
        places = {'artifacts': self.path.with_name(self.path.name + '.artifacts'),
                  'leases': self.path.with_name(self.path.name + '.leases'),
                  # Under .git, so the reviewed working-tree source stays unchanged.
                  'repository': repository / '.git'}
        for place, tree in places.items():
            with self.subTest(place=place):
                codex = stub(tree / 'tools-g4/codex', '1.0.0', 'codex-cli', reads_stdin=False)
                try:
                    result, processes, calls = self.dispatch(codex, 'security', 'inside-' + place)
                finally:
                    codex.unlink()
                self.assertEqual(processes, [], 'a host inside the session %s must not run' % place)
                self.assertEqual(calls, [])
                self.assertEqual(code_of(result), 'NATIVE_UNAVAILABLE', result)

    def test_legacy_receipts_without_backend_still_load_and_replay(self):
        from workflow_lib.review_dispatch import dispatch_session_review
        settings = self.settings; events = []
        class Legacy:
            def __init__(self, *args): pass
            def discover(self): return {'capabilities': settings.capabilities(), 'discovery': settings.discovery()}
            def configure(self, resolved, *args): return {'observed': resolved, 'observation_source': 'host-effective-configuration', 'invocation_ref': 'fixture:configured'}
            def invoke(self, resolved, *args):
                events.append('invoke')
                return {'status': 'completed', 'observed': resolved, 'observation_source': 'host-invocation-metadata',
                        'invocation_ref': 'fixture:turn-' + str(len(events)), 'output': '{"verdict":"block","findings":[],"diagnostic":true}'}
            def close(self): pass
        class Pinned(Legacy):
            def executable_identity(self, check=None):
                events.append('pin'); identity = {'path': '/fixture/bin/codex', 'sha256': 'a' * 64}
                if check is not None: check(identity)
                return {**identity, 'version': '1.0.0'}
            def discover(self):
                events.append('discover'); return super().discover()
        with patch('workflow_lib.native_runtime.policy', return_value=settings.policy()):
            with patch('workflow_lib.session_models.CodexBackend', Legacy):
                legacy = dispatch_session_review(self.path, self.request('security'), 'legacy')
            self.assertNotIn('backend', legacy)
            with patch('workflow_lib.session_models.CodexBackend', Pinned):
                fresh = dispatch_session_review(self.path, self.request('code'), 'fresh')
                replay = dispatch_session_review(self.path, self.request('security'), 'legacy')
        self.assertEqual(events[1:3], ['pin', 'discover'], 'pinning precedes the first backend process: %r' % events)
        self.assertEqual(fresh['status'], 'allow', fresh)
        self.assertEqual(fresh['backend'], {'path': '/fixture/bin/codex', 'sha256': 'a' * 64, 'version': '1.0.0', 'host': 'codex'})
        self.assertTrue(replay['replayed']); self.assertNotIn('backend', replay)


class SessionRepairPinningTests(unittest.TestCase):
    def test_changed_backend_refuses_the_next_repair_writer(self):
        from workflow_lib.review_sessions import read_session
        case = session_case('driver'); self.addCleanup(case.doCleanups)
        base, repo, path, request = case.owned_session(); policy, controlled = case.transport(path, base, wrong='once')
        state = {'sha': 'a' * 64}; events = []
        class Pinned(controlled):
            def executable_identity(self, check=None):
                events.append('pin'); identity = {'path': '/fixture/bin/codex', 'sha256': state['sha']}
                if check is not None: check(identity)
                return {**identity, 'version': '1.0.0'}
            def discover(self):
                events.append('discover'); return super().discover()
            def invoke(self, resolved, prompt, actor, access, timeout):
                events.append('invoke:' + actor)
                try: return super().invoke(resolved, prompt, actor, access, timeout)
                finally: state['sha'] = 'c' * 64  # the host is updated after the first writer
        with patch('workflow_lib.native_runtime.policy', return_value=policy), patch('workflow_lib.session_models.CodexBackend', Pinned):
            result = case.api().run_orchestration(path, request, 'two-writers', 40)
        self.assertEqual(events[:2], ['pin', 'discover'], events)
        self.assertEqual(events.count('invoke:writer'), 1, 'the changed backend must not start a second writer: %r' % events)
        self.assertEqual((base / 'worker-count').read_text(), 'x', result)
        receipts = [r for r in read_session(path)['subject']['model_receipts'].values() if r.get('scope', {}).get('role') == 'implementer']
        self.assertEqual(receipts[0].get('backend'), {'path': '/fixture/bin/codex', 'sha256': 'a' * 64, 'version': '1.0.0', 'host': 'codex'})
        self.assertEqual([r['reason_code'] for r in receipts[1:]], ['WORKER_BACKEND_CHANGED'], receipts)


class UnpinnedVersionProbeGuardTests(unittest.TestCase):
    """Review minor 1: no helper may run the host's `--version` outside a pinned backend."""
    ALLOWED = {('native_models.py', None, '_host_version'), ('native_models.py', '_PinnedHost', 'executable_identity'),
               ('native_models.py', '_PinnedHost', 'host_version')}

    def test_version_probe_is_reached_only_through_a_pinned_backend(self):
        import ast
        found = set()
        for top in ('skills', 'scripts', 'adapters'):
            for source in sorted((ROOT / top).rglob('*.py')):
                tree = ast.parse(source.read_text(encoding='utf-8'))
                def visit(node, owner, function):
                    for child in ast.iter_child_nodes(node):
                        if isinstance(child, ast.ClassDef):
                            visit(child, child.name, function)
                        elif isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                            visit(child, owner, child.name)
                        else:
                            if isinstance(child, ast.Call):
                                name = getattr(child.func, 'id', None) or getattr(child.func, 'attr', None)
                                if name in {'_cli_version', '_host_version'}:
                                    found.add((source.name, owner, function))
                            visit(child, owner, function)
                visit(tree, None, None)
        self.assertEqual(found - self.ALLOWED, set(), 'version probes outside a pinned backend')
        self.assertFalse(hasattr(native_models, 'backend_identity'), 'the unpinned backend_identity helper is gone')


class WindowsInstallVerifierTests(unittest.TestCase):
    def test_installed_host_startup_runs_the_resolved_backend(self):
        import verify_windows_install as verifier
        with tempfile.TemporaryDirectory() as temp:
            temp = Path(temp)
            resolved = {'codex': ['/hosts/bin/codex'], 'claude': ['/hosts/bin/claude']}
            def resolve(host, project, *args, **kwargs):
                return {'argv': resolved[host], 'identity': {'path': resolved[host][0], 'sha256': 'a' * 64}}
            run = MagicMock(return_value=MagicMock(returncode=0, stdout='9.9.999\n'))
            rpc = MagicMock(); rpc.return_value.request.return_value = {'account': None}
            argv = ['verify_windows_install.py', '--source-root', str(temp), '--codex-list', str(temp / 'c.json'),
                    '--codex-cache', str(temp), '--claude-list', str(temp / 'l.json'), '--output', str(temp / 'out.json')]
            (temp / 'c.json').write_text('{}'); (temp / 'l.json').write_text('{}')
            with patch.dict(os.environ, {'NODE_OPTIONS': '--require /tmp/evil.js'}), \
                    patch.object(sys, 'argv', argv), patch.object(verifier, 'release_descriptor', return_value={'plugin_version': '0.0.0'}), patch.object(verifier, 'find_codex_plugin', return_value=temp), \
                    patch.object(verifier, 'find_installed_plugin', return_value=temp), \
                    patch.object(verifier, 'verify_package', return_value={}), patch.object(verifier, 'verify_control_formats', return_value={}), \
                    patch.object(verifier, 'resolve_backend', side_effect=resolve, create=True), \
                    patch.object(verifier, 'run_bounded', run), patch.object(verifier, 'RPC', rpc), \
                    contextlib.redirect_stdout(io.StringIO()):
                outcome(verifier.main)
                from workflow_lib.native_models import codex_environment, worker_environment
                expected = {'codex': codex_environment(), 'claude': worker_environment()}
        self.assertEqual([call.args[0] for call in run.call_args_list],
                         [['/hosts/bin/codex', '--version'], ['/hosts/bin/claude', '--version']])
        self.assertEqual(rpc.call_args.args, (str(temp), ['/hosts/bin/codex', 'app-server']))
        # Codex re-review 2 finding 3: startup probes run under the worker environment, not the full one.
        for call, host in zip(run.call_args_list, ('codex', 'claude')):
            with self.subTest(host=host):
                env = call.kwargs.get('env')
                self.assertIsNotNone(env)
                self.assertNotIn('NODE_OPTIONS', env)
                self.assertEqual(env, expected[host])


if __name__ == '__main__':
    unittest.main()
