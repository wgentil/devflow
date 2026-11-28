"""Visible repository specifications and exact-content pair receipts."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile

from .bounded_io import over_limit_error, read_capped
from .limits import limit_at
from .git_ignore import ignored_paths, prefetch
from .specs import content_hash, render_spec, render_legacy_spec, validate_spec
from .store import WorkflowError


def prefetch_spec_pairs(repo: Path, relative_jsons: list[str]) -> None:
    """One Git call for every pair path of several specs; invalid entries still fail in `_paths`."""
    repo = Path(repo).resolve()
    relatives = []
    for relative_json in relative_jsons:
        path = Path(relative_json)
        if path.is_absolute() or '..' in path.parts or path.suffix != '.json':
            continue
        for target in (repo / path, repo / path.with_suffix('.md')):
            resolved = target.resolve()
            if resolved.is_relative_to(repo):
                relatives += [p.relative_to(repo).as_posix() for p in {target, resolved}
                              if not any(part in {'.git', '.devflow'} for part in p.relative_to(repo).parts)]
    try:
        prefetch(repo, relatives)
    except WorkflowError:
        pass


def _paths(repo: Path, relative_json: str) -> tuple[Path, Path]:
    repo = Path(repo).resolve()
    path = Path(relative_json)
    if path.is_absolute() or '..' in path.parts or path.suffix != '.json':
        raise WorkflowError('SPEC_PATH_ESCAPE', 'specification must use a relative .json path within the repository')
    paths = (repo / path, repo / path.with_suffix('.md'))
    checks = []
    for target in paths:
        resolved = target.resolve()
        if not resolved.is_relative_to(repo):
            checks.append(None)
            continue
        relative_paths = {target.relative_to(repo), resolved.relative_to(repo)}
        for relative_path in relative_paths:
            if any(part in {'.git', '.devflow'} for part in relative_path.parts):
                checks.append(None)
            else:
                checks.append(relative_path.as_posix())
    relatives = list(dict.fromkeys(c for c in checks if c is not None))
    try:
        ignored = ignored_paths(repo, relatives)
    except WorkflowError:
        ignored = None
    for relative in checks:
        if relative is None:
            raise WorkflowError('SPEC_PATH_ESCAPE', 'specification path escapes the visible repository')
        if ignored is None:
            raise WorkflowError('SPEC_REPO_INVALID', 'specification repository must be a Git working tree')
        if relative in ignored:
            raise WorkflowError('SPEC_PATH_IGNORED', f'specification path is ignored: {relative}')
    return paths


def _receipt(repo: Path, json_path: Path, md_path: Path, spec: dict, markdown: bytes) -> dict:
    return {'json_path': json_path.relative_to(repo).as_posix(),
            'markdown_path': md_path.relative_to(repo).as_posix(),
            'content_hash': content_hash(spec), 'markdown_hash': hashlib.sha256(markdown).hexdigest()}


def read_spec_pair(repo: Path, relative_json: str, *, lenient: bool = False) -> dict:
    """Read and verify a specification pair. The read cap is the repository's effective ``repository.read_max_bytes``;
    ``lenient`` (a guard that must not block on settings) leaves the defaults when the settings are malformed."""
    repo = Path(repo).resolve()
    json_path, md_path = _paths(repo, relative_json)
    cap = limit_at('repository.read_max_bytes', repo, lenient=lenient)
    try:
        raw, omitted = read_capped(json_path, cap['value'])
        markdown, omitted_md = (None, None) if omitted else read_capped(md_path, cap['value'])
    except FileNotFoundError as exc:
        raise WorkflowError('SPEC_PAIR_MISSING', 'both specification JSON and Markdown files are required') from exc
    except OSError as exc:
        raise WorkflowError('SPEC_PAIR_UNREADABLE', str(exc)) from exc
    if omitted or omitted_md:
        raise over_limit_error('SPEC_PAIR_OVER_LIMIT', 'specification file exceeds the read limit', omitted or omitted_md, cap)
    try:
        spec = json.loads(raw)
    except (ValueError, UnicodeError) as exc:
        raise WorkflowError('SPEC_PAIR_INVALID', 'specification JSON is invalid') from exc
    validate_spec(spec)
    if markdown not in (render_spec(spec).encode('utf-8'), render_legacy_spec(spec).encode('utf-8')):
        raise WorkflowError('SPEC_PAIR_MISMATCH', 'Markdown does not match the deterministic specification rendering')
    return {'spec': spec, **_receipt(repo, json_path, md_path, spec, markdown)}


def write_spec_pair(repo: Path, relative_json: str, spec: dict, *, overwrite: bool = True) -> dict:
    repo = Path(repo).resolve()
    validate_spec(spec)
    json_path, md_path = _paths(repo, relative_json)
    contents = (json.dumps(spec, ensure_ascii=False, sort_keys=True, indent=2) + '\n', render_spec(spec))
    temporary = []
    created = []
    try:
        for target, content in zip((json_path, md_path), contents):
            target.parent.mkdir(parents=True, exist_ok=True)
            fd, name = tempfile.mkstemp(prefix=f'.{target.name}.', suffix='.tmp', dir=target.parent)
            temporary.append(name)
            with os.fdopen(fd, 'w', encoding='utf-8', newline='\n') as handle:
                handle.write(content)
                handle.flush()
                os.fsync(handle.fileno())
        _paths(repo, relative_json)
        for name, target in zip(temporary, (json_path, md_path)):
            if overwrite:
                os.replace(name, target)
            else:
                try:
                    os.link(name, target)
                except FileExistsError as exc:
                    for owned in created:
                        owned.unlink()
                    raise WorkflowError('SPEC_TARGET_EXISTS', 'migration target already exists') from exc
                created.append(target)
        result = read_spec_pair(repo, relative_json)
        return {key: value for key, value in result.items() if key != 'spec'}
    finally:
        for name in temporary:
            try:
                os.unlink(name)
            except FileNotFoundError:
                pass


def assert_repo_spec_approval(repo: Path, record: dict, *, lenient: bool = False) -> dict:
    current = read_spec_pair(repo, record['json_path'], lenient=lenient)
    if any(current[key] != record.get(key) for key in ('json_path', 'markdown_path', 'content_hash', 'markdown_hash')):
        raise WorkflowError('SPEC_APPROVAL_STALE', 'repository specification pair changed since its receipt')
    return current
