"""Review package and independent reviewer record commands."""

from __future__ import annotations

import argparse
import hashlib
import json
from workflow_lib.cli_input import cli_json, cli_json_file
from pathlib import Path
from workflow_lib.storage_access import read_command, read_current, operation_lookup, read_history, read_entity

from workflow_lib.reviews import correction_impact, prepare_review, record_review
from workflow_lib.pr_reviews import (prepare_pr_review, read_pr_snapshot, validate_pr_snapshot,
                                     record_pr_review, record_pr_human_decision, current_pr_inputs, _hash)
from workflow_lib.github_pr import GithubClient
from workflow_lib.store import WorkflowError, transact


def register_commands(parser: argparse.ArgumentParser) -> None:
    review = parser.add_parser("review")
    actions = review.add_subparsers(dest="review_command", required=True)
    for name in ('model-proposal', 'authorize-model', 'revoke-model', 'model-authorizations'):
        action = actions.add_parser(name)
        action.add_argument('--root', required=True)
        action.add_argument('--run-id', required=True)
        if name != 'model-authorizations':
            action.add_argument('--input', required=True)
        if name == 'model-proposal':
            action.add_argument('--binding-id')  # the implementer's binding; required for a shipped-mapping input
            # Task 27h (HB5): the host states it cannot know its implementer model; the proposal then says so.
            action.add_argument('--implementer-model-unknown', action='store_true')
        if name in {'authorize-model', 'revoke-model'}:
            action.add_argument('--operation-id', required=True)
            action.add_argument('--expected-version', type=int)
    for name in ('summary','escaped-defect','reuse'):
        action=actions.add_parser(name)
        scope=action.add_mutually_exclusive_group(required=True)
        scope.add_argument('--root')
        scope.add_argument('--session')
        action.add_argument('--run-id')
        if name!='summary':
            action.add_argument('--input',required=True)
            action.add_argument('--operation-id',required=True)
    for name in ('adopt','assess-risk','contract','rationale','prerequisites','dispatch','coverage'):
        action=actions.add_parser(name)
        action.add_argument('--root',required=True)
        action.add_argument('--run-id',required=True)
        action.add_argument('--input',required=True)
        action.add_argument('--operation-id',required=name not in {'prerequisites','coverage'})
        action.add_argument('--expected-version',type=int)
        if name=='coverage':  # task 27j item 2: refuse an incomplete scope by name instead of answering ok
            action.add_argument('--require-complete',action='store_true')
    for name in ('start','status','next','report','recover','repair-proposal','authorize-repair'):
        action=actions.add_parser(name)
        action.add_argument('--session',required=True)
        if name=='start':
            action.add_argument('--repository',required=True)
            action.add_argument('--input',required=True)
        if name in {'recover','repair-proposal','authorize-repair'}:
            action.add_argument('--input',required=True)
            action.add_argument('--operation-id',required=True)
        if name=='next':
            action.add_argument('--input')
            action.add_argument('--operation-id')
            action.add_argument('--execute',action='store_true')
    package = actions.add_parser("package")
    package.add_argument("--root", required=True)
    package.add_argument("--run-id", required=True)
    package.add_argument("--role", choices=("item", "branch", "acceptance"), required=True)
    package.add_argument("--repositories-json", required=True)
    package.add_argument("--prior-findings-json", default="[]")
    package.add_argument("--item")
    package.add_argument("--input-paths-json")
    package.add_argument("--operation-id")
    pr_package = actions.add_parser('pr-package')
    pr_package.add_argument('--root', required=True)
    pr_package.add_argument('--run-id', required=True)
    pr_package.add_argument('--repository', required=True)
    pr_package.add_argument('--operation-id')
    record = actions.add_parser("record")
    record.add_argument("--root", required=True)
    record.add_argument("--run-id", required=True)
    record.add_argument("--package-hash", required=True)
    record.add_argument("--actor-id", required=True)
    record.add_argument("--invocation-ref", required=True)
    source = record.add_mutually_exclusive_group(required=True)
    source.add_argument("--report-json")
    # Task 27d W4-F3: the report from the dispatch receipt's own output_ref, with exactly the seal's fence rule.
    source.add_argument("--report-from-receipt", action="store_true")
    record.add_argument("--tool-available", action="store_true")
    record.add_argument("--operation-id")
    record.add_argument("--model-invocation-id")
    human = actions.add_parser('pr-human-decision')
    human.add_argument('--root', required=True)
    human.add_argument('--run-id', required=True)
    human.add_argument('--package-hash', required=True)
    human.add_argument('--actor-id', required=True)
    human.add_argument('--finding-id', required=True)
    human.add_argument('--choice', required=True)
    human.add_argument('--rationale', required=True)
    human.add_argument('--provenance-json')
    human.add_argument('--operation-id', required=True)
    impact = actions.add_parser("impact")
    impact.add_argument("--root", required=True)
    impact.add_argument("--run-id", required=True)
    impact.add_argument("--changed-inputs-json", required=True)


