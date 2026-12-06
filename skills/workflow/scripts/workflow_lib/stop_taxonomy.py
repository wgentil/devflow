"""AUT-10: classify every stop of a run as a human approval, an agent recovery or a defect.

A stop is a refusal or a block (a CLI error or blocked decision, a hook block) that carries the recovery it printed.
It is a human approval only when that recovery holds a ``human-decision`` entry whose decision is in
``HUMAN_APPROVALS`` (or ``EXTRA_APPROVALS``) for the stop's code; a matching code alone is never enough. Every other stop
is a defect unless it is ``agent-recovered`` (and so not a stop).

Agent-recovered (ruling AL1). A non-human refusal R is agent-recovered only when all of these hold:

1. R printed a non-empty recovery (an empty or missing one is an opaque error, a defect);
2. a later successful command of the same run is the command R's recovery names: the same CLI command path (every
   leading word, such as ``build verify``, ``review record`` or ``build test-change propose``) and, where R names them,
   the same item, attempt and package, and the final step's own ``--phase`` (AM2). A ``review record`` stop is cleared
   only for the same perspective (AM1, ``review_perspective``), or, when that is unknown, by the same invocation; a
   ``host attach`` stop only for the same binding or reviewer scope its ``--file`` names (F8, ``_same_attach_subject``). When
   the recovery lists several steps, the success of the final
   command-kind step counts; a read (status, list, inspect, show) proves nothing, an unrelated command never counts,
   and no human decision may come between. A hook stop is matched the same way, on its run and binding as well (F1,
   ``_hook_scope``): the operation id is an idempotency key, not part of the action;
3. R's code is not in the always-defect set (``always_defect``): ``WORKER_BACKEND_CHANGED`` and ``GATE_RUNNER_CHANGED``
   even when the in-run recovery covers them; a run restart (a recovery that starts a new run, a later ``run discard``);
   ``VERIFY_RUNNER_CHANGED`` (AM4); ``PREFLIGHT_CODES``, every code the AUT-4 run-start preflight surfaces before item work, which after run start is a
   late-prerequisite surprise by definition; and, by ruling AL2, ``TEST_INTEGRITY_BLOCKED`` for a RED/GREEN contract
   mismatch (``CONTRACT_MISMATCH_BLOCKER``) and, by ruling AL4, for a GREEN with no RED under the current contract
   (``LINKED_RED_MISSING_BLOCKER``; a row with no blocker ids fails closed), because once the implementation is
   committed only a manufactured RED can meet either.

Otherwise R is classified as before: a defect of kind ``_defect_kind``. The report lists every agent-recovered stop with
its code and the command that resolved it (``resolved_by``).

Approvals are counted from the run's decision records in the journal (``journal_records``), never from refusals: an agent
asks for approvals before anything refuses. Every validly authorized record counts once, under its own item, whether or not
a refusal preceded it; a record without valid human authorization never counts. A human refusal is resolved only by a later
record of its own kind and a compatible subject (``_resolving_record``); otherwise it is agent-recovered when the same action
later succeeds without the decision, else a defect. An unrelated later command never resolves it.

Classification (``classify_stop``) is pure data in, pure data out. The report reads the control root's telemetry and its
journal (state and events), read-only; it reads no settings or repository.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import stat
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
    # Delivery has no refusal: acceptance_report derives this approval from the run's successful delivery record.
    'delivery-approval': frozenset({'DELIVERY_CONFIRMATION'}),
}
# Human decisions the recovery registry has that the ten-decision AUT-10 list (HUMAN_APPROVALS, pinned by its test) does not.
# Their refusals never count themselves: the approval is the run's recorded decision, and a refusal with no recorded
# decision after it is a defect (never a zero-count approval).
EXTRA_APPROVALS: dict[str, frozenset[str]] = {
    'protection-inventory-approval': frozenset({'PROTECTION_INVENTORY_BLOCKED', 'PROTECTION_INVENTORY_REQUIRED'}),
    'effect-limits-approval': frozenset({'EFFECT_BLOCKED'}),
    'reviewer-question-answer': frozenset({'BUSINESS_CLARIFICATION_REQUIRED'}),
    # Also a code of a pinned decision: a dispatch with no recorded reviewer authorization prints the authorize-model recovery.
    'reviewer-authorization': frozenset({'NO_VALIDATED_PERMITTED_MODEL'}),
    # Task 27c F8: a gate configuration after the run's first one, with another config_hash (`run approve`, kind gate-change).
    'gate-change-approval': frozenset({'HUMAN_APPROVAL_REQUIRED'}),
    # Task 27c round 1 I1: raising a used-up effect limit (`enforcement extend-effects`).
    'effect-limits-extension-approval': frozenset({'EFFECT_BLOCKED', 'EFFECT_POLICY_BLOCKED'}),
}
APPROVAL_KINDS = {'limit-override-approval': 'limit-override', 'amend-item-approval': 'amend-item',
                  'gate-change-approval': 'gate-change', 'red-evidence-decision': 'red-evidence-decision'}
# Human decisions the registry has that the AUT-10 list does not. Governing-document content approval belongs to the
# specification-approval family. The others cannot occur in a clean acceptance run, so they never pass silently.
SPEC_FAMILY = {'document-approval': frozenset({'DOCUMENT_APPROVAL_REQUIRED'})}
# Task 27f round 1 (review F2): no RED route after an in-review fix is the person's call and never passes silently.
# Task 27g item 11(a): a person's attestation that an orphaned worker stopped (`host model-reconcile` with
# worker_stop_confirmation) is a human decision outside the AUT-10 list; its receipt is NATIVE_ORPHAN_RECONCILED.
OUTSIDE_SPEC_LIST = frozenset({'restore-release-files', 'release-refresh-approval', 'repair-limit-reached',
                               'red-evidence-decision', 'worker-stop-attestation', 'host-environment-decision'})
# Task 27h (rulings HA4, HA5): the person's repair of the host's Codex environment is the stop's decision only when it is
# the recovery's first entry (a protocol refusal's rerun comes first until the third refusal of the same review).
FIRST_ENTRY_DECISIONS = frozenset({'host-environment-decision'})
ATTESTED_CODES = {'NATIVE_ORPHAN_RECONCILED': 'worker-stop-attestation'}
INPUT_DECISIONS = frozenset({'effect-limits-approval', 'effect-limits-extension-approval', 'protection-inventory-approval'})
READ_ONLY = frozenset({'status', 'inspect', 'list', 'show', 'verify'})
# Commands that record a human's decision. A stop's own human-decision entries are added to these.
HUMAN_COMMANDS = frozenset({('spec', 'approve'), ('run', 'approve'), ('document', 'approve'),
                            ('run', 'waive-finding'), ('run', 'resolve-finding'),
                            ('enforcement', 'protect-inventory'), ('enforcement', 'configure-effects'),
                            ('enforcement', 'extend-effects'),
                            ('enforcement', 'answer')})
HUMAN_COMMANDS_3 = frozenset({('build', 'test-change', 'approve')})
APPROVAL_CODES = frozenset({'HUMAN_APPROVAL_REQUIRED', 'HUMAN_APPROVAL_INVALID'})
SPECIFIC_CODES = frozenset().union(*HUMAN_APPROVALS.values()) - {'HUMAN_APPROVAL_REQUIRED'}
# Decisions that belong to the run, not to one item; their approvals count under '(run)'.
RUN_LEVEL = frozenset({'specification-approval', 'document-approval', 'reviewer-authorization', 'limit-override-approval',
                       'delivery-approval', 'protection-inventory-approval', 'effect-limits-approval', 'gate-change-approval', 'effect-limits-extension-approval', 'restore-release-files', 'release-refresh-approval', 'repair-limit-reached'})
WAIVER_GROUP = {'waiver-independence': 'waiver-provenance', 'waiver-severity': 'waiver-provenance'}
PLACEHOLDER = re.compile(r'^<[^<>\s]+>$')
SECRET_FLAG = re.compile(r'(token|secret|password|passwd|credential|api-?key)', re.IGNORECASE)


# -- recording ----------------------------------------------------------------------------------------------------

def now() -> str:
    """A sortable UTC timestamp: one fixed width, so text order is time order."""
    return datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%S.%fZ')


def _safe_value(flag: str, token: str) -> str:
    if SECRET_FLAG.search(flag) and not token.startswith('--'):
        return '<redacted>'
    if token[:1] in ('{', '[') and token.rstrip()[-1:] in ('}', ']'):
        return '<inline-json>'
    return token


def safe_argv(argv) -> list[str]:
    """The argv as given, minus what a log must not hold: inline JSON (a path to an input file stays) and the value of a
    flag that names a secret. Both the `--flag value` and the `--flag=value` spelling are scanned."""
    given = [str(a) for a in argv]
    out = []
    for index, token in enumerate(given):
        if token.startswith('--') and '=' in token:
            flag, value = token.split('=', 1)
            out.append(flag + '=' + _safe_value(flag, value))
        else:
            out.append(_safe_value(given[index - 1] if index and given[index - 1].startswith('--') else '', token))
    return out


SUBJECT_KEYS = ('finding_id', 'finding_ids', 'waiver_id', 'proposal_id', 'limit', 'subject_hash', 'observation_hash', 'item_id')
SUBJECT_FLAGS = ('--finding-id', '--proposal-id', '--limit', '--item')


ID_SHAPE = re.compile(r'^[A-Za-z0-9_.:/#@-]{1,128}$')


def _scalar_id(value):
    """An identifier only: a short token without spaces, or an integer. Free text is never a subject."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    return value if isinstance(value, str) and ID_SHAPE.match(value) else None


