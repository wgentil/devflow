"""Verified run routing, controlled amendments, and requirement acceptance."""

from __future__ import annotations

from .action_policy import enforcement_version

from copy import deepcopy
import hashlib
import json
from pathlib import Path
from .context import literal_repo_path
from contextlib import contextmanager
from .store import WorkflowError
import subprocess
from .subprocess_env import minimal_env
from pathlib import Path


def _canonical(value: dict) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def _validator_errors() -> tuple:
    """Named failures a gate validator reports and treats as not current; any other exception propagates."""
    from .store import WorkflowError
    return (WorkflowError, KeyError, OSError, TypeError, ValueError)


def _validator_failure(validator: str, exc: BaseException) -> None:
    from .utf8_io import warn_utf8
    detail = f"{exc.code}: {exc.message}" if hasattr(exc, 'code') and hasattr(exc, 'message') else str(exc)
    warn_utf8(f"gate validator {validator}: {type(exc).__name__}: {detail}")


def _git_text(repo: Path, *argv: str) -> str:
    result = subprocess.run(["git", *argv], cwd=repo, capture_output=True, text=True, check=False, encoding='utf-8', env=minimal_env())
    if result.returncode:
        raise ValueError(f"cannot verify acceptance repository: {result.stderr.strip()}")
    return result.stdout


def _required_proof(run: dict, item: dict, live: bool = True, fingerprints: dict | None = None) -> dict | None:
    item_state = run.get("items", {}).get(item["id"], {})
    attempts = item_state.get("attempts", [])
    token = attempts[-1].get("token") if attempts else None
    if not token:
        return None
    expected = {"code": {"GREEN"}, "iac": {"iac-apply"},
                "agent-config": {"agent-evaluation-post"}}.get(item.get("kind"), set())
    if fingerprints is None:
        fingerprints = {}
    for proof_id, proof in run.get("verifier_proofs", {}).items():
        evidence = run.get("verification_proofs", {}).get(proof.get("evidence_id", proof_id), {})
        kind = evidence.get("kind")
        phase = evidence.get("phase")
        actual = (phase if kind == "code" else kind + ("-post" if kind == "agent-evaluation" and phase == "post" else ""))
        if (proof.get("passed") is True and proof.get("item_id") == item["id"]
                and proof.get("token") == token and actual in expected and evidence.get("fresh", True)):
            if enforcement_version(run) is not None:
                from .test_inputs import proof_inputs_current
                from .protection_receipts import validate_receipts
                from .store import WorkflowError
                try:
                    validate_receipts(run, evidence.get('protection_receipts'))
                    if live:
                        from .enforcement_live import assert_protection_current
                        if (kind=='code' and not proof_inputs_current(run, evidence)
                                or assert_protection_current(run) != evidence['protection_receipts']): continue
                except WorkflowError: continue
            if not live:
                return proof
            try:
                from .evidence import memoized_fingerprint
                repo = run.get("repositories", {}).get(evidence.get("repo_id"), {})
                current = memoized_fingerprint(fingerprints, Path(repo["location"])) if repo.get("location") else {}
            except _validator_errors() as exc:
                _validator_failure('required-proof repository fingerprint', exc)
                current = {}
            if (current.get("head") and current.get("worktree_digest")
                    and current.get("head") == evidence.get("repository_head")
                    and current.get("worktree_digest") == evidence.get("worktree_digest")):
                return proof
    return None


def hardening_ready(run: dict, live: bool = True, fingerprints: dict | None = None) -> bool:
    from .evidence import memoized_fingerprint
    if fingerprints is None:
        fingerprints = {}
    for identifier in run.get('required_hardening_gates', []):
        proof = run.get('hardening_proofs', {}).get(identifier, {})
        if proof.get('passed') is not True or proof.get('config_hash') != run.get('hardening_config_hash'):
            return False
        if not live:
            continue
        repo = run.get('repositories', {}).get(proof.get('repo_id'), {})
        try:
            if memoized_fingerprint(fingerprints, Path(repo['location'])) != proof.get('repository_fingerprint'):
                return False
        except _validator_errors() as exc:
            _validator_failure('hardening repository fingerprint', exc)
            return False
    return True


def _review_snapshot_current(run: dict, review: dict, live: bool, control_root=None) -> bool:
    if review.get('fresh') is False:return False
    if live:
        from .review_evidence import verify_review_evidence
        from .store import WorkflowError
        try:verify_review_evidence(control_root,run,review)
        except WorkflowError:return False
    if enforcement_version(run) is None:return True
    try:
        from .stored_records import require_package
        from .review_enforcement import review_bindings_current
        package=require_package(run.get('review_packages',{}).get(review.get('package_hash')))
        if not review_bindings_current(run,package,live=False):return False
        if live:
            from .host_completion import package_current
            if not package_current(run,package):return False
        return True
    except _validator_errors() as exc:
        _validator_failure('review snapshot', exc)
        return False


