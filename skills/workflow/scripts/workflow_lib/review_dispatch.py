"""Specialist routes use existing eligibility and actual transport receipts."""
from copy import deepcopy
from pathlib import Path
from .document_units import digest
from .model_policy import resolve_profile,check_model_receipt
from .review_policy import PERSPECTIVES,review_bindings,review_requirements,require_review_policy
from .store import WorkflowError


def need(ok,message):
    if not ok:raise WorkflowError('REVIEW_MODEL_BLOCKED',message)


def select_review_route(policy:dict,request:dict,capabilities:dict,discovery:dict,prices:dict|None)->dict:
    perspective=request.get('perspective');assessment=request.get('assessment',{})
    lightweight=(perspective in {'code','test'} and assessment.get('status')=='allow'
        and assessment.get('risk_status')=='current' and assessment.get('lightweight') is True
        and bool(assessment.get('assessment_hash')))
    profile='fast-analysis' if lightweight else 'deep-reasoning'
    effort=policy.get('profiles',{}).get(profile,{}).get('effort') if lightweight else 'high'
    if (perspective not in PERSPECTIVES or request.get('stage') not in {'review','acceptance'}
            or request.get('profile',profile)!=profile or request.get('effort',effort)!=effort):
        return {'status':'block','reason_code':'SPECIALIST_CONTROLS_REQUIRED','profile':profile}
    return resolve_profile(policy,{**request,'profile':profile,'effort':effort},capabilities,discovery,prices)


def specialist_scope(subject,binding):
    require_review_policy(subject)
    perspective=binding.get('perspective')
    need(perspective in PERSPECTIVES,'Attach an explicit specialist perspective.')
    role=binding['role'].removesuffix('-reviewer')
    need(role in {'item','branch','pr','session'},'Requirements acceptance retains its independent role; use the ordinary acceptance path.')
    scope={'role':role,**({'item_id':binding['item_id']} if binding.get('item_id') else {})}
    risk=subject.get('risk_assessments',{}).get(digest(scope),{}).get('risk',{})
    assessment=review_requirements(subject,scope,risk)
    need(assessment['status']=='allow','Current supported review requirements required.')
    bindings=review_bindings(subject,scope)
    return {'role':role,'perspective':perspective,'bindings_hash':digest(bindings),
        'assessment_hash':assessment['assessment_hash'],'lightweight':assessment['lightweight'],
        'assessment':{k:assessment[k] for k in ('status','risk_status','required_perspectives','lightweight','assessment_hash')},
        **({'item_id':binding['item_id']} if binding.get('item_id') else {})}


def validate_review_model(subject:dict,package:dict,review:dict)->dict:
    require_review_policy(subject)
    perspective=review.get('perspective');need(perspective in PERSPECTIVES,'A specialist perspective is required.')
    receipt=subject.get('model_receipts',{}).get(review.get('model_invocation_id'),{})
    scope=receipt.get('scope',{});logical={'role':package.get('role'),**({'item_id':package['item_id']} if package.get('item_id') else {})}
    expected=specialist_scope(subject,{'role':str(package.get('role'))+'-reviewer','perspective':perspective,
        **({'item_id':package['item_id']} if package.get('item_id') else {})})
    need(receipt.get('policy_revision')==len(subject.get('model_overrides',[])),'Model preferences changed since this specialist invocation.')
    from .adversarial_reviews import expected_review_input_validation
    expected_input=expected_review_input_validation(package)
    need(receipt.get('review_input_validation')=={'before':expected_input,'after':expected_input},'Actual review input must be verified before execution and before report admission.')
    authorized = bool(receipt.get('review_authorization_hash')) or 'eligibility' in receipt
    authorization_compliance = {}
    if authorized:
        from .review_authorizations import validate_authorized_receipt
        authorization_compliance = validate_authorized_receipt(subject, receipt, {**logical, 'perspective': perspective})
    need(receipt.get('status')=='allow' and receipt.get('dispatch') is True
         and (authorized or receipt.get('capability_validated') is True and receipt.get('validation_ref'))
         and receipt.get('invocation_ref')==review.get('invocation_ref')
         and bool(receipt.get('invocation_ref')),'Actual eligible completed specialist invocation required; advisory is not validated coverage.')
    need(scope.get('actor_id')==review.get('actor_id') and scope.get('package_hash')==package.get('package_hash')
         and scope.get('role')==str(package.get('role'))+'-reviewer' and scope.get('item_id')==package.get('item_id')
         and scope.get('perspective')==perspective and scope.get('review_scope')==expected,'Receipt must bind this actor, package, perspective and current policy/risk/source.')
    from .review_authorizations import check_review_settings
    settings=check_review_settings(receipt) if authorized else check_model_receipt(receipt,'strict')
    need(settings['status']=='allow','Observed model and effort must match the actual resolved settings.')
    observed=receipt['observed'];resolved=receipt['resolved']
    need(observed.get('provider')==resolved.get('provider') and receipt.get('profile')==('fast-analysis' if not authorized and expected['lightweight'] and perspective in {'code','test'} else 'deep-reasoning')
         and (expected['lightweight'] and perspective in {'code','test'} or resolved.get('effort')=='high'),'Substantive reviews need observed deep reasoning/high effort.')
    implementers=set(subject.get('implementer_actors',[]))|{subject.get('actors',{}).get('implementer')}
    need(review.get('actor_id') not in implementers,'An implementer cannot be an independent reviewer.')
    for entries in subject.get('reviews',{}).values():
        for prior in entries:
            if prior.get('invocation_ref')==review.get('invocation_ref'):
                need(prior.get('review_id') and prior.get('review_id')==review.get('review_id')
                     and prior.get('actor_id')==review.get('actor_id') and prior.get('perspective')==perspective
                     and prior.get('package_hash')==review.get('package_hash'), 'One actual invocation cannot supply several independent perspectives.')
    return {'status':'allow','invocation_id':receipt['invocation_id'],'perspective':perspective,
        'resolved':deepcopy(resolved),'observed':deepcopy(observed),'validation_ref':receipt.get('validation_ref'),
        **authorization_compliance}