def _refuse_unissued(parsed, record) -> None:
    """Task 27h round 1 (HC1): the independence and rationale the person approves are re-derived from the selection and
    the run's implementer evidence; a proposal claiming anything else is refused. An authorization already recorded is
    not checked again, so its retry replays as before."""
    proposal = record.get('proposal') if isinstance(record, dict) else None
    if not (isinstance(proposal, dict) and isinstance(proposal.get('selection'), dict)):
        return
    from workflow_lib.storage_scopes import EntityQuery
    state = read_current(Path(parsed.root), run_id=parsed.run_id,
                         queries=(EntityQuery('host_bindings', (('run_id', parsed.run_id),)),))
    run = state['data'].get('runs', {}).get(parsed.run_id) or {}
    if proposal.get('proposal_hash') in (run.get('review_model_authorizations') or {}):
        return
    from workflow_lib.review_proposals import require_issued_claims
    require_issued_claims(Path(parsed.root), state['data'], {**run, 'id': run.get('id', parsed.run_id)}, proposal)


def _refuse_unclaimed_named(parsed, record) -> None:
    """Review M6 (task 27d): a new schema-1 named proposal carries no independence claim, so it cannot be admitted for
    a run whose settings require a different reviewer model. An authorization already recorded is not checked again,
    so its retry replays as before. The journal reducer is unchanged: recorded events still replay."""
    from workflow_lib.review_authorizations import SHIPPED_FIELDS
    from workflow_lib.reviewer_selection import SETTING
    proposal = record.get('proposal') if isinstance(record, dict) else None
    if not (isinstance(proposal, dict) and proposal.get('schema_version') == 1
            and not any(key in proposal for key in SHIPPED_FIELDS)):
        return
    from workflow_lib.storage_scopes import EntityQuery  # a v2 scoped read omits host bindings: read the run's explicitly
    state = read_current(Path(parsed.root), run_id=parsed.run_id,
                         queries=(EntityQuery('host_bindings', (('run_id', parsed.run_id),)),))
    run = state['data'].get('runs', {}).get(parsed.run_id) or {}
    if proposal.get('proposal_hash') in (run.get('review_model_authorizations') or {}):
        return
    from workflow_lib.review_proposals import _implementer_binding, _require_different
    if _require_different(state['data']):
        # Review N1 (round 4): the recovery is a current proposal (`unclaimed_named`), never turning the setting off.
        details = {'setting': SETTING, 'unclaimed_named': True, 'run_id': parsed.run_id,
                   'blocker_ids': ['setting:' + SETTING]}
        binding = _implementer_binding(state['data'], {**run, 'id': run.get('id', parsed.run_id)}, None, required=False)
        found = [key for key, value in (state['data'].get('host_bindings') or {}).items() if value is binding]
        if binding is not None and found:
            details['binding_id'] = found[0]
        raise WorkflowError('REVIEW_AUTHORIZATION_BLOCKED',
                            'This named proposal records no reviewer independence and ' + SETTING + ' requires a different '
                            'model: prepare a new proposal with review model-proposal, which compares the model with the '
                            'implementer.', details)


def _shipped_input(parsed) -> bool:
    selection = cli_json_file(parsed.input)
    return isinstance(selection, dict) and selection.get('mapping') == 'shipped'


def _run_view(root, run_id):
    """The run as read now, for comparing questions before and after a review; None when unreadable."""
    try:
        return read_current(root, run_id=run_id)['data'].get('runs', {}).get(run_id)
    except Exception:
        return None


