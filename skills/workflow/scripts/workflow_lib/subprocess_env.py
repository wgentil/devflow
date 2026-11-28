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
# Worker-only (ruling R25): Claude's config, API auth and endpoint, proxy and CA settings, passed when set.
# USER lets the Claude CLI find its claude.ai login in the macOS keychain (without it: "Not logged in").
# GitHub credentials (GITHUB_TOKEN, GH_TOKEN) are never worker names.
WORKER_CLAUDE_NAMES = ('USER', 'CLAUDE_CONFIG_DIR', 'ANTHROPIC_API_KEY', 'ANTHROPIC_AUTH_TOKEN', 'ANTHROPIC_BASE_URL',
                       'HTTPS_PROXY', 'HTTP_PROXY', 'NO_PROXY', 'https_proxy', 'http_proxy', 'no_proxy',
                       'NODE_EXTRA_CA_CERTS', 'SSL_CERT_FILE')
# The Codex app-server's additions to the minimal environment (ruling R31): its home, OpenAI auth and endpoint,
# proxy and CA settings, passed when set. GitHub credentials are never among them.
WORKER_CODEX_NAMES = ('CODEX_HOME', 'OPENAI_API_KEY', 'OPENAI_BASE_URL', 'OPENAI_ORG_ID',
                      'HTTPS_PROXY', 'HTTP_PROXY', 'NO_PROXY', 'https_proxy', 'http_proxy', 'no_proxy',
                      'NODE_EXTRA_CA_CERTS', 'SSL_CERT_FILE')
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


def gate_env(allow=None, supplied: dict | None = None) -> dict[str, str]:
    """A gate's environment: minimal_env(allow=allow), with values supplied as data for names on ``allow``.

    Auto-repair sends env_allow values this way so DevFlow's own CLI never runs with them in its
    environment (a PYTHONPATH or LD_PRELOAD meant for the gate would otherwise run code in DevFlow).
    A supplied name not on ``allow`` is refused, never applied.
    """
    env = minimal_env(allow=allow)
    if supplied:
        # A NUL cannot be in an environment value; refused here, before any gate record, not at launch.
        if not isinstance(supplied, dict) or not all(isinstance(k, str) and isinstance(v, str) and '\x00' not in v
                                                     for k, v in supplied.items()):
            raise WorkflowError('INVALID_GATE_ENV', 'gate environment values must be an object of strings without NUL')
        names = set(validate_env_allow(list(allow))) if allow else set()
        refused = sorted(set(supplied) - names)
        if refused:
            raise WorkflowError('GATE_ENV_NOT_ALLOWED', 'gate environment values name variables not on env_allow',
                                {'names': refused})
        env.update(supplied)
    return env


def _on_disk_spelling(path: str) -> str:
    """``path`` with its final component spelled as the directory lists it (``python.exe``, not ``python.EXE``)."""
    directory, name = os.path.split(path)
    try:
        entries = os.listdir(directory or os.curdir)
    except OSError:
        return path
    if name in entries:
        return path
    for entry in entries:
        if entry.casefold() == name.casefold():
            return os.path.join(directory, entry)
    return path


def _pathext_file(path: str, env: dict[str, str]) -> str | None:
    """On Windows, the file ``path`` names once a PATHEXT extension is added (first in PATHEXT order), spelled as
    on disk; None for a name that already has an extension, off Windows, or when no such file exists."""
    if os.name != 'nt' or os.path.splitext(path)[1]:
        return None
    for extension in env.get('PATHEXT', os.environ.get('PATHEXT', _DEFAULT_PATHEXT)).split(';'):
        if extension and os.path.isfile(path + extension):
            return _on_disk_spelling(path + extension)
    return None


