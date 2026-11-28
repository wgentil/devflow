"""Parent-only authority and scoped, deterministic context composition."""
from copy import deepcopy
from dataclasses import dataclass,field
import hashlib
from pathlib import Path
import re
import time
from .document_units import canonical,digest,document_path,prefetch_sources
from .store import WorkflowError
from .limits import brief_limit_fields,resolve_brief_budget
from .storage_access import read_current
from .stored_records import working_identity
from .repo_input_gate import preflight_inputs


def _require(ok,message,code='CONTEXT_PREPARATION_STALE',**details):
    if not ok:raise WorkflowError(code,message,{'phase':'preflight','action':'Retry preparation from current authoritative inputs.',**details})


def _file_hash(path):
    path=Path(path)
    _require(not any(p.is_symlink() for p in (path,*path.parents)),'A context source became a symlink.','CONTEXT_SOURCE_CHANGED')
    try:
        sha=hashlib.sha256()
        with path.open('rb') as stream:
            while chunk:=stream.read(65536):sha.update(chunk)
        return sha.hexdigest()
    except OSError as exc:raise WorkflowError('CONTEXT_SOURCE_CHANGED','A context source is missing or unreadable.') from exc


def _grounding_files(data):
    pair=data.get('spec_pair')
    if not pair:return {}
    registered=data.get('repositories',{}).get(pair['repo_id'])
    if not registered:return {} # Preserve the ordinary live preflight error.
    repo=Path(registered['location']).resolve()
    return {str(repo/name):_file_hash(repo/name) if (repo/name).exists() or (repo/name).is_symlink() else None
        for name in ('docs/devflow-context.json','docs/devflow-ground-interview.json')}


def _assert_files_current(files):
    for path,wanted in files.items():
        if wanted is None:
            _require(not Path(path).exists() and not Path(path).is_symlink(),'A new governing input appeared after validation.','CONTEXT_SOURCE_CHANGED')
        else:_require(_file_hash(path)==wanted,'Context source changed after validation.','CONTEXT_SOURCE_CHANGED')


def _validated_governing_files(data):
    import base64
    from .governing_docs import canonical_document_bytes
    files={}
    prefetch_sources({'root':data['repositories'][r['repo_id']]['location'],'path':r['path']} for r in data.get('governing_input_receipt',{}).get('files',{}).values() if r.get('repo_id') in data['repositories'])
    for record in data.get('governing_input_receipt',{}).get('files',{}).values():
        source={'root':data['repositories'][record['repo_id']]['location'],'path':record['path']}
        path=document_path(source);expected=base64.b64decode(record['content_base64'],validate=True)
        try:current=path.read_bytes()
        except OSError:
            _require(False,'Governing input disappeared after live preflight.','CONTEXT_SOURCE_CHANGED')
        current_hash=hashlib.sha256(current).hexdigest()
        _require(canonical_document_bytes(current,baseline=expected)==expected and _file_hash(path)==current_hash,
            'Governing input changed after live preflight.','CONTEXT_SOURCE_CHANGED')
        files[str(path)]=current_hash
    return files


@dataclass(frozen=True)
class PreparedContext:
    root:str
    journal_version:int
    scope:dict
    payload:dict
    source_bindings:dict
    preflight_ms:int
    binding_hash:str
    _state:dict=field(repr=False,compare=False)
    _pin:object=field(default=None,repr=False,compare=False)

    def release(self):
        if self._pin is not None:self._pin.close()


def _identity(root,version,scope,payload,sources):
    return digest({'root':root,'journal_version':version,'scope':scope,'payload':payload,'source_bindings':sources})


