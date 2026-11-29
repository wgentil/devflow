"""AUT-10: classify every stop of a run as a human approval, an agent recovery or a defect.

A stop is a refusal or a block (a CLI error or blocked decision, a hook block) that carries the recovery it printed.
It is a human approval only when that recovery holds a ``human-decision`` entry whose decision is in
``HUMAN_APPROVALS`` for the stop's code; a matching code alone is not enough. A refusal the agent cleared with its
own printed recovery is ``agent-recovered`` and is not a stop. Every other stop is a defect.

Pure data in, pure data out: nothing here reads settings, a repository or the journal.
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path

from .telemetry import locked_append
from .utf8_io import warn_utf8

# decision -> the codes a stop of that decision carries. Exactly the ten human decisions of AUT-10.
HUMAN_APPROVALS: dict[str, frozenset[str]] = {
    'specification-approval': frozenset({'SPEC_NOT_APPROVED', 'SPEC_APPROVAL_STALE'}),
    'reviewer-authorization': frozenset({'REVIEW_AUTHORIZATION_BLOCKED'}),
    'external-finding-decision': frozenset({'EXTERNAL_FINDING_HUMAN_DECISION'}),
    'waiver-provenance': frozenset({'WAIVER_PROVENANCE_REQUIRED'}),
    'waiver-independence': frozenset({'WAIVER_INDEPENDENCE_REQUIRED'}),
    'waiver-severity': frozenset({'WAIVER_SEVERITY_FORBIDDEN'}),
    'protected-change-approval': frozenset({'PROTECTED_CHANGE_BLOCKED'}),
    'limit-override-approval': frozenset({'HUMAN_APPROVAL_REQUIRED'}),
    'amend-item-approval': frozenset({'HUMAN_APPROVAL_REQUIRED'}),
    # Delivery has no refusal: a person confirms it, and the delivery step records that as a stop with this code.
    'delivery-approval': frozenset({'DELIVERY_CONFIRMATION'}),
}
APPROVAL_KINDS = {'limit-override-approval': 'limit-override', 'amend-item-approval': 'amend-item'}
# Human decisions the registry has that the AUT-10 list does not. Governing-document content approval belongs to the
# specification-approval family. The others cannot occur in a clean acceptance run, so they never pass silently.
SPEC_FAMILY = {'document-approval': frozenset({'DOCUMENT_APPROVAL_REQUIRED'})}
OUTSIDE_SPEC_LIST = frozenset({'restore-release-files', 'release-refresh-approval', 'repair-limit-reached'})
READ_ONLY = frozenset({'status', 'inspect', 'list', 'show', 'verify'})
# Commands that record a human's decision. A stop's own human-decision entries are added to these.
HUMAN_COMMANDS = frozenset({('spec', 'approve'), ('run', 'approve'), ('review', 'authorize-model'), ('document', 'approve'),
                            ('run', 'waive-finding'), ('run', 'resolve-finding'), ('enforcement', 'finding-disposition')})
PLACEHOLDER = re.compile(r'^<[^<>\s]+>$')
SECRET_FLAG = re.compile(r'(token|secret|password|passwd|credential|api-?key)', re.IGNORECASE)


# -- recording ----------------------------------------------------------------------------------------------------

def now() -> str:
    """A sortable UTC timestamp: one fixed width, so text order is time order."""
    return datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%S.%fZ')


def safe_argv(argv) -> list[str]:
    """The argv as given, minus what a log must not hold: inline JSON (a path to an input file stays) and the value of a
    flag that names a secret."""
    given = [str(a) for a in argv]
    out = []
    for index, token in enumerate(given):
        flag = given[index - 1] if index and given[index - 1].startswith('--') else ''
        if SECRET_FLAG.search(flag) and not token.startswith('--'):
            token = '<redacted>'
        elif token[:1] in ('{', '[') and token.rstrip()[-1:] in ('}', ']'):
            token = '<inline-json>'
        out.append(token)
    return out


def record_stop(root: Path, stop: dict) -> dict:
    """Append one stop to ``<control>/stops.jsonl`` with the locked append telemetry uses. Never raises."""
    try:
        if not isinstance(stop, dict) or not (stop.get('reason_code') or stop.get('decision')):
            return {'recorded': False, 'gap': 'invalid_stop'}
        entry = {key: value for key, value in stop.items() if value is not None}
        entry.setdefault('ts', now())
        return locked_append(Path(root), 'stops.jsonl', '.stops.lock', entry)
    except Exception as exc:  # a stop record never masks the refusal it describes
        warn_utf8(f'devflow: warning: stop telemetry gap: {exc}')
        return {'recorded': False, 'gap': str(exc)}


# -- matching a printed recovery ----------------------------------------------------------------------------------

def _without_operation_ids(argv) -> list[str]:
    out, skip = [], False
    for token in (str(a) for a in argv):
        if skip:
            skip = False
        elif token == '--operation-id':
            skip = True
        elif not token.startswith('--operation-id='):
            out.append(token)
    return out


def _argv_matches(printed, actual) -> bool:
    """Equal token for token; a ``<placeholder>`` matches any value, and operation ids are unique per call."""
    if not isinstance(printed, list) or not isinstance(actual, list):
        return False
    left, right = _without_operation_ids(printed), _without_operation_ids(actual)
    return len(left) == len(right) and all(PLACEHOLDER.match(a) or a == b for a, b in zip(left, right))


def _words(argv) -> tuple:
    return tuple(t for t in (str(a) for a in argv or []) if not t.startswith('-'))[:2]


def _is_human_decision(entry: dict, extra: frozenset = frozenset()) -> bool:
    if entry.get('source') == 'human-decision':
        return True
    argv = entry.get('argv')
    return isinstance(argv, list) and _words(argv) in (HUMAN_COMMANDS | extra)


def _succeeded(entry: dict) -> bool:
    return entry.get('result') == 'ok' and not entry.get('reason_code')  # a blocked decision exits 0 and still refused


def _read_only(argv) -> bool:
    return any(word in READ_ONLY for word in [str(a) for a in (argv or [])[:4]] if not word.startswith('-'))


def _chain(entry: dict) -> list:
    """The commands a printed command entry has the agent run, in order: its own, then each ``then`` step."""
    if entry.get('kind') != 'command' or not isinstance(entry.get('argv'), list):
        return []
    if isinstance((entry.get('inputs') or {}).get('input'), dict):  # "make the input smaller": a re-run proves nothing
        return []
    steps = [entry['argv']]
    then = entry.get('then')
    if isinstance(then, list) and then and all(isinstance(t, list) for t in then):
        more = then
    elif isinstance(then, list) and then and all(isinstance(t, str) for t in then):
        more = [then]
    else:
        more = []
    for step in more:
        if step != steps[-1]:
            steps.append(step)
    return steps


def _runs_chain(chain: list, later: list, human_words: frozenset) -> bool:
    """Every step of ``chain`` ran in order and succeeded. Between them only reads, successes and non-commands came, and
    no human decision. A failed step ends the search."""
    position = 0
    for entry in later:
        if not isinstance(entry, dict):
            continue
        if _is_human_decision(entry, human_words):
            return False
        argv = entry.get('argv')
        if not isinstance(argv, list):
            continue  # a hook record is not a command
        if _argv_matches(chain[position], argv):
            if not _succeeded(entry):
                return False
            position += 1
            if position == len(chain):
                return True
        elif not _succeeded(entry) and not _read_only(argv):
            return False
    return False


def _agent_recovered(recovery: list, later: list) -> bool:
    human_words = frozenset(_words(e.get('argv')) for e in recovery if e.get('kind') == 'human-decision')
    return any(chain and _runs_chain(chain, later, human_words) for chain in map(_chain, recovery))


# -- classification -----------------------------------------------------------------------------------------------

def _entries(stop: dict) -> list:
    value = stop.get('recovery')
    return [e for e in value if isinstance(e, dict)] if isinstance(value, list) else []


def _approval_kind(stop: dict, entry: dict):
    if stop.get('approval_kind'):
        return stop['approval_kind']
    given = (entry.get('inputs') or {}).get('--input')
    return given.get('kind') if isinstance(given, dict) else None


def _human(stop: dict, entries: list):
    code = stop.get('reason_code')
    for entry in entries:
        if entry.get('kind') != 'human-decision':
            continue
        decision = entry.get('decision')
        result = {'class': 'human-approval', 'decision': decision, 'reason_code': code}
        if decision in HUMAN_APPROVALS:
            kind = APPROVAL_KINDS.get(decision)
            if kind and _approval_kind(stop, entry) != kind:
                continue
            if code in HUMAN_APPROVALS[decision] or decision == 'limit-override-approval':
                return result  # a limit refusal recovered by a run-scoped override is the limit-override approval
        elif decision in SPEC_FAMILY and code in SPEC_FAMILY[decision]:
            return result
        elif decision in OUTSIDE_SPEC_LIST:
            return {**result, 'outside_spec_list': True}
    return None


def _specified(earlier) -> bool:
    for entry in earlier or []:
        if not isinstance(entry, dict):
            continue
        if entry.get('source') == 'human-decision' and entry.get('decision') == 'specification-approval':
            return True
        if _succeeded(entry) and _words(entry.get('argv')) == ('spec', 'approve'):
            return True
    return False


def _has(entries: list, *words: str) -> bool:
    return any(entry.get('kind') == 'command' and _words(entry.get('argv'))[:len(words)] == words for entry in entries)


def _limit_defect(entries: list) -> bool:
    for entry in entries:
        if entry.get('kind') == 'settings-change' and str(entry.get('key', '')).startswith('limits.'):
            return True
        reduce = (entry.get('inputs') or {}).get('input')
        if isinstance(reduce, dict) and 'reduce_below_bytes_or_units' in reduce:
            return True
    return False


def _defect_kind(stop: dict, entries: list, later: list) -> str:
    discarded = any(isinstance(e, dict) and _succeeded(e) and _words(e.get('argv')) == ('run', 'discard')
                    for e in later)
    if discarded or _has(entries, 'run', 'start'):
        return 'run-restart'
    if stop.get('source') == 'hook':
        return 'hook-deadlock'
    if _limit_defect(entries):
        return 'fixed-limit'
    if not entries or all(_words(e.get('argv')) == ('run', 'inspect') for e in entries):
        return 'opaque-error'
    return 'late-prerequisite'


def classify_stop(stop: dict, later: list, earlier=()) -> dict:
    """``{'class', 'decision'|'defect_kind', 'reason_code'}`` for one stop.

    ``later`` is the same run's telemetry after the stop (CLI measurements and stop records, in order). ``earlier`` is
    the run's telemetry before it; it only tells a human re-specification from a bare run restart (PLAN_STALE)."""
    code = stop.get('reason_code')
    entries = _entries(stop)
    human = _human(stop, entries)
    if human:
        return human
    if code == 'PLAN_STALE' and _has(entries, 'run', 'start'):  # the run's plan is fixed: only a new run clears it
        if _specified(earlier):
            return {'class': 'human-approval', 'decision': 'specification-approval', 'reason_code': code,
                    'deviation': 'respecification-new-run'}
        return {'class': 'defect', 'defect_kind': 'run-restart', 'reason_code': code}
    if _agent_recovered(entries, later or []):
        return {'class': 'agent-recovered', 'reason_code': code}
    return {'class': 'defect', 'defect_kind': _defect_kind(stop, entries, later or []), 'reason_code': code}


