"""Read-only task completion and compact resume policy shared by both hosts."""
from .limits import resolve_brief_budget
from copy import deepcopy
import hashlib
import json
from pathlib import Path
from .hosts import validate_binding, receipt_matches_task, task_stage
from .store import WorkflowError
from .gates import _required_proof, gate_status
from .model_policy import check_model_receipt
from .git_paths import git_paths, resolve_repo_path


def _decision(status, reason, blockers=None, **extra):
    return {'status':status,'reason_code':reason,'blockers':blockers or [],'evidence_refs':[],**extra}


def package_current(run, package):
    from .stored_records import require_package
    package=require_package(package)
    from .action_policy import enforcement_version
    if enforcement_version(run) is not None:
        from .review_enforcement import review_bindings_current
        if not review_bindings_current(run, package, live=True): return False
    from .reviews import _git
    plan_hash=hashlib.sha256(json.dumps(run.get('plan',{}),sort_keys=True,ensure_ascii=False,separators=(',',':')).encode()).hexdigest()
    if package.get('plan_hash') != plan_hash or package.get('spec_hash') != run.get('plan',{}).get('spec_hash'):return False
    if package.get('schema_version') == 2:
        item=run.get('items',{}).get(package.get('item_id'),{})
        if (not item.get('attempts') or item['attempts'][-1].get('token') != package.get('item_attempt_token')
                or package.get('governing_digest') != run.get('governing_digest')
                or package.get('artifacts') != run.get('artifacts',{})):return False
    if package.get('role') == 'pr':
        from .pr_reviews import _git, _hash
        if package.get('run_governing_digest') != run.get('governing_digest'):return False
        pending=run.get('pending_pr',{})
        if any(str(pending.get(key)) != str(package.get(key)) for key in
               ('pr_id','pr_number','owner','repo','base_branch','base_sha','head_sha')):return False
        try:
            location=Path(package['location'])
            if _git(location,'rev-parse','HEAD').decode().strip() != package['head_sha']:return False
            if _git(location,'status','--porcelain','--untracked-files=all').strip():return False
            return _hash({key:value for key,value in package.items() if key != 'package_hash'}) == package['package_hash']
        except (KeyError,OSError,ValueError):return False
    if enforcement_version(run) is not None and isinstance(package.get('protected_content_hashes'),dict) and package['protected_content_hashes']:
        # A protected-change review package: its approved content committed unchanged stays current.
        try:
            from .enforcement_live import protection_observations
            from .protected_changes import protected_content_hash, committed_equals_worktree
            observed=protection_observations(run)
            if (set(observed)==set(package['protected_content_hashes'])
                    and all(protected_content_hash(o)==package['protected_content_hashes'][k] for k,o in observed.items())
                    and all(committed_equals_worktree(o) for o in observed.values() if o.get('changed_paths') or o.get('inventory_changed'))
                    and any(o.get('changed_paths') or o.get('inventory_changed') for o in observed.values())):
                return bool(package.get('repositories'))
        except (WorkflowError,KeyError,OSError,ValueError):pass
    try:
        for repo in package.get('repositories',{}).values():
            location=Path(repo['location'])
            if package.get('schema_version') == 2 and repo.get('liveness_mode') == 'scoped':
                from .review_inputs import scoped_repository_current
                if not scoped_repository_current(location,repo)['current']:return False
                continue
            if not repo.get('head_verified') or _git(location,'rev-parse','HEAD').strip() != repo['head'] or _git(location,'status','--porcelain','--untracked-files=all') != repo['worktree_status'] or _git(location,'diff','--binary','HEAD') != repo['worktree_diff']: return False
            current={name:hashlib.sha256(resolve_repo_path(location,name).read_bytes()).hexdigest() for name in git_paths(location,'ls-files','--others','--exclude-standard')}
            if current != repo['untracked_hashes']:return False
    except (KeyError,OSError,ValueError):return False
    return bool(package.get('repositories'))