def resolve_command(command: list[str], root: Path, env: dict[str, str]) -> list[str] | None:
    """Argv to execute, or None if unavailable.

    A relative command containing a path separator is taken against the repository root (ruling R50). argv[0]
    is the canonical root joined with the normalized command, whose own components stay unresolved: a venv
    interpreter link keeps the path its prefix comes from, and every caller gets the same path whatever spelling
    of the root it passes (harden configure records it; gates compare it). That path must stay inside the
    repository, no directory on it (from the root down) may resolve outside it, and its canonical target must be
    inside it too, unless the path is a venv interpreter: a file in ``<venv>/bin`` (``<venv>\\Scripts`` on Windows,
    any case) where ``<venv>`` and ``<venv>/pyvenv.cfg`` resolve inside the repository. Windows follows the same
    rules. A command path without an extension resolves through PATHEXT at that exact path (the on-disk spelling is
    returned), and every rule above applies to the file found. A bare name returns the directory entry's own spelling.
    launch_executable() hashes that canonical target. A bare name is looked up on the environment's PATH. Either
    way the absolute path checked is the one executed.
    """
    first = command[0]
    if os.path.isabs(first):
        extended = _pathext_file(first, env)
        return [extended or first, *command[1:]]
    if '/' in first or os.sep in first:
        base = Path(root).resolve()
        lexical = os.path.normpath(os.path.join(base, first))
        lexical = _pathext_file(lexical, env) or lexical
        directory = os.path.dirname(lexical)
        if lexical == str(base) or not Path(lexical).is_relative_to(base):
            return None

        def inside(path) -> bool:
            return Path(os.path.realpath(path)).is_relative_to(base)
        # Every directory from the root down to the file's must resolve inside: a link that leaves the repository
        # and links back (bounce -> /outside/venv, whose bin links into the repository) is refused.
        prefix = base
        for part in Path(directory).relative_to(base).parts:
            prefix = prefix / part
            if not inside(prefix):
                return None
        if not inside(lexical):
            # Outside the repository only as a venv interpreter link: in <venv>/bin (Scripts on Windows, any case),
            # with the venv root and its pyvenv.cfg in the repository.
            name = os.path.basename(directory)
            scripts = name.lower() == 'scripts' if os.name == 'nt' else name == 'bin'
            venv = os.path.dirname(directory)
            marker = os.path.join(venv, 'pyvenv.cfg')
            if not (scripts and Path(venv).is_relative_to(base) and inside(venv)
                    and os.path.isfile(marker) and inside(marker)):
                return None
        if not (os.path.isfile(lexical) and os.access(lexical, os.X_OK)):
            return None
        return [lexical, *command[1:]]
    base = Path(root).resolve()
    # Relative PATH entries (and a relative result) mean the repository, where the command runs, never
    # this process's working directory; the absolute path checked here is hashed and executed.
    search = os.pathsep.join(entry if os.path.isabs(entry) else str(base / entry)
                             for entry in env.get('PATH', os.defpath).split(os.pathsep))
    if os.name == 'nt':
        # shutil.which decides from sys.platform and returns the PATHEXT spelling (python.EXE); find_executable
        # follows os.name, and the directory entry's own spelling is what is hashed and launched.
        found = find_executable(first, search, pathext=env.get('PATHEXT'))
        return [_on_disk_spelling(found), *command[1:]] if found else None
    found = shutil.which(first, path=search)
    if found and not os.path.isabs(found):
        found = str(base / found)
        if not (os.path.isfile(found) and os.access(found, os.X_OK)):
            return None
    return [found, *command[1:]] if found else None


def absolute_path(value: str | None, *, path_module=None) -> str:
    """PATH with only its absolute entries: no relative or empty entry, so nothing resolves from a working directory.

    Windows (`ntpath`) entries lose surrounding quotes, and only drive-letter (`C:\\...`) or UNC entries count:
    a root-relative `\\tools` or drive-relative `C:tools` depends on the current drive or directory.
    """
    module = os.path if path_module is None else path_module
    windows = module.__name__ == 'ntpath'
    kept = []
    for entry in (value or '').split(module.pathsep):
        if windows:
            entry = entry.strip('"')
            drive, rest = module.splitdrive(entry)
            if not drive or not (drive.startswith(('\\\\', '//')) or rest[:1] in ('\\', '/')):
                continue
        elif not entry or not module.isabs(entry):
            continue
        kept.append(entry)
    return module.pathsep.join(kept)


_DEFAULT_PATHEXT = '.COM;.EXE;.BAT;.CMD'


def find_executable(name: str, path_value: str | None, *, platform_name: str | None = None,
                    pathext: str | None = None) -> str | None:
    """A bare name searched over the absolute PATH entries only, in order (ruling R39).

    Unlike shutil.which, the current directory is never searched, on Windows included. On Windows a name
    without an extension tries each PATHEXT extension in order; a name with one is taken as given.
    Gates keep resolve_command's project-relative lookup; this is for trusted hosts and their interpreter.
    """
    platform_name = os.name if platform_name is None else platform_name
    if not name or re.search(r'[\\/]', name):
        return None
    candidates = [name]
    if platform_name == 'nt' and not os.path.splitext(name)[1]:
        extensions = os.environ.get('PATHEXT', _DEFAULT_PATHEXT) if pathext is None else pathext
        candidates = [name + extension for extension in extensions.split(';') if extension]
    for entry in absolute_path(path_value).split(os.pathsep):
        if not entry:
            continue
        for candidate in candidates:
            target = os.path.join(entry, candidate)
            if os.path.isfile(target) and (platform_name == 'nt' or os.access(target, os.X_OK)):
                return target
    return None


