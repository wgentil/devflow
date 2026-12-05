"""Versioned questions and recorded user answers; no business-rule inference."""
from copy import deepcopy
import json
from .store import WorkflowError


def authority_binding(subject: dict) -> tuple[str, str | None]:
    if subject.get('review_contract_hash'):
        return 'contract_hash', subject['review_contract_hash']
    return 'spec_hash', subject.get('plan', {}).get('spec_hash')


def bounded(record, allowed=None):
    try:
        if not isinstance(record,dict) or allowed is not None and set(record)-set(allowed):raise ValueError()
        if len(json.dumps(record,allow_nan=False).encode())>262144:raise ValueError()
    except (ValueError,TypeError):raise WorkflowError('INVALID_CLARIFICATION','Bounded finite clarification fields required; authority/history cannot be imported.')


def record_question(subject: dict, request: dict) -> dict:
    bounded(request,{'id','text','scope','source_identity','spec_hash','contract_hash','expected_question_version'})
    authority_key, authority_hash = authority_binding(subject)
    if (not isinstance(request.get('id'), str) or not request['id'].strip()
            or not isinstance(request.get('text'), str) or not request['text'].strip() or len(request['text'].encode())>65536
            or not request.get('source_identity') or not authority_hash or request.get(authority_key) != authority_hash):
        raise WorkflowError('INVALID_QUESTION', 'Question needs identity, text and current source/spec binding.')
    scope = request.get('scope')
    known = {row['id'] for row in subject.get('plan', {}).get('work_items', [])}
    if scope is not None and (not isinstance(scope, list) or not scope or any(i not in known for i in scope)):
        raise WorkflowError('INVALID_QUESTION_SCOPE', 'Use known items or unknown scope.')
    updated = deepcopy(subject)
    questions = updated.setdefault('clarifications', {})
    prior = questions.get(request['id'])
    if prior and request.get('expected_question_version')!=prior['version']:
        raise WorkflowError('QUESTION_VERSION_CONFLICT','Reopening requires the exact current question version.')
    if not prior and len(questions)>=256:raise WorkflowError('CLARIFICATION_LIMIT','Scope or archive questions before adding more.')
    row = deepcopy(request)
    row.update(version=prior['version']+1 if prior else 1, status='pending')
    if prior:
        row['history'] = prior.get('history', []) + [{k: v for k,v in prior.items() if k != 'history'}]
    bounded(row)
    questions[request['id']] = row
    invalidate_question_evidence(updated, request['id'])
    updated['enforcement_revision'] = subject.get('enforcement_revision', 0)+1
    return updated


def record_answer(subject: dict, request: dict) -> dict:
    bounded(request,{'id','question_version','answer','actor_id','provenance','material','spec_hash','contract_hash'})
    authority_key, _ = authority_binding(subject)
    question = subject.get('clarifications', {}).get(request.get('id'))
    provenance = request.get('provenance', {})
    if (not question or question['version'] != request.get('question_version')
            or question.get('status') != 'pending' or not isinstance(request.get('answer'), str)
            or not request['answer'].strip() or not isinstance(request.get('actor_id'), str)
            or not request['actor_id'].strip() or provenance.get('kind') != 'user-message'
            or not provenance.get('ref') or type(request.get('material', False)) is not bool
            or not request.get(authority_key)):
        raise WorkflowError('INVALID_USER_ANSWER', 'Record the actual user answer to the exact pending question version.')
    updated = deepcopy(subject)
    row = updated['clarifications'][request['id']]
    row.update(answer=deepcopy(request), status='answered')
    settle_question_staleness(updated, request['id'], request['question_version'],
                              request.get('material') is False and answer_authorized(updated, request))
    updated['enforcement_revision'] = subject.get('enforcement_revision', 0)+1
    return updated


def relevant_questions(subject: dict, scope: dict) -> list[dict]:
    items = subject.get('plan', {}).get('work_items', [])
    graph = {row['id']: row.get('dependencies') for row in items}
    target = scope.get('item_id')
    ancestors, unknown = set(), False
    pending = [target] if target in graph else []
    while pending:
        node = pending.pop()
        if node in ancestors: continue
        ancestors.add(node)
        dependencies = graph.get(node)
        if not isinstance(dependencies, list): unknown = True
        else: pending.extend(dependencies)
    return [row for row in subject.get('clarifications', {}).values()
            if target not in graph or unknown or row.get('scope') is None or ancestors.intersection(row['scope'])]


