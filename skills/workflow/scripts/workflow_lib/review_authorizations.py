"""Explicit workflow-only reviewer consent; never suitability validation."""
from copy import deepcopy

from .document_units import digest
from .review_policy import PERSPECTIVES, bounded, require_review_policy
from .store import WorkflowError

ROLES = {'item', 'branch', 'acceptance', 'pr'}
BASIS = 'human-authorized-observed/v1'
# Claude cannot report effective effort: the model is observed, the effort only declared at launch.
DECLARED_BASIS = 'human-authorized-declared/v1'
DECLARED_HOSTS = {'claude'}
DISCLOSURE = {'effort_declared': True, 'mapping_validated': False}


def need(condition, message):
    if not condition:
        raise WorkflowError('REVIEW_AUTHORIZATION_BLOCKED', message)


def _subject(subject):
    need(isinstance(subject, dict) and subject.get('id') and not subject.get('review_contract_hash')
         and isinstance(subject.get('plan'), dict) and subject['plan'].get('spec_hash') and subject.get('status') == 'active',
         'An active workflow run with approved specification is required.')
    require_review_policy(subject)


def _human(subject, record):
    """The shared user-authority check, plus every actor that has already reviewed this run."""
    from .finding_closure import validate_user_authority
    actor = record.get('actor_id')
    forbidden = {r.get('actor_id') for rows in subject.get('reviews', {}).values() for r in rows}
    message = 'Actual human approval with user-message provenance is required; agents cannot authorize themselves.'
    need(isinstance(actor, str) and actor.strip() and actor not in forbidden, message)
    try:
        validate_user_authority(subject, record)
    except WorkflowError as exc:
        raise WorkflowError('REVIEW_AUTHORIZATION_BLOCKED', message + ' ' + str(exc)) from exc


def declared_effort(selection):
    """True where the host adapter cannot observe effective effort for this selection."""
    return isinstance(selection, dict) and selection.get('host') in DECLARED_HOSTS


def expected_basis(record):
    return DECLARED_BASIS if declared_effort(record['proposal']['selection']) else BASIS


# Added to a proposal only when a shipped mapping filled it; the human approving sees both.
SHIPPED_FIELDS = ('reviewer_independence', 'rationale')
# Task 27d W4-F2: a named-model proposal that records independence. Version 1 proposals (named without the fields,
# shipped with them) keep replaying under their original rules.
NAMED_SCHEMA = 2
INDEPENDENCE = ('different-model', 'same-model', 'cross-harness')


