"""Resolve known Windows host shims without evaluating batch/shell text."""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import shutil

from .subprocess_env import find_executable

PACKAGES = {'codex': '@openai/codex', 'claude': '@anthropic-ai/claude-code'}


def resolve_native_argv(argv: list[str], *, platform_name: str | None = None, path: str | None = None) -> list[str]:
    """`path`, when given, is the launch PATH: node.exe is then found on its absolute entries only."""
    platform_name = os.name if platform_name is None else platform_name
    if platform_name != 'nt' or not argv:
        return list(argv)
    requested = Path(argv[0])
    host = requested.stem.lower()
    if host not in PACKAGES:
        return list(argv)
    if requested.parent != Path('.') or requested.is_absolute():
        executable = requested
    else:
        located = shutil.which(argv[0])
        if not located:
            raise OSError(f'{host} executable is unavailable')
        executable = Path(located)
    if not executable.is_file():
        raise OSError(f'{host} executable is unavailable')
    if executable.suffix.lower() == '.exe':
        return [str(executable.resolve()), *argv[1:]]
    if executable.suffix.lower() not in {'.cmd', '.bat', '.ps1'}:
        raise OSError(f'{host} needs a native executable or recognized npm launcher')
    # Read package metadata, never the wrapper's command text.
    candidates = [executable.parent / 'node_modules' / PACKAGES[host]]
    if executable.parent.name.lower() == '.bin':
        candidates.append(executable.parent.parent / PACKAGES[host])
    matches = []
    for package in candidates:
        manifest = package / 'package.json'
        if not manifest.is_file():
            continue
        try:
            metadata = json.loads(manifest.read_text(encoding='utf-8'))
            if not isinstance(metadata, dict) or metadata.get('name') != PACKAGES[host]:
                raise ValueError('unexpected package identity')
            declared = metadata.get('bin')
            entry_name = declared.get(host) if isinstance(declared, dict) else declared
            if not isinstance(entry_name, str) or not entry_name:
                raise ValueError('missing host entry point')
            entry = (package / entry_name).resolve()
            if not entry.is_relative_to(package.resolve()) or not entry.is_file():
                raise ValueError('host entry point is missing or outside its package')
            matches.append(entry)
        except (OSError, ValueError, TypeError) as exc:
            raise OSError(f'{host} npm package entry is unavailable or invalid') from exc
    if len(matches) != 1:
        raise OSError(f'{host} npm package entry is missing or ambiguous')
    entry = matches[0]
    if entry.suffix.lower() == '.exe':
        return [str(entry), *argv[1:]]
    if entry.suffix.lower() not in {'.js', '.cjs', '.mjs'}:
        raise OSError(f'{host} npm entry is not a supported executable or JavaScript file')
    node = shutil.which('node.exe') if path is None else find_executable('node.exe', path, platform_name='nt')
    if not node or Path(node).suffix.lower() != '.exe' or not Path(node).is_file():
        raise OSError(f'{host} npm installation requires a native Node executable')
    return [str(Path(node).resolve()), str(entry), *argv[1:]]


# The quoted script path in npm's generated wrappers: "%dp0%\..." or "%~dp0\..." (cmd), "$basedir/..." (ps1).
_SHIM_TARGET = re.compile(r'"(?:%dp0%|%~dp0|\$basedir)[\\/]([^"%$]+)"')


def npm_shim_reading(shim) -> tuple[Path | None, str]:
    """The package entry a standard npm `.cmd`/`.ps1` wrapper starts, read as text and never evaluated.

    Returns (entry, 'static'), or (None, 'unrecognized-form') when the text is not the standard form or names
    no single entry, or (None, 'target-missing') when the named entry does not exist. A named entry outside
    the `node_modules` the wrapper belongs to (its sibling, or its parent for a local `.bin`) raises
    ValueError: that wrapper has been altered, not merely written differently.
    """
    shim = Path(shim)
    try:
        text = shim.read_text(encoding='utf-8')
    except (OSError, UnicodeError):
        return None, 'unrecognized-form'
    targets = {match.replace('\\', '/') for match in _SHIM_TARGET.findall(text)}
    targets = {target for target in targets if target.lower() not in {'node.exe', 'node'}}
    if len(targets) != 1:
        return None, 'unrecognized-form'
    modules = (shim.parent.parent if shim.parent.name.lower() == '.bin' else shim.parent / 'node_modules').resolve()
    entry = (shim.parent / targets.pop()).resolve()
    if not entry.is_relative_to(modules):
        raise ValueError('npm shim names an entry outside its node_modules')
    if not entry.is_file():
        return None, 'target-missing'
    return entry, 'static'


def npm_shim_target(shim) -> Path | None:
    """The entry from npm_shim_reading, or None; an escaping entry still raises ValueError."""
    return npm_shim_reading(shim)[0]
