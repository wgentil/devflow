#!/usr/bin/env python3
"""Devflow command dispatcher."""

from __future__ import annotations

import json
import argparse
import hashlib
import sys
import time
from uuid import uuid4
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))

from workflow_lib.utf8_io import write_utf8, warn_utf8
from workflow_lib.cli_input import CliInputError, cli_json, cli_json_file  # noqa: E402
from workflow_lib import STATE_SCHEMA_VERSION  # noqa: E402
from workflow_lib.context import register_repo, resolve_context, resolve_repository_context, validate_context_layer  # noqa: E402
from workflow_lib.context import resolve_context_cached, context_sources_hash  # noqa: E402
from workflow_lib.briefs import assemble_brief  # noqa: E402
from workflow_lib.repo_specs import write_spec_pair, assert_repo_spec_approval
from workflow_lib.specs import approval_record, content_hash, find_gaps, render_spec, validate_spec  # noqa: E402
from workflow_lib.plans import ready_items, validate_plan  # noqa: E402
from workflow_lib.runs import (abandon_attempt, issue_attempt, record_result, run_summary,
                               start_run)  # noqa: E402
from workflow_lib.store import WorkflowError, transact  # noqa: E402
from workflow_lib.storage_access import read_command, read_current, read_operation_context, operation_lookup, read_entity
from workflow_lib.telemetry import record_offload  # noqa: E402
from workflow_lib.action_policy import enforcement_version
from workflow_lib.gates import (accept_requirements, amend_item, discard_run, gate_status,
                                park_finding, resolve_finding, waive_finding)  # noqa: E402
from workflow_lib.reviews import record_adjudication  # noqa: E402
from workflow_lib.limits import settings_for, effective_limit, effective_limits, validate_limit_value, explicit_brief_budget  # noqa: E402
from workflow_lib.human_approvals import record_human_approval, require_human_approval, approval_key  # noqa: E402
from commands import dispatch as dispatch_command_group  # noqa: E402
from commands import register_commands as register_command_groups  # noqa: E402


def _json_file(path: str | None) -> dict:
    return cli_json_file(path) if path else {}


def _commit(root: Path, version: int, operation_id: str, event: dict) -> dict:
    response = transact(root, version, operation_id, event)
    if response["replayed"]:
        raise _OperationReplay(_replay_result(response["state"], response["event"], root))
    return {"state_version": response["state"]["version"], "event_sequence": response["event"]["sequence"],
            "operation_id": operation_id, "replayed": response["replayed"]}


def _operation_id(parsed, fallback: str) -> str:
    return getattr(parsed, "operation_id", None) or fallback


class _OperationReplay(Exception):
    def __init__(self, result: dict):
        self.result = result


def _replay_result(state: dict, event: dict, control_root=None) -> dict:
    from workflow_lib.runs import replay_summary
    payload = event["payload"]
    started_run = payload.get("run")
    run_id = payload.get("run_id") or (started_run.get("id") if isinstance(started_run, dict) else None)
    run = state["data"].get("runs", {}).get(run_id)
    return {**(replay_summary(run) if run else {}), "replayed": True,
            "operation_id": event["operation_id"], "event_kind": event["kind"],
            "event_sequence": event["sequence"], "journal_version": state["version"],
            "state_version": run["state_version"] if run else state["version"]}


def _run_brief(run: dict, item_ids: list[str], max_bytes: int, *, root: Path | None = None,
               representation: str = 'markdown', output_mode: str = 'full',state:dict|None=None,prepared=None) -> dict:
    stage = run["plan"].get("stage", {"name": "implementation", "required_slices": []})
    envelope = assemble_brief(run, run.get("context", {}), stage, item_ids, max_bytes)
    if root is None:
        return envelope
    from workflow_lib.lifecycle_hooks import prepared_context
    return prepared_context(root, run, envelope, item_ids, stage=stage.get('name', 'implementation'),
                             max_bytes=max_bytes, representation=representation, output_mode=output_mode,state=state,prepared=prepared)


def _measure_cli(parsed, result: dict, result_code: str, started: float, stdout_bytes: int, input_bytes: int) -> None:
    root_value = getattr(parsed, 'root', None) if parsed else None
    if root_value:
        try:
            from workflow_lib.context_metrics import measure_context_view, record_context_measurement
            view = result
            if not (parsed.command == 'stats' and getattr(parsed, 'operation', None) == 'context'):
                event = measure_context_view(view, operation_id=parsed.operation_id, operation=parsed.command + '.context-output',
                    duration_ms=max(0, int((time.monotonic() - started) * 1000)))
                event['run_id'] = getattr(parsed, 'run_id', None) or event.get('run_id')
                record_context_measurement(Path(root_value), event)
        except Exception as exc:
            warn_utf8('devflow: context measurement gap: ' + str(exc)[:200])
    stop = _stop_facts(parsed, result)
    root_value = getattr(parsed, "root", None) if parsed else None
    if not root_value:
        return
    if stop and not Path(root_value).is_dir():
        return  # a refusal never creates the root it was refused for
    command_parts = [parsed.command]
    for key in ("context_command", "repo_command", "spec_command", "plan_command", "run_command", "review_command", "delivery_command", "host_command"):
        value = getattr(parsed, key, None)
        if value:
            command_parts.append(value)
    operation = ".".join(command_parts)
    attempt_id = getattr(parsed, "attempt_id", None) or result.get("attempt_id")
    work_item = getattr(parsed, "item", None) or getattr(parsed, "item_id", None)  # task 27h: `run amend-item --item-id`
    if not work_item and result.get("work_items") and len(result["work_items"]) == 1:
        work_item = result["work_items"][0].get("id")
    measurement = {
        "operation_id": getattr(parsed, "operation_id", None) or uuid4().hex,
        "operation": operation,
        "run_id": _resolve_run_id(parsed, result),
        "attempt_id": attempt_id,
        "work_item": work_item,
        "duration_ms": max(0, int((time.monotonic() - started) * 1000)),
        "result": result_code,
        "input_bytes": input_bytes,
        "output_bytes": stdout_bytes,
    }
    measurement["argv"] = _measured_argv(parsed)
    if parsed.command == "review" and getattr(parsed, "review_command", None) == "record":
        try:  # AM1: which perspective a review record is about, so another perspective's success never clears its stop
            from workflow_lib.stop_taxonomy import review_perspective
            from workflow_lib.store import read_state
            perspective = review_perspective(read_state(Path(root_value)).get("data", {}), measurement["argv"], result)
            if perspective:
                measurement["perspective"] = perspective
        except Exception:
            pass
    measurement["ts"] = _stop_now()
    from workflow_lib.store import JOURNAL_COMMITS
    if JOURNAL_COMMITS.get():  # the ids the journal events got, which a decision's record is timed by (AUT-10)
        measurement["journal_operation_ids"] = list(dict.fromkeys(JOURNAL_COMMITS.get()))
    if not stop and result_code == "ok" and measurement["run_id"]:
        try:  # task 27e R2-1: what a renewed contract or extension recorded, from the journal, for the stop taxonomy
            from workflow_lib.stop_taxonomy import recorded_scope
            measurement.update(recorded_scope(Path(root_value), measurement["argv"], measurement["operation_id"],
                                              measurement["run_id"]))
        except Exception:
            pass
    if stop:
        measurement.update(reason_code=stop["reason_code"], recovery=stop["recovery"])
        blockers = result.get("blocker_ids")
        if isinstance(blockers, list) and blockers and all(isinstance(b, str) for b in blockers):
            measurement["blocker_ids"] = list(blockers)  # which gate fired, for the AUT-10 always-defect set (AL2)
        from workflow_lib.stop_taxonomy import stop_subject
        subject = stop_subject(result, measurement["argv"])
        if subject:
            measurement["subject"] = subject
    record_offload(Path(root_value), measurement)  # a refusal's row carries its code and recovery: that row is the stop


def _nested_run_id(value, depth: int = 4):
    """The first ``run_id`` string in a refusal's details (an attempt, a pinned backend, a blocker)."""
    if depth < 0:
        return None
    if isinstance(value, dict):
        if isinstance(value.get("run_id"), str) and value["run_id"]:
            return value["run_id"]
        value = list(value.values())
    if isinstance(value, list):
        for item in value:
            found = _nested_run_id(item, depth - 1)
            if found:
                return found
    return None


