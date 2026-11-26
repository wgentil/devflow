"""Versioned control layout detection; reading a root never initializes it."""
from pathlib import Path
import json
import os
import re
import stat
import subprocess

from .store import WorkflowError
from .subprocess_env import minimal_env

STORAGE_FORMAT = 2
DATABASE_SCHEMA = 1
SUPPORTED_STORAGE_FORMATS = (1, 2)
FORMAT_FILE = 'format.json'
INTENT_FILE = 'maintenance/intent.json'
DATABASE_FILE = 'store-v2/control.sqlite3'
LEGACY_GUARD = {'schema_version': 2, 'sequence': 1, 'operation_id': 'storage-v2-guard',
                'kind': 'storage.upgrade-required', 'payload': {}}

_TRACKED_CLEAR = set()  # (project, root) pairs already proven untracked in this process


def _is_link(info) -> bool:
    attributes = getattr(info, 'st_file_attributes', 0)
    return stat.S_ISLNK(info.st_mode) or bool(attributes & 0x400 and getattr(info, 'st_reparse_tag', 0) & 0x20000000)


def _tracked_pathspec(project, control_root) -> str:
    """The control root as a git pathspec: relative to the project, always with '/' separators."""
    return control_root.relative_to(project).as_posix()


def _enclosing_project(root: Path) -> Path | None:
    for parent in root.parents:
        if (parent / '.git').exists():
            return parent
    return None


def checked_control_root(path, project_root: Path | None = None) -> Path:
    """The resolved control root, after the spelling the caller gave was checked for links.

    Resolving first would follow a link and hide it, so the absolute, unresolved path
    (and its ancestors inside the project) is inspected before any resolve.
    """
    raw = Path(os.path.abspath(Path(path).expanduser()))
    _assert_no_link(project_root, raw)
    if project_root is not None:
        _assert_no_link(None, raw)  # The project may be spelled through an alias; walk the chain of this spelling too.
    return raw.resolve()


def _assert_no_link(project_root: Path | None, control_root: Path) -> None:
    control_root = Path(os.path.abspath(control_root))
    project = Path(os.path.abspath(project_root)) if project_root else _enclosing_project(control_root)
    chain = [control_root]
    if project is not None and control_root.is_relative_to(project):
        chain = [control_root, *(p for p in control_root.parents if p != project and p.is_relative_to(project))]
    for item in chain:
        try:info = item.lstat()
        except (FileNotFoundError, NotADirectoryError):continue
        if _is_link(info):
            raise WorkflowError('STORAGE_PATH_INVALID', 'The control root must not be or pass through a link.')


def _assert_control_root_safe(project_root: Path | None, control_root: Path) -> None:
    """Refuse a control root that repository content could redirect or ship.

    Every component from the project root down to the control root (or just the
    root itself when it lies outside the project) must not be a link, and in a
    git project the root must hold no tracked files. The git check runs once per
    root per process.
    """
    control_root = Path(os.path.abspath(control_root))
    project = Path(os.path.abspath(project_root)) if project_root else _enclosing_project(control_root)
    _assert_no_link(project_root, control_root)
    if project is None or not (project / '.git').exists() or not control_root.is_relative_to(project):
        return
    key = (str(project), str(control_root))
    if key in _TRACKED_CLEAR:
        return
    try:
        listed = subprocess.run(['git', 'ls-files', '--', _tracked_pathspec(project, control_root)], cwd=project,
                                capture_output=True, text=True, encoding='utf-8', timeout=30, env=minimal_env())
    except (OSError, subprocess.SubprocessError) as exc:
        raise WorkflowError('CONTROL_ROOT_UNVERIFIED', 'Could not verify the control root is untracked: ' + str(exc)) from exc
    if listed.returncode != 0:
        raise WorkflowError('CONTROL_ROOT_UNVERIFIED', 'Could not verify the control root is untracked: ' + listed.stderr.strip())
    if listed.stdout.strip():
        raise WorkflowError('CONTROL_ROOT_TRACKED', 'The control root holds files tracked by git; repository content must not supply control state.')
    _TRACKED_CLEAR.add(key)


