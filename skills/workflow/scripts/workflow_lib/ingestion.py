"""Scoped deterministic source indexing with provenance and explicit uncertainty."""
from __future__ import annotations
import hashlib, json, os, subprocess
from fnmatch import fnmatchcase
from pathlib import Path
from .bounded_io import read_capped
from .limits import limit_at, limit_error
from .context import literal_repo_path
from .git_ignore import ignored_paths
from .storage_format import _is_link
from .store import WorkflowError
from .subprocess_env import minimal_env

VERSION = '1'

_EXCLUDED_PARTS = {'.git', '.devflow'}

def _link(path: Path) -> bool:
    """A symlink or a Windows reparse point such as a junction (is_symlink alone misses junctions)."""
    try: info = path.lstat()
    except OSError: return False
    return path.is_symlink() or _is_link(info)

def _linked_ancestor(root: Path, candidate: Path) -> bool:
    """True when a directory between the repository root and the candidate is a link, junction or reparse point."""
    return any(_link(parent) for parent in candidate.parents if parent != root and parent.is_relative_to(root))

def _walk(root: Path, top: Path, symlinks: dict) -> list[Path]:
    """Files and links beneath top, never descending into a link, junction or reparse point (each is recorded as an omission)."""
    found = []
    for dirpath, dirnames, filenames in os.walk(top):
        current = Path(dirpath)
        # Excluded directories are skipped silently, as before; nothing beneath them is ever a candidate.
        dirnames[:] = [name for name in dirnames if name not in _EXCLUDED_PARTS]
        for name in sorted(dirnames):
            child = current / name
            if _link(child):
                rel = child.relative_to(root).as_posix()
                symlinks[rel] = {'path': rel, 'reason': 'INGEST_SYMLINK_REFUSED'}
        dirnames[:] = sorted(name for name in dirnames if not _link(current / name))
        found.extend(current / name for name in filenames)
    return sorted(found)

def _in_git_worktree(root: Path) -> bool:
    return any((directory / '.git').exists() for directory in (root, *root.parents))

def _refuse_symlinks(root: Path, path: Path) -> None:
    current = root
    for part in path.relative_to(root).parts:
        current = current / part
        if _link(current): raise ValueError(f'symlink refused inside registered repository: {current.relative_to(root).as_posix()}')

def _canonical(value): return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(',',':'))
def _sha(data): return hashlib.sha256(data).hexdigest()

