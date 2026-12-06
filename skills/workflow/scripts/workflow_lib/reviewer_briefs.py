"""AUT-8 (task 27i-3, CX4-F1): the fixed reviewer brief for each role and perspective.

DevFlow builds the Task section of every workflow and acceptance reviewer turn from ``definitions/reviewer-briefs.json``
only. The file ships in ``definitions/``, so the release fingerprint every binding checks (``check_release``) covers it,
as it covers the other definitions. A host ``prompt`` is never added: when one is supplied, only its sha256 is recorded
(``host_prompt_ignored``)."""
import hashlib
import json
import re
from copy import deepcopy
from functools import lru_cache

from .releases import PACKAGE_ROOT

PATH = PACKAGE_ROOT / 'definitions/reviewer-briefs.json'
REVIEW_STAGES = frozenset({'review', 'acceptance'})


@lru_cache(maxsize=1)
def _definition():
    return json.loads(PATH.read_text(encoding='utf-8'))


def _sha(text):
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


def fixed_brief(role, perspective):
    """``{'id', 'sha256', 'text'}`` of the brief for ``role`` (item, branch, pr or acceptance) and ``perspective``
    (None for acceptance or a perspective-less review)."""
    document = _definition()
    key = str(role) + ('/' + str(perspective) if perspective else '')
    text = document['briefs'][key]
    return {'id': document['id'] + '#' + key, 'sha256': _sha(text), 'text': text}


def reviewer_route(binding, stage):
    """Whether an invocation is a reviewer turn whose Task section DevFlow owns."""
    return isinstance(binding, dict) and binding.get('role') != 'implementer' and stage in REVIEW_STAGES


def binding_brief(binding):
    return fixed_brief(str(binding.get('role', '')).removesuffix('-reviewer'), binding.get('perspective'))


def host_prompt_disclosure(request):
    """``{'sha256': ...}`` of a host-supplied prompt (an empty string included), else None. The text is never kept."""
    if not isinstance(request, dict) or 'prompt' not in request:
        return None
    value = request['prompt']
    text = value if isinstance(value, str) else json.dumps(value, sort_keys=True, ensure_ascii=False)
    return {'sha256': _sha(text)}


def receipt_fields(brief, ignored):
    """The fields a reviewer receipt records: the brief's id and hash, and the host-prompt disclosure when present."""
    return {'reviewer_brief': {'id': brief['id'], 'sha256': brief['sha256']},
            **({'host_prompt_ignored': dict(ignored)} if ignored else {})}


def _unavailable(message, correction_of, reason, **details):
    from .store import WorkflowError
    return WorkflowError('REVIEW_CORRECTION_UNAVAILABLE', message,
                         {'correction_of': correction_of, 'reason': reason, **details})


def correction_note(root, run, binding, correction_of):
    """Task 27i-3 item 5: ``{'note', 'record'}`` for a redispatch whose ``correction_of`` names the invocation of a report
    `review record` refused on a mechanical field. DevFlow reloads that receipt's own output and revalidates it exactly as
    `review record` does (``record_review``, which records nothing), so the field, rule and expected value are DevFlow's,
    never relayed by the host. Anything else refuses ``REVIEW_CORRECTION_UNAVAILABLE`` (a pure input check)."""
    import json
    from .store import WorkflowError
    receipt = (run.get('model_receipts') or {}).get(correction_of) if isinstance(correction_of, str) else None
    scope = receipt.get('scope') if isinstance(receipt, dict) and isinstance(receipt.get('scope'), dict) else None
    if scope is None:
        raise _unavailable('correction_of names no reviewer receipt of this run.', correction_of, 'UNKNOWN_INVOCATION')
    if any(scope.get(key) != binding.get(key) for key in ('role', 'perspective', 'package_hash', 'item_id')):
        raise _unavailable('correction_of names a report of another role, perspective, item or package; name the refused '
                           'report of this perspective on this package.', correction_of, 'OTHER_SCOPE')
    from .review_report_text import receipt_report
    try:
        report = receipt_report(root, run, correction_of)
    except WorkflowError as exc:
        raise _unavailable('The receipt correction_of names holds no report to correct.', correction_of,
                           'NO_REPORT', cause=exc.code) from exc
    from .reviews import record_review
    role = str(binding.get('role', '')).removesuffix('-reviewer')
    reviewer = {'role': role, 'actor_id': scope.get('actor_id'), 'invocation_ref': receipt.get('invocation_ref'),
                'tool_available': True, 'model_invocation_id': correction_of,
                **({'perspective': binding['perspective']} if binding.get('perspective') else {})}
    try:
        if role == 'pr':  # task 27j round 1 (I2): a PR report revalidates through the PR record path, fresh
            from .pr_reviews import record_pr_review
            record_pr_review(run, binding.get('package_hash'), reviewer,
                             {**report, **({'perspective': binding['perspective']} if binding.get('perspective') else {})},
                             control_root=root, fresh=True)
        else:
            record_review(run, binding.get('package_hash'), reviewer, report, control_root=root)
    except WorkflowError as exc:
        details = exc.details if isinstance(exc.details, dict) else {}
        field = details.get('field')
        if isinstance(field, list):
            field = ', '.join(str(f) for f in field)
        if not (isinstance(field, str) and field and 'expected' in details):
            raise _unavailable('The earlier report was refused (' + exc.code + '), but not on a mechanical field with an '
                               'expected value DevFlow can state.', correction_of, 'NOT_MECHANICAL', cause=exc.code) from exc
        expected = json.dumps(details['expected'], sort_keys=True, ensure_ascii=False, separators=(',', ':'))
        rule = details.get('rule') if isinstance(details.get('rule'), str) else exc.message
        note = correction_text(correction_of, exc.code, field, rule, details['expected'])
        return {'note': note, 'record': {'of': correction_of, 'reason_code': exc.code, 'field': field,
                                         'expected_sha256': hashlib.sha256(expected.encode('utf-8')).hexdigest()}}
    except (ValueError, TypeError, KeyError, OSError) as exc:
        raise _unavailable('The earlier report could not be revalidated: ' + str(exc)[:300], correction_of,
                           'NOT_MECHANICAL') from exc
    raise _unavailable('The earlier report records as it is: record it with --report-from-receipt instead of correcting it.',
                       correction_of, 'REPORT_RECORDS')


