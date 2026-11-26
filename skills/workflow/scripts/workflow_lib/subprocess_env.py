"""One definition of a minimal subprocess environment, and command resolution against a repository."""
from __future__ import annotations

import os
import re
import shutil
from pathlib import Path

from .store import WorkflowError

# The model-worker allow-list; native_models imports these unchanged.
WORKER_BASE_NAMES = ('PATH', 'HOME', 'LANG')
WORKER_WINDOWS_NAMES = ('SYSTEMROOT', 'USERPROFILE', 'APPDATA', 'LOCALAPPDATA', 'TEMP', 'TMP')
BASE_NAMES = (*WORKER_BASE_NAMES, 'LC_ALL', 'TMPDIR')
WINDOWS_NAMES = (*WORKER_WINDOWS_NAMES, 'COMSPEC', 'PATHEXT', 'WINDIR', 'SystemDrive', 'ProgramData', 'ProgramFiles')
_NAME = re.compile(r'[A-Za-z_][A-Za-z0-9_]*\Z')


def pick(names, environment=None) -> dict[str, str]:
    """The named variables that are set; the single filter every minimal environment uses."""
    environment = os.environ if environment is None else environment
    return {name: environment[name] for name in names if name in environment}


def validate_env_allow(value) -> list[str]:
    if (not isinstance(value, list) or len(set(map(str, value))) != len(value)
            or not all(isinstance(name, str) and _NAME.match(name) for name in value)):
        raise WorkflowError('INVALID_GATE_ENV_ALLOW', 'env_allow must be a list of distinct variable names')
    return value


def minimal_env(extra: dict[str, str] | None = None, *, allow=None, environment=None) -> dict[str, str]:
    """Base host variables, plus explicitly allowed names from the host, plus explicit extras."""
    names = BASE_NAMES + (WINDOWS_NAMES if os.name == 'nt' else ())
    env = pick((*names, *validate_env_allow(list(allow))) if allow else names, environment)
    env.update(extra or {})
    return env


def resolve_command(command: list[str], root: Path, env: dict[str, str]) -> list[str] | None:
    """Argv to execute, or None if unavailable.

    A relative command containing a path separator is resolved against the repository root (and must
    stay inside it); a bare name is looked up on the environment's PATH. Either way the absolute path
    that was checked is the one executed.
    """
    first = command[0]
    if os.path.isabs(first):
        return list(command)
    if '/' in first or os.sep in first:
        base = Path(root).resolve()
        target = (base / first).resolve()
        if not (target.is_relative_to(base) and target.is_file() and os.access(target, os.X_OK)):
            return None
        return [str(target), *command[1:]]
    found = shutil.which(first, path=env.get('PATH', os.defpath))
    return [found, *command[1:]] if found else None


SHELL_NAMES = ('sh', 'bash', 'zsh')
INLINE_INTERPRETERS = ('sh', 'bash', 'zsh', 'python -c', 'node -e')
_PYTHON = re.compile(r'python(\d+(\.\d+)*)?(\.exe)?\Z')
_NODE = re.compile(r'node(js)?(\.exe)?\Z')
NOOP_SCRIPTS = ('true', ':', 'exit 0', 'exit')


def _program(command: list[str]) -> str:
    name = re.split(r'[\\/]', command[0])[-1]
    return name[:-4] if name.lower().endswith('.exe') else name


def _inline_option(arguments, inline, consumes) -> bool:
    """Whether an inline-code option appears among the interpreter's own options (before any script or module)."""
    short_inline = {option[1] for option in inline if len(option) == 2}
    short_consumes = {option[1] for option in consumes if len(option) == 2}
    skip = False
    for argument in arguments:
        if skip:
            skip = False
            continue
        if argument in ('-m', '--', '-') or not argument.startswith('-'):
            return False
        if argument in inline or (argument.startswith('--') and argument.split('=', 1)[0] in inline):
            return True
        if argument in consumes:
            skip = True
            continue
        if argument.startswith('--'):
            continue
        for letter in argument[1:]:
            if letter in short_inline:
                return True
            if letter in short_consumes:
                break  # The rest of the cluster is that option's value.
    return False


