"""AUT-11: an updated host executable is re-pinned within the run, between attempts.

Stub hosts (written over the fake host `isolate_hosts` installs, in a temporary directory outside the repository, the
project and the control root) stand in for the CLIs; the real `claude` and `codex` are never run. The Phase 1 refusal
tests (test_backend_launch_binding, test_backend_pinning_entry_points, test_worker_isolation_hardening) stay as they
were: a changed backend is still refused before any host process starts, and only the separate `host backend-repin`
step (or `run next` / `run retry`, which call it before issuing an attempt) runs the version probe.
"""
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/workflow/scripts'))
sys.path.insert(0, str(ROOT / 'scripts'))
from host_isolation import isolate_hosts
from test_hosts import host_state, attachment
from test_backend_launch_binding import stub, launched, sha
from platform_runners import make_runner
from workflow_lib import native_models
from workflow_lib.host_projection import read_host
from workflow_lib.hosts import apply_host_event
from workflow_lib.native_runtime import pin_backend, protected_roots, repin_backend
from workflow_lib.store import WorkflowError, transact

ENTRY = ROOT / 'skills/workflow/scripts/run.py'


def write_host(path, version, salt='', broken=False):
    """A stub host at `path` that reports `version` (POSIX: a `#!` script; Windows: a native console-launcher `.exe`).

    `salt` changes the bytes without changing the version, to model a swapped executable; `broken` cannot report one.
    """
    path = Path(path)
    if os.name == 'nt':
        return make_runner(path.parent, path.stem, exit_code=3 if broken else 0,
                           stdout='' if broken else 'codex-cli %s\n' % version, salt=salt)
    if broken:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('#!%s\nimport sys\nsys.exit(3)\n' % os.path.realpath(sys.executable), encoding='utf-8')
        path.chmod(0o755)
    else:
        stub(path, version, 'codex-cli', reads_stdin=False)
        if salt:
            path.write_text(path.read_text(encoding='utf-8') + '# ' + salt + '\n', encoding='utf-8')
    return path


SYSTEM = os.pathsep + (os.path.join(os.environ.get('SystemRoot', 'C:\\Windows'), 'System32') if os.name == 'nt' else '/usr/bin:/bin')


def refusal_code(call):
    try:
        call()
    except WorkflowError as exc:
        return exc
    return None