def _review_current(run: dict, review: dict, live: bool, control_root=None) -> bool:
    if review.get('verdict')!='pass' or not _review_snapshot_current(run,review,live,control_root):return False
    enforced=enforcement_version(run) is not None
    if not enforced:
        from .review_evidence import has_phase_evidence
        phased=any(has_phase_evidence(run,r) for r in run.get('reviews',{}).get(review.get('role'),[]))
        if not live or not phased:return True
    # The latest current assessment for each perspective is effective. A block
    # from any effective perspective cannot be hidden by an earlier passing one.
    effective={}
    for candidate in run.get('reviews',{}).get(review.get('role'),[]):
        if candidate.get('item_id')==review.get('item_id') and _review_snapshot_current(run,candidate,False):
            effective[candidate.get('perspective')]=candidate
    if (not any(r.get('review_id')==review.get('review_id') for r in effective.values())
            or any(r.get('verdict')!='pass' or not _review_snapshot_current(run,r,live,control_root)
                   for r in effective.values())):return False
    if not enforced:return True
    from .review_policy import review_version
    if review_version(run) is not None:
        from .adversarial_reviews import review_coverage,adversarial_bindings,logical_scope
        if review.get('role') in {'item','branch','pr'}:
            coverage=review_coverage(run,review['role'],review.get('item_id'),control_root=control_root,live=live)
            if not coverage['complete'] or not all(_review_snapshot_current(run,r,live,control_root) for r in coverage['effective'].values()):return False
        else:
            from .stored_records import require_package
            package=require_package(run.get('review_packages',{}).get(review.get('package_hash')))
            if not package:return False
            from .adversarial_reviews import validate_acceptance_review
            try:validate_acceptance_review(run,package,review)
            except _validator_errors() as exc:
                _validator_failure('acceptance review', exc)
                return False
    try:
        if review.get('role') in {'item','branch'}:
            from .stored_records import require_package
            from .oracle_acceptance import validate_oracle_acceptance
            package=require_package(run['review_packages'][review['package_hash']])
            approvals=validate_oracle_acceptance(run,package,review)
            if review.get('semantic_approvals')!=approvals:return False
            if any(run.get('verifier_proofs',{}).get(key,{}).get('semantic_status')!='reviewed' for key in approvals):return False
        return True
    except _validator_errors() as exc:
        _validator_failure('review oracle acceptance', exc)
        return False



def _coverage_current(run,role,item_id,live,control_root=None):
    from .adversarial_reviews import review_coverage
    coverage=review_coverage(run,role,item_id,control_root=control_root,live=live)
    if not coverage['complete']:return False
    seen=set()
    for report in coverage['effective'].values():
        if report.get('package_hash') in seen:continue
        seen.add(report.get('package_hash'))
        if not _review_snapshot_current(run,report,live,control_root):return False
    return True


def gate_status(run: dict, live: bool = True, *, control_root=None, fingerprints: dict | None = None) -> dict:
    # One repository fingerprint per location for the whole invocation; callers elsewhere stay fresh.
    result = _gate_status(run, live, control_root, {} if fingerprints is None else fingerprints)
    from .review_authorizations import authorized_review_provenance
    provenance = authorized_review_provenance(run)
    if provenance: result['reviewer_models'] = provenance
    return result