def static_route_available(policy,request):
    """Reject known absent mappings without constructing a transport to discover it."""
    assessment=request.get('assessment',{})
    profile='fast-analysis' if request.get('perspective') in {'code','test'} and assessment.get('lightweight') is True and assessment.get('risk_status')=='current' else 'deep-reasoning'
    return bool(policy.get('hosts',{}).get(request.get('host'),{}).get(profile)) or (
        request.get('mode','advisory')=='advisory' and bool(request.get('pin')) and request.get('allow_unvalidated') is True)


def resolve_workflow_review(data,binding,context,policy,*,diagnostic=False,authorization_hash=None):
    from .native_runtime import preferences,prices
    from .implementation_contracts import review_prerequisites
    subject=data['runs'][binding['run_id']]
    if binding.get('role') == 'acceptance-reviewer':
        scope = {'role': 'acceptance'}
    else:
        scope=specialist_scope(subject,binding)
    logical={'role':scope['role'],**({'item_id':scope['item_id']} if scope.get('item_id') else {}),
             **({'diagnostic':True} if diagnostic else {})}
    prerequisites=review_prerequisites(subject,logical)
    if prerequisites['status']!='allow':return {'status':'block','reason_code':'REVIEW_PREREQUISITES_REQUIRED','prerequisites':prerequisites}
    if authorization_hash:
        from .review_authorizations import resolve_authorized_review
        stage = 'acceptance' if scope['role'] == 'acceptance' else 'review'
        request = preferences(data, binding, stage)
        return resolve_authorized_review(subject, request, scope, context.get('capabilities', {}),
            context.get('discovery', {}), prices(data, request), authorization_hash, policy)
    if scope['role'] == 'acceptance':
        request = preferences(data, binding, 'acceptance')
        if request.get('profile', 'deep-reasoning') != 'deep-reasoning' or request.get('effort', 'high') != 'high':
            return {'status': 'block', 'reason_code': 'SPECIALIST_CONTROLS_REQUIRED'}
        return resolve_profile(policy, {**request, 'mode': 'strict', 'profile': 'deep-reasoning', 'effort': 'high'},
            context.get('capabilities', {}), context.get('discovery', {}), prices(data, request))
    request={**preferences(data,binding,'acceptance' if scope['role']=='acceptance' else 'review'),
        'perspective':scope['perspective'],'assessment':scope['assessment']}
    return select_review_route(policy,request,context.get('capabilities',{}),context.get('discovery',{}),prices(data,request))


