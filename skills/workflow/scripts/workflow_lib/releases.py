"""Content-addressed installed package identities; no update-service calls."""
import hashlib
import json
from pathlib import Path

PACKAGE_ROOT = Path(__file__).resolve().parents[4]
PROTOCOL = 1
SCHEMAS = [1]


def _release_paths(root: Path) -> list:
    """Every file the release identity covers, sorted by relative path. The one list both functions below walk."""
    paths = [root / 'plugin.json']
    for name in ('skills', 'adapters', 'definitions', '.claude-plugin', '.codex-plugin'):
        folder = root / name
        if folder.exists():
            paths.extend(p for p in folder.rglob('*') if p.is_file()
                         and '__pycache__' not in p.parts and p.suffix not in {'.pyc', '.pyo'})
    return sorted(paths, key=lambda p: p.relative_to(root).as_posix())


def release_descriptor(package_root: Path = PACKAGE_ROOT) -> dict:
    root = package_root.resolve()
    manifest = json.loads((root / 'plugin.json').read_text(encoding='utf-8'))
    digest = hashlib.sha256()
    for path in _release_paths(root):
        name = path.relative_to(root).as_posix().encode()
        body = path.read_bytes()
        digest.update(len(name).to_bytes(8, 'big') + name + len(body).to_bytes(8, 'big') + body)
    fingerprint = digest.hexdigest()
    return {'plugin': 'devflow', 'plugin_version': manifest['version'],
            'state_schema_version': 1, 'supported_schemas': SCHEMAS,
            'storage_format_version':2,'supported_storage_formats':[1,2],
            'host_protocol_version': PROTOCOL, 'release_id': fingerprint,
            'fingerprint': fingerprint}


def release_manifest(package_root: Path = PACKAGE_ROOT) -> dict:
    """Per-file SHA-256 over exactly the paths ``release_descriptor`` hashes, kept at attach to explain a later mismatch."""
    root = package_root.resolve()
    return {'schema_version': 1,
            'files': {p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
                      for p in _release_paths(root)}}


def check_release(loaded: dict, installed: dict, schema: int, *, loaded_manifest: dict | None = None,
                  installed_root: Path | None = None, binding_package_root: str | None = None,
                  binding: dict | None = None) -> dict:
    fields = ('plugin', 'plugin_version', 'release_id', 'fingerprint', 'host_protocol_version')
    matching = all(loaded.get(k) and loaded.get(k) == installed.get(k) for k in fields)
    supported = schema in loaded.get('supported_schemas', []) and schema in installed.get('supported_schemas', [])
    if matching and supported:
        return {'status': 'allow', 'reason_code': 'RELEASE_MATCH', 'loaded': loaded, 'installed': installed,
                'schema': schema, 'message': 'Exact release parity verified.'}
    if isinstance(binding, dict):
        loaded_manifest = binding.get('release_manifest') if loaded_manifest is None else loaded_manifest
        binding_package_root = binding.get('package_root') if binding_package_root is None else binding_package_root
    explanation = explain_mismatch(loaded, loaded_manifest, installed_root or PACKAGE_ROOT, binding_package_root)
    return {'status': 'block', 'reason_code': 'RELEASE_MISMATCH', 'loaded': loaded, 'installed': installed,
            'schema': schema, 'mismatch': explanation, 'recovery': explanation['recovery'],
            'message': _mismatch_message(explanation)}


STRAY_SUFFIXES = ('.orig', '.rej', '.bak', '~')
LIST_LIMIT = 25  # a large mismatch never pushes a hook decision past its output limit


def _safe_manifest(value) -> dict | None:
    files = value.get('files') if isinstance(value, dict) else None
    if isinstance(files, dict) and all(isinstance(k, str) and isinstance(v, str) for k, v in files.items()):
        return files
    return None


def _installed_files(root: Path) -> dict | None:
    try:
        return release_manifest(root)['files']
    except Exception:
        return None


