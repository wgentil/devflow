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
