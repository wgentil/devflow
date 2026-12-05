"""Additive regression inputs, locked across baseline/correction and current intent."""
from copy import deepcopy
from .document_units import digest
from .clarifications import clarification_binding, verification_clarification_binding
from .review_policy import bounded,require_review_policy
from .store import WorkflowError


def need(ok,message):
    if not ok:raise WorkflowError('TEST_EXTENSION_BLOCKED',message)


def session_item(subject):
    verification=subject['review_contract']['request'].get('verification',{})
    return {'id':'session','kind':'code','repo_id':verification.get('repo_id'),
        'verification_inputs':verification.get('input_paths',[]),'verification_target_ids':verification.get('target_ids',[])}


def _binding(subject,item):
    if subject.get('review_contract_hash'):
        return {'item_id':'session','token':subject['review_contract_hash'],'item_contract_hash':digest(item),
            'clarification_binding':verification_clarification_binding(subject,{}),'authority_hash':subject['review_contract_hash']}
    attempts=subject.get('items',{}).get(item['id'],{}).get('attempts',[])
    need(attempts,'An actual current item attempt is required.')
    return {'item_id':item['id'],'token':attempts[-1]['token'],'item_contract_hash':digest(item),
        'clarification_binding':verification_clarification_binding(subject,{'item_id':item['id']}),
        'authority_hash':subject.get('review_contract_hash') or subject.get('plan',{}).get('spec_hash')}


def extension_content_hash(row):
    """Task 27c F3: what a RED/GREEN integrity contract binds of an extension: its content (targets, input paths, reason
    and requested_by_finding), never the attempt token or source it was renewed under. The input bytes stay bound by the
    contract's own input_bindings."""
    return digest({'target_ids':sorted(row.get('target_ids') or []),'input_paths':sorted(row.get('input_bindings') or {}),
        'reason':row.get('reason'),'requested_by_finding':row.get('requested_by_finding')})


def current_extension(subject,item):
    row=subject.get('test_extensions',{}).get(item['id'])
    if row is None:return None
    expected=_binding(subject,item)
    if row.get('clarification_binding')!=expected['clarification_binding']:
        # Task 27i (concern 5): a row bound before 27i carries the full question binding; it stays current while that
        # binding is unchanged, so its journal replays.
        full=clarification_binding(subject,{} if subject.get('review_contract_hash') else {'item_id':item['id']})
        if row.get('clarification_binding')==full:expected={**expected,'clarification_binding':full}
    if not (row.get('schema_version')==1 and all(row.get(k)==v for k,v in expected.items()) and
            row.get('extension_hash')==digest({k:v for k,v in row.items() if k!='extension_hash'})):
        # Task 27c F3: named, so the recovery renews it (`build extend-tests` with the same content) for this attempt.
        raise WorkflowError('TEST_EXTENSION_BLOCKED','Renew the additive test contract for the actual current attempt, authority and question answers.',
            {'reason':'EXTENSION_STALE','item_id':item['id'],'extension':{'input_paths':sorted(row.get('input_bindings') or {}),
             'target_ids':list(row.get('target_ids') or []),'reason':row.get('reason'),
             **({'requested_by_finding':row['requested_by_finding']} if row.get('requested_by_finding') else {})}})
    return row