def confined_path(root: Path, relative: str, *, create_parents: bool = False) -> Path:
    part = Path(relative)
    if part.is_absolute() or '..' in part.parts or '\\' in relative:
        raise WorkflowError('STORAGE_PATH_INVALID', 'Storage paths must stay within the selected control root.')
    root = Path(root)
    try:root_info = root.lstat()
    except (FileNotFoundError, NotADirectoryError):root_info = None
    if root_info is not None and _is_link(root_info):
        raise WorkflowError('STORAGE_PATH_INVALID', 'The control root must not be a link.')
    if create_parents:
        # Resolve an existing root: Windows may spell a missing path differently
        # while another publisher is creating its ancestors.
        root.mkdir(parents=True,exist_ok=True)
    root = root.resolve()
    path = root / part
    if not path.is_relative_to(root):
        raise WorkflowError('STORAGE_PATH_INVALID','Storage path is not lexically within its selected root.')
    for item in (path, *path.parents):
        if item == root:break
        try:info=item.lstat()
        except (FileNotFoundError, NotADirectoryError):continue
        attributes=getattr(info,'st_file_attributes',0)
        tag=getattr(info,'st_reparse_tag',0)
        # Name-surrogate reparse points include junctions/mounted folders.
        if stat.S_ISLNK(info.st_mode) or attributes & 0x400 and tag & 0x20000000:
            raise WorkflowError('STORAGE_PATH_INVALID','Storage links must not redirect managed content.')
        try:resolved=item.resolve(strict=True)
        except FileNotFoundError:
            if attributes & 0x400:
                raise WorkflowError('STORAGE_PATH_INVALID','Cannot prove confinement of an unavailable reparse point.')
            continue
        if not resolved.is_relative_to(root):
            raise WorkflowError('STORAGE_PATH_INVALID','Storage links must not redirect content outside its root.')
    if create_parents:
        path.parent.mkdir(parents=True, exist_ok=True)
        # Recheck after creating directories; cooperative publishers never redirect them.
        return confined_path(root, relative)
    return path


def detect_layout(root: Path) -> dict:
    _assert_control_root_safe(None, Path(root))
    root = Path(root).resolve()
    manifest = confined_path(root, FORMAT_FILE)
    intent = confined_path(root, INTENT_FILE)
    if not manifest.exists():
        if intent.exists():
            return {'layout': 'incomplete', 'storage_format': None, 'root': str(root)}
        events = confined_path(root, 'events')
        if events.exists() and not events.is_dir():
            raise WorkflowError('STORAGE_LAYOUT_INVALID', 'Legacy events path is not a directory.')
        return {'layout': 'legacy' if events.is_dir() else 'uninitialized',
                'storage_format': 1 if events.is_dir() else None, 'root': str(root)}
    try:
        with manifest.open('rb') as stream:
            raw = stream.read(65537)
        if len(raw) > 65536:
            raise ValueError('format manifest exceeds limit')
        value = json.loads(raw)
        if not isinstance(value, dict):
            raise ValueError('format manifest must be an object')
        if type(value.get('storage_format')) is not int or value.get('storage_format') not in SUPPORTED_STORAGE_FORMATS:
            raise WorkflowError('UNSUPPORTED_STORAGE_FORMAT', 'Upgrade the helper before opening this control layout.')
        if value['storage_format'] != STORAGE_FORMAT:
            raise ValueError('legacy roots do not use a v2 format manifest')
        if (type(value.get('database_schema')) is not int or value.get('database_schema') != DATABASE_SCHEMA or value.get('database') != DATABASE_FILE
                or not all(isinstance(value.get(k), str) and re.fullmatch('[0-9a-f]{32}', value[k])
                           for k in ('root_id', 'layout_id'))):
            raise ValueError('unsupported or incomplete database identity')
        database = confined_path(root, value['database'])
        if not database.is_file():
            raise ValueError('selected database is missing')
        guard = confined_path(root, 'events/00000001.json')
        with guard.open('rb') as stream: guard_raw = stream.read(65537)
        if len(guard_raw) > 65536 or json.loads(guard_raw) != LEGACY_GUARD:
            raise ValueError('legacy-client compatibility guard is missing or invalid; preserve the root and resume/verify explicitly')
        return {**value, 'layout': 'v2', 'root': str(root)}
    except WorkflowError:
        raise
    except (OSError, ValueError, TypeError) as exc:
        raise WorkflowError('STORAGE_LAYOUT_INVALID', 'Preserve this root and inspect/resume its storage recovery: ' + str(exc)) from exc
