"""Live phase-evidence permission checks; never called by historical reducers.

The caller supplies the actual workflow root or session artifact directory.
A package/report-carried path cannot select the authority. Genuine legacy
receipts with none of these fields retain their existing checks.
"""
from pathlib import Path
from .store import WorkflowError

FIELDS = ('agent_messages_ref', 'agent_messages_hash', 'report_selection')
FINDING_ACTIONS = {'close-finding', 'close-canonical', 'consolidate-findings',
                   'split-findings', 'finding-disposition'}
# These events consume completed reviews. Pure reducers never call this module.
GATE_EVENTS = {'acceptance.recorded', 'delivery.recorded', 'run.result.recorded',
               'domain.pr.open-start', 'domain.pr.open-finish', 'domain.pr.refresh'}
PR_EVENTS = {'domain.pr.review-published', 'domain.pr.delivered',
             'domain.pr.human-decision', 'domain.pr.rework'}


def resolve_review_receipt(subject, review):
    """Resolve only journal-held linkage; explicit identifiers never fall back."""
    receipts = subject.get('model_receipts', {})
    identifier, reference = review.get('model_invocation_id'), review.get('invocation_ref')
    if identifier:
        receipt = receipts.get(identifier)
        if receipt is not None and reference and receipt.get('invocation_ref') != reference:
            # Task 27i-2 (ruling IB6): the code and the check are unchanged; the refusal names the mismatch, so its
            # recovery is the same record with the receipt's reference (codex4 passed the invocation id as the ref).
            expected = receipt.get('invocation_ref')
            details = {'reason': 'invocation-ref-mismatch', 'model_invocation_id': identifier,
                       'given_invocation_ref': reference, 'blocker_ids': ['input:--invocation-ref']}
            if isinstance(expected, str) and expected:
                details['expected_invocation_ref'] = expected
            raise WorkflowError('NATIVE_MESSAGE_EVIDENCE_INVALID', '--invocation-ref ' + str(reference) + ' is not the '
                                'reference of receipt ' + str(identifier) + (' (' + expected + ')' if 'expected_invocation_ref'
                                in details else '') + '; pass the dispatch result\'s invocation_ref.', details)
        if receipt is None:
            raise WorkflowError('NATIVE_MESSAGE_EVIDENCE_INVALID', 'Journal-held receipt ID/reference is missing or conflicting.')
        return receipt
    matches = [row for row in receipts.values() if reference and row.get('invocation_ref') == reference]
    if len(matches) > 1:
        raise WorkflowError('NATIVE_MESSAGE_EVIDENCE_INVALID', 'Ambiguous journal-held review receipt.')
    return matches[0] if matches else {}


def has_phase_evidence(subject, review):
    # Invalid linkage also requires the live route, where it fails closed.
    try:
        return any(field in resolve_review_receipt(subject, review) for field in FIELDS)
    except WorkflowError:
        return True


def _review(control_root, subject, review):
    receipt = resolve_review_receipt(subject, review)
    if not any(field in receipt for field in FIELDS):
        return None
    if control_root is None:
        raise WorkflowError('NATIVE_MESSAGE_EVIDENCE_INVALID',
                            'Live phase-evidence verification requires the actual control root.')
    from .native_runtime import inspect_agent_messages
    return inspect_agent_messages(Path(control_root), receipt)


def verify_reuse_evidence(control_root, subject, review_id):
    rows = [row for entries in subject.get('reviews', {}).values() for row in entries
            if row.get('review_id') == review_id]
    # Existing pure reuse validation rejects unknown/ambiguous report identities.
    if len(rows) == 1:
        verify_review_evidence(control_root, subject, rows[0])


def verify_current_evidence(control_root, subject, roles=None):
    """Select logically current latest rows BEFORE inspecting their live bytes."""
    from .gates import _review_snapshot_current
    effective = {}
    for role, rows in subject.get('reviews', {}).items():
        if roles is not None and role not in roles:
            continue
        for row in rows:
            if subject.get('review_contract_hash'):
                from .stored_records import require_package
                from .session_evidence import package_current
                current = row.get('fresh') is not False and package_current(subject,
                    require_package(subject.get('review_packages', {}).get(row.get('package_hash'))))
            else:
                current = _review_snapshot_current(subject, row, False)
            if current:
                effective[(role, row.get('item_id'), row.get('perspective'))] = row
    for row in effective.values():
        verify_review_evidence(control_root, subject, row)


def verify_finding_evidence(control_root, subject, action, record):
    """Select only IDs in the actual transition, also safe after it was applied.

    Reducers retain responsibility for closure/disposition schema and authority;
    this guard must not reapply a closure while checking an operation response.
    """
    if action not in FINDING_ACTIONS:
        return
    members = record.get('member_closures', []) if action == 'close-canonical' else [record]
    if not isinstance(members, list):
        return  # Existing pure validators reject malformed requests.
    for member in members:
        if not isinstance(member, dict):
            continue
        identifiers = member.get('review_ids') or [member.get('review_id')]
        if isinstance(identifiers, list):
            for identifier in identifiers:
                verify_reuse_evidence(control_root, subject, identifier)