def _resolve_run_id(parsed, result):
    """The run a measurement belongs to: the argv, the result, a refusal's nested details, then (read-only) the run of the
    binding or attempt named. None when none of them says, which the acceptance report lists as unattributed."""
    value = getattr(parsed, "run_id", None)
    if value:
        return value
    if isinstance(result, dict):
        if isinstance(result.get("run_id"), str) and result["run_id"]:
            return result["run_id"]
        found = _nested_run_id(result) if _stop_facts(parsed, result) else None
        if found:
            return found
    root = getattr(parsed, "root", None)
    binding = (getattr(parsed, "mutation_binding_id", None) or getattr(parsed, "binding_id", None)
               or (result.get("binding_id") if isinstance(result, dict) else None))
    attempt = getattr(parsed, "attempt_id", None) or (result.get("attempt_id") if isinstance(result, dict) else None)
    if not root or not (binding or attempt) or not Path(root).is_dir():
        return None
    try:
        from workflow_lib.storage_access import read_current
        from workflow_lib.store import read_state
        if binding:
            data = read_current(Path(root), binding_id=binding)["data"]
            found = (data.get("host_bindings", {}).get(binding) or {}).get("run_id")
            if found:
                return found
        if attempt:
            for run_id, run in read_state(Path(root))["data"].get("runs", {}).items():
                if any(a.get("attempt_id") == attempt for item in run.get("items", {}).values() for a in item.get("attempts", [])):
                    return run_id
    except Exception:
        return None
    return None


def _stop_now() -> str:
    from workflow_lib.stop_taxonomy import now
    return now()


def _measured_argv(parsed) -> list:
    """The command line as given, without inline JSON or secret values (a path to an input file stays, its content never)."""
    from workflow_lib.stop_taxonomy import safe_argv
    return safe_argv(getattr(parsed, "measured_argv", None) or [])


def _stop_facts(parsed, result) -> dict | None:
    """A refusal or a blocked decision names its code and the recovery it printed; anything else is not a stop."""
    if not parsed or not isinstance(result, dict):
        return None
    if isinstance(result.get("error"), str):
        code = result["error"]
    elif "blocked" in (result.get("status"), result.get("kind")) and isinstance(result.get("reason_code"), str):
        code = result["reason_code"]
    elif result.get("status") == "block":  # a host check or hook decision that blocks exits 0 and still refused
        codes = result.get("reason_codes")
        if isinstance(result.get("problems"), list) and not isinstance(result.get("reason_code"), str) and not codes:
            return None  # task 27g F2: a `run preflight` report, each problem with its own recovery; not a stop
        code = (result["reason_code"] if isinstance(result.get("reason_code"), str)
                else codes[0] if isinstance(codes, list) and codes and isinstance(codes[0], str) else "HOST_CHECK_FAILED")
    else:
        return None
    recovery = result.get("recovery")
    return {"reason_code": code, "recovery": recovery if isinstance(recovery, list) else []}



def _input_bytes(parsed) -> int:
    if parsed is None:
        return 0
    total = 0
    for key in ("file", "org", "project", "overrides", "budgets"):
        value = getattr(parsed, key, None)
        if value:
            try:
                total += len(Path(value).read_bytes())
            except OSError:
                pass
    for key in ("result", "completed"):
        value = getattr(parsed, key, None)
        if value is not None:
            total += len(value.encode("utf-8"))
    root = getattr(parsed, "root", None)
    if root:
        try:
            total += sum(path.stat().st_size for path in (Path(root) / "events").glob("[0-9]*.json"))
        except OSError:
            pass
    return total