# Every reason code a workflow review dispatch can return as a block from its closed paths: its own checks, the route it
# selects (select_review_route, resolve_profile, resolve_authorized_review), native invoke (NativeError kinds included) and
# the native-finish and native-abort receipts. Each has a specific recovery in recovery_catalog;
# tests/test_review_dispatch_block_recovery.py keeps this list complete. A WorkflowError raised after a worker started is
# journaled under its own code, an open set: those reach unregistered_block at the output boundary.
DISPATCH_BLOCK_CODES=frozenset({
    'SPECIALIST_CONTROLS_REQUIRED','REVIEW_PREREQUISITES_REQUIRED','REVIEW_AUTHORIZATION_BLOCKED','SPECIALIST_NOT_DISPATCHED',
    'NO_VALIDATED_PERMITTED_MODEL','ADVISORY_NO_VALIDATED_MAPPING','NO_PERMITTED_MODEL','PIN_UNAVAILABLE','PROFILE_UNAVAILABLE',
    'BUDGET_INVALID','COST_UNKNOWN','STRICT_UNOBSERVABLE',
    'MODEL_SUBSTITUTED','MODEL_INELIGIBLE','DECLARED_EVIDENCE_REQUIRED',
    'UNENCODABLE_FINAL_ANSWER','NATIVE_EXECUTION_INTERRUPTED','INVOCATION_INTERRUPTED',
    'NATIVE_AUTH','NATIVE_CONTEXT','NATIVE_NETWORK','NATIVE_QUOTA','NATIVE_RATE_LIMIT','NATIVE_RETIRED','NATIVE_UNAVAILABLE',
    'NATIVE_TIMEOUT',
    'ADVERSARIAL_REVIEW_BLOCKED'})


def unregistered_block(result,context):
    """The safety net for a code without a catalog recovery: the block, named, with the step its own next_action points
    to, else the read of the run. The enumeration test keeps every known dispatch code out of here."""
    from .recovery import command,fill
    code=str(result.get('reason_code') or 'unknown')
    action=result.get('next_action')
    if isinstance(action,dict) and action.get('kind') in {'command','human-decision'} and isinstance(action.get('argv'),list):
        entry=action
    else:
        entry=command(['run','status','--root','<root>','--run-id','<run-id>'],{},
            note=('Read the run state, then '+action+' to resolve the block ('+code+') before dispatching again.') if isinstance(action,str) and action
                 else 'Read the run state, then resolve the named block ('+code+') before dispatching again.')
    return {**result,'blocker_ids':['review-dispatch:'+code],'recovery':fill([entry],context)}


def decorate_dispatch_block(result,root,request,argv=None):
    """The agent-facing view of a dispatch block (AUT-9): its blocker ids and its own recovery, for the output
    boundary only. The library result and the journaled receipt are never decorated, and a block is never raised:
    a block can record a real, journaled invocation. A block that already names its recovery is passed on as is."""
    if not (isinstance(result,dict) and result.get('status')=='block') or result.get('recovery'):
        return result
    from .recovery import attach
    request=request if isinstance(request,dict) else {}
    context={'root':str(root),'run_id':request.get('run_id'),'binding_id':request.get('binding_id'),'revision':request.get('revision'),
             **({'argv':[str(a) for a in argv]} if isinstance(argv,list) and all(a is not None for a in argv) else {})}
    decorated={}
    if isinstance(result.get('prerequisites'),dict):  # the failing checks themselves, with their own recovery
        try:
            from .prerequisite_recovery import decorate
            try:  # task 27g: the run's attempts, so a settled item's missing focused test names `run reverify` first
                from .storage_access import read_current
                current=read_current(Path(root),run_id=request.get('run_id'))['data'].get('runs',{}).get(request.get('run_id'))
            except Exception:
                current=None
            named=decorate(result['prerequisites'],root,request.get('run_id') or '<run-id>',run=current)
            decorated={**result,'blocker_ids':named.get('blocker_ids',[]),'recovery':named.get('recovery',[])}
        except Exception:
            decorated={}
    if not decorated.get('recovery'):decorated=attach(result.get('reason_code'),result,context)
    if not decorated.get('recovery'):decorated=unregistered_block(result,context)
    return decorated


