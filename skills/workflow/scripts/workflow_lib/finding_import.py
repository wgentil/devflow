"""Read-only cross-root finding import: an open obligation becomes live in this run.

The producer reads the source control root through a lock-free, immutable
SQLite handle and embeds the exact source finding with its binding in the
journal event. The reducer re-validates that embedded record and never needs
the source root, so replay performs no filesystem observation.
"""
from copy import deepcopy
import os
from pathlib import Path
import re
from .finding_closure import finding_hash
from .store import WorkflowError

BINDING_FIELDS = ('source_root', 'source_run_id', 'source_journal_head', 'finding_id', 'finding_hash', 'severity')
SEVERITIES = {'critical', 'important', 'minor', 'info'}
# The original obligation definition only. Status, resolution, dispositions,
# waivers, rulings and any other closure or approval state stay in the source.
DEFINITION_FIELDS = ('id', 'item_id', 'path', 'line', 'title', 'text', 'description', 'failure_scenario', 'impact',
                     'requested_correction', 'question', 'expected_behavior', 'authority_refs', 'evidence_refs',
                     'severity', 'mandatory', 'required_perspective', 'required_perspectives', 'execution_required',
                     'non_waivable', 'waivable', 'obligations', 'definition_hash', 'provenance', 'unresolved_disagreements')


def _refuse(code, message):
    raise WorkflowError(code, message)


def _binding(value):
    if not (isinstance(value, dict) and set(value) == set(BINDING_FIELDS)
            and isinstance(value['source_root'], str) and Path(value['source_root']).is_absolute()
            and isinstance(value['source_run_id'], str) and value['source_run_id']
            and type(value['source_journal_head']) is int and value['source_journal_head'] > 0
            and isinstance(value['finding_id'], str) and value['finding_id']
            and isinstance(value['finding_hash'], str) and re.fullmatch('[0-9a-f]{64}', value['finding_hash'])
            and value['severity'] in SEVERITIES):
        _refuse('FINDING_IMPORT_BLOCKED', 'Bind an absolute source root, source run, source journal head, finding id, '
                'exact finding_hash and severity, and nothing else.')
    return value


def _duplicate(subject, finding_id):
    if any(f.get('id') == finding_id for f in subject.get('unresolved_findings', [])):
        _refuse('FINDING_IMPORT_DUPLICATE', 'This run already has a finding with that id.')


def _check_source_finding(binding, finding):
    if finding.get('status', 'open') != 'open':
        _refuse('FINDING_IMPORT_SOURCE_NOT_OPEN', 'Only an open source finding can be imported; resolved, waived, '
                'parked or otherwise disposed findings stay closed in their own run.')
    if finding_hash(finding) != binding['finding_hash']:
        _refuse('FINDING_IMPORT_HASH_MISMATCH', 'The source finding differs from the bound finding_hash.')
    if finding.get('severity') != binding['severity']:
        _refuse('FINDING_IMPORT_SEVERITY_MISMATCH', 'The source finding severity differs from the bound severity.')


def normalize_root(path) -> Path:
    """The spelling every separation check uses: ~ expanded, then absolute and resolved."""
    return Path(path).expanduser().resolve()


def _identity(path):
    try:
        info = os.stat(path)
    except (OSError, ValueError):
        return None
    return info.st_dev, info.st_ino


def _identities(path):
    """Filesystem identities of a path and each of its existing ancestors (stat only, nothing opened)."""
    return {identity for identity in map(_identity, (path, *path.parents)) if identity}


def _within(inner, outer) -> bool:
    """inner is outer or lies under it, by resolved path or by filesystem identity, so a
    case-only or other alias spelling on a case-insensitive filesystem still matches."""
    if inner == outer or inner.is_relative_to(outer):
        return True
    identity = _identity(outer)
    return identity is not None and identity in _identities(inner)