def _find(value, key, depth):
    """The first scalar id (or list of scalar ids) under ``key``. The recovery entries are never read."""
    if depth < 0:
        return None
    if isinstance(value, dict):
        if key in value:
            found = value[key]
            if isinstance(found, list):
                ids = [i for i in map(_scalar_id, found) if i is not None]
                if ids:
                    return ids
            elif _scalar_id(found) is not None:
                return found
        value = [v for k, v in value.items() if k != 'recovery']
    if isinstance(value, list):
        for item in value:
            found = _find(item, key, depth - 1)
            if found is not None:
                return found
    return None


def stop_subject(result, argv) -> dict:
    """What a refusal is about: the finding, waiver, proposal, limit or item it names, in its details or in the command
    that was refused. Two refusals for different subjects are two approvals; repeats of one are a single approval."""
    subject = {}
    for key in SUBJECT_KEYS:
        found = _find(result, key, 3)
        if found is not None:
            subject[key] = found
    tokens = [str(a) for a in argv or []]
    for flag in SUBJECT_FLAGS:
        if flag in tokens[:-1]:
            subject[flag[2:]] = tokens[tokens.index(flag) + 1]
    return subject


def record_stop(root: Path, stop: dict) -> dict:
    """Append one stop to ``<control>/stops.jsonl`` with the locked append telemetry uses. Never raises."""
    try:
        if not isinstance(stop, dict) or not (stop.get('reason_code') or stop.get('decision') or stop.get('kind') == 'delivered'):
            return {'recorded': False, 'gap': 'invalid_stop'}
        entry = {key: value for key, value in stop.items() if value is not None}
        entry.setdefault('ts', now())
        return locked_append(Path(root), 'stops.jsonl', '.stops.lock', entry, keep_refusals=False)
    except Exception as exc:  # a stop record never masks the refusal it describes
        warn_utf8(f'devflow: warning: stop telemetry gap: {exc}')
        return {'recorded': False, 'gap': str(exc)}


# -- matching a printed recovery ----------------------------------------------------------------------------------

from .recovery import GLOBAL_OPTIONS, strip_global_options  # noqa: E402,F401  (task 27e M7: one shared stripper)


def _command_argv(argv) -> list:
    """``argv`` without the parser's leading global options (task 27e M1-F2)."""
    return strip_global_options(argv)


def _plain(argv) -> tuple:
    """The command's words: every token of ``_command_argv`` that is not a flag."""
    return tuple(t for t in _command_argv(argv) if not t.startswith('-'))


def _words(argv) -> tuple:
    return _plain(argv)[:2]


def _is_human_decision(entry: dict, extra: frozenset = frozenset()) -> bool:
    if entry.get('source') == 'human-decision':
        return True
    argv = entry.get('argv')
    if not isinstance(argv, list):
        return False
    three = _plain(argv)[:3]
    return _words(argv) in (HUMAN_COMMANDS | extra) or three in HUMAN_COMMANDS_3


def _succeeded(entry: dict) -> bool:
    return entry.get('result') == 'ok' and not entry.get('reason_code')  # a blocked decision exits 0 and still refused


def _read_only(argv) -> bool:
    if _words(argv)[:1] == ('build',):  # build verify records evidence
        return False
    return any(word in READ_ONLY for word in _command_argv(argv)[:4] if not word.startswith('-'))


def _chain(entry: dict) -> list:
    """The commands a printed command entry has the agent run, in order: its own, then each ``then`` step."""
    then = entry.get('then')
    if entry.get('kind') == 'settings-change':
        # Within hard bounds a setting change is the agent's own recovery: the rerun succeeding is the evidence it took.
        return [then] if isinstance(then, list) and then and all(isinstance(t, str) for t in then) else []
    if entry.get('kind') != 'command' or not isinstance(entry.get('argv'), list):
        return []
    if isinstance((entry.get('inputs') or {}).get('input'), dict):  # "make the input smaller": a re-run proves nothing
        return []
    steps = [entry['argv']]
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


# -- AL1: the command a recovery names ---------------------------------------------------------------------------

def _preflight_codes() -> frozenset:
    from .run_preflight import ARGV_PROBLEM_CODES, PROBLEM_CODES
    # AUT-4's run-start checks, plus the env_allow and effect-limit refusals the same checks stand for at the command
    # that meets them: an env_allow refused by a gate or verify command, and missing effect limits at dispatch.
    # EFFECT_BLOCKED is one of them only for a missing or exhausted limit (task 27c F7, ``always_defect``).
    return frozenset(PROBLEM_CODES) | ARGV_PROBLEM_CODES | {'EFFECT_LIMITS_MISSING', 'INVALID_GATE_ENV_ALLOW', 'GATE_ENV_NOT_ALLOWED'}


PREFLIGHT_CODES = _preflight_codes()
# AM4: VERIFY_RUNNER_CHANGED after implementation can only be met by re-proving RED against committed code.
ALWAYS_DEFECT_CODES = frozenset({'WORKER_BACKEND_CHANGED', 'GATE_RUNNER_CHANGED', 'RUN_RESTARTED', 'RUN_DISCARDED',
                                 'VERIFY_RUNNER_CHANGED'}) | PREFLIGHT_CODES
from .test_integrity import (CONTRACT_MISMATCH_BLOCKER, LINKED_RED_MISSING_BLOCKER, BINDING_FIELD_BLOCKER,  # noqa: E402
                             LEGACY_RED_BLOCKER, BASELINE_MISSING_BLOCKER, RETAINED_BASELINE_BLOCKER)
RE_PROOF_BLOCKERS = frozenset({CONTRACT_MISMATCH_BLOCKER, LINKED_RED_MISSING_BLOCKER, BINDING_FIELD_BLOCKER, LEGACY_RED_BLOCKER,
                               BASELINE_MISSING_BLOCKER, RETAINED_BASELINE_BLOCKER})  # AL2, AL4, AM4, AN2
SUBJECT_IDENTITY_FLAGS = ('--item', '--item-id', '--attempt-id', '--perspective', '--package-hash')
PERSPECTIVE_NAMES = ('code', 'test', 'architecture', 'security')
INVOCATION_FLAGS = ('--model-invocation-id', '--invocation-ref')


def always_defect(stop: dict, entries: list, later: list) -> bool:
    """AL1 condition 3 (and AL2): a stop no in-run recovery turns into an agent recovery."""
    code = stop.get('reason_code')
    if code in ALWAYS_DEFECT_CODES:
        return True
    if code == 'EFFECT_BLOCKED':
        from .effect_claims import SCOPE_ACTIVE_BLOCKER
        blockers = stop.get('blocker_ids')
        if not isinstance(blockers, list) or SCOPE_ACTIVE_BLOCKER not in blockers:
            return True  # a missing or exhausted limit, or a row that cannot say which effect gate fired
    if code == 'TEST_INTEGRITY_BLOCKED':
        blockers = stop.get('blocker_ids')
        if not isinstance(blockers, list) or not blockers or RE_PROOF_BLOCKERS & set(blockers):
            return True  # a row that cannot say which integrity gate fired fails closed
    return _defect_kind(stop, entries, later) == 'run-restart'


def _path(argv) -> tuple:
    """The CLI command path: every word before the first flag."""
    words = []
    for token in _command_argv(argv):
        if token.startswith('-'):
            break
        words.append(token)
    return tuple(words)


def _is_read(argv) -> bool:
    path = _path(argv)
    if path[:2] == ('build', 'verify'):  # records evidence
        return False
    return any(word in READ_ONLY for word in path)


def _flag_values(argv, flags=SUBJECT_IDENTITY_FLAGS) -> dict:
    tokens = [str(a) for a in argv or []]
    out = {}
    for index, token in enumerate(tokens[:-1]):
        if token in flags and not PLACEHOLDER.match(tokens[index + 1]):
            out.setdefault(token, tokens[index + 1])
    for token in tokens:
        if token.startswith('--') and '=' in token and token.split('=', 1)[0] in flags:
            flag, value = token.split('=', 1)
            if not PLACEHOLDER.match(value):
                out.setdefault(flag, value)
    return out


def _final_chain(entries: list) -> list:
    """The steps of the recovery's last command-kind entry (a command, or a settings change and its rerun)."""
    for entry in reversed(entries):
        if entry.get('kind') in ('command', 'settings-change'):
            return _chain(entry)
    return []


def _final_step(entries: list):
    """The final command-kind step the recovery names: the last step of its last command-kind entry."""
    chain = _final_chain(entries)
    return chain[-1] if chain else None


def _flag(argv, flag):
    """The literal value of ``flag`` in ``argv`` (either spelling), or None for a placeholder or an absent flag."""
    tokens = [str(a) for a in argv or []]
    for index, token in enumerate(tokens):
        if token == flag and index + 1 < len(tokens):
            value = tokens[index + 1]
        elif token.startswith(flag + '='):
            value = token.split('=', 1)[1]
        else:
            continue
        return None if PLACEHOLDER.match(value) else value
    return None