def propose_authorization(subject: dict, selection: dict, *, reviewer: dict | None = None,
                          independence: dict | None = None, implementer_model_unknown: bool = False) -> dict:
    """``reviewer``: the shipped mapping's selection. ``independence``: a human-named model's comparison with the
    implementer (task 27d W4-F2), which makes a schema_version 2 proposal carrying the same two fields."""
    _subject(subject)
    shipped = isinstance(selection, dict) and selection.get('mapping') == 'shipped'
    need(independence is None or not shipped and isinstance(independence, dict)
         and independence.get('independence') in INDEPENDENCE
         and isinstance(independence.get('rationale'), str) and independence['rationale'],
         'A named model proposal needs its reviewer independence and rationale.')
    if shipped:
        from .reviewer_selection import expand_shipped
        need(isinstance(reviewer, dict) and reviewer.get('independence') in INDEPENDENCE
             and isinstance(reviewer.get('rationale'), str) and reviewer['rationale'],
             'A shipped mapping needs the selected reviewer with its independence and rationale.')
        selection = expand_shipped(selection, reviewer)
    bounded(selection,run=subject)
    need(isinstance(selection, dict) and set(selection) ==
         {'host', 'provider', 'model', 'profile', 'effort', 'roles', 'perspectives'},
         'Declare the exact host/provider/model, deep profile/high effort and review scopes only.')
    roles, perspectives = selection['roles'], selection['perspectives']
    need(isinstance(selection['host'], str) and selection['host'] in {'codex', 'claude'}
         and selection['provider'] == {'codex': 'openai', 'claude': 'anthropic'}.get(selection['host'])
         and isinstance(selection['model'], str) and selection['model'].strip()
         and selection['profile'] == 'deep-reasoning' and selection['effort'] == 'high',
         'One exact provider/model at deep-reasoning/high is required.')
    need(isinstance(roles, list) and roles and all(isinstance(r, str) and r in ROLES for r in roles)
         and len(set(roles)) == len(roles) and isinstance(perspectives, list)
         and all(isinstance(p, str) and p in PERSPECTIVES for p in perspectives)
         and len(set(perspectives)) == len(perspectives)
         and (set(roles) == {'acceptance'} or perspectives), 'Explicit supported review roles and perspectives required.')
    body = {'schema_version': 1, 'run_id': subject['id'], 'spec_hash': subject['plan']['spec_hash'],
            'sequence': len(subject.get('review_model_authorizations', {})) + 1,
            'review_policy_hash': digest(subject['review_policy']), 'selection': deepcopy(selection),
            # Task 27h (ruling HB1): effect limits are approved on their own, so recording them never changes the hash
            # the person approves. A proposal recorded with the earlier digest still verifies (a self-digest).
            'suitability': 'unvalidated', 'restrictions_hash': digest({
                'model_overrides': subject.get('model_overrides', [])})}
    if declared_effort(selection):
        # Disclosed to the approving human: effort is declared, never observed; no released mapping exists.
        body.update(DISCLOSURE)
    if shipped:
        body.update(reviewer_independence=reviewer['independence'], rationale=reviewer['rationale'])
    if independence is not None:
        body.update(schema_version=NAMED_SCHEMA, reviewer_independence=independence['independence'],
                    rationale=independence['rationale'])
    if implementer_model_unknown:
        # Task 27h round 1 (HB5, HC1): the host's explicit statement that it cannot know its implementer model, so
        # authorize-model can re-derive the rationale that states it.
        body['implementer_model_unknown'] = True
    return {**body, 'proposal_hash': digest(body)}


def _proposal_current(subject, proposal):
    _subject(subject)
    keys = {'schema_version', 'run_id', 'spec_hash', 'review_policy_hash', 'selection', 'suitability',
            'restrictions_hash', 'proposal_hash', 'sequence'}
    declared = isinstance(proposal, dict) and declared_effort(proposal.get('selection'))
    # 0.3.20 recorded Claude proposals without the disclosure; they still replay but never admit.
    shipped = isinstance(proposal, dict) and any(k in proposal for k in SHIPPED_FIELDS)
    extra = set(SHIPPED_FIELDS) if shipped else set()
    if isinstance(proposal, dict) and 'implementer_model_unknown' in proposal:  # task 27h round 1: only ever true
        need(shipped and proposal['implementer_model_unknown'] is True,
             'implementer_model_unknown is true on a proposal that records its rationale, or absent.')
        extra.add('implementer_model_unknown')
    version = proposal.get('schema_version') if isinstance(proposal, dict) else None
    # Version 2 is a named proposal that must carry both fields; version 1 keeps its original shapes.
    need(type(version) is int and (version == 1 or version == NAMED_SCHEMA and shipped),
         'Known exact authorization proposal schema required; declared effort must be disclosed.')
    need(isinstance(proposal, dict) and (set(proposal) == keys | extra or declared and set(proposal) == keys | extra | set(DISCLOSURE)
         and all(proposal[k] is v for k, v in DISCLOSURE.items())),
         'Known exact authorization proposal schema required; declared effort must be disclosed.')
    need(proposal['schema_version'] in (1, NAMED_SCHEMA) and type(proposal['schema_version']) is int
         and type(proposal['sequence']) is int and proposal['sequence'] > 0
         and proposal['suitability'] == 'unvalidated' and proposal['run_id'] == subject['id']
         and proposal['spec_hash'] == subject['plan']['spec_hash']
         and proposal['review_policy_hash'] == digest(subject['review_policy'])
         and proposal['proposal_hash'] == digest({k: v for k, v in proposal.items() if k != 'proposal_hash'}),
         'Authorization hash, run, specification or review policy changed.')
    need(not shipped or (proposal['reviewer_independence'] in INDEPENDENCE and isinstance(proposal['rationale'], str)
                         and proposal['rationale']), 'Shipped-mapping independence and rationale must be recorded.')
    # Revalidate the selection without expiring consent on ordinary restriction/source changes.
    propose_authorization(subject, proposal['selection'])


