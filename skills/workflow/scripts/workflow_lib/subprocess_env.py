"""One definition of a minimal subprocess environment, and command resolution against a repository."""
from __future__ import annotations

import os
import re
import shutil
from pathlib import Path

from .store import WorkflowError

BASE_NAMES = ('PATH', 'HOME', 'LANG', 'LC_ALL', 'TMPDIR')
WINDOWS_NAMES = ('SYSTEMROOT', 'COMSPEC', 'USERPROFILE', 'APPDATA', 'LOCALAPPDATA', 'TEMP', 'TMP')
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

    A relative command containing a path separator is resolved against the repository root so the
    binary checked is the binary executed; bare names are looked up on the environment's PATH.
    """
    first = command[0]
    if os.path.isabs(first):
        return list(command)
    if '/' in first or os.sep in first:
        target = Path(os.path.normpath(Path(root) / first))
        if not (target.is_file() and os.access(target, os.X_OK)):
            return None
        return [str(target), *command[1:]]
    return list(command) if shutil.which(first, path=env.get('PATH', os.defpath)) else None
