"""Command-line adapter for attempt-bound build verification."""

from __future__ import annotations

import argparse
from workflow_lib.cli_input import cli_json, cli_json_file
from pathlib import Path
from workflow_lib.storage_access import read_command, read_current, operation_lookup, read_history, read_entity

from workflow_lib.evidence import capture_evidence
from workflow_lib.test_changes import approve_test_change, apply_approved_patch, propose_test_change
from workflow_lib.store import WorkflowError, transact
from workflow_lib.verifiers import record_typed_proof, verify_eval_set, verify_iac_apply, verify_iac_plan


def typed_client_hash(parsed) -> str:
    """Client hash of a typed-verifier request; env_allow_json joins it only when given, so older operations replay."""
    from workflow_lib.document_units import digest
    values = vars(parsed)
    if values.get("env_allow_json") is None:
        values = {key: value for key, value in values.items() if key != "env_allow_json"}
    return digest(values)


def register_commands(parser: argparse.ArgumentParser) -> None:
    build = parser.add_parser("build")
    subcommands = build.add_subparsers(dest="build_command", required=True)
    extend = subcommands.add_parser('extend-tests')
    scope = extend.add_mutually_exclusive_group(required=True)
    scope.add_argument('--root')
    scope.add_argument('--session')
    extend.add_argument('--run-id')
    extend.add_argument('--item')
    extend.add_argument('--input', required=True)
    extend.add_argument('--operation-id', required=True)
    extend.add_argument('--actor-id')
    validation_plan = subcommands.add_parser('validation-plan')
    validation_plan.add_argument('--root', required=True)
    validation_plan.add_argument('--config', required=True)
    validation_plan.add_argument('--changed-path', action='append', required=True)
    validation_plan.add_argument('--observed-config-hash')
    verify = subcommands.add_parser("verify")
    verify.add_argument("--root", required=True)
    verify.add_argument("--run-id", required=True)
    verify.add_argument("--attempt-id", required=True)
    verify.add_argument("--phase", choices=("red", "green"), required=True)
    verify.add_argument("--argv-json", required=True)
    verify.add_argument("--test-path", action="append", required=True)
    verify.add_argument("--target-id", action="append", required=True)
    verify.add_argument("--timeout", type=int, default=None, help="seconds; default is the effective build.verify_timeout_seconds")
    verify.add_argument("--red-proof-id")
    verify.add_argument("--red-run-id")
    verify.add_argument("--operation-id")
    verify.add_argument("--report-format", choices=("json", "junit", "unittest"), default="json")
    verify.add_argument("--env-allow-json", help="JSON array of host variable names the test command may read")
    iac_plan = subcommands.add_parser("verify-iac-plan")
    iac_plan.add_argument("--root", required=True)
    iac_plan.add_argument("--run-id", required=True)
    iac_plan.add_argument("--attempt-id", required=True)
    iac_plan.add_argument("--env-allow-json", help="JSON array of host variable names the command may read")
    iac_plan.add_argument("--plan-argv-json", required=True)
    iac_plan.add_argument("--policy-argv-json", required=True)
    iac_plan.add_argument("--timeout", type=int, default=None, help="seconds; default is the effective build.verify_timeout_seconds")
    iac_apply = subcommands.add_parser("verify-iac-apply")
    iac_apply.add_argument("--root", required=True)
    iac_apply.add_argument("--run-id", required=True)
    iac_apply.add_argument("--attempt-id", required=True)
    iac_apply.add_argument("--env-allow-json", help="JSON array of host variable names the command may read")
    iac_apply.add_argument("--apply-argv-json", required=True)
    iac_apply.add_argument("--policy-argv-json", required=True)
    iac_apply.add_argument("--authorization-id", required=True)
    iac_apply.add_argument("--timeout", type=int, default=None, help="seconds; default is the effective build.verify_timeout_seconds")
    evaluation = subcommands.add_parser("verify-eval-set")
    evaluation.add_argument("--root", required=True)
    evaluation.add_argument("--run-id", required=True)
    evaluation.add_argument("--attempt-id", required=True)
    evaluation.add_argument("--env-allow-json", help="JSON array of host variable names the command may read")
    evaluation.add_argument("--eval-argv-json", required=True)
    evaluation.add_argument("--phase", choices=("baseline", "post"), required=True)
    evaluation.add_argument("--baseline-id")
    evaluation.add_argument("--pass-rate-threshold", type=float, required=True)
    evaluation.add_argument("--timeout", type=int, default=None, help="seconds; default is the effective build.verify_timeout_seconds")
    for action in (iac_plan,iac_apply,evaluation):action.add_argument('--operation-id')
    test_change = subcommands.add_parser("test-change")
    change_commands = test_change.add_subparsers(dest="test_change_command", required=True)
    proposal = change_commands.add_parser("propose")
    proposal.add_argument("--root", required=True)
    proposal.add_argument("--run-id", required=True)
    proposal.add_argument("--item", required=True)
    proposal.add_argument("--patch-file", required=True)
    proposal.add_argument("--reason", required=True)
    approval = change_commands.add_parser("approve")
    approval.add_argument("--root", required=True)
    approval.add_argument("--run-id", required=True)
    approval.add_argument("--proposal-id", required=True)
    approval.add_argument("--confirm-hash", required=True)
    approval.add_argument("--actor-id", required=True)
    apply = change_commands.add_parser("apply")
    apply.add_argument("--root", required=True)
    apply.add_argument("--run-id", required=True)
    apply.add_argument("--proposal-id", required=True)
    apply.add_argument("--confirm-hash", required=True)
    listing = change_commands.add_parser("list")
    listing.add_argument("--root", required=True)
    listing.add_argument("--run-id", required=True)
    authorize = subcommands.add_parser("authorize-apply")
    authorize.add_argument("--root", required=True)
    authorize.add_argument("--run-id", required=True)
    authorize.add_argument("--attempt-id", required=True)
    authorize.add_argument("--apply-argv-json", required=True)
    authorize.add_argument("--policy-argv-json", required=True)
    authorize.add_argument("--plan-proof-id", required=True)
    authorize.add_argument("--actor-id", required=True)