WINDOWS_SHELLS = ('cmd', 'powershell', 'pwsh')
SHELL_NAMES = ('sh', 'bash', 'zsh', 'dash', 'ksh', 'mksh', 'fish', 'ash', 'csh', 'tcsh', 'rbash', 'nu', *WINDOWS_SHELLS)
INLINE_INTERPRETERS = (*SHELL_NAMES, 'python -c', 'node -e')
_WINDOWS_EXTENSIONS = ('.exe', '.com', '.cmd', '.bat', '.ps1')
_PYTHON = re.compile(r'python(\d+(\.\d+)*)?(\.exe)?\Z')
_NODE = re.compile(r'node(js)?(\.exe)?\Z')
NOOP_SCRIPTS = ('true', ':', 'exit 0', 'exit')


def _program(command: list[str]) -> str:
    # Case-insensitive filesystems run BASH as bash; Windows ignores quotes, trailing dots and spaces.
    name = re.split(r'[\\/]', command[0].strip(' "\'').rstrip('. '))[-1].strip(' "\'').rstrip('. ').lower()
    if name.endswith('.exe'):
        return name[:-4]
    for extension in _WINDOWS_EXTENSIONS:
        if name.endswith(extension) and name[:-len(extension)] in WINDOWS_SHELLS:
            return name[:-len(extension)]
    return name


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


# Transparent launchers and the options whose meaning is certain: (value options, flags, leading positionals).
# Any other option, or a command-string option such as env -S or npx -c, makes the wrapped program uncertain.
_LAUNCHERS = {
    'env': (('-u', '--unset', '-C', '--chdir'), ('-i', '--ignore-environment'), 0),
    'npx': (('-p', '--package'), ('-y', '--yes', '--no'), 0),
    'timeout': (('-s', '--signal', '-k', '--kill-after'), ('--preserve-status', '--foreground', '-v', '--verbose'), 1),
    'nice': (('-n', '--adjustment'), (), 0),
    'command': ((), ('-p',), 0),
    'exec': (('-a',), ('-c', '-l'), 0),
    'uv run': (('--with', '--with-requirements', '--python', '-p', '--project', '--directory', '--package', '--extra',
                '--group', '--no-group', '--only-group', '--env-file', '--index', '--default-index'),
               ('--isolated', '--no-project', '--frozen', '--locked', '--no-sync', '--all-extras', '--no-dev',
                '--all-groups', '--refresh', '--reinstall', '--no-editable', '--script',
                '--quiet', '-q', '--verbose', '-v', '--offline', '--active', '--no-cache'), 0),
}
# uv global options accepted before `run`: (value options, flags).
_UV_GLOBAL = (('--directory', '--project', '--color', '--python'),
              ('-q', '--quiet', '-v', '--verbose', '--no-cache', '--offline', '--native-tls', '--no-progress'))
# Options after which the launcher runs a Python module, never one of the inline forms.
_MODULE_OPTIONS = {'uv run': ('-m', '--module')}
_LAUNCHER_FORM = re.compile(r'(env|npx|timeout|nice|command|exec|uv run) -\S*\Z')


def _launcher(names: set[str], command: list[str]) -> tuple[str | None, list[str] | str] | None:
    """(launcher name, arguments after it) when argv[0] is a listed launcher, (None, 'uv option') when uv's
    global options are uncertain, or None when the command launches nothing (such as `uv pip`)."""
    if 'uv' in names:
        values, flags = _UV_GLOBAL
        index = 1
        while index < len(command):
            argument = command[index]
            option = argument.split('=', 1)[0] if argument.startswith('--') else argument
            if argument == 'run':
                return 'uv run', command[index + 1:]
            if not argument.startswith('-') or argument == '-':
                return None
            if option in flags and option == argument:
                index += 1
            elif option in values:
                index += 1 if '=' in argument else 2
            else:
                return None, f'uv {option}'
        return None
    name = next((name for name in sorted(names) if name in _LAUNCHERS and name != 'uv run'), None)
    return (name, command[1:]) if name else None


def _wrapped(name: str, rest: list[str]) -> tuple[list[str] | None, str | None]:
    """(wrapped argv, None) for a certain form, or (None, 'launcher option') when the wrapped program is uncertain."""
    values, flags, positionals = _LAUNCHERS[name]
    index = 0
    while index < len(rest):
        argument = rest[index]
        if argument == '--':
            index += 1
            break
        if argument == '-' or argument.startswith('-'):
            option = argument.split('=', 1)[0] if argument.startswith('--') else argument
            if name == 'nice' and argument[1:].isdigit():
                index += 1
            elif option in flags and option == argument:
                index += 1
            elif option in _MODULE_OPTIONS.get(name, ()):
                return None, None  # Runs a Python module, never an inline form.
            elif option in values:
                index += 1 if '=' in argument else 2
            elif len(argument) > 2 and not argument.startswith('--') and argument[:2] in values:
                index += 1  # A short value option with its value attached, such as nice -n5.
            else:
                return None, f'{name} {option}'
        elif name == 'env' and '=' in argument:
            index += 1
        else:
            break
    rest = rest[index + positionals:]
    return (rest or None), None


