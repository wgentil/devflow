"""Keep tests off the machine's real `codex` and `claude`: a fake host on PATH, and a guard that fails loudly on a real one.

`native_models.CodexBackend(...).executable_identity()` resolves the host on PATH and runs `<host> --version`, so a test
that builds a real backend would otherwise depend on what is installed (and start it). `isolate_hosts(self)` puts fake
hosts first on PATH, in a temporary directory outside the repository and every project or control root, and fails the
test if any process named codex or claude that is not one of those fakes starts while it runs.
"""
from __future__ import annotations

import functools
import os
from pathlib import Path
import shutil
import sys
import tempfile
import threading
import unittest
from unittest import mock

FAKE_VERSION = '0.0.0-test'
HOSTS = ('codex', 'claude')
_SCRIPT = '#!%s\nimport sys\nif sys.argv[1:2] == ["--version"]:\n    print("%s-cli %s"); sys.exit(0)\nsys.stderr.write("fake test host\\n"); sys.exit(2)\n'
_lock = threading.Lock()
_active = {}      # fake directory -> violations recorded while it was active
_installed = False
_suite_wide = False   # set by install_suite_guard in every suite process


def _temp_roots():
    """Directories tests create their temporary files in; a fixture host a test writes for itself lives under one."""
    return [os.path.realpath(tempfile.gettempdir())]


def _stem(name):
    return os.path.splitext(os.path.basename(os.fsdecode(name)))[0].lower()


def _resolved(candidate, env):
    text = os.fsdecode(candidate)
    if os.sep in text or (os.altsep and os.altsep in text):
        return text
    search = os.fsdecode(env['PATH']) if env and 'PATH' in env else os.environ.get('PATH')
    return shutil.which(text, path=search)


def _under(path, directory):
    try:
        directory = os.path.realpath(directory)
        common = os.path.commonpath([os.path.realpath(path), directory])
        return os.path.normcase(common) == os.path.normcase(directory)   # Windows paths compare case-insensitively
    except ValueError:
        return False


def _first_argument(argv):
    """argv[0]. On Windows `subprocess.Popen` audits the command line as one string (list2cmdline joined it), and the
    program CreateProcess starts is its first token: a quoted run up to the closing quote, else up to the first space."""
    if not isinstance(argv, (str, bytes)):
        return argv[0]
    text = os.fsdecode(argv).lstrip()
    if text.startswith('"'):
        end = text.find('"', 1)
        return text[1:end] if end != -1 else text[1:]
    return text.split(None, 1)[0] if text else ''


def _audit(event, args):
    if not (_active or _suite_wide) or event not in ('subprocess.Popen', 'os.exec', 'os.posix_spawn', 'os.spawn'):
        return
    try:
        executable, argv = args[0], args[1]
        env = args[3] if event == 'subprocess.Popen' and len(args) > 3 else None
        env = env if isinstance(env, dict) else None
        names = [executable] if executable else []
        if argv:
            names.append(_first_argument(argv))
        for name in names:
            if _stem(name) not in HOSTS:
                continue
            path = _resolved(name, env)
            with _lock:
                directories = list(_active)
            if not directories:   # suite-wide guard only: a fixture host in a test-created temporary directory is allowed
                directories = _temp_roots()
            if path and any(_under(path, directory) for directory in directories):
                continue
            message = 'a test started the real %s host (%s); use host_isolation.isolate_hosts' % (_stem(name), path or name)
            with _lock:
                for violations in _active.values():
                    violations.append(message)
            raise AssertionError(message)
    except (IndexError, TypeError, ValueError):
        return


def _install():
    global _installed
    with _lock:
        if not _installed:
            sys.addaudithook(_audit)   # cannot be removed; inert while no test has an active fake host directory
            _installed = True


def install_suite_guard():
    """Make the real-host guard live for every test in this process, not only those that called isolate_hosts.

    While no test has isolated hosts, a spawn of `codex` or `claude` fails unless it resolves under a temporary directory.
    """
    global _suite_wide
    _install()
    _suite_wide = True


def _write_fakes(directory):
    directory = Path(directory)
    for host in HOSTS:
        if os.name == 'nt':
            # A native executable is what the launch resolver accepts on Windows; any version text carries digits.
            base = Path(getattr(sys, '_base_executable', sys.executable)).resolve()
            shutil.copyfile(base, directory / (host + '.exe'))
            for dll in base.parent.glob('*.dll'):
                shutil.copyfile(dll, directory / dll.name)
        else:
            path = directory / host
            path.write_text(_SCRIPT % (os.path.realpath(sys.executable), host, FAKE_VERSION), encoding='utf-8')
            path.chmod(0o755)


def isolate_hosts(testcase):
    """Install fake hosts and the real-host guard for one test; undone by the test's cleanups. Returns the fake directory."""
    _install()
    directory = os.path.realpath(testcase.enterContext(tempfile.TemporaryDirectory(prefix='devflow-fake-hosts-')))
    _write_fakes(directory)
    testcase.enterContext(mock.patch.dict(os.environ, {'PATH': directory + os.pathsep + os.environ.get('PATH', '')}))
    violations = []
    with _lock:
        _active[directory] = violations

    def finish():
        with _lock:
            _active.pop(directory, None)
        if violations:
            testcase.fail('; '.join(dict.fromkeys(violations)))
    testcase.addCleanup(finish)
    return directory


# Test modules whose files are pinned byte for byte by test_review_phase_boundary_v5 and so cannot call isolate_hosts
# themselves. Importing this module (test_hosts does, and each of them imports test_hosts first) isolates their classes.
ISOLATED_MODULES = ('test_codex_report_phases', 'test_codex_report_phase_corrections', 'test_codex_selected_id_correction')


_inherited_init_subclass = unittest.TestCase.__dict__.get('__init_subclass__')   # defined by newer Pythons only


def _isolate_subclass(cls, **kwargs):
    if _inherited_init_subclass is not None:
        _inherited_init_subclass.__func__(cls, **kwargs)
    else:
        super(unittest.TestCase, cls).__init_subclass__(**kwargs)
    if cls.__module__ in ISOLATED_MODULES:
        inherited = cls.setUp

        @functools.wraps(inherited)
        def setUp(self):
            isolate_hosts(self)
            inherited(self)
        cls.setUp = setUp


unittest.TestCase.__init_subclass__ = classmethod(_isolate_subclass)