def dispatch(parsed: argparse.Namespace) -> dict:
    if parsed.build_command == 'extend-tests':
        from workflow_lib.test_extensions import admit_extension
        request=cli_json_file(parsed.input)
        accepted={'input_paths','target_ids','reason','requested_by_finding'}
        if not isinstance(request,dict):
            raise WorkflowError('TEST_EXTENSION_BLOCKED','Declare only additive inputs, targets and their purpose.')
        if set(request)-accepted:
            unexpected=sorted(set(request)-accepted)
            # Task 27c F1a: named, so the recovery says which fields to drop; run and item come from --run-id and --item.
            raise WorkflowError('TEST_EXTENSION_BLOCKED','Declare only additive inputs, targets and their purpose; remove '
                                +', '.join(unexpected)+' from the input file (the run and item come from --run-id and --item).',
                                {'reason':'UNEXPECTED_FIELDS','unexpected_fields':unexpected,'accepted_fields':sorted(accepted)})
        if parsed.session:
            if parsed.run_id or parsed.item:raise WorkflowError('TEST_EXTENSION_BLOCKED','Standalone selection cannot invent a workflow item.')
            selection={'session':True};location=parsed.session
        else:
            if not parsed.run_id or not parsed.item:raise WorkflowError('TEST_EXTENSION_BLOCKED','Select the actual workflow run and item.')
            selection={'run_id':parsed.run_id,'item_id':parsed.item};location=parsed.root
        return admit_extension(Path(location).expanduser().resolve(),{**request,**selection},parsed.operation_id,actor_id=parsed.actor_id)
    result = _dispatch(parsed)
    if parsed.build_command == 'verify' and result.get('passed') is True and result.get('id'):
        result = {**result,'proof_id':result['id']}
    if parsed.build_command.startswith('verify'):
        from workflow_lib.lifecycle_hooks import verification_projection
        return verification_projection(Path(parsed.root), result, report_format=getattr(parsed, 'report_format', 'json'))
    return result