def dispatch_workflow_review(root,request,operation_id):
    """The dispatch result exactly as recorded: undecorated, and never raised for a block. Output boundaries add the
    agent-facing blocker ids and recovery with decorate_dispatch_block.

    A request that names the reviewer scope (role, package_hash, perspective, and item_id for an item) instead of a
    binding_id gets a reviewer binding DevFlow creates itself (ensure_reviewer_binding), then dispatches as before."""
    if isinstance(request,dict) and not request.get('binding_id'):
        derived=ensure_reviewer_binding(root,request,operation_id)
        if derived.get('status')=='block':return derived
        result=_dispatch_workflow_review(root,derived['request'],operation_id)
        return {**result,'reviewer_binding':derived['binding']} if isinstance(result,dict) else result
    return _dispatch_workflow_review(root,request,operation_id)


# Task 27b F2/F3: a native reviewer has no host session before dispatch, so `review dispatch` can take the reviewer scope
# and create the binding itself. The ids are derived from the run, scope, perspective and invocation; the binding is
# marked DevFlow-created and passes the same attach reducer (every independence check) as a host-attached one. It grants
# nothing more: independence comes from the dispatch receipts.
CREATED_BY='devflow-dispatch'
SCOPE_FIELDS=('role','package_hash','item_id','host')
REVIEW_ROLES=('item','branch','pr','acceptance')


def reviewer_identity(run_id,scope,invocation_id,established=None):
    """The binding, session and actor ids of a DevFlow-created reviewer binding: deterministic, so a re-dispatch of the
    same invocation finds the same binding and a new invocation gets its own session (never HOST_CONFLICT).

    Task 27c F4: the actor is the one the run already established for this role and perspective (``established``),
    else one derived from the run, role and perspective only, never the package or item, so a re-review after a package
    change and every item's reviewer of that perspective record under the one actor `review record` allows."""
    key=digest({'run_id':run_id,'role':scope['role'],'item_id':scope.get('item_id'),'package_hash':scope['package_hash'],
                'perspective':scope.get('perspective'),'invocation_id':invocation_id})
    tag=scope['role']+('-'+scope['perspective'] if scope.get('perspective') else '')
    actor=digest({'run_id':run_id,'role':scope['role'],'perspective':scope.get('perspective')})
    return {'binding_id':'devflow-review-'+tag+'-'+key[:16],'session_id':'devflow-dispatch-'+key[:32],
            'actor_id':established or 'devflow-reviewer-'+tag+'-'+actor[:12]}


def established_reviewer(subject,role,perspective):
    """The actor `review record` already bound to this role (and perspective) in the run, else None."""
    from .store import reviewer_actor_key
    if role=='pr':return None
    return (subject.get('actors') or {}).get(reviewer_actor_key(subject,role,perspective))


def need_field(ok,message,field):
    """A scope refusal that names the missing input field, so its recovery reruns the dispatch naming it (review I3)."""
    if not ok:raise WorkflowError('REVIEW_MODEL_BLOCKED',message,{'field':field})


def requested_scope(request):
    role=str(request.get('role') or '').removesuffix('-reviewer')
    need_field(role in REVIEW_ROLES,'Name an attached binding_id, or the reviewer scope: role (item, branch, pr or acceptance), '
               'package_hash, perspective, and item_id for an item.','role')
    perspective=request.get('perspective')
    need_field(role=='acceptance' or perspective in PERSPECTIVES,'Name the specialist perspective to dispatch.','perspective')
    need_field(isinstance(request.get('package_hash'),str) and bool(request['package_hash'].strip()),'Name the package_hash to review.','package_hash')
    need_field(role!='item' or isinstance(request.get('item_id'),str) and bool(request['item_id'].strip()),'An item review names its item_id.','item_id')
    need_field(isinstance(request.get('invocation_id'),str) and bool(request['invocation_id'].strip()),'Name the invocation_id of this dispatch.','invocation_id')
    return {'role':role,'package_hash':request['package_hash'],
            **({'perspective':perspective} if role!='acceptance' else {}),**({'item_id':request['item_id']} if role=='item' else {})}


def _live_authorization(subject,request):
    named=request.get('review_authorization_hash')
    if named:return named
    live=sorted(h for h in subject.get('review_model_authorizations',{}) if h not in subject.get('review_model_revocations',{}))
    if len(live)>1:
        raise WorkflowError('REVIEW_AUTHORIZATION_BLOCKED','Several current reviewer authorizations exist; name one in review_authorization_hash.',
            {'run_id':subject.get('id'),'authorization_hashes':live})
    return live[0] if live else None


