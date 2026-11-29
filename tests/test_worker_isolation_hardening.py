import hashlib
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/workflow/scripts'))
from test_hosts import host_state, attachment
from workflow_lib.hosts import apply_host_event
from workflow_lib.store import WorkflowError
from platform_runners import abs_path, make_runner

RESOLVED = {'provider': 'anthropic', 'model': 'claude-fixture', 'effort': 'medium'}
OK = json.dumps({'session_id': 's', 'result': 'done', 'modelUsage': {'claude-fixture': {}}})
IDENTITY = {'path': '/opt/claude', 'sha256': 'a' * 64, 'version': '1.2.3'}
# The resolved host for tests that double the CLI at the run_bounded boundary.
FIXTURE_LAUNCH = patch('workflow_lib.native_models.resolve_backend',
                       lambda host, project, environment=None: {'argv': [abs_path('/fixture/' + host)], 'identity': {'path': abs_path('/fixture/' + host), 'sha256': '0' * 64}})


def rule_path(path):
    """A path as a Claude Code permission rule spells it after `//`: forward slashes on every OS (Windows too)."""
    return os.path.realpath(path).replace('\\', '/').lstrip('/')


def documented_rule_path(path):
    """Claude Code's documented Windows form after `//` (`C:\\Users\\a` -> `c/Users/a`), or None off Windows.

    The exact spelling is pinned by literal strings in test_documented_windows_form_is_added_for_drive_paths."""
    drive, rest = os.path.splitdrive(os.path.realpath(path))
    if os.name != 'nt' or len(drive) != 2:
        return None
    return drive[0].lower() + rest.replace('\\', '/').rstrip('/')


HOSTILE = {'PATH': '/bin', 'HOME': '/home/x', 'LANG': 'C', 'GITHUB_TOKEN': 'secret', 'AWS_SECRET_ACCESS_KEY': 'x',
           'CLAUDE_CODE_EFFORT_LEVEL': 'low', 'CLAUDE_CODE_SUBAGENT_MODEL': 'm', 'CLAUDE_CODE_SUBAGENT_MODEL_FORCE': '1'}


def launch(access='read-only', prompt='Return a bounded review.', environment=None, stdout=OK, **kwargs):
    from workflow_lib.native_models import ClaudeBackend
    result = Mock(returncode=0, stdout=stdout, stderr='')
    with patch.dict(os.environ, {**HOSTILE, **(environment or {})}, clear=True), \
            patch('workflow_lib.native_models.run_bounded', return_value=result) as runner, FIXTURE_LAUNCH:
        backend = ClaudeBackend(tempfile.gettempdir())
        output = backend.invoke(RESOLVED, prompt, 'actor', access, 30, **kwargs)
    return runner, output


