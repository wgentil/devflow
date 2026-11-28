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
                  binding: dict | None = None, mode: str = 'binding') -> dict:
    """Compare two release descriptors. A refusal explains itself: ``mismatch`` and ``recovery``.

    ``mode`` says what is compared. ``binding`` compares a recorded attachment with the files on disk; ``attach``,
    ``handoff`` and ``resume`` compare the two descriptors only (neither side is necessarily the installed tree)."""
    fields = ('plugin', 'plugin_version', 'release_id', 'fingerprint', 'host_protocol_version')
    matching = all(loaded.get(k) and loaded.get(k) == installed.get(k) for k in fields)
    supported = schema in loaded.get('supported_schemas', []) and schema in installed.get('supported_schemas', [])
    if matching and supported:
        return {'status': 'allow', 'reason_code': 'RELEASE_MATCH', 'loaded': loaded, 'installed': installed,
                'schema': schema, 'message': 'Exact release parity verified.'}
    disk = mode == 'binding' and (binding is not None or installed_root is not None or loaded_manifest is not None)
    if isinstance(binding, dict):
        loaded_manifest = binding.get('release_manifest') if loaded_manifest is None else loaded_manifest
        binding_package_root = binding.get('package_root') if binding_package_root is None else binding_package_root
    explanation = explain_mismatch(loaded, loaded_manifest, (installed_root or PACKAGE_ROOT) if disk else None,
                                   binding_package_root, installed=installed, mode=mode if not disk else 'binding')
    return {'status': 'block', 'reason_code': 'RELEASE_MISMATCH', 'loaded': loaded, 'installed': installed,
            'schema': schema, 'mismatch': explanation, 'recovery': explanation['recovery'],
            'message': _mismatch_message(explanation)}


STRAY_SUFFIXES = ('.orig', '.rej', '.bak', '~')
LIST_LIMIT = 25  # a large mismatch never pushes a hook decision past its output limit
RERUN = ['<rerun>']  # recovery.fill replaces this with the refused command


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


def _plugin_version(root) -> str | None:
    try:
        return json.loads((Path(root) / 'plugin.json').read_text(encoding='utf-8')).get('version')
    except Exception:
        return None


def _matching_root(loaded: dict, binding_package_root, installed_root) -> str | None:
    """The recorded package root, when it still holds the loaded release. The full-tree hash runs only for a root
    whose version could match, and never for the installed tree itself (the mismatch already says it differs)."""
    try:
        if not (isinstance(binding_package_root, (str, Path)) and binding_package_root and loaded.get('fingerprint')):
            return None
        candidate = Path(binding_package_root)
        if installed_root is not None and candidate.resolve() == Path(installed_root).resolve():
            return None
        if _plugin_version(candidate) != loaded.get('plugin_version'):
            return None
        return str(binding_package_root) if release_descriptor(candidate)['fingerprint'] == loaded['fingerprint'] else None
    except Exception:
        return None


def _attach_args(**file_fields):
    return (['host', 'attach', '--root', '<root>', '--file', '<attach.json>', '--loaded-release', '<release>'],
            {'--file': {'schema': 'host-attachment', 'binding_id': '<binding-id>', **file_fields},
             '--loaded-release': {'from': 'the installed release descriptor, after reloading the skill instructions'}})