def _resolve_timeout(parsed: argparse.Namespace, data: dict | None = None) -> None:
    """Replace an absent or explicit ``--timeout`` with the checked effective build verify timeout.

    ``data`` is the control state when the caller already read it; the plain ``verify`` command reads it here. A
    same-ID retry without ``--timeout`` reuses the timeout its first attempt recorded, so a later change to the
    project setting cannot turn the retry into a different request."""
    if not hasattr(parsed, "timeout") or not parsed.build_command.startswith("verify"):
        return
    from workflow_lib.limits import build_verify_timeout
    from workflow_lib.tool_execution import CURRENT_TOOL
    if CURRENT_TOOL.get() is not None:
        return  # the request inside a claimed execution carries the timeout accepted at the entry point
    root = Path(parsed.root).expanduser().resolve()
    if parsed.timeout is None and getattr(parsed, "operation_id", None):
        from workflow_lib.tool_execution import recorded_timeout
        try:
            parsed.timeout = recorded_timeout(root, parsed.operation_id)
        except WorkflowError:
            parsed.timeout = None
        if parsed.timeout is not None:
            return
    if data is None:
        try:
            data = read_command(root, parsed, family='build')["data"]
        except WorkflowError:
            data = {}
    parsed.timeout = build_verify_timeout(parsed.timeout, data=data, run=data.get("runs", {}).get(getattr(parsed, "run_id", None)))


