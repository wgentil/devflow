"""Atomic event journal and rebuildable state snapshot."""

from __future__ import annotations


from contextvars import ContextVar

HOST_CONTEXT = ContextVar("devflow_host_context", default=None)
# The operation ids this command committed (a list ``run.py main`` installs per command), so its telemetry row can name the
# journal ids it produced: a command may commit under an id derived from its request, not the one given on the command line.
JOURNAL_COMMITS = ContextVar("devflow_journal_commits", default=None)
HELD_ROOTS = ContextVar("devflow_held_roots", default=frozenset())
LIVE_TRANSFER = ContextVar("devflow_transfer_preflight", default=None)
from copy import deepcopy
import hashlib
import json
import os
import tempfile
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from . import STATE_SCHEMA_VERSION
from .platform_lock import exclusive_file, sync_directory


class WorkflowError(Exception):
    def __init__(self, code: str, message: str, details: dict | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details or {}


class NamedRejection(WorkflowError, ValueError):
    """Task 27h: a request rejection that was a bare ValueError (REQUEST_REJECTED, no recovery), now named with its own
    code and recovery. It is still a ValueError, so a caller that catches one is unchanged."""


def _empty() -> dict:
    return {"schema_version": STATE_SCHEMA_VERSION, "version": 0, "data": {}, "operations": {}}


def proof_binding_difference(proof, contract, expected, observation, integrity):
    """The first field in which a proof differs from its approved execution contract, else None.

    Outcomes are compared for the contract's declared targets only; ``integrity['outcomes']`` keeps every reported
    row for audit. Every other binding is compared exactly."""
    from .document_units import digest
    snapshots = observation.get('snapshots')
    if contract != expected:
        return 'contract'
    if not snapshots or observation.get('source_identity') != digest(snapshots):
        return 'snapshots'
    if proof.get('source_identity') != observation['source_identity']:
        return 'source_identity'
    if integrity.get('source_identity') != observation['source_identity']:
        return 'integrity.source_identity'
    if integrity.get('stdout_ref') != proof.get('stdout_ref'):
        return 'stdout_ref'
    if integrity.get('stderr_ref') != proof.get('stderr_ref'):
        return 'stderr_ref'
    outcomes = integrity.get('outcomes')
    outcomes = outcomes if isinstance(outcomes, dict) else {}
    if {t: outcomes.get(t) for t in contract['targets']} != proof.get('target_outcomes'):
        return 'target_outcomes'
    if integrity.get('exit_code') != proof.get('exit_code'):
        return 'exit_code'
    return None


def indexes_findings(review: dict) -> bool:
    """Whether a recorded review's findings enter the run's open findings. An acceptance review does when `review record`
    marked it (task 27c: its request-changes findings become open findings, the same as item findings); one recorded
    before that replays as it was, with no findings indexed."""
    return review.get('role') != 'acceptance' or review.get('index_findings') is True


def reviewer_actor_key(run: dict, role: str, perspective=None) -> str:
    """The run's `actors` key of a reviewer: one per role, and per perspective under enforcement v1."""
    from .action_policy import enforcement_version
    return role + (("_" + perspective) if enforcement_version(run) == 1 and perspective else "") + "_reviewer"


def require_reviewer_role_identity(run: dict, review: dict) -> None:
    """One reviewer actor per role (and perspective) per run; a PR review is exempt. `review record` applies it, and
    `review dispatch` applies it before it launches anything (task 27c F4)."""
    if review.get("role") == "pr":
        return
    key = reviewer_actor_key(run, review["role"], review.get("perspective"))
    established = (run.get("actors") or {}).get(key)
    if established and established != review.get("actor_id"):
        raise WorkflowError("REVIEWER_ROLE_IDENTITY_CONFLICT",
            f"Use the established {review['role']} reviewer actor {established} with a genuinely separate invocation; one actor is bound per role per run.",
            {"role": review["role"], **({"perspective": review["perspective"]} if review.get("perspective") else {}),
             "established_actor": established, "refused_actor": review.get("actor_id")})


def _apply_event(state: dict, event: dict, *, metrics_source_hash=None, replay=False) -> None:
    """Materialize original facts under an explicit historical policy context.

    `replay=True` marks an already-committed stored event being re-read: rules added after it was
    recorded (for example waiver authority) are not re-applied. New events are strict by default."""
    from .issue_run_contracts import issue_event_context
    with issue_event_context(event):
        return _apply_event_body(state, event, metrics_source_hash=metrics_source_hash, replay=replay)


def _apply_event_body(state: dict, event: dict, *, metrics_source_hash=None, replay=False) -> None:
    """Materialize generic patches and compact run deltas from journal events."""
    from .action_policy import enforcement_version
    kind, payload = event["kind"], deepcopy(event["payload"])
    data = state["data"]
    from .action_policy import validate_authority_patch
    validate_authority_patch(data, kind, payload)
    if kind == 'context.resolution.recorded':
        if (not isinstance(payload.get('resolved_context'),dict)
                or not isinstance(payload.get('resolved_context_source_hash'),str)
                or not isinstance(payload.get('context_projections_delta'),dict)):
            raise WorkflowError('INVALID_EVENT','Resolved context and keyed cache delta are required.')
        data['resolved_context'] = payload['resolved_context']
        data['resolved_context_source_hash'] = payload['resolved_context_source_hash']
        data.setdefault('context_projections',{}).update(payload['context_projections_delta'])
        return
    if kind == 'document.proposed':
        proposal = payload.get('proposal', {})
        if not all(proposal.get(k) for k in ('proposal_hash', 'repo_id', 'files', 'diff_digest')):
            raise WorkflowError('INVALID_EVENT', 'invalid governing proposal')
        proposals = data.setdefault('document_proposals', {})
        if proposal['proposal_hash'] in proposals and proposals[proposal['proposal_hash']] != proposal:
            raise WorkflowError('INVALID_EVENT', 'immutable proposal conflict')
        proposals[proposal['proposal_hash']] = proposal
        return
    if kind == 'document.approved':
        approval = payload.get('approval', {})
        proposal = data.get('document_proposals', {}).get(approval.get('proposal_hash'))
        if (not proposal or not isinstance(approval.get('actor_id'), str) or not approval['actor_id'].strip()
                or any(approval.get(k) != proposal[k] for k in ('repo_id', 'diff_digest'))):
            raise WorkflowError('INVALID_EVENT', 'approval must name owning repository and exact proposal')
        approvals = data.setdefault('document_approvals', {})
        if approval['proposal_hash'] in approvals and approvals[approval['proposal_hash']] != approval:
            raise WorkflowError('INVALID_EVENT', 'immutable approval conflict')
        approvals[approval['proposal_hash']] = approval
        return
    if kind == 'governing.reassessment.required':
        data['governing_reassessment_required'] = payload
        return
    if kind == 'governing.inputs.recorded':
        data['governing_input_receipt'] = payload['receipt']
        return
    if event.get('host_binding'):
        from .hosts import validate_binding
        guard = event['host_binding']
        validate_binding(data,guard['binding_id'],guard['revision'])
    if kind == 'plan.validated':
        digest = data.get('governing_input_receipt', {}).get('effective_digest')
        validation = payload.get('plan_validation', {})
        # Old journal validations lacked a digest; replay them, then block live use.
        if digest and 'governing_digest' in validation and validation['governing_digest'] != digest:
            raise WorkflowError('GOVERNING_REASSESSMENT_REQUIRED', 'plan validation must bind current governing inputs')
        if data.get('governing_reassessment_required'):
            reason = validation.get('governing_reassessment')
            if not isinstance(reason, str) or not reason.strip():
                raise WorkflowError('GOVERNING_REASSESSMENT_REQUIRED', 'record the plan and verification impact assessment')
        data.update(payload)
        data['governing_reassessment_required'] = None
        return
    if kind in {'run.attempt.issued','run.attempt.abandoned','run.result.recorded','run.item.amended','run.discarded','review.package.prepared'}:
        run = data.get('runs', {}).get(payload.get('run_id'), {})
        if run.get('active_executions') or any(record.get('status') == 'running' for record in run.get('native_invocations', {}).values()):
            raise WorkflowError('NATIVE_INVOCATION_ACTIVE', 'Stop or finish native work before changing the attempt.')
    action = {'run.attempt.issued': 'attempt', 'run.reverification.started': 'attempt',
              'run.result.recorded': 'completion', 'verification.recorded': 'proof',
              'verification.typed.recorded': 'proof', 'acceptance.recorded': 'completion',
              'delivery.recorded': 'delivery', 'finding.resolved': 'finding'}.get(kind)
    if kind == 'finding.resolved' and enforcement_version(data.get('runs', {}).get(payload.get('run_id'), {})) is not None:
        raise WorkflowError('INDEPENDENT_CLOSURE_REQUIRED', 'Use the independent closure transition.')
    if action:
        from .action_policy import subject_decision, require_action
        subject = data.get('runs', {}).get(payload.get('run_id'), {})
        item_id = (payload.get('attempt') or payload.get('proof') or subject.get('active_attempt') or {}).get('item_id')
        require_action(subject_decision(subject, action, {'item_id': item_id} if item_id else {}))
    if kind.startswith("domain."):
        from .journal_domains import reduce_event
        result = (reduce_event(data, kind, payload, event.get("sequence", 1) - 1, metrics_source_hash=metrics_source_hash)
                  if metrics_source_hash is not None else reduce_event(data, kind, payload, event.get("sequence", 1) - 1))
        data.setdefault("domain_receipts", {})[event["operation_id"]] = result
    elif kind == 'maintenance.policy.recorded':
        policy=payload.get('maintenance_policy');authorization=payload.get('maintenance_policy_authorization')
        if (not isinstance(policy,dict) or set(policy)!={'schema_version','post_terminal_compaction'}
                or type(policy.get('schema_version')) is not int or policy['schema_version']!=1
                or type(policy.get('post_terminal_compaction')) is not bool
                or set(payload)!={'maintenance_policy','maintenance_policy_authorization'}
                or not isinstance(authorization,dict) or set(authorization)!={'actor_id','operation_id'}
                or not isinstance(authorization.get('actor_id'),str) or not authorization['actor_id'].strip()
                or authorization.get('operation_id')!=event['operation_id']):
            raise WorkflowError('INVALID_EVENT','Maintenance policy needs schema 1, a boolean setting and an explicit actor.')
        data['maintenance_policy']=deepcopy(policy)
        data['maintenance_policy_authorization']=deepcopy(authorization)
    elif kind == "run.started":
        run = payload.get("run")
        if not isinstance(run, dict) or not run.get("id") or run["id"] in data.setdefault("runs", {}):
            raise WorkflowError("INVALID_EVENT", "invalid or duplicate run.started event")
        data["runs"][run["id"]] = run
        from .review_policy import review_version
        if review_version(run) == 1:
            data['enforcement_guard'] = {'protocol': 'devflow.python-enforcement/v1', 'schema_version': 1}
    elif kind == 'run.reverification.started':
        from .reverification import validate_reverification, invalidate_item_reviews
        run = data.get('runs',{}).get(payload.get('run_id'))
        attempt = payload.get('attempt')
        if not run or not isinstance(attempt,dict):
            raise WorkflowError('INVALID_EVENT','Known run and attempt required.')
        item_id = attempt.get('item_id')
        validate_reverification(run,item_id)
        prior = run['items'][item_id]['attempts'][-1]
        if (payload.get('prior_token') != prior.get('token') or attempt.get('mode') != 'reverify'
                or attempt.get('state_version') != run['state_version']+1 or attempt.get('status') != 'active'
                or attempt.get('result') is not None or not isinstance(attempt.get('token'),str) or not attempt['token']
                or any(old.get('token') == attempt['token'] for item in run['items'].values() for old in item.get('attempts',[]))):
            raise WorkflowError('INVALID_EVENT','Reverification must bind the prior attempt and a fresh token.')
        run['items'][item_id]['status']='pending'
        invalidate_item_reviews(run,item_id)
        run['items'][item_id]['attempts'].append(attempt)
        run['active_attempt']=attempt
        run['state_version']=attempt['state_version']
    elif kind == "run.attempt.issued":
        run = data.setdefault("runs", {}).get(payload.get("run_id"))
        attempt = payload.get("attempt")
        if (not run or not isinstance(attempt, dict) or run.get("active_attempt") is not None
                or not isinstance(attempt.get("token"), str) or not attempt.get("token")
                or attempt.get("state_version") != run.get("state_version", 0) + 1):
            raise WorkflowError("INVALID_EVENT", "invalid run.attempt.issued event")
        item_id = attempt.get("item_id")
        if item_id not in run.get("items", {}):
            raise WorkflowError("INVALID_EVENT", "attempt references unknown work item")
        if enforcement_version(run) is not None:
            from .runs import validate_attempt_eligibility
            validate_attempt_eligibility(run, item_id)
            if (attempt.get('status') != 'active' or attempt.get('result') is not None
                    or any(old.get('token') == attempt['token'] for item in run['items'].values()
                           for old in item.get('attempts', []))):
                raise WorkflowError('INVALID_EVENT', 'Ordinary attempt requires a fresh active token without a result.')
        run["items"][item_id]["attempts"].append(attempt)
        run["active_attempt"] = attempt
        run["state_version"] = attempt.get("state_version")
    elif kind == "run.attempt.abandoned":
        run = data.setdefault("runs", {}).get(payload.get("run_id"))
        active = run.get("active_attempt") if run else None
        if not active or active.get("token") != payload.get("token"):
            raise WorkflowError("INVALID_EVENT", "abandon event does not match active attempt")
        item = run["items"][active["item_id"]]
        if not item.get("attempts") or item["attempts"][-1].get("token") != active["token"]:
            raise WorkflowError("INVALID_EVENT", "abandon event has no matching attempt history")
        active["status"] = "abandoned"
        item["attempts"][-1]["status"] = "abandoned"
        run["active_attempt"] = None
        run["state_version"] += 1
    elif kind == "run.result.recorded":
        run = data.setdefault("runs", {}).get(payload.get("run_id"))
        active = run.get("active_attempt") if run else None
        if not active or active.get("token") != payload.get("token") or not isinstance(payload.get("result"), dict):
            raise WorkflowError("INVALID_EVENT", "result event does not match active attempt")
        item = run["items"][active["item_id"]]
        if not item.get("attempts") or item["attempts"][-1].get("token") != active["token"]:
            raise WorkflowError("INVALID_EVENT", "result event has no matching attempt history")
        verified = payload.get("verified") is True
        if verified:
            proof_id = payload.get("verifier_proof_id")
            proof = run.get("verifier_proofs", {}).get(proof_id) if proof_id else None
            result = payload["result"]
            if (not proof or proof.get("passed") is not True or proof.get("item_id") != active["item_id"]
                    or proof.get("token") != active["token"] or result.get("outcome") != "passed"):
                raise WorkflowError("INVALID_EVENT", "verified result lacks a matching registered proof")
            item_spec = next((value for value in run["plan"]["work_items"] if value["id"] == active["item_id"]), None)
            evidence = run.get("verification_proofs", {}).get(proof.get("evidence_id", "")) if proof else None
            eligible = (item_spec and evidence and
                ((item_spec.get("kind") == "code" and evidence.get("kind") == "code" and evidence.get("phase") == "GREEN")
                 or (item_spec.get("kind") == "iac" and evidence.get("kind") == "iac-apply")
                 or (item_spec.get("kind") == "agent-config" and evidence.get("kind") == "agent-evaluation"
                     and evidence.get("phase") == "post")))
            if not eligible:
                raise WorkflowError("INVALID_EVENT", "registered proof kind cannot complete this work item")
            if enforcement_version(run) is not None and evidence.get('kind') == 'code':
                from .protection_receipts import validate_receipts
                validate_receipts(run, evidence.get('protection_receipts'))
                if evidence.get('fresh') is False:
                    raise WorkflowError('INVALID_EVENT', 'Current protected code execution evidence required.')
        status = "verified" if verified else "result_recorded"
        active["status"] = status
        active["result"] = payload["result"]
        item["attempts"][-1]["status"] = status
        item["attempts"][-1]["result"] = payload["result"]
        item["status"] = "complete" if status == "verified" else "pending"
        run["active_attempt"] = None
        run["state_version"] += 1
    elif kind == "verification.recorded":
        run = data.setdefault("runs", {}).get(payload.get("run_id"))
        proof = payload.get("proof")
        if not run or not isinstance(proof, dict) or proof.get("run_id") != payload.get("run_id"):
            raise WorkflowError("INVALID_EVENT", "verification proof references an unknown run")
        active = run.get("active_attempt")
        if (not active or proof.get("token") != active.get("token")
                or proof.get("item_id") != active.get("item_id") or proof.get("id") in run.setdefault("verification_proofs", {})):
            raise WorkflowError("INVALID_EVENT", "verification proof does not match the active attempt")
        if (proof.get('red_source') or {}).get('lineage') is not None:
            from .requested_lineage import validate_recorded_lineage  # AP1: reviewer-requested tests in a retried attempt
            validate_recorded_lineage(data, run, proof)
        elif proof.get('red_source') is not None:
            from .red_reuse import select_red_source, verification_contract
            from .document_units import digest
            source = proof['red_source']
            item = next((row for row in run['plan']['work_items'] if row['id'] == proof['item_id']), {})
            contract = verification_contract(run,item,proof['repo_id'],proof['test_hashes'],
                (proof.get('verification_contract') or {}).get('target_ids',[]),proof['argv'],
                (proof.get('verification_contract') or {}).get('report_format'))
            if (proof.get('phase') != 'GREEN' or proof.get('verification_contract') != contract
                    or proof.get('contract_hash') != digest(contract)
                    or select_red_source(data,run['id'],proof['item_id'],contract,source.get('proof_id'),source.get('run_id')) != source):
                raise WorkflowError('INVALID_EVENT', 'Reused RED lineage differs from recorded proof.')
        if enforcement_version(run) is not None:
            from .tool_execution import validate_execution
            validate_execution(run,proof)
            from .test_integrity import verification_integrity_contract, validate_test_pair, BINDING_FIELD_BLOCKER
            from .document_units import digest
            item = next(row for row in run['plan']['work_items'] if row['id'] == proof['item_id'])
            integrity = proof.get('integrity', {})
            contract = integrity.get('contract', {})
            expected = verification_integrity_contract(run, item, proof.get('test_hashes', {}),
                contract.get('targets', []), proof.get('argv', []), contract.get('report_format'), contract.get('input_bindings'), proof.get('protection_receipts'),
                recorded=contract, argv_files=contract.get('argv_file_hashes'))
            from .protection_receipts import validate_receipts
            validate_receipts(run, proof.get('protection_receipts'))
            observation = proof.get('source_observation', {})
            field = proof_binding_difference(proof, contract, expected, observation, integrity)
            if field is not None:
                raise WorkflowError('TEST_INTEGRITY_BLOCKED',
                    f'Proof binding field {field} differs from the approved execution contract.',
                    {'field': field, 'item_id': proof['item_id'],
                     'blocker_ids': [BINDING_FIELD_BLOCKER, f'proof-field:{field}', f"item:{proof['item_id']}"]})
            if proof.get('phase') == 'RED':
                if not all(t in integrity.get('outcomes', {}) for t in contract['targets']) or not any(
                    integrity['outcomes'][t] == 'failed' and integrity.get('classification', {}).get(t) == 'assertion'
                    for t in contract['targets']):
                    raise WorkflowError('TEST_INTEGRITY_BLOCKED', 'Target assertion failure required.', {'item_id': proof['item_id']})
            else:
                baselines = [row['integrity'] for row in run.get('verification_proofs', {}).values()
                    if row.get('phase') == 'RED' and row.get('token') == proof.get('token') and row.get('integrity', {}).get('contract') == contract]
                if proof.get('red_source'):
                    source = proof['red_source']
                    baselines = [data['runs'][source['run_id']]['verification_proofs'][source['proof_id']].get('integrity', {})]
                if not baselines:
                    from .test_integrity import BASELINE_MISSING_BLOCKER
                    raise WorkflowError('TEST_INTEGRITY_BLOCKED', 'Versioned RED baseline required.',
                                        {'item_id': proof['item_id'], 'blocker_ids': [BASELINE_MISSING_BLOCKER, f"item:{proof['item_id']}"]})
                if proof.get('red_source'):
                    original = data['runs'][source['run_id']]['verification_proofs'][source['proof_id']]
                    if proof.get('red_baseline') != original:
                        from .test_integrity import RETAINED_BASELINE_BLOCKER
                        raise WorkflowError('TEST_INTEGRITY_BLOCKED', 'Retained RED baseline differs from the original eligible proof.',
                                            {'field': 'red_baseline', 'item_id': proof['item_id'],
                                             'blocker_ids': [RETAINED_BASELINE_BLOCKER, 'proof-field:red_baseline', f"item:{proof['item_id']}"]})
                if proof['red_source'].get('lineage') if proof.get('red_source') else False:
                    from .requested_lineage import check_lineage_pair
                    check_lineage_pair(baselines[-1], integrity, proof['red_source'])
                else:
                    validate_test_pair(baselines[-1], integrity, contract, require_review=False)
            run['source_identity'] = observation['source_identity']
            run['source_observation'] = observation
        run["verification_proofs"][proof["id"]] = proof
        if proof.get("phase") == "GREEN":
            run.setdefault("verifier_proofs", {})[proof["id"]] = {
                "passed": True, "item_id": proof["item_id"], "token": proof["token"],
                "evidence_id": proof["id"],
                **({"source_identity": proof["source_identity"], "semantic_status": "pending-review"} if proof.get("source_identity") else {}),
            }
    elif kind == "authorization.recorded":
        run = data.setdefault("runs", {}).get(payload.get("run_id"))
        authorization = payload.get("authorization")
        active = run.get("active_attempt") if run else None
        if (not run or not isinstance(authorization, dict) or not active
                or authorization.get("attempt_id") != active.get("token")
                or authorization.get("id") in run.setdefault("authorizations", {})):
            raise WorkflowError("INVALID_EVENT", "authorization must bind a unique active attempt")
        plan = run.get("verification_proofs", {}).get(authorization.get("plan_proof_id"), {})
        if (plan.get("kind") != "iac-plan" or plan.get("token") != active.get("token")
                or plan.get("repo_id") != authorization.get("repo_id")):
            raise WorkflowError("INVALID_EVENT", "authorization must bind the current attempt's plan proof")
        run["authorizations"][authorization["id"]] = deepcopy(authorization)
    elif kind == "test.change.proposed":
        run = data.setdefault("runs", {}).get(payload.get("run_id"))
        proposal = payload.get("proposal")
        if (not run or not isinstance(proposal, dict) or proposal.get("run_id") != run.get("id")
                or proposal.get("id") in run.setdefault("test_change_proposals", {})):
            raise WorkflowError("INVALID_EVENT", "invalid or duplicate test-change proposal")
        run["test_change_proposals"][proposal["id"]] = proposal
    elif kind == "test.change.approved":
        run = data.setdefault("runs", {}).get(payload.get("run_id"))
        proposal = run.get("test_change_proposals", {}).get(payload.get("proposal_id")) if run else None
        approval = payload.get("approval")
        if (not proposal or not isinstance(approval, dict) or approval.get("proposal_hash") != proposal.get("proposal_hash")
                or not isinstance(approval.get("actor_id"), str) or not approval["actor_id"].strip()):
            raise WorkflowError("INVALID_EVENT", "approval does not bind the current proposal")
        proposal["approval"] = approval
        proposal["status"] = "approved"
    elif kind == "test.change.applying":
        run = data.setdefault("runs", {}).get(payload.get("run_id"))
        proposal = run.get("test_change_proposals", {}).get(payload.get("proposal_id")) if run else None
        if not proposal or not proposal.get("approval") or proposal.get("status") not in {"approved", "applying"}:
            raise WorkflowError("INVALID_EVENT", "test-change apply requires current approval")
        proposal["status"] = "applying"
        for affected_run in data.get("runs", {}).values():
            for proof_id, proof in affected_run.get("verification_proofs", {}).items():
                if proof.get("phase") == "GREEN" and set(proposal.get("changed_paths", [])).intersection(proof.get("test_hashes", {})):
                    from .clarifications import invalidate_proof
                    invalidate_proof(proof, "an approved test change is being applied")
                    if proof_id in affected_run.get("verifier_proofs", {}):
                        affected_run["verifier_proofs"][proof_id]["passed"] = False
                        affected_run["verifier_proofs"][proof_id].pop("question_stale", None)
    elif kind == "test.change.applied":
        run = data.setdefault("runs", {}).get(payload.get("run_id"))
        proposal = run.get("test_change_proposals", {}).get(payload.get("proposal_id")) if run else None
        hashes = payload.get("after_hashes")
        if (not proposal or not proposal.get("approval") or proposal.get("status") != "applying"
                or not isinstance(hashes, dict) or set(hashes) != set(proposal.get("changed_paths", []))
                or any(not isinstance(value, str) or len(value) != 64 for value in hashes.values())):
            raise WorkflowError("INVALID_EVENT", "test-change patch is not approved or already applied")
        proposal["status"] = "applied"
        proposal["after_hashes"] = deepcopy(hashes)
        changed = set(proposal.get("changed_paths", []))
        for affected_run in data.get("runs", {}).values():
            for proof_id, proof in affected_run.get("verification_proofs", {}).items():
                if proof.get("phase") == "GREEN" and changed.intersection(proof.get("test_hashes", {})):
                    from .clarifications import invalidate_proof
                    invalidate_proof(proof, "an approved test change was applied")
                    if proof_id in affected_run.get("verifier_proofs", {}):
                        affected_run["verifier_proofs"][proof_id]["passed"] = False
                        affected_run["verifier_proofs"][proof_id].pop("question_stale", None)
    elif kind == "verification.typed.recorded":
        run = data.setdefault("runs", {}).get(payload.get("run_id"))
        proof = payload.get("proof")
        active = run.get("active_attempt") if run else None
        if (not run or not isinstance(proof, dict) or proof.get("passed") is not True or not active
                or proof.get("run_id") != payload.get("run_id") or proof.get("token") != active.get("token")
                or proof.get("item_id") != active.get("item_id") or proof.get("id") in run.setdefault("verification_proofs", {})):
            raise WorkflowError("INVALID_EVENT", "typed proof does not match the active attempt")
        item = next((item for item in run["plan"]["work_items"] if item["id"] == active["item_id"]), None)
        if not item or (item.get("kind") == "code"):
            raise WorkflowError("INVALID_EVENT", "typed evidence cannot verify this work-item kind")
        if proof.get("kind") == "iac-apply":
            authorization = run.get("authorizations", {}).get(proof.get("authorization_id"), {})
            if (authorization.get("plan_proof_id") != proof.get("plan_proof_id")
                    or authorization.get("attempt_id") != active.get("token")
                    or authorization.get("repo_id") != proof.get("repo_id")):
                raise WorkflowError("INVALID_EVENT", "IaC apply proof lacks its recorded authorization")
            if item.get("kind") != "iac" or not any(previous.get("kind") == "iac-plan"
                    and previous.get("passed") is True and previous.get("token") == active["token"]
                    and previous.get("repo_id") == proof.get("repo_id")
                    and previous.get("id") == proof.get("plan_proof_id")
                    for previous in run["verification_proofs"].values()):
                raise WorkflowError("INVALID_EVENT", "IaC apply proof requires a matching plan proof")
        elif proof.get("kind") == "iac-plan" and item.get("kind") != "iac":
            raise WorkflowError("INVALID_EVENT", "IaC plan proof is for an incompatible item")
        elif proof.get("kind") == "agent-evaluation":
            if item.get("kind") != "agent-config":
                raise WorkflowError("INVALID_EVENT", "evaluation proof is for an incompatible item")
            if proof.get("phase") == "post":
                baseline = run["verification_proofs"].get(proof.get("baseline_id"))
                if (not baseline or baseline.get("phase") != "baseline" or baseline.get("token") != active["token"]
                        or baseline.get("case_set_hash") != proof.get("case_set_hash")):
                    raise WorkflowError("INVALID_EVENT", "post evaluation requires the matching baseline")
        if enforcement_version(run) is not None:
            from .tool_execution import validate_execution
            from .protection_receipts import validate_receipts
            validate_execution(run,proof);validate_receipts(run,proof.get('protection_receipts'))
            observation=proof.get('source_observation',{})
            from .document_units import digest
            if observation.get('source_identity')!=digest(observation.get('snapshots',{})) or proof.get('source_identity')!=observation['source_identity']:
                raise WorkflowError('INVALID_EVENT','Bound typed execution source required.')
            run['source_identity']=proof['source_identity'];run['source_observation']=observation
        run["verification_proofs"][proof["id"]] = proof
        final_phase = (proof.get("kind") == "iac-apply" or
                       proof.get("kind") == "agent-evaluation" and proof.get("phase") == "post")
        if final_phase:
            run.setdefault("verifier_proofs", {})[proof["id"]] = {
                "passed": True, "item_id": proof["item_id"], "token": proof["token"], "evidence_id": proof["id"],
                **({"source_identity":proof["source_identity"]} if proof.get("source_identity") else {})}
    elif kind == "review.package.prepared":
        run = data.setdefault("runs", {}).get(payload.get("run_id"))
        package = payload.get("package")
        if (not run or not isinstance(package, dict) or package.get("run_id") != run.get("id")
                or not isinstance(package.get("package_hash"), str)
                or package.get("package_hash") in run.setdefault("review_packages", {})):
            raise WorkflowError("INVALID_EVENT", "invalid or duplicate review package")
        unsigned = {key: value for key, value in package.items() if key != "package_hash"}
        digest = __import__("hashlib").sha256(json.dumps(unsigned, sort_keys=True, ensure_ascii=False,
            separators=(",", ":")).encode()).hexdigest()
        if digest != package["package_hash"]:
            raise WorkflowError("INVALID_EVENT", "review package hash is invalid")
        run["review_packages"][package["package_hash"]] = package
    elif kind == "review.recorded":
        run = data.setdefault("runs", {}).get(payload.get("run_id"))
        review = payload.get("review")
        package_hash = review.get("package_hash") if isinstance(review, dict) else None
        if (not run or package_hash not in run.get("review_packages", {})
                or not isinstance(review, dict) or review.get("review_id") in run.setdefault("review_ids", [])):
            raise WorkflowError("INVALID_EVENT", "review does not reference a stored package")
        package = run["review_packages"][package_hash]
        from .stored_records import require_package
        package = require_package(package)
        allowed_verdicts = ({"pass", "changes-requested", "human-decision-required", "blocked"}
                            if package.get("role") == "pr" else {"pass", "request-changes", "block"})
        if (review.get("role") != package.get("role") or review.get("verdict") not in allowed_verdicts
                or not all(isinstance(review.get(key), str) and review[key]
                           for key in ("review_id", "actor_id", "invocation_ref"))):
            raise WorkflowError("INVALID_EVENT", "review record has invalid role, verdict, or actor reference")
        if review['role'] == 'pr':
            from .pr_reviews import record_pr_review, reviewer_findings
            try:
                expected = record_pr_review(run, package_hash,
                    {'role': 'pr', 'actor_id': review['actor_id'],
                     'invocation_ref': review['invocation_ref'], 'tool_available': True},
                    {'package_hash': package_hash, 'verdict': review['verdict'],
                     'reviewed_files': review.get('reviewed_files'),
                     'findings': reviewer_findings(package, review.get('findings')), 'blockers': review.get('blockers', []),
                     **{k:review[k] for k in ('perspective','test_quality','test_oracles','risk_confirmation','closure_dispositions','protected_dispositions','diagnostic','model_invocation_id','reviewed_inputs','review_input_ref','finding_equivalences','finding_partitions','finding_dispositions') if k in review}})
            except ValueError as exc:
                raise WorkflowError('INVALID_EVENT', str(exc)) from exc
            # The content stamp is derived from retained proposals and compared whenever the record has it;
            # only a record without the field (written before it existed) tolerates its absence.
            if 'protected_content_hashes' not in review:
                expected = {k: v for k, v in expected.items() if k != 'protected_content_hashes'}
            if expected != review:
                raise WorkflowError('INVALID_EVENT', 'PR review record does not match validated report')
        if review.get('schema_version') == 2:
            from .reviews import validate_item_review_scope
            try:
                validate_item_review_scope(run,package,review)
            except ValueError as exc:
                raise WorkflowError('INVALID_EVENT',str(exc)) from exc
            if (package.get('schema_version') != 2 or review.get('item_attempt_token') != package.get('item_attempt_token')
                    or not isinstance(review.get('findings'),list)
                    or review.get('verdict') == 'request-changes' and not review['findings']):
                raise WorkflowError('INVALID_EVENT','Versioned item review requires scoped findings and current attempt.')
        from .review_policy import review_version
        if review_version(run) is not None:
            from .adversarial_reviews import validate_adversarial_review,adversarial_bindings,logical_scope
            if review['role']!='acceptance':validate_adversarial_review(run,package,review)
            else:
                from .adversarial_reviews import validate_acceptance_review
                validate_acceptance_review(run,package,review)
        if enforcement_version(run)==1:
            from .reviews import validate_review_contract
            try:validate_review_contract(run,review)
            except ValueError as exc:raise WorkflowError('INVALID_EVENT',str(exc)) from exc
        actors = run.setdefault("actors", {})
        reviewer_key = reviewer_actor_key(run, review["role"], review.get("perspective"))
        if (review.get("actor_id") in run.get("implementer_actors", []) or review.get("actor_id") == actors.get("implementer")
                or any(key != reviewer_key and actor == review.get("actor_id") for key, actor in actors.items())):
            raise WorkflowError("INVALID_EVENT", "reviewer actor is not independent for this role")
        require_reviewer_role_identity(run, review)
        actors[reviewer_key] = review["actor_id"]
        if review['role'] == 'pr' and sorted(review.get('reviewed_files', [])) != package.get('changed_files'):
            raise WorkflowError('INVALID_EVENT', 'PR review must cover every changed file')
        if review.get('schema_version') == 2 and review.get('verdict') == 'request-changes':
            from .reverification import invalidate_item_reviews
            run['items'][review['item_id']]['status']='pending'
            invalidate_item_reviews(run,review['item_id'])
        if enforcement_version(run) == 1 and (review['role'] in {'item','branch'} or review_version(run) is not None and review['role']=='pr'):
            from .review_enforcement import review_bindings_current
            if not review_bindings_current(run, package, live=False):
                raise WorkflowError('REVIEW_PACKAGE_STALE', 'Review policy, question or proof bindings changed.')
            from .oracle_acceptance import validate_oracle_acceptance
            approvals = validate_oracle_acceptance(run, package, review)
            if review.get('semantic_approvals') != approvals:
                raise WorkflowError('ORACLE_REVIEW_REQUIRED', 'Independent semantic approvals differ from the validated report.')
            for proof_id, approval in approvals.items():
                verifier = run.get('verifier_proofs', {}).get(proof_id)
                if not verifier:
                    raise WorkflowError('ORACLE_REVIEW_REQUIRED', 'Registered runtime verifier evidence required.')
                verifier.update(semantic_status='reviewed', semantic_review_id=review['review_id'], semantic_approval=approval)
        run.setdefault("reviews", {}).setdefault(review["role"], []).append(review)
        run["review_ids"].append(review["review_id"])
        if review_version(run) is not None and indexes_findings(review):
            from .adversarial_reviews import ingest_report_findings
            run.update(ingest_report_findings(run,review))
    elif kind == "review.adjudicated":
        run = data.setdefault("runs", {}).get(payload.get("run_id"))
        decision = payload.get("adjudication")
        if (not run or not isinstance(decision, dict) or decision.get("role") not in {"item", "branch", "acceptance"}
                or decision.get("decision") not in {"approve", "return", "reject"}
                or not all(isinstance(decision.get(key), str) and decision[key]
                           for key in ("id", "actor_id", "rationale", "cost_if_wrong"))
                or decision.get("id") in run.setdefault("adjudication_ids", [])):
            raise WorkflowError("INVALID_EVENT", "invalid review adjudication record")
        if decision.get("actor_id") in run.setdefault("actors", {}).values():
            raise WorkflowError("INVALID_EVENT", "adjudicator must be independent")
        role = decision["role"]
        limit = {"item": 4, "branch": 1, "acceptance": 1}[role]
        rounds = sum(review.get("verdict") == "request-changes" and
                     (role != "item" or review.get("item_id") == decision.get("item_id"))
                     for review in run.get("reviews", {}).get(role, []))
        if rounds < limit or role == "item" and not decision.get("item_id"):
            raise WorkflowError("INVALID_EVENT", "adjudication precedes the correction limit")
        run.setdefault("adjudications", []).append(decision)
        run["adjudication_ids"].append(decision["id"])
    elif kind == "run.item.amended":
        run = data.setdefault("runs", {}).get(payload.get("run_id"))
        amendment = payload.get("amendment")
        if (not run or run.get("active_attempt") or not isinstance(amendment, dict)
                or amendment.get("old_plan_hash") != hashlib.sha256(json.dumps(run.get("plan", {}), sort_keys=True,
                    ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()
                or not isinstance(payload.get("plan"), dict)):
            raise WorkflowError("INVALID_EVENT", "amendment is stale or an attempt is active")
        new_hash = hashlib.sha256(json.dumps(payload["plan"], sort_keys=True, ensure_ascii=False,
            separators=(",", ":")).encode()).hexdigest()
        replacement = amendment.get("replacement")
        if (amendment.get("new_plan_hash") != new_hash or not isinstance(replacement, dict)
                or replacement.get("id") != amendment.get("item_id") or replacement not in payload["plan"].get("work_items", [])):
            raise WorkflowError("INVALID_EVENT", "amendment does not bind the updated plan")
        if "approval_hash" in payload and not (isinstance(payload["approval_hash"], str) and payload["approval_hash"]):
            raise WorkflowError("INVALID_EVENT", "amendment approval_hash must be a non-empty string")
        run["plan"] = deepcopy(payload["plan"])
        run.setdefault("amendments", []).append({**amendment, **({"approval_hash": payload["approval_hash"]}
                                                                  if "approval_hash" in payload else {})})
        item_id = amendment["item_id"]
        if item_id not in run.get("items", {}):
            raise WorkflowError("INVALID_EVENT", "amendment references unknown item")
        run["items"][item_id]["status"] = "pending"
        from .clarifications import clear_question_staleness  # task 27i (IA1): no later answer undoes this
        for proof in run.get("verifier_proofs", {}).values():
            if proof.get("item_id") == item_id:
                proof["passed"] = False
                clear_question_staleness(proof)
        for reviews in run.get("reviews", {}).values():
            for review in reviews:
                review["fresh"] = False
                clear_question_staleness(review)
        for acceptance in run.get("acceptances", []):
            acceptance["fresh"] = False
    elif kind == "run.approval.recorded":
        # Authority was checked at the command entry point; the reducer only stores the record.
        run = data.setdefault("runs", {}).get(payload.get("run_id"))
        approval = payload.get("approval")
        if (not run or not isinstance(approval, dict) or not isinstance(approval.get("subject"), dict)
                or approval.get("kind") not in {"limit-override", "amend-item", "gate-change", "red-evidence-decision"}):
            raise WorkflowError("INVALID_EVENT", "invalid run approval event")
        from .human_approvals import approval_key
        run.setdefault("human_approvals", {})[approval_key(approval.get("kind"), approval["subject"])] = approval
    elif kind == "run.limit.overridden":
        # The accepted value was checked at the command entry point; replay never consults current settings.
        run = data.setdefault("runs", {}).get(payload.get("run_id"))
        if not run or not isinstance(payload.get("limit"), str) or type(payload.get("value")) is not int:
            raise WorkflowError("INVALID_EVENT", "invalid run limit override event")
        run.setdefault("limit_overrides", {})[payload["limit"]] = payload["value"]
    elif kind == "run.discarded":
        run = data.setdefault("runs", {}).get(payload.get("run_id"))
        if (not run or run.get("status") != "active" or not isinstance(payload.get("reason"), str)
                or not payload["reason"].strip() or not isinstance(payload.get("actor_id"), str)
                or not payload["actor_id"].strip()):
            raise WorkflowError("INVALID_EVENT", "invalid run discard event")
        if run.get("active_attempt"):
            active = run["active_attempt"]
            active["status"] = "abandoned"
            run["items"][active["item_id"]]["attempts"][-1]["status"] = "abandoned"
            run["active_attempt"] = None
        run["status"] = "discarded"
        run["discard_reason"] = payload["reason"].strip()
        run["discarded_by"] = payload["actor_id"]
    elif kind == "acceptance.recorded":
        run = data.setdefault("runs", {}).get(payload.get("run_id"))
        acceptance = payload.get("acceptance")
        if (not run or not isinstance(acceptance, dict) or acceptance.get("run_id") != run.get("id")
                or not any(review.get("package_hash") == acceptance.get("package_hash")
                           and review.get("role") == "acceptance" and review.get("verdict") == "pass"
                           and review.get("fresh", True) for review in run.get("reviews", {}).get("acceptance", []))):
            raise WorkflowError("INVALID_EVENT", "acceptance lacks a fresh independent review")
        required = {rid for item in run.get("plan", {}).get("work_items", []) for rid in item.get("requirement_ids", [])}
        values = acceptance.get("requirements", [])
        if (not isinstance(values, list) or {value.get("id") for value in values if isinstance(value, dict)} != required
                or len(values) != len(required) or acceptance.get("complete") is not all(value.get("verdict") == "MET" for value in values)):
            raise WorkflowError("INVALID_EVENT", "acceptance does not cover every requirement consistently")
        from .gates import acceptance_identity
        if enforcement_version(run) is not None:
            from .protection_receipts import validate_receipts
            from .gates import gate_status
            if acceptance.get('schema_version') != 2 or acceptance.get('source_identity') != run.get('source_identity'):
                raise WorkflowError('INVALID_EVENT', 'Versioned current-source protected acceptance required.')
            validate_receipts(run, acceptance.get('protection_receipts'))
            gates = gate_status(run, live=False)
            if (gates.get('underlying_stage', gates.get('stage')) not in {'acceptance', 'hardening', 'delivery'}
                    or gates.get('blocking_findings') or gates.get('unverified_items')):
                raise WorkflowError('INVALID_EVENT', 'Current durable proof and independent review prerequisites required.')
            for item in run.get('plan', {}).get('work_items', []):
                if item.get('kind') != 'code': continue
                from .gates import _required_proof
                verifier = _required_proof(run, item, live=False)
                evidence = run.get('verification_proofs', {}).get(verifier.get('evidence_id'), {}) if verifier else {}
                if evidence.get('protection_receipts') != acceptance['protection_receipts']:
                    raise WorkflowError('INVALID_EVENT', 'Acceptance must bind the executed protected context for every code proof.')
        if acceptance.get("acceptance_hash") != acceptance_identity(acceptance):
            raise WorkflowError("INVALID_EVENT", "acceptance hash is invalid")
        prior_met = {entry["id"] for value in run.get("acceptances", []) for entry in value.get("requirements", [])
                     if entry.get("verdict") == "MET"}
        current = {entry.get("id"): entry.get("verdict") for entry in acceptance.get("requirements", [])}
        if any(current.get(requirement) != "MET" for requirement in prior_met):
            raise WorkflowError("INVALID_EVENT", "acceptance regresses an already accepted requirement")
        run.setdefault("acceptances", []).append(acceptance)
    elif kind == "finding.parked":
        run = data.setdefault("runs", {}).get(payload.get("run_id"))
        ruling = payload.get("ruling")
        finding = next((value for value in run.get("unresolved_findings", []) if value.get("id") == payload.get("finding_id")), None) if run else None
        if not finding or not isinstance(ruling, dict) or not all(isinstance(ruling.get(key), str) and ruling[key]
                for key in ("actor_id", "why", "cost_if_wrong")):
            raise WorkflowError("INVALID_EVENT", "invalid finding parking ruling")
        finding.update({"status": "parked", "ruling": ruling})
    elif kind == "finding.resolved":
        run = data.setdefault("runs", {}).get(payload.get("run_id"))
        resolution = payload.get("resolution")
        finding = next((value for value in run.get("unresolved_findings", []) if value.get("id") == payload.get("finding_id")), None) if run else None
        if (not finding or not isinstance(resolution, dict)
                or not all(isinstance(resolution.get(key), str) and resolution[key]
                           for key in ("actor_id", "why"))
                or not isinstance(resolution.get("evidence_refs"), list) or not resolution["evidence_refs"]):
            raise WorkflowError("INVALID_EVENT", "invalid finding resolution evidence")
        finding.update({"status": "resolved", "resolution": resolution})
    elif kind == "finding.waived":
        run = data.setdefault("runs", {}).get(payload.get("run_id"))
        authorization = payload.get("authorization")
        finding = next((value for value in run.get("unresolved_findings", []) if value.get("id") == payload.get("finding_id")), None) if run else None
        if (not finding or not isinstance(authorization, dict) or authorization.get("approved") is not True
                or authorization.get("run_id") != payload.get("run_id")
                or authorization.get("finding_id") != payload.get("finding_id") or not authorization.get("scope")):
            raise WorkflowError("INVALID_EVENT", "finding waiver lacks explicit scoped authorization")
        from .finding_closure import validate_waiver, validate_waiver_authority
        validate_waiver(run, finding)
        if not replay:
            validate_waiver_authority(run, finding, authorization)
        finding.update({"status": "waived", "waiver": authorization})
    elif kind == "delivery.recorded":
        run = data.setdefault("runs", {}).get(payload.get("run_id"))
        delivery = payload.get("delivery")
        if (not run or run.get("status") != "active" or run.get("delivery") is not None
                or not isinstance(delivery, dict) or not isinstance(delivery.get("manifest_hash"), str)
                or not isinstance(delivery.get("actor_id"), str) or not delivery["actor_id"]
                or delivery.get("outcome") not in {"local-merge", "pull-request", "retained-branch"}
                or not isinstance(delivery.get("actual_result"), dict)
                or not delivery.get("verification", {}).get("passed")):
            raise WorkflowError("INVALID_EVENT", "invalid or duplicate delivery terminal record")
        authorization = delivery["actual_result"].get("authorization", {})
        if (authorization.get("approved") is not True or authorization.get("manifest_hash") != delivery.get("manifest_hash")
                or authorization.get("action") != "delivery." + delivery.get("outcome")
                or delivery["actual_result"].get("outcome") != delivery.get("outcome")):
            raise WorkflowError("INVALID_EVENT", "delivery authorization does not bind its terminal outcome")
        manifest = delivery.get("manifest")
        if (not isinstance(manifest, dict) or manifest.get("run_id") != run.get("id")
                or hashlib.sha256(json.dumps(manifest, sort_keys=True, ensure_ascii=False,
                    separators=(",", ":")).encode()).hexdigest() != delivery.get("manifest_hash")
                or manifest.get("outcome") != delivery.get("outcome")):
            raise WorkflowError("INVALID_EVENT", "delivery manifest digest or outcome is invalid")
        verification = delivery.get("verification", {})
        if not isinstance(verification, dict):
            raise WorkflowError("INVALID_EVENT", "delivery verification record is malformed")
        if (verification.get("manifest_hash") != delivery.get("manifest_hash")
                or verification.get("repository_fingerprints") != manifest.get("repositories")
                or verification.get("acceptance_hash") != manifest.get("acceptance_hash")):
            raise WorkflowError("INVALID_EVENT", "delivery verification is not bound to its manifest")
        heads = delivery["actual_result"].get("repository_heads", {})
        repositories = manifest.get("repositories", {})
        if not isinstance(heads, dict) or set(heads) != set(repositories):
            raise WorkflowError("INVALID_EVENT", "delivery result does not cover all repositories")
        if delivery["outcome"] in {"retained-branch", "pull-request"} and any(
                heads[repo_id] != value.get("head") for repo_id, value in repositories.items()):
            raise WorkflowError("INVALID_EVENT", "delivery result changed a source branch head")
        if delivery["outcome"] == "local-merge":
            merges = delivery["actual_result"].get("merge_commits", {})
            if (not isinstance(merges, dict) or merges != heads
                    or any(not isinstance(value, str) or not value for value in heads.values())):
                raise WorkflowError("INVALID_EVENT", "delivery merge commits do not match resulting heads")
        if delivery["outcome"] == "pull-request":
            request = delivery["actual_result"].get("pull_request")
            if not isinstance(request, dict) or not isinstance(request.get("id"), str) or not request["id"]:
                raise WorkflowError("INVALID_EVENT", "pull-request record lacks a provider request ID")
        acceptance = next((value for value in reversed(run.get("acceptances", []))
                           if value.get("complete") is True and value.get("fresh", True)), None)
        if not acceptance or acceptance.get("acceptance_hash") != delivery.get("verification", {}).get("acceptance_hash"):
            raise WorkflowError("INVALID_EVENT", "delivery does not bind current requirement acceptance")
        from .gates import gate_status
        from .delivery import _delivery_gate_open
        if not _delivery_gate_open(run, live=False):
            raise WorkflowError("INVALID_EVENT", "delivery gate is not open")
        from .journal_domains import migration_delivery_guard
        migration_delivery_guard(data, run['id'], delivery['manifest']['repositories'])
        if run.get('migration_increment_id'):
            data['migration'].setdefault('deliveries', {})[run['migration_increment_id']] = {
                'run_id': run['id'], 'manifest_hash': delivery['manifest_hash']}
        run["status"] = "delivered"
        run["delivery"] = delivery
        run["unavailable_gates"] = [gate for gate in run.get("unavailable_gates", []) if gate != "delivery"]
    else:
        data.update(payload)


def _validate_event_shape(event: dict) -> None:
    kind, payload = event["kind"], event["payload"]
    requirements = {
        "run.started": isinstance(payload.get("run"), dict) and bool(payload["run"].get("id")),
        'run.reverification.started': (isinstance(payload.get('run_id'),str) and isinstance(payload.get('attempt'),dict)
                                       and isinstance(payload.get('prior_token'),str)),
        "run.attempt.issued": (isinstance(payload.get("run_id"), str)
                               and isinstance(payload.get("attempt"), dict)),
        "run.attempt.abandoned": (isinstance(payload.get("run_id"), str)
                                   and isinstance(payload.get("token"), str)),
        "run.result.recorded": (isinstance(payload.get("run_id"), str)
                                and isinstance(payload.get("token"), str)
                                and isinstance(payload.get("result"), dict)
                                and isinstance(payload.get("verified"), bool)),
        "verification.recorded": _valid_verification_event(payload),
        "authorization.recorded": isinstance(payload.get("run_id"), str) and isinstance(payload.get("authorization"), dict),
        "test.change.proposed": isinstance(payload.get("run_id"), str) and isinstance(payload.get("proposal"), dict),
        "test.change.approved": (isinstance(payload.get("run_id"), str)
                                  and isinstance(payload.get("proposal_id"), str)
                                  and isinstance(payload.get("approval"), dict)),
        "test.change.applying": isinstance(payload.get("run_id"), str) and isinstance(payload.get("proposal_id"), str),
        "test.change.applied": (isinstance(payload.get("run_id"), str)
                                 and isinstance(payload.get("proposal_id"), str)
                                 and isinstance(payload.get("after_hashes"), dict)),
        "verification.typed.recorded": (isinstance(payload.get("run_id"), str)
                                         and isinstance(payload.get("proof"), dict)
                                         and payload["proof"].get("passed") is True),
        "review.package.prepared": isinstance(payload.get("run_id"), str) and isinstance(payload.get("package"), dict),
        "spec.approved": (isinstance(payload.get("approval"), dict)
                          and isinstance(payload["approval"].get("actor_id"), str)
                          and bool(payload["approval"]["actor_id"].strip())),
        "review.recorded": (isinstance(payload.get("run_id"), str) and isinstance(payload.get("review"), dict)
                            and isinstance(payload["review"].get("package_hash"), str)),
        "review.adjudicated": (isinstance(payload.get("run_id"), str)
                               and isinstance(payload.get("adjudication"), dict)),
        "run.item.amended": (isinstance(payload.get("run_id"), str) and isinstance(payload.get("plan"), dict)
                             and isinstance(payload.get("amendment"), dict)),
        "run.discarded": (isinstance(payload.get("run_id"), str) and isinstance(payload.get("reason"), str)
                           and isinstance(payload.get("actor_id"), str)),
        "run.approval.recorded": isinstance(payload.get("run_id"), str) and isinstance(payload.get("approval"), dict),
        "run.limit.overridden": (isinstance(payload.get("run_id"), str) and isinstance(payload.get("limit"), str)
                                 and type(payload.get("value")) is int),
        "acceptance.recorded": isinstance(payload.get("run_id"), str) and isinstance(payload.get("acceptance"), dict),
        "finding.parked": (isinstance(payload.get("run_id"), str) and isinstance(payload.get("finding_id"), str)
                           and isinstance(payload.get("ruling"), dict)),
        "finding.resolved": (isinstance(payload.get("run_id"), str) and isinstance(payload.get("finding_id"), str)
                             and isinstance(payload.get("resolution"), dict)),
        "finding.waived": (isinstance(payload.get("run_id"), str) and isinstance(payload.get("finding_id"), str)
                           and isinstance(payload.get("authorization"), dict)),
        "delivery.recorded": (isinstance(payload.get("run_id"), str) and isinstance(payload.get("delivery"), dict)),
    }
    if kind in requirements and not requirements[kind]:
        raise WorkflowError("INVALID_EVENT", f"invalid payload shape for {kind}")


def _valid_verification_event(payload: dict) -> bool:
    proof = payload.get("proof")
    if not isinstance(payload.get("run_id"), str) or not isinstance(proof, dict):
        return False
    required_strings = ("id", "kind", "phase", "run_id", "item_id", "token", "repo_id", "started_at",
                        "finished_at", "repository_head", "worktree_digest", "stdout_ref", "stderr_ref")
    if any(not isinstance(proof.get(key), str) or not proof[key] for key in required_strings):
        return False
    if (proof.get("phase") not in {"RED", "GREEN"} or proof.get("passed") is not True
            or proof.get("run_id") != payload["run_id"] or type(proof.get("exit_code")) is not int
            or not isinstance(proof.get("argv"), list) or not proof["argv"]
            or any(not isinstance(arg, str) for arg in proof["argv"])):
        return False
    for field in ("test_hashes",):
        hashes = proof.get(field)
        if (not isinstance(hashes, dict) or not hashes
                or any(not isinstance(key, str) or not isinstance(value, str) or len(value) != 64
                       or any(char not in "0123456789abcdef" for char in value) for key, value in hashes.items())):
            return False
    outcomes = proof.get("target_outcomes")
    if not isinstance(outcomes, dict) or not outcomes or any(not isinstance(key, str)
            or not isinstance(value, str) or value not in {"passed", "failed", "skipped", "error"}
            for key, value in outcomes.items()):
        return False
    return proof.get("phase") != "GREEN" or all(value == "passed" for value in outcomes.values())


def _read_journal(root: Path) -> tuple[dict, list[str]]:
    from .issue_replay_recovery import historical_context
    with historical_context(root):
        return _read_journal_body(root)


def _read_journal_body(root: Path) -> tuple[dict, list[str]]:
    state = _empty()
    events = root / "events"
    if not events.exists():
        return state, []
    if not events.is_dir():
        raise WorkflowError("CORRUPT_STATE", "events path is not a directory")
    ignored = sorted(p.name for p in events.iterdir() if p.name.endswith(".tmp"))
    paths = sorted(events.glob("[0-9]*.json"))
    for expected, path in enumerate(paths, 1):
        try:
            event = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise WorkflowError("CORRUPT_STATE", f"cannot read event {path.name}: {exc}") from exc
        if not isinstance(event, dict):
            raise WorkflowError("CORRUPT_STATE", f"event {path.name} must be an object")
        if event.get("schema_version") != STATE_SCHEMA_VERSION:
            raise WorkflowError("UNSUPPORTED_SCHEMA", f"event {path.name} has unsupported schema")
        if event.get("sequence") != expected or path.name != f"{expected:08d}.json":
            raise WorkflowError("CORRUPT_STATE", f"event sequence gap or filename mismatch at {path.name}")
        operation_id, kind, payload = event.get("operation_id"), event.get("kind"), event.get("payload")
        if not isinstance(operation_id, str) or not operation_id or not isinstance(kind, str) or not kind or not isinstance(payload, dict):
            raise WorkflowError("CORRUPT_STATE", f"event {path.name} has invalid required fields")
        if operation_id in state["operations"]:
            raise WorkflowError("CORRUPT_STATE", f"duplicate operation ID {operation_id}")
        try:
            _apply_event(state, event, replay=True)
        except WorkflowError as exc:
            if exc.code == 'ISSUE_POLICY_SELECTION_REQUIRED': raise
            raise WorkflowError("CORRUPT_STATE", f"event {path.name} is invalid: {exc.message}") from exc
        state["version"] = expected
        state["operations"][operation_id] = event
    return state, ignored


def read_state(root: Path) -> dict:
    """Replay committed events; incomplete temporary files are never committed."""
    from .storage_format import detect_layout
    layout = detect_layout(root)
    if layout['layout'] == 'v2':
        from .sqlite_store import read_state as read_v2
        return read_v2(root)
    if layout['layout'] == 'incomplete':
        raise WorkflowError('MAINTENANCE_RECOVERY_REQUIRED', 'Resume the incomplete storage intent before work.')
    state, ignored = _read_journal(Path(root))
    state["recovery"] = {"ignored_temporary_files": ignored}
    return state


@contextmanager
def _exclusive(root: Path) -> Iterator[None]:
    root=Path(root).resolve();key=(os.getpid(),threading.get_ident(),str(root))
    if key in HELD_ROOTS.get():
        yield
        return
    root.mkdir(parents=True, exist_ok=True)
    with (root / ".lock").open("a+") as handle:
        with exclusive_file(handle):
            token=HELD_ROOTS.set(HELD_ROOTS.get() | {key})
            try:yield
            finally:HELD_ROOTS.reset(token)


def _atomic_json(path: Path, value: dict) -> None:
    fd, name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(value, handle, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(name, path)
        sync_directory(path.parent)
    except BaseException:
        try:
            os.unlink(name)
        except FileNotFoundError:
            pass
        raise


def transact(root: Path, expected_version: int, operation_id: str, event: dict, *, precommit=None) -> dict:
    result=_transact_once(root,expected_version,operation_id,event,precommit=precommit)
    committed=JOURNAL_COMMITS.get()
    if committed is not None and not result['replayed']:committed.append(operation_id)
    if not result['replayed'] and result['event']['kind'] in {'delivery.recorded','run.discarded','domain.pr.delivered'}:
        from .storage_maintenance import post_terminal
        post_terminal(root,result['event'],committed_data=result['state']['data'])
    return result


def _transact_once(root: Path, expected_version: int, operation_id: str, event: dict, *, precommit=None) -> dict:
    """Append one idempotent event if the caller's state version is current."""
    root = Path(root)
    if not isinstance(operation_id, str) or not operation_id:
        raise WorkflowError("INVALID_OPERATION_ID", "operation_id must be non-empty")
    if not isinstance(event, dict) or not isinstance(event.get("kind"), str) or not event.get("kind") or not isinstance(event.get("payload"), dict):
        raise WorkflowError("INVALID_EVENT", "event requires a non-empty kind and object payload")
    _validate_event_shape(event)
    with _exclusive(root):
        from .storage_format import detect_layout
        layout = detect_layout(root)
        if layout['layout']=='uninitialized':
            from .sqlite_store import initialize_store
            initialize_store(root,operation_id=operation_id)
            layout=detect_layout(root)
        if layout['layout'] == 'v2':
            from .sqlite_store import _transact_locked
            return _transact_locked(root, expected_version, operation_id, event, precommit=precommit)
        if layout['layout'] == 'incomplete':
            raise WorkflowError('MAINTENANCE_RECOVERY_REQUIRED', 'Resume the incomplete storage intent before work.')
        state, _ = _read_journal(root)
        _guard_transaction(state, event)
        from .storage_audit import operation_reserved
        if operation_reserved(root,operation_id):raise WorkflowError('OPERATION_CONFLICT','Operation ID belongs to physical maintenance.')
        previous = state["operations"].get(operation_id)
        if previous is not None:
            from .operation_integrity import verify_review_replay
            verify_review_replay(previous, event, operation_id)
            return {"state": state, "event": previous, "replayed": True}
        if expected_version != state["version"]:
            raise WorkflowError("STALE_STATE", f"expected state version {expected_version}, current version is {state['version']}")
        _guard_enforcement_transaction(state,event,root)
        if precommit is not None:precommit(state)
        _guard_spec_approval(state, event)
        committed = {
            "schema_version": STATE_SCHEMA_VERSION,
            "sequence": state["version"] + 1,
            "operation_id": operation_id,
            "kind": event["kind"],
            "payload": event["payload"],
        }
        guard = HOST_CONTEXT.get()
        if guard: committed["host_binding"] = {key:guard[key] for key in ("binding_id","revision")}
        journal = root / "events"
        journal.mkdir(parents=True, exist_ok=True)
        event_path = journal / f"{committed['sequence']:08d}.json"
        if event_path.exists():
            raise WorkflowError("CORRUPT_STATE", f"unexpected existing event {event_path.name}")
        projected = deepcopy(state)
        _apply_event(projected, committed)
        _atomic_json(event_path, committed)
        state["data"] = projected["data"]
        state["version"] = committed["sequence"]
        state["operations"][operation_id] = committed
        state["recovery"] = {"ignored_temporary_files": []}
        _atomic_json(root / "state.json", {k: v for k, v in state.items() if k not in {"recovery", "operations"}})
        return {"state": state, "event": committed, "replayed": False}


def _guard_fresh_markers(data: dict, event: dict) -> None:
    """Legacy authority shapes are for replay only. Committed events without the current marker
    still reduce as before (reducers, full verify and projection rebuilds never call this guard);
    fresh appends must carry it."""
    kind, payload = event['kind'], event['payload']
    if kind == 'review.package.prepared':
        from .pr_reviews import require_enveloped_pr_package
        require_enveloped_pr_package(payload.get('package'))
    elif kind == 'review.recorded':
        review = payload.get('review')
        run = data.get('runs', {}).get(payload.get('run_id'))
        package = (run.get('review_packages', {}).get(review.get('package_hash'))
                   if isinstance(run, dict) and isinstance(review, dict) else None)
        if package is not None:
            from .pr_reviews import require_enveloped_pr_package
            require_enveloped_pr_package(package, reporting=True)
    elif kind == 'domain.harden.configure':
        _require_gate_runners(data, payload.get('request'))
    elif kind == 'domain.enforcement.propose-protected-change':
        record = payload.get('request', {}).get('record')
        if isinstance(record, dict) and record.get('proposal_version') != 2:
            # Unversioned journal proposals replay last-writer-wins; a fresh one would erase membership.
            raise WorkflowError('PROPOSAL_VERSION_REQUIRED',
                'New protected-change proposals must carry proposal_version 2; use enforcement propose-protected-change.')


def gate_runner_complete(runner) -> bool:
    """A recorded gate runner identity names the resolved path and its sha256 (both non-empty)."""
    return isinstance(runner, dict) and all(isinstance(runner.get(f), str) and runner[f] for f in ('which', 'sha256'))


def unresolved_gate_runner(identifier, command, reason='does not resolve to a readable executable') -> WorkflowError:
    return WorkflowError('GATE_RUNNER_UNRESOLVED',
        f'Gate {identifier}: command {command[0]!r} {reason}, so it has no runner identity (which, sha256) to check '
        'at run time. Make the command resolvable (install it, or fix the repository path, PATH or env_allow) '
        'and re-run harden configure, which records it.', {'gate_id': identifier, 'command': command})


def _require_gate_runners(data: dict, request) -> None:
    """A fresh gate configuration records each runner's identity; one committed without it still replays and runs.

    Gates whose shape the reducer refuses anyway (unregistered repository, invalid argv) are left to it."""
    gates = request.get('gates') if isinstance(request, dict) else None
    for identifier, config in (gates.items() if isinstance(gates, dict) else ()):
        if not isinstance(config, dict):
            continue
        command, repo_id = config.get('command'), config.get('repo_id')
        if (isinstance(repo_id, str) and repo_id in data.get('repositories', {}) and isinstance(command, list) and command
                and all(isinstance(a, str) for a in command) and not gate_runner_complete(config.get('runner'))):
            raise unresolved_gate_runner(identifier, command, 'has no complete runner in this configuration')


def _guard_enforcement_transaction(state: dict, event: dict, root=None) -> None:
    if (not isinstance(event, dict) or not isinstance(event.get('kind'), str)
            or not event['kind'].strip() or not isinstance(event.get('payload'), dict)):
        raise WorkflowError('INVALID_EVENT', 'Event kind and object payload are required.')
    if event['kind'].startswith('domain.'):
        if set(event['payload']) != {'request'}:
            raise WorkflowError('INVALID_EVENT', 'domain event requires a request')
        if not isinstance(event['payload']['request'], dict):
            raise WorkflowError('INVALID_EVENT', 'request must be an object')
    _guard_fresh_markers(state['data'], event)
    from .review_evidence import event_request, verify_event_evidence
    verify_event_evidence(root,state['data'],event)
    if event['kind']=='domain.issues.start' and event['payload'].get('request',{}).get('intent')=='build':
        from .issue_run_contracts import validate_run_contract
        validate_run_contract(event['payload']['request'].get('run_contract'))
    if event['kind']=='run.started':
        from .review_policy import require_review_policy
        require_review_policy(event['payload'].get('run',{}))
        from .action_policy import enforcement_version
        if enforcement_version(event['payload'].get('run',{})) != 1:
            raise WorkflowError('REVIEW_POLICY_BLOCKED','New review policy requires shared enforcement.')
    request=event_request(event)
    from .action_policy import enforcement_version
    run=state['data'].get('runs',{}).get(request.get('run_id'),{})
    if event['kind']=='domain.host.native-abort':
        binding=state['data'].get('host_bindings',{}).get(request.get('binding_id'),{})
        owner=state['data'].get('runs',{}).get(binding.get('run_id'),{}).get('effects',{}).get(request.get('invocation_id'),{})
        if owner.get('owner_pid')!=os.getpid():
            raise WorkflowError('EXECUTION_OWNER_MISMATCH','Only the actual prelaunch coordinator may abort its reservation.')
    if event['kind']=='domain.host.native-reconcile':
        from .enforcement_recovery import NATIVE_RECOVERY_LEASE
        from .process_liveness import process_alive
        binding=state['data'].get('host_bindings',{}).get(request.get('binding_id'),{})
        run=state['data'].get('runs',{}).get(binding.get('run_id'),{})
        identifier=request.get('invocation_id');effect=run.get('effects',{}).get(identifier,{})
        native=run.get('native_invocations',{}).get(identifier,{})
        owner=native.get('launcher_pid',effect.get('owner_pid'))
        key=hashlib.sha256((str(binding.get('run_id'))+':'+str(identifier)).encode()).hexdigest()
        if (type(owner) is not int or process_alive(owner) is not False
                or NATIVE_RECOVERY_LEASE.get()!=(binding.get('run_id'),identifier,key)):
            raise WorkflowError('WORKER_RECONCILIATION_REQUIRED','Actual absent coordinator and adapter-held native recovery lease required.')
    if enforcement_version(run) is not None:
        kind=event['kind'];record=request.get('record',{})
        if kind.startswith('domain.repair.orchestration-'):
            from .review_driver import guard as driver_guard
            driver_guard(Path(root) if root is not None else Path('.'),run,kind.removeprefix('domain.repair.orchestration-'),record)
        if kind=='domain.enforcement.test-extension':
            from .test_extensions import guard_extension
            guard_extension(run,record)
        if kind.startswith('domain.enforcement.'):
            from .finding_index import guard_live_finding
            guard_live_finding(run,kind.removeprefix('domain.enforcement.'),record,control_root=root)
        if kind=='domain.enforcement.tool-reconcile':
            from .process_liveness import process_alive
            owner=run.get('active_executions',{}).get(record.get('item_id'),{})
            if not owner.get('owner_pid') or process_alive(owner['owner_pid']) is not False:
                raise WorkflowError('EXECUTION_OWNER_MISMATCH','Coordinator must be absent before recovery.')
        if kind=='domain.enforcement.tool-claim' and record.get('owner_pid')!=os.getpid():
            raise WorkflowError('EXECUTION_OWNER_MISMATCH','Live tool claim must identify its actual coordinator.')
        if kind in {'domain.harden.started','domain.harden.record'}:
            from .review_policy import review_version
            if review_version(run)==1:
                owner=run.get('active_executions',{}).get('gate:'+str(request.get('gate_id')),{})
                from .tool_execution import CURRENT_TOOL
                context=CURRENT_TOOL.get()
                if owner.get('owner_pid')!=os.getpid() or not context or context['id']!=owner.get('id'):
                    raise WorkflowError('EXECUTION_OWNER_MISMATCH','Only the live configured-check producer can record execution/proof.')
        if kind in {'domain.enforcement.tool-finish','verification.recorded','verification.typed.recorded'}:
            item_id=record.get('item_id') if kind.startswith('domain.') else request.get('proof',{}).get('item_id')
            owner=run.get('active_executions',{}).get(item_id,{})
            if owner.get('owner_pid')!=os.getpid():
                raise WorkflowError('EXECUTION_OWNER_MISMATCH','Only the actual coordinator can record tool completion/proof; other processes require observed recovery.')

    guard=HOST_CONTEXT.get()
    if guard and event['kind']=='domain.enforcement.probe-transition':
        from .hosts import validate_binding,require
        from .effect_dispatch import binding_owner
        binding=validate_binding(state['data'],guard['binding_id'],guard['revision'])
        if binding['role']!='implementer':
            effect=state['data']['runs'][binding['run_id']].get('effects',{}).get(request.get('record',{}).get('effect_id'),{})
            require(effect.get('effect_kind')=='probe' and effect.get('owner_binding')==binding_owner(binding),
                    'Reviewer can only record its own validation probe.')


def _guard_transaction(state: dict, event: dict) -> None:
    guard = HOST_CONTEXT.get()
    if guard:
        from .hosts import validate_binding, require
        binding = validate_binding(state['data'],guard['binding_id'],guard['revision'])
        if guard.get('release'):
            from .releases import release_descriptor, check_release
            parity = check_release(binding['release'],release_descriptor(),1,binding=binding)
            if parity['status'] != 'allow':
                raise WorkflowError('RELEASE_MISMATCH', 'Installed helper differs from attached release; reload and refresh. ' + parity['message'], parity)
        from .review_evidence import event_request
        request = event_request(event)
        if binding['role'] != 'implementer':
            require(event['kind'] in {'review.package.prepared','review.recorded','domain.host.detach','domain.host.task-bind','domain.host.model-receipt','domain.host.model-interrupt','domain.host.native-start','domain.host.native-finish','domain.host.native-reconcile','domain.host.native-abort','domain.host.backend-repin','domain.enforcement.claim','domain.enforcement.probe-transition'}, 'Reviewer binding cannot mutate implementation.')
            if event['kind'] == 'domain.enforcement.claim':
                from .effect_dispatch import binding_owner
                record = request.get('record', {})
                scope = {'item_id': binding['item_id']} if binding.get('item_id') else {}
                require(record.get('owner_binding') == binding_owner(binding)
                        and record.get('action_scope') == scope
                        and (record.get('scope') == 'review:' + binding['role'] + ':' + str(binding.get('package_hash', ''))
                             or record.get('effect_kind') == 'probe' and record.get('scope') == 'probe:' + binding['binding_id']),
                        'Reviewer reservation must match its exact attachment, package and item scope.')
            if event['kind'] == 'review.recorded':
                review=request.get('review', {})
                require(review.get('actor_id') == binding['actor_id'] and review.get('package_hash') == binding.get('package_hash'), 'Assessment must match reviewer attachment.')
                require(review.get('role') == binding['role'].removesuffix('-reviewer'), 'Assessment role must match reviewer attachment.')
                if binding['role'] == 'item-reviewer':require(review.get('item_id') == binding.get('item_id'), 'Assessment item must match reviewer attachment.')
            if event['kind'] == 'review.package.prepared':
                package=request.get('package',{})
                require(package.get('role') == binding['role'].removesuffix('-reviewer') and package.get('package_hash') == binding.get('package_hash'), 'Reviewer cannot replace attached review package.')
        run_id = request.get('run_id')
        require(not run_id or run_id == binding['run_id'], 'Mutation belongs to another attached run.')
    preflight=LIVE_TRANSFER.get()
    if preflight:preflight()


def _guard_spec_approval(state: dict, event: dict) -> None:
    if event["kind"] == "spec.approved" and state["data"].get("spec_pair"):
        from .repo_specs import assert_repo_spec_approval
        from .specs import require_mermaid_diagram
        pair = state["data"]["spec_pair"]
        registered = state["data"].get("repositories", {}).get(pair["repo_id"])
        if not registered:
            raise WorkflowError("REPO_NOT_FOUND", "specification repository is no longer registered")
        current_spec = assert_repo_spec_approval(Path(registered["location"]), pair)["spec"]
        prior = state["data"].get("approval") or {}
        if prior.get("content_hash") != pair["content_hash"]:
            require_mermaid_diagram(current_spec)
        approval = event["payload"]["approval"]
        if any(approval.get(key) != value for key, value in pair.items()) or approval.get("confirmed") is not True:
            raise WorkflowError("SPEC_APPROVAL_STALE", "approval must bind the repository specification receipt")