def _accept_run(actual,proposed):
    if actual==proposed:return
    from .runs import issue_attempt
    from .reverification import begin_reverification
    attempt=proposed.get('active_attempt') or {}
    _require(isinstance(attempt.get('token'),str) and re.fullmatch('[0-9a-f]{48}',attempt['token']), 'Invalid proposed attempt.')
    expected=(begin_reverification if attempt.get('mode')=='reverify' else issue_attempt)(actual,attempt.get('item_id'))
    expected['active_attempt']['token']=attempt['token']
    expected['items'][attempt['item_id']]['attempts'][-1]['token']=attempt['token']
    _require(expected==proposed,'Proposed run differs from the authorized attempt transition.')


def _validate_envelope(data,run,envelope,item_ids,max_bytes):
    _require(isinstance(envelope,dict),'Context control envelope must be an object.')
    if set(envelope)<= {'run_id'}:
        _require(envelope.get('run_id',run['id'])==run['id'],'Context envelope belongs to another run.','CONTEXT_SCOPE_CHANGED')
        return
    if envelope.get('binding_id'):
        from .hosts import validate_binding
        from .host_completion import host_brief
        binding=validate_binding(data,envelope['binding_id'],envelope.get('revision'))
        expected=host_brief(data,binding)
    else:
        from .briefs import assemble_brief
        stage=run['plan'].get('stage',{'name':'implementation','required_slices':[]})
        expected=assemble_brief(run,run.get('context',{}),stage,item_ids,max_bytes)
    _require(set(envelope)<=set(expected) and all(value==expected[key] for key,value in envelope.items()),
        'Context control facts differ from authoritative run or host state.','CONTEXT_SCOPE_CHANGED')


def prepare_context(root,run,envelope,item_ids,**options):
    from dataclasses import replace
    from .storage_pins import reserve
    pin=reserve(root,'prepared-context')
    try:
        prepared=replace(_prepare_context(root,run,envelope,item_ids,**options),_pin=pin)
        from .context_parent_inputs import retain
        return retain(root,prepared)
    except BaseException:
        pin.close();raise


