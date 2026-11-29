"""Gate and verify runner fixtures that run natively on every platform.

POSIX gets a `#!/bin/sh` script. Windows cannot execute one (WinError 193), so it gets `<name>.exe`: the console
launcher pip ships in `pip._vendor.distlib`, followed by a shebang naming the running interpreter and a zip archive
holding `__main__.py`. This is the layout distlib's `ScriptMaker._write_script` writes for console-script executables.
"""
import contextlib
import io
import os
import shlex
import struct
import sys
import sysconfig
import unittest
import zipfile
from pathlib import Path


# Elapsed budget (ms) for review-orchestration fixtures. POSIX keeps 120000. Windows value: the Windows-to-POSIX duration
# ratio of the affected modules (8.7, from the `Ran N tests` lines of the CI logs) times 120000, rounded up to a whole
# minute (18 minutes). No extra safety factor: the module-wide ratio already overstates any single orchestration's
# slowdown, and a larger value would stop TIME_LIMIT from ever firing before the CI job timeout.
ORCHESTRATION_ELAPSED_MS = 120000 if os.name != 'nt' else 1080000


def bare(name: str) -> str:
    """The command a bare-command test passes; Windows finds `<name>.exe` through PATHEXT."""
    return name


def abs_path(posix: str) -> str:
    """An absolute path for a fixture spelled POSIX-style; Windows needs a drive, so it is placed on SystemDrive."""
    if os.name != 'nt':
        return posix
    return os.path.join(os.environ.get('SystemDrive', 'C:') + os.sep, *posix.strip('/').split('/'))


@contextlib.contextmanager
def unreadable_to_others(path: Path):
    """From entry (and, on POSIX, until the test's directory is removed), other processes cannot read `path`, which stays on disk where PATH lookup finds it.

    POSIX: mode 0o111 (execute only). Windows has no execute-only mode (chmod only toggles the read-only flag), so this
    process holds a mandatory byte-range lock over the whole file instead: another process's read of it fails with
    ERROR_LOCK_VIOLATION (an OSError). The lock is released on exit so the directory can be removed.
    """
    if os.name != 'nt':
        path.chmod(0o111)
        yield path
        return
    import msvcrt
    size = max(path.stat().st_size, 1)
    with open(path, 'rb') as handle:
        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, size)
        try:
            yield path
        finally:
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, size)


def launcher_name() -> str:
    bits = '64' if struct.calcsize('P') == 8 else '32'
    arm = '-arm' if sysconfig.get_platform() == 'win-arm64' else ''
    return f't{bits}{arm}.exe'


def read_launcher() -> bytes:
    """The distlib console launcher, or SkipTest when pip's vendored distlib is unavailable."""
    name = launcher_name()
    try:
        import importlib.resources
        return importlib.resources.files('pip._vendor.distlib').joinpath(name).read_bytes()
    except (ImportError, OSError, ValueError) as exc:
        raise unittest.SkipTest(f'pip._vendor.distlib launcher {name} is unavailable ({exc}); '
                                'native Windows runners need pip installed') from exc


def _python_body(exit_code: int, stdout: str, passthrough: bool, argv0_to, touch, salt: str) -> str:
    lines = [f'# {salt}' if salt else '#', 'import subprocess, sys']
    if argv0_to is not None:
        lines.append(f'open({str(argv0_to)!r}, "w").write(sys.argv[0] + "\\n")')
    if touch is not None:
        lines.append(f'open({str(touch)!r}, "w").close()')
    lines.append(f'sys.stdout.write({stdout!r})')
    lines.append('sys.stdout.flush()')
    if passthrough:
        lines.append(f'sys.exit(subprocess.call([{sys.executable!r}] + sys.argv[1:]))')
    else:
        lines.append(f'sys.exit({exit_code})')
    return '\n'.join(lines) + '\n'


def _build_windows_runner(directory: Path, name: str, launcher: bytes, body: str) -> Path:
    shebang = b'#!"' + os.fsencode(os.path.abspath(sys.executable)) + b'"\n'
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, 'w') as archive:
        archive.writestr('__main__.py', body.encode('utf-8'))
    path = directory / (name + '.exe')
    path.write_bytes(launcher + shebang + stream.getvalue())
    return path


def make_runner(directory: Path, name: str, *, exit_code: int = 0, stdout: str = '', passthrough: bool = False,
                argv0_to: Path | None = None, touch: Path | None = None, salt: str = '') -> Path:
    """Write a runner that prints `stdout` and exits `exit_code`; returns its path.

    passthrough: instead run the current interpreter with the runner's own arguments (a wrapped python).
    argv0_to: write the path the runner was launched as (argv[0]) to this file.
    touch: create this file when the runner runs.
    salt: vary the bytes without changing behaviour, to model a swapped runner.
    On Windows a `name` already ending in `.exe` (a path this function returned) names the same file, so passing
    `runner.name` back rewrites that runner rather than creating `<name>.exe.exe` beside it.
    """
    directory.mkdir(parents=True, exist_ok=True)
    if os.name == 'nt':
        if name.lower().endswith('.exe'):
            name = name[:-len('.exe')]
        body = _python_body(exit_code, stdout, passthrough, argv0_to, touch, salt)
        return _build_windows_runner(directory, name, read_launcher(), body)
    lines = ['#!/bin/sh']
    if salt:
        lines.append(f'# {salt}')
    if argv0_to is not None:
        lines.append(f'echo "$0" > {shlex.quote(str(argv0_to))}')
    if touch is not None:
        lines.append(f'touch {shlex.quote(str(touch))}')
    if stdout:
        lines.append(f'printf %s {shlex.quote(stdout)}')
    lines.append(f'exec {shlex.quote(sys.executable)} "$@"' if passthrough else f'exit {exit_code}')
    path = directory / name
    path.write_text('\n'.join(lines) + '\n')
    path.chmod(0o755)
    return path