def _announce_questions(result, before, after, root, run_id):
    """Task 27g F4 (ruling BX4): a review that opened a reviewer question says so, with the person's answer as the
    recovery and what the question made stale. The journal and the library result are unchanged."""
    if not isinstance(result, dict) or not isinstance(before, dict) or not isinstance(after, dict):
        return result
    from workflow_lib.prerequisite_recovery import questions_opened
    opened = questions_opened(before, after, root, run_id)
    return {**result, 'questions_opened': opened} if opened else result


def _host_prompt_advisory(result):
    """Task 27i-3 (AUT-8, CX4-F1): a dispatch whose --input carried a `prompt` says that DevFlow ignored it. The reviewer got
    DevFlow's fixed brief only; the receipt keeps the prompt's sha256, never its text."""
    if not isinstance(result, dict):
        return result
    advisories = []
    ignored = result.get('host_prompt_ignored')
    if isinstance(ignored, dict):
        advisories.append({'reason_code': 'HOST_PROMPT_IGNORED', 'sha256': ignored.get('sha256'),
                           'message': 'The dispatch input named a prompt. DevFlow ignored it: the reviewer received only '
                                      'DevFlow\'s fixed brief for its role and perspective. Leave prompt out of review '
                                      'dispatch input.'})
    ignored = result.get('host_task_ignored')
    if isinstance(ignored, dict):  # review I1: free text in the task facts
        advisories.append({'reason_code': 'HOST_TASK_TEXT_IGNORED', 'sha256': ignored.get('sha256'),
                           'fields': ignored.get('fields'),
                           'message': 'The dispatch task facts held free text (' + ', '.join(ignored.get('fields') or [])
                                      + '). DevFlow replaced it: a reviewer receives only ids and repository references '
                                        'from task facts.'})
    return {**result, 'advisories': [*(result.get('advisories') or []), *advisories]} if advisories else result