def record_authorization(subject: dict, record: dict) -> dict:
    bounded(record,run=subject)
    need(isinstance(record, dict) and set(record) == {'proposal', 'confirmed_hash', 'actor_id', 'provenance'},
         'Exact proposal and actual human confirmation required.')
    _proposal_current(subject, record['proposal'])
    _human(subject, record)
    key = record['proposal']['proposal_hash']
    need(record['confirmed_hash'] == key, 'Human confirmation must bind the exact proposal hash.')
    need(key not in subject.get('review_model_revocations', {}), 'Revoked consent cannot be restored by retry.')
    prior = subject.get('review_model_authorizations', {}).get(key)
    need(prior is None or prior == record, 'Authorization identity is immutable.')
    need(prior is not None or record['proposal']['sequence'] == len(subject.get('review_model_authorizations', {})) + 1,
         'Authorization proposal is stale; prepare a new exact proposal.')
    updated = deepcopy(subject)
    updated.setdefault('review_model_authorizations', {})[key] = deepcopy(record)
    return updated


def revoke_authorization(subject: dict, record: dict) -> dict:
    _subject(subject)
    bounded(record,run=subject)
    need(isinstance(record, dict) and set(record) == {'authorization_hash', 'actor_id', 'reason', 'provenance'},
         'Name one exact authorization and the human revocation reason.')
    _human(subject, record)
    key = record['authorization_hash']
    need(isinstance(key, str) and key in subject.get('review_model_authorizations', {})
         and isinstance(record['reason'], str) and record['reason'].strip(), 'Known authorization and reason required.')
    prior = subject.get('review_model_revocations', {}).get(key)
    need(prior is None or prior == record, 'Revocation identity is immutable.')
    updated = deepcopy(subject)
    updated.setdefault('review_model_revocations', {})[key] = deepcopy(record)
    return updated


def current_authorization(subject: dict, authorization_hash: str, scope: dict) -> dict:
    need(isinstance(authorization_hash, str) and authorization_hash
         and isinstance(scope, dict), 'Explicit authorization and review scope required.')
    record = subject.get('review_model_authorizations', {}).get(authorization_hash)
    need(isinstance(record, dict) and authorization_hash not in subject.get('review_model_revocations', {}),
         'Authorization is missing or revoked.')
    _proposal_current(subject, record.get('proposal'))
    _human(subject, record)
    need(record.get('confirmed_hash') == authorization_hash == record['proposal']['proposal_hash'],
         'Recorded consent does not bind this authorization.')
    need(not declared_effort(record['proposal']['selection']) or all(k in record['proposal'] for k in DISCLOSURE),
         'This consent predates the declared-effort disclosure; prepare a new proposal and obtain fresh approval.')
    selected = record['proposal']['selection']
    need(scope.get('role') in selected['roles']
         and (scope['role'] == 'acceptance' or scope.get('perspective') in selected['perspectives']),
         'Authorization does not cover this role or perspective.')
    for key in ('host', 'provider', 'model', 'profile', 'effort'):
        need(key not in scope or scope[key] == selected[key], 'Authorization does not cover selected ' + key + '.')
    return deepcopy(record)