def _dispatch(parsed: argparse.Namespace) -> dict:
    if parsed.build_command == "verify":
        _resolve_timeout(parsed)
    if parsed.build_command == 'validation-plan':
        from workflow_lib.lifecycle_hooks import run_lifecycle_hook
        return run_lifecycle_hook('plan-validation', {'root': str(Path(parsed.root).resolve()),
            'configuration': cli_json_file(parsed.config),
            'changed_paths': parsed.changed_path, 'observed_config_hash': parsed.observed_config_hash})
    if parsed.build_command == "authorize-apply":
        root = Path(parsed.root).expanduser().resolve()
        state = read_command(root, parsed, family='build')
        run = state["data"].get("runs", {}).get(parsed.run_id)
        active = run.get("active_attempt") if run else None
        if not active or active.get("token") != parsed.attempt_id:
            raise WorkflowError("ATTEMPT_TOKEN_INVALID", "authorization requires the active attempt")
        apply_argv, policy_argv = cli_json(parsed.apply_argv_json), cli_json(parsed.policy_argv_json)
        item = next(item for item in run["plan"]["work_items"] if item["id"] == active["item_id"])
        repo_id = item.get("repo_id")
        plan = run.get("verification_proofs", {}).get(parsed.plan_proof_id)
        if (not plan or plan.get("kind") != "iac-plan" or plan.get("passed") is not True
                or plan.get("token") != parsed.attempt_id or plan.get("repo_id") != repo_id):
            raise WorkflowError("PLAN_PROOF_REQUIRED", "authorization must bind the active attempt's plan proof")
        from workflow_lib.evidence import repository_fingerprint
        location = Path(state["data"]["repositories"][repo_id]["location"]).resolve()
        current = repository_fingerprint(location)
        if current != {"head": plan.get("repository_head"), "worktree_digest": plan.get("worktree_digest")}:
            raise WorkflowError("PLAN_STALE", "repository changed after plan verification", {"plan_kind": "iac"})
        record = {"id": parsed.plan_proof_id + ":apply", "actor_id": parsed.actor_id,
            "attempt_id": parsed.attempt_id, "repo_id": repo_id, "cwd": str(location),
            "action": "infrastructure.apply", "argv": [apply_argv, policy_argv], "plan_proof_id": parsed.plan_proof_id}
        if not parsed.actor_id.strip() or not apply_argv or not policy_argv:
            raise WorkflowError("INVALID_AUTHORIZATION", "actor and command arrays are required")
        response = transact(root, state["version"], f"authorization:{parsed.run_id}:{record['id']}",
            {"kind": "authorization.recorded", "payload": {"run_id": parsed.run_id, "authorization": record}})
        return {**record, "state_version": response["state"]["version"]}
    if parsed.build_command in {"verify-iac-plan", "verify-iac-apply", "verify-eval-set"}:
        root = Path(parsed.root).expanduser().resolve()
        state = read_command(root, parsed, family='build')
        run = state["data"].get("runs", {}).get(parsed.run_id)
        _resolve_timeout(parsed, state["data"])
        from workflow_lib.action_policy import enforcement_version
        from workflow_lib.tool_execution import cached
        from workflow_lib.document_units import digest
        client_hash=typed_client_hash(parsed)
        if run and enforcement_version(run) is not None and parsed.operation_id:
            previous=cached(root,parsed.run_id,parsed.operation_id,client_hash)
            if previous:return previous
        active = run.get("active_attempt") if run else None
        if not active or active.get("token") != parsed.attempt_id:
            raise WorkflowError("ATTEMPT_TOKEN_INVALID", "typed verifier requires the active attempt token")
        item = next(item for item in run["plan"]["work_items"] if item["id"] == active["item_id"])
        repo_id = item.get("repo_id")
        repository = state["data"].get("repositories", {}).get(repo_id) if repo_id else None
        if not repository:
            raise WorkflowError("REPOSITORY_NOT_REGISTERED", "active work item has no registered repository")
        cwd = Path(repository["location"])
        from workflow_lib.action_policy import enforcement_version
        from workflow_lib.tool_execution import execution,CURRENT_TOOL
        if enforcement_version(run) is not None and CURRENT_TOOL.get() is None:
            with execution(root,parsed.run_id,parsed.attempt_id,parsed.operation_id,client_hash,
                           getattr(parsed,'authorization_id',None),timeout_seconds=parsed.timeout) as tool:
                result=_dispatch(parsed);tool['result']=result;return result
        env_allow = cli_json(parsed.env_allow_json) if getattr(parsed, "env_allow_json", None) else None
        if parsed.build_command == "verify-iac-plan":
            from workflow_lib.evidence import repository_fingerprint
            before = repository_fingerprint(cwd)
            proof = verify_iac_plan(cli_json(parsed.plan_argv_json), cli_json(parsed.policy_argv_json),
                                    cwd, parsed.timeout, env_allow)
            if proof.get("passed") and repository_fingerprint(cwd) != before:
                return {"passed": False, "failure": "REPOSITORY_CHANGED_DURING_VERIFICATION"}
            if proof.get("passed"):
                proof.update(repository_head=before["head"], worktree_digest=before["worktree_digest"], repo_id=repo_id)
        elif parsed.build_command == "verify-iac-apply":
            apply_argv, policy_argv = cli_json(parsed.apply_argv_json), cli_json(parsed.policy_argv_json)
            authorization = run.get("authorizations", {}).get(parsed.authorization_id)
            if (not authorization or authorization.get("attempt_id") != parsed.attempt_id
                    or authorization.get("repo_id") != repo_id or authorization.get("cwd") != str(cwd.resolve())
                    or authorization.get("argv") != [apply_argv, policy_argv]):
                raise WorkflowError("AUTHORIZATION_SCOPE_MISMATCH", "apply requires a recorded exact-scope authorization")
            plan = run.get("verification_proofs", {}).get(authorization.get("plan_proof_id"), {})
            from workflow_lib.evidence import repository_fingerprint
            if repository_fingerprint(cwd) != {"head": plan.get("repository_head"), "worktree_digest": plan.get("worktree_digest")}:
                raise WorkflowError("PLAN_STALE", "repository changed after the authorized plan", {"plan_kind": "iac"})
            proof = verify_iac_apply(apply_argv, policy_argv, cwd,
                {"approved": True, "action": authorization["action"], "cwd": authorization["cwd"],
                 "argv": authorization["argv"]}, parsed.timeout, env_allow)
            proof["plan_proof_id"] = authorization["plan_proof_id"]
            proof["authorization_id"] = authorization["id"]
        else:
            baseline = run.get("verification_proofs", {}).get(parsed.baseline_id) if parsed.baseline_id else None
            proof = verify_eval_set(cli_json(parsed.eval_argv_json), cwd, parsed.phase, baseline,
                                    parsed.pass_rate_threshold, parsed.timeout, env_allow)
        if proof.get("passed"):
            proof["cwd"]=str(cwd.resolve())
            return record_typed_proof(root, parsed.run_id, parsed.attempt_id, proof)
        return proof
    if parsed.build_command == "test-change":
        root = Path(parsed.root).expanduser().resolve()
        state = read_command(root, parsed, family='build')
        run = state["data"].get("runs", {}).get(parsed.run_id)
        if run is None:
            raise WorkflowError("RUN_NOT_FOUND", f"unknown run {parsed.run_id}")
        proposals = run.get("test_change_proposals", {})
        if parsed.test_change_command == "propose":
            item = next((item for item in run["plan"]["work_items"] if item["id"] == parsed.item), None)
            repo_id = item.get("repo_id") if item else None
            repository = state["data"].get("repositories", {}).get(repo_id) if repo_id else None
            if not repository:
                raise WorkflowError("REPOSITORY_NOT_REGISTERED", "work item has no registered repository")
            proposal = propose_test_change(run, parsed.item, Path(parsed.patch_file).read_text(encoding='utf-8'), parsed.reason,
                                           Path(repository["location"]))
            operation_id = (parsed.operation_id if getattr(parsed, "operation_id_explicit", False)
                            else f"test-change:propose:{parsed.run_id}:{proposal['id']}")
            previous = operation_lookup(root, operation_id, state)
            if previous is not None:
                return {"proposal": previous["payload"]["proposal"], "state_version": state["version"], "replayed": True}
            response = transact(root, state["version"], operation_id,
                {"kind": "test.change.proposed", "payload": {"run_id": parsed.run_id, "proposal": proposal}})
            return {"proposal": proposal, "state_version": response["state"]["version"],
                    "replayed": response["replayed"]}
        if parsed.test_change_command == "list":
            return {"proposals": proposals}
        proposal = proposals.get(parsed.proposal_id)
        if proposal is None:
            raise WorkflowError("TEST_CHANGE_NOT_FOUND", f"unknown proposal {parsed.proposal_id}")
        if parsed.test_change_command == "approve":
            approval = approve_test_change(proposal, parsed.confirm_hash, parsed.actor_id)
            operation_id = (parsed.operation_id if getattr(parsed, "operation_id_explicit", False)
                            else f"test-change:approve:{parsed.run_id}:{parsed.proposal_id}:{parsed.actor_id}")
            previous = operation_lookup(root, operation_id, state)
            if previous is not None:
                return {**previous["payload"]["approval"], "state_version": state["version"], "replayed": True}
            response = transact(root, state["version"], operation_id,
                {"kind": "test.change.approved", "payload": {"run_id": parsed.run_id,
                    "proposal_id": parsed.proposal_id, "approval": approval}})
            return {**approval, "state_version": response["state"]["version"], "replayed": response["replayed"]}
        operation_id = (parsed.operation_id if getattr(parsed, "operation_id_explicit", False)
                        else f"test-change:apply:{parsed.run_id}:{parsed.proposal_id}")
        previous = operation_lookup(root, operation_id, state)
        if previous is not None:
            return {"proposal_id": parsed.proposal_id, "after_hashes": previous["payload"]["after_hashes"],
                    "state_version": state["version"], "replayed": True}
        if parsed.confirm_hash != proposal.get("proposal_hash"):
            raise WorkflowError("EXPLICIT_CONFIRMATION_REQUIRED", "apply requires the approved proposal hash")
        if (proposal.get("status") not in {"approved", "applying"}
                or proposal.get("approval", {}).get("proposal_hash") != parsed.confirm_hash):
            raise WorkflowError("TEST_CHANGE_NOT_APPROVED", "proposal requires approval before application")
        if proposal.get("status") == "approved":
            response = transact(root, state["version"], f"test-change:begin:{parsed.run_id}:{parsed.proposal_id}",
                {"kind": "test.change.applying", "payload": {"run_id": parsed.run_id, "proposal_id": parsed.proposal_id}})
            state = response["state"]
        item = next(item for item in run["plan"]["work_items"] if item["id"] == proposal["item_id"])
        repo = Path(state["data"]["repositories"][item["repo_id"]]["location"])
        proposal = state["data"]["runs"][parsed.run_id]["test_change_proposals"][parsed.proposal_id]
        applied = apply_approved_patch(repo, proposal, proposal["approval"])
        response = transact(root, state["version"], operation_id,
            {"kind": "test.change.applied", "payload": {"run_id": parsed.run_id,
                "proposal_id": parsed.proposal_id, "after_hashes": applied["after_hashes"]}})
        return {**applied, "state_version": response["state"]["version"], "replayed": response["replayed"]}
    command = cli_json(parsed.argv_json)
    if not isinstance(command, list) or not command:
        raise ValueError("--argv-json must be a non-empty JSON array")
    return capture_evidence(Path(parsed.root), parsed.run_id, parsed.attempt_id, parsed.phase.upper(),
                            command, parsed.test_path, parsed.target_id, parsed.timeout, parsed.report_format,
                            parsed.red_proof_id, parsed.red_run_id,
                            env_allow=cli_json(parsed.env_allow_json) if parsed.env_allow_json else None)