class BackendRepinTests(unittest.TestCase):
    def setUp(self):
        self.fake = Path(isolate_hosts(self))
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name).resolve()
        self.project = self.base / 'project'; self.project.mkdir()
        self.root = self.base / 'control'
        native_models._BACKEND_CACHE.clear(); self.addCleanup(native_models._BACKEND_CACHE.clear)
        self.codex = self.install('1.0.0')
        self.env = {**os.environ, 'PYTHONDONTWRITEBYTECODE': '1'}

    def install(self, version, path=None):
        target = write_host(path or self.fake / 'codex', version)
        native_models._BACKEND_CACHE.clear()
        return target

    def pinned(self):
        """The identity the first receipt recorded: what the stub reported while it was still the 1.0.0 host."""
        if getattr(self, '_pinned', None) is None:
            self._pinned = {**native_models.CodexBackend(str(self.project)).executable_identity(), 'host': 'codex'}
            native_models._BACKEND_CACHE.clear()
        return self._pinned

    def seed(self, prior=None, role='implementer', extra_bindings=(), active=False, receipts=None):
        state = host_state(str(self.project))
        apply_host_event(state, 'attach', attachment(str(self.project), role=role) if role == 'implementer' else attachment(str(self.project)))
        for binding in extra_bindings:
            apply_host_event(state, 'attach', binding)
        run = state['runs']['run']
        if not active:
            run['active_attempt'] = None   # a re-pin happens between attempts
        run.setdefault('model_receipts', {}).update(receipts or {})
        run['model_receipts']['earlier'] = {'backend': prior or self.pinned(), 'scope': {}}
        transact(self.root, 0, 'seed', {'kind': 'fixture', 'payload': state})
        return state

    def data(self):
        return read_host(self.root, binding_id='b1')['data']

    def receipts(self):
        return self.data()['runs']['run']['model_receipts']

    def cli(self, *args, ok=True):
        result = subprocess.run([sys.executable, '-B', str(ENTRY), *map(str, args)], capture_output=True, text=True,
                                encoding='utf-8', env=self.env, cwd=tempfile.gettempdir())
        self.assertTrue(result.stdout.strip(), result.stderr)
        self.assertEqual(result.returncode, 0 if ok else 2, result.stdout + result.stderr)
        return json.loads(result.stdout)

    def repin_cli(self, ok=True):
        return self.cli('host', 'backend-repin', '--root', self.root, '--binding-id', 'b1', '--revision', 1, ok=ok)

    def pin(self):
        backend = native_models.CodexBackend(str(self.project))
        data = self.data()
        run = data['runs']['run']
        return pin_backend(backend, run, 'codex', protected_roots(self.root, data, run))

    # -- the re-pin ---------------------------------------------------------------------------------------------

    def test_same_path_new_version_and_sha_repins_with_event(self):
        self.seed()
        old_sha = sha(self.codex)
        self.install('1.1.0')
        new_sha = sha(self.codex)
        self.assertNotEqual(old_sha, new_sha)
        refused = refusal_code(self.pin)
        self.assertEqual(refused.code, 'WORKER_BACKEND_CHANGED')   # the Phase 1 refusal, before any process starts
        result = self.repin_cli()
        event = result['event']
        self.assertEqual(result['status'], 'repinned')
        self.assertEqual(event['path'], str(self.codex))
        self.assertEqual(event['previous'], {'version': '1.0.0', 'sha256': old_sha})
        self.assertEqual(event['current'], {'version': '1.1.0', 'sha256': new_sha})
        receipt = self.receipts()['backend-repin:1']
        self.assertEqual(receipt['kind'], 'backend-repin')
        self.assertEqual({k: receipt['backend'][k] for k in ('path', 'sha256', 'version', 'host')},
                         {'path': str(self.codex), 'sha256': new_sha, 'version': '1.1.0', 'host': 'codex'})
        if os.name != 'nt':   # a `#!` host hashes its interpreter and itself; a native .exe is its own launch
            self.assertEqual([item['sha256'] for item in receipt['backend']['launch']][-1], new_sha)
        self.assertEqual(receipt['previous'], {'path': str(self.codex), 'sha256': old_sha, 'version': '1.0.0'})
        self.assertEqual(receipt['scope'], {'binding_id': 'b1', 'revision': 1})
        operations = read_host(self.root, binding_id='b1', operation_id=result['operation_id'])['operations']
        self.assertEqual(operations[result['operation_id']]['kind'], 'domain.host.backend-repin')
        # The next invocation in the run is admitted with the new identity.
        identity = self.pin()
        self.assertEqual((identity['path'], identity['sha256'], identity['version']), (str(self.codex), new_sha, '1.1.0'))

    def test_repin_moves_the_pin_so_the_old_executable_is_refused(self):
        self.seed()
        self.install('1.1.0')
        self.repin_cli()
        self.install('1.0.0')    # back to the first bytes: now it is the one that differs
        self.assertEqual(refusal_code(self.pin).code, 'WORKER_BACKEND_CHANGED')

    def test_repin_needs_no_new_run_or_state_edit(self):
        before = self.seed()
        self.install('1.1.0')
        self.repin_cli()
        run = self.data()['runs']['run']
        self.assertEqual(list(self.data()['runs']), ['run'])
        self.assertEqual(run['status'], before['runs']['run']['status'])
        self.assertIsNone(run['active_attempt'])
        self.assertEqual(run['items'], before['runs']['run']['items'])
        self.assertIn('earlier', run['model_receipts'])    # nothing rewritten; the re-pin is one added receipt
        self.assertEqual(self.pin()['version'], '1.1.0')

    def test_unchanged_host_records_nothing(self):
        self.seed()
        result = self.repin_cli()
        self.assertEqual(result['status'], 'unchanged')
        self.assertNotIn('backend-repin:1', self.receipts())

    def test_refusal_names_the_repin_recovery_and_the_pairs(self):
        self.seed()
        self.install('1.1.0')
        data = self.data()
        error = refusal_code(self.pin)
        self.assertTrue(error.details['repinnable'])
        from workflow_lib.recovery import attach
        attached = attach('WORKER_BACKEND_CHANGED', error.details, {'root': str(self.root), 'binding_id': 'b1', 'revision': 1})
        entry = attached['recovery'][0]
        self.assertEqual(entry['argv'][:2], ['host', 'backend-repin'])
        self.assertIn(str(self.codex), entry['note'])
        self.assertIn('1.0.0', entry['note'])

    def test_reviewer_binding_can_repin_its_host(self):
        state = host_state(str(self.project))
        state['runs']['run']['review_packages'] = {'pkg': {'role': 'item', 'package_hash': 'pkg'}}
        state['runs']['run']['active_attempt'] = None
        apply_host_event(state, 'attach', attachment(str(self.project)))
        apply_host_event(state, 'attach', attachment(str(self.project), binding_id='review', session_id='rs', actor_id='reviewer',
                                                      role='item-reviewer', item_id='W1', package_hash='pkg'))
        state['runs']['run'].setdefault('model_receipts', {})['earlier'] = {'backend': self.pinned(), 'scope': {}}
        transact(self.root, 0, 'seed', {'kind': 'fixture', 'payload': state})
        self.install('1.1.0')
        result = self.cli('host', 'backend-repin', '--root', self.root, '--binding-id', 'review', '--revision', 1)
        self.assertEqual(result['status'], 'repinned')
        self.assertEqual(self.receipts()['backend-repin:1']['scope']['binding_id'], 'review')

    def test_active_native_worker_blocks_the_repin(self):
        state = self.seed()
        state['runs']['run'].setdefault('native_invocations', {})['running'] = {'status': 'running', 'scope': {'binding_id': 'b1'}}
        request = {'binding_id': 'b1', 'revision': 1, 'host': 'codex', 'path': 'p', 'previous': {'version': '1', 'sha256': 'a'},
                   'current': {'version': '2', 'sha256': 'b'}, 'identity': {'path': 'p', 'sha256': 'b', 'version': '2'}}
        with self.assertRaises(WorkflowError) as caught:
            apply_host_event(state, 'backend-repin', request)
        self.assertEqual(caught.exception.code, 'NATIVE_INVOCATION_ACTIVE')

    # -- what is never re-pinned ----------------------------------------------------------------------------------

    def test_changed_path_project_host_wrapper_or_bad_interpreter_not_repinned(self):
        self.seed()
        usr = SYSTEM
        cases, spied = {}, {}

        def attempt(name, path, expected):
            native_models._BACKEND_CACHE.clear()
            with patch.dict(os.environ, {'PATH': path}), patch.object(subprocess, 'Popen', wraps=subprocess.Popen) as spy:
                repinned = self.repin_attempt()
                refusal = refusal_code(self.pin)
            cases[name] = (repinned, refusal.code if refusal else None, expected)
            spied[name] = launched(spy, self.codex)

        other = self.install('1.1.0', self.base / 'elsewhere/codex')              # a different resolved path
        self.codex.unlink()
        attempt('path', str(other.parent) + usr, 'WORKER_BACKEND_CHANGED')
        self.install('1.0.0')
        for name, directory in (('project', self.project / 'bin'), ('control-root', self.root / 'bin')):   # inside a tree it judges
            inside = self.install('1.1.0', directory / 'codex')
            attempt(name, str(inside.parent) + os.pathsep + str(self.fake) + usr, 'NATIVE_UNAVAILABLE')
        repository = self.base / 'repository'
        apply_repository = self.install('1.1.0', repository / 'bin/codex')
        state = self.data()
        transact(self.root, read_host(self.root, binding_id='b1')['version'], 'register-repository',
                 {'kind': 'fixture', 'payload': {'repositories': {**state.get('repositories', {}), 'other': {'location': str(repository)}}}})
        attempt('registered-repository', str(apply_repository.parent) + os.pathsep + str(self.fake) + usr, 'NATIVE_UNAVAILABLE')
        for name, (repinned, code, expected) in cases.items():
            with self.subTest(case=name):
                self.assertIsNone(repinned)
                self.assertEqual(code, expected)
                self.assertEqual(spied[name], [], 'no host process starts for a case that is not re-pinned')
        self.assertNotIn('backend-repin:1', self.receipts())

    @unittest.skipIf(os.name == 'nt', 'Windows has no `#!` script or shell-wrapper hosts; its host is a native .exe')
    def test_shell_wrapper_and_script_interpreter_hosts_not_repinned(self):
        self.seed()
        self.codex.write_text('#!/bin/sh\nexec /bin/true "$@"\n', encoding='utf-8'); self.codex.chmod(0o755)   # a wrapper
        for name in ('wrapper', 'interpreter'):
            if name == 'interpreter':   # an interpreter that is itself a script, not a native executable
                script = self.base / 'interpreter-script'
                script.write_text('#!/bin/sh\nexit 0\n', encoding='utf-8'); script.chmod(0o755)
                self.codex.write_text('#!%s\nprint("codex-cli 1.1.0")\n' % script, encoding='utf-8')
            native_models._BACKEND_CACHE.clear()
            with self.subTest(case=name), patch.object(subprocess, 'Popen', wraps=subprocess.Popen) as spy:
                self.assertIsNone(self.repin_attempt())
                self.assertEqual(refusal_code(self.pin).code, 'NATIVE_UNAVAILABLE')
                self.assertEqual(launched(spy, self.codex), [])
        self.assertNotIn('backend-repin:1', self.receipts())

    def repin_attempt(self):
        data = self.data()
        binding = data['host_bindings']['b1']
        return repin_backend(self.root, data, binding)

    def test_no_host_process_starts_for_any_non_repin_case(self):
        self.seed()
        other = write_host(self.base / 'elsewhere/codex', '1.1.0')   # a changed path: resolved and hashed, never run
        self.codex.unlink()
        native_models._BACKEND_CACHE.clear()
        with patch.dict(os.environ, {'PATH': str(other.parent) + SYSTEM}), \
                patch.object(subprocess, 'Popen', wraps=subprocess.Popen) as spy:
            self.assertIsNone(self.repin_attempt())
        self.assertEqual(launched(spy, other), [])

    def test_same_version_new_sha_not_repinned(self):
        self.seed()
        write_host(self.codex, '1.0.0', salt='swapped')   # same version, different bytes
        native_models._BACKEND_CACHE.clear()
        self.assertNotEqual(sha(self.codex), self.pinned()['sha256'])
        # 1. The refusal cannot learn the version without starting a process, so it may offer the re-pin, but only
        #    for a genuine update.
        refused = refusal_code(self.pin)
        self.assertEqual(refused.code, 'WORKER_BACKEND_CHANGED')
        self.assertIs(refused.details['repinnable'], True)
        from workflow_lib.recovery import attach
        offered = attach('WORKER_BACKEND_CHANGED', refused.details, {'root': str(self.root), 'binding_id': 'b1', 'revision': 1})['recovery']
        self.assertEqual(offered[0]['argv'][:2], ['host', 'backend-repin'])
        self.assertIn('only if the host was genuinely updated', offered[0]['note'])
        # 2. The command probes the version and refuses the swap.
        self.assertIsNone(self.repin_attempt())
        error = self.repin_cli(ok=False)
        self.assertEqual(error['error'], 'WORKER_BACKEND_CHANGED')
        # 3. Its refusal never offers a re-pin again.
        self.assertIs(error['repinnable'], False)
        self.assertEqual(error['previous']['version'], error['current']['version'])
        self.assertTrue(error['recovery'])
        for entry in error['recovery']:
            self.assertNotIn('backend-repin', entry['argv'])
            self.assertNotIn('backend-repin', entry.get('then', []))
        self.assertNotIn('backend-repin:1', self.receipts())
        self.assertEqual(refusal_code(self.pin).code, 'WORKER_BACKEND_CHANGED')

    def test_unprobeable_new_version_not_repinned(self):
        self.seed()
        write_host(self.codex, '', broken=True)
        native_models._BACKEND_CACHE.clear()
        self.assertIsNone(self.repin_attempt())

    # -- fix round 1 ---------------------------------------------------------------------------------------------------

    def assert_no_repin_offered(self, error):
        self.assertEqual(error['error'], 'WORKER_BACKEND_CHANGED')
        self.assertIs(error['repinnable'], False)
        self.assertTrue(error['recovery'])
        for entry in error['recovery']:
            self.assertNotIn('backend-repin', entry['argv'])
            self.assertNotIn('backend-repin', entry.get('then') or [])
        self.assertNotIn('backend-repin:1', self.receipts())

    def test_unreadable_new_version_refusal_never_offers_the_repin(self):
        self.seed()
        write_host(self.codex, '', broken=True)     # the probe cannot read a version
        native_models._BACKEND_CACHE.clear()
        self.assertTrue(refusal_code(self.pin).details['repinnable'])   # the pre-process refusal cannot know
        self.assert_no_repin_offered(self.repin_cli(ok=False))

    def test_changed_launch_shape_refusal_never_offers_the_repin(self):
        prior = self.pinned()
        # POSIX pins a `#!` host as [interpreter, script]; Windows pins a native .exe with no `launch` at all. Either
        # way the prior then names a launch shape the current identity does not have.
        launch = prior.get('launch') or []
        shaped = {**prior, 'launch': [{'path': '/another/interpreter', 'sha256': 'e' * 64}, *launch[1:]]}
        self.seed(prior=shaped)
        self.install('1.1.0')
        self.assert_no_repin_offered(self.repin_cli(ok=False))

    def test_unreadable_pinned_version_refusal_never_offers_the_repin(self):
        prior = {k: v for k, v in self.pinned().items() if k != 'version'}
        self.seed(prior=prior)
        self.install('1.1.0')
        self.assert_no_repin_offered(self.repin_cli(ok=False))

    def test_repin_never_overwrites_an_occupied_receipt_id(self):
        taken = {'invocation_id': 'backend-repin:1', 'status': 'completed', 'scope': {}}
        state = self.seed(receipts={'backend-repin:1': taken})
        new = {**self.pinned(), 'sha256': 'c' * 64, 'version': '1.1.0'}
        request = {'binding_id': 'b1', 'revision': 1, 'host': 'codex', 'path': new['path'], 'receipt_id': 'backend-repin:1',
                   'previous': {'version': '1.0.0', 'sha256': self.pinned()['sha256']},
                   'current': {'version': '1.1.0', 'sha256': 'c' * 64}, 'identity': {k: new[k] for k in ('path', 'sha256', 'version')}}
        with self.assertRaises(WorkflowError):
            apply_host_event(state, 'backend-repin', request)
        self.assertEqual(state['runs']['run']['model_receipts']['backend-repin:1'], taken)
        # Without a named id the reducer takes the next free one and still never reuses an occupied one.
        apply_host_event(state, 'backend-repin', {k: v for k, v in request.items() if k != 'receipt_id'})
        receipts = state['runs']['run']['model_receipts']
        self.assertEqual(receipts['backend-repin:1'], taken)
        self.assertEqual(receipts['backend-repin:2']['kind'], 'backend-repin')

    def test_command_picks_the_next_free_receipt_id(self):
        taken = {'invocation_id': 'backend-repin:1', 'status': 'completed', 'scope': {}}
        self.seed(receipts={'backend-repin:1': taken})
        self.install('1.1.0')
        result = self.repin_cli()
        self.assertEqual(result['receipt_id'], 'backend-repin:2')
        receipts = self.receipts()
        self.assertEqual(receipts['backend-repin:1'], taken)
        self.assertEqual(receipts['backend-repin:2']['kind'], 'backend-repin')
        self.assertEqual(self.pin()['version'], '1.1.0')

    def test_model_receipt_refuses_the_reserved_repin_prefix(self):
        state = self.seed(active=True)
        with self.assertRaises(WorkflowError):
            apply_host_event(state, 'model-receipt', {'binding_id': 'b1', 'revision': 1, 'receipt': {
                'invocation_id': 'backend-repin:9', 'stage': 'implementation'}})
        self.assertNotIn('backend-repin:9', state['runs']['run']['model_receipts'])

    def test_superseded_repin_is_refused_without_retries(self):
        state = self.seed()
        new = {**self.pinned(), 'sha256': 'c' * 64, 'version': '1.1.0'}
        request = {'binding_id': 'b1', 'revision': 1, 'host': 'codex', 'path': new['path'],
                   'previous': {'version': '0.9.0', 'sha256': 'd' * 64},
                   'current': {'version': '1.1.0', 'sha256': 'c' * 64}, 'identity': {k: new[k] for k in ('path', 'sha256', 'version')}}
        with self.assertRaises(WorkflowError) as caught:
            apply_host_event(state, 'backend-repin', request)
        self.assertEqual(caught.exception.code, 'BACKEND_PIN_SUPERSEDED')   # not STALE_STATE, which the journal retries

    def test_active_attempt_assesses_the_host_before_refusing(self):
        self.seed(active=True)
        self.assertEqual(self.repin_cli()['status'], 'unchanged')                       # nothing changed: the no-op answer
        write_host(self.codex, '1.0.0', salt='swapped')                                  # a same-version swap: its own refusal
        native_models._BACKEND_CACHE.clear()
        with patch.object(subprocess, 'Popen', wraps=subprocess.Popen) as spy:
            error = self.repin_cli(ok=False)
        self.assertEqual(launched(spy, self.codex), [])
        self.assertEqual(error['error'], 'ATTEMPT_ACTIVE')                               # same-path sha change: still a candidate
        self.assertEqual(error['recovery'][0]['argv'][:2], ['run', 'abandon'])
        other = write_host(self.base / 'elsewhere/codex', '1.1.0')                       # a changed path: terminal
        self.codex.unlink()
        native_models._BACKEND_CACHE.clear()
        with patch.dict(os.environ, {'PATH': str(other.parent) + SYSTEM}):
            self.env = {**os.environ}
            error = self.repin_cli(ok=False)
        self.assert_no_repin_offered(error)

    def test_stale_revision_is_refused(self):
        self.seed()
        self.install('1.1.0')
        error = self.cli('host', 'backend-repin', '--root', self.root, '--binding-id', 'b1', '--revision', 2, ok=False)
        self.assertEqual(error['error'], 'STALE_BINDING')
        self.assertNotIn('backend-repin:1', self.receipts())

    def test_a_codex_repin_leaves_the_claude_pin_alone(self):
        from workflow_lib.backend_pin import pinned_backend
        from workflow_lib.native_runtime import require_stable_backend
        claude = {'path': '/fixture/bin/claude', 'sha256': 'f' * 64, 'version': '2.0.0', 'host': 'claude'}
        self.seed(receipts={'earlier-claude': {'backend': claude, 'scope': {}}})
        self.install('1.1.0')
        self.repin_cli()
        run = self.data()['runs']['run']
        self.assertEqual(pinned_backend(run, 'claude'), claude)
        self.assertEqual(pinned_backend(run, 'codex')['version'], '1.1.0')
        require_stable_backend(run, 'claude', {k: claude[k] for k in ('path', 'sha256')})
        with self.assertRaises(WorkflowError):
            require_stable_backend(run, 'claude', {'path': claude['path'], 'sha256': '0' * 64})

    def test_earlier_journal_replays_unchanged_through_the_reducers(self):
        # A pre-release journal (invocation receipts only) replays to the same state, and its pin is still the first.
        from workflow_lib import store
        from workflow_lib.native_runtime import require_stable_backend
        seeded = host_state(str(self.project))
        apply_host_event(seeded, 'attach', attachment(str(self.project)))
        seeded['runs']['run']['model_receipts'] = {'first': {'backend': self.pinned(), 'scope': {}},
                                                   'second': {'backend': self.pinned(), 'scope': {}}}
        events = [{'id': 'seed', 'kind': 'fixture', 'payload': seeded}]
        states = []
        for _ in range(2):
            state = store._empty()
            for event in events:
                store._apply_event(state, event)
            states.append(state)
        self.assertEqual(states[0]['data'], states[1]['data'])
        run = states[0]['data']['runs']['run']
        self.assertEqual(list(run['model_receipts']), ['first', 'second'])
        current = {k: v for k, v in self.pinned().items() if k not in ('version', 'host')}
        require_stable_backend(run, 'codex', current)
        with self.assertRaises(WorkflowError):
            require_stable_backend(run, 'codex', {**current, 'sha256': '0' * 64})

    def test_active_attempt_blocks_the_repin_and_recovery_is_abandon_then_retry(self):
        self.seed(active=True)
        self.install('1.1.0')
        error = self.repin_cli(ok=False)
        self.assertEqual(error['error'], 'ATTEMPT_ACTIVE')
        self.assertNotIn('backend-repin:1', self.receipts())
        abandon, = error['recovery']
        self.assertEqual(abandon['argv'][:2], ['run', 'abandon'])
        self.assertEqual(abandon['then'][:2], ['run', 'retry'])
        self.assertEqual(abandon['argv'][abandon['argv'].index('--attempt-id') + 1], 't')
        self.assertEqual(abandon['then'][abandon['then'].index('--item') + 1], 'W1')
        parser = __import__('run').build_parser()
        for argv in (abandon['argv'], abandon['then']):
            parser.parse_args(argv)

    # -- reducer and readers ---------------------------------------------------------------------------------------------

    def test_reducer_records_only_what_the_event_carries(self):
        state = self.seed()
        new = {**self.pinned(), 'sha256': 'c' * 64, 'version': '1.1.0'}
        request = {'binding_id': 'b1', 'revision': 1, 'host': 'codex', 'path': new['path'],
                   'previous': {'version': '1.0.0', 'sha256': self.pinned()['sha256']},
                   'current': {'version': '1.1.0', 'sha256': 'c' * 64}, 'identity': {k: new[k] for k in ('path', 'sha256', 'version')}}
        with patch.object(native_models, 'resolve_backend', side_effect=AssertionError('reducer resolved a host')), \
                patch.object(subprocess, 'Popen', side_effect=AssertionError('reducer started a process')):
            apply_host_event(state, 'backend-repin', request)
        self.assertEqual(state['runs']['run']['model_receipts']['backend-repin:1']['backend']['sha256'], 'c' * 64)
        # A second event built against the superseded pin is stale.
        with self.assertRaises(WorkflowError):
            apply_host_event(state, 'backend-repin', request)

    def test_repin_receipt_skipped_by_receipt_readers(self):
        self.seed()
        self.install('1.1.0')
        self.repin_cli()
        run = {**self.data()['runs']['run'], 'improvement_trace_enabled': True}
        self.assertEqual(run['model_receipts']['backend-repin:1']['kind'], 'backend-repin')
        from workflow_lib.improvement_traces import project_run_trace
        trace = project_run_trace({'data': {'runs': {'run': run}}}, 'run', False)
        self.assertNotIn('backend-repin:1', [row['invocation_id'] for row in trace['model_observations']])
        from workflow_lib.review_summary import summarize_review
        summary = summarize_review(run)
        self.assertNotIn('backend-repin:1', [row['invocation_id'] for row in summary['reviewer_models']])
        from workflow_lib.review_evidence import resolve_review_receipt
        self.assertEqual(resolve_review_receipt(run, {'invocation_ref': 'ref'}), {})

    def test_earlier_runs_replay_unchanged(self):
        # A run recorded before the re-pin existed: its receipts have no `kind`, and a changed host is refused as before.
        self.seed()
        self.install('1.1.0')
        error = refusal_code(self.pin)
        self.assertEqual(error.code, 'WORKER_BACKEND_CHANGED')
        for receipt in self.receipts().values():
            self.assertNotIn('kind', receipt)
        # Replaying the journal does not produce a re-pin.
        self.assertNotIn('backend-repin:1', self.receipts())