def dispatch(parsed: argparse.Namespace) -> dict:
    if parsed.review_command in {'model-proposal', 'authorize-model', 'revoke-model', 'model-authorizations'}:
        from workflow_lib.review_authorizations import propose_authorization
        from .journal import commit
        if parsed.review_command in {'authorize-model', 'revoke-model'}:
            record = cli_json_file(parsed.input)
            action = 'review-model-authorize' if parsed.review_command == 'authorize-model' else 'review-model-revoke'
            if parsed.review_command == 'authorize-model':
                _refuse_unclaimed_named(parsed, record)
                _refuse_unissued(parsed, record)
            return commit(parsed, 'domain.enforcement.' + action, {'run_id': parsed.run_id, 'record': record})
        proposing = parsed.review_command == 'model-proposal'
        shipped = proposing and _shipped_input(parsed)
        if proposing:  # a v2 scoped read omits host bindings: read the implementer's and the run's others explicitly
            from workflow_lib.storage_scopes import EntityQuery
            state = read_current(Path(parsed.root), run_id=parsed.run_id, binding_id=getattr(parsed, 'binding_id', None),
                                 queries=(EntityQuery('host_bindings', (('run_id', parsed.run_id),)),))
        else:
            state = read_current(Path(parsed.root), run_id=parsed.run_id)
        run = state['data'].get('runs', {}).get(parsed.run_id)
        if run is None:
            raise WorkflowError('RUN_NOT_FOUND', 'Select an actual workflow run.')
        if parsed.review_command == 'model-proposal':
            selection = cli_json_file(parsed.input)
            from workflow_lib.review_proposals import _implementer_binding, require_implementer_model
            if shipped:
                from workflow_lib.review_proposals import shipped_reviewer
                implementer = _implementer_binding(state['data'], run, getattr(parsed, 'binding_id', None), required=True)
                note = require_implementer_model(run, implementer, selection.get('host', implementer.get('host')),
                                                 getattr(parsed, 'implementer_model_unknown', False))
                reviewer = shipped_reviewer(Path(parsed.root), state['data'], run, selection, getattr(parsed, 'binding_id', None))
                if note:
                    reviewer = {**reviewer, 'rationale': reviewer['rationale'] + ' ' + note}
                return propose_authorization(run, selection, reviewer=reviewer, implementer_model_unknown=bool(note))
            # Task 27d W4-F2: a named model records its independence from the implementer, as a shipped one does.
            from workflow_lib.review_proposals import named_reviewer
            from workflow_lib.review_authorizations import need
            need(isinstance(selection, dict), 'Declare the exact host/provider/model, deep profile/high effort and review scopes only.')
            implementer = _implementer_binding(state['data'], run, getattr(parsed, 'binding_id', None), required=False)
            note = require_implementer_model(run, implementer, selection.get('host'),
                                             getattr(parsed, 'implementer_model_unknown', False))
            independence = named_reviewer(Path(parsed.root), state['data'], run, selection, getattr(parsed, 'binding_id', None))
            if note:
                independence = {**independence, 'rationale': independence['rationale'] + ' ' + note}
            return propose_authorization(run, selection, independence=independence, implementer_model_unknown=bool(note))
        return {'run_id': parsed.run_id, 'authorizations': run.get('review_model_authorizations', {}),
                'revocations': run.get('review_model_revocations', {})}
    if parsed.review_command in {'summary','escaped-defect','reuse'}:
        from workflow_lib.review_driver import Subject
        from workflow_lib.review_summary import summarize_review
        session=bool(parsed.session)
        if session and parsed.run_id or not session and not parsed.run_id:
            raise WorkflowError('REVIEW_SUMMARY_BLOCKED','Select a standalone session or actual root/run.')
        request={'session':True} if session else {'run_id':parsed.run_id}
        location=Path(parsed.session if session else parsed.root).expanduser().resolve()
        adapter=Subject(location,request);_,subject=adapter.read()
        if parsed.review_command=='summary':return summarize_review(subject)
        record=cli_json_file(parsed.input)
        if parsed.review_command=='reuse':
            if session:
                from workflow_lib.review_sessions import lookup_operation as session_operation
                prior=session_operation(location,parsed.operation_id)
            else:prior=operation_lookup(location,parsed.operation_id)
            if prior is None:
                adapter.live(subject)
                from workflow_lib.review_evidence import verify_reuse_evidence, session_artifacts
                verify_reuse_evidence(session_artifacts(location) if session else location,
                                      subject, record.get('review_id'))
        return adapter.event('report-escaped-defect' if parsed.review_command=='escaped-defect' else 'record-review-reuse',record,parsed.operation_id)
    if parsed.review_command in {'start','status','next','report','recover','repair-proposal','authorize-repair'}:
        from workflow_lib.standalone_reviews import start_standalone,standalone_status
        path=Path(parsed.session).expanduser().resolve()
        if parsed.review_command=='start':return start_standalone(Path(parsed.repository),cli_json_file(parsed.input),path)
        if parsed.review_command in {'repair-proposal','authorize-repair'}:
            from workflow_lib.session_repair import prepare_repair,authorize_repair
            request=cli_json_file(parsed.input)
            if parsed.review_command=='repair-proposal':return prepare_repair(path,request)
            return authorize_repair(path,request,parsed.operation_id)
        if parsed.review_command=='recover':
            from workflow_lib.enforcement_recovery import reconcile_session_model
            request=cli_json_file(parsed.input)
            return reconcile_session_model(path,request['invocation_id'],request['worker_stop_confirmation'],parsed.operation_id)
        if parsed.review_command=='next':
            if parsed.execute:
                if not parsed.operation_id or not parsed.input:raise WorkflowError('OPERATION_ID_REQUIRED','Execution needs an explicit operation ID and input request.')
                from workflow_lib.review_sessions import read_session
                request=cli_json_file(parsed.input)
                if read_session(path)['subject'].get('review_orchestration'):
                    from workflow_lib.review_driver import advance_orchestration
                    if not isinstance(request,dict) or 'run_id' in request or request.get('session',True) is not True:
                        raise WorkflowError('REVIEW_DRIVER_BLOCKED','Request must select this standalone session.')
                    return advance_orchestration(path,{**request,'session':True},parsed.operation_id)
                from workflow_lib.review_dispatch import dispatch_session_review
                return dispatch_session_review(path,request,parsed.operation_id)
            return standalone_status(path)['next_action']
        return standalone_status(path)
    root = Path(parsed.root).expanduser().resolve()
    if parsed.review_command=='coverage':
        from workflow_lib.adversarial_reviews import review_coverage
        scope=cli_json_file(parsed.input)
        state=read_current(root,run_id=parsed.run_id)
        if getattr(parsed,'require_complete',False):
            from workflow_lib.adversarial_reviews import require_complete_coverage
            require_complete_coverage(state['data']['runs'][parsed.run_id],scope['role'],scope.get('item_id'),control_root=root,live=True)
        result=review_coverage(state['data']['runs'][parsed.run_id],scope['role'],scope.get('item_id'), control_root=root, live=True)
        effective=result.pop('effective',{})
        return {**result,'effective_reviews':{p:{k:r.get(k) for k in ('review_id','package_hash','verdict','actor_id','invocation_ref','model_invocation_id')} for p,r in effective.items()}}
    if parsed.review_command=='dispatch':
        from workflow_lib.review_dispatch import dispatch_workflow_review,decorate_dispatch_block
        request=cli_json_file(parsed.input)
        if request.get('run_id',parsed.run_id)!=parsed.run_id:raise WorkflowError('REVIEW_MODEL_BLOCKED','Review request run differs from CLI scope.')
        request={**request,'run_id':parsed.run_id}
        before=_run_view(root,parsed.run_id)
        # The agent-facing output names a block's blockers and recovery; the library result and journal stay undecorated.
        # Task 27h: the refused command itself, so a recovery reruns it (under a new operation ID) rather than a read.
        refused=['review','dispatch','--root',parsed.root,'--run-id',parsed.run_id,'--input',parsed.input,'--operation-id',parsed.operation_id]
        result=decorate_dispatch_block(dispatch_workflow_review(root,request,parsed.operation_id),root,request,argv=refused)
        return _host_prompt_advisory(_announce_questions(result,before,_run_view(root,parsed.run_id),root,parsed.run_id))
    if parsed.review_command in {'adopt','assess-risk','contract','rationale','prerequisites'}:
        from .journal import commit
        record=cli_json_file(parsed.input)
        if parsed.review_command=='prerequisites':
            from workflow_lib.implementation_contracts import review_prerequisites
            state=read_current(root,run_id=parsed.run_id)
            from workflow_lib.prerequisite_recovery import decorate
            return decorate(review_prerequisites(state['data']['runs'][parsed.run_id],record),root,parsed.run_id,
                            run=state['data']['runs'][parsed.run_id])
        if parsed.review_command=='contract' and operation_lookup(root,parsed.operation_id) is None:
            # Task 27e: a fresh-call check only (an enveloped input). A committed operation replays unchanged, and the
            # reducer that replays the journal is untouched.
            from workflow_lib.implementation_contracts import contract_admission
            current=read_current(root,run_id=parsed.run_id)['data'].get('runs',{}).get(parsed.run_id)
            contract_admission(current if isinstance(current,dict) else {},record)
        request={'run_id':parsed.run_id}
        request['authorization' if parsed.review_command=='adopt' else 'record']=record
        action={'adopt':'review-adopt','assess-risk':'review-risk','contract':'implementation-contract','rationale':'fix-rationale'}[parsed.review_command]
        receipt=commit(parsed,'domain.enforcement.'+action,request)
        if parsed.review_command=='contract':
            from workflow_lib.implementation_contracts import contract_advisories
            advisories=contract_advisories(read_current(root,run_id=parsed.run_id)['data'].get('runs',{}).get(parsed.run_id),
                                           record,{'root':str(root),'run_id':parsed.run_id})
            if advisories:receipt={**receipt,'advisories':advisories}
        return receipt
    state = read_command(root, parsed, family='review')
    run = state["data"].get("runs", {}).get(parsed.run_id)
    if not run:
        raise WorkflowError("RUN_NOT_FOUND", f"unknown run {parsed.run_id}")
    if parsed.review_command == 'pr-package':
        pending = run.get('pending_pr')
        if not pending:
            raise WorkflowError('PR_NOT_OPEN', 'a pending GitHub PR is required')
        if run.get('pr_rejected'):
            raise WorkflowError('PR_REJECTED', 'human rejected this PR delivery; start a fresh run')
        from workflow_lib.specs import content_hash
        approved = state['data'].get('approval', {})
        specification = state['data'].get('spec')
        governing = state['data'].get('governing_input_receipt', {})
        if (not isinstance(specification, dict) or approved.get('confirmed') is not True
                or approved.get('content_hash') != content_hash(specification)
                or approved['content_hash'] != run.get('plan', {}).get('spec_hash')
                or governing.get('effective_digest') != run.get('governing_digest')):
            raise WorkflowError('PR_GOVERNING_INPUTS_STALE', 'approved specification or governing inputs changed')
        snapshot = read_pr_snapshot(GithubClient(), pending, _hash(state['data'].get('governing_input_receipt', {})))
        package = prepare_pr_review(run, snapshot, Path(parsed.repository),
                                    state['data'].get('spec'),
                                    state['data'].get('governing_input_receipt'))
        operation_id = parsed.operation_id or f"pr-review-package:{parsed.run_id}:{package['package_hash']}"
        previous = operation_lookup(root, operation_id, state)
        if previous:
            if previous['payload']['package']['package_hash'] != package['package_hash']:
                raise WorkflowError('OPERATION_CONFLICT', 'PR package operation belongs to different evidence')
            return {'package': previous['payload']['package'], 'state_version': state['version'], 'replayed': True}
        response = transact(root, state['version'], operation_id,
            {'kind': 'review.package.prepared', 'payload': {'run_id': parsed.run_id, 'package': package}})
        return {'package': package, 'state_version': response['state']['version'], 'replayed': response['replayed']}
    if parsed.review_command == "package":
        from workflow_lib.reviews import require_full_revisions
        require_full_revisions(cli_json(parsed.repositories_json))  # task 27h (CX3-F4): full commit ids only
        package = prepare_review(run, parsed.role, cli_json(parsed.repositories_json),
                                 cli_json(parsed.prior_findings_json), item_id=parsed.item,
                                 input_paths=cli_json(parsed.input_paths_json) if parsed.input_paths_json else None)
        operation_id = (parsed.operation_id if getattr(parsed, "operation_id_explicit", False)
                        else f"review-package:{parsed.run_id}:{package['package_hash']}")
        previous = operation_lookup(root, operation_id, state)
        if previous is not None:
            from workflow_lib.operation_integrity import verify_operation
            verify_operation(previous, run_id=parsed.run_id, kind='review.package.prepared',
                             package_hash=package['package_hash'], operation_id=operation_id)
            return {"package": previous["payload"]["package"], "state_version": state["version"], "replayed": True}
        stored = run.get("review_packages", {}).get(package["package_hash"])
        if stored is not None:
            # Task 27h (M4-F4): the same content under another operation ID is the package already recorded, not a
            # duplicate event; nothing is committed. Content is bound by the hash, so a differing package is new.
            from workflow_lib.stored_records import require_package
            return {"package": require_package(stored), "existing": True, "state_version": state["version"],
                    "replayed": False}
        response = transact(root, state["version"], operation_id,
            {"kind": "review.package.prepared", "payload": {"run_id": parsed.run_id, "package": package}})
        return {"package": package, "state_version": response["state"]["version"],
                "replayed": response["replayed"]}
    if parsed.review_command == "record":
        reviewer = {"role": run.get("review_packages", {}).get(parsed.package_hash, {}).get("role"),
                    "actor_id": parsed.actor_id, "invocation_ref": parsed.invocation_ref,
                    "tool_available": parsed.tool_available, "model_invocation_id": getattr(parsed,'model_invocation_id',None)}
        from workflow_lib.review_report_text import receipt_report
        report = (receipt_report(root, run, reviewer['model_invocation_id']) if getattr(parsed, 'report_from_receipt', False)
                  else cli_json(parsed.report_json))
        operation_id = (parsed.operation_id if getattr(parsed, "operation_id_explicit", False)
                        else "review-record:" + parsed.package_hash + ":" + parsed.actor_id + ":" +
                        hashlib.sha256(json.dumps(report, sort_keys=True,
                            separators=(",", ":")).encode()).hexdigest())
        previous = operation_lookup(root, operation_id, state, expected_run_id=parsed.run_id, expected_kind='review.recorded')
        from workflow_lib.review_evidence import verify_review_evidence
        if previous is not None:
            from workflow_lib.operation_integrity import verify_operation
            verify_operation(previous, run_id=parsed.run_id, kind='review.recorded', package_hash=parsed.package_hash, operation_id=operation_id)
            from workflow_lib.adversarial_reviews import semantic_report_hash
            from workflow_lib.review_authorizations import acceptance_report_hash
            from workflow_lib.review_evidence import resolve_review_receipt
            from workflow_lib.reviews import normalize_report_for_storage
            recorded = previous['payload']['review']
            report_hash = acceptance_report_hash if recorded.get('role') == 'acceptance' else semantic_report_hash
            committed_report = normalize_report_for_storage(run, recorded.get('role'), recorded,
                                                           committed=recorded)
            requested_report = normalize_report_for_storage(run, recorded.get('role'), report,
                                                           committed=recorded)
            committed_receipt = (recorded.get('model_invocation_id')
                                 or resolve_review_receipt(run, recorded).get('invocation_id'))
            requested_receipt = reviewer['model_invocation_id'] or report.get('model_invocation_id') or committed_receipt
            if ((report_hash(committed_report, run=run), recorded.get('actor_id'), recorded.get('invocation_ref'), committed_receipt)
                    != (report_hash(requested_report, run=run), parsed.actor_id, parsed.invocation_ref, requested_receipt)):
                raise WorkflowError('OPERATION_CONFLICT','Review retry belongs to different report or reviewer inputs.')
            return {**previous["payload"]["review"], "state_version": state["version"], "replayed": True}
        if reviewer['role'] == 'pr':
            # Pre-envelope packages only take committed reports; refuse before evidence or GitHub reads.
            from workflow_lib.pr_reviews import require_enveloped_pr_package
            require_enveloped_pr_package(run['review_packages'][parsed.package_hash], reporting=True)
        verify_review_evidence(root, run, {**report, 'model_invocation_id': reviewer['model_invocation_id'] or report.get('model_invocation_id'), 'invocation_ref': reviewer['invocation_ref']})
        if reviewer['role'] == 'pr':
            from workflow_lib.host_completion import package_current
            package = run['review_packages'][parsed.package_hash]
            if not package_current(run, package) or not current_pr_inputs(state['data'], run, package):
                raise WorkflowError('PR_REVIEW_STALE', 'PR review package is stale locally')
            snapshot = read_pr_snapshot(GithubClient(), run['pending_pr'],
                                        _hash(state['data'].get('governing_input_receipt', {})))
            validate_pr_snapshot(package, snapshot)
            review = record_pr_review(run, parsed.package_hash, reviewer, report, control_root=root, fresh=True)
        else:
            review = record_review(run, parsed.package_hash, reviewer, report, control_root=root)
        response = transact(root, state["version"], operation_id,
            {"kind": "review.recorded", "payload": {"run_id": parsed.run_id, "review": review}})
        recovery = {}
        if review.get('schema_version') == 2 and review.get('verdict') == 'request-changes':
            recovery = {'item_status':'pending','next_action':{'command':'run retry','item_id':review['item_id']}}
        return _announce_questions({**review, **recovery, "state_version": response["state"]["version"], "replayed": response["replayed"]},
                                   run, _run_view(root, parsed.run_id), root, parsed.run_id)
    if parsed.review_command == 'pr-human-decision':
        package = run.get('review_packages', {}).get(parsed.package_hash)
        from workflow_lib.host_completion import package_current
        if not package or not package_current(run, package) or not current_pr_inputs(state['data'], run, package):
            raise WorkflowError('PR_REVIEW_STALE', 'human decision needs a current PR package')
        snapshot = read_pr_snapshot(GithubClient(), run['pending_pr'],
                                    _hash(state['data'].get('governing_input_receipt', {})))
        validate_pr_snapshot(package, snapshot)
        decision = record_pr_human_decision(run, parsed.package_hash, parsed.actor_id,
                                            parsed.finding_id, parsed.choice, parsed.rationale, control_root=root,
                                            provenance=cli_json(parsed.provenance_json) if parsed.provenance_json else None)
        response = transact(root, state['version'], parsed.operation_id,
            {'kind': 'domain.pr.human-decision', 'payload': {'request': {
                'run_id': parsed.run_id, 'decision': decision}}})
        return {**decision, 'state_version': response['state']['version'], 'replayed': response['replayed']}
    return correction_impact(run, cli_json(parsed.changed_inputs_json))