def check_completion(state: dict, binding: dict, task_id: str, live: bool = True, installed_release: dict | None = None, control_root: Path | None = None) -> dict:
    key=binding['host']+':'+binding['session_id']+':'+task_id
    task=state.get('host_tasks',{}).get(key)
    if not task:return _decision('inactive','TASK_UNMAPPED')
    if installed_release is not None:
        from .releases import check_release
        parity=check_release(binding['release'],installed_release,1)
        if parity['status'] != 'allow':return _decision('block','RELEASE_MISMATCH',message=parity['message'],parity=parity)
    try:
        current=validate_binding(state,binding['binding_id'],task['revision'])
        if binding['revision'] != current['revision'] or task['binding_id'] != current['binding_id']:
            return _decision('block','STALE_BINDING')
    except WorkflowError:return _decision('block','STALE_BINDING')
    run=state.get('runs',{}).get(task['run_id'])
    if not run:return _decision('block','RUN_UNAVAILABLE')
    from .action_policy import subject_decision, blocked_action_details
    decision = subject_decision(run, 'review-report' if task.get('scope') == 'review' else 'completion',
                                {'item_id': task['item_id']} if task.get('item_id') else {})
    if decision['status'] == 'block':
        return _decision('block', 'ACTION_BLOCKED', decision['blocker_ids'],
                         policy_decision=decision, **blocked_action_details(decision))
    if any(row.get('status') == 'claimed' for row in run.get('repair_cycles', [])):
        return _decision('block', 'REPAIR_LEASE_ACTIVE')
    from .model_policy import effective_preferences
    stage=task_stage(binding,task)
    mode=effective_preferences(run,stage,binding['host']).get('mode','advisory')
    native=run.get('native_invocations',{}).get(task.get('invocation_id'),{})
    if native and native.get('status')=='running':return _decision('block','NATIVE_INVOCATION_ACTIVE')
    receipt=run.get('model_receipts',{}).get(task.get('invocation_id'),{})
    if receipt:
        if not receipt_matches_task(receipt,binding,task):return _decision('block','INVOCATION_SCOPE_MISMATCH')
        if live and task.get('scope')=='review':
            from .review_evidence import verify_review_evidence
            try:verify_review_evidence(control_root,run,{'model_invocation_id':task.get('invocation_id')})
            except WorkflowError as exc:return _decision('block',exc.code,message=str(exc))
        if receipt.get('review_authorization_hash') or 'eligibility' in receipt:
            from .review_authorizations import validate_authorized_receipt, authorization_scope
            try:validate_authorized_receipt(run, receipt, authorization_scope(binding, stage))
            except WorkflowError as exc:return _decision('block', exc.code, message=str(exc))
        mode=receipt.get('mode',mode)
    else:
        from .model_policy import resolve_host_profile
        eligibility=resolve_host_profile(state,binding,stage,control_root)
        if eligibility['reason_code']=='DETERMINISTIC':receipt=eligibility
        elif eligibility['status']=='block' and mode != 'strict':return _decision('block',eligibility['reason_code'])
    if any(i.get('invocation_id') == task.get('invocation_id') for i in run.get('model_interruptions',[])):
        return _decision('block','INVOCATION_INTERRUPTED')
    if (receipt.get('eligibility') or {}).get('basis')=='human-authorized-declared/v1':
        # Validated above against current consent; its effort is declared, never observed.
        from .review_authorizations import check_review_settings
        model=check_review_settings(receipt)
    else:model=check_model_receipt(receipt,mode)
    if model['status'] == 'block':return _decision('block',model['reason_code'])
    if task['scope'] == 'item':
        item=next((i for i in run.get('plan',{}).get('work_items',[]) if i['id']==task['item_id']),None)
        attempts=run.get('items',{}).get(task['item_id'],{}).get('attempts',[])
        if not attempts or attempts[-1].get('token') != task.get('token'):return _decision('block','TASK_ATTEMPT_STALE')
        active=run.get('active_attempt')
        if active and active.get('item_id') == task['item_id']:return _decision('block','ACTIVE_ATTEMPT')
        if not item or not _required_proof(run,item,live):return _decision('block','FINAL_PROOF_REQUIRED')
        if run['items'][task['item_id']].get('status') != 'complete':return _decision('block','VERIFIED_RESULT_REQUIRED')
        return _decision('allow','ITEM_VERIFIED',evidence_refs=[{'run_id':run['id'],'item_id':task['item_id'],'token':task['token']}])
    if task['scope'] == 'review':
        role=binding['role'].removesuffix('-reviewer')
        package=run.get('review_packages',{}).get(task['package_hash'],{})
        from .stored_records import require_package
        package = require_package(package)
        if not package or package.get('role') != role or live and not package_current(run,package):return _decision('block','REVIEW_PACKAGE_STALE')
        history=set(run.get('implementer_actors',[]))|{run.get('actors',{}).get('implementer')}
        if binding['actor_id'] in history:return _decision('block','REVIEWER_NOT_INDEPENDENT')
        review=next((r for r in reversed(run.get('reviews',{}).get(role,[])) if r.get('package_hash')==task['package_hash'] and r.get('actor_id')==binding['actor_id'] and r.get('invocation_ref') and r.get('fresh',True) and r.get('verdict') in ({'pass','changes-requested','human-decision-required','blocked'} if role=='pr' else {'pass','request-changes','block'}) and (role!='item' or r.get('item_id')==task.get('item_id'))),None)
        if review and live:
            from .review_evidence import verify_review_evidence
            try:verify_review_evidence(control_root,run,review)
            except WorkflowError as exc:return _decision('block',exc.code,message=str(exc))
        from .review_policy import review_version
        if review and review_version(run) is not None and role!='acceptance':
            from .adversarial_reviews import validate_adversarial_review
            try:validate_adversarial_review(run,package,review)
            except WorkflowError as exc:return _decision('block','ASSESSMENT_INPUTS_INVALID',message=str(exc))
        if review and review_version(run) is not None and role == 'acceptance':
            from .adversarial_reviews import validate_acceptance_review
            try:validate_acceptance_review(run, package, review)
            except WorkflowError as exc:return _decision('block', 'ASSESSMENT_INPUTS_INVALID', message=str(exc))
        return _decision('allow','ASSESSMENT_RECORDED',evidence_refs=[{'review_id':review.get('review_id'),'package_hash':task['package_hash']}]) if review else _decision('block','ASSESSMENT_REQUIRED')
    delivery=run.get('delivery',{})
    if run.get('status') != 'delivered' or not delivery.get('actual_result') or not delivery.get('manifest_hash'):
        return _decision('block','TERMINAL_DELIVERY_REQUIRED')
    if live:
        from .review_evidence import guard_live_evidence
        try:guard_live_evidence(control_root,subject=run)
        except WorkflowError as exc:return _decision('block',exc.code,message=exc.message)
    return _decision('allow','DELIVERY_RECORDED',evidence_refs=[{'manifest_hash':delivery['manifest_hash']}])


