"""Host event policy and advisory cache; parent-input facts grant no permission."""
import json
import time
from pathlib import Path
from .bootstrap import discover_project
from .host_locators import read_locator, locator_path, read_task_index
from .hosts import binding_for_session
from .host_completion import check_completion, host_brief
from .store import WorkflowError, _atomic_json
from .hook_envelopes import project_control, HOST_OMITTED, HOST_MESSAGE, has_body_collections


BUDGET_FIELDS=('required_bytes','required_setting_bytes','max_bytes','component_bytes','limit','measured','effective','source','setting')


_clock=time.monotonic


ADAPTER_MARGIN=1  # seconds: the adapter's DEADLINE_MARGIN, and its own work before it starts the helper


def _hook_limits(state, run_id, settings=None):
    """The effective helper timeout and worker deadline (committed settings, then the run's overrides), as the adapter and
    the hook worker use them."""
    from .limits import effective_limit, hook_settings
    if settings is None:settings=hook_settings(state)[0]
    run=(state or {}).get('runs',{}).get(run_id) if isinstance(state,dict) else None
    return {key:effective_limit(name,settings=settings,run=run)['value'] for key,name in
            (('helper_timeout_seconds','claude_adapter.helper_timeout_seconds'),
             ('worker_deadline_seconds','hook.worker_deadline_seconds'))}


def _retry_fits(elapsed, limits):
    """Task 27i-2 round 1 (ruling I2): a re-preparation can take a whole worker deadline. It is attempted only when that,
    plus the adapter's margin, still ends before the effective helper timeout; otherwise the stale result blocks as it
    always did, never the adapter's timeout advisory."""
    if not isinstance(limits,dict):return False
    helper=limits.get('helper_timeout_seconds');deadline=limits.get('worker_deadline_seconds')
    if not all(type(v) in (int,float) for v in (helper,deadline)):return False
    return elapsed+deadline+ADAPTER_MARGIN<=helper


def evaluate(project_dir, session_id, event, task_id=None):
    """The hook decision. Unusable project settings never change it: the defaults apply and an advisory names why.

    Task 27i-2 (M5, ruling IB6): a brief whose preparation went stale (the journal moved while it was prepared, say the
    host's own background command committing) is prepared once more from the current state before the hook blocks.
    Only CONTEXT_PREPARATION_STALE is retried, once, and only when a whole worker deadline still fits before the
    effective helper timeout (``_retry_fits``); a second stale result blocks,
    so AUT-2's blocking preparation refusals are unchanged. The retry runs before the stop is recorded, so an absorbed
    race leaves no stop."""
    started=_clock()
    notes={'context':{'project_dir':str(project_dir),'session_id':session_id,'task_id':task_id}}
    result=_evaluate(project_dir,session_id,event,task_id,notes)
    if (isinstance(result,dict) and result.get('status')=='block' and result.get('reason_code')=='CONTEXT_PREPARATION_STALE'
            and _retry_fits(_clock()-started,notes.get('hook_limits'))):
        notes={'context':{'project_dir':str(project_dir),'session_id':session_id,'task_id':task_id}}
        result=_evaluate(project_dir,session_id,event,task_id,notes)
    result=_with_recovery(result,notes['context'])
    if notes.get('advisory') and isinstance(result,dict):result={**result,'advisory':notes['advisory']}
    delivery=_record_stops(result,notes['context'],event)
    if delivery and isinstance(result,dict):result={**result,'delivery_id':delivery}  # the adapter confirms it (M4)
    return result


def record_session_stop(project_dir, session_id, reason_code, recovery=None, *, kind=None):
    """AUT-10: a hook block or advisory raised outside ``evaluate`` (the adapter's own limits, a helper that failed) is
    recorded under the session's control root when one resolves. Nothing is ever created: no root, no record. Never raises."""
    try:
        from pathlib import Path
        if not isinstance(project_dir,str) or not isinstance(session_id,str):return
        project=discover_project(Path(project_dir))
        locator=read_locator(project,'claude',session_id)
        index=None if locator else read_task_index(project,'claude',session_id)
        found=locator['control_root'] if locator else index['control_root'] if index else None
        if not found or not Path(found).is_dir():return
        from .stop_taxonomy import record_stop
        record_stop(Path(found),{'source':'hook','reason_code':reason_code or 'HOST_CHECK_FAILED','kind':kind,
            'binding_id':locator['binding_id'] if locator else None,'recovery':recovery if isinstance(recovery,list) else []})
    except Exception:pass