def review_perspective(data: dict, argv, result) -> str | None:
    """AM1: the review perspective a `review record` call is about, from the refusal's details or blocker ids, else from
    the invocation receipt's scope (--model-invocation-id, then --invocation-ref), else from the run's reviewer actors
    (--actor-id). ``data`` is the control root's state data (read-only); None when nothing says."""
    if _path(argv)[:2] != ('review', 'record'):
        return None
    result = result if isinstance(result, dict) else {}
    if result.get('perspective') in PERSPECTIVE_NAMES:
        return result['perspective']
    for blocker in result.get('blocker_ids') or []:
        if isinstance(blocker, str) and blocker.startswith('perspective:') and blocker.split(':', 1)[1] in PERSPECTIVE_NAMES:
            return blocker.split(':', 1)[1]
    run = ((data or {}).get('runs') or {}).get(_flag(argv, '--run-id')) or {}
    receipts = run.get('model_receipts') if isinstance(run.get('model_receipts'), dict) else {}
    identifier, reference = _flag(argv, '--model-invocation-id'), _flag(argv, '--invocation-ref')
    found = [receipts.get(identifier)] if identifier else [r for r in receipts.values() if isinstance(r, dict)
                                                           and reference and r.get('invocation_ref') == reference]
    if len(found) == 1 and isinstance(found[0], dict):
        scope = found[0].get('scope') if isinstance(found[0].get('scope'), dict) else {}
        if scope.get('perspective') in PERSPECTIVE_NAMES:
            return scope['perspective']
    actor = _flag(argv, '--actor-id')
    actors = run.get('actors') if isinstance(run.get('actors'), dict) else {}
    named = {key.split('_')[-2] for key, value in actors.items()
             if actor and value == actor and isinstance(key, str) and key.endswith('_reviewer') and key.count('_') >= 2}
    named &= set(PERSPECTIVE_NAMES)
    return named.pop() if len(named) == 1 else None


def _same_review_subject(stop: dict, entry: dict) -> bool:
    """AM1: a review stop is cleared only for the same perspective; when its perspective is unknown, only by a success
    of the same invocation."""
    if stop.get('perspective'):
        return entry.get('perspective') == stop['perspective']
    scope = stop.get('dispatch_scope') if _path(stop.get('argv'))[:2] == ('review', 'dispatch') else None
    if isinstance(scope, dict) and scope.get('package_hash'):
        # Task 27h: a dispatch stop names its review in --input (or its reviewer binding): the record of the same
        # package and perspective (none for acceptance) resolves it, never another item's record.
        return (_flag(entry.get('argv'), '--package-hash') == scope['package_hash']
                and entry.get('perspective') == scope.get('perspective'))
    for flag in INVOCATION_FLAGS:
        mine = _flag(stop.get('argv'), flag)
        if mine:
            return _flag(entry.get('argv'), flag) == mine
    return False


ATTACH_SCOPE_KEYS = ('binding_id', 'role', 'perspective', 'package_hash', 'item_id')


def _same_attach_subject(stop: dict, entry: dict) -> bool:
    """F8: a `host attach` stop is cleared only by an attach of the same binding (and perspective), else of the same role,
    perspective, package and item, read from each row's input file (``attach_scope``). When the stop's file could not be
    read, only an attach of the same --file counts (as AM1 falls back to the same invocation); a stop that names no file
    (a hook block) keeps the command path and scope match."""
    mine = stop.get('attach_scope')
    if isinstance(mine, dict) and mine:
        theirs = entry.get('attach_scope') if isinstance(entry.get('attach_scope'), dict) else {}
        keys = ['binding_id', 'perspective'] if mine.get('binding_id') else ['role', 'perspective', 'package_hash', 'item_id']
        keys = [key for key in keys if key in mine]
        return bool(keys) and all(theirs.get(key) == mine[key] for key in keys)
    given = _flag(stop.get('argv'), '--file')
    return not given or _flag(entry.get('argv'), '--file') == given


def _contract_target_ids(contract: dict) -> list:
    """Every target id a contract input names, in a behaviour or a neighbouring case."""
    found = set()
    for key in ('behaviors', 'neighboring'):
        for row in contract.get(key) if isinstance(contract.get(key), list) else []:
            for target in row.get('target_ids') if isinstance(row, dict) and isinstance(row.get('target_ids'), list) else []:
                if isinstance(target, str):
                    found.add(target)
    return sorted(found)


def _contract_side(stop: dict):
    """Task 27e I1: a test-quality refusal the contract caused (CONTRACT_TARGET_UNVERIFIED names its targets as
    ``target:`` blocker ids, and only it does) as ``(item_id, target_ids)``, else None."""
    blockers = stop.get('blocker_ids') if isinstance(stop.get('blocker_ids'), list) else []
    targets = sorted(b[len('target:'):] for b in blockers if isinstance(b, str) and b.startswith('target:'))
    if stop.get('reason_code') != 'TEST_QUALITY_BLOCKED' or not targets:
        return None
    items = [b[len('item:'):] for b in blockers if isinstance(b, str) and b.startswith('item:')]
    return (items[0] if items else None), targets


def recorded_scope(root: Path, argv, operation_id, run_id) -> dict:
    """Task 27e R2-1: what a successful `review contract` or `build extend-tests` recorded, from DevFlow's own journal
    (the event its operation committed) and stored state, never from its --input file. Stamped on the command's telemetry
    row when it succeeds: ``contract_scope`` ({item_id, target_ids} of the contract actually stored) or
    ``extension_scope`` ({item_id, target_ids} of the extension recorded). Empty when nothing was recorded (a contract
    that became a clarification question, an unknown operation). Never raises."""
    try:
        path = _path(argv)[:2]
        kinds = {('review', 'contract'): 'domain.enforcement.implementation-contract',
                 ('build', 'extend-tests'): 'domain.enforcement.test-extension'}
        if path not in kinds or not isinstance(operation_id, str) or not isinstance(run_id, str):
            return {}
        from .storage_access import operation_lookup, read_current
        event = operation_lookup(Path(root), operation_id)
        request = (event or {}).get('payload', {}).get('request', {}) if isinstance(event, dict) else {}
        record = request.get('record') if isinstance(request, dict) else None
        if not event or event.get('kind') != kinds[path] or request.get('run_id') != run_id or not isinstance(record, dict):
            return {}
        if path == ('build', 'extend-tests'):
            targets = record.get('target_ids') if isinstance(record.get('target_ids'), list) else []
            return {'extension_scope': {'item_id': _scalar_id(record.get('item_id')),
                                        'target_ids': sorted(t for t in targets if isinstance(t, str))}}
        scope = record.get('scope') if isinstance(record.get('scope'), dict) else {}
        item = _scalar_id(scope.get('item_id'))
        run = read_current(Path(root), run_id=run_id)['data'].get('runs', {}).get(run_id) or {}
        stored = [run.get('implementation_contracts', {}).get('item:' + item if item else scope.get('role', 'branch'))]
        stored += list(run.get('implementation_contract_history') or [])
        if not any(isinstance(c, dict) and c.get('scope') == scope and c.get('behaviors') == record.get('behaviors')
                   and c.get('neighboring') == record.get('neighboring') for c in stored):
            return {}  # not stored as a contract (a question was recorded instead)
        return {'contract_scope': {'item_id': item, 'target_ids': _contract_target_ids(record)}}
    except Exception:
        return {}


def _same_contract_subject(stop: dict, entry: dict, between: list) -> bool:
    """Task 27e I1/R2-1: a contract-side stop is cleared only by a renewed contract of the same item, as DevFlow stored it
    (``contract_scope``, stamped from the journal), that no longer names the unverified targets, or that names them after
    a recorded `build extend-tests` of that item (``extension_scope``) added them all. A row without the stamp clears
    nothing."""
    item, targets = _contract_side(stop)
    scope = entry.get('contract_scope') if isinstance(entry.get('contract_scope'), dict) else None
    if not scope or not item or scope.get('item_id') != item:
        return False
    if not set(targets) & set(scope.get('target_ids') or []):
        return True
    added = set()
    for row in between:
        extension = row.get('extension_scope') if isinstance(row, dict) and isinstance(row.get('extension_scope'), dict) else None
        if extension and _succeeded(row) and extension.get('item_id') == item:
            added |= set(extension.get('target_ids') or [])
    return set(targets) <= added


def _same_dispatch_subject(stop: dict, entry: dict) -> bool:
    """AP3: a `review dispatch` stop is cleared only by a dispatch of the same perspective, read from each call's --input;
    when the stop's perspective is unknown, only by a dispatch of the same --input (none named: the path and scope match)."""
    mine = (stop.get('dispatch_scope') or {}).get('perspective')
    if mine:
        return (entry.get('dispatch_scope') or {}).get('perspective') == mine
    given = _flag(stop.get('argv'), '--input')
    return not given or _flag(entry.get('argv'), '--input') == given