def require_distinct_roots(destination, request) -> None:
    """The source must be another control root: never the destination, an alias of
    it, or a directory containing or contained by it."""
    source = request.get('source_root') if isinstance(request, dict) else None
    if not isinstance(source, str) or not Path(source).is_absolute():
        _binding(request)
    here, there = normalize_root(destination), normalize_root(source)
    if _within(here, there) or _within(there, here):
        _refuse('FINDING_IMPORT_BLOCKED', 'The source must be a different control root, not the destination, '
                'an alias of it or a directory overlapping it.')


def require_input_outside(path, *roots) -> None:
    """The import request file must lie outside the destination and source roots."""
    target = normalize_root(path)
    if any(_within(target, normalize_root(root)) for root in roots):
        _refuse('FINDING_IMPORT_BLOCKED', 'Place the import request file outside the destination and source roots.')


def prepare_import(subject: dict, request: dict) -> dict:
    """Live producer: read the source strictly read-only and embed the exact finding."""
    binding = _binding(deepcopy(request))
    _duplicate(subject, binding['finding_id'])
    from .sqlite_store import read_quiescent_run
    try:
        head, run = read_quiescent_run(Path(binding['source_root']), binding['source_run_id'])
    except (WorkflowError, OSError, ValueError, TypeError, KeyError) as exc:
        raise WorkflowError('FINDING_IMPORT_SOURCE_UNAVAILABLE', 'The source must be a readable, quiescent store-v2 '
                            'control root: ' + str(getattr(exc, 'message', exc))[:300]) from exc
    if not isinstance(run, dict):
        _refuse('FINDING_IMPORT_SOURCE_UNAVAILABLE', 'The source root has no such run.')
    if head != binding['source_journal_head']:
        _refuse('FINDING_IMPORT_SOURCE_HEAD_CHANGED', 'The source journal head differs from the bound head.')
    matches = [f for f in run.get('unresolved_findings', []) if isinstance(f, dict) and f.get('id') == binding['finding_id']]
    if len(matches) != 1:
        _refuse('FINDING_IMPORT_SOURCE_UNAVAILABLE', 'The source run has no single finding with that id.')
    _check_source_finding(binding, matches[0])
    return {'binding': binding, 'source_finding': deepcopy(matches[0])}


def import_finding(subject: dict, record: dict) -> dict:
    """Pure reducer: replay uses only the embedded source finding and binding."""
    if not isinstance(record, dict) or set(record) != {'binding', 'source_finding'} or not isinstance(record['source_finding'], dict):
        _refuse('FINDING_IMPORT_BLOCKED', 'Import records carry exactly the binding and the source finding.')
    binding = _binding(record['binding'])
    source = record['source_finding']
    if source.get('id') != binding['finding_id']:
        _refuse('FINDING_IMPORT_BLOCKED', 'The embedded finding must be the bound finding.')
    _check_source_finding(binding, source)
    _duplicate(subject, binding['finding_id'])
    known = {i['id'] for i in subject.get('plan', {}).get('work_items', [])}
    if source.get('item_id') and source['item_id'] not in known:
        _refuse('FINDING_IMPORT_BLOCKED', 'An imported finding keeps its original item scope, which this run must plan.')
    question = 'finding:' + binding['finding_id']
    if source.get('question') and question in subject.get('clarifications', {}):
        _refuse('FINDING_IMPORT_BLOCKED', 'This run already has a clarification with the imported question id.')
    finding = {key: deepcopy(source[key]) for key in DEFINITION_FIELDS if key in source}
    finding.update(status='open', import_binding=deepcopy(binding))
    updated = deepcopy(subject)
    updated.setdefault('unresolved_findings', []).append(finding)
    if source.get('question'):
        # Same as report ingestion: a fresh pending question bound to this run's
        # authority and the finding's item scope. No source answer is imported.
        from .clarifications import record_question, authority_binding
        key, authority = authority_binding(updated)
        updated = record_question(updated, {'id': question, 'text': source['question'],
            'scope': [finding['item_id']] if finding.get('item_id') else None,
            'source_identity': updated.get('source_identity'), key: authority})
    from .review_policy import review_version
    if subject.get('finding_index') or review_version(subject) is not None:
        from .finding_index import index_findings
        return index_findings(updated, [])
    return updated