def current_questions(subject: dict, scope: dict) -> list[dict]:
    return [{k:v for k,v in row.items() if k!='history'} for row in relevant_questions(subject,scope)]


def clarification_binding(subject: dict, scope: dict) -> str:
    from .document_units import digest
    return digest({row['id']: row for row in current_questions(subject, scope)})


def answer_authorized(subject: dict, answer: dict) -> bool:
    """AM5: the answer carries validated human authority (validate_user_authority: user-message provenance and an actor
    independent of the run). Only such a material=false answer is non-material for AL3 and AL5; any other counts as
    material, as before AL3."""
    from .finding_closure import validate_user_authority
    answer = answer if isinstance(answer, dict) else {}
    # R4: as human_approvals does, an actor who reviewed this run cannot answer for the user either.
    reviewers = {r.get('actor_id') for rows in (subject.get('reviews') or {}).values() if isinstance(rows, list)
                 for r in rows if isinstance(r, dict)}
    if answer.get('actor_id') in reviewers:
        return False
    try:
        validate_user_authority(subject, answer)
    except WorkflowError:
        return False
    return True


def verification_clarification_binding(subject: dict, scope: dict) -> str:
    """The question binding of an item's RED/GREEN verification contract (D12, ruling AL3).

    A question answered material=false is left out: such an answer changes no test path, target id, test bytes, runner,
    argv or verification input, and each of those is bound in the contract on its own, so a change to any of them still
    changes the contract. A pending question, a material answer and a reopened question stay in, so each of them still
    changes the contract and still needs a new RED."""
    from .document_units import digest
    return digest({row['id']: row for row in projected_questions(subject, current_questions(subject, scope))})


def settled_non_material(subject: dict, row) -> bool:
    """AL3: the row is answered at its current version, material=false, with validated human authority (AM5)."""
    if not isinstance(row, dict):
        return False
    answer = row.get('answer') if isinstance(row.get('answer'), dict) else {}
    return (row.get('status') == 'answered' and answer.get('question_version') == row.get('version')
            and answer.get('material') is False and answer_authorized(subject, answer))


def projected_questions(subject: dict, rows) -> list:
    """The rows the AL3 projection keeps: every question except a settled non-material one."""
    return [row for row in rows or [] if not settled_non_material(subject, row)]


def clarification_binding_for(subject: dict, scope: dict, kind) -> str:
    """The binding a verification contract of ``kind`` carries: the AL3 projection for 'verification', else (a contract
    recorded before AL3) the full question binding."""
    return verification_clarification_binding(subject, scope) if kind == 'verification' else clarification_binding(subject, scope)


def settle_question_staleness(subject: dict, question_id: str, version, non_material: bool) -> None:
    """AL5: an answer settles the RED proofs its question made stale. A material answer leaves them stale, as before. A
    non-material one makes a RED fresh again once no other question holds it, the proof is unchanged since the question,
    and its contract's question binding equals the current AL3 projection, so no pending or material question and no
    other change to the questions stands between it and its GREEN. Test paths, targets, bytes, runner and argv are bound
    in the contract itself: a GREEN over any change to them still finds no RED and needs a new one."""
    for proof in subject.get('verification_proofs', {}).values():
        marker = _settled_marker(proof, question_id, version, non_material)
        if marker is None:
            continue
        contract = (proof.get('integrity') or {}).get('contract') or {}
        # Task 27i (IA1): a GREEN also binds the source it ran on, so an observed change since then keeps it stale.
        if (proof.get('fresh') is False and _restorable(proof) and marker.get('proof_hash') == _proof_hash(proof)
                and contract.get('clarification_binding') == verification_clarification_binding(subject, {'item_id': proof['item_id']})
                and (proof.get('phase') == 'RED' or proof.get('source_identity') == subject.get('source_identity'))):
            _restore(proof, marker, 'fresh')
    # Task 27i (IA1): the gate proof of a GREEN restored above, then the reviews whose package bindings are current again.
    proofs = subject.get('verification_proofs', {})
    for proof in subject.get('verifier_proofs', {}).values():
        marker = _settled_marker(proof, question_id, version, non_material)
        if marker is None:
            continue
        evidence = proofs.get(proof.get('evidence_id')) or {}
        if (marker.get('proof_hash') == _row_hash(proof, ('fresh', 'passed')) and evidence.get('passed') is True
                and evidence.get('fresh') is not False and QUESTION_STALE not in evidence
                and evidence.get('source_identity') == subject.get('source_identity')):
            _restore(proof, marker, 'fresh')
            _restore(proof, marker, 'passed')
    for rows in (subject.get('reviews') or {}).values():
        for review in rows if isinstance(rows, list) else []:
            marker = _settled_marker(review, question_id, version, non_material)
            if marker is not None and marker.get('review_hash') == _row_hash(review, ('fresh',)) and _review_inputs_current(subject, review):
                _restore(review, marker, 'fresh')