# AP2: the command that records each human decision kind, so a hook stop knows which decisions could resolve it.
DECISION_COMMANDS = {
    'specification-approval': (('spec', 'approve'),), 'document-approval': (('document', 'approve'),),
    'reviewer-authorization': (('review', 'authorize-model'),), 'external-finding-decision': (('run', 'resolve-finding'),),
    'waiver-provenance': (('run', 'waive-finding'),), 'waiver-independence': (('run', 'waive-finding'),),
    'waiver-severity': (('run', 'waive-finding'),), 'protected-change-approval': (('build', 'test-change', 'approve'),),
    'limit-override-approval': (('run', 'approve'),), 'amend-item-approval': (('run', 'approve'),),
    'gate-change-approval': (('run', 'approve'),), 'red-evidence-decision': (('run', 'approve'),),
    'effect-limits-extension-approval': (('enforcement', 'extend-effects'),),
    'protection-inventory-approval': (('enforcement', 'protect-inventory'),),
    'effect-limits-approval': (('enforcement', 'configure-effects'),), 'reviewer-question-answer': (('enforcement', 'answer'),)}


def _related_decisions(stop: dict, entries: list):
    """AP2: the decision kinds that could resolve a hook stop (its code's own kinds and the human-decision kinds its recovery
    names) and the command words that record them."""
    code = stop.get('reason_code')
    kinds = {kind for table in (HUMAN_APPROVALS, EXTRA_APPROVALS, SPEC_FAMILY) for kind, codes in table.items() if code in codes}
    kinds |= {e.get('decision') for e in entries if e.get('kind') == 'human-decision' and e.get('decision')}
    # AP5: a `command` step whose command records a human decision (such as `enforcement answer`) names that decision too.
    by_words = {w: kind for kind, commands in DECISION_COMMANDS.items() for w in commands}
    for entry in entries:
        if entry.get('kind') == 'command' and isinstance(entry.get('argv'), list):
            plain = _plain(entry['argv'])
            for named in (plain[:2], plain[:3]):
                if named in by_words and (named in HUMAN_COMMANDS or named in HUMAN_COMMANDS_3 or named == ('review', 'authorize-model')):
                    kinds.add(by_words[named])
    words = {w for kind in kinds for w in DECISION_COMMANDS.get(kind, ())}
    words |= {_plain(e.get('argv'))[:n]
              for e in entries if e.get('kind') == 'human-decision' for n in (2, 3)}
    return kinds, words


def _breaks_hook_chain(entry: dict, kinds: set, words: set) -> bool:
    if entry.get('source') == 'human-decision':
        return entry.get('decision') in kinds
    argv = entry.get('argv')
    if not isinstance(argv, list):
        return False
    plain = _plain(argv)
    return plain[:2] in words or plain[:3] in words


# Task 27h: the report's human-decision rows (by operation id) that resolve a refused stop, mapped to that stop's
# operation id. Such a decision belongs to its own stop, so it does not break another stop's resolution chain.
import contextvars  # noqa: E402
FOREIGN_DECISIONS = contextvars.ContextVar('devflow_foreign_decisions', default={})


def _decided_elsewhere(stop: dict, entry: dict) -> bool:
    owners = FOREIGN_DECISIONS.get()
    ops = [entry.get('operation_id'), *(entry.get('journal_operation_ids') or [])]
    mine = {owners[op] for op in ops if isinstance(op, str) and op in owners}
    return bool(mine) and _stop_key(stop) not in mine


def _stop_key(row: dict) -> tuple:
    """A refused row's identity: a refused input and the refusal of its corrected call may share an operation id."""
    return (row.get('operation_id'), row.get('reason_code'), row.get('ts'))


def _names_resolution(stop: dict, entries: list, later: list, flags=SUBJECT_IDENTITY_FLAGS, related_only=False):
    """AL1 condition 2: the earliest later success that is the command the recovery names, as ``resolved_by``."""
    final = _final_step(entries)
    if not isinstance(final, list) or not _path(final) or _is_read(final):
        return None
    path = _path(final)
    printed = _flag_values(final, flags)
    own = _flag_values(stop.get('argv'), flags)
    # R's subject: what R names, on the flags the named command takes; the printed step fills any R does not name.
    subject = {flag: own.get(flag, value) for flag, value in printed.items()}
    subject.update({flag: value for flag, value in own.items() if flag in [str(t) for t in final]})
    phase = _flag(final, '--phase')  # AM2: the final step's own phase, never R's (a RED success never clears a GREEN step)
    review = path[:2] == ('review', 'record')
    # Task 27h round 1 (I1): a decision whose argv is a read (`run status`: the person acts outside DevFlow) never makes
    # a later read of that command a human decision.
    human_words = frozenset(_words(e.get('argv')) for e in entries if e.get('kind') == 'human-decision'
                            and not _read_only([str(a) for a in e.get('argv') or []]))
    related = _related_decisions(stop, entries) if related_only else None
    contract_side = path[:2] == ('review', 'contract') and _contract_side(stop) is not None
    for position, entry in enumerate(later):
        if not isinstance(entry, dict):
            continue
        if (_breaks_hook_chain(entry, *related) if related_only else _is_human_decision(entry, human_words)):
            if not related_only and _decided_elsewhere(stop, entry):
                continue  # another refused stop's own decision
            return None
        argv = entry.get('argv')
        if not isinstance(argv, list) or not _succeeded(entry) or _path(argv) != path:
            continue
        theirs = _flag_values(argv, flags)
        if not all(theirs.get(flag) == value for flag, value in subject.items()):
            continue
        if phase is not None and _flag(argv, '--phase') != phase:
            continue
        if review and not _same_review_subject(stop, entry):
            continue
        if path[:2] == ('host', 'attach') and not _same_attach_subject(stop, entry):
            continue
        if path[:2] == ('review', 'dispatch') and not _same_dispatch_subject(stop, entry):
            continue
        if contract_side and not _same_contract_subject(stop, entry, later[:position]):
            continue
        return {'operation_id': entry.get('operation_id'), 'command': ' '.join(path)}
    return None


# F1: a hook stop has no argv; its scope is the run, binding, item, attempt, package and perspective it was evaluated for.
HOOK_SCOPE_FLAGS = SUBJECT_IDENTITY_FLAGS + ('--run-id', '--binding-id')
HOOK_SCOPE_FIELDS = (('--run-id', 'run_id'), ('--binding-id', 'binding_id'), ('--item', 'work_item'), ('--item', 'item_id'),
                     ('--attempt-id', 'attempt_id'), ('--package-hash', 'package_hash'), ('--perspective', 'perspective'))


def _hook_scope(stop: dict) -> dict:
    """The hook stop with an argv that names only its scope, so the AL1 match compares the same flags a CLI refusal names."""
    argv = []
    for flag, field in HOOK_SCOPE_FIELDS:
        value = stop.get(field)
        if flag not in argv and _scalar_id(value) is not None and not isinstance(value, int):
            argv += [flag, value]
    return {**stop, 'argv': argv}


# -- classification -----------------------------------------------------------------------------------------------

def _entries(stop: dict) -> list:
    value = stop.get('recovery')
    return [e for e in value if isinstance(e, dict)] if isinstance(value, list) else []


def _approval_kind(stop: dict, entry: dict):
    if stop.get('approval_kind'):
        return stop['approval_kind']
    given = (entry.get('inputs') or {}).get('--input')
    return given.get('kind') if isinstance(given, dict) else None


def _question_blocked(stop: dict) -> bool:
    """The stop names a pending question among its blockers (``question:<id>``)."""
    blockers = stop.get('blocker_ids')
    return isinstance(blockers, list) and any(isinstance(b, str) and b.startswith('question:') and len(b) > 9 for b in blockers)


def _human(stop: dict, entries: list):
    code = stop.get('reason_code')
    if code in ATTESTED_CODES and stop.get('result') == 'ok':  # the recorded receipt of the person's attestation
        return {'class': 'human-approval', 'decision': ATTESTED_CODES[code], 'reason_code': code, 'outside_spec_list': True}
    for entry in entries:
        if entry.get('kind') != 'human-decision':
            continue
        decision = entry.get('decision')
        result = {'class': 'human-approval', 'decision': decision, 'reason_code': code}
        if code == 'INVALID_EVENT' and decision in INPUT_DECISIONS:
            return result  # task 27g item 12: the person's own decision command refused for its input shape
        if decision == 'reviewer-question-answer' and _question_blocked(stop):
            return result  # task 27g F4 (BX4): a stop held by a pending reviewer question, whatever command it refused
        if decision in HUMAN_APPROVALS or decision in EXTRA_APPROVALS:
            kind = APPROVAL_KINDS.get(decision)
            if kind and _approval_kind(stop, entry) != kind:
                continue
            if code in HUMAN_APPROVALS.get(decision, frozenset()) | EXTRA_APPROVALS.get(decision, frozenset()) or (kind and code in APPROVAL_CODES):
                return result
            if decision == 'limit-override-approval' and code not in SPECIFIC_CODES:
                return result  # a limit refusal recovered by a run-scoped override is the limit-override approval
        elif decision in SPEC_FAMILY and code in SPEC_FAMILY[decision]:
            return result
        elif decision in OUTSIDE_SPEC_LIST:
            if decision in FIRST_ENTRY_DECISIONS and entry is not entries[0]:
                continue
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


# Task 27i-3: REVIEWER_BRIEF_OVER_LIMIT is the same reviewer-prompt setting, refused for DevFlow's fixed brief.
SETTING_SCORED_CODES = frozenset({'CONTEXT_BUDGET_EXCEEDED', 'NATIVE_CONTEXT_OVERFLOW', 'REVIEWER_BRIEF_OVER_LIMIT'})