def record_extension(subject,record):
    bounded(record,run=subject);require_review_policy(subject)
    need(subject.get('status')=='active','Active subject required.')
    need(not any(row.get('status') not in {'completed','failed','reconciled'} for row in list(subject.get('effects',{}).values())+list(subject.get('active_executions',{}).values())+list(subject.get('executions',{}).values())), 'Reconcile active workers before changing the locked regression contract.')
    need(set(record)-{'actor_id','requested_by_finding'}=={'item_id','token','item_contract_hash','clarification_binding','source_identity','input_bindings','target_ids','reason'}
        and (record.get('actor_id') is None or (isinstance(record['actor_id'],str) and record['actor_id'].strip())),
        'Declare additive inputs/targets only; original plan/authority cannot be replaced.')
    item=(session_item(subject) if record['item_id']=='session' and subject.get('review_contract_hash') else next((i for i in subject.get('plan',{}).get('work_items',[]) if i['id']==record['item_id']),None))
    need(item and item.get('kind')=='code','Use an actual approved code item.')
    binding=_binding(subject,item)
    full=clarification_binding(subject,{} if subject.get('review_contract_hash') else {'item_id':item['id']})
    if record.get('clarification_binding')==full:binding={**binding,'clarification_binding':full}  # task 27i: a pre-27i record replays
    need(all(record.get(k)==v for k,v in binding.items() if k!='authority_hash') and record['source_identity']==subject.get('source_identity'),
         'Current item attempt, authority/answers and observed source required.')
    inputs=record['input_bindings'];targets=record['target_ids']
    from pathlib import Path
    need(isinstance(inputs,dict) and inputs and all(isinstance(name,str) and name and not Path(name).is_absolute()
         and '..' not in Path(name).parts and isinstance(value,dict) and value.get('sha256') for name,value in inputs.items()),'Actual repository-relative supplemental input bindings required.')
    need(not set(inputs)&set(item.get('verification_inputs',[])), 'Additional files cannot replace original locked inputs.')
    need(isinstance(targets,list) and all(isinstance(t,str) and t for t in targets) and len(targets)==len(set(targets))
         and not set(targets)&set(item.get('verification_target_ids',[])) and record.get('reason'),'Declare distinct added targets and their regression purpose.')
    if 'requested_by_finding' in record:  # AP1: a reviewer-requested test on the active retried attempt
        from .requested_lineage import validate_requested_extension
        validate_requested_extension(subject,record,item)
    previous=subject.get('test_extensions',{}).get(item['id'])
    if previous and previous.get('authority_hash')==binding['authority_hash']:
        locked='Previously locked additional tests/targets cannot be dropped or weakened; use an actual approved authority amendment when required.'
        omitted_inputs=sorted(set(previous['input_bindings'])-set(inputs));omitted_targets=[t for t in previous['target_ids'] if t not in targets]
        if omitted_inputs or omitted_targets:
            # Task 27g (ruling BX3): the extension is cumulative and explicit. Named, with the merged input to send again.
            merged={'input_paths':sorted(set(previous['input_bindings'])|set(inputs)),
                    'target_ids':sorted(set(previous['target_ids'])|set(targets)),
                    'reason':record.get('reason'),
                    **({'requested_by_finding':record['requested_by_finding']} if record.get('requested_by_finding') else {})}
            raise WorkflowError('TEST_EXTENSION_BLOCKED',locked+' Send the cumulative extension: the current inputs and targets plus the new ones.',
                {'reason':'LOCKED_INPUTS_OMITTED','item_id':item['id'],'omitted':{'input_paths':omitted_inputs,'target_ids':omitted_targets},
                 'extension':merged})
        need(all(inputs[name]==value for name,value in previous['input_bindings'].items()),locked)
    row={**deepcopy(record),**binding,'schema_version':1};row['extension_hash']=digest(row)
    updated=deepcopy(subject)
    if previous and previous!=row:updated.setdefault('test_extension_history',[]).append(deepcopy(previous))
    updated.setdefault('test_extensions',{})[item['id']]=row
    return updated


def session_verification(subject):
    verification=deepcopy(subject['review_contract']['request'].get('verification',{}))
    extension=current_extension(subject,session_item(subject))
    if extension:
        verification['input_paths']=sorted(set(verification.get('input_paths',[]))|set(extension['input_bindings']))
        verification['target_ids']=sorted(set(verification.get('target_ids',[]))|set(extension['target_ids']))
    return verification


def guard_extension(subject,record):
    from pathlib import Path
    from .enforcement_live import assert_source_current,assert_protection_current
    from .test_inputs import capture_input_bindings
    assert_source_current(subject);assert_protection_current(subject)
    item=session_item(subject) if subject.get('review_contract_hash') else next((i for i in subject['plan']['work_items'] if i['id']==record.get('item_id')),None)
    need(item,'An actual selected verification scope is required.')
    repo=Path(subject['repositories'][item['repo_id']]['location'])
    need(capture_input_bindings(repo,list(record.get('input_bindings',{})))==record.get('input_bindings'),
         'Supplemental inputs must match the actual current repository files.')


_LEGACY=object()


