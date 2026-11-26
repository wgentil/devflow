"""Batched `git check-ignore` lookups with a per-process, per-path cache."""
from __future__ import annotations
import os
import subprocess
from pathlib import Path
from .store import WorkflowError
from .subprocess_env import minimal_env

# root -> relative -> (stamp, ignored); one entry per path, each guarded by its own stamp.
_MEMO: dict[str, dict[str, tuple[tuple, bool]]] = {}


def _stamp(root: Path, relatives: list[str]) -> tuple:
    """Cheap staleness key: mtimes of every .gitignore that can govern these paths, and info/exclude."""
    directories = {Path()}
    for rel in relatives:
        parent = Path(rel).parent
        directories.update([parent, *parent.parents])
    files = sorted(str(d / '.gitignore') for d in directories) + [str(Path('.git') / 'info' / 'exclude')]
    stamp = []
    for name in files:
        try:
            stamp.append(os.stat(root / name).st_mtime_ns)
        except OSError:
            stamp.append(None)
    return tuple(stamp)


def prefetch(root: Path, relatives: list[str]) -> None:
    """Fill the cache for every uncached path with one `git check-ignore` call (none if all are cached)."""
    cache = _MEMO.setdefault(str(root), {})
    stamps = {rel: _stamp(Path(root), [rel]) for rel in dict.fromkeys(relatives)}
    misses = [rel for rel, stamp in stamps.items() if rel not in cache or cache[rel][0] != stamp]
    if not misses:
        return
    payload = ''.join(f'{rel}\0' for rel in misses).encode('utf-8')
    try:
        result = subprocess.run(['git', 'check-ignore', '--no-index', '--stdin', '-z'], cwd=root, input=payload,
                                capture_output=True, check=False, timeout=60, env=minimal_env())
    except (OSError, subprocess.SubprocessError) as exc:
        raise WorkflowError('INGEST_IGNORE_CHECK_FAILED', f'git check-ignore could not run: {exc}') from exc
    if result.returncode not in (0, 1):
        raise WorkflowError('INGEST_IGNORE_CHECK_FAILED', result.stderr.decode('utf-8', 'replace').strip() or 'git check-ignore failed')
    found = {part.decode('utf-8', 'surrogateescape') for part in result.stdout.split(b'\0') if part}
    for rel in misses:
        cache[rel] = (stamps[rel], rel in found)


def ignored_paths(root: Path, relatives: list[str]) -> set[str]:
    """Return the subset of repository-relative paths that gitignore rules exclude."""
    prefetch(root, relatives)
    cache = _MEMO[str(root)]
    return {rel for rel in relatives if cache[rel][1]}