def resolve_authorized_review(subject, request, scope, capabilities, discovery, prices,
                              authorization_hash, policy):
    """Reuse restriction checks, then require actual observable native capability."""
    try:
        need(isinstance(request, dict) and isinstance(scope, dict)
             and request.get('stage') in {'review', 'acceptance'}
             and (request['stage'] == 'acceptance') == (scope.get('role') == 'acceptance'),
             'Authorization selects workflow reviewer execution only.')
        consent = current_authorization(subject, authorization_hash, scope)
        selected = consent['proposal']['selection']
        need(request.get('host') == selected['host']
             and request.get('pin', selected['model']) == selected['model']
             and request.get('profile', 'deep-reasoning') == 'deep-reasoning'
             and request.get('effort', 'high') == 'high', 'Requested settings conflict with exact consent.')
        from .model_policy import resolve_profile
        declared = declared_effort(selected)
        if declared:
            # Claude lists no models before launch; the approved exact model is launch intent whose
            # identity the actual invocation must report. A model the host reports otherwise still blocks.
            need(discovery.get('models', {}).get(selected['model']) in {None, 'available'},
                 'The host reports the authorized model unavailable.')
            capabilities, discovery = deepcopy(capabilities), deepcopy(discovery)
            capabilities['models'] = sorted(set(capabilities.get('models', [])) | {selected['model']})
            capabilities.setdefault('model_efforts', {})[selected['model']] = list(capabilities.get('efforts', []))
            discovery.setdefault('models', {})[selected['model']] = 'available'
        decision = resolve_profile(policy, {**request, 'mode': 'advisory', 'pin': selected['model'],
            'allow_unvalidated': True, 'profile': 'deep-reasoning', 'effort': 'high'}, capabilities, discovery, prices)
        need(decision.get('status') == 'allow' and decision.get('dispatch') is True
             and capabilities.get('configure') is True and (declared or capabilities.get('observe') is True)
             and decision.get('resolved') == {k: selected[k] for k in ('provider', 'model', 'effort')},
             'Selected reviewer must be available, permitted, configurable and observable within existing limits.')
        return {**decision, 'mode': 'strict', 'capability_validated': False, 'validation_ref': None,
                'reason_code': 'HUMAN_AUTHORIZED_DECLARED_REVIEW' if declared else 'HUMAN_AUTHORIZED_OBSERVABLE_REVIEW',
                'suitability': 'unvalidated', 'review_authorization_hash': authorization_hash,
                'eligibility': {'schema_version': 1, 'basis': DECLARED_BASIS if declared else BASIS,
                                'authorization_hash': authorization_hash},
                **({'evidence_class': 'declared'} if declared else {}),
                'model_revision': discovery.get('model_revisions', {}).get(selected['model'])}
    except (WorkflowError, TypeError, ValueError, KeyError, AttributeError) as exc:
        return {'status': 'block', 'dispatch': False, 'reason_code': 'REVIEW_AUTHORIZATION_BLOCKED', 'message': str(exc)}


def authorization_scope(binding, stage):
    role = binding.get('role', '').removesuffix('-reviewer')
    need(role in ROLES and stage in {'review', 'acceptance'}
         and (stage == 'acceptance') == (role == 'acceptance'), 'Authorization is restricted to workflow review roles.')
    return {'role': role, 'host': binding.get('host'),
            **({'perspective': binding['perspective']} if role != 'acceptance' and binding.get('perspective') else {})}


def validate_authorized_decision(subject, decision, scope):
    key = decision.get('review_authorization_hash')
    record = current_authorization(subject, key, scope)
    selected = record['proposal']['selection']
    declared = declared_effort(selected)
    need(decision.get('eligibility') == {'schema_version': 1, 'basis': expected_basis(record), 'authorization_hash': key}
         and (decision.get('evidence_class') == 'declared' if declared else 'evidence_class' not in decision)
         and decision.get('capability_validated') is False and decision.get('suitability') == 'unvalidated'
         and decision.get('validation_ref') is None and decision.get('profile') == 'deep-reasoning'
         and decision.get('mode') == 'strict'
         and decision.get('resolved') == {k: selected[k] for k in ('provider', 'model', 'effort')},
         'Only the exact disclosed human-authorized eligibility basis is permitted.')
    return record


EFFORT_ORDER = ('low', 'medium', 'high', 'xhigh', 'max')


def require_declared_effort(subject, receipt):
    """A declared receipt satisfies a substantive review only at or above substantive_effort."""
    required = subject.get('review_policy', {}).get('substantive_effort', 'high')
    effort = (receipt.get('declared') or {}).get('effort')
    if (effort not in EFFORT_ORDER or required not in EFFORT_ORDER
            or EFFORT_ORDER.index(effort) < EFFORT_ORDER.index(required)):
        raise WorkflowError('DECLARED_EFFORT_INSUFFICIENT',
                            'Declared reviewer effort ' + str(effort) + ' is below the review policy substantive_effort '
                            + str(required) + '; it cannot satisfy a substantive perspective.')


EVIDENCE_CLASSES = ('observed', 'declared', 'unobserved', 'unknown')