def admit_extension(location,request,operation_id,actor_id=_LEGACY):
    """The CLI always passes the actor (None refuses); a direct library call that omits it keeps the earlier unattributed record."""
    from pathlib import Path
    from .review_driver import Subject
    from .test_inputs import capture_input_bindings
    if actor_id is not _LEGACY and (not isinstance(actor_id,str) or not actor_id.strip()):
        raise WorkflowError('TEST_EXTENSION_BLOCKED','Name the actor who asks for this amendment with --actor-id.',{'reason':'ACTOR_MISSING'})
    adapter=Subject(location,request);_,subject=adapter.read();adapter.live(subject)
    need(not set(request)-{'session','run_id','item_id','input_paths','target_ids','reason','requested_by_finding'},'Only explicit additive test scope is accepted.')
    item=session_item(subject) if adapter.session else next((i for i in subject['plan']['work_items'] if i['id']==request.get('item_id')),None)
    need(item,'Select the actual workflow item or standalone verification contract.')
    repo=Path(subject['repositories'][item['repo_id']]['location'])
    binding=_binding(subject,item)
    record={k:v for k,v in binding.items() if k!='authority_hash'}
    record.update(source_identity=subject['source_identity'],input_bindings=capture_input_bindings(repo,request.get('input_paths',[])),
        target_ids=request.get('target_ids'),reason=request.get('reason'))
    if actor_id is not _LEGACY:record['actor_id']=actor_id.strip()
    if 'requested_by_finding' in request:
        need(not adapter.session,'A standalone session has no recorded review finding to name.')
        record['requested_by_finding']=request['requested_by_finding']
        from .requested_lineage import check_added_inputs,requested_finding,same_content_renewal
        renewal=same_content_renewal(subject,item,request['requested_by_finding'],request.get('input_paths',[]),
                                     request.get('target_ids'),request.get('reason'))  # task 27i (W8-F3)
        requested_finding(subject,item['id'],request['requested_by_finding'],renewal=renewal)
        check_added_inputs(subject,item,repo,request.get('input_paths',[]))  # AP4: inputs are new since the prior GREEN
    record_extension(subject,record)
    if not adapter.session:
        trailing=None
        if 'requested_by_finding' in request:
            from .requested_lineage import requested_trailing_files
            trailing=requested_trailing_files(subject,item,request.get('input_paths',[]))
        declared_argv_binding(repo,item,request.get('input_paths',[]),trailing=trailing,
                              requested_by_finding=request.get('requested_by_finding'))
    return adapter.event('test-extension',record,operation_id)


def declared_argv_binding(repo,item,added,*,trailing=None,requested_by_finding=None):
    """Task 27d W4-F1 (AUT-4): extend-tests is where the declared argv and the full declared input set first coexist.

    With a declared verification_command, every input (the item's own and the extension's) must bind to its argv by the
    unchanged rule, or the extension is refused before anything is recorded. With none, the RED --argv-json is the first
    argv and build verify checks it there. The committed-event receipt keeps its shape (REPAIR-4A), so nothing is added.

    Task 27i (M5-F2, ruling IA4): ``trailing`` is what a reviewer-requested extension adds since the prior passed GREEN
    (``requested_lineage.requested_trailing_files``). They bind as trailing tokens of the declared argv, exactly as the
    GREEN argv may name them (``requested_lineage.contract_additions``). Every other input binds by the unchanged rule;
    the plan, its item hash and the RED contract are untouched."""
    from pathlib import Path
    from .evidence import bind_argv_inputs
    paths=[name for name in item.get('verification_inputs') or [] if isinstance(name,str)]
    paths+=sorted({name for name in added if isinstance(name,str)}-set(paths))
    declared=item.get('verification_command')
    argv=declared.get('argv') if isinstance(declared,dict) else None
    if not (isinstance(argv,list) and argv and all(isinstance(a,str) for a in argv)):
        return None
    argv=list(argv)+[name for name in trailing or [] if name in paths and not name.startswith('-') and name not in argv]
    contents={}
    for name in paths:
        try:contents[name]=(Path(repo)/name).read_bytes()
        except OSError:contents[name]=b''
    try:
        bind_argv_inputs(argv,paths,contents,repo=repo)
    except WorkflowError as exc:
        raise WorkflowError(exc.code,f"Work item {item['id']}: {exc.message} The declared verification_command.argv does not "
                            'name the extended inputs; nothing was recorded.',
                            {**exc.details,'item_id':item['id'],'source':'extend-tests',
                             **({'requested_by_finding':requested_by_finding} if requested_by_finding else {})}) from exc
    return None