def _gate_status(run: dict, live: bool = True, control_root=None, fingerprints: dict | None = None) -> dict:
    if run.get("status") in {"delivered", "discarded"}:
        return {"stage": run["status"], "can_advance": False, "blocking_findings": [],
                "unverified_items": [], "terminal": True}
    if run.get('pending_pr'):
        if run.get('pr_rework'):
            underlying = gate_status({key: value for key, value in run.items()
                                      if key not in {'pending_pr', 'pr_open', 'pr_rework'}}, live, control_root=control_root)
            return {'stage': 'pr-rework', 'can_advance': False,
                    'underlying_stage': underlying['stage'],
                    'blocking_findings': underlying['blocking_findings'],
                    'unverified_items': underlying['unverified_items']}
        return {'stage': 'pr-review', 'can_advance': False, 'blocking_findings': [],
                'unverified_items': []}
    if run.get('pr_open', {}).get('status') in {'pending', 'uncertain'}:
        return {'stage': 'pr-opening', 'can_advance': False, 'blocking_findings': [],
                'unverified_items': []}
    from .review_evidence import has_phase_evidence
    items = run.get("plan", {}).get("work_items", [])
    unverified = [item["id"] for item in items
                  if run.get("items", {}).get(item["id"], {}).get("status") != "complete"
                  or not _required_proof(run, item, live, fingerprints)]
    if unverified:
        stage = "implementation"
    else:
        from .review_policy import review_version
        current_policy=review_version(run) is not None
        reviewed = ({item['id'] for item in items if _coverage_current(run,'item',item['id'],live,control_root)} if current_policy else
                    {review.get("item_id") for review in run.get("reviews", {}).get("item", []) if _review_current(run, review, live,control_root)})
        unreviewed = [item["id"] for item in items if item["id"] not in reviewed]
        stage = "item-review" if unreviewed else "branch-review"
        branch_ready=(_coverage_current(run,'branch',None,live,control_root) if current_policy else
                      any(_review_current(run,review,live,control_root) for review in run.get('reviews',{}).get('branch',[]))) if not unreviewed else False
        if not unreviewed and branch_ready:
            stage = "acceptance"
            accepted = run.get("acceptances", [])
            if accepted and accepted[-1].get("complete") is True and accepted[-1].get("fresh", True) and ((enforcement_version(run) is None and not any(
                    has_phase_evidence(run,row) for row in run.get('reviews',{}).get('acceptance',[]))) or any(
                    review.get("package_hash") == accepted[-1].get("package_hash") and _review_current(run, review, live,control_root)
                    for review in run.get("reviews", {}).get("acceptance", []))):
                stage = "delivery" if hardening_ready(run, live, fingerprints) else "hardening"
    # Task 27e M1-F4/M1-F2: any commit stales every implementation contract (it binds the observed source), so the
    # contract is renewed first; and a run has one active attempt, so items are reverified one at a time.
    actions = [{'item_id':item['id'],'command':'run reverify','before':['enforcement observe-source','review contract'],
                'sequence':'one-at-a-time',
                'reason':'Completed code proof no longer matches the repository; issue a fresh attempt and GREEN proof. '
                         'First observe the source and renew the item\'s implementation contract (any commit makes it '
                         'stale); then reverify one item at a time: reverify, GREEN, result, then the next item.'}
               for item in run.get('plan',{}).get('work_items',[]) if item['id'] in unverified
               and item.get('kind') == 'code' and run.get('items',{}).get(item['id'],{}).get('status') == 'complete']
    recovery = {'reverification_actions':actions} if actions else {}
    waived = [{'id': finding.get('id'), 'reason_code': 'waiver'} for finding in run.get('unresolved_findings', [])
              if finding.get('status') == 'waived']
    if waived: recovery['waived_findings'] = waived
    from .review_policy import review_version
    finding_disposed=({'waived','resolved','rejected','deferred'} if review_version(run) is not None else
                      {'waived','resolved'} if enforcement_version(run) is not None else {'waived'})
    mandatory_blockers = [finding.get("id") for finding in run.get("unresolved_findings", [])
                          if finding.get("mandatory") is True and finding.get("status") not in finding_disposed]
    if mandatory_blockers:
        return {"stage": stage, "can_advance": False, "blocking_findings": mandatory_blockers,
                "unverified_items": unverified, **recovery, "next_action": _finding_next_action(run, mandatory_blockers)}
    can_advance = stage in {"delivery"}
    from .action_policy import subject_decision
    final_decision = subject_decision(run, 'delivery', {})
    policy_block = final_decision['status'] == 'block'
    protection_block = None
    if can_advance and live and enforcement_version(run) is not None:
        from .enforcement_live import assert_protection_current
        from .store import WorkflowError
        try:
            assert_protection_current(run)
        except WorkflowError as exc:
            protection_block = {'reason_code': exc.code, 'message': exc.message, **exc.details}

    return {"stage": stage, "can_advance": can_advance and not policy_block and protection_block is None, "blocking_findings": [],
            "unverified_items": unverified, **recovery,
            **({'action_decision': final_decision} if policy_block else {}),
            **({'protection_blocker': protection_block} if protection_block else {})}


def _finding_next_action(run: dict, blockers: list) -> dict:
    """Task 27c: what gate-status names when open mandatory findings block the run (an acceptance finding included)."""
    rows = [f for f in run.get("unresolved_findings", []) if f.get("id") in blockers]
    items = sorted({f["item_id"] for f in rows if f.get("item_id")})
    sources = sorted({(f.get("provenance") or {}).get("role") for f in rows if (f.get("provenance") or {}).get("role")})
    return {"reason": "Open mandatory findings block the run: " + ", ".join(blockers) + ".",
            "steps": ["Read each finding's requested_correction with `run inspect`.",
                      "Make that correction through the usual command (a new attempt of the affected item"
                      + (" " + ", ".join(items) if items else "") + ", `build extend-tests`, or a gate change the person approves).",
                      "Review again" + (" (" + ", ".join(sources) + ")" if sources else "")
                      + ": the finding closes only when a later review disposes of it as resolved, or the person decides it."],
            "finding_sources": sources}


