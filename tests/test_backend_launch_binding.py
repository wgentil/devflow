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


def stub(path, version, label, reads_stdin=True):
    # The Codex stub exits at once, so an app-server started against it fails fast instead of waiting.
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('#!/bin/sh\nif [ "$1" = "--version" ]; then echo "%s %s"; exit 0; fi\n'
                    '%secho \'%s\'\n' % (label, version, 'cat >/dev/null\n' if reads_stdin else '', OK), encoding='utf-8')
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
        self.project_copy = stub(self.project / 'bin/claude', '9.9', 'PROJECT')
        cwd = os.getcwd(); os.chdir(self.controller); self.addCleanup(os.chdir, cwd)
        native_models._BACKEND_CACHE.clear(); self.addCleanup(native_models._BACKEND_CACHE.clear)

    def test_identity_version_and_launch_are_the_project_resolved_file(self):
        # A relative PATH entry resolves against the project, where the host runs, for both
        # identity and launch; the controller's working directory is never consulted.
        with patch.dict(os.environ, {'PATH': 'bin' + os.pathsep + '/usr/bin:/bin'}):
            backend = native_models.ClaudeBackend(str(self.project))
            identity = backend.executable_identity()
            self.assertEqual(identity['path'], str(self.project_copy))
            self.assertEqual(identity['sha256'], sha(self.project_copy))
            self.assertEqual(identity['version'], '9.9')
            with patch.object(subprocess, 'Popen', wraps=subprocess.Popen) as spy:
                output = backend.invoke(RESOLVED, 'Return a bounded review.', 'actor', 'read-only', 30)
        self.assertEqual(output['status'], 'completed')
        argvs = launched(spy, self.project_copy)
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
        with patch('workflow_lib.native_executables.shutil.which', return_value=str(self.node)):
            return native_models.launch_identity('claude', shim, platform_name='nt')

    def test_standard_cmd_and_ps1_shims_name_their_package_entry(self):
        parse = self.parser()
        self.assertEqual(parse(self.shim('claude.cmd', CMD_SHIM)), self.entry)
        self.assertEqual(parse(self.shim('claude.ps1', PS1_SHIM)), self.entry)

    def test_unrecognized_missing_or_escaping_shim_targets_are_not_determined(self):
        parse = self.parser()
        self.assertIsNone(parse(self.shim('claude.cmd', '@echo UNSAFE_SHIM_MUST_NOT_EXECUTE\n')))
        outside = self.prefix.parent / 'outside.js'; outside.write_text('x', encoding='utf-8'); self.addCleanup(outside.unlink)
        self.assertIsNone(parse(self.shim('claude.cmd', CMD_SHIM.replace(r'node_modules\@anthropic-ai\claude-code\cli.js', r'..\outside.js'))))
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
        self.assertEqual(identity['shim'], {'kind': 'npm-cmd', 'target_resolution': 'shim-only', 'target': None})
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