def explain_mismatch(loaded, loaded_manifest, installed_root, binding_package_root, installed=None,
                     mode='binding') -> dict:
    """What differs between the release a session loaded and the other one, and how to recover.

    With ``installed_root`` the loaded manifest is compared with the files on disk. Without it only the two
    descriptors are compared (``installed``), for attach, handoff and resume. Hook paths call this, so it never
    raises: a missing manifest, unreadable file or missing root gives a partial explanation."""
    from .recovery import command, human
    loaded = loaded if isinstance(loaded, dict) else {}
    installed = installed if isinstance(installed, dict) else {}
    disk = installed_root is not None
    recorded = _safe_manifest(loaded_manifest) if disk else None
    root = None
    if disk:
        try:
            root = Path(installed_root)
        except Exception:
            root = None
    current = _installed_files(root) if root is not None else None  # hashed once per check
    added, removed, changed = [], [], []
    if recorded is not None and current is not None:
        added = sorted(set(current) - set(recorded))
        removed = sorted(set(recorded) - set(current))
        changed = sorted(k for k in set(recorded) & set(current) if recorded[k] != current[k])
    stray = sorted(k for k in (current or {}) if k.endswith(STRAY_SUFFIXES))
    installed_version = installed.get('plugin_version') or (_plugin_version(root) if root is not None else None)
    loaded_version = loaded.get('plugin_version')
    matching = _matching_root(loaded, binding_package_root, root) if disk else None
    versions_equal = bool(loaded_version) and loaded_version == installed_version
    files = {'changed': changed[:LIST_LIMIT], 'removed': removed[:LIST_LIMIT], 'added': added[:LIST_LIMIT],
             'stray_backups': stray[:LIST_LIMIT]}
    omitted = sum(max(0, len(v) - LIST_LIMIT) for v in (changed, removed, added, stray))
    in_place = versions_equal and (bool(changed or removed or added or stray) or
                                   (bool(installed.get('fingerprint')) and installed.get('fingerprint') != loaded.get('fingerprint')))
    recovery = []
    verify = ['host', 'brief', '--root', '<root>', '--binding-id', '<binding-id>', '--revision', '<revision>']

    def matching_entry():
        return command(verify, {}, package_root=matching, cli_path=str(Path(matching) / 'skills/workflow/scripts/run.py'),
                       note='Run the DevFlow CLI of the release this session loaded (version ' + str(loaded_version)
                            + ') instead of the installed one.')
    if disk:
        restore = None
        if changed or removed or added or stray:
            restore = human('restore-release-files', verify, files=files, omitted=omitted, then=list(RERUN),
                            note='Restore the changed and removed files to the loaded release and delete the added '
                                 'and stray backup files, then verify; omitted lists more than the ' + str(LIST_LIMIT)
                                 + ' shown per kind.' if omitted else
                                 'Restore the changed and removed files to the loaded release and delete the added '
                                 'and stray backup files, then verify.')
        if matching and not versions_equal:
            recovery.append(matching_entry())
        if restore:
            recovery.append(restore)
        if matching and versions_equal:
            recovery.append(matching_entry())
        argv, inputs = _attach_args(revision='<revision>', refresh=True)
        if in_place:
            recovery.append(human('release-refresh-approval', argv, inputs=inputs, files=files, omitted=omitted,
                                  then=list(RERUN),
                                  note='Same version, edited in place: refreshing accepts the installed files as the '
                                       'new baseline for this session, including every file listed here. Approve only '
                                       'if those edits are intended.'))
        else:
            recovery.append(command(argv, inputs, note='Refresh the attachment: this session re-binds to the current '
                                    'install ("refresh": true in the attach file).'))
    else:
        recovery.append(command(['version'], {}, note={
            'attach': 'Reload the skill instructions of the installed release, then pass the descriptor this command '
                      'prints (run from that release) as --loaded-release.',
            'handoff': 'Align both installations to one release (compare the descriptors this command prints on each), '
                       'then prepare the handoff again.',
            'resume': 'Run the DevFlow CLI of the release the binding last ran (compare the descriptors this command '
                      'prints), or attach fresh with a new binding id.'}.get(mode, 'Compare the release descriptors.')))
    return {**files, 'truncated': omitted > 0, 'omitted': omitted,
            'version': {'loaded': loaded_version, 'installed': installed_version},
            'matching_package_root': matching, 'manifest_unavailable': disk and recorded is None,
            'installed_unreadable': disk and current is None, 'compared': 'files' if disk else 'descriptors',
            'mode': mode, 'in_place_edit': in_place, 'recovery': recovery}


def _mismatch_message(explanation: dict) -> str:
    try:
        parts = []
        version = explanation['version']
        if version.get('loaded') != version.get('installed'):
            parts.append(f"loaded version {version.get('loaded')}, installed version {version.get('installed')}")
        elif explanation['compared'] == 'descriptors':
            parts.append(f"both version {version.get('loaded')} but the fingerprint, protocol or schema differs")
        for label in ('changed', 'added', 'removed', 'stray_backups'):
            if explanation[label]:
                parts.append(label.replace('_', ' ') + ': ' + ', '.join(explanation[label][:5])
                             + (' and more' if len(explanation[label]) > 5 else ''))
        if explanation['manifest_unavailable']:
            parts.append('the attachment recorded no file manifest, so only the fingerprint differs')
        if explanation['matching_package_root']:
            parts.append('the matching CLI is at ' + explanation['matching_package_root'])
        tail = {'binding': 'Restore the files, run the matching CLI, or refresh the attachment.',
                'attach': 'Reload the skill instructions of the installed release and attach with its descriptor.',
                'handoff': 'Align both installations before handing off; the owner is unchanged.',
                'resume': 'Run the release the binding last ran, or attach fresh.'}.get(explanation.get('mode'),
                'Align the releases.')
        return ('Release mismatch (' + '; '.join(parts) + '). ' if parts else 'Release mismatch. ') + tail
    except Exception:
        return 'Release mismatch. Restore the files, run the matching CLI, or refresh the attachment.'


def mismatch_details(loaded: dict, installed: dict, mode: str, prefix: str = '') -> dict:
    """The explained refusal (message plus ``mismatch`` and ``recovery``) of two descriptors that must be compatible."""
    explanation = explain_mismatch(loaded, None, None, None, installed=installed, mode=mode)
    return {'message': prefix + _mismatch_message(explanation), 'mismatch': explanation,
            'recovery': explanation['recovery']}