def _require_package_current(subject,scope):
    """Task 27f G1-a (ruling AX1, #16): never spend a reviewer invocation on an item package whose report could no
    longer be recorded (another perspective's request-changes reopened the item, a new attempt, changed governing inputs)."""
    if scope.get('role')!='item':return
    from .stored_records import require_package  # a stored package is a stub until resolved
    package=require_package(subject.get('review_packages',{}).get(scope.get('package_hash')))
    if isinstance(package,dict) and package.get('schema_version')==2 and package.get('role')=='item':
        from .reviews import require_item_review_current
        require_item_review_current(subject,package)


def ensure_reviewer_binding(root,request,operation_id):
    """``{'request': <request with binding_id and revision>, 'binding': {...}}``, creating the reviewer binding when it does
    not exist yet, atomically and only under the run's current reviewer authorization; or the authorize-model block when
    the run has none (no binding is created then)."""
    from .host_projection import read_host
    from .store import transact
    from .releases import release_descriptor
    from .review_authorizations import current_authorization
    root=Path(root).resolve();run_id=request.get('run_id')
    scope=requested_scope(request)
    ids=reviewer_identity(run_id,scope,request['invocation_id'])
    view={**{k:v for k,v in request.items() if k not in SCOPE_FIELDS},'binding_id':ids['binding_id']}
    for attempt in range(8):
        state=read_host(root,request=view,run_id=run_id,operation_id=operation_id);data=state['data']
        subject=data.get('runs',{}).get(run_id)
        need(isinstance(subject,dict),'Review request names an unknown run.')
        ids=reviewer_identity(run_id,scope,request['invocation_id'],established_reviewer(subject,scope['role'],scope.get('perspective')))
        existing=data.get('host_bindings',{}).get(ids['binding_id'])
        if existing:
            need(existing.get('created_by')==CREATED_BY and existing.get('run_id')==run_id
                 and existing.get('role')==scope['role']+'-reviewer' and all(existing.get(k)==scope.get(k) for k in ('package_hash','perspective','item_id')),
                 'The derived reviewer binding belongs to another scope.')
            if existing.get('status')!='active':
                raise WorkflowError('STALE_BINDING','The reviewer binding '+ids['binding_id']+' for this invocation was detached; dispatch under a new invocation_id.',
                    {'binding_id':ids['binding_id'],'derived':True})
            binding={**ids,'revision':existing['revision'],'host':existing['host'],'created':False}
            return {'request':{**view,'revision':existing['revision']},'binding':binding}
        _require_package_current(subject,scope)  # task 27f G1-a: before a new reviewer binding is created (replays return above)
        authorization_hash=_live_authorization(subject,request)
        if not authorization_hash:
            from .recovery import attach
            return {'status':'block','reason_code':'NO_VALIDATED_PERMITTED_MODEL','next_action':'configure-eligible-review-route',
                **attach('REVIEW_AUTHORIZATION_BLOCKED',{'run_id':run_id},{'root':str(root),'run_id':run_id}),
                'message':'No recorded reviewer authorization: a person authorizes the exact model with review authorize-model before DevFlow creates a reviewer binding.'}
        record=subject.get('review_model_authorizations',{}).get(authorization_hash) or {}
        host=request.get('host') or ((record.get('proposal') or {}).get('selection') or {}).get('host')
        current_authorization(subject,authorization_hash,{'role':scope['role'],**({'perspective':scope['perspective']} if scope.get('perspective') else {}),'host':host})
        repositories=[repo.get('location') for repo in subject.get('repositories',{}).values() if isinstance(repo,dict)]
        need(repositories and isinstance(repositories[0],str),'The run names no repository location.')
        attach_request={**ids,'host':host,'role':scope['role']+'-reviewer','run_id':run_id,'project_dir':repositories[0],
            'release':release_descriptor(),'package_hash':scope['package_hash'],
            **({'perspective':scope['perspective']} if scope.get('perspective') else {}),
            **({'item_id':scope['item_id']} if scope.get('item_id') else {}),
            'created_by':CREATED_BY,'created_for_invocation':request['invocation_id']}
        try:
            transact(root,state['version'],str(operation_id)+':reviewer-attach',{'kind':'domain.host.attach','payload':{'request':attach_request}})
        except WorkflowError as exc:
            if exc.code!='STALE_STATE' or attempt==7:raise
            continue
        created=read_host(root,request=view,run_id=run_id)['data']['host_bindings'][ids['binding_id']]
        binding={**ids,'revision':created['revision'],'host':created['host'],'created':True}
        return {'request':{**view,'revision':created['revision']},'binding':binding}
    raise WorkflowError('STALE_STATE','The state kept moving while the reviewer binding was created; dispatch again.')