def _prepare_context(root:Path,run:dict,envelope:dict,item_ids:list[str],*,stage:str,state:dict|None=None,
                    max_bytes:int|None=None,representation:str='markdown',output_mode:str='full',checkpoint_operation=None)->PreparedContext:
    started=time.monotonic();root=Path(root).resolve()
    borrowed_read_ms=state.get('_context_read_ms',0) if state is not None else 0
    state=read_current(root,run_id=run['id'],binding_id=envelope.get('binding_id')) if state is None else state
    grounding_files=_grounding_files(state['data'])
    checked=preflight_inputs(root,state,'context-preparation',run['id']);state=checked['state'];data=state['data']
    _assert_files_current(grounding_files)
    validated_files=_validated_governing_files(data)
    actual=data.get('runs',{}).get(run['id'])
    _require(isinstance(actual,dict),'Context preparation needs a current run.','RUN_NOT_FOUND');_accept_run(actual,run)
    max_bytes=resolve_brief_budget(max_bytes,data=data,run=actual)
    from .action_policy import subject_decision, require_action
    action = 'dispatch' if stage in {'implementation', 'build'} else 'review-report'
    for item_id in item_ids or [None]:
        require_action(subject_decision(actual, action, {'item_id': item_id} if item_id else {}))
    _validate_envelope(data,run,envelope,item_ids,max_bytes)
    binding_id=envelope.get('binding_id')
    if binding_id:
        from .hosts import validate_binding
        binding=validate_binding(data,binding_id,envelope.get('revision'))
        _require(binding['run_id']==run['id'],'Host binding belongs to another run.','CONTEXT_SCOPE_CHANGED')
    from .specs import content_hash
    from .task_views import governing_selections,PACKAGE_ROOT
    from .documentation import load_documentation_policy
    spec=data['spec'];_require(run.get('plan',{}).get('spec_hash')==content_hash(spec),'Task plan uses an older specification.','PLAN_STALE',run_plan=True)
    policy=load_documentation_policy(PACKAGE_ROOT)
    stage=normalize_stage(stage)
    _require(stage in policy['stage_reads'],'Stage has no declared documentation route.','CONTEXT_STAGE_UNAVAILABLE')
    items={i['id']:i for i in run['plan']['work_items']}
    _require(all(i in items for i in item_ids),'Selected task is missing.','CONTEXT_TASK_MISSING')
    chosen=[items[i] for i in item_ids];repo_ids={i.get('repo_id') for i in chosen if i.get('repo_id')}
    if not chosen:repo_ids=set(run.get('repositories',{}))
    locations={}
    for rid in repo_ids:
        current=data.get('repositories',{}).get(rid,{}).get('location');original=actual.get('repositories',{}).get(rid,{}).get('location')
        _require(current and original and Path(current).resolve()==Path(original).resolve(),'Repository ownership changed.','CONTEXT_SCOPE_CHANGED')
        locations[rid]=str(Path(current).resolve())
    governing,sources=governing_selections(data.get('governing_input_receipt',{}),data.get('repositories',{}))
    sources.update({sid:{'root':str(PACKAGE_ROOT),'path':value['path']} for sid,value in policy['sources'].items()})
    required={rid for item in chosen for rid in item.get('requirement_ids',[])} if chosen else {r['id'] for r in spec['requirements']}
    selected_spec={**deepcopy(spec),'requirements':[deepcopy(r) for r in spec['requirements'] if r['id'] in required]}
    stage_settings=run['plan'].get('stage',{})
    optional_slices=[key for key in stage_settings.get('optional_slices',[]) if key not in stage_settings.get('required_slices',[])]
    selection={'optional_slices':optional_slices,'spec':selected_spec,'spec_hash':content_hash(spec),'item_ids':list(item_ids),'stage':stage,'governing':governing,
               'documents':[{'source_id':sid} for sid in policy['stage_reads'][stage]]}
    scope={'run_id':run['id'],'item_ids':list(item_ids),'stage':stage,'attempt_id':(run.get('active_attempt') or {}).get('token'),
        'attempt':deepcopy(run.get('active_attempt')),'binding_id':binding_id,'revision':envelope.get('revision'),'representation':representation,'output_mode':output_mode,'context_max_bytes':max_bytes}
    if checkpoint_operation is not None:scope['checkpoint_operation']=deepcopy(checkpoint_operation)
    files={**validated_files,**grounding_files}
    for record in data.get('governing_input_receipt',{}).get('files',{}).values():
        rid=record['repo_id'];locations[rid]=str(Path(data['repositories'][rid]['location']).resolve())
    prefetch_sources(sources.values())
    for source in sources.values():
        path=document_path(source)
        if str(path) not in files:files[str(path)]=_file_hash(path)
    policy_path=PACKAGE_ROOT/'definitions/documentation.json'
    files[str(policy_path)]=_file_hash(policy_path)
    _require(load_documentation_policy(PACKAGE_ROOT)==policy,'Documentation policy changed during preflight.','CONTEXT_SOURCE_CHANGED')
    pair=data.get('spec_pair')
    if pair:
        repo=Path(data['repositories'][pair['repo_id']]['location']).resolve();locations[pair['repo_id']]=str(repo)
        import json
        for key in ('json_path','markdown_path'):
            path=repo/pair[key];current_hash=_file_hash(path)
            if key=='markdown_path':_require(current_hash==pair['markdown_hash'],'Specification Markdown changed during preflight.','SPEC_APPROVAL_STALE')
            else:
                try:current_spec=json.loads(path.read_text(encoding='utf-8'))
                except (OSError,ValueError) as exc:raise WorkflowError('SPEC_APPROVAL_STALE','Specification changed during preflight.') from exc
                _require(current_spec==spec and content_hash(current_spec)==pair['content_hash'] and _file_hash(path)==current_hash,'Specification JSON changed during preflight.','SPEC_APPROVAL_STALE')
            files[str(path)]=current_hash
    if not state.get('_storage'):
        from .storage_format import detect_layout
        if detect_layout(root)['layout']=='v2':
            from . import sqlite_store as sql
            with sql.connection(root) as conn:
                _require(sql._meta(conn,'head')==state['version'],'Journal advanced during preparation.')
                state={**state,'_storage':{key:sql._meta(conn,key) for key in ('root_id','layout_id','generation','head_hash')}}
    tail=None if state.get('_storage') else next((event for event in state['operations'].values() if event['sequence']==state['version']),None)
    bindings={'envelope_hash':digest(envelope),'run_hash':working_identity(root,actual),'locations':locations,'spec_pair':deepcopy(pair),'approval_hash':digest(data.get('approval')),
        'storage_identity':deepcopy(state.get('_storage')),'governing_hash':digest(data.get('governing_input_receipt')),'files':files,'tail_hash':state.get('_storage',{}).get('head_hash') if state.get('_storage') else digest(tail) if tail else None}
    projected={'id':run['id'],'plan':{'work_items':deepcopy(chosen)}}
    scoped_envelope=deepcopy(envelope)
    from .action_policy import enforcement_version
    if enforcement_version(actual) is not None:
        from .clarifications import current_questions
        records = {}
        for selected_id in item_ids or [None]:
            for question in current_questions(actual, {'item_id': selected_id} if selected_id else {}):
                records[question['id']] = deepcopy(question)
        if records:
            scoped_envelope['clarifications'] = {'required': True, 'binding': digest(records),
                'records': [records[key] for key in sorted(records)]}
    from .review_policy import review_version
    if review_version(actual) == 1:
        from .implementation_contracts import selected_contracts, contract_binding
        if binding_id and binding.get('role') not in {'implementer','acceptance-reviewer'}:
            from .review_dispatch import specialist_scope
            specialist=specialist_scope(actual,binding)
            scoped_envelope['specialist']={'role':specialist['role'],'perspective':specialist['perspective'],
                'scope_hash':digest(specialist),'assessment_hash':specialist['assessment_hash'],
                'required_perspectives':specialist['assessment']['required_perspectives']}
        if binding_id and binding.get('role')!='implementer':
            from .stored_records import require_package
            from .adversarial_reviews import publish_review_input
            package=require_package(actual.get('review_packages',{}).get(binding.get('package_hash')))
            _require(bool(package),'Current reviewer package is missing.','REVIEW_PACKAGE_STALE')
            ref=publish_review_input(root,package)
            scoped_envelope['review_input']=ref
            files[ref['artifact_ref']]=_file_hash(Path(ref['artifact_ref']))
        selected = {}
        for selected_id in item_ids or [None]:
            selected_scope={'role':'item','item_id':selected_id} if selected_id else {'role':'branch'}
            for contract in selected_contracts(actual,selected_scope):
                if contract:selected[contract['contract_hash']]=deepcopy(contract)
        scoped_envelope['implementation_contracts']={'required':True,'records':list(selected.values()),
            'binding':contract_binding(actual,{'item_id':item_ids[0]} if len(item_ids)==1 else {})}
        rationales=[deepcopy(r) for r in actual.get('fix_rationales',{}).values()
                    if not item_ids or r.get('scope',{}).get('item_id') in item_ids]
        if rationales:scoped_envelope['fix_rationales']={'required':True,'records':rationales}
    # Reserve diagnostic shape before optional content spends the byte budget.
    scoped_envelope['preparation']={'preflight_ms':9999999999999,'worker_ms':9999999999999,'total_ms':9999999999999,'journal_version':state['version'],'binding_hash':'0'*64}
    payload={'root':str(root),'scope':scope,'run':projected,'envelope':scoped_envelope,'selection':selection,'sources':sources,'policy':policy}
    elapsed=borrowed_read_ms+max(int((time.monotonic()-started)*1000),checked['timing']['preflight_ms'])
    return PreparedContext(str(root),state['version'],scope,payload,bindings,elapsed,_identity(str(root),state['version'],scope,payload,bindings),state)