def evidence_class(receipt):
    """Settings evidence of one model receipt, shared by review summary and stats trace.

    declared: the host reported no effort and the launch value was recorded as declared.
    unobserved: a trusted source label whose effort was never observed (pre-GATE-8 Claude)."""
    source = receipt.get('observation_source')
    if source == 'declared':
        return 'declared'
    if source in {'host-effective-configuration', 'host-invocation-metadata'}:
        observed = receipt.get('observed')
        return 'observed' if isinstance(observed, dict) and observed.get('effort') is not None else 'unobserved'
    return 'unknown'


def validate_authorized_receipt(subject, receipt, scope):
    if receipt.get('eligibility', {}).get('basis') == DECLARED_BASIS or receipt.get('observation_source') == 'declared':
        require_declared_effort(subject, receipt)
    validate_authorized_decision(subject, receipt, scope)
    validate_native_review_receipt(subject, receipt, scope)
    record = subject['review_model_authorizations'][receipt['review_authorization_hash']]['proposal']
    return {'status': 'allow', 'eligibility': deepcopy(receipt['eligibility']), 'evidence_class': evidence_class(receipt),
            'suitability': 'unvalidated', 'model_revision': receipt.get('model_revision'),
            **{k: record[k] for k in SHIPPED_FIELDS if k in record}}


def check_review_settings(receipt):
    """Observed settings for observed bases; the declared check only for the declared basis."""
    from .model_policy import check_model_receipt, check_declared_receipt
    if receipt.get('eligibility', {}).get('basis') == DECLARED_BASIS:
        return check_declared_receipt(receipt)
    return check_model_receipt(receipt, 'strict')


def validate_native_review_receipt(subject, receipt, scope):
    """Actual lineage/settings common to authorized and released acceptance routes."""
    need(receipt.get('status') == 'allow' and receipt.get('dispatch') is True
         and receipt.get('transport_completed') is True
         and check_review_settings(receipt)['status'] == 'allow'
         and receipt.get('observed', {}).get('provider') == receipt['resolved']['provider'],
         'A completed native invocation with trusted exact settings is required.')
    invocation = subject.get('native_invocations', {}).get(receipt.get('invocation_id'), {})
    native_result = invocation.get('result', {})
    receipt_scope = receipt.get('scope', {})
    need(invocation.get('status') == 'completed'
         and receipt_scope.get('role') == scope['role'] + '-reviewer'
         and (scope['role'] == 'acceptance' or receipt_scope.get('perspective') == scope.get('perspective'))
         and receipt.get('policy_revision') == len(subject.get('model_overrides', []))
         and invocation.get('decision', {}).get('eligibility') == receipt.get('eligibility')
         and invocation.get('decision', {}).get('review_authorization_hash') == receipt.get('review_authorization_hash')
         and invocation.get('decision', {}).get('resolved') == receipt['resolved']
         and invocation.get('decision', {}).get('review_report_kind') == receipt.get('review_report_kind')
         and invocation.get('scope') == receipt.get('scope')
         and all(native_result.get(k) == receipt.get(k) for k in
                 ('observed', 'observation_source', 'declared', 'invocation_ref', 'output_ref', 'review_input_validation', 'review_report_hash'))
         and bool(receipt.get('invocation_ref')) and bool(receipt.get('output_ref')),
         'Portable or mismatched receipts cannot assert native execution provenance.')
    return {'status': 'allow'}


def controlled_acceptance(subject):
    return any('acceptance' in row.get('proposal', {}).get('selection', {}).get('roles', [])
               for row in subject.get('review_model_authorizations', {}).values())


def acceptance_report_hash(report, *, run=None):
    """Versioned seal for this new path; historical semantic hashes stay unchanged."""
    from .adversarial_reviews import semantic_report_hash
    return digest({'schema_version': 1, 'kind': 'observed-acceptance-output',
                   'report_hash': semantic_report_hash(report, run=run), 'requirements': report.get('requirements')})


def seal_acceptance_output(output, *, run=None):
    import json
    try:
        from .review_report_text import report_text
        report = json.loads(report_text(output))
        if isinstance(report, dict) and isinstance(report.get('review'), dict): report = report['review']
        return acceptance_report_hash(report, run=run)
    except (WorkflowError, ValueError, TypeError, AttributeError):
        return None


