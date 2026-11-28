"""Codex finding 2: the backend that is identified is the backend that is launched.

Stub executables in temporary directories stand in for the host CLIs; the real
`claude` and `codex` are never run.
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
from test_hosts import host_state, attachment
from workflow_lib import native_executables, native_models
from workflow_lib.hosts import apply_host_event
from workflow_lib.store import WorkflowError, transact

RESOLVED = {'provider': 'anthropic', 'model': 'claude-fixture', 'effort': 'medium'}
OK = json.dumps({'session_id': 's', 'result': 'done', 'modelUsage': {'claude-fixture': {}}})


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


# A native interpreter outside every fixture tree: a `#!` host must name one, not a shell (ruling R42).
NATIVE = os.path.realpath(sys.executable)


def stub(path, version, label, reads_stdin=True):
    # The Codex stub exits at once, so an app-server started against it fails fast instead of waiting.
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('#!%s\nimport sys\nif sys.argv[1:2] == ["--version"]:\n    print("%s %s"); sys.exit(0)\n'
                    '%sprint(%r)\n' % (NATIVE, label, version, 'sys.stdin.read()\n' if reads_stdin else '', OK), encoding='utf-8')
    path.chmod(0o755)
    return path


def launched(spy, path):
    return [call.args[0] for call in spy.call_args_list
            if call.args and isinstance(call.args[0], (list, tuple)) and call.args[0]
            and os.path.basename(str(call.args[0][0])) == os.path.basename(str(path))]


@unittest.skipIf(os.name == 'nt', 'POSIX relative PATH fixture')
class RelativePathBindingTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        base = Path(self.temp.name).resolve()
        self.controller, self.project = base / 'controller', base / 'project'
        self.controller_copy = stub(self.controller / 'bin/claude', '1.0', 'CONTROLLER')
        self.project_copy = stub(self.project / 'bin/claude', '5.5', 'PROJECT')
        self.trusted_copy = stub(base / 'trusted/bin/claude', '9.9', 'TRUSTED')
        cwd = os.getcwd(); os.chdir(self.controller); self.addCleanup(os.chdir, cwd)
        native_models._BACKEND_CACHE.clear(); self.addCleanup(native_models._BACKEND_CACHE.clear)

    def test_relative_entry_is_skipped_and_the_absolute_one_supplies_identity_version_and_launch(self):
        # The relative `bin` entry is skipped (ruling R39), so neither the controller's copy nor the
        # project's copy is used; the absolute entry, outside the project (R40), supplies identity and launch.
        with patch.dict(os.environ, {'PATH': os.pathsep.join(['bin', str(self.trusted_copy.parent), '/usr/bin:/bin'])}):
            backend = native_models.ClaudeBackend(str(self.project))
            identity = backend.executable_identity()
            self.assertEqual(identity['path'], str(self.trusted_copy))
            self.assertEqual(identity['sha256'], sha(self.trusted_copy))
            self.assertEqual(identity['version'], '9.9')
            with patch.object(subprocess, 'Popen', wraps=subprocess.Popen) as spy:
                output = backend.invoke(RESOLVED, 'Return a bounded review.', 'actor', 'read-only', 30)
        self.assertEqual(output['status'], 'completed')
        argvs = launched(spy, self.trusted_copy)
        self.assertEqual([argv[0] for argv in argvs], [identity['path']])
        self.assertIn('-p', argvs[0])


@unittest.skipIf(os.name == 'nt', 'POSIX stub executable')
class CodexCheckedBeforeAppServerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        base = Path(self.temp.name).resolve()
        self.project = base / 'project'; self.project.mkdir()
        self.codex = stub(base / 'bin/codex', '1.0.0', 'codex-cli', reads_stdin=False)
        self.path = str(self.codex.parent) + os.pathsep + '/usr/bin:/bin'
        native_models._BACKEND_CACHE.clear(); self.addCleanup(native_models._BACKEND_CACHE.clear)

    def test_changed_codex_refused_before_any_process_starts(self):
        from workflow_lib.native_runtime import invoke
        state = host_state(str(self.project)); apply_host_event(state, 'attach', attachment(str(self.project)))
        apply_host_event(state, 'model-override', {'binding_id': 'b1', 'revision': 1, 'pin': 'candidate', 'allow_unvalidated': True})
        state['runs']['run'].setdefault('model_receipts', {})['earlier'] = {'backend': {
            'path': str(self.codex), 'sha256': 'b' * 64, 'version': '1.0.0', 'host': 'codex'}}
        request = {'binding_id': 'b1', 'revision': 1, 'invocation_id': 'work', 'stage': 'implementation', 'prompt': 'Do bounded work.'}
        with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ, {'PATH': self.path}), \
                patch.object(subprocess, 'Popen', wraps=subprocess.Popen) as spy:
            root = Path(temp); transact(root, 0, 'seed', {'kind': 'fixture', 'payload': state})
            with self.assertRaises(WorkflowError) as caught:
                invoke(root, request, 'first')
        self.assertEqual(caught.exception.code, 'WORKER_BACKEND_CHANGED')
        self.assertEqual(launched(spy, self.codex), [], 'neither --version nor the app-server may run')

    def test_app_server_starts_from_the_identified_file(self):
        with patch.dict(os.environ, {'PATH': self.path}), patch.object(native_models, 'RPC') as rpc:
            rpc.return_value.request.return_value = {'account': {'email': 'fixture@example.invalid'}}
            backend = native_models.CodexBackend(str(self.project))
            self.assertEqual(rpc.call_count, 0, 'constructing the backend must not start the app-server')
            identity = backend.executable_identity()
            self.assertEqual(rpc.call_count, 0, 'identifying the executable must not start the app-server')
            backend.identity()
        self.assertEqual(identity['path'], str(self.codex))
        self.assertEqual(rpc.call_count, 1)
        self.assertEqual(rpc.call_args.args[1], [identity['path'], 'app-server'])


CMD_SHIM = r'''@ECHO off
GOTO start
:find_dp0
SET dp0=%~dp0
EXIT /b
:start
SETLOCAL
CALL :find_dp0

IF EXIST "%dp0%\node.exe" (
  SET "_prog=%dp0%\node.exe"
) ELSE (
  SET "_prog=node"
  SET PATHEXT=%PATHEXT:;.JS;=;%
)

endLocal & goto #_undefined_# 2>NUL || title %COMSPEC% & "%_prog%"  "%dp0%\node_modules\@anthropic-ai\claude-code\cli.js" %*
'''

PS1_SHIM = r'''#!/usr/bin/env pwsh
$basedir=Split-Path $MyInvocation.MyCommand.Definition -Parent

$exe=""
if ($PSVersionTable.PSVersion -lt "6.0" -or $IsWindows) {
  $exe=".exe"
}
$ret=0
if (Test-Path "$basedir/node$exe") {
  if ($MyInvocation.ExpectingInput) {
    $input | & "$basedir/node$exe"  "$basedir/node_modules/@anthropic-ai/claude-code/cli.js" $args
  } else {
    & "$basedir/node$exe"  "$basedir/node_modules/@anthropic-ai/claude-code/cli.js" $args
  }
  $ret=$LASTEXITCODE
} else {
  if ($MyInvocation.ExpectingInput) {
    $input | & "node$exe"  "$basedir/node_modules/@anthropic-ai/claude-code/cli.js" $args
  } else {
    & "node$exe"  "$basedir/node_modules/@anthropic-ai/claude-code/cli.js" $args
  }
  $ret=$LASTEXITCODE
}
exit $ret
'''


class NpmShimIdentityTests(unittest.TestCase):
    """Windows npm shims, parsed statically from fixture files on any OS."""
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.prefix = Path(self.temp.name).resolve()
        package = self.prefix / 'node_modules/@anthropic-ai/claude-code'; package.mkdir(parents=True)
        self.entry = package / 'cli.js'; self.entry.write_text('console.log("fixture")', encoding='utf-8')
        (package / 'package.json').write_text(json.dumps({'name': '@anthropic-ai/claude-code', 'bin': {'claude': 'cli.js'}}), encoding='utf-8')
        self.node = self.prefix / 'node.exe'; self.node.write_bytes(b'fixture node executable')
        native_models._BACKEND_CACHE.clear(); self.addCleanup(native_models._BACKEND_CACHE.clear)

    def shim(self, name, text):
        path = self.prefix / name; path.write_text(text, encoding='utf-8'); return path

    def parser(self):
        self.assertTrue(hasattr(native_executables, 'npm_shim_target'), 'npm shims must be parsed statically')
        return native_executables.npm_shim_target

    def describe(self, shim):
        self.assertTrue(hasattr(native_models, 'launch_identity'), 'launch identity must cover the npm launch chain')
        return native_models.launch_identity('claude', shim, platform_name='nt', path_value=str(self.prefix))

    def test_standard_cmd_and_ps1_shims_name_their_package_entry(self):
        parse = self.parser()
        self.assertEqual(parse(self.shim('claude.cmd', CMD_SHIM)), self.entry)
        self.assertEqual(parse(self.shim('claude.ps1', PS1_SHIM)), self.entry)

    def test_unrecognized_missing_or_escaping_shim_targets_are_not_determined(self):
        parse = self.parser()
        self.assertIsNone(parse(self.shim('claude.cmd', '@echo UNSAFE_SHIM_MUST_NOT_EXECUTE\n')))
        outside = self.prefix.parent / 'outside.js'; outside.write_text('x', encoding='utf-8'); self.addCleanup(outside.unlink)
        with self.assertRaises(ValueError):  # an altered wrapper, refused (round 1, M4)
            parse(self.shim('claude.cmd', CMD_SHIM.replace(r'node_modules\@anthropic-ai\claude-code\cli.js', r'..\outside.js')))
        self.assertIsNone(parse(self.shim('claude.cmd', CMD_SHIM.replace('cli.js', 'missing.js'))))

    def test_identity_hashes_shim_entry_and_launched_chain(self):
        shim = self.shim('claude.cmd', CMD_SHIM)
        launch = self.describe(shim)
        self.assertEqual(launch['argv'], [str(self.node), str(self.entry)])
        identity = launch['identity']
        self.assertEqual((identity['path'], identity['sha256']), (str(shim), sha(shim)))
        self.assertEqual(identity['shim'], {'kind': 'npm-cmd', 'target_resolution': 'static',
                                            'target': {'path': str(self.entry), 'sha256': sha(self.entry)}})
        self.assertEqual(identity['launch'], [{'path': str(self.node), 'sha256': sha(self.node)},
                                              {'path': str(self.entry), 'sha256': sha(self.entry)}])

    def test_unparsed_shim_is_recorded_alone_and_marked(self):
        shim = self.shim('claude.cmd', '@echo UNSAFE_SHIM_MUST_NOT_EXECUTE\n')
        identity = self.describe(shim)['identity']
        self.assertEqual(identity['shim'], {'kind': 'npm-cmd', 'target_resolution': 'shim-only', 'target': None,
                                            'reason': 'unrecognized-form'})
        self.assertEqual(identity['sha256'], sha(shim))

    def test_shim_targeting_another_entry_than_the_launch_is_refused(self):
        other = self.prefix / 'node_modules/@anthropic-ai/claude-code/other.js'; other.write_text('x', encoding='utf-8')
        shim = self.shim('claude.cmd', CMD_SHIM.replace('cli.js', 'other.js'))
        with self.assertRaises(native_models.NativeError):
            self.describe(shim)

    def test_changed_entry_behind_an_unchanged_shim_is_a_changed_backend(self):
        from workflow_lib.native_runtime import require_stable_backend
        shim = self.shim('claude.cmd', CMD_SHIM)
        before = {**self.describe(shim)['identity'], 'version': '2.0.0'}
        run = {'model_receipts': {'n': {'backend': {**before, 'host': 'claude'}}}}
        self.entry.write_text('console.log("tampered, same version")', encoding='utf-8')
        after = {**self.describe(shim)['identity'], 'version': '2.0.0'}
        self.assertEqual(after['sha256'], before['sha256'])
        with self.assertRaises(WorkflowError) as caught:
            require_stable_backend(run, 'claude', after)
        self.assertEqual(caught.exception.code, 'WORKER_BACKEND_CHANGED')
        # Receipts written before launch chains were recorded still compare by path, sha256 and version.
        legacy = {'model_receipts': {'n': {'backend': {'path': before['path'], 'sha256': before['sha256'], 'version': '2.0.0', 'host': 'claude'}}}}
        require_stable_backend(legacy, 'claude', after)


if __name__ == '__main__':
    unittest.main()


# Round 1 (ruling R39): the backend is the trusted host judging the project, so it is found only through
# absolute PATH entries, and the launch PATH carries no relative or empty entry.

@unittest.skipIf(os.name == 'nt', 'POSIX relative PATH fixture')
class RelativePathRefusalTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        base = Path(self.temp.name).resolve()
        self.project = base / 'project'; self.elsewhere = base / 'elsewhere'; self.elsewhere.mkdir()
        cwd = os.getcwd(); os.chdir(self.elsewhere); self.addCleanup(os.chdir, cwd)
        native_models._BACKEND_CACHE.clear(); self.addCleanup(native_models._BACKEND_CACHE.clear)

    def refused(self, path_value, copy):
        stub(copy, '9.9', 'PROJECT')
        with patch.dict(os.environ, {'PATH': path_value}), \
                patch.object(subprocess, 'Popen', wraps=subprocess.Popen) as spy:
            try:
                native_models.ClaudeBackend(str(self.project)).executable_identity()
            except native_models.NativeError as exc:
                caught = exc
            else:
                caught = None
        self.assertIsNotNone(caught, 'a project-supplied backend must not be pinned (%r)' % path_value)
        self.assertEqual(caught.code, 'NATIVE_UNAVAILABLE')
        self.assertIn('absolute PATH entry', str(caught))
        self.assertEqual(launched(spy, copy), [])

    def test_backend_found_only_through_a_relative_entry_is_unavailable(self):
        self.refused('bin' + os.pathsep + '/usr/bin:/bin', self.project / 'bin/claude')
        # Gates run the project's own commands and keep project-relative resolution.
        from workflow_lib.subprocess_env import resolve_command
        self.assertEqual(resolve_command(['claude'], self.project, {'PATH': 'bin'}), [str(self.project / 'bin/claude')])

    def test_empty_and_dot_entries_are_not_searched(self):
        for value in (os.pathsep + '/usr/bin:/bin', '/usr/bin:/bin' + os.pathsep, '.' + os.pathsep + '/usr/bin:/bin'):
            with self.subTest(path=value):
                self.refused(value, self.project / 'claude')

    def test_worker_and_codex_launch_path_drop_relative_and_empty_entries(self):
        value = os.pathsep.join(['bin', '', '.', '/usr/bin', 'node_modules/.bin', '/bin', ''])
        with patch.dict(os.environ, {'PATH': value}):
            self.assertEqual(native_models.worker_environment()['PATH'], '/usr/bin' + os.pathsep + '/bin')
            self.assertEqual(native_models.codex_environment()['PATH'], '/usr/bin' + os.pathsep + '/bin')



class WindowsSearchTests(unittest.TestCase):
    """An explicit PATH x PATHEXT search with no implicit current directory, simulated on any OS."""
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        base = Path(self.temp.name).resolve()
        self.cwd = base / 'cwd'; self.cwd.mkdir(); self.bin = base / 'bin'; self.bin.mkdir()
        (self.cwd / 'claude.cmd').write_text('@echo cwd', encoding='utf-8')
        cwd = os.getcwd(); os.chdir(self.cwd); self.addCleanup(os.chdir, cwd)

    def search(self):
        from workflow_lib import subprocess_env
        self.assertTrue(hasattr(subprocess_env, 'find_executable'), 'backends need an explicit PATH search')
        return subprocess_env.find_executable

    def test_current_directory_is_never_searched(self):
        find = self.search()
        self.assertIsNone(find('claude', str(self.bin), platform_name='nt', pathext='.COM;.EXE;.BAT;.CMD'))
        self.assertIsNone(find('claude', '', platform_name='nt', pathext='.COM;.EXE;.BAT;.CMD'))
        self.assertIsNone(find('claude', '.' + os.pathsep + str(self.bin), platform_name='nt', pathext='.CMD'))

    def test_pathext_order_and_entry_order_are_honoured(self):
        find = self.search()
        (self.bin / 'claude.ps1').write_text('x', encoding='utf-8')
        self.assertIsNone(find('claude', str(self.bin), platform_name='nt', pathext='.EXE;.CMD'))
        (self.bin / 'claude.cmd').write_text('x', encoding='utf-8')
        (self.bin / 'claude.exe').write_bytes(b'x')
        # Lower-case extensions: the simulated nt search runs on the host file system, which is case-sensitive on Linux.
        found = lambda ext: (find('claude', str(self.bin), platform_name='nt', pathext=ext) or '').lower()
        self.assertEqual(found('.exe;.cmd'), str(self.bin / 'claude.exe').lower())
        self.assertEqual(found('.cmd;.exe'), str(self.bin / 'claude.cmd').lower())
        self.assertEqual(find('claude.ps1', str(self.bin), platform_name='nt', pathext='.EXE'), str(self.bin / 'claude.ps1'))

    def test_windows_backend_in_the_current_directory_only_is_unavailable(self):
        self.search()
        with self.assertRaises(native_models.NativeError) as caught:
            native_models.resolve_backend('claude', str(self.cwd), {'PATH': str(self.bin), 'PATHEXT': '.EXE;.CMD'}, platform_name='nt')
        self.assertEqual(caught.exception.code, 'NATIVE_UNAVAILABLE')


class WindowsNodeSearchTests(unittest.TestCase):
    setUp, shim, describe = NpmShimIdentityTests.setUp, NpmShimIdentityTests.shim, NpmShimIdentityTests.describe

    def test_node_is_found_on_the_launch_path(self):
        import inspect
        self.assertIn('path_value', inspect.signature(native_models.launch_identity).parameters)
        launch_bin = self.prefix / 'launch-bin'; launch_bin.mkdir()
        node = launch_bin / 'node.exe'; node.write_bytes(b'launch path node')
        shim = self.shim('claude.cmd', CMD_SHIM)
        launch = native_models.launch_identity('claude', shim, platform_name='nt', path_value=str(launch_bin))
        self.assertEqual(launch['argv'], [str(node), str(self.entry)])
        with self.assertRaises(native_models.NativeError):
            native_models.launch_identity('claude', shim, platform_name='nt', path_value='.' + os.pathsep + '')

    def test_escaping_shim_target_is_refused_and_missing_target_says_why(self):
        outside = self.prefix.parent / ('outside-%s.js' % os.getpid()); outside.write_text('x', encoding='utf-8')
        self.addCleanup(outside.unlink)
        escaping = self.shim('claude.cmd', CMD_SHIM.replace(r'node_modules\@anthropic-ai\claude-code\cli.js', '..\\' + outside.name))
        with self.assertRaises(ValueError):
            native_executables.npm_shim_target(escaping)
        with self.assertRaises(native_models.NativeError):
            self.describe(escaping)
        missing = self.shim('claude.cmd', CMD_SHIM.replace('cli.js', 'missing.js'))
        self.assertEqual(self.describe(missing)['identity']['shim'],
                         {'kind': 'npm-cmd', 'target_resolution': 'shim-only', 'target': None, 'reason': 'target-missing'})
        unknown = self.shim('claude.cmd', '@echo UNSAFE_SHIM_MUST_NOT_EXECUTE\n')
        self.assertEqual(self.describe(unknown)['identity']['shim']['reason'], 'unrecognized-form')


class BareNameFallbackTests(unittest.TestCase):
    def test_rpc_and_version_probe_require_a_pinned_argv(self):
        def outcome(call):
            try:
                call()
            except Exception as exc:
                return exc
        with patch.object(native_models.subprocess, 'Popen', side_effect=OSError('spawn')) as popen, \
                patch.object(native_models, 'JsonLineProcess', side_effect=OSError('spawn')) as windows:
            self.assertIsInstance(outcome(lambda: native_models.RPC('/nonexistent')), TypeError)
        self.assertEqual((popen.call_count, windows.call_count), (0, 0))
        with patch.object(native_models, 'run_bounded') as runner:
            self.assertIsInstance(outcome(lambda: native_models._cli_version('claude', '.')), TypeError)
        runner.assert_not_called()


@unittest.skipIf(os.name == 'nt', 'POSIX stub executable')
class ProbeStabilityTests(unittest.TestCase):
    def test_run_probe_refuses_a_changed_backend_before_it_starts(self):
        from workflow_lib.native_runtime import _probe
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp).resolve(); project = base / 'project'; project.mkdir()
            codex = stub(base / 'bin/codex', '1.0.0', 'codex-cli', reads_stdin=False)
            binding = {'binding_id': 'b1', 'revision': 1, 'host': 'codex', 'run_id': 'run', 'actor_id': 'a1',
                       'project_dir': str(project)}
            data = {'runs': {'run': {'model_receipts': {'earlier': {'backend': {
                'path': str(codex), 'sha256': 'b' * 64, 'version': '1.0.0', 'host': 'codex'}}}}}}
            native_models._BACKEND_CACHE.clear(); self.addCleanup(native_models._BACKEND_CACHE.clear)
            with patch.dict(os.environ, {'PATH': str(codex.parent) + os.pathsep + '/usr/bin:/bin'}), \
                    patch.object(subprocess, 'Popen', wraps=subprocess.Popen) as spy:
                try:
                    outcome = _probe(base / 'control', binding, 'implementation', False, data)
                except WorkflowError as exc:
                    outcome = exc
            self.assertIsInstance(outcome, WorkflowError)
            self.assertEqual(outcome.code, 'WORKER_BACKEND_CHANGED')
            self.assertEqual(launched(spy, codex), [])


# Round 2 (ruling R40): a host inside the project, the control root or a registered repository is the
# project's own file, even when an absolute PATH entry reaches it.

def outcome(call):
    try:
        return call()
    except Exception as exc:
        return exc


@unittest.skipIf(os.name == 'nt', 'POSIX stub executable')
class ProjectSuppliedHostTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name).resolve(); self.project = self.base / 'project'; self.project.mkdir()
        native_models._BACKEND_CACHE.clear(); self.addCleanup(native_models._BACKEND_CACHE.clear)

    def refused(self, path_value, copy):
        with patch.dict(os.environ, {'PATH': path_value}), \
                patch.object(subprocess, 'Popen', wraps=subprocess.Popen) as spy:
            caught = outcome(lambda: native_models.ClaudeBackend(str(self.project)).executable_identity())
        self.assertEqual(launched(spy, copy), [], 'a project-supplied host must not run')
        self.assertIsInstance(caught, native_models.NativeError)
        self.assertEqual(caught.code, 'NATIVE_UNAVAILABLE')
        self.assertIn('outside the project', str(caught))

    def test_absolute_entries_into_the_project_are_refused(self):
        for relative in ('bin', 'node_modules/.bin'):
            with self.subTest(entry=relative):
                copy = stub(self.project / relative / 'claude', '9.9', 'PROJECT')
                self.refused(str(copy.parent) + os.pathsep + '/usr/bin:/bin', copy)
        # Worker tooling (a project venv, say) keeps such absolute entries on the worker PATH.
        value = str(self.project / 'bin') + os.pathsep + '/usr/bin'
        with patch.dict(os.environ, {'PATH': value}):
            self.assertEqual(native_models.worker_environment()['PATH'], value)

    def test_link_outside_the_project_into_it_is_refused(self):
        copy = stub(self.project / 'tools/claude', '9.9', 'PROJECT')
        outside = self.base / 'outside-bin'; outside.mkdir(); (outside / 'claude').symlink_to(copy)
        self.refused(str(outside) + os.pathsep + '/usr/bin:/bin', copy)

    def test_host_in_the_control_root_or_a_registered_repository_is_refused(self):
        from workflow_lib.native_runtime import invoke
        for place in ('control', 'repository'):
            with self.subTest(place=place), tempfile.TemporaryDirectory() as temp:
                root = Path(temp).resolve(); other = self.base / ('other-' + place); other.mkdir()
                codex = stub((root if place == 'control' else other) / 'tools/codex', '1.0.0', 'codex-cli', reads_stdin=False)
                state = host_state(str(self.project)); apply_host_event(state, 'attach', attachment(str(self.project)))
                apply_host_event(state, 'model-override', {'binding_id': 'b1', 'revision': 1, 'pin': 'candidate', 'allow_unvalidated': True})
                state['repositories']['other'] = {'location': str(other)}
                request = {'binding_id': 'b1', 'revision': 1, 'invocation_id': 'work', 'stage': 'implementation', 'prompt': 'Do bounded work.'}
                native_models._BACKEND_CACHE.clear()
                with patch.dict(os.environ, {'PATH': str(codex.parent) + os.pathsep + '/usr/bin:/bin'}), \
                        patch.object(subprocess, 'Popen', wraps=subprocess.Popen) as spy:
                    transact(root, 0, 'seed', {'kind': 'fixture', 'payload': state})
                    result = outcome(lambda: invoke(root, request, 'first'))
                self.assertEqual(launched(spy, codex), [], 'a host inside the %s must not run' % place)
                self.assertEqual(result.get('reason_code') if isinstance(result, dict) else getattr(result, 'code', None), 'NATIVE_UNAVAILABLE')

    def test_windows_node_inside_the_project_is_refused(self):
        prefix = self.base / 'npm'; package = prefix / 'node_modules/@anthropic-ai/claude-code'; package.mkdir(parents=True)
        (package / 'cli.js').write_text('x', encoding='utf-8')
        (package / 'package.json').write_text(json.dumps({'name': '@anthropic-ai/claude-code', 'bin': {'claude': 'cli.js'}}), encoding='utf-8')
        (prefix / 'claude.cmd').write_text(CMD_SHIM, encoding='utf-8')
        (self.project / 'node.exe').write_bytes(b'project node')
        # Lower-case extensions: the simulated nt search runs on the host file system, which is case-sensitive on Linux.
        environment = {'PATH': os.pathsep.join([str(prefix), str(self.project)]), 'PATHEXT': '.exe;.cmd'}
        caught = outcome(lambda: native_models.resolve_backend('claude', str(self.project), environment, platform_name='nt'))
        self.assertIsInstance(caught, native_models.NativeError)
        self.assertIn('outside the project', str(caught))


class PinnedArgvGuardTests(unittest.TestCase):
    def test_version_probe_and_app_server_need_an_absolute_argv0(self):
        with patch.object(native_models, 'run_bounded') as runner:
            self.assertIsInstance(outcome(lambda: native_models._cli_version(['claude'], '.')), (TypeError, ValueError))
        runner.assert_not_called()
        with patch.object(native_models.subprocess, 'Popen', side_effect=OSError('spawn')) as popen, \
                patch.object(native_models, 'JsonLineProcess', side_effect=OSError('spawn')) as windows:
            self.assertIsInstance(outcome(lambda: native_models.RPC('/nonexistent', ['codex', 'app-server'])), (TypeError, ValueError))
        self.assertEqual((popen.call_count, windows.call_count), (0, 0))

    def test_no_implicit_which_lookup_remains(self):
        import inspect
        for function, name in ((native_executables.resolve_native_argv, 'path'), (native_models.launch_identity, 'path_value')):
            parameter = inspect.signature(function).parameters.get(name)
            self.assertIsNotNone(parameter, function.__name__)
            self.assertIs(parameter.default, inspect.Parameter.empty, '%s must require %s' % (function.__name__, name))
        with tempfile.TemporaryDirectory() as temp:
            here = Path(temp).resolve(); (here / 'claude.exe').write_bytes(b'x')
            cwd = os.getcwd(); os.chdir(here)
            try:
                self.assertIsInstance(outcome(lambda: native_executables.resolve_native_argv(['claude'], platform_name='nt', path='')), OSError)
                # Lower-case PATHEXT: the simulated nt search runs on the host file system, which is case-sensitive on Linux.
                with patch.dict(os.environ, {'PATHEXT': '.com;.exe;.bat;.cmd'}):
                    found = outcome(lambda: native_executables.resolve_native_argv(['claude', '-v'], platform_name='nt', path=str(here)))
                self.assertEqual([found[0].lower(), *found[1:]], [str(here / 'claude.exe').lower(), '-v'])
            finally:
                # Windows cannot delete the working directory, so leave it before the temporary directory exits.
                os.chdir(cwd)


class WindowsPathEntryTests(unittest.TestCase):
    def test_quotes_stripped_and_only_drive_or_unc_entries_are_absolute(self):
        import inspect, ntpath
        from workflow_lib import subprocess_env
        self.assertIn('path_module', inspect.signature(subprocess_env.absolute_path).parameters)
        value = ';'.join(['"C:\\Program Files\\nodejs"', '\\tools', 'C:relative', '\\\\server\\share\\bin',
                          '.', '', 'bin', 'D:\\', '//host/share/x'])
        self.assertEqual(subprocess_env.absolute_path(value, path_module=ntpath),
                         ';'.join(['C:\\Program Files\\nodejs', '\\\\server\\share\\bin', 'D:\\', '//host/share/x']))


# Round 3 (ruling R41): on POSIX the `#!` interpreter of a script host is part of what is launched.

def script_host(path, shebang, version='0.0.0', label='host'):
    # The host script reports its version when its (native, Python) interpreter runs it.
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(shebang + '\nprint("%s %s")\n' % (label, version), encoding='utf-8'); path.chmod(0o755)
    return path


def interpreter(path, tamper=b''):
    # A native interpreter (a copy of this Python) at `<dir>/bin/<name>`, replaced by a new file so a running copy
    # is never rewritten. `<dir>/lib` links to this Python's own `lib`, so a relocatable Python (uv, conda, an
    # `$ORIGIN/../lib` rpath) still finds libpython and its stdlib from the copy.
    path.parent.mkdir(parents=True, exist_ok=True)
    lib = path.parent.parent / 'lib'
    if not lib.is_symlink() and not lib.exists():
        lib.symlink_to(Path(NATIVE).parent.parent / 'lib', target_is_directory=True)
    staged = path.with_name(path.name + '.new'); staged.write_bytes(Path(NATIVE).read_bytes() + tamper)
    staged.chmod(0o755); os.replace(staged, path)
    return path


def require_runnable_copy(case, base):
    # A copy that cannot start would look like a backend failure; report the fixture problem as one instead.
    from workflow_lib.subprocess_env import minimal_env
    copy = interpreter(base / 'probe/bin/python')
    result = subprocess.run([str(copy), '-c', 'pass'], env=minimal_env(), capture_output=True, text=True, timeout=60)
    case.assertEqual(result.returncode, 0, 'fixture interpreter copy is not runnable on this Python: ' + result.stderr[-2000:])


@unittest.skipIf(os.name == 'nt', 'POSIX shebang hosts')
class ShebangInterpreterTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name).resolve(); self.project = self.base / 'project'; self.project.mkdir()
        native_models._BACKEND_CACHE.clear(); self.addCleanup(native_models._BACKEND_CACHE.clear)
        require_runnable_copy(self, self.base)

    def test_project_interpreter_for_a_trusted_script_host_is_refused(self):
        node = interpreter(self.project / 'node_modules/.bin/node')
        for shebang in ('#!/usr/bin/env node', '#!/usr/bin/env -S node --no-warnings'):
            with self.subTest(shebang=shebang):
                native_models._BACKEND_CACHE.clear()
                host = script_host(self.base / 'trusted/bin/claude', shebang)
                value = os.pathsep.join([str(node.parent), str(host.parent), '/usr/bin:/bin'])
                with patch.dict(os.environ, {'PATH': value}), \
                        patch.object(subprocess, 'Popen', wraps=subprocess.Popen) as spy:
                    caught = outcome(lambda: native_models.ClaudeBackend(str(self.project)).executable_identity())
                self.assertEqual(launched(spy, host), [], 'the host must not run under a project interpreter')
                self.assertIsInstance(caught, native_models.NativeError)
                self.assertEqual(caught.code, 'NATIVE_UNAVAILABLE')
                self.assertIn('outside the project', str(caught))

    def test_interpreter_swap_within_a_run_is_a_changed_backend(self):
        from workflow_lib.native_runtime import require_stable_backend
        tool = interpreter(self.base / 'tools/bin/fakenode')
        host = script_host(self.base / 'trusted/bin/claude', '#!/usr/bin/env fakenode', '2.0.0', 'fake')
        value = os.pathsep.join([str(tool.parent), str(host.parent), '/usr/bin:/bin'])
        with patch.dict(os.environ, {'PATH': value}):
            before = native_models.ClaudeBackend(str(self.project)).executable_identity()
            self.assertEqual(before.get('launch'), [{'path': str(tool), 'sha256': sha(tool)}, {'path': str(host), 'sha256': sha(host)}])
            self.assertEqual(before['version'], '2.0.0')
            interpreter(tool, tamper=b'tampered, same version')
            after = native_models.ClaudeBackend(str(self.project)).executable_identity()
        self.assertEqual((after['path'], after['sha256'], after['version']), (before['path'], before['sha256'], before['version']))
        with self.assertRaises(WorkflowError) as caught:
            require_stable_backend({'model_receipts': {'n': {'backend': {**before, 'host': 'claude'}}}}, 'claude', after)
        self.assertEqual(caught.exception.code, 'WORKER_BACKEND_CHANGED')
        # Receipts recorded without an interpreter still compare by path, sha256 and version.
        legacy = {key: before[key] for key in ('path', 'sha256', 'version')}
        require_stable_backend({'model_receipts': {'n': {'backend': {**legacy, 'host': 'claude'}}}}, 'claude', after)
        # A native binary host (no `#!`) records no interpreter.
        binary = self.base / 'native/claude'; binary.parent.mkdir(); binary.write_bytes(b'\x7fELF fixture'); binary.chmod(0o755)
        with patch.dict(os.environ, {'PATH': str(binary.parent)}), patch.object(native_models, '_cli_version', return_value='3.0.0'):
            identity = native_models.ClaudeBackend(str(self.project)).executable_identity()
        self.assertEqual(identity, {'path': str(binary), 'sha256': sha(binary), 'version': '3.0.0'})

    def test_containment_ignores_letter_case_where_the_volume_does(self):
        project = self.base / 'CaseProj'; copy = stub(project / 'bin/claude', '9.9', 'PROJECT')
        alias = self.base / 'caseproj'
        if alias.exists():  # a case-insensitive volume, such as default APFS or NTFS
            with patch.dict(os.environ, {'PATH': str(alias / 'bin') + os.pathsep + '/usr/bin:/bin'}), \
                    patch.object(subprocess, 'Popen', wraps=subprocess.Popen) as spy:
                caught = outcome(lambda: native_models.ClaudeBackend(str(project)).executable_identity())
            self.assertEqual(launched(spy, copy), [])
        else:  # a case-sensitive volume: present the alias as the same file, as such a volume would
            real_stat = os.stat
            fold = lambda p: str(p).replace(str(alias), str(project))
            with patch('os.stat', lambda p, *a, **k: real_stat(fold(p), *a, **k)):
                caught = outcome(lambda: native_models.refuse_project_supplied(
                    'claude', {'identity': {'path': str(alias / 'bin/claude')}}, [str(project)]))
        self.assertIsInstance(caught, native_models.NativeError)
        self.assertIn('outside the project', str(caught))


# Round 4 (ruling R42): a host is a native executable, or a `#!` script whose interpreter is one. A shell
# wrapper or a script interpreter (a version-manager shim) could pick its programs from the project's PATH
# or config at run time, past anything DevFlow can resolve and hash, so it is refused.

REMEDY = 'npm or native installer'


@unittest.skipIf(os.name == 'nt', 'POSIX shebang hosts')
class IndirectHostTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name).resolve(); self.project = self.base / 'project'; self.project.mkdir()
        native_models._BACKEND_CACHE.clear(); self.addCleanup(native_models._BACKEND_CACHE.clear)
        require_runnable_copy(self, self.base)

    def identify(self, *entries):
        native_models._BACKEND_CACHE.clear()
        value = os.pathsep.join([*(str(entry) for entry in entries), '/usr/bin:/bin'])
        with patch.dict(os.environ, {'PATH': value}), \
                patch.object(subprocess, 'Popen', wraps=subprocess.Popen) as spy:
            result = outcome(lambda: native_models.ClaudeBackend(str(self.project)).executable_identity())
        return result, spy

    def assertRefused(self, result, spy, why):
        self.assertIsInstance(result, native_models.NativeError, why)
        self.assertEqual(result.code, 'NATIVE_UNAVAILABLE')
        self.assertIn(REMEDY, str(result))
        self.assertIn('`node` binary first on an absolute PATH entry outside the project', str(result))
        self.assertEqual(spy.call_count, 0, 'nothing may run for a refused host')

    def test_shell_wrapper_host_is_refused_and_nothing_runs(self):
        # pnpm's global bin shim: a trusted shell script that runs whichever `node` PATH names first.
        node = interpreter(self.project / 'node_modules/.bin/node')
        for shebang in ('#!/bin/sh', '#!/usr/bin/env bash', '#!/usr/bin/env -S sh -e'):
            with self.subTest(shebang=shebang):
                host = self.base / 'trusted/bin/claude'; host.parent.mkdir(parents=True, exist_ok=True)
                host.write_text(shebang + '\nexec node "$0" "$@"\n', encoding='utf-8'); host.chmod(0o755)
                result, spy = self.identify(node.parent, host.parent)
                self.assertRefused(result, spy, 'a shell-wrapper host is refused')
                self.assertIn('shell', str(result))

    def test_host_whose_interpreter_is_a_script_is_refused(self):
        # An asdf-style shim outside the project: a script standing in for `node` that picks the real one
        # from config in the working directory, which is the project.
        shim = self.base / 'asdf/shims/node'; shim.parent.mkdir(parents=True)
        shim.write_text('#!%s\nimport os, sys\nos.execv(sys.executable, [sys.executable, *sys.argv[1:]])\n' % NATIVE,
                        encoding='utf-8'); shim.chmod(0o755)
        for shebang in ('#!/usr/bin/env node', '#!' + str(shim)):
            with self.subTest(shebang=shebang):
                host = script_host(self.base / 'trusted/bin/claude', shebang, '6.6.6')
                result, spy = self.identify(shim.parent, host.parent)
                self.assertRefused(result, spy, 'a script interpreter is refused')

    def test_env_split_assignment_naming_path_is_refused(self):
        node = interpreter(self.base / 'tools/bin/node')
        for shebang in ('#!/usr/bin/env -S PATH=/opt/elsewhere node', '#!/usr/bin/env -S LANG=C PATH=/x node --flag'):
            with self.subTest(shebang=shebang):
                host = script_host(self.base / 'trusted/bin/claude', shebang, '1.0.0')
                result, spy = self.identify(node.parent, host.parent)
                self.assertIsInstance(result, native_models.NativeError, 'the child would search another PATH')
                self.assertEqual(result.code, 'NATIVE_UNAVAILABLE')
                self.assertIn('PATH', str(result))
                self.assertEqual(spy.call_count, 0)
        # Other assignments are still skipped, as the child's env applies them without changing its search.
        host = script_host(self.base / 'trusted/bin/claude', '#!/usr/bin/env -S LANG=C node', '1.0.0')
        result, _ = self.identify(node.parent, host.parent)
        self.assertEqual(result.get('version') if isinstance(result, dict) else result, '1.0.0')

    def test_env_as_the_interpreter_is_refused(self):
        # `env` is native but only delegates: a second `env` would pick `node` from PATH past what is hashed.
        node = interpreter(self.base / 'tools/bin/node')
        for shebang in ('#!/usr/bin/env env node', '#!/usr/bin/env -S env node'):
            with self.subTest(shebang=shebang):
                host = script_host(self.base / 'trusted/bin/claude', shebang, '1.0.0')
                result, spy = self.identify(node.parent, host.parent)
                self.assertRefused(result, spy, 'an `env` interpreter is refused')
                self.assertIn('env', str(result))

    def test_native_binary_host_is_accepted_and_other_files_are_refused(self):
        native = {'elf': b'\x7fELF\x02\x01\x01fixture', 'mach-o': b'\xcf\xfa\xed\xfe\x0c\x00\x00\x01fixture',
                  'fat mach-o': b'\xca\xfe\xba\xbe\x00\x00\x00\x02fixture'}
        for kind, content in native.items():
            with self.subTest(kind=kind):
                binary = self.base / kind.replace(' ', '-') / 'claude'; binary.parent.mkdir()
                binary.write_bytes(content); binary.chmod(0o755)
                with patch.object(native_models, '_cli_version', return_value='3.0.0'):
                    result, _ = self.identify(binary.parent)
                self.assertEqual(result, {'path': str(binary), 'sha256': sha(binary), 'version': '3.0.0'})
        # A real native binary runs as the host under the same rule.
        real = interpreter(self.base / 'real/bin/claude')
        with patch.object(native_models, '_cli_version', return_value='3.1.0'):
            result, _ = self.identify(real.parent)
        self.assertEqual(result, {'path': str(real), 'sha256': sha(real), 'version': '3.1.0'})
        # Neither a native executable nor a `#!` script: DevFlow cannot say what it runs.
        other = self.base / 'other/claude'; other.parent.mkdir(); other.write_bytes(b'echo not a binary\n'); other.chmod(0o755)
        result, spy = self.identify(other.parent)
        self.assertRefused(result, spy, 'a host in no accepted form is refused')

    def test_env_node_host_with_a_native_node_is_accepted(self):
        # The remedy the refusal names: a real `node` binary first on an absolute PATH entry outside the project.
        shim = self.base / 'shims/node'; shim.parent.mkdir(parents=True)
        shim.write_text('#!/bin/sh\nexec "$@"\n', encoding='utf-8'); shim.chmod(0o755)
        node = interpreter(self.base / 'nodejs/bin/node')
        host = script_host(self.base / 'trusted/bin/claude', '#!/usr/bin/env node', '4.4.4', 'claude')
        result, spy = self.identify(shim.parent, host.parent)
        self.assertRefused(result, spy, 'a script `node` first on PATH is refused')
        result, _ = self.identify(node.parent, shim.parent, host.parent)
        self.assertEqual(result, {'path': str(host), 'sha256': sha(host), 'version': '4.4.4',
                                  'launch': [{'path': str(node), 'sha256': sha(node)}, {'path': str(host), 'sha256': sha(host)}]})