RULING_FIELDS = ("decision", "why", "cost_if_wrong")


def amend_ruling_text(ruling: dict) -> dict:
    """The ruling a person approves for ``run amend-item`` (task 27i-2, ruling IB5): its decision, why and cost."""
    return {key: ruling.get(key) for key in RULING_FIELDS}


def amend_approval_subject(run: dict, item_id: str, replacement: dict, ruling: dict | None = None) -> dict:
    """The subject a human approves for ``run amend-item``: this run, this item, this replacement over this plan, and
    (task 27i-2, ruling IB5) this ruling text, by hash."""
    from .document_units import digest
    subject = {"run_id": run.get("id"), "item_id": item_id, "replacement_hash": digest(replacement),
               "plan_hash": hashlib.sha256(_canonical(run.get("plan", {})).encode()).hexdigest()}
    if isinstance(ruling, dict):
        subject["ruling_hash"] = digest(amend_ruling_text(ruling))
    return subject


def amend_item(run: dict, item_id: str, replacement: dict, ruling: dict) -> dict:
    if run.get("active_attempt"):
        from .runs import attempt_active_refusal  # task 27i (M5-F2): named, with a `run abandon` recovery (AUT-9)
        raise attempt_active_refusal(run, "work-item amendments require no active attempt", command="amend-item")
    plan = run.get("plan", {})
    expected_hash = hashlib.sha256(_canonical(plan).encode()).hexdigest()
    if ruling.get("plan_hash") != expected_hash or ruling.get("spec_hash") != plan.get("spec_hash"):
        raise ValueError("amendment ruling must bind the current plan and specification hashes")
    if (ruling.get("decision") != "approve" or not isinstance(ruling.get("actor_id"), str)
            or not ruling["actor_id"] or not isinstance(ruling.get("why"), str) or not ruling["why"].strip()
            or not isinstance(ruling.get("cost_if_wrong"), str) or not ruling["cost_if_wrong"].strip()):
        raise ValueError("amendment requires an explicit actor, approval, rationale, and cost if wrong")
    old = next((item for item in plan.get("work_items", []) if item.get("id") == item_id), None)
    if not old or not isinstance(replacement, dict) or replacement.get("id") != item_id:
        raise ValueError("replacement must preserve an existing work-item ID")
    required = {"kind", "requirement_ids", "acceptance_criteria", "dependencies"}
    if not required.issubset(replacement):
        raise ValueError("replacement omits required work-item fields")
    allowed = {"code": {"code-test"}, "iac": {"iac-plan-policy", "iac-apply-policy"},
               "agent-config": {"agent-baseline-evaluation", "agent-post-evaluation"}}
    criteria = replacement.get("acceptance_criteria")
    if (replacement.get("kind") not in allowed or not isinstance(criteria, list)
            or {value.get("kind") for value in criteria if isinstance(value, dict)} != allowed[replacement["kind"]]
            or any(not isinstance(value, dict) or not isinstance(value.get("text"), str) or not value["text"].strip()
                   for value in criteria)):
        raise ValueError("replacement has invalid kind-specific acceptance criteria")
    if not isinstance(replacement.get("requirement_ids"), list) or any(not isinstance(value, str) or not value
            for value in replacement["requirement_ids"]):
        raise ValueError("replacement requirement IDs must be non-empty strings")
    old_coverage = {rid for entry in plan.get("work_items", []) for rid in entry.get("requirement_ids", [])}
    next_coverage = {rid for entry in plan.get("work_items", []) if entry["id"] != item_id
                     for rid in entry.get("requirement_ids", [])} | set(replacement["requirement_ids"])
    if old_coverage != next_coverage:
        raise ValueError("amendment must preserve complete requirement coverage")
    known_items = {entry["id"] for entry in plan.get("work_items", [])}
    dependencies = replacement.get("dependencies")
    if (not isinstance(dependencies, list) or any(value not in known_items or value == item_id for value in dependencies)
            or len(set(dependencies)) != len(dependencies)):
        raise ValueError("replacement dependencies are invalid")
    updated = deepcopy(run)
    new_plan = deepcopy(plan)
    position = next(index for index, item in enumerate(new_plan["work_items"]) if item["id"] == item_id)
    graph = {entry["id"]: (dependencies if entry["id"] == item_id else entry.get("dependencies", []))
             for entry in new_plan["work_items"]}
    visiting, visited = set(), set()
    def visit(current: str) -> None:
        if current in visiting:
            raise ValueError("amendment introduces a dependency cycle")
        if current in visited:
            return
        visiting.add(current)
        for dependency in graph[current]:
            visit(dependency)
        visiting.remove(current)
        visited.add(current)
    for identifier in graph:
        visit(identifier)
    approval_hash = None
    if enforcement_version(run) is not None:
        # Checked here, after the replacement validates and at the command entry point; the journal reducer only
        # stores the recorded approval_hash.
        from .human_approvals import approval_key, require_human_approval
        subject = amend_approval_subject(run, item_id, replacement, ruling)
        try:
            approved = require_human_approval(run, "amend-item", subject)
        except WorkflowError as exc:
            if exc.code == "HUMAN_APPROVAL_REQUIRED":  # the person approves the ruling text it binds, so show it
                exc.details["ruling"] = amend_ruling_text(ruling)
            raise
        approval_hash = approval_key("amend-item", subject)
    recorded = {key: ruling[key] for key in ("actor_id", "decision", "why", "cost_if_wrong")}
    if approval_hash:  # task 27i-2 (IB5): the approving person is the ruling's actor; the agent that wrote it proposed it
        recorded = {**recorded, "actor_id": approved["actor_id"], "proposed_by": ruling["actor_id"]}
    amendment = {"item_id": item_id, "old": deepcopy(old), "replacement": deepcopy(replacement),
                 "ruling": recorded,
                 "old_plan_hash": expected_hash,
                 **({"approval_hash": approval_hash} if approval_hash else {})}
    new_plan["work_items"][position] = deepcopy(replacement)
    amendment["new_plan_hash"] = hashlib.sha256(_canonical(new_plan).encode()).hexdigest()
    updated.setdefault("amendments", []).append(amendment)
    updated["plan"] = new_plan
    updated["items"][item_id]["status"] = "pending"
    from .clarifications import clear_question_staleness  # task 27i (IA1): no later answer undoes this
    for proof in updated.get("verifier_proofs", {}).values():
        if proof.get("item_id") == item_id:
            proof["passed"] = False
            clear_question_staleness(proof)
    for reviews in updated.get("reviews", {}).values():
        for review in reviews:
            review["fresh"] = False
            clear_question_staleness(review)
    for acceptance in updated.get("acceptances", []):
        acceptance["fresh"] = False
    return updated