class AttemptRepinTests(unittest.TestCase):
    """`run next` and `run retry` re-pin an updated host before they issue an attempt (AUT-11)."""

    def setUp(self):
        from control_store_fixtures import historical_run
        from workflow_lib.specs import content_hash
        self.fake = Path(isolate_hosts(self))
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        base = Path(self.temp.name).resolve()
        self.repo, self.control = base / 'application', base / 'control'
        self.repo.mkdir()
        subprocess.run(['git', 'init', '-q', str(self.repo)], check=True)
        native_models._BACKEND_CACHE.clear(); self.addCleanup(native_models._BACKEND_CACHE.clear)
        self.codex = write_host(self.fake / 'codex', '1.0.0')
        spec = {'mode': 'new', 'requirements': [{'id': 'R1', 'text': 'Feature', 'acceptance_criteria': ['W1 target passes'],
                                                 'provenance': {'kind': 'authored'}}]}
        plan = {'spec_hash': content_hash(spec), 'work_items': [{'id': 'W1', 'kind': 'code', 'repo_id': 'app', 'requirement_ids': ['R1'],
                'dependencies': [], 'acceptance_criteria': [{'kind': 'code-test', 'text': 'W1 target passes'}]}]}
        transact(self.control, 0, 'seed', {'kind': 'fixture', 'payload': {'spec': spec,
                 'approval': {'confirmed': True, 'content_hash': content_hash(spec)}, 'plan': plan,
                 'plan_validation': {'valid': True, 'spec_hash': content_hash(spec)},
                 'repositories': {'app': {'location': str(self.repo)}}}})
        historical_run(self.control, 'flow')
        from workflow_lib.store import read_state
        data = read_state(self.control)['data']
        apply_host_event(data, 'attach', attachment(str(self.repo), run_id='flow'))
        identity = {**native_models.CodexBackend(str(self.repo)).executable_identity(), 'host': 'codex'}
        data['runs']['flow'].setdefault('model_receipts', {})['earlier'] = {'backend': identity, 'scope': {}}
        transact(self.control, read_state(self.control)['version'], 'bind-and-pin',
                 {'kind': 'fixture', 'payload': {'runs': data['runs'], 'host_bindings': data['host_bindings']}})
        self.env = {**os.environ, 'PYTHONDONTWRITEBYTECODE': '1'}

    def cli(self, *args, ok=True):
        result = subprocess.run([sys.executable, '-B', str(ENTRY), *map(str, args)], capture_output=True, text=True,
                                encoding='utf-8', env=self.env, cwd=tempfile.gettempdir())
        self.assertEqual(result.returncode, 0 if ok else 2, result.stdout + result.stderr)
        return json.loads(result.stdout)

    def run_state(self):
        from workflow_lib.store import read_state
        return read_state(self.control)

    def update_host(self, version='1.1.0'):
        write_host(self.codex, version)
        native_models._BACKEND_CACHE.clear()

    def main(self, *args):
        """The CLI in this process, so a Popen spy sees every host the command starts."""
        import contextlib
        import io
        import run as devflow_run
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            devflow_run.main([str(a) for a in args])
        return json.loads(out.getvalue())

    def first_attempt(self, command='next'):
        return self.main('run', command, '--root', self.control, '--run-id', 'flow', '--item', 'W1')['attempt_id']

    def abandon(self, token):
        self.main('run', 'abandon', '--root', self.control, '--run-id', 'flow', '--attempt-id', token)

    def receipts(self):
        return self.run_state()['data']['runs']['flow']['model_receipts']

    def test_retry_repins_an_updated_host_before_issuing_the_attempt(self):
        token = self.first_attempt()
        self.abandon(token)
        old_sha = sha(self.codex)
        self.update_host()
        with patch.object(subprocess, 'Popen', wraps=subprocess.Popen) as spy:
            retry = self.first_attempt('retry')
        self.assertNotEqual(retry, token)
        self.assertEqual([argv[1:] for argv in launched(spy, self.codex)], [['--version']])   # the one bounded probe
        state = self.run_state()
        receipt = state['data']['runs']['flow']['model_receipts']['backend-repin:1']
        self.assertEqual((receipt['previous']['version'], receipt['backend']['version']), ('1.0.0', '1.1.0'))
        self.assertEqual((receipt['previous']['sha256'], receipt['backend']['sha256']), (old_sha, sha(self.codex)))
        order = [event['kind'] for _, event in sorted(state['operations'].items(), key=lambda row: row[1]['sequence'])]
        self.assertLess(order.index('domain.host.backend-repin'), len(order) - 1 - order[::-1].index('run.attempt.issued'))

    def test_next_repins_an_updated_host_before_issuing_the_attempt(self):
        self.update_host()
        token = self.first_attempt('next')
        self.assertTrue(token)
        self.assertEqual(self.receipts()['backend-repin:1']['backend']['version'], '1.1.0')

    def test_next_with_an_unchanged_host_records_no_repin_and_starts_no_host(self):
        with patch.object(subprocess, 'Popen', wraps=subprocess.Popen) as spy:
            token = self.first_attempt()
        self.assertTrue(token)
        self.assertEqual(launched(spy, self.codex), [])
        self.assertNotIn('backend-repin:1', self.receipts())

    def assert_terminal_refusal(self, error):
        self.assertEqual(error['error'], 'WORKER_BACKEND_CHANGED')
        self.assertIs(error['repinnable'], False)
        self.assertEqual([entry['argv'][:2] for entry in error['recovery']], [['run', 'start']])
        for entry in error['recovery']:
            self.assertNotIn('backend-repin', entry['argv'])
            self.assertNotIn('abandon', entry['argv'])
            self.assertNotIn('retry', entry.get('then') or [])

    def test_retry_and_next_refuse_over_a_pin_that_cannot_be_repinned(self):
        token = self.first_attempt()
        self.abandon(token)
        cases = {'same-version swap': lambda: write_host(self.codex, '1.0.0', salt='swapped'),
                 'unreadable version': lambda: write_host(self.codex, '', broken=True)}
        for name, change in cases.items():
            change(); native_models._BACKEND_CACHE.clear()
            for command in ('retry', 'next'):
                with self.subTest(case=name, command=command):
                    error = self.cli('run', command, '--root', self.control, '--run-id', 'flow', '--item', 'W1', ok=False)
                    self.assert_terminal_refusal(error)
                    run = self.run_state()['data']['runs']['flow']
                    self.assertIsNone(run.get('active_attempt'))
                    self.assertEqual(len(run['items']['W1']['attempts']), 1)
                    self.assertNotIn('backend-repin:1', self.receipts())
            self.update_host('1.0.0')

    @unittest.skipIf(os.name == 'nt', 'Windows has no `#!` script or shell-wrapper hosts; its host is a native .exe')
    def test_next_still_issues_when_the_host_fails_an_identity_check(self):
        token = self.first_attempt()
        self.abandon(token)
        self.codex.write_text('#!/bin/sh\nexec /bin/true "$@"\n', encoding='utf-8'); self.codex.chmod(0o755)   # a wrapper
        native_models._BACKEND_CACHE.clear()
        with patch.object(subprocess, 'Popen', wraps=subprocess.Popen) as spy:
            retry = self.first_attempt('retry')   # the invocation refuses NATIVE_UNAVAILABLE; the attempt is not blocked
        self.assertNotEqual(retry, token)
        self.assertEqual(launched(spy, self.codex), [])
        self.assertNotIn('backend-repin:1', self.receipts())

    def test_a_same_version_swap_mid_attempt_ends_at_a_terminal_refusal(self):
        from workflow_lib.native_runtime import pin_backend, protected_roots
        from workflow_lib.recovery import attach
        token = self.first_attempt()
        write_host(self.codex, '1.0.0', salt='swapped'); native_models._BACKEND_CACHE.clear()
        data = self.run_state()['data']
        run = data['runs']['flow']
        refused = refusal_code(lambda: pin_backend(native_models.CodexBackend(str(self.repo)), run, 'codex',
                                                   protected_roots(self.control, data, run)))
        entries = attach('WORKER_BACKEND_CHANGED', refused.details, {'root': str(self.control), 'run_id': 'flow'})['recovery']
        abandon, = entries                                  # the refusal before any process cannot tell a swap from an update
        self.main(*abandon['argv'])
        error = self.cli(*abandon['then'], ok=False)        # run retry: assessed, refused, no new attempt
        self.assert_terminal_refusal(error)
        run = self.run_state()['data']['runs']['flow']
        self.assertIsNone(run.get('active_attempt'))
        self.assertEqual([a['token'] for a in run['items']['W1']['attempts']], [token])

    def test_mid_attempt_change_recovers_by_abandon_then_retry_with_the_new_identity(self):
        from workflow_lib.native_runtime import pin_backend, protected_roots
        from workflow_lib.recovery import attach
        token = self.first_attempt()
        self.update_host()
        data = self.run_state()['data']
        run = data['runs']['flow']
        refused = refusal_code(lambda: pin_backend(native_models.CodexBackend(str(self.repo)), run, 'codex',
                                                   protected_roots(self.control, data, run)))
        self.assertEqual(refused.code, 'WORKER_BACKEND_CHANGED')
        context = {'root': str(self.control), 'run_id': 'flow', 'binding_id': 'b1', 'revision': 1}
        entries = attach('WORKER_BACKEND_CHANGED', refused.details, context)['recovery']
        abandon, = entries
        self.assertEqual(abandon['argv'][:2], ['run', 'abandon'])
        self.assertEqual(abandon['argv'][abandon['argv'].index('--attempt-id') + 1], token)
        self.assertEqual(abandon['then'][:2], ['run', 'retry'])
        import run as devflow_run
        parser = devflow_run.build_parser()
        for argv in (abandon['argv'], abandon['then']):
            parser.parse_args(argv)
        # The command refuses inside the attempt with the same sequence.
        error = self.cli('host', 'backend-repin', '--root', self.control, '--binding-id', 'b1', '--revision', 1, ok=False)
        self.assertEqual(error['error'], 'ATTEMPT_ACTIVE')
        self.assertEqual([entry['argv'] for entry in error['recovery']], [abandon['argv']])
        self.assertNotIn('backend-repin:1', self.receipts())
        # Follow it: abandon, then retry is admitted with the new identity.
        self.main(*abandon['argv'])
        retried = self.main(*abandon['then'])
        self.assertNotEqual(retried['attempt_id'], token)
        self.assertEqual(self.receipts()['backend-repin:1']['backend']['version'], '1.1.0')
        data = self.run_state()['data']
        run = data['runs']['flow']
        identity = pin_backend(native_models.CodexBackend(str(self.repo)), run, 'codex', protected_roots(self.control, data, run))
        self.assertEqual(identity['version'], '1.1.0')


if __name__ == '__main__':
    unittest.main()