def _record_stops(result, context, event=None):
    """AUT-10: a block and an advisory append a stop record to the control root's stops log. Best effort: a hook never
    fails, blocks or waits on its own telemetry. Task 27e M1-F3: a block the adapter delivers without blocking (every
    SessionStart, an advisory on a prompt) is recorded with kind ``advisory``; every row names its hook event."""
    delivery=None
    try:
        from pathlib import Path
        if not isinstance(result,dict) or not context.get('root') or not Path(context['root']).is_dir():return None  # never create a root
        from .stop_taxonomy import record_stop
        base={'source':'hook','run_id':context.get('run_id'),'binding_id':context.get('binding_id'),'event':event}
        if result.get('status')=='block':
            recovery=result.get('recovery')
            from .stop_taxonomy import stop_subject
            from .hook_delivery import delivered_as_block
            advisory=not delivered_as_block(event,result)
            # M4: a prompt advisory is only an advisory once the adapter has delivered it (the prompt hook fails closed).
            pending=advisory and event=='UserPromptSubmit'
            if pending:
                from secrets import token_hex
                delivery=token_hex(12)
            record_stop(Path(context['root']),{**base,'kind':'advisory' if advisory else None,
                'reason_code':result.get('reason_code') or 'HOST_CHECK_FAILED',
                'recovery':recovery if isinstance(recovery,list) else [],'subject':stop_subject(result,[]) or None,
                **({'delivery':'pending','delivery_id':delivery} if pending else {})})
        if result.get('advisory'):
            record_stop(Path(context['root']),{**base,'kind':'advisory','reason_code':'SETTINGS_ADVISORY','recovery':[]})
        return delivery
    except Exception:return None


def confirm_delivery(root, delivery_id):
    """Task 27e M4: the adapter delivered the prompt advisory recorded under ``delivery_id``. Never raises."""
    try:
        if not isinstance(delivery_id,str) or not delivery_id or not Path(root).is_dir():return
        from .stop_taxonomy import record_stop
        record_stop(Path(root),{'source':'hook','kind':'delivered','delivery_id':delivery_id})
    except Exception:pass


def confirm_session_delivery(project_dir, session_id, delivery_id):
    """``confirm_delivery`` under the session's control root, found as ``record_session_stop`` finds it."""
    try:
        project=discover_project(Path(project_dir))
        locator=read_locator(project,'claude',session_id)
        index=None if locator else read_task_index(project,'claude',session_id)
        found=locator['control_root'] if locator else index['control_root'] if index else None
        if found:confirm_delivery(found,delivery_id)
    except Exception:pass


def _with_recovery(result, context):
    """Every block decision names its blockers and the exact next step. Pure data: no settings are read."""
    if not isinstance(result,dict) or result.get('status')!='block':return result
    from .recovery import hook_attach
    try:
        code=result.get('reason_code') or 'HOST_CHECK_FAILED'
        legacy=result.get('blockers')
        base=result if result.get('blocker_ids') or not (isinstance(legacy,list) and legacy and all(isinstance(b,str) for b in legacy)) else {**result,'blocker_ids':legacy}
        from .recovery import fill_text
        out=hook_attach(code,base,context)
        return {**out,'message':fill_text(out['message'],context)} if isinstance(out.get('message'),str) else out
    except Exception:return result


def _refusal_details(exc):
    """What a refused preparation tells the adapter beyond its code: the stale run plan, or the policy decision's own
    reason codes, blockers and recovery (an action refusal names the evidence the agent must record)."""
    if exc.code=='PLAN_STALE' and exc.details.get('run_plan'):return {'run_plan':True}
    if exc.code=='ACTION_BLOCKED':
        return {k:exc.details[k] for k in ('reason_codes','blocker_ids','recovery') if isinstance(exc.details.get(k),list)}
    return {}


