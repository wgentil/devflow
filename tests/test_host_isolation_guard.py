"""The real-host guard: live inside isolate_hosts, and suite-wide once install_suite_guard has run."""
from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

import host_isolation


def _stub(directory, name='codex'):
    path = Path(directory) / (name + ('.exe' if os.name == 'nt' else ''))
    if os.name == 'nt':
        import shutil
        shutil.copyfile(Path(getattr(sys, '_base_executable', sys.executable)).resolve(), path)
    else:
        path.write_text('#!%s\nimport sys\nprint("stub")\n' % os.path.realpath(sys.executable), encoding='utf-8')
        path.chmod(0o755)
    return path


def _spawn_by_name(name='codex'):
    return subprocess.run([name, '--version'], capture_output=True, check=False)


def _inner(stub_dir, isolated):
    """Build the inner case here, not at module level, so discovery never collects it."""
    class Inner(unittest.TestCase):
        def test_spawn(self):
            if isolated:
                host_isolation.isolate_hosts(self)
            with mock.patch.dict(os.environ, {'PATH': stub_dir + os.pathsep + os.environ['PATH']}):
                _spawn_by_name()

        def test_fake(self):
            host_isolation.isolate_hosts(self)
            self.assertEqual(_spawn_by_name().returncode, 0)
    return Inner


def _run(case, name):
    result = unittest.TestResult()
    unittest.TestSuite([case(name)]).run(result)
    return result


class GuardTests(unittest.TestCase):
    def test_guard_fails_a_real_host_spawn_outside_isolation(self):
        with tempfile.TemporaryDirectory() as directory:
            _stub(directory)
            result = _run(_inner(os.path.realpath(directory), True), 'test_spawn')
        self.assertTrue(result.failures + result.errors)
        self.assertIn('started the real codex host', (result.failures + result.errors)[0][1])
        self.assertIn('isolate_hosts', (result.failures + result.errors)[0][1])

    def test_guard_allows_fake_hosts_from_isolate_hosts(self):
        result = _run(_inner(os.path.realpath(tempfile.gettempdir()), True), 'test_fake')
        self.assertTrue(result.wasSuccessful(), result.failures + result.errors)

    def test_suite_wide_guard_fails_a_host_outside_every_temporary_directory(self):
        with tempfile.TemporaryDirectory() as directory, tempfile.TemporaryDirectory() as elsewhere:
            _stub(directory)
            case = _inner(os.path.realpath(directory), False)
            host_isolation._install()   # the hook is otherwise installed by an earlier test; make each test stand alone
            with mock.patch.object(host_isolation, '_suite_wide', True), \
                    mock.patch.object(host_isolation, '_temp_roots', lambda: [os.path.realpath(elsewhere)]):
                result = _run(case, 'test_spawn')
        self.assertTrue(result.failures + result.errors)
        self.assertIn('started the real codex host', (result.failures + result.errors)[0][1])

    def test_suite_wide_guard_allows_a_fixture_host_in_a_temporary_directory(self):
        with tempfile.TemporaryDirectory() as directory:
            _stub(directory)
            case = _inner(os.path.realpath(directory), False)
            host_isolation._install()   # the hook is otherwise installed by an earlier test; make each test stand alone
            with mock.patch.object(host_isolation, '_suite_wide', True):
                result = _run(case, 'test_spawn')
        self.assertTrue(result.wasSuccessful(), result.failures + result.errors)

    def test_suite_guard_is_installed_in_the_runner_process(self):
        script = ('import sys; sys.path.insert(0, %r); import platform_test_workers as w, host_isolation as h; '
                  'w.install_guard(); print(h._suite_wide)') % str(Path(__file__).resolve().parents[1] / 'scripts')
        out = subprocess.run([sys.executable, '-B', '-c', script], capture_output=True, encoding='utf-8',
                             env={**os.environ, 'PYTHONPATH': str(Path(__file__).resolve().parent)}, check=False)
        self.assertEqual(out.stdout.strip(), 'True', out.stderr)


if __name__ == '__main__':
    unittest.main()