def forbidden_interpreter(command: list[str], resolve=None) -> str | None:
    """The interpreter_allow entry the command needs, or None; a script or module run by an interpreter is allowed.

    Transparent launchers are looked through, and with ``resolve`` (name -> executable path or None) the
    real file's name is checked too, so a renamed symlink to a shell is still a shell. A launcher whose
    wrapped program is uncertain fails closed with its exact form, such as 'env -S'.
    """
    for _ in range(len(command)):
        names = {_program(command)}
        resolved = resolve(command[0]) if resolve else None
        if resolved:
            names.add(_program([os.path.realpath(resolved)]))
        if names & set(SHELL_NAMES):
            return sorted(names & set(SHELL_NAMES))[0]
        if 'busybox' in names and len(command) > 1 and _program(command[1:]) in SHELL_NAMES:
            return _program(command[1:])
        if any(_PYTHON.match(name) for name in names) and _inline_option(command[1:], ('-c',), ('-W', '-X')):
            return 'python -c'
        if any(_NODE.match(name) for name in names) and _inline_option(
                command[1:], ('-e', '-p', '--eval', '--print'), ('-r', '--require', '--import', '--loader')):
            return 'node -e'
        launcher = _launcher(names, command)
        if launcher is None:
            return None
        inner, uncertain = (None, launcher[1]) if launcher[0] is None else _wrapped(*launcher)
        if uncertain:
            return uncertain
        if inner is None:
            return None
        command = inner
    return None


def validate_interpreter_allow(value) -> list[str]:
    """Distinct entries: an inline interpreter, or an exact launcher form such as 'env -S'."""
    if (not isinstance(value, list) or len(set(map(str, value))) != len(value)
            or not all(isinstance(name, str) and (name in INLINE_INTERPRETERS or _LAUNCHER_FORM.match(name))
                       for name in value)):
        raise WorkflowError('INVALID_INTERPRETER_ALLOW',
                            f'interpreter_allow must list distinct entries from {list(INLINE_INTERPRETERS)} '
                            'or launcher forms such as "env -S"')
    return value


def is_noop_command(command: list[str]) -> bool:
    """A known argv that succeeds without checking anything: true, :, exit 0, or a shell running only those."""
    name = _program(command)
    if name in ('true', ':') or [part.strip() for part in command] in (['exit', '0'], ['exit'], ['exit 0']):
        return True
    if name in WINDOWS_SHELLS:
        return _windows_shell_noop(name, command[1:])
    return (name in SHELL_NAMES and len(command) == 3 and command[1] in ('-c', '--commands')
            and command[2].strip() in NOOP_SCRIPTS)


def _windows_shell_noop(name: str, arguments: list[str]) -> bool:
    """cmd, powershell or pwsh running only a no-op, after any leading options such as /s or -NoProfile."""
    for index, argument in enumerate(arguments):
        lowered = argument.lower()
        if name == 'cmd':
            if lowered in ('/c', '/k'):
                return ' '.join(arguments[index + 1:]).strip() in NOOP_SCRIPTS
            if lowered.startswith('/'):
                continue
        else:
            if len(lowered) > 1 and lowered[0] in '-/' and 'command'.startswith(lowered[1:]) and lowered[1] == 'c':
                return ' '.join(arguments[index + 1:]).strip() in NOOP_SCRIPTS
            if lowered[:1] in ('-', '/'):
                continue
        return False
    return False


def launch_executable(argv: list[str]) -> str:
    """The file a resolved argv runs: argv[0]'s realpath, taken once before launch and hashed.

    The process is still launched as argv[0] (ruling R47): a symlinked venv interpreter finds its prefix from the path
    it is exec'd as. runner_still_selected() checks after the run that argv[0] still led to this same file."""
    return os.path.realpath(argv[0])


def runner_still_selected(argv: list[str], executable: str, identity: dict) -> bool:
    """After the run: argv[0] still resolves to the file hashed before launch, with the same sha256 (no new lookup)."""
    try:
        current = launch_executable(argv)
        return current == executable and runner_identity(current)['sha256'] == identity['sha256']
    except OSError:
        return False


def selected_runner(argv: list[str], executable: str) -> dict:
    """The proof/config identity of a resolved runner: path argv[0] as resolved, sha256 of the file that is launched."""
    return {'path': argv[0], 'sha256': runner_identity(executable)['sha256']}


def runner_identity(executable: str) -> dict:
    """The resolved runner path and the sha256 of the bytes it executes."""
    import hashlib
    digest = hashlib.sha256()
    with open(executable, 'rb') as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b''):
            digest.update(chunk)
    return {'path': executable, 'sha256': digest.hexdigest()}
