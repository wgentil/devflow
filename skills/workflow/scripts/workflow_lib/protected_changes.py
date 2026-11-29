"""Declared protection inventory and exact Git/index/worktree observations."""
import hashlib
import base64
import os
from pathlib import Path
import stat
import subprocess
from .document_units import digest
from .store import WorkflowError
from .subprocess_env import minimal_env


def _git(repo, *args, input=None):
    result = subprocess.run(['git', '--literal-pathspecs','-c','core.fsmonitor=false', *args], cwd=repo, capture_output=True, check=False, env=minimal_env(), input=input)
    if result.returncode: raise WorkflowError('PROTECTION_OBSERVATION_FAILED', result.stderr.decode('utf-8', 'replace'))
    return result.stdout


def snapshot_protected(repo: Path, inventory: dict) -> dict:
    repo = Path(repo).resolve()
    paths = inventory.get('paths')
    if not isinstance(paths, list) or any(not isinstance(p, str) or not p or Path(p).is_absolute() or '..' in Path(p).parts for p in paths):
        raise WorkflowError('INVALID_PROTECTION_INVENTORY', 'Declare repository-relative protected paths.')
    entries = {}
    # Capture-local reuse of verified immutable Git blob bytes only. Index,
    # HEAD and worktree observations below still run separately for each path.
    blob_images = {}
    def blob_image(oid):
        if oid in blob_images:
            return blob_images[oid]
        content = _git(repo, 'cat-file', 'blob', oid)
        encoded = base64.b64encode(content).decode('ascii')
        algorithm = {40: 'sha1', 64: 'sha256'}.get(len(oid))
        if algorithm:
            try:
                identity = hashlib.new(algorithm,
                    b'blob ' + str(len(content)).encode('ascii') + b'\0' + content,
                    usedforsecurity=False).hexdigest()
            except ValueError:
                identity = None
            if identity == oid:
                blob_images[oid] = encoded
        # An unsupported/unverified identity follows the original uncached
        # lookup behavior; cache eligibility never changes a gate decision.
        return encoded
    for name in sorted(set(paths)):
        path = repo / name
        if not path.parent.resolve().is_relative_to(repo):
            raise WorkflowError('PROTECTED_PATH_ESCAPE', 'Protected parent leaves the repository.')
        try:
            info = path.lstat()
            if stat.S_ISLNK(info.st_mode):
                worktree = {'type': 'symlink', 'target': os.readlink(path), 'referent': _symlink_referent(repo,path)}
            elif stat.S_ISREG(info.st_mode):
                content=path.read_bytes()
                worktree = {'type': 'file', 'sha256': hashlib.sha256(content).hexdigest(),
                            'content_base64': base64.b64encode(content).decode('ascii'), 'executable': bool(info.st_mode & 0o111)}
            else:
                raise WorkflowError('INVALID_PROTECTION_INVENTORY', 'Declare individual regular files or symlinks; directories and special files need explicit file scope.')
        except FileNotFoundError:
            worktree = {'type': 'missing'}
        index = _git(repo, 'ls-files', '--stage', '-z', '--', name)
        commit = _git(repo, 'ls-tree', '-z', 'HEAD', '--', name)
        def preimages(raw, index_layer):
            images = []
            for record in raw.split(b'\0'):
                if not record: continue
                metadata = record.split(b'\t', 1)[0].split()
                oid = metadata[1 if index_layer else 2].decode('ascii')
                mode = metadata[0].decode('ascii')
                # Gitlinks identify another repository rather than a blob.
                content = None if mode == '160000' or set(oid) == {'0'} else blob_image(oid)
                images.append({'mode': mode, 'object_id': oid,
                    'stage': metadata[2].decode('ascii') if index_layer else None,
                    'content_base64': content})
            return images
        entries[name] = {'worktree': worktree, 'index': index.hex(), 'commit': commit.hex(),
            'index_preimages': preimages(index, True), 'commit_preimages': preimages(commit, False)}
    return {'schema_version': 1, 'inventory': inventory, 'inventory_hash': digest(inventory), 'entries': entries}


def observe_protected_changes(repo: Path, inventory: dict, baseline: dict) -> dict:
    combined = {**inventory, 'paths': sorted(set(inventory.get('paths', [])) | set(baseline['inventory']['paths']))}
    current = snapshot_protected(repo, combined)
    changed = [name for name in current['entries'] if current['entries'][name] != baseline['entries'].get(name)]
    observation = {'schema_version': 1, 'baseline_hash': digest(baseline), 'before': baseline,
        'after': current, 'inventory_changed': digest(inventory) != baseline['inventory_hash'],
        'changed_paths': changed}
    observation['observation_hash'] = digest(observation)
    return observation