def build_parser() -> argparse.ArgumentParser:
    """The devflow argument parser; recovery entries are validated against it."""
    parser = argparse.ArgumentParser(prog="devflow")
    parser.add_argument('--binding-id', dest='mutation_binding_id')
    parser.add_argument('--binding-revision', type=int)
    commands = parser.add_subparsers(dest="command")
    commands.add_parser("version")
    setup = commands.add_parser('setup')
    setup_commands = setup.add_subparsers(dest='setup_command', required=True)
    setup_inspect = setup_commands.add_parser('inspect')
    setup_inspect.add_argument('--project-dir', default='.')
    setup_ground = setup_commands.add_parser('ground-check')
    setup_ground.add_argument('--project-dir', default='.')
    setup_initialize = setup_commands.add_parser('initialize')
    setup_initialize.add_argument('--project-dir', default='.')
    setup_initialize.add_argument('--choice', required=True, help='JSON setup choice file')
    setup_initialize.add_argument('--operation-id', required=True)
    setup_initialize.add_argument('--root')
    context = commands.add_parser("context")
    context_commands = context.add_subparsers(dest="context_command")
    resolve = context_commands.add_parser("resolve")
    resolve.add_argument("--root")
    resolve.add_argument("--project-repo")
    resolve.add_argument("--org-repo")
    resolve.add_argument("--org")
    resolve.add_argument("--project")
    resolve.add_argument("--overrides")
    resolve.add_argument("--budgets")
    set_context = context_commands.add_parser("set")
    set_context.add_argument("--root", required=True)
    set_context.add_argument("--layer", choices=("org", "project"), required=True)
    set_context.add_argument("--file", required=True)
    set_context.add_argument("--operation-id")
    repo = commands.add_parser("repo")
    repo_commands = repo.add_subparsers(dest="repo_command")
    register = repo_commands.add_parser("register")
    register.add_argument("--root", required=True)
    register.add_argument("--repo-id", required=True)
    register.add_argument("--location", required=True)
    register.add_argument("--operation-id")
    document_parser = commands.add_parser('document')
    document_commands = document_parser.add_subparsers(dest='document_command', required=True)
    propose = document_commands.add_parser('propose')
    propose.add_argument('--root', required=True)
    propose.add_argument('--repo-id', required=True)
    propose.add_argument('--paths', nargs='+', required=True)
    approve = document_commands.add_parser('approve')
    approve.add_argument('--root', required=True)
    approve.add_argument('--proposal-hash', required=True)
    approve.add_argument('--actor-id', required=True)
    spec_parser = commands.add_parser("spec")
    spec_commands = spec_parser.add_subparsers(dest="spec_command")
    for name in ("validate", "gaps", "render"):
        command = spec_commands.add_parser(name)
        command.add_argument("--file", required=True)
    store_spec = spec_commands.add_parser("store")
    store_spec.add_argument("--root", required=True)
    store_spec.add_argument("--file", required=True)
    store_spec.add_argument("--operation-id")
    store_spec.add_argument("--repo-id")
    store_spec.add_argument("--path", help="Repository-relative JSON path; requires --repo-id")
    migrate_spec = spec_commands.add_parser("migrate")
    migrate_spec.add_argument("--root", required=True, help="Source legacy journal control root")
    migrate_spec.add_argument("--repo-id", required=True, help="Registered target repository")
    migrate_spec.add_argument("--path", required=True, help="New repository-relative JSON target")
    migrate_spec.add_argument("--operation-id", required=True)
    approve_spec = spec_commands.add_parser("approve")
    approve_spec.add_argument("--root", required=True)
    approve_spec.add_argument("--confirm-hash", required=True)
    approve_spec.add_argument("--actor-id", required=True)
    approve_spec.add_argument("--operation-id")
    plan_parser = commands.add_parser("plan")
    plan_commands = plan_parser.add_subparsers(dest="plan_command")
    validate_work = plan_commands.add_parser("validate")
    validate_work.add_argument("--root", required=True)
    validate_work.add_argument("--file", required=True)
    validate_work.add_argument("--operation-id")
    validate_work.add_argument("--governing-reassessment", help="record reassessed plan and verification impact after policy changes")
    ready_work = plan_commands.add_parser("ready")
    ready_work.add_argument("--root", required=True)
    ready_work.add_argument("--completed", default="[]")
    run_parser = commands.add_parser("run")
    run_commands = run_parser.add_subparsers(dest="run_command")
    start = run_commands.add_parser("start")
    start.add_argument("--root", required=True)
    start.add_argument("--run-id", required=True)
    start.add_argument("--actor-id")
    start.add_argument("--operation-id")
    reverify = run_commands.add_parser('reverify')
    reverify.add_argument('--root',required=True)
    reverify.add_argument('--run-id',required=True)
    reverify.add_argument('--item',required=True)
    reverify.add_argument('--max-bytes',type=int,default=None)
    reverify.add_argument('--operation-id')
    for name in ("next", "retry"):
        command = run_commands.add_parser(name)
        command.add_argument("--root", required=True)
        command.add_argument("--run-id", required=True)
        command.add_argument("--item")
        command.add_argument("--max-bytes", type=int, default=None)
        command.add_argument("--operation-id")
    for name in ("status", "summary"):
        command = run_commands.add_parser(name)
        command.add_argument("--root", required=True)
        command.add_argument("--run-id", required=True)
    for name in ("brief", "inspect"):
        command = run_commands.add_parser(name)
        command.add_argument("--root", required=True)
        if name == "brief":
            command.add_argument("--item")
            command.add_argument("--max-bytes", type=int, default=None)
            command.add_argument('--representation', choices=('markdown', 'json'), default='markdown')
            command.add_argument('--output-mode', choices=('full', 'refs'), default='full')
            command.add_argument('--consumer-id')
            checkpoint_options = command.add_mutually_exclusive_group()
            checkpoint_options.add_argument('--since-checkpoint')
            checkpoint_options.add_argument('--full-context', action='store_true')
        command.add_argument("--run-id", required=True)
    abandon = run_commands.add_parser("abandon")
    abandon.add_argument("--root", required=True)
    abandon.add_argument("--run-id", required=True)
    abandon.add_argument("--attempt-id", required=True)
    abandon.add_argument("--operation-id")
    result_command = run_commands.add_parser("result")
    result_command.add_argument("--root", required=True)
    result_command.add_argument("--run-id", required=True)
    result_command.add_argument("--attempt-id", required=True)
    result_command.add_argument("--result", required=True)
    result_command.add_argument("--operation-id")
    preflight_command = run_commands.add_parser("preflight")
    preflight_command.add_argument("--root", required=True)
    preflight_command.add_argument("--run-id", required=True)
    gate_command = run_commands.add_parser("gate-status")
    gate_command.add_argument("--root", required=True)
    gate_command.add_argument("--run-id", required=True)
    amend_command = run_commands.add_parser("amend-item")
    amend_command.add_argument("--root", required=True)
    amend_command.add_argument("--run-id", required=True)
    amend_command.add_argument("--item-id", required=True)
    amend_command.add_argument("--replacement-json", required=True)
    amend_command.add_argument("--ruling-json", required=True)
    amend_command.add_argument("--operation-id")
    discard_command = run_commands.add_parser("discard")
    discard_command.add_argument("--root", required=True)
    discard_command.add_argument("--run-id", required=True)
    discard_command.add_argument("--reason", required=True)
    discard_command.add_argument("--actor-id", required=True)
    discard_command.add_argument("--operation-id")
    approve_command = run_commands.add_parser("approve")
    approve_command.add_argument("--root", required=True)
    approve_command.add_argument("--run-id", required=True)
    approve_command.add_argument("--input", required=True)
    approve_command.add_argument("--operation-id")
    set_limit_command = run_commands.add_parser("set-limit")
    set_limit_command.add_argument("--root", required=True)
    set_limit_command.add_argument("--run-id", required=True)
    set_limit_command.add_argument("--limit", required=True)
    set_limit_command.add_argument("--value", required=True, type=int)
    set_limit_command.add_argument("--operation-id")
    acceptance_command = run_commands.add_parser("accept")
    acceptance_command.add_argument("--root", required=True)
    acceptance_command.add_argument("--run-id", required=True)
    acceptance_command.add_argument("--report-json", required=True)
    acceptance_command.add_argument("--repositories-json", required=True)
    acceptance_command.add_argument("--operation-id")
    park_command = run_commands.add_parser("park-finding")
    park_command.add_argument("--root", required=True)
    park_command.add_argument("--run-id", required=True)
    park_command.add_argument("--finding-id", required=True)
    park_command.add_argument("--ruling-json", required=True)
    park_command.add_argument("--operation-id")
    waive_command = run_commands.add_parser("waive-finding")
    waive_command.add_argument("--root", required=True)
    waive_command.add_argument("--run-id", required=True)
    waive_command.add_argument("--finding-id", required=True)
    waive_command.add_argument("--authorization-json", required=True)
    waive_command.add_argument("--operation-id")
    adjudicate_command = run_commands.add_parser("adjudicate")
    adjudicate_command.add_argument("--root", required=True)
    adjudicate_command.add_argument("--run-id", required=True)
    adjudicate_command.add_argument("--role", choices=("item", "branch", "acceptance"), required=True)
    adjudicate_command.add_argument("--item-id")
    adjudicate_command.add_argument("--actor-id", required=True)
    adjudicate_command.add_argument("--decision", choices=("approve", "return", "reject"), required=True)
    adjudicate_command.add_argument("--rationale", required=True)
    adjudicate_command.add_argument("--cost-if-wrong", required=True)
    adjudicate_command.add_argument("--operation-id")
    resolve_finding_command = run_commands.add_parser("resolve-finding")
    resolve_finding_command.add_argument("--root", required=True)
    resolve_finding_command.add_argument("--run-id", required=True)
    resolve_finding_command.add_argument("--finding-id", required=True)
    resolve_finding_command.add_argument("--actor-id", required=True)
    resolve_finding_command.add_argument("--why", required=True)
    resolve_finding_command.add_argument("--evidence-refs-json", required=True)
    resolve_finding_command.add_argument("--operation-id")
    register_command_groups(commands)
    return parser


def _context(parsed, argv) -> dict:
    given = list(sys.argv[1:] if argv is None else argv)
    spelled = given[given.index("--root") + 1] if "--root" in given[:-1] else None  # the spelling the caller used
    return {"root": spelled or getattr(parsed, "root", None), "run_id": getattr(parsed, "run_id", None),
            "item_id": getattr(parsed, "item", None) or getattr(parsed, "item_id", None),
            "binding_id": getattr(parsed, "binding_id", None), "revision": getattr(parsed, "revision", None),
            "project_dir": getattr(parsed, "project_dir", None), "attempt_id": getattr(parsed, "attempt_id", None),
            "session": getattr(parsed, "session", None), "argv": given}


def _emit(parsed, result, code, started, input_bytes) -> None:
    """Stdout, then the offload row of the output actually emitted. Ruling HC5 (task 27h round 3): failed output is not
    counted as emitted, so a closed stdout leaves no row; the acceptance report falls back to the journal's delivery
    record instead (M4-F3)."""
    emitted_bytes = write_utf8(json.dumps(result, separators=(",", ":"), ensure_ascii=False) + "\n")
    _measure_cli(parsed, result, code, started, emitted_bytes, input_bytes)


def _decorate_blocked(result, parsed, argv):
    """A blocked decision (repair, goal handoff, model validation) names its blockers and recovery like a refusal (AUT-9)."""
    if isinstance(result, dict) and "blocked" in (result.get("status"), result.get("kind")):
        from workflow_lib.recovery import decorate_blocked
        return decorate_blocked(result, _context(parsed, argv))
    return result


def _refusal(exc: WorkflowError, parsed, argv) -> dict:
    """The error JSON of a refusal: its details plus the blocker IDs and the exact recovery (AUT-9)."""
    from workflow_lib.recovery import attach
    given = list(sys.argv[1:] if argv is None else argv)
    spelled = given[given.index("--root") + 1] if "--root" in given[:-1] else None  # the spelling the caller used
    context = {"root": spelled or getattr(parsed, "root", None), "run_id": getattr(parsed, "run_id", None),
               "item_id": getattr(parsed, "item", None) or getattr(parsed, "item_id", None),
               "binding_id": getattr(parsed, "binding_id", None), "revision": getattr(parsed, "revision", None),
               "project_dir": getattr(parsed, "project_dir", None),
               "attempt_id": getattr(parsed, "attempt_id", None),
               "session": getattr(parsed, "session", None),
               "argv": given}
    from workflow_lib.recovery import fill_text
    return {"error": exc.code, "message": fill_text(exc.message, context), **attach(exc.code, exc.details, context)}


def _early_prerequisites(root, data, run):
    """Task 27c F1 (AUT-4): the missing protection inventories (a pending human step) and the items with no declared
    verification command (a warning), reported beside the preflight report."""
    from workflow_lib.run_preflight import protection_inventory_pending, verification_command_advisories
    out = {}
    pending = protection_inventory_pending(root, data, run)
    if pending:
        out["protection_inventory_pending"] = pending
    advisories = verification_command_advisories(root, run)
    if advisories:
        out["advisories"] = advisories
    return out