def _override_limit(entries: list):
    for entry in entries:
        if entry.get('kind') == 'human-decision' and entry.get('decision') == 'limit-override-approval':
            subject = ((entry.get('inputs') or {}).get('--input') or {}).get('subject')
            if isinstance(subject, dict) and isinstance(subject.get('limit'), str):
                return subject['limit']
    return None


def _took_override_route(stop: dict, entries: list, later: list) -> bool:
    """Task 27h round 1 (C1): before the refused command next succeeds, a successful `run set-limit` of the stop's
    limit, or a successful `run approve` of a limit-override naming it, means the person's run-scoped route was taken."""
    limit = _override_limit(entries)
    if limit is None:
        return False
    words = _words(stop.get('argv'))
    for row in later:
        if not isinstance(row, dict) or not _succeeded(row):
            continue
        argv = row.get('argv')
        if _words(argv) == ('run', 'set-limit') and _flag(argv, '--limit') == limit:
            return True
        if _words(argv) == ('run', 'approve'):
            given = _attach_input(argv, row.get('cwd'), flag='--input')
            subject = (given or {}).get('subject')
            if (given or {}).get('kind') == 'limit-override' and isinstance(subject, dict) and subject.get('limit') == limit:
                return True
        if words and _words(argv) == words:
            return False
    return False


def classify_stop(stop: dict, later: list, earlier=()) -> dict:
    """``{'class', 'decision'|'defect_kind', 'reason_code'}`` for one stop.

    ``later`` is the same run's telemetry after the stop (CLI measurements and stop records, in order). ``earlier`` is
    the run's telemetry before it; it only tells a human re-specification from a bare run restart (PLAN_STALE)."""
    code = stop.get('reason_code')
    entries = _entries(stop)
    if (code in SETTING_SCORED_CODES and any(e.get('kind') == 'settings-change' for e in entries)
            and not _took_override_route(stop, entries, later or [])):
        # Task 27h (user decision M4-F1, keep the spec): unless the person's run-scoped override was taken, the
        # committed setting stays the agent's own recovery, classified as before (round 1 C1).
        entries = [e for e in entries if e.get('kind') == 'settings-change']
    human = _human(stop, entries)
    if human:
        return human
    if code == 'PLAN_STALE' and _has(entries, 'run', 'start'):  # the run's plan is fixed: only a new run clears it
        if _specified(earlier):
            return {'class': 'human-approval', 'decision': 'specification-approval', 'reason_code': code,
                    'deviation': 'respecification-new-run'}
        return {'class': 'defect', 'defect_kind': 'run-restart', 'reason_code': code}
    later = later or []
    if entries and not always_defect(stop, entries, later):  # AL1 conditions 1 and 3
        if stop.get('source') == 'hook':  # F1: the command path and scope, as for a CLI refusal, plus its run and binding
            resolved = _names_resolution(_hook_scope(stop), entries, later, HOOK_SCOPE_FLAGS, related_only=True)
        else:
            resolved = _names_resolution(stop, entries, later)
        if resolved:
            return {'class': 'agent-recovered', 'reason_code': code, 'resolved_by': resolved}
    return {'class': 'defect', 'defect_kind': _defect_kind(stop, entries, later), 'reason_code': code}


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


def _delivery_checked(rows: list) -> list:
    """Task 27e M4: a prompt advisory is recorded before the adapter delivers it (``delivery: pending``), and the adapter
    confirms the delivery afterwards (a ``kind: delivered`` row). The prompt hook fails closed (`onFailure: block`), so
    an advisory whose delivery was never confirmed (the host killed the adapter) blocked the prompt: it is a stop. The
    confirmation rows themselves are dropped."""
    confirmed = {row.get('delivery_id') for row in rows if row.get('kind') == 'delivered' and row.get('delivery_id')}
    out = []
    for row in rows:
        if row.get('kind') == 'delivered':
            continue
        if row.get('delivery') == 'pending' and row.get('delivery_id') not in confirmed:
            row = {**{k: v for k, v in row.items() if k != 'kind'}, 'delivery': 'unconfirmed'}
        out.append(row)
    return out


def _all_rows(root: Path) -> list:
    """Every CLI measurement and stop record in the control root, in time order. A refused or blocked command's row
    carries its code and recovery: it is a stop."""
    calls = [{'source': 'cli', **row} for row in _read_jsonl(root / 'offload.jsonl')]
    stops = _delivery_checked(_read_jsonl(root / 'stops.jsonl'))
    merged = [(row.get('ts') or '', index, row) for index, row in enumerate(calls + stops)]
    return [row for _, _, row in sorted(merged, key=lambda item: item[:2])]


ATTACH_FILE_MAX_BYTES = 65536


INPUT_FLAGS = {('host', 'attach'): '--file', ('review', 'dispatch'): '--input'}


def _attach_input(argv, cwd=None, flag=None):
    """The input file of a `host attach` (--file) or `review dispatch` (--input) row, read only when that is safe: a
    regular file of at most 64 KiB holding a JSON object. Anything else (a placeholder, a missing file, a pipe, a large or
    malformed file, a relative path on a row that records no cwd) is None. The file is read as it is now, not as it was
    when the command ran."""
    flag = flag or INPUT_FLAGS.get(_path(argv)[:2])
    if flag is None:
        return None
    given = _flag(argv, flag)
    if not given:
        return None
    if not os.path.isabs(given):  # M3: relative to the command's cwd, which only a row that records it names
        if not (isinstance(cwd, str) and os.path.isabs(cwd)):
            return None
        given = os.path.join(cwd, given)
    try:
        handle = os.open(given, os.O_RDONLY | getattr(os, 'O_NONBLOCK', 0))
    except (OSError, ValueError):
        return None
    try:
        info = os.fstat(handle)
        if not stat.S_ISREG(info.st_mode) or info.st_size > ATTACH_FILE_MAX_BYTES:
            return None
        raw = os.read(handle, ATTACH_FILE_MAX_BYTES + 1)
    except OSError:
        return None
    finally:
        os.close(handle)
    try:
        value = json.loads(raw.decode('utf-8')) if len(raw) <= ATTACH_FILE_MAX_BYTES else None
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


def _with_attach_scope(rows: list, bindings: dict) -> list:
    """F9: a `host attach` row carries its run inside --file, not --run-id. Each such row gets the scope its file names
    (``attach_scope``), and a row that names no run is attributed to the file's run_id, else to the run of the binding it
    names. A file that cannot be read safely leaves the row as it was."""
    out = []
    for row in rows:
        given = _attach_input(row.get('argv'), row.get('cwd'))
        if given is None:
            out.append(row)
            continue
        if _path(row.get('argv'))[:2] == ('review', 'dispatch'):  # AP3: the perspective lives in --input
            binding = bindings.get(given.get('binding_id')) if _scalar_id(given.get('binding_id')) is not None else None
            binding = binding if isinstance(binding, dict) else {}
            perspective = given.get('perspective', binding.get('perspective'))
            scope = {'perspective': perspective} if perspective in PERSPECTIVE_NAMES else {}
            package = given.get('package_hash', binding.get('package_hash'))  # task 27h: the review it dispatched
            if isinstance(_scalar_id(package), str):
                scope['package_hash'] = package
            out.append({**row, 'dispatch_scope': scope})
            continue
        scope = {key: given[key] for key in ATTACH_SCOPE_KEYS if _scalar_id(given.get(key)) is not None}
        row = {**row, 'attach_scope': scope}
        if not row.get('run_id'):
            run_id = given.get('run_id') if isinstance(_scalar_id(given.get('run_id')), str) else None
            binding = bindings.get(scope.get('binding_id')) if scope.get('binding_id') else None
            run_id = run_id or (binding.get('run_id') if isinstance(binding, dict) and isinstance(_scalar_id(binding.get('run_id')), str) else None)
            if run_id:
                row = {**row, 'run_id': run_id, 'run_from': 'attach-file'}
        out.append(row)
    return out


def _host_bindings(root: Path) -> dict:
    try:
        from .store import read_state
        bindings = read_state(root).get('data', {}).get('host_bindings', {})
    except Exception:
        return {}
    return bindings if isinstance(bindings, dict) else {}


def _is_stop(row: dict) -> bool:
    return bool(row.get('reason_code')) and row.get('kind') != 'advisory' and row.get('source') != 'human-decision'


def _is_start(row: dict) -> bool:
    return _succeeded(row) and _words(row.get('argv')) == ('run', 'start')


def _is_spec_approval(row: dict) -> bool:
    return ((_succeeded(row) and _words(row.get('argv')) == ('spec', 'approve'))
            or (row.get('source') == 'human-decision' and row.get('decision') == 'specification-approval'))


def _discarded_in_state(root: Path) -> list:
    """Runs the control root's own state records as discarded (read-only; a root without state has none)."""
    try:
        from .store import read_state
        return [run_id for run_id, run in read_state(root).get('data', {}).get('runs', {}).items() if run.get('status') == 'discarded']
    except Exception:
        return []


def _earlier_in_state(root: Path, run_id: str):
    """(other runs the control root's state holds, problem). State keeps runs in key order, not start order, so any other
    run counts: one control root per acceptance run. A state that cannot be read, or that lacks this run, is a problem."""
    try:
        from .store import read_state
        ids = list(read_state(root).get('data', {}).get('runs', {}))
    except Exception:
        return [], 'state-unreadable'
    if run_id not in ids:
        return [], 'run-absent'
    return [other for other in ids if other != run_id], None