def explain_mismatch(loaded, loaded_manifest, installed_root, binding_package_root) -> dict:
    """What differs between the release a session loaded and the installed one, and how to recover.

    Hook paths call this, so it never raises: a missing manifest, unreadable file or missing root gives a partial
    explanation (``manifest_unavailable`` / ``installed_unreadable``) with the recovery that still applies."""
    from .recovery import command
    loaded = loaded if isinstance(loaded, dict) else {}
    recorded = _safe_manifest(loaded_manifest)
    try:
        root = Path(installed_root)
    except Exception:
        root = None
    current = _installed_files(root) if root is not None else None
    added, removed, changed = [], [], []
    if recorded is not None and current is not None:
        added = sorted(set(current) - set(recorded))
        removed = sorted(set(recorded) - set(current))
        changed = sorted(k for k in set(recorded) & set(current) if recorded[k] != current[k])
    stray = sorted(k for k in (current or {}) if k.endswith(STRAY_SUFFIXES))
    installed_version = None
    try:
        installed_version = json.loads((root / 'plugin.json').read_text(encoding='utf-8')).get('version')
    except Exception:
        pass
    matching = None
    try:
        candidate = Path(binding_package_root) if isinstance(binding_package_root, (str, Path)) and binding_package_root else None
        if candidate and loaded.get('fingerprint') and release_descriptor(candidate)['fingerprint'] == loaded['fingerprint']:
            matching = str(binding_package_root)
    except Exception:
        matching = None
    recovery = []
    problem = sorted(set(changed) | set(removed) | set(added))
    if problem and (recorded is not None):
        recovery.append(command(
            ['host', 'brief', '--root', '<root>', '--binding-id', '<binding-id>', '--revision', '<revision>'], {},
            note='Restore the changed and removed files to the loaded release and delete the added or stray backup '
                 'files (' + ', '.join((changed + removed + added)[:5]) + (' and more' if len(problem) > 5 else '')
                 + '), then run this to confirm the release matches.'))
    if matching:
        recovery.append(command(
            ['host', 'brief', '--root', '<root>', '--binding-id', '<binding-id>', '--revision', '<revision>'], {},
            package_root=matching, cli_path=str(Path(matching) / 'skills/workflow/scripts/run.py'),
            note='Run the DevFlow CLI of the release this session loaded (version '
                 + str(loaded.get('plugin_version')) + ') instead of the installed one.'))
    recovery.append(command(
        ['host', 'attach', '--root', '<root>', '--file', '<attach.json>', '--loaded-release', '<release>'],
        {'--file': {'schema': 'host-attachment', 'binding_id': '<binding-id>', 'revision': '<revision>', 'refresh': True},
         '--loaded-release': {'from': 'the installed release descriptor, after reloading the skill instructions'}},
        note='Refresh the attachment: this session re-binds to the current install ("refresh": true in the attach file).'))
    return {'added': added[:LIST_LIMIT], 'removed': removed[:LIST_LIMIT], 'changed': changed[:LIST_LIMIT],
            'stray_backups': stray[:LIST_LIMIT],
            'truncated': any(len(v) > LIST_LIMIT for v in (added, removed, changed, stray)),
            'version': {'loaded': loaded.get('plugin_version'), 'installed': installed_version},
            'matching_package_root': matching, 'manifest_unavailable': recorded is None,
            'installed_unreadable': current is None, 'recovery': recovery}


def _mismatch_message(explanation: dict) -> str:
    try:
        parts = []
        version = explanation['version']
        if version.get('loaded') != version.get('installed'):
            parts.append(f"loaded version {version.get('loaded')}, installed version {version.get('installed')}")
        for label in ('changed', 'added', 'removed', 'stray_backups'):
            if explanation[label]:
                parts.append(label.replace('_', ' ') + ': ' + ', '.join(explanation[label][:5])
                             + (' and more' if len(explanation[label]) > 5 else ''))
        if explanation['manifest_unavailable']:
            parts.append('the attachment recorded no file manifest, so only the fingerprint differs')
        if explanation['matching_package_root']:
            parts.append('the matching CLI is at ' + explanation['matching_package_root'])
        return ('Release mismatch (' + '; '.join(parts) + '). ' if parts else 'Release mismatch. ') + \
               'Restore the files, run the matching CLI, or refresh the attachment.'
    except Exception:
        return 'Release mismatch. Restore the files, run the matching CLI, or refresh the attachment.'