def _settled_marker(row: dict, question_id: str, version, non_material: bool):
    """AL5: settle ``question_id`` on the row's question-staleness marker. Returns the marker once no question holds the
    row and the answer was non-material (the row may then be restored), else None. A material answer drops the marker,
    so the row stays stale for good."""
    marker = row.get(QUESTION_STALE) if isinstance(row, dict) else None
    if not isinstance(marker, dict) or marker['questions'].get(question_id) != version:
        return None
    if not non_material:
        row.pop(QUESTION_STALE)
        return None
    del marker['questions'][question_id]
    if marker['questions']:
        return None
    row.pop(QUESTION_STALE)
    return marker


def _restore(row: dict, marker: dict, key: str) -> None:
    if marker.get(key) is None:
        row.pop(key, None)
    else:
        row[key] = marker[key]


def _row_hash(row: dict, flags: tuple) -> str:
    from .document_units import digest
    return digest({k: v for k, v in row.items() if k not in flags and k != QUESTION_STALE})


def _review_inputs_current(subject: dict, review: dict) -> bool:
    """Task 27i (IA1): the review's package bindings equal the current ones (the projected question binding, its GREEN
    proofs, findings and, under the adversarial contract, policy, plan, contract, risk and check bindings)."""
    try:
        from .stored_records import require_package
        package = require_package((subject.get('review_packages') or {}).get(review.get('package_hash')))
        if not isinstance(package, dict):
            return False
        from .review_enforcement import review_bindings_current
        if not review_bindings_current(subject, package, live=False):
            return False
        bound = package.get('adversarial_bindings')
        if isinstance(bound, dict):
            from .adversarial_reviews import adversarial_bindings, logical_scope
            scope = logical_scope(package.get('role'), package.get('item_id'))
            if bound != adversarial_bindings(subject, scope, like=bound) or review.get('adversarial_bindings') not in (None, bound):
                return False
        return True
    except Exception:
        return False


def invalidate_proof(proof: dict, reason: str) -> None:
    """AN1: the one way to make a verification proof stale. It sets fresh=False and clears the AL5 question-staleness
    marker, so no later answer can make fresh again a RED that something else invalidated. ``reason`` names the
    invalidation at the call site; the structural guard in tests/test_review5_fixes.py fails on any other write."""
    if not isinstance(reason, str) or not reason.strip():
        raise ValueError('invalidate_proof needs the reason the proof is stale')
    proof['fresh'] = False
    proof.pop(QUESTION_STALE, None)


def clear_question_staleness(proof: dict) -> None:
    """Another invalidation made this proof (task 27i: or gate proof, or review) stale: no answer may make it current
    again. Every invalidation of a review or gate proof outside ``invalidate_question_evidence`` calls it."""
    proof.pop(QUESTION_STALE, None)


