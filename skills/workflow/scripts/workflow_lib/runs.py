"""Resumable work attempts with one-shot, state-version-bound tokens."""

from __future__ import annotations

from copy import deepcopy
from secrets import token_hex

from .plans import ready_items, validate_plan
from .context import context_sources_hash
from .specs import content_hash
from .store import WorkflowError

UNAVAILABLE_GATES = ["hardening", "delivery"]


def start_run(state: dict, run_id: str, plan: dict) -> dict:
    from .issue_run_contracts import current_run_contract
    return {**historical_run_base(state, run_id, plan),
            **{k: v for k, v in current_run_contract().items() if k != 'schema_version'}}


def historical_run_base(state: dict, run_id: str, plan: dict) -> dict:
    if state.get("context") and (state.get("resolved_context") is None
            or state.get("resolved_context_source_hash") != context_sources_hash(state["context"])):
        raise WorkflowError("CONTEXT_NOT_RESOLVED", "resolve the changed context before starting a run")
    if not isinstance(run_id, str) or not run_id:
        raise WorkflowError("INVALID_RUN_ID", "run_id must be non-empty")
    if state.get("plan") != plan or not state.get("plan_validation", {}).get("valid"):
        raise WorkflowError("PLAN_NOT_VALIDATED", "run requires the currently stored validated plan")
    if state.get("plan_validation", {}).get("spec_hash") != plan.get("spec_hash"):
        raise WorkflowError("PLAN_STALE", "plan validation does not match the plan specification hash")
    governing_digest = state.get('governing_input_receipt', {}).get('effective_digest')
    if state.get('governing_reassessment_required') or state.get('plan_validation', {}).get('governing_digest') != governing_digest:
        raise WorkflowError('GOVERNING_REASSESSMENT_REQUIRED', 'revalidate the plan against current governing inputs')
    specification, approval = state.get("spec"), state.get("approval")
    if (specification is None or not approval or approval.get("confirmed") is not True
            or approval.get("content_hash") != content_hash(specification)
            or content_hash(specification) != plan.get("spec_hash")):
        raise WorkflowError("PLAN_STALE", "run requires a plan matching the currently approved specification")
    validate_plan({**specification, "approval": approval}, plan)
    if run_id in state.get("runs", {}):
        raise WorkflowError("RUN_ALREADY_EXISTS", f"run {run_id} already exists")
    return {
        "id": run_id,
        "status": "active",
        "plan": deepcopy(plan),
        "governing_digest": governing_digest,
        "repositories": deepcopy(state.get("repositories", {})),
        "host_protocol_version": 1,
        "state_version": 0,
        "items": {item["id"]: {"status": "pending", "attempts": []} for item in plan["work_items"]},
        "active_attempt": None,
        "repair_policy": {"enabled": False},
        "repair_cycles": [],
        "verifier_proofs": {},
        "verification_proofs": {},
        "context": deepcopy(state.get("resolved_context", {})),
        "artifacts": deepcopy(state.get("artifacts", plan.get("artifacts", {}))),
        "authorization_scope": deepcopy(state.get("authorization_scope", {})),
        "unresolved_findings": deepcopy(state.get("unresolved_findings", [])),
        "available_gates": ["context", "specification", "planning", "build", "review", "acceptance"],
        "unavailable_gates": list(UNAVAILABLE_GATES),
    }


def _next_review_scope(run: dict) -> dict:
    """The first review scope still to be done once every item is complete: an item without a complete review, else the
    branch, else acceptance. Read-only; a run without review policy is judged by its recorded passing reviews."""
    items = [row.get("id") for row in run.get("plan", {}).get("work_items", []) if isinstance(row, dict)]
    try:
        from .review_policy import review_version
        if review_version(run) is not None:
            from .adversarial_reviews import review_coverage
            for item in items:
                if not review_coverage(run, "item", item)["complete"]:
                    return {"role": "item", "item_id": item}
            return {"role": "branch"} if not review_coverage(run, "branch")["complete"] else {"role": "acceptance"}
    except WorkflowError:  # round 1 (M6): a review policy that cannot be read; any other error surfaces
        return {"role": "branch"}
    reviews = run.get("reviews", {}) if isinstance(run.get("reviews"), dict) else {}
    passed = lambda row: isinstance(row, dict) and row.get("verdict") == "pass" and row.get("fresh") is not False
    for item in items:
        if not any(passed(row) and row.get("item_id") == item for row in reviews.get("item", []) or []):
            return {"role": "item", "item_id": item}
    return {"role": "branch"} if not any(passed(row) for row in reviews.get("branch", []) or []) else {"role": "acceptance"}