def assert_preparation_current(root:Path,prepared:PreparedContext,state:dict,*,phase='freshness')->None:
    try:_assert_preparation_current(root,prepared,state)
    except WorkflowError as exc:
        raise WorkflowError(exc.code,str(exc),{**exc.details,'phase':phase}) from exc


def _assert_preparation_current(root:Path,prepared:PreparedContext,state:dict)->None:
    _require(isinstance(prepared,PreparedContext) and str(Path(root).resolve())==prepared.root,'Prepared context belongs to another root.')
    _require(prepared.binding_hash==_identity(prepared.root,prepared.journal_version,prepared.scope,prepared.payload,prepared.source_bindings),'Prepared context content changed.')
    _require(state['version']==prepared.journal_version,'Journal advanced after preparation.')
    if prepared.source_bindings.get('storage_identity'):
        from . import sqlite_store as sql
        with sql.connection(root) as conn:
            identity={key:sql._meta(conn,key) for key in ('root_id','layout_id','generation','head_hash')}
            _require(identity==prepared.source_bindings['storage_identity'],'Storage layout, generation or journal head changed.')
        _require(state.get('_storage')==identity,'Supplied state has an older storage identity.')
    else:
        event_dir=Path(root)/'events';next_event=event_dir/f'{prepared.journal_version+1:08d}.json'
        _require(not next_event.exists() and not next_event.is_symlink(),'Journal advanced after preparation.')
        if prepared.journal_version:
            import json
            tail=event_dir/f'{prepared.journal_version:08d}.json'
            _require(not tail.is_symlink(),'Journal tail changed.')
            try:current=json.loads(tail.read_text(encoding='utf-8'))
            except (OSError,ValueError) as exc:raise WorkflowError('CONTEXT_PREPARATION_STALE','Journal tail unavailable; retry.') from exc
            _require(digest(current)==prepared.source_bindings['tail_hash'],'Journal tail changed.')
    data=state['data'];actual=data.get('runs',{}).get(prepared.scope['run_id'])
    _require(working_identity(root,actual)==prepared.source_bindings['run_hash'],'Run changed after preparation.')
    _require(data.get('spec_pair')==prepared.source_bindings['spec_pair'] and digest(data.get('approval'))==prepared.source_bindings['approval_hash']
        and digest(data.get('governing_input_receipt'))==prepared.source_bindings['governing_hash'],'Approval inputs changed.')
    for rid,location in prepared.source_bindings['locations'].items():
        _require(str(Path(data.get('repositories',{}).get(rid,{}).get('location','')).resolve())==location,'Repository ownership changed.','CONTEXT_SCOPE_CHANGED')
    if prepared.scope.get('binding_id'):
        from .hosts import validate_binding
        binding=validate_binding(data,prepared.scope['binding_id'],prepared.scope['revision'])
        _require(binding['run_id']==prepared.scope['run_id'],'Host scope changed.','CONTEXT_SCOPE_CHANGED')
    _assert_files_current(prepared.source_bindings['files'])