def _citation_valid(citation: dict, snapshots: dict) -> bool:
    repo_id, name, line = citation.get("repo_id"), citation.get("path"), citation.get("line")
    snapshot = snapshots.get(repo_id) if isinstance(repo_id, str) else None
    if (not isinstance(snapshot, dict) or not isinstance(name, str) or type(line) is not int or line < 1
            or name not in snapshot.get("changed_paths", [])):
        return False
    try:
        repo = literal_repo_path(snapshot.get("location", ""))
    except WorkflowError:
        return False
    path = (repo / name).resolve()
    if not path.is_relative_to(repo) or not path.is_file():
        return False
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeDecodeError):
        return False
    return line <= len(lines)


def acceptance_identity(acceptance: dict) -> str:
    body = {key: acceptance.get(key) for key in ('run_id', 'requirements')}
    if acceptance.get('schema_version') == 2:
        body.update({key: acceptance.get(key) for key in ('package_hash', 'source_identity', 'protection_receipts')})
    return hashlib.sha256(_canonical(body).encode()).hexdigest()


def acceptance_package_changes(stored: dict, rebuilt: dict) -> list:
    """Task 27h (W7-F2): the package keys that changed since the acceptance package was prepared. Findings indexed since
    (the acceptance review's own, say) are outputs, as in ``review_enforcement.review_bindings_current``: every finding
    the stored package held must be unchanged in the rebuilt one, and history may only grow. Everything else binds."""
    def grown(old, new):  # every entry the stored mapping held is still there, unchanged
        if isinstance(old, dict) and isinstance(new, dict):
            return all(key in new and new[key] == value for key, value in old.items())
        return old == new
    changed = []
    for key in sorted((set(stored) | set(rebuilt)) - {'package_hash'}):
        old, new = stored.get(key), rebuilt.get(key)
        if key == 'finding_index' and isinstance(old, dict) and isinstance(new, dict):
            same = all(
                (isinstance(value, dict) and isinstance(new.get(part), dict) and grown(value, new[part]))
                or (isinstance(value, list) and isinstance(new.get(part), list) and new[part][:len(value)] == value)
                or (not isinstance(value, (dict, list)) and new.get(part) == value)
                for part, value in old.items()) and set(old) == set(new)
        elif key == 'enforcement_bindings' and isinstance(old, dict) and isinstance(new, dict):
            old_logical, new_logical = dict(old.get('logical') or {}), dict(new.get('logical') or {})
            old_findings, new_findings = old_logical.pop('findings', {}) or {}, new_logical.pop('findings', {}) or {}
            same = (old_logical == new_logical and grown(old_findings, new_findings)
                    and {k: v for k, v in old.items() if k != 'logical'} == {k: v for k, v in new.items() if k != 'logical'})
        else:
            same = old == new
        if not same:
            changed.append(key)
    return changed