def no_eligible_work(run: dict) -> WorkflowError:
    """Task 27i-2 (M5-F1, ruling IB3): the NO_ELIGIBLE_WORK refusal of `run next`. When every item is complete, nothing is
    left to implement: it names each blocking question (the person answers it) and the next review phase (its package
    command), never only `run status`. Otherwise an item waits on an incomplete dependency, as before."""
    statuses = [entry.get("status") for entry in (run.get("items") or {}).values() if isinstance(entry, dict)]
    if not statuses or any(status != "complete" for status in statuses):
        return WorkflowError("NO_ELIGIBLE_WORK", "no work items are currently eligible")
    from .clarifications import clarification_blockers
    questions = []
    for row in clarification_blockers(run, {}):
        record = (run.get("clarifications") or {}).get(row["id"], {})
        questions.append({"id": row["id"], "version": row.get("version"),
                          "item_ids": list(record["scope"]) if isinstance(record.get("scope"), list) else None})
    scope = _next_review_scope(run)
    phase = {"item": "item-review", "branch": "branch-review", "acceptance": "acceptance"}[scope["role"]]
    blockers = ["question:" + q["id"] for q in questions] + ["phase:" + phase]
    message = "every work item is complete; next: " + phase.replace("-", " ") + (
        " (" + ", ".join("question " + q["id"] for q in questions) + " pending: the person answers it first)" if questions else "")
    details = {"reason": "ITEMS_COMPLETE", "questions": questions, "next_phase": phase, "next_scope": scope,
               "blocker_ids": blockers}
    if scope["role"] in ("item", "branch"):
        # Task 27j item 2 (W9-F2): once the scope's package and records exist, the blocker is its coverage, not the phase.
        try:
            from .adversarial_reviews import coverage_blocker
            blocker = coverage_blocker(run, scope["role"], scope.get("item_id"))
        except (WorkflowError, ValueError, TypeError, KeyError):
            blocker = None
        if blocker:
            details["coverage"] = blocker
            details["blocker_ids"] = blockers + ["coverage:" + code for code in blocker["reason_codes"]]
            message += " (coverage: " + ", ".join(blocker["reason_codes"]) + ")"
    return WorkflowError("NO_ELIGIBLE_WORK", message, details)


def attempt_active_refusal(run: dict, message: str, **extra) -> WorkflowError:
    """Task 27e M1-F2: an ATTEMPT_ACTIVE refusal names the run's active attempt (token, item, mode), so its recovery can
    finish that attempt rather than discard it. A run has one active attempt; the rule itself is unchanged."""
    active = run.get("active_attempt") if isinstance(run.get("active_attempt"), dict) else {}
    details = {key: value for key, value in (("active_attempt", active.get("token")), ("item_id", active.get("item_id")),
                                              ("mode", active.get("mode")), *extra.items())
               if isinstance(value, str) and value}
    return WorkflowError("ATTEMPT_ACTIVE", message, details)


def validate_attempt_eligibility(run: dict, item_id: str) -> None:
    if run.get("status") != "active":
        raise WorkflowError("RUN_NOT_ACTIVE", "run is not active")
    if run.get("active_attempt") is not None:
        raise attempt_active_refusal(run, "finish the active attempt first (GREEN, then run result)",
                                     requested_item_id=item_id if isinstance(item_id, str) else None)
    if item_id not in run["items"]:
        raise WorkflowError("WORK_ITEM_NOT_FOUND", f"unknown work item {item_id}")
    completed = {key for key, value in run["items"].items() if value["status"] == "complete"}
    eligible = {item["id"] for item in ready_items(run["plan"], completed)}
    if item_id not in eligible:
        status = run["items"][item_id].get("status")
        raise WorkflowError("ITEM_INELIGIBLE", f"work item {item_id} is blocked or already complete",
                            {"item_id": item_id, "status": status})  # task 27f: the recovery routes on the status