class WorkerIsolationTests(unittest.TestCase):
    def test_claude_argv_restricted(self):
        argv = launch('workspace-write')[0].call_args.args[0]
        self.assertEqual(argv[argv.index('--setting-sources') + 1], '')
        settings = json.loads(argv[argv.index('--settings') + 1])
        self.assertIs(settings['disableAllHooks'], True)
        self.assertNotIn('--allowedTools', argv)
        rules = json.dumps(settings['permissions'])
        self.assertNotIn('./**', rules)
        self.assertIn(rule_path(tempfile.gettempdir()), rules)
        if documented_rule_path(tempfile.gettempdir()):   # Windows: Claude Code's documented POSIX-normalised form too
            for tool in ('Read', 'Edit', 'Write'):
                self.assertIn('%s(//%s/**)' % (tool, documented_rule_path(tempfile.gettempdir())), settings['permissions']['allow'])
        self.assertEqual(settings['permissions']['defaultMode'], 'dontAsk')
        self.assertEqual(settings['permissions']['additionalDirectories'], [])
        self.assertTrue(all(rule.startswith(('Read(//', 'Edit(//', 'Write(//')) for rule in settings['permissions']['allow']))

    def test_prompt_on_stdin_not_argv(self):
        runner, _ = launch(prompt='SECRET-PROMPT')
        argv = runner.call_args.args[0]
        self.assertNotIn('SECRET-PROMPT', ' '.join(argv))
        self.assertIn('-p', argv)
        self.assertEqual(runner.call_args.kwargs['input'], b'SECRET-PROMPT')

    def test_multi_model_usage_observes_the_requested_model(self):
        # Ruling R27: a helper model beside the requested one does not hide the requested model.
        usage = json.dumps({'session_id': 's', 'result': 'done',
                            'modelUsage': {'claude-haiku-helper': {}, 'claude-fixture': {}}})
        self.assertEqual(launch(stdout=usage)[1]['observed']['model'], 'claude-fixture')

    def test_multi_model_usage_without_the_requested_model_fails_closed(self):
        usage = json.dumps({'session_id': 's', 'result': 'done', 'modelUsage': {'claude-a': {}, 'claude-b': {}}})
        self.assertIsNone(launch(stdout=usage)[1]['observed']['model'])

    def test_worker_env_minimal(self):
        env = launch()[0].call_args.kwargs['env']
        self.assertEqual(set(env), {'PATH', 'HOME', 'LANG', 'CLAUDE_CODE_EFFORT_LEVEL',
                                    'CLAUDE_CODE_SUBAGENT_MODEL', 'CLAUDE_CODE_SUBAGENT_MODEL_FORCE'})
        self.assertNotIn('GITHUB_TOKEN', env)

    def test_worker_env_passes_claude_auth_config_and_network_names(self):
        # Ruling R25: Claude needs its config, API auth, endpoint, proxy and CA settings when set.
        names = {'CLAUDE_CONFIG_DIR', 'ANTHROPIC_API_KEY', 'ANTHROPIC_AUTH_TOKEN', 'ANTHROPIC_BASE_URL',
                 'HTTPS_PROXY', 'HTTP_PROXY', 'NO_PROXY', 'https_proxy', 'http_proxy', 'no_proxy',
                 'NODE_EXTRA_CA_CERTS', 'SSL_CERT_FILE'}
        env = launch(environment={name: 'v' for name in names})[0].call_args.kwargs['env']
        self.assertEqual(set(env), {'PATH', 'HOME', 'LANG', 'CLAUDE_CODE_EFFORT_LEVEL',
                                    'CLAUDE_CODE_SUBAGENT_MODEL', 'CLAUDE_CODE_SUBAGENT_MODEL_FORCE', *names})

    def test_worker_env_never_passes_github_tokens(self):
        env = launch(environment={'GH_TOKEN': 'gh', 'ANTHROPIC_API_KEY': 'k'})[0].call_args.kwargs['env']
        self.assertIn('ANTHROPIC_API_KEY', env)
        self.assertNotIn('GITHUB_TOKEN', env)
        self.assertNotIn('GH_TOKEN', env)

    def test_write_worker_has_no_bash_without_allowlist(self):
        argv = launch('workspace-write')[0].call_args.args[0]
        self.assertNotIn('Bash', argv[argv.index('--tools') + 1].split(','))
        argv = launch('workspace-write', bash_allowlist=['git status'])[0].call_args.args[0]
        self.assertIn('Bash', argv[argv.index('--tools') + 1].split(','))
        self.assertEqual(argv[argv.index('--allowedTools') + 1], 'Bash(git status)')

    def test_receipt_records_backend_identity(self):
        from workflow_lib import native_models
        from workflow_lib.native_models import ClaudeBackend
        with tempfile.TemporaryDirectory() as temp:
            native = os.path.realpath(sys.executable)
            if os.name == 'nt':
                # Windows runs a native executable, never a `#!` script: the host is the console launcher `.exe`.
                exe = make_runner(Path(temp) / 'bin', 'claude')
            else:
                exe = Path(temp) / 'claude'
                # A native interpreter, not a shell: a shell-wrapper host is refused (ruling R42).
                exe.write_bytes(b'#!' + native.encode() + b'\nprint("1.2.3")\n'); exe.chmod(0o755)
            with patch('workflow_lib.native_models.find_executable', return_value=str(exe)), \
                    patch('workflow_lib.native_models._cli_version', return_value='1.2.3'):
                native_models._BACKEND_CACHE.clear()
                # The project is a sibling: a host inside the project is refused (ruling R40).
                identity = ClaudeBackend(str(Path(temp) / 'project')).executable_identity()
            expected = {'path': str(exe.resolve()), 'sha256': hashlib.sha256(exe.read_bytes()).hexdigest(), 'version': '1.2.3'}
            if os.name != 'nt':
                # The `#!` interpreter and the script are the launched files (ruling R41); a native `.exe` is its own launch.
                with open(native, 'rb') as handle: native_sha = hashlib.sha256(handle.read()).hexdigest()
                expected['launch'] = [{'path': native, 'sha256': native_sha}, {'path': expected['path'], 'sha256': expected['sha256']}]
        self.assertEqual(identity, expected)
        state = host_state(); apply_host_event(state, 'attach', attachment())
        apply_host_event(state, 'native-start', {'binding_id': 'b1', 'revision': 1, 'invocation_id': 'n', 'stage': 'implementation', 'decision': {'status': 'allow', 'mode': 'advisory', 'resolved': {'model': 'candidate', 'effort': 'medium'}}, 'request_hash': 'r', 'policy_revision': 0})
        apply_host_event(state, 'native-finish', {'binding_id': 'b1', 'revision': 1, 'invocation_id': 'n', 'result': {'status': 'completed', 'backend': IDENTITY}})
        self.assertEqual(state['runs']['run']['model_receipts']['n']['backend'], IDENTITY)

    def test_changed_backend_refused(self):
        from workflow_lib.native_runtime import require_stable_backend
        run = {'model_receipts': {'n': {'backend': IDENTITY, 'scope': {'binding_id': 'b1'}}}}
        require_stable_backend(run, 'claude', dict(IDENTITY))
        with self.assertRaises(WorkflowError) as caught:
            require_stable_backend(run, 'claude', {**IDENTITY, 'sha256': 'b' * 64})
        self.assertEqual(caught.exception.code, 'WORKER_BACKEND_CHANGED')

    def test_codex_sandbox_unchanged(self):
        from workflow_lib.native_models import CodexBackend
        rpc = Mock(); rpc.request.return_value = {'thread': {'id': 't'}}
        for access, sandbox in (('read-only', 'read-only'), ('workspace-write', 'workspace-write')):
            CodexBackend(tempfile.gettempdir(), rpc=rpc).configure(RESOLVED, 'brief', access)
            params = rpc.request.call_args.args[1]
            self.assertEqual((params['approvalPolicy'], params['sandbox']), ('never', sandbox))

    def test_capability_probe_requires_isolation_flags(self):
        from workflow_lib.native_models import ClaudeBackend
        base = '--agents --agent --model --effort --tools --output-format --strict-mcp-config '
        def probe(extra):
            with patch('workflow_lib.native_models.run_bounded', return_value=Mock(returncode=0, stdout=base + extra, stderr='')), \
                    patch('workflow_lib.native_models._cli_version', return_value='1'), FIXTURE_LAUNCH:
                return ClaudeBackend('.').discover()['capabilities']['configure']
        self.assertFalse(probe(''))
        self.assertTrue(probe('--setting-sources --settings --disable-slash-commands'))

    def test_read_scope_covers_required_review_input_only(self):
        with tempfile.TemporaryDirectory() as temp:
            control = Path(temp, 'control'); other = Path(temp, 'other'); control.mkdir(); other.mkdir()
            runner, _ = launch('workspace-write', read_roots=[str(control / 'context-artifacts'), str(other)])
        argv = runner.call_args.args[0]
        allow = json.loads(argv[argv.index('--settings') + 1])['permissions']['allow']
        control_root = rule_path(control)
        other_root = rule_path(other)
        project = rule_path(tempfile.gettempdir())
        self.assertIn('Read(//%s/context-artifacts/**)' % control_root, allow)
        self.assertIn('Read(//%s/**)' % other_root, allow)
        writes = [rule for rule in allow if rule.startswith(('Edit(', 'Write('))]
        expected = ['Edit(//%s/**)' % project, 'Write(//%s/**)' % project]
        documented = {name: documented_rule_path(path) for name, path in
                      (('control', control), ('other', other), ('project', tempfile.gettempdir()))}
        if documented['project']:   # Windows: each rule also in Claude Code's documented POSIX-normalised form
            expected += ['Edit(//%s/**)' % documented['project'], 'Write(//%s/**)' % documented['project']]
            self.assertIn('Read(//%s/context-artifacts/**)' % documented['control'], allow)
            self.assertIn('Read(//%s/**)' % documented['other'], allow)
            self.assertNotIn('Read(//%s/**)' % documented['control'], allow)
        self.assertEqual(sorted(writes), sorted(expected))
        self.assertNotIn('Read(//%s/**)' % control_root, allow)

    def test_documented_windows_form_is_added_for_drive_paths(self):
        # Claude Code matches Windows paths in POSIX form: C:\Users\alice becomes /c/Users/alice (rules use //c/...).
        from workflow_lib.native_models import _path_rules_for
        self.assertEqual(_path_rules_for('Read', 'C:\\Users\\a\\Temp'),
                         ['Read(//C:/Users/a/Temp/**)', 'Read(//c/Users/a/Temp/**)'])
        self.assertEqual(_path_rules_for('Edit', 'D:\\Work'), ['Edit(//D:/Work/**)', 'Edit(//d/Work/**)'])
        self.assertEqual(_path_rules_for('Read', 'C:\\'), ['Read(//C://**)', 'Read(//c/**)'])
        # A POSIX path: exactly the one rule it always had.
        self.assertEqual(_path_rules_for('Read', '/tmp/project'), ['Read(//tmp/project/**)'])
        self.assertEqual(_path_rules_for('Write', '/c/Users/a'), ['Write(//c/Users/a/**)'])
        # A UNC path has no drive letter: only the existing form.
        self.assertEqual(_path_rules_for('Read', '\\\\server\\share\\dir'), ['Read(//server/share/dir/**)'])

    def test_probes_use_the_worker_environment(self):
        from workflow_lib import native_models
        from workflow_lib.native_models import ClaudeBackend, _cli_version
        native_models._BACKEND_CACHE.clear()  # a memoised version would skip the --version probe under test
        ok = Mock(returncode=0, stdout=json.dumps({'loggedIn': True}), stderr='')
        with patch.dict(os.environ, HOSTILE, clear=True), \
                patch('workflow_lib.native_models.run_bounded', return_value=ok) as runner, FIXTURE_LAUNCH:
            backend = ClaudeBackend('.')
            backend.identity(); backend.discover(); _cli_version([abs_path('/fixture/claude')], '.')
        self.assertGreaterEqual(runner.call_count, 4)
        for call in runner.call_args_list:
            self.assertNotIn('GITHUB_TOKEN', call.kwargs.get('env', HOSTILE))
            self.assertIn('env', call.kwargs)

    def test_claude_workers_and_probes_receive_user(self):
        # Wave J: on macOS the Claude CLI finds its claude.ai keychain login through USER; without it every
        # Claude worker is "Not logged in". USER is a Claude worker name only.
        from workflow_lib import native_models
        from workflow_lib.native_models import ClaudeBackend, codex_environment, worker_environment, host_environment
        from workflow_lib.subprocess_env import BASE_NAMES, WORKER_BASE_NAMES, WORKER_CODEX_NAMES, gate_env, minimal_env
        env = launch(environment={'USER': 'fixture-user'})[0].call_args.kwargs['env']
        self.assertEqual(env.get('USER'), 'fixture-user')
        native_models._BACKEND_CACHE.clear()  # a memoised version would skip the --version probe
        ok = Mock(returncode=0, stdout=json.dumps({'loggedIn': True}), stderr='')
        with patch.dict(os.environ, {**HOSTILE, 'USER': 'fixture-user'}, clear=True), \
                patch('workflow_lib.native_models.run_bounded', return_value=ok) as runner, FIXTURE_LAUNCH:
            backend = ClaudeBackend('.')
            backend.identity(); backend.discover(); backend.executable_identity()
            self.assertEqual(worker_environment().get('USER'), 'fixture-user')
            self.assertEqual(host_environment('claude').get('USER'), 'fixture-user')
            self.assertNotIn('USER', codex_environment())
            self.assertNotIn('USER', host_environment('codex'))
            self.assertNotIn('USER', minimal_env())
            self.assertNotIn('USER', gate_env())
        self.assertEqual([call.args[0][1:] for call in runner.call_args_list],
                         [['auth', 'status', '--json'], ['--help'], ['--version']])
        for call in runner.call_args_list:
            self.assertEqual(call.kwargs['env'].get('USER'), 'fixture-user', call.args[0])
        for names in (WORKER_BASE_NAMES, WORKER_CODEX_NAMES, BASE_NAMES):
            self.assertNotIn('USER', names)

    def test_codex_version_probe_uses_the_codex_environment(self):
        # Wave J: the shared --version probe runs under the host's own environment, so Codex never receives
        # USER (or Claude's names).
        from workflow_lib import native_models
        from workflow_lib.native_models import CodexBackend, codex_environment
        native_models._BACKEND_CACHE.clear()
        ok = Mock(returncode=0, stdout='codex-cli 1.2.3\n', stderr='')
        planted = {**HOSTILE, 'USER': 'fixture-user', 'ANTHROPIC_API_KEY': 'k', 'CODEX_HOME': '/c', 'TMPDIR': '/t'}
        with patch.dict(os.environ, planted, clear=True), \
                patch('workflow_lib.native_models.run_bounded', return_value=ok) as runner, FIXTURE_LAUNCH:
            identity = CodexBackend('.').executable_identity()
            expected = codex_environment()
        self.assertEqual(identity['version'], '1.2.3')
        self.assertEqual(runner.call_args.args[0], [abs_path('/fixture/codex'), '--version'])
        env = runner.call_args.kwargs['env']
        self.assertEqual(env, expected)
        self.assertNotIn('USER', env)
        self.assertNotIn('ANTHROPIC_API_KEY', env)

    def test_runtime_refuses_changed_backend_before_launch_and_records_it(self):
        from workflow_lib.native_runtime import invoke
        from workflow_lib.store import transact, read_state
        state = host_state(); apply_host_event(state, 'attach', attachment())
        apply_host_event(state, 'model-override', {'binding_id': 'b1', 'revision': 1, 'pin': 'candidate', 'allow_unvalidated': True})
        state['runs']['run'].setdefault('model_receipts', {})['earlier'] = {'backend': {**IDENTITY, 'host': 'codex'}}
        backend = Mock()
        backend.identity.return_value = {'account_key': 'account', 'cacheable': True}
        backend.discover.return_value = {'capabilities': {'configure': True, 'observe': True, 'models': ['candidate'], 'efforts': ['medium'], 'model_efforts': {'candidate': ['medium']}}, 'discovery': {'models': {'candidate': 'available'}}}
        backend.configure.return_value = {'observed': {'provider': 'openai', 'model': 'candidate', 'effort': 'medium'}, 'observation_source': 'host-effective-configuration', 'invocation_ref': 'codex://actual'}
        backend.invoke.return_value = {'status': 'completed', 'observed': {'provider': 'openai', 'model': 'candidate', 'effort': 'medium'}, 'observation_source': 'host-effective-configuration', 'invocation_ref': 'codex://actual', 'output': 'ok'}
        backend.executable_identity.return_value = {**IDENTITY, 'sha256': 'c' * 64}
        request = {'binding_id': 'b1', 'revision': 1, 'invocation_id': 'work', 'stage': 'implementation', 'prompt': 'Do bounded work.'}
        with tempfile.TemporaryDirectory() as temp, patch('workflow_lib.native_runtime.CodexBackend', return_value=backend):
            root = Path(temp); transact(root, 0, 'seed', {'kind': 'fixture', 'payload': state})
            with self.assertRaises(WorkflowError) as caught:
                invoke(root, request, 'first')
            self.assertEqual(caught.exception.code, 'WORKER_BACKEND_CHANGED')
            backend.invoke.assert_not_called()
        backend.executable_identity.return_value = dict(IDENTITY)
        with tempfile.TemporaryDirectory() as temp, patch('workflow_lib.native_runtime.CodexBackend', return_value=backend):
            root = Path(temp); transact(root, 0, 'seed', {'kind': 'fixture', 'payload': state})
            result = invoke(root, request, 'second')
            backend.invoke.assert_called_once()
            receipt = read_state(root)['data']['runs']['run']['model_receipts']['work']
            self.assertEqual(receipt['backend'], {**IDENTITY, 'host': 'codex'})
            self.assertEqual(result['status'], 'allow')


if __name__ == '__main__':
    unittest.main()