def _restarts(root: Path, rows: list, run_id: str) -> tuple:
    """(defects, deviations) for a run that is a restart: another run started earlier in this root, a discarded run."""
    defects, deviations = [], []
    starts = [(index, row) for index, row in enumerate(rows) if _is_start(row)]
    mine = [index for index, row in starts if row.get('run_id') == run_id]
    if mine:
        earlier = [index for index, row in starts if row.get('run_id') != run_id and index < mine[0]]
        if earlier:
            entry = {'class': 'defect', 'defect_kind': 'run-restart', 'reason_code': 'RUN_RESTARTED',
                     'operation_id': rows[mine[0]].get('operation_id'), 'ts': rows[mine[0]].get('ts')}
            if any(_is_spec_approval(row) for row in rows[earlier[-1] + 1:mine[0]]):  # T3: a human re-specified first
                deviations.append({**entry, 'class': 'human-approval', 'decision': 'specification-approval',
                                   'deviation': 'respecification-new-run'})
            else:
                defects.append(entry)
    earlier_in_state, problem = _earlier_in_state(root, run_id)
    if problem:  # fail closed: a state that cannot be read or does not hold this run cannot show there was no restart
        defects.append({'class': 'defect', 'defect_kind': 'run-restart', 'reason_code': 'RUN_RESTARTED', 'detail': problem})
    elif earlier_in_state and not defects and not deviations:  # a run the telemetry never saw start: a lost measurement must not hide a restart
        defects.append({'class': 'defect', 'defect_kind': 'run-restart', 'reason_code': 'RUN_RESTARTED',
                        'earlier_runs': earlier_in_state})
    seen = set()
    for row in rows:
        if _succeeded(row) and _words(row.get('argv')) == ('run', 'discard'):
            seen.add(row.get('run_id'))
            defects.append({'class': 'defect', 'defect_kind': 'run-restart', 'reason_code': 'RUN_DISCARDED',
                            'operation_id': row.get('operation_id'), 'ts': row.get('ts'), 'run_id': row.get('run_id')})
    for discarded in _discarded_in_state(root):
        if discarded not in seen:
            defects.append({'class': 'defect', 'defect_kind': 'run-restart', 'reason_code': 'RUN_DISCARDED', 'run_id': discarded})
    return defects, deviations


def _sole_run_start(root: Path, rows: list, run_id: str):
    """F4(b): the position of the run's start row when the control root holds exactly one run (its state holds only this
    run and the telemetry starts no other), else None. A stop before it is attributed to the run."""
    others, problem = _earlier_in_state(root, run_id)
    if problem or others or any(_is_start(row) and row.get('run_id') != run_id for row in rows):
        return None
    starts = [position for position, row in enumerate(rows) if _is_start(row) and row.get('run_id') == run_id]
    return starts[0] if starts else None


def _authority(record, *, provenance: bool = True) -> bool:
    """A recorded decision names a human actor and, where the reducer demands it, user-message provenance."""
    if not isinstance(record, dict) or not isinstance(record.get('actor_id'), str) or not record['actor_id'].strip():
        return False
    if not provenance:
        return True
    given = record.get('provenance')
    return isinstance(given, dict) and given.get('kind') == 'user-message' and isinstance(given.get('ref'), str) and bool(given['ref'].strip())


def host_prompts_ignored(root: Path, run_id: str) -> list:
    """Task 27i-3 (AUT-8, CX4-F1): each reviewer dispatch of the run whose host-supplied prompt DevFlow ignored, with the
    prompt's sha256 only (DevFlow never keeps the text). A disclosure: it does not change the verdict."""
    import sqlite3
    from .store import WorkflowError, read_state
    try:
        run = read_state(root).get('data', {}).get('runs', {}).get(run_id) or {}
    except (WorkflowError, OSError, ValueError, sqlite3.Error) as exc:
        # Review M6: never "none" when the state cannot be read (``_restarts`` fails such a report anyway).
        return [{'status': 'unavailable', 'reason': (getattr(exc, 'code', None) or type(exc).__name__) + ': ' + str(exc)[:200]}]
    found = {}
    for table in ('native_invocations', 'model_receipts'):
        for invocation, record in sorted((run.get(table) or {}).items()):
            if not isinstance(record, dict):
                continue
            scope = record.get('scope') if isinstance(record.get('scope'), dict) else {}
            for kind, field in (('prompt', 'host_prompt_ignored'), ('task', 'host_task_ignored')):  # review I1: task text too
                ignored = record.get(field)
                if isinstance(ignored, dict):
                    found[(invocation, kind)] = {'invocation_id': invocation, 'kind': kind, 'sha256': ignored.get('sha256'),
                                                 **({'fields': ignored['fields']} if ignored.get('fields') else {}),
                                                 **{key: scope[key] for key in ('role', 'perspective', 'item_id', 'package_hash') if scope.get(key)}}
    return [found[key] for key in sorted(found)]


def journal_records(root: Path, run_id: str) -> list:
    """The run's decision records, in journal order, each ``{'kind', 'subject', 'item', 'seq', 'op'}``.

    ``kind`` is a decision kind of the taxonomy, ``subject`` the most specific identifier the record names (a finding,
    question, repository, observation or proposal hash, a limit name; the run when it names none), ``item`` the work item it
    names or ``(run)``, ``seq`` its journal sequence and ``op`` its operation id. A record without valid human authorization
    is never listed. Events carry no clock: a record's time is that of the successful command row with the same operation id
    (``acceptance_report`` adds it as ``at``). Unreadable state has none here: ``_restarts`` already fails the report closed."""
    try:
        from .store import read_state
        state = read_state(root)
    except Exception:
        return []
    run = state.get('data', {}).get('runs', {}).get(run_id) or {}
    out = []
    events = [e for e in (state.get('operations') or {}).values() if isinstance(e, dict)]
    for event in sorted(events, key=lambda e: e.get('sequence') if isinstance(e.get('sequence'), int) else 0):
        kind, payload = event.get('kind'), event.get('payload') or {}
        request = payload.get('request') if isinstance(payload.get('request'), dict) else {}
        record = request.get('record') if isinstance(request.get('record'), dict) else {}
        ours = request.get('run_id') == run_id

        def add(decision, subject, item=None, **extra):
            out.append({'kind': decision, 'subject': str(subject), 'item': item or '(run)',
                        'seq': event.get('sequence'), 'op': event.get('operation_id'), **extra})
        if kind == 'spec.approved':
            approval = payload.get('approval') or {}
            if approval.get('confirmed') is True and approval.get('content_hash') and _authority(approval, provenance=False):
                add('specification-approval', approval['content_hash'])
        elif kind == 'document.approved':
            approval = payload.get('approval') or {}
            if approval.get('proposal_hash') and _authority(approval, provenance=False):
                add('document-approval', approval['proposal_hash'])
        elif kind == 'domain.enforcement.review-model-authorize' and ours:
            proposal = record.get('proposal') if isinstance(record.get('proposal'), dict) else {}
            if _authority(record) and proposal.get('proposal_hash') and record.get('confirmed_hash') == proposal['proposal_hash']:
                add('reviewer-authorization', proposal['proposal_hash'])
        elif kind == 'domain.enforcement.protect-inventory' and ours:
            authorization = record.get('authorization')
            if (isinstance(authorization, dict) and authorization.get('approved') is True and authorization.get('reason')
                    and authorization.get('inventory_hash') and _authority(authorization, provenance=False)):
                add('protection-inventory-approval', record.get('repo_id') or run_id)
        elif kind == 'domain.enforcement.extend-effects' and ours:
            authorization = record.get('authorization')
            if isinstance(authorization, dict) and authorization.get('approved') is True and authorization.get('reason') and _authority(authorization):
                add('effect-limits-extension-approval', record.get('previous_policy_hash') or run_id)
        elif kind == 'domain.enforcement.configure-effects' and ours:
            authorization = record.get('authorization')
            if isinstance(authorization, dict) and authorization.get('approved') is True and _authority(authorization, provenance=False):
                add('effect-limits-approval', run_id)
        elif kind == 'domain.enforcement.approve-protected-change' and ours:
            if record.get('approved') is True and record.get('reason') and _authority(record):
                add('protected-change-approval', record.get('observation_hash') or record.get('proposal_id') or run_id,
                    record.get('item_id'))
        elif kind == 'finding.waived' and payload.get('run_id') == run_id:
            if _authority(payload.get('authorization')):
                finding = next((f for f in run.get('unresolved_findings') or [] if isinstance(f, dict)
                                and f.get('id') == payload.get('finding_id')), {})
                add('waiver-provenance', payload.get('finding_id'), finding.get('item_id'))
        elif kind == 'domain.pr.human-decision' and request.get('run_id') == run_id:
            decision = request.get('decision')
            # An external finding's decision carries user-message provenance; an owner's decision on a reviewer question does not.
            if _authority(decision, provenance=isinstance(decision, dict) and 'provenance' in decision):
                add('external-finding-decision', decision.get('finding_id') or digest_of(decision), decision.get('item_id'))
        elif kind == 'test.change.approved' and payload.get('run_id') == run_id:
            approval = payload.get('approval') or {}
            proposal = (run.get('test_change_proposals') or {}).get(payload.get('proposal_id')) or {}
            if approval.get('approved') is True and _authority(approval, provenance=False):
                add('protected-change-approval', payload.get('proposal_id'), proposal.get('item_id'))
        elif kind == 'run.approval.recorded' and payload.get('run_id') == run_id:
            approval = payload.get('approval') or {}
            subject = approval.get('subject') if isinstance(approval.get('subject'), dict) else {}
            decision = {v: k for k, v in APPROVAL_KINDS.items()}.get(approval.get('kind'))
            if decision == 'red-evidence-decision' and _authority(approval):
                # Task 27i (ruling IA2): the person's red-evidence decision for a behavior, disclosed in the report; it
                # stays outside the AUT-10 list, so the run fails.
                choice = subject.get('choice')
                applied = choice == 'accept-without-red' and _exemption_applied(run, subject)
                add(decision, subject.get('behavior_id') or digest_of(subject), subject.get('item_id'), choice=choice,
                    disclosure=('accepted without RED: ' if applied else 'red-evidence decision recorded, not applied: '
                                if choice == 'accept-without-red' else 'red-evidence decision ('
                                + str(choice) + '): ') + 'behavior ' + str(subject.get('behavior_id')) + ' of '
                               + str(subject.get('item_id')) + ' (targets ' + ', '.join(str(t) for t in subject.get('target_ids') or []) + ')')
            elif decision and _authority(approval):
                add(decision, subject.get('limit') or digest_of(subject), subject.get('item_id') if decision == 'amend-item-approval' else None)
        elif kind == 'domain.enforcement.answer' and ours:
            question = (run.get('clarifications') or {}).get(record.get('id')) or {}
            from .clarifications import answer_authorized  # AM5: the same independence check AI1 applies to decisions
            if _authority(record) and answer_authorized(run, record) and isinstance(record.get('answer'), str) and record['answer'].strip():
                scope = question.get('scope')
                add('reviewer-question-answer', record.get('id'), scope[0] if isinstance(scope, list) and len(scope) == 1 else None)
    return out