def correction_text(correction_of, code, field, rule, expected):
    """The correction note DevFlow appends to the fixed brief. A descriptive expected value (review M4c) reads as an
    expectation; an exact value is quoted as JSON."""
    shown = expected if isinstance(expected, str) and ' ' in expected.strip() else json.dumps(
        expected, sort_keys=True, ensure_ascii=False, separators=(',', ':'))
    return ('\nDevFlow correction note (DevFlow\'s own record, not host text): your earlier report from this perspective '
            'on this package (invocation ' + str(correction_of) + ') was refused at review record (' + str(code) + ') on '
            'the field ' + str(field) + ': ' + str(rule) + '. DevFlow expects: ' + shown + '. Review the package '
            'independently as before; this note corrects only that field.')


# Task 27i-3 (review I1, N1): the task facts a host may attach to a reviewer invocation. Only reference-shaped values
# survive; free text is replaced, never rendered into the reviewer's turn and never stored.
REVIEWER_REQUIRED_OUTPUT = "The review report that DevFlow's fixed brief and the package's report_contract define."
# The reference kinds DevFlow issues or documents: package/journal/spec/verification evidence and authority refs
# (adversarial_reviews, host_completion, implementation_contracts), item/finding/gate/contract/question ids (contracts,
# findings, gates and clarifications), review and proof records, and the plan/requirement refs of task facts
# (docs/examples/delegation-request.json uses requirements:R1).
REFERENCE_KINDS = frozenset({'package', 'journal', 'spec', 'verification', 'proof', 'item', 'finding', 'gate', 'contract',
                             'question', 'review', 'plan', 'requirement', 'requirements'})
_KIND_REF = re.compile(r'^([a-z]+):([A-Za-z0-9][A-Za-z0-9_.#-]{0,95})$')
_SEGMENT = re.compile(r'^[A-Za-z0-9_@+][A-Za-z0-9_.@+-]{0,63}$')
_LINES = re.compile(r'^(.*?)(?::[0-9]{1,7}(?:-[0-9]{1,7})?)?$')


def _reference(value):
    """A repository-relative path of filename-like segments, with an optional ``:line`` or ``:line-line``
    (``src/a.py``, ``code.py:3``), or ``<kind>:<id>`` with a kind DevFlow issues (``plan:W1``, ``spec:<hash>#R1``)."""
    if not isinstance(value, str) or len(value.encode('utf-8')) > 256:
        return False
    match = _KIND_REF.match(value)
    if match:
        return match.group(1) in REFERENCE_KINDS
    path = _LINES.match(value).group(1)
    segments = path.split('/')
    return bool(path) and len(segments) <= 16 and all(_SEGMENT.match(part) and part not in ('.', '..') for part in segments)


def reviewer_task_facts(facts):
    """``(facts, disclosure)``: ``facts`` with the host's free text replaced (``required_output`` by DevFlow's fixed
    text; ``evidence_refs`` and ``scope`` keep only references; a ``task_id`` that is not reference-shaped becomes a hash
    of itself), and
    ``{'sha256': <of the facts as supplied>, 'fields': [...]}`` when anything was replaced, else None."""
    if not isinstance(facts, dict):
        return facts, None
    from .document_units import canonical
    supplied = hashlib.sha256(canonical(facts)).hexdigest()
    clean, fields = deepcopy(facts), []
    if clean.get('required_output') != REVIEWER_REQUIRED_OUTPUT:
        clean['required_output'] = REVIEWER_REQUIRED_OUTPUT
        fields.append('required_output')
    for key in ('evidence_refs', 'scope'):
        values = clean.get(key) if isinstance(clean.get(key), list) else []
        kept = [value for value in values if _reference(value)]
        if kept != values:
            clean[key] = kept
            fields.append(key)
    if isinstance(clean.get('task_id'), str) and not _reference(clean['task_id']):
        # Review N2: the replacement hashes only the original id, so a retry keeps its routing lineage.
        clean['task_id'] = 'host-task-' + hashlib.sha256(clean['task_id'].encode('utf-8')).hexdigest()[:16]
        fields.append('task_id')
    return clean, ({'sha256': supplied, 'fields': sorted(fields)} if fields else None)