def compose_prepared(prepared_payload:dict)->dict:
    from .task_views import build_task_view
    p=prepared_payload;scope=p['scope']
    return build_task_view(p['run'],p['envelope'],p['selection'],p['sources'],p['policy'],root=Path(p['root']),
        max_bytes=scope['context_max_bytes'],representation=scope['representation'],output_mode=scope['output_mode'])


def finish_prepared(prepared,result,worker_ms=0):
    from .task_views import _measure_view
    result=deepcopy(result)
    result['preparation']={'preflight_ms':prepared.preflight_ms,'worker_ms':worker_ms,'total_ms':prepared.preflight_ms+worker_ms,
        'journal_version':prepared.journal_version,'binding_hash':prepared.binding_hash}
    result=_measure_view({k:v for k,v in result.items() if k!='task_view'},result['task_view'],prepared.scope['context_max_bytes'],result.get('budget',{}).get('optional_omitted',[]),optional_slices=prepared.payload['selection'].get('optional_slices',[]))
    from .context_budget import decision_bytes
    measured=decision_bytes(result)
    if measured>prepared.scope['context_max_bytes']:
        from .context_budget import settled_setting_bytes
        envelope={k:v for k,v in result.items() if k!='task_view'};omitted=result.get('budget',{}).get('optional_omitted',[]);slices=prepared.payload['selection'].get('optional_slices',[])
        needed=settled_setting_bytes(lambda value:decision_bytes(_measure_view(envelope,result['task_view'],value,list(omitted),optional_slices=slices)),measured)
        exc=WorkflowError('CONTEXT_BUDGET_EXCEEDED','Prepared context exceeds its byte budget.',{'required_bytes':measured,'max_bytes':prepared.scope['context_max_bytes'],'phase':'preflight','action':'Retry preparation from current authoritative inputs.'})
        add_limit_fields(exc.details,exc.code,prepared);exc.details['required_setting_bytes']=needed;raise exc
    return result