def issue_attempt(run: dict, item_id: str) -> dict:
    from .action_policy import require_action, subject_decision
    require_action(subject_decision(run, 'attempt', {'item_id': item_id}))
    validate_attempt_eligibility(run, item_id)
    result = deepcopy(run)
    result["state_version"] += 1
    attempt = {
        "token": token_hex(24),
        "item_id": item_id,
        "state_version": result["state_version"],
        "status": "active",
        "result": None,
    }
    result["items"][item_id]["attempts"].append(attempt)
    result["active_attempt"] = attempt
    return result


def attempt_token_refusal(run, token, message: str) -> WorkflowError:
    """Task 27g: ATTEMPT_TOKEN_INVALID naming what the recovery needs: the item the token belongs to, the run's active
    attempt and its item, and ``reverify_item`` when the token is the item's settled last attempt, no attempt is active
    and the item is complete (so `run reverify` issues the next one)."""
    run = run if isinstance(run, dict) else {}
    details = {'attempt_id': token} if isinstance(token, str) and token else {}
    if isinstance(run.get('id'), str):
        details['run_id'] = run['id']
    active = run.get('active_attempt') if isinstance(run.get('active_attempt'), dict) else None
    if active and isinstance(active.get('token'), str):
        details.update(active_attempt=active['token'], active_item_id=active.get('item_id'))
    for item_id, item in (run.get('items') or {}).items():
        attempts = item.get('attempts') if isinstance(item, dict) else None
        if not isinstance(attempts, list) or not any(isinstance(a, dict) and a.get('token') == token for a in attempts):
            continue
        details['item_id'] = item_id
        last = attempts[-1] if isinstance(attempts[-1], dict) else {}
        if (active is None and last.get('token') == token and last.get('status') != 'active'
                and item.get('status') == 'complete'):
            details['reverify_item'] = item_id
        break
    return WorkflowError("ATTEMPT_TOKEN_INVALID", message, details)


def _active(run: dict, token: str) -> dict:
    attempt = run.get("active_attempt")
    if not attempt or attempt.get("token") != token:
        raise attempt_token_refusal(run, token, "attempt token is missing, stale, or already used")
    if attempt.get("state_version") != run.get("state_version"):
        raise WorkflowError("STALE_ATTEMPT", "attempt token belongs to an earlier state version")
    return attempt


def record_result(run: dict, token: str, result: dict) -> dict:
    if not isinstance(result, dict) or not isinstance(result.get("outcome"), str):
        raise WorkflowError("INVALID_RESULT", "result requires an outcome string")
    source = _active(run, token)
    from .action_policy import require_action, subject_decision
    require_action(subject_decision(run, 'completion', {'item_id': source['item_id']}))
    success_labels = {'passed','success','successful','succeeded','complete','completed'}
    if result['outcome'] in success_labels and (result['outcome'] != 'passed' or not result.get('verifier_proof_id')):
        raise WorkflowError('VERIFIER_PROOF_REQUIRED',
            'Verified completion requires outcome: passed and verifier_proof_id from fresh passing verification; the attempt remains active.')
    updated = deepcopy(run)
    attempt = updated["active_attempt"]
    proof_id = result.get("verifier_proof_id")
    proof = updated.get("verifier_proofs", {}).get(proof_id) if proof_id else None
    if proof_id and proof is None:
        raise WorkflowError("VERIFIER_PROOF_UNAVAILABLE", "result references no registered verifier proof")
    if proof and (result.get("outcome") != "passed" or proof.get("passed") is not True or proof.get("item_id") != source["item_id"]
                  or proof.get("token") != token):
        raise WorkflowError("VERIFIER_PROOF_MISMATCH", "verifier proof does not match this passing attempt")
    if proof:
        item = next(item for item in run["plan"]["work_items"] if item["id"] == source["item_id"])
        evidence = run.get("verification_proofs", {}).get(proof.get("evidence_id", ""), {})
        kind, phase = evidence.get("kind"), evidence.get("phase")
        eligible = ((item["kind"] == "code" and kind == "code" and phase == "GREEN")
                    or (item["kind"] == "iac" and kind == "iac-apply")
                    or (item["kind"] == "agent-config" and kind == "agent-evaluation" and phase == "post"))
        if not eligible:
            raise WorkflowError("VERIFIER_PROOF_MISMATCH", "proof kind is not sufficient for this work item")
        from .action_policy import enforcement_version
        if enforcement_version(run) is not None:
            from .test_inputs import proof_inputs_current
            if evidence.get('kind') == 'code' and not proof_inputs_current(run, evidence):
                raise WorkflowError('VERIFICATION_STALE', 'Declared verification inputs changed after GREEN verification.')
            if evidence:
                from .enforcement_live import assert_protection_current
                if assert_protection_current(run) != evidence.get('protection_receipts'):
                    raise WorkflowError('VERIFICATION_STALE', 'Protected verification context changed after GREEN verification.')
        if evidence.get("kind") == "code":
            from pathlib import Path
            from .evidence import repository_fingerprint
            repo = run.get("repositories", {}).get(evidence.get("repo_id"), {})
            current = repository_fingerprint(Path(repo["location"])) if repo.get("location") else {}
            if (current.get("head") != evidence.get("repository_head")
                    or current.get("worktree_digest") != evidence.get("worktree_digest")):
                raise WorkflowError("VERIFICATION_STALE", "repository changed after GREEN verification")
    attempt["status"] = "verified" if proof else "result_recorded"
    attempt["result"] = deepcopy(result)
    item_state = updated["items"][source["item_id"]]
    item_state["attempts"][-1]["status"] = attempt["status"]
    item_state["attempts"][-1]["result"] = deepcopy(result)
    item_state["status"] = "complete" if proof else "pending"
    updated["active_attempt"] = None
    updated["state_version"] += 1
    return updated


