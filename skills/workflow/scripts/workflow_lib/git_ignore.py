"""Batched `git check-ignore` lookups with a per-process memo."""
from __future__ import annotations
import subprocess
from pathlib import Path
from .store import WorkflowError

_MEMO: dict[tuple[str, tuple[str, ...]], frozenset[str]] = {}

def ignored_paths(root: Path, relatives: list[str]) -> set[str]:
    """Return the subset of repository-relative paths that gitignore rules exclude."""
    key = (str(root), tuple(relatives))
    if key not in _MEMO:
        found: set[str] = set()
        if relatives:
            payload = ''.join(f'{rel}\0' for rel in relatives).encode('utf-8')
            try:
                result = subprocess.run(['git', 'check-ignore', '--no-index', '--stdin', '-z'], cwd=root, input=payload,
                                        capture_output=True, check=False, timeout=60)
            except (OSError, subprocess.SubprocessError) as exc:
                raise WorkflowError('INGEST_IGNORE_CHECK_FAILED', f'git check-ignore could not run: {exc}') from exc
            if result.returncode not in (0, 1):
                raise WorkflowError('INGEST_IGNORE_CHECK_FAILED', result.stderr.decode('utf-8', 'replace').strip() or 'git check-ignore failed')
            found = {part.decode('utf-8', 'surrogateescape') for part in result.stdout.split(b'\0') if part}
        _MEMO[key] = frozenset(found)
    return set(_MEMO[key])