def clarification_blockers(subject: dict, scope: dict) -> list[dict]:
    blockers = []
    authority_key, authority_hash = authority_binding(subject)
    for row in relevant_questions(subject, scope):
        answer = row.get('answer', {})
        valid = (row.get('status') == 'answered' and answer.get('question_version') == row.get('version')
                 and type(answer.get('material')) is bool
                 and answer.get(authority_key) == authority_hash)
        if answer.get('material'):
            approval_key = 'contract_approval' if authority_key == 'contract_hash' else 'spec_approval'
            valid = valid and subject.get(approval_key, {}).get('content_hash') == answer.get(authority_key)
            if subject.get('review_policy'):
                valid = valid and answer.get(authority_key) != row.get(authority_key)
        if not valid:
            blockers.append({'id': row['id'], 'version': row['version'], 'reason_code': 'CLARIFICATION_REQUIRED'})
    return blockers


QUESTION_STALE = 'question_stale'


def _proof_hash(proof: dict) -> str:
    from .document_units import digest
    return digest({k: v for k, v in proof.items() if k not in ('fresh', QUESTION_STALE)})


def _restorable(proof: dict) -> bool:
    """An item RED or (task 27i, IA1) GREEN whose contract binds the AL3 question projection (never a proof recorded
    before AL3)."""
    contract = (proof.get('integrity') or {}).get('contract') or {}
    return (proof.get('phase') in ('RED', 'GREEN') and proof.get('passed') is True and proof.get('item_id')
            and contract.get('clarification_binding_kind') == 'verification')


def _marked(row: dict, question_id: str, version, hash_value, flags: dict):
    """The question-staleness marker for a row this question makes stale: the existing one with this question added,
    a new one (the prior flags and the row hash) when ``flags`` is given, else None."""
    marker = row.get(QUESTION_STALE)
    if isinstance(marker, dict):
        return {**marker, 'questions': {**marker['questions'], question_id: version}}
    if flags is None:
        return None
    return {'questions': {question_id: version}, **flags, **hash_value}


def invalidate_question_evidence(subject: dict, question_id: str) -> None:
    question = subject['clarifications'][question_id]
    scoped = {**subject, 'clarifications': {question_id: question}}
    def affected(item_id):
        return bool(relevant_questions(scoped, {'item_id': item_id} if item_id else {}))
    version = question['version']
    for proof in subject.get('verification_proofs', {}).values():
        if not affected(proof.get('item_id')):
            continue
        # AL5: remember that only questions made this RED (task 27i: or GREEN) stale, so a non-material answer can make
        # it fresh again.
        current = proof.get('fresh') is not False and _restorable(proof)
        marker = _marked(proof, question_id, version, {'proof_hash': _proof_hash(proof)} if current else {},
                         {'fresh': proof.get('fresh')} if current else None)
        invalidate_proof(proof, 'a question was asked in its scope')
        if marker is not None:  # only questions hold it stale: the marker is set again after the common invalidation
            proof[QUESTION_STALE] = marker
    proofs = subject.get('verification_proofs', {})
    for proof in subject.get('verifier_proofs', {}).values():
        if not affected(proof.get('item_id')):
            continue
        # Task 27i (IA1): the gate proof of a restorable GREEN is restored with it.
        current = (proof.get('passed') is True and proof.get('fresh') is not False
                   and QUESTION_STALE in (proofs.get(proof.get('evidence_id')) or {}))
        marker = _marked(proof, question_id, version, {'proof_hash': _row_hash(proof, ('fresh', 'passed'))} if current else {},
                         {'fresh': proof.get('fresh'), 'passed': True} if current else None)
        proof.update(fresh=False, passed=False)
        if marker is not None:
            proof[QUESTION_STALE] = marker
    for rows in subject.get('reviews', {}).values():
        for review in rows:
            if not affected(review.get('item_id')):
                continue
            current = review.get('fresh') is not False
            marker = _marked(review, question_id, version, {'review_hash': _row_hash(review, ('fresh',))} if current else {},
                             {'fresh': review.get('fresh')} if current else None)
            review['fresh'] = False
            if marker is not None:  # task 27i (IA1): restored when its package bindings are current again
                review[QUESTION_STALE] = marker
    for acceptance in subject.get('acceptances', []): acceptance['fresh'] = False