def abandon_attempt(run: dict, token: str) -> dict:
    source = _active(run, token)
    updated = deepcopy(run)
    updated["active_attempt"]["status"] = "abandoned"
    updated["items"][source["item_id"]]["attempts"][-1]["status"] = "abandoned"
    updated["active_attempt"] = None
    updated["state_version"] += 1
    return updated


def unavailable_gates(run: dict) -> list:
    """Task 27h (W7-F4): the run's unavailable gates as of now. The stored list is set at run start; a run whose
    hardening gate is configured has it available, so it is not listed (the stored list is never rewritten)."""
    gates = list(run.get("unavailable_gates", []))
    if run.get("hardening_config"):
        gates = [gate for gate in gates if gate != "hardening"]
    return gates


def run_summary(run: dict, *, control_root=None) -> dict:
    return _summary(run, control_root=control_root, live=True)


def _summary(run: dict, *, control_root=None, live: bool) -> dict:
    from .gates import gate_status
    completed = sorted(item_id for item_id, value in run["items"].items() if value["status"] == "complete")
    pending = sorted(item_id for item_id, value in run["items"].items() if value["status"] != "complete")
    return {"run_id": run["id"], "status": run["status"], "state_version": run["state_version"],
            **resume_status(run),
            "completed_items": completed, "pending_items": pending,
            "active_attempt": run["active_attempt"], "unavailable_gates": unavailable_gates(run),
            "gate_status": gate_status(run,control_root=control_root) if live else gate_status(run,live=False)}


def resume_status(run: dict) -> dict:
    completed = {key for key, value in run["items"].items() if value["status"] == "complete"}
    extra={}
    if run.get('review_orchestration'):
        from .review_orchestration import orchestration_next
        import time
        extra['next_action']=orchestration_next(run,int(time.time()*1000))
    from .clarifications import current_questions,clarification_blockers
    pending={q['id'] for q in clarification_blockers(run,{})}
    if pending:extra['questions']=[q for q in current_questions(run,{}) if q['id'] in pending]
    return {**extra,"latest_attempts": {key: deepcopy(value["attempts"][-1])
                               for key, value in run["items"].items() if value.get("attempts")},
            "blocked_items": [{"id": item["id"], "blocked_by": sorted(set(item.get("dependencies", [])) - completed)}
                              for item in sorted(run["plan"]["work_items"], key=lambda item: item["id"])
                              if item["id"] not in completed and set(item.get("dependencies", [])) - completed]}


def replay_summary(run: dict) -> dict:
    """Journal-only summary of committed facts, never fresh gate authority."""
    return _summary(run, live=False)