def _dispatch_workflow_review(root,request,operation_id):
    from .host_projection import read_host
    from .hosts import validate_binding
    from .native_runtime import policy,preferences,invoke,inspect_agent_messages
    root=Path(root).resolve();state=read_host(root,request=request,operation_id=operation_id);data=state['data']
    binding=data.get('host_bindings',{}).get(request.get('binding_id'))
    need(binding,'Attach an independent reviewer to the exact current package.')
    need(request.get('run_id',binding['run_id'])==binding['run_id'],'Review request belongs to another run.')
    subject=data['runs'][binding['run_id']];client_hash=digest(request)
    prior=subject.get('native_invocations',{}).get(request.get('invocation_id'))
    if prior is None:
        cached=subject.get('model_receipts',{}).get(request.get('invocation_id'),{})
        if cached.get('dispatch') is False and cached.get('review_request_hash'):
            need(cached['review_request_hash']==client_hash and cached.get('operation_id')==operation_id,'Review identity belongs to another request.')
            inspect_agent_messages(root,cached)
            return {**cached,'next_action':'inspect-review-receipt-and-reconcile-if-uncertain','replayed':True}
    if prior:
        need(prior.get('review_request_hash')==client_hash and prior.get('operation_id')==operation_id,'Review invocation identity belongs to another exact request.')
        if prior.get('status')=='running':raise WorkflowError('NATIVE_INVOCATION_ACTIVE','Inspect and reconcile the stopped worker; never relaunch an uncertain specialist.')
        cached=subject['model_receipts'][request['invocation_id']]
        inspect_agent_messages(root,cached)
        return unsealed_report_block({**cached,**({'next_action':'inspect-review-receipt-and-reconcile-if-uncertain'} if cached.get('status')!='allow' else {}),'replayed':True},request,root)
    binding=validate_binding(data,binding['binding_id'],request.get('revision'))
    need(binding.get('role')!='implementer' and request.get('perspective')==binding.get('perspective'),'Bind the explicit perspective to its independent reviewer.')
    _require_package_current(subject,{'role':str(binding.get('role','')).removesuffix('-reviewer'),
                                      'package_hash':binding.get('package_hash')})  # task 27f G1-a: before any effect
    # Task 27c F4: the record-time rule (one reviewer actor per role and perspective per run), checked before any effect.
    from .store import require_reviewer_role_identity
    try:
        require_reviewer_role_identity(subject,{'role':str(binding.get('role','')).removesuffix('-reviewer'),
            'perspective':binding.get('perspective'),'actor_id':binding.get('actor_id')})
    except WorkflowError as exc:
        exc.details={**(exc.details or {}),'binding_id':binding['binding_id'],'derived':binding.get('created_by')==CREATED_BY}
        raise
    authorization_hash = request.get('review_authorization_hash')
    scope = ({'role': 'acceptance'} if binding.get('role') == 'acceptance-reviewer'
             else specialist_scope(subject,binding))
    route_request={**preferences(data,binding,'review'),'perspective':scope.get('perspective'),'assessment':scope.get('assessment',{})}
    chosen={}
    if not authorization_hash and not static_route_available(policy(),route_request):
        # No shipped route: the run's recorded reviewer authorization is the route (AUT-8), found here, not asked of the caller.
        live=sorted(h for h in subject.get('review_model_authorizations',{}) if h not in subject.get('review_model_revocations',{}))
        if len(live)==1:
            authorization_hash=chosen['review_authorization_hash']=live[0]
        elif live:
            raise WorkflowError('REVIEW_AUTHORIZATION_BLOCKED','Several current reviewer authorizations exist; name one in review_authorization_hash.',
                {'run_id':binding['run_id'],'authorization_hashes':live})
        else:
            from .recovery import attach
            return {'status':'block','reason_code':'NO_VALIDATED_PERMITTED_MODEL','next_action':'configure-eligible-review-route',
                **attach('REVIEW_AUTHORIZATION_BLOCKED',{'run_id':binding['run_id']},{'root':str(root),'run_id':binding['run_id']}),
                'message':'No validated reviewer route and no recorded reviewer authorization: a person authorizes the exact model with review authorize-model.'}
    if authorization_hash:
        from .review_authorizations import current_authorization
        current_authorization(subject, authorization_hash, {**scope, 'host': binding['host']})
        if request.get('context_max_bytes') is None:
            from .limits import request_brief_budget
            chosen['context_max_bytes']=request_brief_budget(None,data=data,run=subject)  # the effective registered limit (AUT-1)
    from .implementation_contracts import review_prerequisites
    prerequisites=review_prerequisites(subject,{'role':scope['role'],**({'item_id':scope['item_id']} if scope.get('item_id') else {}),
        **({'diagnostic':True} if request.get('diagnostic') is True else {})})
    if prerequisites['status']!='allow':return {'status':'block','reason_code':'REVIEW_PREREQUISITES_REQUIRED',
        'prerequisites':prerequisites,'next_action':'resolve-review-prerequisites'}
    native_request={**deepcopy(request),**chosen,'stage':'acceptance' if scope['role']=='acceptance' else 'review',
        'access':'read-only','review_request_hash':client_hash}
    result=invoke(root,native_request,operation_id)
    inspect_agent_messages(root,result)
    if result.get('status')!='allow':return {**result,'next_action':'inspect-review-receipt-and-reconcile-if-uncertain'}
    return unsealed_report_block(result,request,root)