def verify_action_evidence(control_root, subject, action, record):
    """Shared fresh workflow/session live boundary; cached facts do not call it."""
    if not isinstance(record, dict):
        return  # The existing mutation validators reject malformed records.
    if action == 'session-review':
        verify_review_evidence(control_root, subject, record.get('review', {}))
    elif action == 'record-review-reuse':
        verify_reuse_evidence(control_root, subject, record.get('review_id'))
    elif action == 'session-complete':
        verify_current_evidence(control_root, subject, {'session'})
    else:
        verify_finding_evidence(control_root, subject, action, record)



def event_request(event):
    """Use the reducer envelope, never an extra core request as authority."""
    if (not isinstance(event, dict) or not isinstance(event.get('kind'), str)
            or not event['kind'].strip() or not isinstance(event.get('payload'), dict)):
        raise WorkflowError('INVALID_EVENT', 'Event kind and object payload are required.')
    payload = event['payload']
    if event['kind'].startswith('domain.'):
        if set(payload) != {'request'}:
            raise WorkflowError('INVALID_EVENT', 'domain event requires a request')
        if not isinstance(payload['request'], dict):
            raise WorkflowError('INVALID_EVENT', 'request must be an object')
        return payload['request']
    nested = payload.get('request')
    if (isinstance(nested, dict) and 'run_id' in nested
            and nested['run_id'] != payload.get('run_id')):
        raise WorkflowError('INVALID_EVENT', 'Ambiguous core event run identity.')
    return payload


def _event(control_root, data, event):
    """Guard fresh workflow appends, never historical reduction or cached facts."""
    kind = event.get('kind', '')
    payload = event.get('payload', {})
    request = event_request(event)
    if not isinstance(request, dict):
        return  # Existing event-schema validation rejects malformed requests.
    subject = data.get('runs', {}).get(request.get('run_id'), {})
    if kind == 'review.recorded':
        verify_review_evidence(control_root, subject, request.get('review', {}))
    elif kind.startswith('domain.enforcement.'):
        verify_action_evidence(control_root, subject, kind.removeprefix('domain.enforcement.'), request.get('record', {}))
    elif kind in GATE_EVENTS:
        # A fresh gate consumes logically current workflow seats, not unrelated
        # stale/superseded reviews. Selection precedes live inspection, so invalid
        # latest evidence cannot make an older pass effective.
        if kind != 'run.result.recorded':
            verify_current_evidence(control_root, subject, {'item', 'branch', 'acceptance'})
        # Result recording ordinarily depends on its attempt/proof, not reviews.
        # If an event explicitly cites a review, that dependency is still checked.
        if request.get('review_id'):
            verify_reuse_evidence(control_root, subject, request['review_id'])
    elif kind in PR_EVENTS:
        receipt = request.get('receipt', request.get('delivery', request.get('decision', request)))
        if kind == 'domain.pr.rework' and not request.get('review_id'):
            return  # External-update synchronization consumes no review verdict.
        if isinstance(receipt, dict):
            verify_reuse_evidence(control_root, subject, receipt.get('review_id'))
        verify_current_evidence(control_root, subject, {'pr'})


def session_artifacts(path):
    path = Path(path)
    return path.with_name(path.name + '.artifacts')


def guard_live_evidence(control_root, *, subject=None, review=None, data=None,
                        event=None):
    """One live-use entry: journal scope first, then confined receipt inspection.

    Event selectors come from the fresh locked append input. Cached operations
    use separate pure integrity checks and never select live evidence.
    Historical reducers never call this entry. This guard grants no permission.
    """
    if event is not None:
        kind = event.get('kind', '')
        dependent = (kind in GATE_EVENTS | PR_EVENTS | {'review.recorded'}
                     or kind.startswith('domain.enforcement.') and
                     kind.removeprefix('domain.enforcement.') in
                     FINDING_ACTIONS | {'session-review', 'session-complete', 'record-review-reuse'})
        if not dependent:
            return
        payload = event.get('payload', {})
        request = event_request(event)
        run_id = request.get('run_id')
        if data is None:
            from .storage_access import read_current
            data = read_current(control_root, run_id=run_id)['data']
        if run_id not in data.get('runs', {}):
            raise WorkflowError('NATIVE_MESSAGE_EVIDENCE_INVALID', 'Stored review subject is unavailable.')
        return _event(control_root, data, event)
    if review is not None:
        return _review(control_root, subject, review)
    return verify_current_evidence(control_root, subject)


def verify_review_evidence(control_root, subject, review):
    return guard_live_evidence(control_root, subject=subject, review=review)


def verify_event_evidence(control_root, data, event):
    return guard_live_evidence(control_root, data=data, event=event)