# -- the evidence report ------------------------------------------------------------------------------------------

def _read_jsonl(path: Path) -> list:
    try:
        lines = path.read_text(encoding='utf-8').splitlines()
    except OSError:
        return []
    rows = []
    for line in lines:
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict):
            rows.append(row)
    return rows


def _telemetry(root: Path, run_id: str) -> list:
    """The run's CLI measurements (a refused or blocked command's row carries its code and recovery: it is a stop) and the
    hook and delivery stop records, in time order."""
    # A hook that blocks before the binding is known has no run; its stop still belongs in the evidence, marked.
    stops = [row if row.get('run_id') else {**row, 'unattributed': True} for row in _read_jsonl(root / 'stops.jsonl')
             if row.get('run_id') in (run_id, None, '')]
    calls = [{'source': 'cli', **row} for row in _read_jsonl(root / 'offload.jsonl') if row.get('run_id') == run_id]
    merged = [(row.get('ts') or '', index, row) for index, row in enumerate(calls + stops)]
    return [row for _, _, row in sorted(merged, key=lambda item: item[:2])]


def _is_stop(row: dict) -> bool:
    return bool(row.get('reason_code')) and row.get('kind') != 'advisory' and row.get('source') != 'human-decision'


def acceptance_report(root: Path, run_id: str, *, approval_limits: dict) -> dict:
    """Every stop of the run with its class and code, the human approvals per item, the defects and the verdict.

    ``passed`` means no defect, no human approval outside the AUT-10 list and no item with more human approvals than
    ``approval_limits`` allows (its own entry, else ``'*'``; an item with neither is allowed none)."""
    sequence = _telemetry(Path(root), run_id)
    stops, per_item, defects, outside, deviations, advisories = [], {}, [], [], [], []
    for index, row in enumerate(sequence):
        if row.get('kind') == 'advisory':
            advisories.append({key: row.get(key) for key in ('reason_code', 'ts', 'source')})
        elif not _is_stop(row):
            if _succeeded(row) and _words(row.get('argv')) == ('run', 'discard'):
                defects.append({'class': 'defect', 'defect_kind': 'run-restart', 'reason_code': 'RUN_DISCARDED',
                                'operation_id': row.get('operation_id'), 'ts': row.get('ts')})
        else:
            classified = classify_stop(row, sequence[index + 1:], sequence[:index])
            entry = {**classified, 'operation_id': row.get('operation_id'), 'source': row.get('source'),
                     'work_item': row.get('work_item'), 'ts': row.get('ts'), **({'unattributed': True} if row.get('unattributed') else {})}
            stops.append(entry)
            if classified['class'] == 'human-approval':
                item = row.get('work_item') or '(run)'
                per_item[item] = per_item.get(item, 0) + 1
                if classified.get('outside_spec_list'):
                    outside.append(entry)
                if classified.get('deviation'):
                    deviations.append(entry)
            elif classified['class'] == 'defect':
                defects.append(entry)
    limits = approval_limits if isinstance(approval_limits, dict) else {}
    excess = {item: count for item, count in per_item.items() if count > limits.get(item, limits.get('*', 0))}
    return {'run_id': run_id, 'stops': stops, 'human_approvals_per_item': per_item, 'defects': defects,
            'outside_spec_list': outside, 'deviations': deviations, 'advisories': advisories,
            'approvals_over_limit': excess, 'passed': not defects and not outside and not excess}