def host_brief(state: dict, binding: dict, *, control_root: Path | None = None,
               max_bytes: int | None = None, representation: str = 'markdown', output_mode: str = 'full',
               stage_override: str | None = None,authoritative_state:dict|None=None,preparation_consumer=None,checkpoint_operation=None,composition_inputs=None) -> dict:
    run=state.get('runs',{}).get(binding['run_id'],{})
    max_bytes=resolve_brief_budget(max_bytes,data=state,run=run)
    tasks=[t for t in state.get('host_tasks',{}).values() if t['binding_id']==binding['binding_id']]
    selected={t.get('item_id') for t in tasks if t.get('revision')==binding['revision']}
    if binding.get('item_id'):selected.add(binding['item_id'])
    if run.get('active_attempt'):selected.add(run['active_attempt'].get('item_id'))
    work_items=[item for item in run.get('plan',{}).get('work_items',[]) if item['id'] in selected]
    required=run.get('plan',{}).get('stage',{}).get('required_slices',[])
    values=run.get('context',{}).get('values',{})
    context={'values':{key:values[key] for key in required if key in values},
             'missing':[key for key in required if key not in values],
             'conflicts':[c for c in run.get('context',{}).get('conflicts',[]) if c.get('slice') in required]}
    package=run.get('review_packages',{}).get(binding.get('package_hash'),{})
    from .stored_records import require_package
    package = require_package(package)
    relevant={'work_items':work_items,'context':context,'package':package,'binding_id' :binding['binding_id'],'revision':binding['revision'],'role':binding['role'],
              'run_id':binding['run_id'],'active_attempt':run.get('active_attempt'),
              'stage':gate_status(run,live=False),'tasks':tasks,'model_policy':run.get('model_overrides',[]),
              'budget':run.get('context',{}).get('budgets',{}),'proofs':run.get('verification_proofs',{}),
              'reviews':run.get('reviews',{}),'acceptances':run.get('acceptances',[]),'delivery':run.get('delivery')}
    if run.get('unresolved_findings'):relevant['unresolved_findings']=run['unresolved_findings']
    digest=hashlib.sha256(json.dumps(relevant,sort_keys=True,separators=(',',':')).encode()).hexdigest()
    envelope = {'fingerprint':digest,'binding_id':binding['binding_id'],'revision':binding['revision'],
            'run_id':binding['run_id'],'role':binding['role'],'stage':relevant['stage']['stage'],
            'active_attempt':run.get('active_attempt'),'mapped_tasks':[t['task_id'] for t in tasks],
            'unmapped_tasks':'unaffected','blockers':relevant['stage']['blocking_findings'],
            'budget':relevant['budget'],'work_items':work_items,'context':context,'package_hash':binding.get('package_hash'),'evidence_refs':['journal:'+binding['run_id']]}
    if run.get('unresolved_findings'):envelope['unresolved_findings']=deepcopy(run['unresolved_findings'])
    models=relevant['stage'].get('reviewer_models',[])
    declared=[row for row in models if row.get('evidence_class')=='declared']
    if declared:
        # Declared reviewer effort is disclosed to every brief reader; observed-only runs are unchanged.
        # Hook control inlines only the counts and a bound records digest; rows stay in the artifact.
        envelope['reviewer_evidence']={'declared':len(declared),'observed':len(models)-len(declared),
            'records':[{k:deepcopy(row.get(k)) for k in ('invocation_id','evidence_class','eligibility_basis','declared','suitability','authorization_revoked')} for row in declared]}
    if run.get('review_orchestration'):
        from .review_orchestration import orchestration_next
        import time
        envelope['next_action']=orchestration_next(run,int(time.time()*1000))
    if control_root is None:
        return envelope
    from .lifecycle_hooks import prepared_context
    from .document_units import digest as content_digest
    view = prepared_context(control_root, run, envelope, [item['id'] for item in work_items],
                             stage=stage_override or envelope['stage'], max_bytes=max_bytes,
                             representation=representation, output_mode=output_mode,state=authoritative_state,on_prepared=preparation_consumer,checkpoint_operation=checkpoint_operation,composition_inputs=composition_inputs)
    task_view = view['task_view']
    view['fingerprint'] = content_digest({'envelope': digest, 'context': {
        key: task_view.get(key) for key in ('units', 'dependencies', 'source_hashes', 'source_provenance', 'required_ids', 'governing')}})
    return view