def _not_a_report(root,result):
    """The receipt's output is not one JSON object under the seal's one-fence rule (prose around it, a second fence).
    A JSON report whose fields are wrong is a report: `review record` names its fields."""
    import json
    from .native_runtime import _message_blob
    from .review_report_text import report_text
    try:
        text=_message_blob(root,result['output_ref']).decode('utf-8','replace')
        value=json.loads(report_text(text))
    except (KeyError,TypeError,OSError,ValueError,WorkflowError):
        return isinstance(result.get('output_ref'),str)
    return not isinstance(value,dict)


def unsealed_report_block(result,request,root):
    """Task 27f G5/W5-F2 (ruling AX6): a completed review whose output the seal could not read (``review_report_hash``
    None) and that is not one JSON report at all (prose around the JSON, a second fence) is no report, so dispatch says so
    now instead of ok. The receipt is unchanged; the outcome is a block whose recovery redispatches under a new
    invocation id."""
    if not (isinstance(result,dict) and result.get('status')=='allow' and 'review_report_hash' in result
            and result['review_report_hash'] is None and result.get('output_ref') and _not_a_report(root,result)):
        return result
    request=request if isinstance(request,dict) else {}
    return {**result,'status':'block','reason_code':'ADVERSARIAL_REVIEW_BLOCKED','reason':'OUTPUT_NOT_REPORT',
        'perspective':result.get('perspective') or request.get('perspective'),
        'package_hash':result.get('package_hash') or request.get('package_hash'),
        'invocation_id':result.get('invocation_id') or request.get('invocation_id'),
        'next_action':'redispatch-under-new-invocation-id',
        'message':'The reviewer output is not a report (only the raw JSON, optionally in one fence, is): dispatch the '
                  'perspective again under a new invocation_id. The receipt keeps the output as evidence.'}


def session_route_block(path,request):
    """A standalone session has no run to authorize a model for: name the missing route and the read of the session."""
    from .recovery import command
    host=str(request.get('host') or 'unknown')
    return {'status':'block','reason_code':'NO_VALIDATED_PERMITTED_MODEL','next_action':'configure-eligible-review-route',
        'blocker_ids':['review-route:'+host+':review'],
        'message':'No validated, permitted reviewer model is configured for host '+host+' at the review stage; a session cannot authorize one.',
        'recovery':[command(['review','status','--session',str(path)],{},
            note='Read the session, then dispatch with a host that has a validated route, or configure one for '+host+' before dispatching again.')]}


def dispatch_session_review(path:Path,request:dict,operation_id:str)->dict:
    from .review_sessions import read_session
    from .native_runtime import policy
    subject=read_session(path)['subject']
    if operation_id in subject.get('native_invocations',{}):
        from .session_models import dispatch
        return dispatch(path,request,operation_id)
    need(request.get('access','read-only')=='read-only','Session specialist review never authorizes source edits.')
    scope=specialist_scope(subject,{'role':'session-reviewer','perspective':request.get('perspective')})
    route_request={'host':request.get('host'),'stage':'review','perspective':scope['perspective'],'assessment':scope['assessment'],'mode':'strict'}
    if not static_route_available(policy(),route_request):return session_route_block(path,request)
    from .session_models import dispatch
    return dispatch(path,request,operation_id)