def _accept_refusal(code, message, **details):
    """Task 27j item 3 (CX5-F1): a named `run accept` refusal, still a ValueError for a caller that catches one."""
    from .store import NamedRejection
    return NamedRejection(code, message, {k: v for k, v in details.items() if v is not None})


@contextmanager
def _repository_readable(repositories: dict):
    """Task 27j round 1 (I3): git or a repository path that fails while `run accept` rebuilds the package or reads the
    changed paths (prepare_review, git_paths) is ACCEPTANCE_REPOSITORY_UNREADABLE, naming the repositories and the cause:
    the host repairs the repository (a missing or moved checkout, git that cannot run, an untracked path that leaves the
    repository through a link), then runs accept again. A named refusal (WorkflowError) passes through unchanged."""
    import subprocess
    try:
        yield
    except WorkflowError:
        raise
    except (ValueError, OSError, subprocess.SubprocessError) as exc:
        raise _accept_refusal('ACCEPTANCE_REPOSITORY_UNREADABLE', 'run accept could not read the reviewed repository: '
                              + (str(exc)[:300] or type(exc).__name__),
                              repo_ids=sorted(repositories), cause=type(exc).__name__,
                              locations=sorted(str((v or {}).get('location')) for v in repositories.values())) from exc


def acceptance_not_ready(run: dict, gates: dict, control_root=None):
    """Task 27j item 3 (CX5-F1): ACCEPTANCE_NOT_READY names why acceptance cannot run yet: the gate stage, every review
    scope whose coverage is not complete (stale after a later round, say), the open mandatory findings and the
    unverified items, so the recovery renews exactly those reviews or closes exactly those findings."""
    stale = []
    from .review_policy import review_version
    if review_version(run) is not None:
        from .adversarial_reviews import review_coverage
        scopes = [('item', row.get('id')) for row in (run.get('plan') or {}).get('work_items', []) if isinstance(row, dict)]
        for role, item_id in scopes + [('branch', None)]:
            try:
                coverage = review_coverage(run, role, item_id, control_root=control_root)
            except (WorkflowError, ValueError, TypeError, KeyError):
                continue
            if not coverage.get('complete'):
                stale.append({'role': role, **({'item_id': item_id} if item_id else {}),
                              'reason_codes': list(coverage.get('reason_codes') or [])})
    stage = gates.get('underlying_stage', gates.get('stage'))
    return _accept_refusal('ACCEPTANCE_NOT_READY', 'Acceptance requires current proofs, independent reviews and resolved '
                           'mandatory findings (gate stage ' + str(stage) + ').', stage=stage,
                           blocking_findings=list(gates.get('blocking_findings') or []),
                           unverified_items=list(gates.get('unverified_items') or []), stale_reviews=stale,
                           next_action=gates.get('next_action'))