def ingest_sources(repo: dict, scope: list[str], profile: dict, cache: dict, *, selection_policy: dict | None = None, cache_lookup=None) -> dict:
    root=literal_repo_path(repo.get('location',''))
    if not root.is_dir() or not isinstance(scope,list) or not isinstance(profile,dict) or not isinstance(cache,dict): raise ValueError('invalid repository, scope, profile, or cache')
    extensions=set(profile.get('extensions',[]))
    cap=limit_at('ingest.file_max_bytes', root)
    max_bytes=profile.get('max_file_bytes', cap['value'])
    if isinstance(max_bytes,bool) or not isinstance(max_bytes,int) or max_bytes<1: raise WorkflowError('INVALID_INPUT','max_file_bytes must be a positive integer')
    if max_bytes!=cap['value']: cap={**cap,'value':max_bytes,'source':'argument'}
    selected=[]; excluded=[]; forced_paths=set(); symlinks={}; real={}
    policy = selection_policy or {}
    required = set(policy.get('required_paths', []))
    history = policy.get('history', [])
    explicit_history = [item for item in scope if any(fnmatchcase(item.rstrip('/'), pattern) or item.rstrip('/') == pattern.removesuffix('/**') for pattern in history) and item not in {'.', './'}]
    for item in [*scope, *sorted(required)]:
        lexical=Path(os.path.normpath(root/item))
        if not lexical.is_relative_to(root): raise ValueError('scope path leaves registered repository')
        _refuse_symlinks(root, lexical)
        path=lexical.resolve()
        if not path.is_relative_to(root): raise ValueError('scope path leaves registered repository')
        candidates=[path] if path.is_file() else _walk(root, path, symlinks) if path.is_dir() else []
        for candidate in candidates:
            if _EXCLUDED_PARTS & set(candidate.relative_to(root).parts): continue
            resolved=candidate.resolve()
            real[candidate]=resolved
            # A walked link is omitted; so is anything that resolves outside the repository or into
            # .git/.devflow through a link the platform does not report (such as a junction).
            if _link(candidate) or _linked_ancestor(root, candidate) or not resolved.is_relative_to(root) or _EXCLUDED_PARTS & set(resolved.relative_to(root).parts):
                symlinks[candidate.relative_to(root).as_posix()]={'path':candidate.relative_to(root).as_posix(),'reason':'INGEST_SYMLINK_REFUSED'}
                continue
            if candidate.is_file():
                relative = candidate.relative_to(root).as_posix()
                forced = relative in required or any(relative == p or relative.startswith(p.rstrip('/') + '/') for p in explicit_history)
                if not forced and not policy.get('include_history', False) and any(fnmatchcase(relative, pattern) for pattern in history):
                    excluded.append(relative)
                    continue
                if forced or not extensions or candidate.suffix.lower() in extensions:
                    selected.append(candidate)
                    if forced: forced_paths.add(relative)
    unique=sorted(set(selected))
    relatives=[p.relative_to(root).as_posix() for p in unique]
    # Ignore rules apply to the real path as well as the spelled one, so an alias cannot read an ignored target.
    real_rel={p:real[p].relative_to(root).as_posix() for p in unique}
    ignored=ignored_paths(root, sorted({*relatives, *real_rel.values()})) if _in_git_worktree(root) else set()
    omissions=list(symlinks.values()); kept=[]
    for path in unique:
        rel=path.relative_to(root).as_posix()
        if (rel in ignored or real_rel[path] in ignored) and rel not in forced_paths: continue
        data, too_large = read_capped(path, max_bytes)
        if too_large: omissions.append({'path':rel,'reason':'INGEST_FILE_TOO_LARGE','bytes':too_large['bytes'],**limit_error('INGEST_FILE_TOO_LARGE','ingest.file_max_bytes',too_large['bytes'],cap,'').details}); continue
        kept.append((path, data))
    records=[]; hits=[]
    commit=subprocess.run(['git','rev-parse','HEAD'],cwd=root,capture_output=True,text=True,check=False, encoding='utf-8', env=minimal_env())
    commit_id=commit.stdout.strip() if commit.returncode==0 else None
    for path, data in kept:
        rel=path.relative_to(root).as_posix(); text=data.decode('utf-8')
        identity = {'version':VERSION,'path':rel,'commit':commit_id,'content':_sha(data),'scope':scope,'profile':profile}
        if selection_policy is not None:
            identity.update(version='2', selection_policy=policy)
            identity.pop('commit')
        key=_sha(_canonical(identity).encode())
        if key not in cache and cache_lookup is not None:
            found = cache_lookup(key)
            if found is not None: cache[key] = found
        hits.append(key in cache)
        if key in cache: record={**cache[key], 'commit': commit_id}
        else:
            lines=text.splitlines(); record={'path':rel,'hash':_sha(data),'commit':commit_id,'line_start':1 if lines else 0,'line_end':len(lines),'text':text}
            cache[key]=dict(record)
        records.append(record)
    identity = {'version':VERSION,'commit':commit_id,'scope':scope,'profile':profile,'sources':[(r['path'],r['hash']) for r in records]}
    if selection_policy is not None:
        identity.update(version='2', selection_policy=policy)
    key=_sha(_canonical(identity).encode())
    result = {'schema_version':1,'fingerprint':key,'sources':records,'cache_hit':bool(records) and all(hits)}
    if omissions: result['omissions']=sorted(omissions,key=lambda o:o['path'])
    if selection_policy is not None:
        result['selection'] = {'policy_hash': _sha(_canonical(policy).encode()), 'excluded_paths': sorted(set(excluded)),
            'excluded_count': len(set(excluded)), 'history_patterns': history, 'include_history': policy.get('include_history', False),
            'required_paths': sorted(required)}
    return result


def project_source_index(index: dict, root: Path) -> dict:
    from .context_artifacts import store_context_artifact
    ref = store_context_artifact(root, index, {'kind': 'source-index', 'fingerprint': index['fingerprint']})
    return {**index, **ref, 'sources': [{k: v for k, v in source.items() if k != 'text'} for source in index['sources']],
            'source_count': len(index['sources']), 'output_mode': 'refs'}

def merge_digests(chunks: list[dict]) -> dict:
    by_path={}; conflicts=[]
    for chunk in chunks:
        for source in chunk.get('sources',[]):
            old=by_path.get(source.get('path'))
            if old and old.get('hash') != source.get('hash'):
                conflicts.append({'path':source['path'],'hashes':sorted({old.get('hash'),source.get('hash')})})
            if old:
                old.setdefault('facts',[]).extend(source.get('facts',[]))
            else: by_path[source['path']]=dict(source)
    return {'sources':[by_path[k] for k in sorted(by_path)],'conflicts':conflicts}

def digest_coverage(digest: dict, source_index: dict) -> dict:
    indexed={s.get('path') for s in digest.get('sources',[])}
    paths=set(source_index.get('paths',[]))
    return {'covered':sorted(indexed & paths),'uncovered':sorted(paths-indexed),'coverage':len(indexed & paths)/len(paths) if paths else None}