def add_limit_fields(details,code,prepared):
    """A refused brief names the limit, the measured and effective values, their source and the setting."""
    if code!='CONTEXT_BUDGET_EXCEEDED' or type(details.get('required_bytes')) is not int:return details
    data=prepared._state['data']
    details.update(brief_limit_fields(prepared.scope['context_max_bytes'],details['required_bytes'],data=data,run=data.get('runs',{}).get(prepared.scope['run_id'])))
    return details


def normalize_stage(stage):
    return {'build':'implementation','verification':'implementation','branch-review':'review','item-review':'review',
        'pr-review':'review','pr-rework':'implementation','scan':'ingest','debugging':'build-work','hardening':'build-work',
        'architecture':'project-context','security':'review-work','delivery':'workflow','pr-opening':'workflow','delivered':'workflow','discarded':'workflow'}.get(stage,stage)


def read_context_state(root:Path,*,run_id=None,operation_id=None,binding_id=None)->dict:
    """Internal caller timing, kept outside the public replayed state shape."""
    started=time.perf_counter()
    if binding_id:
        from .host_projection import read_host
        state=read_host(root,run_id=run_id,binding_id=binding_id,operation_id=operation_id)
    else:state=read_current(root,run_id=run_id,operations=(operation_id,),active_runs=run_id is None)
    return {**state,'_context_read_ms':max(0,int((time.perf_counter()-started)*1000))}


def commit_prepared_attempt(root:Path,prepared:PreparedContext,operation_id:str,event:dict)->dict:
    from .store import transact
    _require(isinstance(prepared,PreparedContext),'An internal prepared context is required.')
    request=event.get('payload',{});attempt=prepared.scope.get('attempt') or {}
    kind='run.reverification.started' if attempt.get('mode')=='reverify' else 'run.attempt.issued'
    _require(event.get('kind')==kind and request.get('run_id')==prepared.scope['run_id']
        and request.get('attempt')==attempt,'Attempt event differs from the prepared transition.')
    try:
        result=transact(root,prepared.journal_version,operation_id,event,
            precommit=lambda state:assert_preparation_current(root,prepared,state,phase='commit'))
    except WorkflowError as exc:
        if exc.code=='STALE_STATE':raise WorkflowError('CONTEXT_PREPARATION_STALE','Journal advanced after context preparation; retry with current inputs.',{'phase':'commit','action':'Rebuild current context before retrying.'}) from exc
        raise
    finally:prepared.release()
    _require(result['event']['kind']==kind and result['event']['payload'].get('run_id')==prepared.scope['run_id'],
        'Operation ID belongs to another transition.','OPERATION_CONFLICT')
    return result