# Transparent launchers: (options that take a value, leading positionals before the wrapped command).
_LAUNCHERS = {'env': (('-u', '--unset', '-C', '--chdir', '-S', '--split-string'), 0),
              'npx': (('-p', '--package', '-c', '--call'), 0),
              'timeout': (('-s', '--signal', '-k', '--kill-after'), 1),
              'nice': (('-n', '--adjustment'), 0), 'command': ((), 0), 'exec': (('-a',), 0)}
_UV_RUN_VALUES = ('--with', '--with-requirements', '--python', '-p', '--project', '--directory', '--package',
                  '--extra', '--group', '--env-file', '--index', '--default-index', '--script')


def _wrapped(command: list[str]) -> list[str] | None:
    """The argv a transparent launcher (env, uv run, npx, timeout, nice, command, exec) runs, or None."""
    name = _program(command)
    if name == 'uv':
        if len(command) < 2 or command[1] != 'run':
            return None
        values, positionals, rest = _UV_RUN_VALUES, 0, command[2:]
    elif name in _LAUNCHERS:
        (values, positionals), rest = _LAUNCHERS[name], command[1:]
    else:
        return None
    index = 0
    while index < len(rest):
        argument = rest[index]
        if argument == '--':
            index += 1
            break
        if argument.startswith('-') and argument != '-':
            index += 2 if argument in values else 1
        elif name == 'env' and '=' in argument:
            index += 1
        elif name == 'nice' and argument.lstrip('-').isdigit():
            index += 1
        else:
            break
    rest = rest[index + positionals:]
    return rest or None


def forbidden_interpreter(command: list[str], resolve=None) -> str | None:
    """The INLINE_INTERPRETERS entry the command runs, or None; a script or module run by an interpreter is allowed.

    Transparent launchers are looked through, and with ``resolve`` (name -> executable path or None) the
    real file's name is checked too, so a renamed symlink to a shell is still a shell.
    """
    for _ in range(len(command)):
        names = {_program(command)}
        resolved = resolve(command[0]) if resolve else None
        if resolved:
            names.add(_program([os.path.realpath(resolved)]))
        if names & set(SHELL_NAMES):
            return sorted(names & set(SHELL_NAMES))[0]
        if any(_PYTHON.match(name) for name in names) and _inline_option(command[1:], ('-c',), ('-W', '-X')):
            return 'python -c'
        if any(_NODE.match(name) for name in names) and _inline_option(
                command[1:], ('-e', '-p', '--eval', '--print'), ('-r', '--require', '--import', '--loader')):
            return 'node -e'
        inner = _wrapped(command)
        if inner is None:
            return None
        command = inner
    return None


def validate_interpreter_allow(value) -> list[str]:
    if (not isinstance(value, list) or len(set(map(str, value))) != len(value)
            or not all(isinstance(name, str) and name in INLINE_INTERPRETERS for name in value)):
        raise WorkflowError('INVALID_INTERPRETER_ALLOW',
                            f'interpreter_allow must list distinct entries from {list(INLINE_INTERPRETERS)}')
    return value


def is_noop_command(command: list[str]) -> bool:
    """A known argv that succeeds without checking anything: true, :, exit 0, or a shell running only those."""
    name = _program(command)
    if name in ('true', ':') or [part.strip() for part in command] in (['exit', '0'], ['exit'], ['exit 0']):
        return True
    return (name in SHELL_NAMES and len(command) == 3 and command[1] == '-c'
            and command[2].strip() in NOOP_SCRIPTS)


def runner_identity(executable: str) -> dict:
    """The resolved runner path and the sha256 of the bytes it executes."""
    import hashlib
    digest = hashlib.sha256()
    with open(executable, 'rb') as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b''):
            digest.update(chunk)
    return {'path': executable, 'sha256': digest.hexdigest()}