def validate_acceptance_receipt(subject, receipt):
    if receipt.get('review_authorization_hash') or 'eligibility' in receipt:
        return validate_authorized_receipt(subject, receipt, {'role': 'acceptance'})
    need(receipt.get('capability_validated') is True and bool(receipt.get('validation_ref'))
         and receipt.get('profile') == 'deep-reasoning' and receipt.get('resolved', {}).get('effort') == 'high'
         and receipt.get('mode') == 'strict', 'Released acceptance requires actual validated high-effort provenance.')
    native = subject.get('native_invocations', {}).get(receipt.get('invocation_id'), {})
    need(native.get('decision', {}).get('capability_validated') is True
         and native.get('decision', {}).get('validation_ref') == receipt.get('validation_ref'),
         'Released suitability must originate in the actual native decision.')
    return validate_native_review_receipt(subject, receipt, {'role': 'acceptance'})


def validate_acceptance_requirements(subject, review):
    entries = review.get('requirements')
    required = {rid for item in subject['plan'].get('work_items', []) for rid in item.get('requirement_ids', [])}
    need(isinstance(entries, list) and all(isinstance(row, dict) and isinstance(row.get('id'), str) for row in entries)
         and {row['id'] for row in entries} == required and len(entries) == len(required),
         'Observed acceptance must address every requirement exactly once.')
    need(all(isinstance(row.get('verdict'), str) and row['verdict'] in {'MET', 'NOT MET', 'CANNOT VERIFY'}
             and isinstance(row.get('citations'), list) and all(isinstance(c, dict) for c in row['citations'])
             for row in entries), 'Each observed requirement needs its verdict and citations.')
    if review.get('verdict') == 'pass':
        need(all(row['verdict'] == 'MET' and row['citations'] for row in entries),
             'Passing acceptance cannot contain unmet or unverified requirements.')


def validate_acceptance_payload(subject, report):
    from .adversarial_reviews import validate_acceptance_review
    from .stored_records import require_package
    need(isinstance(report, dict), 'Actual independent acceptance payload required.')
    review = next((row for row in reversed(subject.get('reviews', {}).get('acceptance', []))
                   if row.get('package_hash') == report.get('package_hash') and row.get('fresh', True)), None)
    need(review is not None and review.get('verdict') == 'pass', 'Current actual independent acceptance required.')
    package = require_package(subject.get('review_packages', {}).get(report.get('package_hash')))
    need(package is not None, 'Actual independent acceptance package required.')
    validate_acceptance_review(subject, package, review)
    need(report.get('requirements') == review.get('requirements'),
         'Acceptance requirements must equal the actual independent reviewer output.')
    return review


def _shipped_facts(subject, key):
    proposal = subject.get('review_model_authorizations', {}).get(key, {}).get('proposal', {})
    return {k: proposal[k] for k in SHIPPED_FIELDS if k in proposal}


def authorized_review_provenance(subject):
    """Small human-visible approval facts only, never source/report bodies."""
    identifiers = {row.get('model_invocation_id') for rows in subject.get('reviews', {}).values()
                   for row in rows if row.get('verdict') == 'pass' and row.get('fresh', True)}
    result = []
    for identifier in sorted(identifiers - {None}):
        receipt = subject.get('model_receipts', {}).get(identifier, {})
        key = receipt.get('review_authorization_hash')
        if not key: continue
        result.append({'invocation_id': identifier, 'eligibility_basis': receipt.get('eligibility', {}).get('basis'),
            'review_authorization_hash': key, 'suitability': 'unvalidated', 'model_revision': receipt.get('model_revision'),
            'resolved': deepcopy(receipt.get('resolved')), 'observed': deepcopy(receipt.get('observed')),
            'authorization_revoked': key in subject.get('review_model_revocations', {}),
            # Added only for declared receipts so observed provenance (and manifests hashing it) is unchanged.
            **({'evidence_class': 'declared', 'declared': deepcopy(receipt.get('declared'))}
               if evidence_class(receipt) == 'declared' else {}),
            **_shipped_facts(subject, key)})
    return result