def _evaluate(project_dir, session_id, event, task_id, notes):
    if event == 'Stop':return {'status':'inactive','reason_code':'PAUSE_ALLOWED'}
    try: project=discover_project(Path(project_dir))
    except (WorkflowError,OSError):return {'status':'inactive','reason_code':'NO_PROJECT'}
    issue=None
    try: locator=read_locator(project,'claude',session_id)
    except WorkflowError as exc:locator=None;issue=exc.code
    index=read_task_index(project,'claude',session_id)
    if event in {'SessionStart','UserPromptSubmit'} and not locator and not index:
        return {'status':'inactive','reason_code':issue or 'ATTACHMENT_NOT_DISCOVERED',
                'message':'No usable attachment discovery hints; retry explicit attachment before workflow work.'}
    known_mapped=event == 'TaskCompleted' and index and task_id in index['task_ids']
    if locator and index and Path(locator['control_root']).resolve() != Path(index['control_root']).resolve():
        issue='LOCATOR_ROOT_MISMATCH'
    root=Path(locator['control_root']) if locator else Path(index['control_root']) if index else project/'.devflow/control'
    notes['context']['root']=str(root)
    if not locator and index:issue=issue or 'LOCATOR_MISSING' 
    if not root.is_dir():
        return {'status':'block' if known_mapped else 'inactive','reason_code':'CONTROL_ROOT_UNAVAILABLE'}
    from .host_projection import read_host
    authoritative=read_host(root,host='claude',session_id=session_id,hint_binding_id=locator['binding_id'] if locator else None,task_id=task_id if event=='TaskCompleted' else None)
    state=authoritative['data']
    if event=='TaskCompleted' and 'claude:'+session_id+':'+task_id in state.get('host_tasks',{}):
        known_mapped=True
    binding=binding_for_session(state,'claude',session_id)
    if binding:notes['context'].update(binding_id=binding['binding_id'],revision=binding['revision'],run_id=binding.get('run_id'))
    elif locator:notes['context']['binding_id']=locator['binding_id']
    if locator:
        pointed=state.get('host_bindings',{}).get(locator['binding_id'])
        if not pointed or pointed.get('session_id') != session_id or pointed.get('host') != 'claude':
            issue='LOCATOR_BINDING_MISMATCH'
        elif pointed['status'] != 'active':issue='BINDING_DETACHED'
        elif binding and pointed['binding_id'] != binding['binding_id']:issue='LOCATOR_BINDING_MISMATCH'
    if not binding or known_mapped and issue:
        return {'status':'block' if known_mapped else 'inactive','reason_code':issue or 'NOT_ATTACHED',
                'message':'Repair locator by retrying explicit attachment against the task index control root.'}
    if Path(binding['project_dir']).resolve() != project:issue='PROJECT_BINDING_MISMATCH'
    if event == 'TaskCompleted':
        from .releases import release_descriptor
        decision=check_completion(state,binding,task_id,installed_release=release_descriptor(),control_root=root)
        if known_mapped and decision['status'] == 'inactive':
            return {'status':'block','reason_code':'TASK_MAPPING_UNAVAILABLE','message':'Repair the task index/locator against the authoritative journal.'}
        if decision['status'] != 'inactive' and issue:
            return {'status':'block','reason_code':issue,'message':'Repair locator by retrying explicit attachment.'}
        return decision
    if issue:return {'status':'inactive','reason_code':issue,'message':'Repair locator by retrying explicit attachment.'}
    path=locator_path(project,'claude',session_id).with_suffix('.brief.json')
    try:prior=json.loads(path.read_text(encoding='utf-8')) if path.is_file() else {}
    except (OSError,ValueError):prior={}
    from .limits import hook_settings
    settings,notes['advisory']=hook_settings(state)
    notes['hook_limits']=_hook_limits(state,binding['run_id'],settings=settings)
    # Capture only parent-owned operation identity before worker dispatch.
    raw=host_brief(state,binding)
    scope={'consumer_id':session_id,'run_id':binding['run_id'],'binding_id':binding['binding_id'],
        'session_id':session_id,'revision':binding['revision'],'stage':raw['stage'],'role':binding['role'],
        'task_ids':sorted(item['id'] for item in raw['work_items'])}
    inputs={'prior':None}
    operation={'scope':scope,'base_id':None,'reason_code':'session-start' if event=='SessionStart' else 'CHECKPOINT_UNAVAILABLE'}
    if event!='SessionStart' and isinstance(prior.get('checkpoint_id'),str):
        from .hook_envelopes import _read_checkpoint
        from .document_units import digest
        try:
            previous=_read_checkpoint(root,prior['checkpoint_id'],'base_id')
            if digest(previous)!=prior['checkpoint_id']:raise ValueError('checkpoint identity')
            if previous['scope']==scope and isinstance(previous['view']['task_view']['units'],list):
                operation.update(base_id=prior['checkpoint_id'],reason_code='SAME_SCOPE_DELTA',
                    base_document_hash=digest(previous['view']['task_view']))
                # The project-writable cache may skip composition only for a digest whose delivered brief
                # is the verified control-root checkpoint's.
                if (event=='UserPromptSubmit' and isinstance(prior.get('inputs'),str)
                        and previous['view'].get('fingerprint')==prior.get('fingerprint')):inputs['prior']=prior['inputs']
            else:operation['reason_code']='SCOPE_CHANGED'
        except (WorkflowError,OSError,ValueError,KeyError,TypeError):pass
    from .lifecycle_hooks import CompositionUnchanged
    try:
        brief=host_brief(state,binding,control_root=root,authoritative_state=authoritative,checkpoint_operation=operation,composition_inputs=inputs)
    except CompositionUnchanged:
        return {'status':'inactive','reason_code':'BRIEF_UNCHANGED'}
    except WorkflowError as exc:
        return {'status':'block','reason_code':exc.code,'message':str(exc),'evidence_refs':['journal:'+binding['run_id']],
            **({k:exc.details[k] for k in BUDGET_FIELDS if k in exc.details}
               if exc.code=='CONTEXT_BUDGET_EXCEEDED' else {}),
            **_refusal_details(exc)}
    if event != 'SessionStart' and prior.get('fingerprint') == brief['fingerprint']:return {'status':'inactive','reason_code':'BRIEF_UNCHANGED'}
    from .context_checkpoints import checkpoint_read
    try:
        brief=checkpoint_read(root,brief,{'consumer_id':session_id,'run_id':binding['run_id'],
            'binding_id':binding['binding_id'],'session_id':session_id,'revision':binding['revision'],
            'stage':brief['stage'],'role':binding['role'],'task_ids':[item['id'] for item in brief['work_items']]},
            since=prior.get('checkpoint_id') if event != 'SessionStart' else None,
            # With no delivered checkpoint to base on (the session's start was refused, say) the checkpoint states the
            # reason the operation already recorded; otherwise the reference check could never pass.
            recovery_reason='session-start' if event == 'SessionStart' else (
                None if isinstance(prior.get('checkpoint_id'),str) else operation['reason_code']))
    except WorkflowError as exc:
        return {'status':'block','reason_code':exc.code,'message':str(exc),
            **({k:exc.details[k] for k in BUDGET_FIELDS if k in exc.details}
               if exc.code=='CONTEXT_BUDGET_EXCEEDED' else {}),
            **_refusal_details(exc)}
    context_limit=brief['budget']['max_bytes']
    from .limits import effective_limit,hook_settings,limit_error
    project_settings=hook_settings(state)[0];bound_run=state.get('runs',{}).get(binding['run_id'])
    wire=effective_limit('hook.wire_max_bytes',settings=project_settings,run=bound_run)
    fingerprint=brief['fingerprint']
    checkpoint_id=brief['checkpoint']['id']
    encoded=json.dumps(brief,separators=(',',':'))
    if ('work_items' in brief or 'implementation_contracts' in brief or has_body_collections(brief)
            or len(encoded.encode()) > wire['value']):
        from .context_artifacts import store_context_artifact
        ref=store_context_artifact(root,brief,{'binding_id':binding['binding_id'],'revision':binding['revision']},settings=project_settings,run=bound_run)
        brief=project_control(brief,omitted=HOST_OMITTED)
        brief.update(reason_code='FULL_CONTEXT_REFERENCE',context_complete=False,artifact_ref=ref,
            message=HOST_MESSAGE)
        from .context_budget import reserved_wire_bytes
        reserved=reserved_wire_bytes(brief,context_limit)
        if reserved > wire['value']:
            return {'status':'block','reason_code':'HOOK_OUTPUT_OVERFLOW','message':'Mandatory control state exceeds inline budget; inspect host brief.',
                **limit_error('HOOK_OUTPUT_OVERFLOW','hook.wire_max_bytes',reserved,wire,'').details}
    path.parent.mkdir(parents=True,exist_ok=True)
    _atomic_json(path,{'fingerprint':fingerprint,'checkpoint_id':checkpoint_id,'inputs':inputs.get('current')})
    from uuid import uuid4
    from .context_metrics import record_context_view
    record_context_view(root,brief,operation_id=uuid4().hex,operation='host.'+event,consumer_id=session_id)
    return {'status':'allow','brief':brief}