def proposal_repo_ids(proposal: dict) -> set:
    """Repositories that proposed this exact observation (one unless baselines coincide)."""
    ids = proposal.get('repo_ids')
    return set(ids) if isinstance(ids, list) else {proposal.get('repo_id')} - {None}


def protected_content(observation: dict) -> dict:
    """Worktree identity of every protected path: type, sha256, executable bit, symlink target and referent."""
    content = {}
    for name, entry in sorted(observation.get('after', {}).get('entries', {}).items()):
        worktree = entry.get('worktree', {})
        kind = worktree.get('type')
        if kind == 'file':
            content[name] = {'type': 'file', 'sha256': worktree.get('sha256'), 'executable': worktree.get('executable')}
        elif kind == 'symlink':
            referent = worktree.get('referent', {})
            content[name] = {'type': 'symlink', 'target': worktree.get('target'),
                'referent': {k: referent.get(k) for k in ('type', 'resolved_path', 'sha256', 'executable')}}
        else:
            content[name] = {'type': kind}
    return content


def protected_content_hash(observation: dict) -> str:
    return digest({'inventory_hash': observation.get('after', {}).get('inventory_hash'),
                   'content': protected_content(observation)})


# Attributes naming a conversion other than end-of-line: a path with any of them set is never counted as committed
# through conversion, even where git reports it unmodified.
_OTHER_CONVERSIONS = ('filter', 'ident', 'working-tree-encoding')


def _committed_by_eol_conversion(repo, name: str, worktree: bytes, row: dict) -> bool:
    """True when git's own end-of-line conversion turns these exact worktree bytes into the committed blob.

    All of these must hold: the bytes differ from the blob only by CRLF where the blob has LF; no other conversion
    attribute applies to the path; ``git hash-object --path`` of these observed bytes (not a fresh read) is the committed
    object id; and git status reports the path unmodified, as the PROTECTED_PATHS_UNCOMMITTED check decides it.
    Anything git cannot answer counts as not committed."""
    try:
        blob = base64.b64decode(row['content_base64'], validate=True)
    except (KeyError, TypeError, ValueError):
        return False
    if worktree == blob or worktree.replace(b'\r\n', b'\n') != blob:
        return False
    try:
        fields = _git(repo, 'check-attr', '-z', *_OTHER_CONVERSIONS, '--', name).split(b'\0')
        values = fields[2::3]   # <path> NUL <attribute> NUL <value> NUL, one triple per attribute
        if len(values) != len(_OTHER_CONVERSIONS) or any(v not in (b'unspecified', b'unset') for v in values):
            return False
        converted = _git(repo, 'hash-object', '--path', name, '--stdin', input=worktree).decode('ascii', 'replace').strip()
        if converted != row.get('object_id'):
            return False
        from .run_preflight import uncommitted_paths
        return not uncommitted_paths(Path(repo), [name])
    except (WorkflowError, OSError):
        return False


def committed_equals_worktree(observation: dict, repo=None) -> bool:
    """True when every protected path's HEAD blob equals its worktree content and the index holds no unmerged stage.

    With ``repo`` (a live check of that repository) a file also counts when its worktree bytes differ from the blob only
    by git's own end-of-line conversion and git reports it unmodified (``_committed_by_eol_conversion``). Without it
    (replay, which never reads a repository) only identical bytes count."""
    entries = observation.get('after', {}).get('entries')
    if not isinstance(entries, dict):
        return False
    for name, entry in entries.items():
        worktree = entry.get('worktree', {})
        index = entry.get('index_preimages', [])
        if any(row.get('stage') != '0' for row in index):
            return False
        commit = entry.get('commit_preimages', [])
        kind = worktree.get('type')
        if kind == 'missing':
            if commit or index:  # a staged entry for a path absent from the worktree is not committed content
                return False
            continue
        if len(commit) != 1 or commit[0].get('content_base64') is None:
            return False
        row = commit[0]
        # The index must hold exactly the committed blob and mode.
        if len(index) != 1 or (index[0].get('mode'), index[0].get('object_id')) != (row.get('mode'), row.get('object_id')):
            return False
        if kind == 'file':
            if row.get('mode') not in ('100644', '100755') or (row['mode'] == '100755') != bool(worktree.get('executable')):
                return False
            if row['content_base64'] != worktree.get('content_base64'):
                try:
                    observed = base64.b64decode(worktree.get('content_base64') or '', validate=True)
                except (TypeError, ValueError):
                    return False
                if repo is None or not _committed_by_eol_conversion(repo, name, observed, row):
                    return False
        elif kind == 'symlink':
            target = base64.b64encode(str(worktree.get('target', '')).encode('utf-8', 'surrogateescape')).decode('ascii')
            if row.get('mode') != '120000' or row['content_base64'] != target:
                return False
        else:
            return False
    return True