def main(argv: list[str] | None = None) -> int:
    started = time.monotonic()
    parsed = None
    result = {}
    code = "ok"
    input_bytes = 0
    initial_state = None
    parser = build_parser()
    try:
        parsed = parser.parse_args(argv)
        parsed.measured_argv = list(sys.argv[1:] if argv is None else argv)
        from workflow_lib.store import HOST_CONTEXT
        HOST_CONTEXT.set(None)
        from workflow_lib.store import JOURNAL_COMMITS
        JOURNAL_COMMITS.set([])
        try:
            if isinstance(getattr(parsed, 'root', None), str):
                from workflow_lib.storage_format import checked_control_root
                checked_control_root(parsed.root)  # The spelling given, before any resolve can follow a link.
            if parsed.command == 'enforcement' and getattr(parsed, 'enforcement_command', None) == 'import-finding':
                from commands.enforcement import import_root_preflight
                parsed.checked_import_request = import_root_preflight(parsed)  # Also assigns the canonical --root.
        except WorkflowError as exc:  # Refused before the binding read: no root is read, locked, measured or recorded.
            write_utf8(json.dumps(_refusal(exc, parsed, argv), separators=(",", ":"), ensure_ascii=False) + "\n")
            return 2
        if parsed.mutation_binding_id or parsed.binding_revision is not None:
            if not parsed.mutation_binding_id or parsed.binding_revision is None or not getattr(parsed,'root',None):
                raise WorkflowError('BINDING_REQUIRED','Binding ID, revision and control root must be supplied together.')
            from workflow_lib.hosts import validate_binding
            bound=validate_binding(read_command(Path(parsed.root), parsed)['data'],parsed.mutation_binding_id,parsed.binding_revision)
            from workflow_lib.releases import release_descriptor, check_release
            parity=check_release(bound['release'],release_descriptor(),1,binding=bound)
            if parity['status'] != 'allow':raise WorkflowError('RELEASE_MISMATCH',parity['message'],parity)
            HOST_CONTEXT.set({'binding_id':parsed.mutation_binding_id,'revision':parsed.binding_revision,'release':bound['release']})
        if getattr(parsed, "root", None):
            parsed.root = str(Path(parsed.root).expanduser().resolve())
        default_id = uuid4().hex
        parsed.operation_id_explicit = bool(getattr(parsed, "operation_id", None))
        run_command = getattr(parsed, "run_command", None)
        if run_command in {"result", "abandon"}:
            default_id = f"run-{run_command}:{parsed.run_id}:{parsed.attempt_id}"
        elif run_command == "start":
            default_id = f"run-start:{parsed.run_id}"
        parsed.operation_id = getattr(parsed, "operation_id", None) or default_id
        input_bytes = _input_bytes(parsed)
        mutation = (getattr(parsed, "context_command", None) in {"set", "resolve"}
                    or getattr(parsed, "repo_command", None) == "register"
                    or getattr(parsed, "spec_command", None) in {"store", "approve"}
                    or getattr(parsed, "plan_command", None) == "validate"
                    or getattr(parsed, "build_command", None) not in {None, 'validation-plan'}
                    or getattr(parsed, "review_command", None) in {"package", "record"}
                    or run_command in {"start", "abandon", "result", "reverify"})
        mutation = mutation or run_command in {"amend-item", "discard", "approve", "set-limit", "accept", "park-finding", "waive-finding", "adjudicate", "resolve-finding"}
        mutation = mutation or getattr(parsed, "delivery_command", None) == "record"
        if mutation and getattr(parsed, "root", None):
            initial_state = read_operation_context(Path(parsed.root), parsed.operation_id)
            previous = initial_state["operations"].get(parsed.operation_id)
            if previous is not None:
                from workflow_lib.operation_integrity import verify_operation, review_operation
                requested_review = parsed.command == 'review' and getattr(parsed,'review_command',None) in {'record','package'}
                if review_operation(previous) or requested_review:
                    expected_kind = ({'record':'review.recorded','package':'review.package.prepared'}.get(
                        getattr(parsed,'review_command',None)) if parsed.command == 'review' else None)
                    if expected_kind != previous.get('kind'):
                        raise WorkflowError('OPERATION_CONFLICT','Review operation belongs to another command/action.')
                    verify_operation(previous,run_id=getattr(parsed,'run_id',None),kind=expected_kind,
                        package_hash=getattr(parsed,'package_hash',None),operation_id=parsed.operation_id)
                    if requested_review:
                        from commands.review import dispatch as check_review_replay
                        check_review_replay(parsed)
                if run_command == 'reverify' and (previous.get('kind') != 'run.reverification.started'
                        or previous['payload'].get('run_id') != parsed.run_id
                        or previous['payload'].get('attempt',{}).get('item_id') != parsed.item):
                    raise WorkflowError('OPERATION_CONFLICT','Reverification operation belongs to different run/item input.')
                if getattr(parsed, 'build_command', None) == 'extend-tests' and previous.get('kind') == 'domain.enforcement.test-extension':
                    from workflow_lib.review_driver import event_receipt
                    recorded = (previous.get('payload', {}).get('request', {}).get('record', {}) or {}).get('actor_id')
                    asked = parsed.actor_id.strip() if isinstance(parsed.actor_id, str) else None
                    if recorded != asked:
                        raise WorkflowError('OPERATION_CONFLICT', 'Operation ID belongs to an extension requested by a different actor; '
                                            'retry with the original --actor-id or a fresh operation ID.')
                    raise _OperationReplay(event_receipt(previous, True))
                raise _OperationReplay(_replay_result(initial_state, previous, Path(parsed.root)))
            initial_state = read_command(Path(parsed.root), parsed)
        # One live preflight for all approval-consuming command transitions.
        # Committed operation responses above are journal facts; fresh appends recheck evidence.
        phase = None
        if getattr(parsed, 'plan_command', None) == 'validate': phase = 'plan-validation'
        if getattr(parsed, 'plan_command', None) == 'ready': phase = 'plan-ready'
        if run_command in {'start', 'result', 'accept'}: phase = 'run-' + run_command
        build_command = getattr(parsed, 'build_command', None)
        # Inspection reads recorded proposals without refreshing or invalidating inputs.
        lists_test_changes = (build_command == 'test-change'
                              and getattr(parsed, 'test_change_command', None) == 'list')
        if build_command not in {None, 'validation-plan'} and not lists_test_changes: phase = 'build'
        if getattr(parsed, 'review_command', None): phase = 'review'
        if getattr(parsed, 'delivery_command', None): phase = 'delivery'
        if phase and getattr(parsed, 'root', None):
            gate_state = read_command(Path(parsed.root), parsed)
            if (gate_state['data'].get('spec_pair')
                    and not (run_command in {'next', 'retry'} and parsed.operation_id in gate_state['operations'])):
                from workflow_lib.repo_input_gate import require_current_inputs, inspect_current_inputs
                readonly = (getattr(parsed,'plan_command',None)=='ready' or getattr(parsed,'delivery_command',None) in {'prepare','verify'})
                check = inspect_current_inputs if readonly else require_current_inputs
                check(Path(parsed.root), gate_state, phase, getattr(parsed, 'run_id', None), lenient=False)
                initial_state = read_command(Path(parsed.root), parsed)
        if parsed.command == 'document':
            from workflow_lib.document_approvals import propose_document_change, approve_document_change
            if parsed.document_command == 'propose':
                result = propose_document_change(Path(parsed.root), parsed.repo_id, parsed.paths)
            else:
                result = approve_document_change(Path(parsed.root), parsed.proposal_hash, parsed.actor_id)
        elif parsed.command == "version":
            from workflow_lib.releases import release_descriptor
            result = release_descriptor()
        elif parsed.command == "context" and parsed.context_command == "resolve":
            if parsed.project_repo:
                if any((parsed.root, parsed.org, parsed.project, parsed.overrides, parsed.budgets)):
                    raise WorkflowError("INVALID_CONTEXT", "repository document mode cannot be combined with slice inputs or root")
                result = resolve_repository_context(Path(parsed.project_repo), Path(parsed.org_repo) if parsed.org_repo else None)
            elif parsed.org_repo:
                raise WorkflowError("INVALID_CONTEXT", "--org-repo requires --project-repo")
            elif parsed.root:
                root = Path(parsed.root).expanduser().resolve()
                state = initial_state if initial_state is not None else read_command(root, parsed)
                layers = state["data"].get("context", {})
                override_values, budget_values = _json_file(parsed.overrides), _json_file(parsed.budgets)
                source_hashes = {key: hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
                    separators=(",", ":")).encode("utf-8")).hexdigest() for key, value in layers.items()}
                indexed = bool(state.get("_storage"))
                cache = {} if indexed else dict(state["data"].get("context_projections", {}))
                projection = resolve_context_cached(layers.get("org", {}), layers.get("project", {}),
                    override_values, budget_values, cache, source_hashes,
                    cache_lookup=(lambda key: read_entity(root,'context_projections',key)) if indexed else None)
                resolved = projection["resolved"]
                source_hash = context_sources_hash(layers)
                if (not projection["cache_hit"] or state["data"].get("resolved_context") != resolved
                        or (not indexed and state["data"].get("context_projections") != cache)
                        or state["data"].get("resolved_context_source_hash") != source_hash):
                    _commit(root, state["version"], _operation_id(parsed, uuid4().hex),
                        {"kind": "context.resolution.recorded" if indexed else "context.resolved", "payload": {"resolved_context": resolved,
                         ("context_projections_delta" if indexed else "context_projections"): cache, "resolved_context_source_hash": source_hash}})
                result = {**resolved, "projection_cache_hit": projection["cache_hit"]}
            else:
                result = resolve_context(_json_file(parsed.org), _json_file(parsed.project),
                                         _json_file(parsed.overrides), _json_file(parsed.budgets))
        elif parsed.command == "context" and parsed.context_command == "set":
            root = Path(parsed.root).expanduser().resolve()
            state = initial_state if initial_state is not None else read_command(root, parsed)
            layer = _json_file(parsed.file)
            validate_context_layer(layer)
            digest = hashlib.sha256(json.dumps(layer, sort_keys=True, ensure_ascii=False,
                                               separators=(",", ":")).encode("utf-8")).hexdigest()
            context_layers = {**state["data"].get("context", {}), parsed.layer: layer}
            if state["data"].get("context", {}).get(parsed.layer) == layer:
                result = {"stored_layer": parsed.layer, "unchanged": True, "state_version": state["version"]}
            else:
                receipt = _commit(root, state["version"], _operation_id(parsed, uuid4().hex),
                                  {"kind": "context.layer.set", "payload": {"context": context_layers,
                                                                            "resolved_context": None}})
                result = {"stored_layer": parsed.layer, **receipt}
        elif parsed.command == "repo" and parsed.repo_command == "register":
            root = Path(parsed.root).expanduser().resolve()
            state = initial_state if initial_state is not None else read_command(root, parsed)
            updated = register_repo(state["data"], parsed.repo_id, parsed.location)
            location = updated["repositories"][parsed.repo_id]["location"]
            if state["data"].get("repositories", {}).get(parsed.repo_id, {}).get("location") == location:
                result = {"repo_id": parsed.repo_id, "location": location, "unchanged": True,
                          "state_version": state["version"]}
            else:
                receipt = _commit(root, state["version"], _operation_id(parsed, uuid4().hex),
                                  {"kind": "repo.registered", "payload": {"repositories": updated["repositories"]}})
                result = {"repo_id": parsed.repo_id, "location": location, **receipt}
        elif parsed.command == "spec" and parsed.spec_command in {"validate", "gaps", "render"}:
            specification = _json_file(parsed.file)
            if parsed.spec_command == "validate":
                result = validate_spec(specification)
            elif parsed.spec_command == "gaps":
                result = {"gaps": find_gaps(specification)}
            else:
                result = {"markdown": render_spec(specification)}
        elif parsed.command == "spec" and parsed.spec_command == "migrate":
            from workflow_lib.repo_input_gate import migrate_legacy_spec
            result = migrate_legacy_spec(Path(parsed.root), parsed.repo_id, parsed.path, parsed.operation_id)
        elif parsed.command == "spec" and parsed.spec_command == "store":
            root = Path(parsed.root).expanduser().resolve()
            specification = _json_file(parsed.file)
            validation = validate_spec(specification)
            state = initial_state if initial_state is not None else read_command(root, parsed)
            pair = None
            if parsed.repo_id or parsed.path:
                if not parsed.repo_id or not parsed.path:
                    raise WorkflowError("SPEC_REPO_REQUIRED", "repository storage requires --repo-id and --path")
                registered = state["data"].get("repositories", {}).get(parsed.repo_id)
                if not registered:
                    raise WorkflowError("REPO_NOT_FOUND", "register the selected repository before storing a specification")
                pair = {"repo_id": parsed.repo_id, **write_spec_pair(Path(registered["location"]), parsed.path, specification)}
            if state["data"].get("spec") == specification and state["data"].get("spec_pair") == pair:
                result = {"stored": True, "unchanged": True, "content_hash": validation["content_hash"],
                          "spec_pair": pair, "state_version": state["version"]}
            else:
                receipt = _commit(root, state["version"], _operation_id(parsed, uuid4().hex),
                                  {"kind": "spec.stored", "payload": {"spec": specification, "spec_pair": pair}})
                result = {"stored": True, "content_hash": validation["content_hash"], "spec_pair": pair, **receipt}
        elif parsed.command == "spec" and parsed.spec_command == "approve":
            root = Path(parsed.root).expanduser().resolve()
            state = initial_state if initial_state is not None else read_command(root, parsed)
            specification = state["data"].get("spec")
            if specification is None:
                raise WorkflowError("SPEC_NOT_FOUND", "store a specification before approving it")
            pair = state["data"].get("spec_pair")
            if pair:
                registered = state["data"].get("repositories", {}).get(pair["repo_id"])
                if not registered:
                    raise WorkflowError("REPO_NOT_FOUND", "specification repository is no longer registered")
                specification = assert_repo_spec_approval(Path(registered["location"]), pair)["spec"]
            approval = approval_record(specification, parsed.confirm_hash)
            if pair:
                approval.update(pair)
            approval["actor_id"] = parsed.actor_id
            if state["data"].get("approval") == approval and not state["data"].get("spec_approval_invalidated"):
                result = {"approval": approval, "unchanged": True, "state_version": state["version"]}
            else:
                receipt = _commit(root, state["version"], _operation_id(parsed, uuid4().hex),
                                  {"kind": "spec.approved", "payload": {"approval": approval, "spec_approval_invalidated": None}})
                result = {"approval": approval, **receipt}
        elif parsed.command == "plan" and parsed.plan_command == "validate":
            root = Path(parsed.root).expanduser().resolve()
            state = initial_state if initial_state is not None else read_command(root, parsed)
            specification = state["data"].get("spec")
            if specification is None:
                raise WorkflowError("SPEC_NOT_FOUND", "store and approve a specification before planning")
            specification = {**specification, "approval": state["data"].get("approval")}
            work_plan = _json_file(parsed.file)
            validation = validate_plan(specification, work_plan)
            governing = state['data'].get('governing_input_receipt')
            if governing:
                validation['governing_digest'] = governing['effective_digest']
            if state['data'].get('governing_reassessment_required') and not (parsed.governing_reassessment or '').strip():
                raise WorkflowError('GOVERNING_REASSESSMENT_REQUIRED', 'provide --governing-reassessment with the plan and verification impact')
            if parsed.governing_reassessment:
                validation['governing_reassessment'] = parsed.governing_reassessment
            if state["data"].get("plan") == work_plan and state["data"].get("plan_validation") == validation:
                result = {"validation": validation, "unchanged": True, "state_version": state["version"]}
            else:
                receipt = _commit(root, state["version"], _operation_id(parsed, uuid4().hex),
                                  {"kind": "plan.validated", "payload": {"plan": work_plan, "plan_validation": validation}})
                result = {"validation": validation, **receipt}
        elif parsed.command == "plan" and parsed.plan_command == "ready":
            root = Path(parsed.root).expanduser().resolve()
            state = initial_state if initial_state is not None else read_command(root, parsed)
            work_plan = state["data"].get("plan")
            if work_plan is None:
                raise WorkflowError("PLAN_NOT_FOUND", "validate and store a plan before requesting eligible items")
            specification = state["data"].get("spec")
            approval = state["data"].get("approval")
            if specification is None or not approval or approval.get("content_hash") != content_hash(specification):
                raise WorkflowError("PLAN_STALE", "the approved specification changed since plan validation")
            if state["data"].get("plan_validation", {}).get("spec_hash") != content_hash(specification):
                raise WorkflowError("PLAN_STALE", "the plan no longer matches the current specification")
            completed = cli_json(parsed.completed)
            if not isinstance(completed, list) or any(not isinstance(item, str) for item in completed):
                raise WorkflowError("INVALID_COMPLETED_IDS", "completed must be a JSON array of work-item IDs")
            result = {"ready": ready_items(work_plan, set(completed))}
        elif parsed.command == "run" and parsed.run_command == "start":
            root = Path(parsed.root).expanduser().resolve()
            state = initial_state if initial_state is not None else read_command(root, parsed)
            data = state["data"]
            existing = data.get("runs", {}).get(parsed.run_id)
            if existing:
                result = run_summary(existing,control_root=Path(parsed.root))
            else:
                run_state = start_run(data, parsed.run_id, data.get("plan", {}))
                if parsed.actor_id:
                    run_state["actors"] = {"implementer": parsed.actor_id}
                from workflow_lib.run_preflight import preflight
                preflight_report = preflight(root, data, run_state)  # AUT-4: every prerequisite, all items at once
                receipt = _commit(root, state["version"], _operation_id(parsed, f"run-start:{parsed.run_id}"),
                                  {"kind": "run.started", "payload": {"run": run_state}})
                result = {**receipt, **run_summary(run_state,control_root=Path(parsed.root)), "preflight": preflight_report}
                from workflow_lib.run_preflight import effect_limits_pending
                pending = effect_limits_pending(root, run_state)  # AUT-4: a human sets the effect limits before any worker runs
                if pending:
                    result["effect_limits_pending"] = pending
                result.update(_early_prerequisites(root, data, run_state))
                from workflow_lib.run_preflight import governing_inputs_advisory  # task 27i-2 (IB4): no new stop
                governing = governing_inputs_advisory(run_state)
                if governing:
                    result["governing_inputs_advisory"] = governing
        elif parsed.command == "run" and parsed.run_command in {"next", "retry"}:
            root = Path(parsed.root).expanduser().resolve()
            from workflow_lib.context_preparation import read_context_state,prepare_context,commit_prepared_attempt
            state = initial_state if initial_state is not None else read_context_state(root, run_id=parsed.run_id, operation_id=parsed.operation_id)
            data = state["data"]
            run = data.get("runs", {}).get(parsed.run_id)
            if run is None:
                raise WorkflowError("RUN_NOT_FOUND", f"unknown run {parsed.run_id}")
            parsed.max_bytes = explicit_brief_budget(parsed.max_bytes, data=data, run=run)
            if (parsed.item and run.get("active_attempt")
                    and parsed.item != run["active_attempt"]["item_id"]):
                raise WorkflowError("ITEM_INELIGIBLE", "another work item has the active attempt")
            operation_id = _operation_id(parsed, uuid4().hex)
            previous = operation_lookup(root, operation_id, state)
            if previous is not None:
                prior_attempt = previous.get("payload", {}).get("attempt", {})
                if (previous.get("kind") == "run.attempt.issued"
                        and previous.get("payload", {}).get("run_id") == parsed.run_id
                        and run.get("active_attempt")
                        and run["active_attempt"].get("token") == prior_attempt.get("token")):
                    result = _run_brief(run, [run["active_attempt"]["item_id"]], parsed.max_bytes, root=root,state=state)
                else:
                    result = {**run_summary(run,control_root=Path(parsed.root)), "replayed": True,
                              "operation_id": operation_id, "event_sequence": previous["sequence"],
                              "attempt_issued": False}
            else:
                if parsed.run_command == "retry":
                    item_id = parsed.item or (run.get("active_attempt") or {}).get("item_id")
                    if not item_id or not run["items"].get(item_id, {}).get("attempts"):
                        raise WorkflowError("NO_PREVIOUS_ATTEMPT", "retry requires a prior attempt for the item")
                    last = run["items"][item_id]["attempts"][-1]
                    if last["status"] == "active" or run.get("active_attempt"):
                        from workflow_lib.runs import attempt_active_refusal  # task 27e: name it; its result comes first
                        raise attempt_active_refusal(run, "record the active attempt's result before retrying",
                                                     command="retry", requested_item_id=item_id)
                elif run.get("active_attempt"):
                    result = _run_brief(run, [run["active_attempt"]["item_id"]], parsed.max_bytes, root=root,state=state)
                if not run.get("active_attempt"):
                    if parsed.run_command != "retry" and parsed.item:
                        item_id = parsed.item
                    elif parsed.run_command != "retry":
                        completed = {key for key, value in run["items"].items() if value["status"] == "complete"}
                        candidates = ready_items(run["plan"], completed)
                        if not candidates:
                            from workflow_lib.runs import no_eligible_work  # task 27i-2 (IB3): name what is pending
                            raise no_eligible_work(run)
                        item_id = candidates[0]["id"]
                if not run.get("active_attempt"):
                    if not any(entry.get("attempts") for entry in run["items"].values()):
                        # AUT-4: gates and protected paths are checked once more before the first attempt.
                        from workflow_lib.run_preflight import preflight, refuse_if_blocked
                        refuse_if_blocked(preflight(root, data, run, parts=("gates", "protected")))
                    # AUT-11: an updated host executable is re-pinned between attempts, never inside one.
                    from workflow_lib.native_runtime import repin_run_backends
                    if repin_run_backends(root, parsed.run_id, run):
                        state = read_context_state(root, run_id=parsed.run_id, operation_id=parsed.operation_id)
                        data = state["data"]
                        run = data["runs"][parsed.run_id]
                    updated = issue_attempt(run, item_id)
                    token = updated["active_attempt"]["token"]
                    stage=updated['plan'].get('stage',{'name':'implementation','required_slices':[]})
                    envelope=assemble_brief(updated,updated.get('context',{}),stage,[item_id],parsed.max_bytes)
                    prepared=prepare_context(root,updated,envelope,[item_id],stage=stage.get('name','implementation'),state=state,max_bytes=parsed.max_bytes)
                    brief_result = _run_brief(updated,[item_id],parsed.max_bytes,root=root,prepared=prepared)
                    response = commit_prepared_attempt(root,prepared,operation_id,
                        {"kind": "run.attempt.issued", "payload": {"run_id": parsed.run_id,
                                                                       "attempt": updated["active_attempt"]}})
                    if not response["replayed"]:
                        result = brief_result
                    else:
                        committed_run = response["state"]["data"]["runs"][parsed.run_id]
                        if (parsed.item and committed_run.get("active_attempt")
                                and parsed.item != committed_run["active_attempt"]["item_id"]):
                            raise WorkflowError("ITEM_INELIGIBLE", "another work item has the active attempt")
                        committed_attempt = response["event"].get("payload", {}).get("attempt", {})
                        if (response["event"].get("kind") == "run.attempt.issued"
                                and response["event"].get("payload", {}).get("run_id") == parsed.run_id
                                and committed_run.get("active_attempt")
                                and committed_run["active_attempt"].get("token") == committed_attempt.get("token")):
                            result = _run_brief(committed_run, [committed_run["active_attempt"]["item_id"]],
                                                parsed.max_bytes, root=root,state=response['state'])
                        else:
                            result = {**run_summary(committed_run,control_root=Path(parsed.root)), "replayed": True,
                                      "operation_id": operation_id, "event_sequence": response["event"]["sequence"],
                                      "attempt_issued": False}
        elif parsed.command == 'run' and parsed.run_command == 'reverify':
            from workflow_lib.reverification import begin_reverification
            root = Path(parsed.root).expanduser().resolve()
            from workflow_lib.context_preparation import read_context_state,prepare_context,commit_prepared_attempt
            state = initial_state if initial_state is not None else read_context_state(root, run_id=parsed.run_id, operation_id=parsed.operation_id)
            run = state['data'].get('runs',{}).get(parsed.run_id)
            if run is None: raise WorkflowError('RUN_NOT_FOUND','Known run required.')
            parsed.max_bytes = explicit_brief_budget(parsed.max_bytes, data=state['data'], run=run)
            updated = begin_reverification(run,parsed.item)
            stage=updated['plan'].get('stage',{'name':'implementation','required_slices':[]})
            envelope=assemble_brief(updated,updated.get('context',{}),stage,[parsed.item],parsed.max_bytes)
            prepared=prepare_context(root,updated,envelope,[parsed.item],stage=stage.get('name','implementation'),state=state,max_bytes=parsed.max_bytes)
            view=_run_brief(updated,[parsed.item],parsed.max_bytes,root=root,prepared=prepared)
            response=commit_prepared_attempt(root,prepared,parsed.operation_id,{'kind':'run.reverification.started',
                'payload':{'run_id':parsed.run_id,'attempt':updated['active_attempt'],
                    'prior_token':run['items'][parsed.item]['attempts'][-1]['token']}})
            if response['replayed']:raise _OperationReplay(_replay_result(response['state'],response['event'],Path(parsed.root)))
            result={**view,'state_version':response['state']['version'],'event_sequence':response['event']['sequence'],
                'operation_id':parsed.operation_id,'replayed':False}
        elif parsed.command == "run" and parsed.run_command in {"status", "summary"}:
            root = Path(parsed.root).expanduser().resolve()
            state = initial_state if initial_state is not None else read_command(root, parsed)
            run = state["data"].get("runs", {}).get(parsed.run_id)
            if run is None:
                raise WorkflowError("RUN_NOT_FOUND", f"unknown run {parsed.run_id}")
            settings = settings_for(state["data"])
            result = {**run_summary(run,control_root=Path(parsed.root)), "limits": effective_limits(settings, run)}
            if settings.get("uncommitted"):
                result["limits_settings_uncommitted"] = True
            if settings.get("unavailable"):
                result["limits_settings_unavailable"] = settings["reason"]
        elif parsed.command == "run" and parsed.run_command == "brief":
            root = Path(parsed.root).expanduser().resolve()
            from workflow_lib.context_preparation import read_context_state
            state = initial_state if initial_state is not None else read_context_state(root, run_id=parsed.run_id, operation_id=parsed.operation_id)
            run = state["data"].get("runs", {}).get(parsed.run_id)
            if run is None:
                raise WorkflowError("RUN_NOT_FOUND", f"unknown run {parsed.run_id}")
            parsed.max_bytes = explicit_brief_budget(parsed.max_bytes, data=state["data"], run=run)
            if run.get("active_attempt"):
                active_item = run["active_attempt"]["item_id"]
                if parsed.item and parsed.item != active_item:
                    raise WorkflowError("ITEM_INELIGIBLE", "another work item has the active attempt")
                selected = [active_item]
            elif parsed.item:
                selected = [parsed.item]
            else:
                completed = {key for key, value in run["items"].items() if value["status"] == "complete"}
                candidates = ready_items(run["plan"], completed)
                selected = [candidates[0]["id"]] if candidates else []
            result = _run_brief(run, selected, parsed.max_bytes, root=root, representation=parsed.representation, output_mode=parsed.output_mode,state=state)
            from workflow_lib.context_checkpoints import checkpoint_read
            result = checkpoint_read(root, result, {'consumer_id': parsed.consumer_id, 'run_id': run['id'],
                'stage': result['stage'], 'role': 'cli', 'task_ids': selected},
                since=parsed.since_checkpoint, full=parsed.full_context)
        elif parsed.command == "run" and parsed.run_command == "inspect":
            root = Path(parsed.root).expanduser().resolve()
            run = read_command(root, parsed)["data"].get("runs", {}).get(parsed.run_id)
            if run is None:
                raise WorkflowError("RUN_NOT_FOUND", f"unknown run {parsed.run_id}")
            from workflow_lib.run_archives import read_run
            result = {"run": read_run(root,parsed.run_id)}
        elif parsed.command == "run" and parsed.run_command == "abandon":
            root = Path(parsed.root).expanduser().resolve()
            state = initial_state if initial_state is not None else read_command(root, parsed)
            data = state["data"]
            run = data.get("runs", {}).get(parsed.run_id)
            if run is None:
                raise WorkflowError("RUN_NOT_FOUND", f"unknown run {parsed.run_id}")
            updated = abandon_attempt(run, parsed.attempt_id)
            _commit(root, state["version"], _operation_id(parsed, f"run-abandon:{parsed.run_id}:{parsed.attempt_id}"),
                    {"kind": "run.attempt.abandoned", "payload": {"run_id": parsed.run_id,
                                                                      "token": parsed.attempt_id}})
            result = run_summary(updated,control_root=Path(parsed.root))
        elif parsed.command == "run" and parsed.run_command == "result":
            root = Path(parsed.root).expanduser().resolve()
            state = initial_state if initial_state is not None else read_command(root, parsed)
            data = state["data"]
            run = data.get("runs", {}).get(parsed.run_id)
            if run is None:
                raise WorkflowError("RUN_NOT_FOUND", f"unknown run {parsed.run_id}")
            submission = cli_json(parsed.result)
            item_id = (run.get("active_attempt") or {}).get("item_id")
            updated = record_result(run, parsed.attempt_id, submission)
            _commit(root, state["version"], _operation_id(parsed, f"run-result:{parsed.run_id}:{parsed.attempt_id}"),
                    {"kind": "run.result.recorded", "payload": {"run_id": parsed.run_id,
                        "token": parsed.attempt_id, "result": submission,
                        "verified": updated["items"][item_id]["status"] == "complete",
                        "verifier_proof_id": submission.get("verifier_proof_id")}})
            result = run_summary(updated,control_root=Path(parsed.root))
        elif parsed.command == "run" and parsed.run_command == "gate-status":
            state = initial_state if initial_state is not None else read_command(Path(parsed.root), parsed)
            run = state["data"].get("runs", {}).get(parsed.run_id)
            if run is None:
                raise WorkflowError("RUN_NOT_FOUND", f"unknown run {parsed.run_id}")
            result = gate_status(run,control_root=Path(parsed.root))
        elif parsed.command == "run" and parsed.run_command == "preflight":
            state = initial_state if initial_state is not None else read_command(Path(parsed.root), parsed)
            run = state["data"].get("runs", {}).get(parsed.run_id)
            if run is None:
                raise WorkflowError("RUN_NOT_FOUND", f"unknown run {parsed.run_id}")
            from workflow_lib.run_preflight import effect_limits_pending, preflight
            result = {"run_id": parsed.run_id, **preflight(Path(parsed.root), state["data"], run)}
            pending = effect_limits_pending(Path(parsed.root), run)  # AUT-4: a human sets the effect limits before any worker runs
            if pending:
                result["effect_limits_pending"] = pending
            result.update(_early_prerequisites(Path(parsed.root), state["data"], run))
        elif parsed.command == "run" and parsed.run_command == "amend-item":
            state = initial_state if initial_state is not None else read_command(Path(parsed.root), parsed)
            run = state["data"].get("runs", {}).get(parsed.run_id)
            if run is None:
                raise WorkflowError("RUN_NOT_FOUND", f"unknown run {parsed.run_id}")
            updated = amend_item(run, parsed.item_id, cli_json(parsed.replacement_json), cli_json(parsed.ruling_json))
            payload = {"run_id": parsed.run_id, "plan": updated["plan"], "amendment": updated["amendments"][-1]}
            if "approval_hash" in payload["amendment"]:
                payload["approval_hash"] = payload["amendment"]["approval_hash"]
            receipt = _commit(Path(parsed.root), state["version"], parsed.operation_id,
                {"kind": "run.item.amended", "payload": payload})
            result = {"amendment": updated["amendments"][-1],
                      "state_version": receipt["state_version"]}
        elif parsed.command == "run" and parsed.run_command == "discard":
            state = initial_state if initial_state is not None else read_command(Path(parsed.root), parsed)
            run = state["data"].get("runs", {}).get(parsed.run_id)
            if run is None:
                raise WorkflowError("RUN_NOT_FOUND", f"unknown run {parsed.run_id}")
            discarded = discard_run(run, parsed.reason, parsed.actor_id)
            receipt = _commit(Path(parsed.root), state["version"], parsed.operation_id,
                {"kind": "run.discarded", "payload": {"run_id": parsed.run_id,
                    "reason": discarded["discard_reason"], "actor_id": parsed.actor_id}})
            result = {**run_summary(discarded,control_root=Path(parsed.root)), "state_version": receipt["state_version"]}
        elif parsed.command == "run" and parsed.run_command == "approve":
            state = initial_state if initial_state is not None else read_command(Path(parsed.root), parsed)
            run = state["data"].get("runs", {}).get(parsed.run_id)
            if run is None:
                raise WorkflowError("RUN_NOT_FOUND", f"unknown run {parsed.run_id}")
            submission = cli_json_file(parsed.input)
            updated = record_human_approval(run, submission)
            key = approval_key(submission["kind"], submission["subject"])
            approval = updated["human_approvals"][key]
            receipt = _commit(Path(parsed.root), state["version"], parsed.operation_id,
                {"kind": "run.approval.recorded", "payload": {"run_id": parsed.run_id, "approval": approval}})
            result = {"approval": approval, "subject_hash": key, "state_version": receipt["state_version"]}
        elif parsed.command == "run" and parsed.run_command == "set-limit":
            state = initial_state if initial_state is not None else read_command(Path(parsed.root), parsed)
            run = state["data"].get("runs", {}).get(parsed.run_id)
            if run is None:
                raise WorkflowError("RUN_NOT_FOUND", f"unknown run {parsed.run_id}")
            # Every limit check happens here, never in a reducer: replay stores the recorded value.
            if run.get("status") != "active":
                raise WorkflowError("RUN_NOT_ACTIVE", f"run {parsed.run_id} is {run.get('status')}; limits change only on an active run")
            validate_limit_value(parsed.limit, parsed.value)
            settings = settings_for(state["data"])
            if settings.get("unavailable"):
                raise WorkflowError("SETTINGS_UNAVAILABLE", "The project value is unknown, so an override cannot be checked: "
                                    + settings["reason"], {"reason": settings["reason"]})
            if parsed.value > effective_limit(parsed.limit, settings=settings)["value"]:
                require_human_approval(run, "limit-override",
                                       {"run_id": parsed.run_id, "limit": parsed.limit, "value": parsed.value})
            receipt = _commit(Path(parsed.root), state["version"], parsed.operation_id,
                {"kind": "run.limit.overridden", "payload": {"run_id": parsed.run_id, "limit": parsed.limit,
                                                              "value": parsed.value}})
            result = {"limit": effective_limit(parsed.limit, settings=settings,
                                               run={"limit_overrides": {parsed.limit: parsed.value}}),
                      "state_version": receipt["state_version"]}
        elif parsed.command == "run" and parsed.run_command == "accept":
            state = initial_state if initial_state is not None else read_command(Path(parsed.root), parsed)
            run = state["data"].get("runs", {}).get(parsed.run_id)
            if run is None:
                raise WorkflowError("RUN_NOT_FOUND", f"unknown run {parsed.run_id}")
            acceptance = accept_requirements(run, cli_json(parsed.report_json), cli_json(parsed.repositories_json), control_root=Path(parsed.root))
            receipt = _commit(Path(parsed.root), state["version"], parsed.operation_id,
                {"kind": "acceptance.recorded", "payload": {"run_id": parsed.run_id, "acceptance": acceptance}})
            result = {**acceptance, "state_version": receipt["state_version"]}
        elif parsed.command == "run" and parsed.run_command == "park-finding":
            state = initial_state if initial_state is not None else read_command(Path(parsed.root), parsed)
            run = state["data"].get("runs", {}).get(parsed.run_id)
            if run is None:
                raise WorkflowError("RUN_NOT_FOUND", f"unknown run {parsed.run_id}")
            updated = park_finding(run, parsed.finding_id, cli_json(parsed.ruling_json))
            ruling = next(value["ruling"] for value in updated["unresolved_findings"] if value["id"] == parsed.finding_id)
            receipt = _commit(Path(parsed.root), state["version"], parsed.operation_id,
                {"kind": "finding.parked", "payload": {"run_id": parsed.run_id, "finding_id": parsed.finding_id,
                 "ruling": ruling}})
            result = {"finding_id": parsed.finding_id, "status": "parked", "state_version": receipt["state_version"]}
        elif parsed.command == "run" and parsed.run_command == "waive-finding":
            state = initial_state if initial_state is not None else read_command(Path(parsed.root), parsed)
            run = state["data"].get("runs", {}).get(parsed.run_id)
            if run is None:
                raise WorkflowError("RUN_NOT_FOUND", f"unknown run {parsed.run_id}")
            authorization = cli_json(parsed.authorization_json)
            waive_finding(run, parsed.finding_id, authorization)
            receipt = _commit(Path(parsed.root), state["version"], parsed.operation_id,
                {"kind": "finding.waived", "payload": {"run_id": parsed.run_id,
                 "finding_id": parsed.finding_id, "authorization": authorization}})
            result = {"finding_id": parsed.finding_id, "status": "waived", "state_version": receipt["state_version"]}
        elif parsed.command == "run" and parsed.run_command == "adjudicate":
            state = initial_state if initial_state is not None else read_command(Path(parsed.root), parsed)
            run = state["data"].get("runs", {}).get(parsed.run_id)
            if run is None:
                raise WorkflowError("RUN_NOT_FOUND", f"unknown run {parsed.run_id}")
            adjudication = record_adjudication(run, parsed.role, parsed.actor_id, parsed.decision,
                parsed.rationale, parsed.cost_if_wrong, parsed.item_id)
            receipt = _commit(Path(parsed.root), state["version"], parsed.operation_id,
                {"kind": "review.adjudicated", "payload": {"run_id": parsed.run_id,
                    "adjudication": adjudication}})
            result = {**adjudication, "state_version": receipt["state_version"]}
        elif parsed.command == "run" and parsed.run_command == "resolve-finding":
            state = initial_state if initial_state is not None else read_command(Path(parsed.root), parsed)
            run = state["data"].get("runs", {}).get(parsed.run_id)
            if run is None:
                raise WorkflowError("RUN_NOT_FOUND", f"unknown run {parsed.run_id}")
            updated = resolve_finding(run, parsed.finding_id, parsed.actor_id, parsed.why,
                                      cli_json(parsed.evidence_refs_json))
            resolution = next(value["resolution"] for value in updated["unresolved_findings"]
                              if value["id"] == parsed.finding_id)
            receipt = _commit(Path(parsed.root), state["version"], parsed.operation_id,
                {"kind": "finding.resolved", "payload": {"run_id": parsed.run_id,
                 "finding_id": parsed.finding_id, "resolution": resolution}})
            result = {"finding_id": parsed.finding_id, "status": "resolved", "state_version": receipt["state_version"]}
        elif parsed.command == 'setup':
            from workflow_lib.project_setup import inspect_project_setup, initialize_project_documents
            if parsed.setup_command == 'inspect':
                result = inspect_project_setup(Path(parsed.project_dir))
            elif parsed.setup_command == 'ground-check':
                from workflow_lib.ground_interview import inspect_ground_interview
                result = inspect_ground_interview(Path(parsed.project_dir))
                from workflow_lib.bootstrap import discover_project
                from workflow_lib.run_preflight import declared_report_warnings
                warnings = declared_report_warnings(discover_project(Path(parsed.project_dir)))
                if warnings:
                    result = {**result, "warnings": warnings}
            else:
                result = initialize_project_documents(Path(parsed.project_dir), _json_file(parsed.choice), parsed.operation_id,
                                                      Path(parsed.root) if parsed.root else None)
        elif parsed.command == "build":
            result = dispatch_command_group(parsed)
        elif parsed.command in {"review", "delivery", "issues", "migrate", "stats", "ingest", "docs", "harden", "host", "repair", "improve", "pr", "context-artifact", "state", "enforcement"}:
            result = dispatch_command_group(parsed)
        else:
            parser.error("select a supported command")
        result = _decorate_blocked(result, parsed, argv)
    except _OperationReplay as exc:
        result = _decorate_blocked(exc.result, parsed, argv)  # a replayed blocked decision names its recovery too (AUT-9)
    except WorkflowError as exc:
        code = "error"
        result = _refusal(exc, parsed, argv)
        _emit(parsed, result, code, started, input_bytes)
        return 2
    except (CliInputError, OSError, UnicodeDecodeError) as exc:
        # CLI JSON input that could not be read, decoded or parsed (raised at the cli_input boundary).
        code = "error"
        result = {"error": "INVALID_INPUT", "message": str(exc)}
        if isinstance(exc, CliInputError) and exc.value is not None:  # name the option and the recovery (AUT-9)
            from workflow_lib.cli_input import input_refusal, option_of
            message, details = input_refusal(exc, sys.argv[1:] if argv is None else argv, option_of(parser, parsed, exc))
            result = _refusal(WorkflowError("INVALID_INPUT", message, details), parsed, argv)
        _emit(parsed, result, code, started, input_bytes)
        return 2
    except ValueError as exc:
        # Raised by command validation or runtime work (including a JSONDecodeError from stored data), not by CLI input.
        code = "error"
        result = {"error": "REQUEST_REJECTED", "exception": type(exc).__name__, "message": str(exc)}
        _emit(parsed, result, code, started, input_bytes)
        return 2
    _emit(parsed, result, code, started, input_bytes)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