def _exemption_applied(run: dict, subject: dict) -> bool:
    """Task 27j item 6 (M6-R1): an accept-without-red decision was applied when a recorded passing test review cites its
    approval key as the red_exemption of that item's behavior row (review record validated it then)."""
    from .human_approvals import approval_key
    key = approval_key('red-evidence-decision', subject)
    for rows in (run.get('reviews') or {}).values():
        for review in rows if isinstance(rows, list) else []:
            if not isinstance(review, dict) or review.get('perspective') != 'test' or review.get('verdict') != 'pass':
                continue
            quality = review.get('test_quality') if isinstance(review.get('test_quality'), dict) else {}
            for row in quality.get('behaviors') or []:
                if (isinstance(row, dict) and row.get('red_exemption') == key and row.get('id') == subject.get('behavior_id')
                        and row.get('item_id', review.get('item_id')) == subject.get('item_id')):
                    return True
    return False


def _pending_questions(root: Path, run_id: str) -> list:
    try:
        from .store import read_state
        run = read_state(root).get('data', {}).get('runs', {}).get(run_id) or {}
        return sorted(str(k) for k, q in (run.get('clarifications') or {}).items() if isinstance(q, dict) and q.get('status') == 'pending')
    except Exception:
        return []


def _rerun_for_run(row: dict, classified: dict, later: list, run_id: str) -> bool:
    """The success that resolved a run-less refusal ran under the refusal's own operation id and names ``run_id``."""
    resolved = classified.get('resolved_by') if isinstance(classified.get('resolved_by'), dict) else {}
    operation = row.get('operation_id')
    if not isinstance(operation, str) or not operation or resolved.get('operation_id') != operation:
        return False
    # Round 1 (M5): the resolver itself, the earliest later success of that operation and command, names the run.
    resolver = next((entry for entry in later if isinstance(entry, dict) and entry.get('operation_id') == operation
                     and _succeeded(entry) and ' '.join(_path(entry.get('argv'))) == resolved.get('command')), None)
    return resolver is not None and resolver.get('run_id') == run_id


def _governing_notes(root: Path, run_id: str) -> list:
    """Task 27i-2 (CX4-O1, ruling IB4): a run started with no governing inputs (its stored governing digest is null) is
    noted; it is allowed, so it is never a stop or a defect."""
    from .store import WorkflowError, read_state
    from .run_preflight import GOVERNING_NOTE
    try:  # round 1 (M6): an unreadable store adds no note (the report fails closed elsewhere); any other error surfaces
        run = read_state(root).get('data', {}).get('runs', {}).get(run_id) or {}
    except (WorkflowError, OSError, ValueError):
        return []
    if 'governing_digest' in run and run['governing_digest'] is None:
        return ['The run had ' + GOVERNING_NOTE + ': no governing documents applied to it.']
    return []


def digest_of(value) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, default=str).encode('utf-8')).hexdigest()[:16]


IDENTITY_FLAGS = ('--run-id', '--item', '--item-id', '--attempt-id', '--binding-id', '--phase', '--target-id', '--perspective',
                  '--package-hash', '--finding-id', '--proposal-id', '--limit')


def _same_action_succeeded(row: dict, later: list) -> bool:
    """The refused action ran again and succeeded: the same command words on the same run, item, attempt, binding, phase,
    target, perspective and package. Other values (a lowered limit, a new operation id) are how the agent cleared it."""
    argv = [str(a) for a in row.get('argv') or []]
    words = _words(argv)
    if not words:
        return False
    keep = {flag: argv[argv.index(flag) + 1] for flag in IDENTITY_FLAGS if flag in argv[:-1]}
    for other in later:
        theirs = [str(a) for a in other.get('argv') or []]
        if (other.get('argv') and _succeeded(other) and not _read_only(theirs) and _words(theirs) == words
                and all(flag in theirs[:-1] and theirs[theirs.index(flag) + 1] == value for flag, value in keep.items())):
            return True
    return False


def _delivered(sequence: list) -> list:
    """One row per delivered outcome: each distinct successful `delivery record`, else each successful `pr complete`."""
    records, seen = [], set()
    for row in sequence:
        if _succeeded(row) and _words(row.get('argv')) == ('delivery', 'record'):
            argv = [str(a) for a in row['argv']]
            key = argv[argv.index('--manifest-file') + 1] if '--manifest-file' in argv[:-1] else row.get('operation_id')
            if key not in seen:
                seen.add(key)
                records.append(row)
    return records or [row for row in sequence if _succeeded(row) and _words(row.get('argv')) == ('pr', 'complete')]


def _journal_delivery(root: Path, run_id: str):
    """Task 27h (M4-F3): the operation id of the run's journaled delivery (``delivery.recorded``, else a recorded run
    delivery), or None. Only a delivery the journal committed counts; nothing is inferred from other rows."""
    try:
        from .store import read_state
        state = read_state(root)
    except Exception:
        return None
    events = [e for e in (state.get('operations') or {}).values() if isinstance(e, dict)]
    for event in sorted(events, key=lambda e: e.get('sequence') if isinstance(e.get('sequence'), int) else 0):
        if event.get('kind') == 'delivery.recorded' and (event.get('payload') or {}).get('run_id') == run_id:
            return event.get('operation_id') or 'delivery.recorded'
    delivery = ((state.get('data') or {}).get('runs') or {}).get(run_id, {}).get('delivery')
    if isinstance(delivery, dict) and isinstance(delivery.get('manifest_hash'), str):
        return 'run-delivery:' + run_id
    return None


DELIVERY_NOTE = ('Delivery approvals are derived from each successful delivery record (else pr complete). Confirm in the '
                 'transcript that a person chose the delivery outcome before that call.')


def _subject(row: dict, entries: list, run_level: bool = False):
    """The identity a repeated refusal is collapsed on: the recorded subject, else the approval's subject hash. A run-level
    decision is about the run, so the item the refused command named is not part of it."""
    subject = row.get('subject')
    if isinstance(subject, dict) and run_level:
        subject = {k: v for k, v in subject.items() if k not in ('item', 'item_id')}
    if isinstance(subject, dict) and subject:
        return json.dumps(subject, sort_keys=True)
    for entry in entries:
        given = (entry.get('inputs') or {}).get('--input')
        if entry.get('kind') == 'human-decision' and isinstance(given, dict) and given.get('subject_hash'):
            return given['subject_hash']
    return None


def _refusal_subject(row: dict, decision: str):
    """What a human refusal is about, when it says: the finding, observation, limit or question it names."""
    subject = row.get('subject') if isinstance(row.get('subject'), dict) else {}
    for key in ('finding_id', 'finding-id', 'observation_hash', 'limit', 'proposal_id', 'proposal-id'):
        if isinstance(subject.get(key), str) and subject[key]:
            return subject[key]
    for key in ('finding_ids',):
        if isinstance(subject.get(key), list) and subject[key] and isinstance(subject[key][0], str):
            return subject[key][0]
    for entry in _entries(row):
        given = (entry.get('inputs') or {}).get('--input')
        if entry.get('kind') == 'human-decision' and entry.get('decision') == decision and isinstance(given, dict):
            for key in ('id', 'finding_id', 'repo_id'):
                if isinstance(given.get(key), str) and given[key]:
                    return given[key]
            if isinstance(given.get('subject'), dict) and given['subject']:
                # Task 27h (CX3-F3): a `run approve` names its subject; the journal record names it the same way.
                return given['subject'].get('limit') or digest_of(given['subject'])
    return None