def accept_requirements(run: dict, report: dict, repository_snapshots: dict, *, control_root=None) -> dict:
    from .review_evidence import verify_current_evidence
    verify_current_evidence(control_root,run,{'acceptance'})
    from .review_authorizations import controlled_acceptance, validate_acceptance_payload
    if controlled_acceptance(run): validate_acceptance_payload(run, report)
    protection_receipts = None
    if enforcement_version(run) is not None:
        from .action_policy import require_action, subject_decision
        from .enforcement_live import assert_source_current, assert_protection_current
        require_action(subject_decision(run, 'completion', {}))
        fingerprints: dict = {}
        assert_source_current(run, fingerprints)
        protection_receipts = assert_protection_current(run)
        gates = gate_status(run, control_root=control_root, fingerprints=fingerprints)
        if (gates.get('underlying_stage', gates.get('stage')) not in {'acceptance', 'hardening', 'delivery'}
                or gates.get('blocking_findings') or gates.get('unverified_items')):
            raise acceptance_not_ready(run, gates, control_root)
    package_hash = report.get("package_hash") if isinstance(report, dict) else None
    acceptance_reviews = run.get("reviews", {}).get("acceptance", [])
    if not package_hash or not any(review.get("package_hash") == package_hash and
                                   review.get("verdict") == "pass" and review.get("fresh", True)
                                   for review in acceptance_reviews):
        raise _accept_refusal('ACCEPTANCE_REVIEW_REQUIRED', 'requirement acceptance must bind a fresh independent '
                              'acceptance review', package_hash=package_hash)
    from .review_evidence import verify_review_evidence
    selected = next(review for review in reversed(acceptance_reviews) if review.get('package_hash') == package_hash and review.get('verdict') == 'pass' and review.get('fresh',True))
    verify_review_evidence(control_root,run,selected)
    package = run.get("review_packages", {}).get(package_hash)
    from .stored_records import require_package
    package = require_package(package)
    if not package or package.get("role") != "acceptance":
        raise _accept_refusal('ACCEPTANCE_REVIEW_REQUIRED', 'acceptance review package is unavailable',
                              package_hash=package_hash)
    from .reviews import prepare_review
    repo_inputs = {repo_id: {"location": value["location"], "base": value["base"], "head": value["head"]}
                   for repo_id, value in package.get("repositories", {}).items()}
    with _repository_readable(repo_inputs):
        current_package = prepare_review(run, "acceptance", repo_inputs, package.get("prior_findings", []))
    changed = acceptance_package_changes(package, current_package)
    if enforcement_version(run) is None and not changed:
        # Task 27h round 1: an unenforced run has no gate_status check of open mandatory findings here, so a finding
        # indexed after the package is an admissible output only when it is not an open mandatory one.
        held = set(((package.get('finding_index') or {}).get('members') or {}))
        opened = sorted(f['id'] for f in run.get('unresolved_findings', []) if isinstance(f, dict) and f.get('mandatory')
                        and f.get('status') not in {'resolved', 'waived'} and f.get('id') not in held)
        if opened and package.get('finding_index') is not None:
            from .store import NamedRejection
            raise NamedRejection('ACCEPTANCE_PACKAGE_STALE', 'open mandatory findings were raised after the acceptance '
                                 'package was prepared: ' + ', '.join(opened),
                                 {'package_hash': package_hash, 'changed': ['finding_index'],
                                  'open_mandatory_findings': opened})
    if changed:
        from .store import NamedRejection
        raise NamedRejection('ACCEPTANCE_PACKAGE_STALE', 'acceptance review package is stale: ' + ', '.join(changed)
                             + ' changed after it was prepared', {'package_hash': package_hash, 'changed': changed})
    if set(repository_snapshots) != set(package.get("repositories", {})):
        raise _accept_refusal('ACCEPTANCE_INPUT_INVALID', 'acceptance repository snapshots must cover the reviewed '
                              'repositories', option='--repositories-json', repo_ids=sorted(package.get('repositories', {})))
    verified_snapshots = {}
    for repo_id, value in package.get("repositories", {}).items():
        supplied = repository_snapshots.get(repo_id, {})
        if supplied.get("head") != value.get("head") or literal_repo_path(supplied.get("location", "")) != literal_repo_path(value["location"]):
            raise _accept_refusal('ACCEPTANCE_INPUT_INVALID', 'acceptance repository snapshots differ from the reviewed '
                                  'heads', option='--repositories-json', repo_id=repo_id, head=value.get('head'))
        location = Path(value["location"])
        from .git_paths import git_paths
        with _repository_readable({repo_id: value}):
            changed = set(git_paths(location, "diff", "--name-only", f"{value['base']}..{value['head']}"))
            changed.update(git_paths(location, "diff", "--name-only", "HEAD"))
            changed.update(git_paths(location, "ls-files", "--others", "--exclude-standard"))
        verified_snapshots[repo_id] = {"location": str(location), "head": value["head"],
                                       "changed_paths": sorted(changed)}
    required = {rid for item in run.get("plan", {}).get("work_items", []) for rid in item.get("requirement_ids", [])}
    entries = report.get("requirements") if isinstance(report, dict) else None
    if not isinstance(entries, list) or any(not isinstance(entry, dict) for entry in entries):
        raise _accept_refusal('ACCEPTANCE_INPUT_INVALID', 'acceptance report must include a requirement array',
                              option='--report-json', field='requirements')
    if {entry.get("id") for entry in entries} != required or len(entries) != len(required):
        raise _accept_refusal('ACCEPTANCE_INPUT_INVALID', 'acceptance must address every planned requirement exactly '
                              'once', option='--report-json', field='requirements', requirement_ids=sorted(required))
    normalized = []
    for entry in entries:
        verdict, citations = entry.get("verdict"), entry.get("citations")
        if verdict not in {"MET", "NOT MET", "CANNOT VERIFY"} or not isinstance(citations, list):
            raise _accept_refusal('ACCEPTANCE_INPUT_INVALID', 'each requirement needs a supported verdict and citations '
                                  'list', option='--report-json', field='requirements')
        if verdict == "MET" and (not citations or any(not isinstance(c, dict) or not _citation_valid(c, verified_snapshots)
                                                       for c in citations)):
            verdict = "NOT MET"
        normalized.append({"id": entry["id"], "verdict": verdict, "citations": deepcopy(citations),
                           "rationale": entry.get("rationale", "")})
    prior_met = {entry["id"] for acceptance in run.get("acceptances", [])
                 for entry in acceptance.get("requirements", []) if entry.get("verdict") == "MET"}
    current = {entry["id"]: entry["verdict"] for entry in normalized}
    regressed = sorted(rid for rid in prior_met if current.get(rid) != "MET")
    if regressed:
        raise _accept_refusal('ACCEPTANCE_INPUT_INVALID', f'previously accepted requirements cannot regress silently: '
                              f'{regressed}', option='--report-json', field='requirements', requirement_ids=regressed)
    acceptance = {"schema_version": 2 if protection_receipts is not None else 1,
        "run_id": run.get("id"), "requirements": normalized, "package_hash": package_hash,
        "complete": all(entry["verdict"] == "MET" for entry in normalized),
        **({'source_identity': run.get('source_identity'), 'protection_receipts': protection_receipts}
           if protection_receipts is not None else {})}
    acceptance['acceptance_hash'] = acceptance_identity(acceptance)
    return acceptance