def validate_protected_changes(observation: dict, authorizations: list[dict], reviews: list[dict], *,
                               proposals: dict | None = None, repo_id: str | None = None, repo=None) -> dict:
    """``proposals`` and ``repo_id`` let a record cover this observation by protected content: its retained proposal must
    list this repository and share this observation's baseline. Without them only an exact observation hash covers.
    ``repo`` is the live repository the observation was taken from, for ``committed_equals_worktree``; None on replay."""
    expected = digest({k:v for k,v in observation.items() if k != 'observation_hash'})
    if expected != observation.get('observation_hash'):
        raise WorkflowError('PROTECTED_CHANGE_BLOCKED', 'Observation hash mismatch.',
                            {'observation_hash': observation.get('observation_hash'), 'changed_paths': list(observation.get('changed_paths') or [])[:100]})
    if not observation.get('changed_paths') and not observation.get('inventory_changed'):
        return {'passed': True, 'observation_hash': expected}
    current = {}
    def covers(record):
        if record.get('observation_hash') == expected:
            return True
        recorded = record.get('protected_content_hash')
        if not isinstance(recorded, str) or not recorded:
            return False  # Records without the field match only by observation hash.
        proposal = (proposals or {}).get(record.get('observation_hash'))
        if (not isinstance(proposal, dict) or repo_id not in proposal_repo_ids(proposal)
                or proposal.get('observation', {}).get('before') != observation.get('before')):
            return False
        if not current:
            current.update(content=protected_content_hash(observation), committed=committed_equals_worktree(observation, repo))
        return current['committed'] and recorded == current['content']
    approvals = [a for a in authorizations if a.get('approved') is True and covers(a)
                 and a.get('actor_id') and a.get('reason')]
    independent = [r for r in reviews if covers(r) and r.get('verdict') == 'pass'
                   and r.get('actor_id') and r.get('implementer_actor') and r['actor_id'] != r['implementer_actor']
                   and r.get('invocation_ref')]
    if not approvals or not independent:
        raise WorkflowError('PROTECTED_CHANGE_BLOCKED', 'Exact protected-change approval and independent review required.',
            {'observation_hash': expected, 'changed_paths': observation.get('changed_paths', [])[:100],
             'omitted_path_count': max(0, len(observation.get('changed_paths', []))-100),
             'protected_content_hash': protected_content_hash(observation),
             'committed_equals_worktree': committed_equals_worktree(observation, repo)})
    return {'passed': True, 'observation_hash': expected}


def stamp_protected_dispositions(run: dict, dispositions) -> dict:
    """Content hash of each disposed proposal, from the retained proposal only (never a live repository read)."""
    stamps = {}
    for row in dispositions if isinstance(dispositions, list) else []:
        proposal = run.get('protected_change_proposals', {}).get(row.get('observation_hash') if isinstance(row, dict) else None)
        if isinstance(proposal, dict) and isinstance(proposal.get('observation'), dict):
            stamps[row['observation_hash']] = protected_content_hash(proposal['observation'])
    return stamps


def _symlink_referent(repo,path):
    pending=list(path.relative_to(repo).parts);cursor=repo;links=[]
    while pending:
        cursor=cursor/pending.pop(0)
        if cursor.is_symlink():
            if len(links)>=40:raise WorkflowError('PROTECTED_PATH_ESCAPE','Protected link chain is cyclic or too deep.')
            target=os.readlink(cursor)
            links.append({'path':cursor.relative_to(repo).as_posix(),'target':target})
            destination=Path(os.path.normpath(cursor.parent/target))
            if not destination.is_relative_to(repo):
                raise WorkflowError('PROTECTED_PATH_ESCAPE','Protected symlink referents must remain inside the declared repository.')
            pending=list(destination.relative_to(repo).parts)+pending;cursor=repo
    result={'resolved_path':cursor.relative_to(repo).as_posix(),'link_chain':links}
    try:info=cursor.lstat()
    except FileNotFoundError:return {**result,'type':'missing'}
    if not stat.S_ISREG(info.st_mode):raise WorkflowError('INVALID_PROTECTION_INVENTORY','Protected link must resolve to an individual regular file.')
    content=cursor.read_bytes()
    return {**result,'type':'file','sha256':hashlib.sha256(content).hexdigest(),
        'content_base64':base64.b64encode(content).decode('ascii'),'executable':bool(info.st_mode&0o111)}