def _resolving_record(decision: str, row: dict, records: list):
    """The earliest decision record of the refusal's kind, committed after it, with a compatible subject, else None.

    Subjects are compatible when equal; a refusal that names none takes any record of the same kind and the same item."""
    kind = WAIVER_GROUP.get(decision, decision)
    subject = _refusal_subject(row, decision)
    item = '(run)' if decision in RUN_LEVEL or not row.get('work_item') else row['work_item']
    when = row.get('ts')
    if not when:
        return None
    for found in records:  # journal order, so the first match is the earliest
        if found['kind'] != kind or not found.get('at') or not found['at'] > when:
            continue
        if (found['subject'] == subject) if subject is not None else (found['item'] == item):
            return found
    return None


def acceptance_report(root: Path, run_id: str, *, approval_limits: dict) -> dict:
    """Every stop of the run with its class and code, the human approvals per item, the defects and the verdict.

    A stop that names no run is listed under ``unattributed`` and fails the report unless it is a human approval, so a
    stop that cannot be placed never passes silently. ``passed`` means no defect, no human approval outside the AUT-10
    list and no item with more human approvals than ``approval_limits`` allows (its own entry, else ``'*'``; an item
    with neither is allowed none). Human approvals count per decision: refusals repeated before the decision is
    recorded are one approval, and run-level decisions count under ``(run)``."""
    root = Path(root)
    rows = _all_rows(root)
    if any(_path(row.get('argv'))[:2] in INPUT_FLAGS for row in rows):
        rows = _with_attach_scope(rows, _host_bindings(root))
    # The run's rows, plus a human decision recorded with no run (spec approve has no --run-id): a decision between steps.
    places = [position for position, row in enumerate(rows) if row.get('run_id') == run_id
              or (not row.get('run_id') and not _is_stop(row) and (_is_human_decision(row) or _is_spec_approval(row)))]
    sequence = [rows[position] for position in places]
    stops, per_item, defects, outside, deviations, advisories, unattributed = [], {}, [], [], [], [], []
    records = journal_records(root, run_id)
    stamps = {}
    for row in rows:  # events carry no clock: a record is as old as the successful command that committed it
        if _succeeded(row) and row.get('ts'):
            for op in [row.get('operation_id'), *(row.get('journal_operation_ids') or [])]:  # the id on the line, and those it committed
                if isinstance(op, str) and op:
                    stamps.setdefault(op, row['ts'])
    for found in records:
        found['at'] = stamps.get(found['op'])

    def record(row, classified, before, attributed):
        if (classified['class'] == 'human-approval' and not classified.get('outside_spec_list') and not classified.get('deviation')):
            # AI1: a human refusal is resolved only by a later decision record of its own kind and subject. Nothing else
            # resolves it; the approval counted is that record, never the refusal.
            resolved = _resolving_record(classified.get('decision'), row, records)
            if resolved is not None:
                classified = {**classified, 'resolved_by': resolved['op'], 'counted': False}
            elif _same_action_succeeded(row, rows[before + 1:]):  # the agent did it another way, with no decision
                classified = {'class': 'agent-recovered', 'reason_code': classified.get('reason_code')}
            else:
                classified = {'class': 'defect', 'defect_kind': 'late-prerequisite', 'reason_code': classified.get('reason_code'),
                              'unresolved_approval': classified.get('decision')}
        entry = {**classified, 'operation_id': row.get('operation_id'), 'source': row.get('source'),
                 'work_item': row.get('work_item'), 'ts': row.get('ts')}
        if classified['class'] == 'human-approval':
            if classified.get('outside_spec_list'):
                outside.append(entry)
            if classified.get('deviation'):
                deviations.append(entry)
        elif classified['class'] == 'defect':
            defects.append(entry)
        if not attributed and classified['class'] != 'human-approval' and classified['class'] != 'defect':
            # A stop that cannot be placed in a run fails the report even when it looks recovered.
            defects.append({**entry, 'class': 'defect', 'defect_kind': 'opaque-error', 'unattributed': True})
        (stops if attributed else unattributed).append(entry)

    foreign = {}  # task 27h: the decision record each human refusal is resolved by, so no other chain breaks at it
    for index, row in enumerate(sequence):
        if _is_stop(row) and row.get('kind') != 'advisory':
            first = classify_stop(row, sequence[index + 1:], sequence[:index])
            if first['class'] == 'human-approval' and not first.get('outside_spec_list') and not first.get('deviation'):
                found = _resolving_record(first.get('decision'), row, records)
                if found is not None:
                    foreign.setdefault(found['op'], _stop_key(row))
    token = FOREIGN_DECISIONS.set(foreign)
    try:
        for index, row in enumerate(sequence):
            if row.get('kind') == 'advisory':
                advisories.append({key: row.get(key) for key in ('reason_code', 'ts', 'source')})
            elif _is_stop(row):
                record(row, classify_stop(row, sequence[index + 1:], sequence[:index]), places[index], True)
    finally:
        FOREIGN_DECISIONS.reset(token)
    start = _sole_run_start(root, rows, run_id)
    own_start = next((position for position, row in enumerate(rows) if _is_start(row) and row.get('run_id') == run_id), None)
    for position, row in enumerate(rows):
        if _is_stop(row) and row.get('kind') != 'advisory' and not row.get('run_id'):
            # F4(b): in a root that holds only this run, a stop before its start belongs to it and is classified normally.
            before_start = start is not None and position < start
            classified = classify_stop(row, rows[position + 1:], rows[:position])
            # Task 27i-2 (CX4-F2, ruling IB6): after this run's start, a run-less refusal (argparse refused before the
            # input naming the run was read) whose printed fix the agent reran under the same operation id, succeeding
            # for this run, is this run's agent-recovered stop (AL1), listed once.
            rerun = (own_start is not None and position > own_start and classified.get('class') == 'agent-recovered'
                     and _rerun_for_run(row, classified, rows[position + 1:], run_id))
            record(row, classified, position, before_start or rerun)
    for row in _delivered(sequence):
        entry = {'class': 'human-approval', 'decision': 'delivery-approval', 'reason_code': 'DELIVERY_CONFIRMATION',
                 'evidence': 'derived-from-delivery-record', 'operation_id': row.get('operation_id'), 'source': 'cli',
                 'work_item': None, 'ts': row.get('ts')}
        stops.append(entry)
        per_item['(run)'] = per_item.get('(run)', 0) + 1
    for found in records:  # every validly authorized decision counts once, under its own item
        entry = {'class': 'human-approval', 'decision': found['kind'], 'evidence': 'derived-from-record', 'subject': found['subject'],
                 'reason_code': None, 'operation_id': found['op'], 'source': 'journal', 'work_item': found['item'], 'ts': found['at']}
        if found['kind'] in OUTSIDE_SPEC_LIST:  # task 27i (IA2): disclosed, and never a pass
            entry.update(outside_spec_list=True, **({'disclosure': found['disclosure']} if found.get('disclosure') else {}))
            outside.append(entry)
        stops.append(entry)
        per_item[found['item']] = per_item.get(found['item'], 0) + 1
    delivered = _delivered(sequence)
    if not delivered:  # task 27h (M4-F3): the journal's delivery record when its offload row was lost
        journal = _journal_delivery(root, run_id)
        if journal is not None:
            stops.append({'class': 'human-approval', 'decision': 'delivery-approval', 'reason_code': 'DELIVERY_CONFIRMATION',
                          'evidence': 'derived-from-journal', 'operation_id': journal, 'source': 'journal',
                          'work_item': None, 'ts': stamps.get(journal),
                          'note': 'The run journal records the delivery, but its offload row is missing (stdout closed '
                                  'before the row was written, for example); the delivery approval is derived from the '
                                  'journal.'})
            per_item['(run)'] = per_item.get('(run)', 0) + 1
            delivered = [journal]
    if not delivered:  # AP7: an AUT-10 pass means the run reached delivery; an undelivered run fails
        defects.append({'class': 'defect', 'defect_kind': 'run-undelivered', 'reason_code': 'RUN_UNDELIVERED', 'run_id': run_id})
    if delivered:  # a question nobody answered cannot be part of a delivered run
        for question in _pending_questions(root, run_id):
            defects.append({'class': 'defect', 'defect_kind': 'late-prerequisite', 'reason_code': 'BUSINESS_CLARIFICATION_REQUIRED',
                            'unresolved_approval': 'reviewer-question-answer', 'question_id': question})
    more_defects, more_deviations = _restarts(root, rows, run_id)
    defects += more_defects
    deviations += more_deviations
    limits = approval_limits if isinstance(approval_limits, dict) else {}
    excess = {item: count for item, count in per_item.items() if count > limits.get(item, limits.get('*', 0))}
    return {'run_id': run_id, 'stops': stops, 'unattributed': unattributed, 'human_approvals_per_item': per_item,
            'defects': defects, 'notes': [DELIVERY_NOTE, *_governing_notes(root, run_id)], 'outside_spec_list': outside, 'deviations': deviations, 'advisories': advisories,
            'host_prompts_ignored': host_prompts_ignored(root, run_id),
            'approvals_over_limit': excess, 'passed': not defects and not outside and not excess}