def discard_run(run: dict, reason: str, actor_id: str) -> dict:
    if run.get("status") != "active" or not isinstance(reason, str) or not reason.strip() or not isinstance(actor_id, str) or not actor_id.strip():
        raise ValueError("discard requires an active run, reason, and actor")
    updated = deepcopy(run)
    updated["status"] = "discarded"
    updated["discard_reason"] = reason.strip()
    updated["discarded_by"] = actor_id
    return updated


def park_finding(run: dict, finding_id: str, ruling: dict) -> dict:
    finding = next((value for value in run.get("unresolved_findings", []) if value.get("id") == finding_id), None)
    if (not finding or not isinstance(ruling.get("actor_id"), str) or not ruling["actor_id"]
            or not isinstance(ruling.get("why"), str) or not ruling["why"].strip()
            or not isinstance(ruling.get("cost_if_wrong"), str) or not ruling["cost_if_wrong"].strip()):
        raise ValueError("parking requires a finding, actor, reason, and cost if wrong")
    updated = deepcopy(run)
    target = next(value for value in updated["unresolved_findings"] if value["id"] == finding_id)
    target.update({"status": "parked", "ruling": {key: ruling[key] for key in ("actor_id", "why", "cost_if_wrong")}})
    return updated


def waive_finding(run: dict, finding_id: str, authorization: dict) -> dict:
    finding = next((value for value in run.get("unresolved_findings", []) if value.get("id") == finding_id), None)
    if (not finding or authorization.get("approved") is not True or authorization.get("finding_id") != finding_id
            or authorization.get("run_id") != run.get("id") or not authorization.get("scope")
            or not isinstance(authorization.get("actor_id"), str) or not authorization["actor_id"]
            or not isinstance(authorization.get("reason"), str) or not authorization["reason"].strip()):
        raise ValueError("finding waiver needs explicit run-scoped authorization and rationale")
    updated = deepcopy(run)
    target = next(value for value in updated["unresolved_findings"] if value["id"] == finding_id)
    from .finding_closure import validate_waiver, validate_waiver_authority
    validate_waiver(run, finding)
    validate_waiver_authority(run, finding, authorization)
    target.update({"status": "waived", "waiver": deepcopy(authorization)})
    return updated


def resolve_finding(run: dict, finding_id: str, actor_id: str, why: str, evidence_refs: list[str]) -> dict:
    if enforcement_version(run) is not None:
        from .store import WorkflowError
        raise WorkflowError('INDEPENDENT_CLOSURE_REQUIRED', 'Use enforcement close-finding with current proof and independent disposition.')
    finding = next((value for value in run.get("unresolved_findings", []) if value.get("id") == finding_id), None)
    if (not finding or not isinstance(actor_id, str) or not actor_id.strip() or not isinstance(why, str) or not why.strip()
            or not isinstance(evidence_refs, list) or not evidence_refs
            or any(not isinstance(value, str) or not value for value in evidence_refs)):
        raise ValueError("resolving a finding requires actor, rationale, and evidence references")
    updated = deepcopy(run)
    target = next(value for value in updated["unresolved_findings"] if value["id"] == finding_id)
    target.update({"status": "resolved", "resolution": {"actor_id": actor_id.strip(), "why": why.strip(),
                    "evidence_refs": list(evidence_refs)}})
    return updated
