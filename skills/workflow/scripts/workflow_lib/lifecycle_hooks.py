"""Portable bounded lifecycle operations, separate from workflow authorization."""
from __future__ import annotations

import json
import math
from pathlib import Path
import sys
import time
from uuid import uuid4

from .context_artifacts import store_context_artifact
from .context_budget import wire_decision_bytes
from .document_units import canonical, digest
from .hook_envelopes import project_control, load_control, HOST_MESSAGE, has_body_collections
from .process_transport import JsonLineProcess
from .limits import LIMITS, limit_error, resolve_brief_budget, request_brief_budget
from .store import WorkflowError
from .subprocess_env import minimal_env

WORKER_PATH = Path(__file__).resolve().parents[1] / 'context_hooks.py'
WIRE_MAX_BYTES = LIMITS['hook.wire_max_bytes'].default
WIRE_RESERVE_BYTES = LIMITS['hook.wire_reserve_bytes'].default
WORKER_DEADLINE_SECONDS = LIMITS['hook.worker_deadline_seconds'].default
WORKER_INPUT_BYTES = LIMITS['hook.worker_input_max_bytes'].default


def _wire_overflow(measured, max_bytes, source=None, **extra):
    """HOOK_OUTPUT_OVERFLOW with the limit fields; a caller bound other than the registry default is an argument."""
    effective = {'value': max_bytes, 'source': source or ('default' if max_bytes == WIRE_MAX_BYTES else 'argument'),
                 'setting': LIMITS['hook.wire_max_bytes'].setting}
    return limit_error('HOOK_OUTPUT_OVERFLOW', 'hook.wire_max_bytes', measured, effective,
                       'Mandatory hook control exceeds the wire bound.').details | extra


OPERATIONS = {'prepare-context', 'invalidate-context', 'plan-validation', 'digest-verification', 'check-context-regressions'}


def _finish(body, name, request, started, deadline_seconds, max_bytes, required):
    body = dict(body)
    body.update(hook=name, elapsed_ms=max(0, int((time.monotonic() - started) * 1000)),
                limits={'deadline_seconds': deadline_seconds, 'max_bytes': max_bytes},
                request_hash=digest(request), output_bytes=0)
    body.setdefault('source_hashes', {})
    body.setdefault('configuration_hash', None)
    body.setdefault('artifact_refs', [])
    if body['status'] != 'allow':
        body['status'] = 'block' if required else 'advisory-error'
        if isinstance(request, dict) and isinstance(request.get('result'), dict):
            body['original_result'] = {k: v for k, v in request['result'].items()
                                       if k in {'passed', 'status', 'exit_code', 'failure', 'attempt_id', 'token'}}
    for _ in range(10):
        size = len(canonical(body))
        if body['output_bytes'] == size:
            break
        body['output_bytes'] = size
    return body


def _dispatch_worker(name: str, request: dict, *, deadline_seconds: float = WORKER_DEADLINE_SECONDS,
                       max_bytes: int = WIRE_MAX_BYTES, required: bool = False, reserve_bytes: int = WIRE_RESERVE_BYTES,
                       limit_source: str | None = None, input_max_bytes: int = WORKER_INPUT_BYTES,
                       input_source: str = 'default') -> dict:
    started = time.monotonic()
    body = {'status': 'block', 'reason_code': 'HOOK_INPUT_INVALID'}
    valid = (name in OPERATIONS and isinstance(request, dict)
             and type(deadline_seconds) in (int, float) and math.isfinite(deadline_seconds) and 0 < deadline_seconds <= 3600
             and type(max_bytes) is int and 1024 <= max_bytes <= 1024 * 1024)
    if valid:
        try:
            regression_policy=None
            if name=='check-context-regressions':
                from .hook_regressions import read_policy
                regression_policy=read_policy(request)
            message = {'name': name, 'request': request, 'max_bytes': max_bytes, 'reserve_bytes': reserve_bytes,
                       'deadline_seconds': deadline_seconds, 'input_max_bytes': input_max_bytes, 'input_source': input_source}
            sent = len((json.dumps(message, separators=(',', ':')) + '\n').encode())
            if sent > input_max_bytes:
                # Refused here, so the worker never starts for a request it would refuse.
                effective = {'value': input_max_bytes, 'source': input_source, 'setting': LIMITS['hook.worker_input_max_bytes'].setting}
                raise limit_error('HOOK_INPUT_UNAVAILABLE', 'hook.worker_input_max_bytes', sent, effective,
                                  f'The hook request is {sent} bytes; hook.worker_input_max_bytes is {input_max_bytes} bytes.')
            # The transport is bounded independently of the smaller inline result budget.
            with JsonLineProcess([sys.executable, '-B', str(WORKER_PATH)], WORKER_PATH.parent,
                                 max(input_max_bytes, max_bytes + 64), env=minimal_env()) as worker:
                worker.send(message, max(0.001, deadline_seconds - (time.monotonic() - started)))
                body = worker.next(max(0.001, deadline_seconds - (time.monotonic() - started)))
            if not isinstance(body, dict) or body.get('status') not in {'allow', 'block', 'advisory-error'} or not isinstance(body.get('reason_code'), str):
                raise ValueError('invalid hook response')
            if body['status']=='allow':
                from .prepared_authority import require, exact
                required_keys={'status','reason_code','result','source_hashes','configuration_hash','artifact_refs'}
                require(required_keys<=set(body) and not set(body)-required_keys-{'message'},'response')
                exact(body['reason_code'],'HOOK_COMPLETE','reason_code')
                if 'message' in body:exact(body['message'],HOST_MESSAGE,'message')
                if name=='check-context-regressions':
                    from .hook_regressions import validate_reply
                    validate_reply(request,body,regression_policy)
            if len(canonical(body)) > max_bytes:
                body = {'status': 'block', 'reason_code': 'HOOK_OUTPUT_OVERFLOW', 'details': _wire_overflow(len(canonical(body)), max_bytes, limit_source)}
        except WorkflowError as exc:
            body = {'status':'block','reason_code':exc.code,'details':exc.details}
        except TimeoutError:
            body = {'status': 'block', 'reason_code': 'HOOK_DEADLINE_EXCEEDED', 'details': {'phase': 'worker', 'action': 'Retry from current inputs; retain diagnostics if bounded composition still times out.'}}
        except (ValueError, EOFError, OSError, RuntimeError, TypeError):
            body = {'status': 'block', 'reason_code': 'HOOK_OUTPUT_INVALID'}
    result = _finish(body, name, request, started, deadline_seconds, max_bytes, required)
    if valid and result['output_bytes'] > max_bytes:
        result = _finish({'status': 'block', 'reason_code': 'HOOK_OUTPUT_OVERFLOW',
                          'details': _wire_overflow(result['output_bytes'], max_bytes, limit_source)}, name, request,
                          started, deadline_seconds, max_bytes, required)
    if isinstance(request, dict) and isinstance(request.get('root'), str):
        from .context_metrics import record_context_measurement
        identifier = request.get('operation_id')
        identifier = identifier if isinstance(identifier, str) else uuid4().hex
        record_context_measurement(Path(request['root']), {'operation_id': identifier + ':hook:' + name,
            'operation': 'hook.' + name, 'run_id': request.get('run_id'), 'stage': request.get('stage'),
            'helper_calls': 1, 'duration_ms': result['elapsed_ms'], 'envelope_bytes': result['output_bytes']})
    return result


def execute_hook(name: str, request: dict, *, max_bytes: int, deadline_seconds: float, reserve_bytes: int = WIRE_RESERVE_BYTES) -> dict:
    """Worker-only allowlist. No arbitrary argv, native launch or gate mutations."""
    if name not in OPERATIONS or not isinstance(request, dict) or not isinstance(request.get('root'), str):
        raise WorkflowError('HOOK_INPUT_INVALID', 'known hook and selected control root are required')
    root = Path(request['root']).expanduser().resolve()
    source_hashes, config_hash = {}, request.get('policy_hash')
    if name == 'prepare-context':
        from .context_transport import load_preparation
        from .context_preparation import compose_prepared
        reference=request.get('preparation_ref')
        if not isinstance(reference,dict):raise WorkflowError('HOOK_INPUT_INVALID','Parent-prepared scoped context is required.')
        payload=load_preparation(root,reference,request.get('binding_hash'))
        result=compose_prepared(payload)
        source_hashes=result['task_view'].get('source_hashes',{})
        config_hash=digest(payload['policy'])
    elif name == 'invalidate-context':
        from .context_artifacts import invalidate_context_artifacts
        if not isinstance(request.get('observed_sources'), dict) or not isinstance(config_hash, str):
            raise WorkflowError('HOOK_INPUT_INVALID', 'source identities and policy hash are required')
        source_hashes = request['observed_sources']
        result = invalidate_context_artifacts(root, source_hashes, config_hash)
    elif name == 'plan-validation':
        from .validation_plans import plan_validation
        result = plan_validation(request.get('changed_paths', []), request.get('configuration'),
                                   observed_config_hash=request.get('observed_config_hash'))
        config_hash = result.get('configuration_hash')
    elif name == 'digest-verification':
        from .failure_digests import build_failure_digest
        result = build_failure_digest(request.get('result', {}), request.get('artifacts', {}),
            max_bytes=max_bytes - 1024, deadline=time.monotonic() + deadline_seconds)
        source_hashes = result.get('source_hashes', {})
    else:
        from .context_regressions import check_context_regressions
        result = check_context_regressions(Path(request['fixture_root']))
    body = {'status': 'allow', 'reason_code': 'HOOK_COMPLETE', 'result': result,
            'source_hashes': source_hashes, 'configuration_hash': config_hash, 'artifact_refs': []}
    if ('work_items' in result or 'implementation_contracts' in result or has_body_collections(result)
            or len(canonical(body)) > max_bytes - reserve_bytes):
        ref = store_context_artifact(root, result, {'hook': name, 'request_hash': digest(request)})
        # Keep current control-state decisions visible beside the complete artifact.
        envelope = project_control(result)
        body['result'] = {**envelope, 'full_result_artifact_id': ref['artifact_id']}
        body['artifact_refs'] = [ref]
        if has_body_collections(result):
            body['message'] = HOST_MESSAGE
        if wire_decision_bytes(body, result) > max_bytes - reserve_bytes:
            raise WorkflowError('HOOK_OUTPUT_OVERFLOW', 'mandatory hook control envelope exceeds output budget',
                                _wire_overflow(wire_decision_bytes(body, result), max_bytes, artifact_refs=[ref]))
    return body


def _prepared_response(root,prepared,*,deadline_seconds=WORKER_DEADLINE_SECONDS,max_bytes=WIRE_MAX_BYTES,required=True,reserve_bytes=WIRE_RESERVE_BYTES,limit_source=None,input_max_bytes=WORKER_INPUT_BYTES,input_source='default'):
    from .context_transport import store_preparation,remove_preparation
    from .context_preparation import assert_preparation_current,finish_prepared
    assert_preparation_current(root,prepared,prepared._state,phase='preflight')
    from .context_parent_inputs import retain
    retain(root,prepared)
    reference=store_preparation(root,prepared)
    try:
        response=_dispatch_worker('prepare-context',{'root':str(Path(root).resolve()),'run_id':prepared.scope['run_id'],
            'preparation_ref':reference,'binding_hash':prepared.binding_hash},deadline_seconds=deadline_seconds,max_bytes=max_bytes,required=required,reserve_bytes=reserve_bytes,limit_source=limit_source,input_max_bytes=input_max_bytes,input_source=input_source)
        if response['status']=='allow':
            result=load_control(root,response['result'],expected=prepared.payload['envelope'],prepared=prepared)
            from .prepared_authority import validate_prepared_result, exact
            validate_prepared_result(prepared,result)
            exact(response.get('source_hashes'),result['task_view'].get('source_hashes',{}),'source_hashes')
            exact(response.get('configuration_hash'),digest(prepared.payload['policy']),'configuration_hash')
            original_id=response['result'].get('full_result_artifact_id')
            if original_id:
                exact(response.get('artifact_refs'),[{'artifact_id':original_id,
                    'artifact_ref':str(Path(root).resolve()/'context-artifacts'/(original_id+'.json')),
                    'content_bytes':len(canonical(result))}],'artifact_refs')
            else:
                exact(response.get('artifact_refs'),[],'artifact_refs')
            assert_preparation_current(root,prepared,prepared._state)
            result=finish_prepared(prepared,result,response.get('elapsed_ms',0))
            if response['result'].get('full_result_artifact_id'):
                ref=store_context_artifact(root,result,{'hook':'prepare-context','binding_hash':prepared.binding_hash})
                response['result']={**project_control(result), 'full_result_artifact_id':ref['artifact_id']}
                response['artifact_refs']=[ref]
            else:response['result']=result
            for _ in range(10):
                size=len(canonical(response))
                if size==response['output_bytes']:break
                response['output_bytes']=size
            if wire_decision_bytes(response,result)>max_bytes:
                raise WorkflowError('HOOK_OUTPUT_OVERFLOW','Prepared hook control envelope exceeds its output bound.',_wire_overflow(wire_decision_bytes(response,result),max_bytes,limit_source))
        return response
    finally:remove_preparation(root,reference)


def _hook_limits(request):
    """Effective hook limits for a request: committed settings and run overrides, else the registry defaults.

    A hook never fails on settings: any read problem leaves the defaults."""
    data=run=None
    try:
        from .storage_access import read_current
        state=read_current(Path(request['root']).resolve(),run_id=request.get('run_id'),binding_id=request.get('envelope',{}).get('binding_id'))
        data=state['data'];run=data.get('runs',{}).get(request.get('run_id'))
    except Exception:pass
    return _effective_hook_limits(data,run)


def _effective_hook_limits(data,run):
    from .limits import effective_limit, hook_settings
    settings,_=hook_settings(data)
    found={key:effective_limit(name,settings=settings,run=run) for key,name in (('deadline','hook.worker_deadline_seconds'),('wire','hook.wire_max_bytes'),('reserve','hook.wire_reserve_bytes'),('input','hook.worker_input_max_bytes'))}
    return {**{key:value['value'] for key,value in found.items()},'wire_source':found['wire']['source'],'input_source':found['input']['source']}


def run_lifecycle_hook(name: str, request: dict, *, deadline_seconds: float|None=None,max_bytes: int|None=None,required: bool=False)->dict:
    limits=_hook_limits(request) if isinstance(request,dict) and isinstance(request.get('root'),str) else {'deadline':WORKER_DEADLINE_SECONDS,'wire':WIRE_MAX_BYTES,'reserve':WIRE_RESERVE_BYTES,'wire_source':'default','input':WORKER_INPUT_BYTES,'input_source':'default'}
    deadline_seconds=limits['deadline'] if deadline_seconds is None else deadline_seconds
    max_bytes=limits['wire'] if max_bytes is None else max_bytes
    if name!='prepare-context' or not isinstance(request,dict):
        return _dispatch_worker(name,request,deadline_seconds=deadline_seconds,max_bytes=max_bytes,required=required,reserve_bytes=limits['reserve'],limit_source=limits['wire_source'],input_max_bytes=limits['input'],input_source=limits['input_source'])
    started=time.monotonic()
    try:
        from .storage_access import read_current
        from .context_preparation import prepare_context
        root=Path(request['root']).resolve();state=read_current(root,run_id=request.get('run_id'),binding_id=request.get('envelope',{}).get('binding_id'));run=state['data'].get('runs',{}).get(request.get('run_id'))
        if not run:raise WorkflowError('RUN_NOT_FOUND','Context preparation needs a current run.')
        prepared=prepare_context(root,run,request.get('envelope',{}),request.get('item_ids',[]),stage=request.get('stage','implementation'),
            state=state,max_bytes=request_brief_budget(request.get('context_max_bytes'),data=state['data'],run=run),representation=request.get('representation','markdown'),output_mode=request.get('output_mode','full'))
        try:return _prepared_response(root,prepared,deadline_seconds=deadline_seconds,max_bytes=max_bytes,required=required,reserve_bytes=limits['reserve'],limit_source=limits['wire_source'],input_max_bytes=limits['input'],input_source=limits['input_source'])
        finally:prepared.release()
    except (WorkflowError,KeyError,OSError,TypeError,ValueError) as exc:
        return _finish({'status':'block','reason_code':getattr(exc,'code','HOOK_INPUT_INVALID'),'details':getattr(exc,'details',{})},name,request,started,deadline_seconds,max_bytes,required)


class CompositionUnchanged(Exception):
    """The parent-prepared composition inputs equal those of the last delivered brief."""


def prepared_context(root: Path, run: dict, envelope: dict, item_ids: list[str], *, stage: str,
                      max_bytes: int|None=None,representation: str='markdown',output_mode: str='full',state: dict|None=None,prepared=None,on_prepared=None,checkpoint_operation=None,composition_inputs=None)->dict:
    from .context_preparation import prepare_context,_require,normalize_stage,_accept_run,PreparedContext,add_limit_fields
    _require(not (prepared is not None and state is not None),'Supply state or prepared context, not both.')
    owns_preparation=prepared is None
    if prepared is None:prepared=prepare_context(root,run,envelope,item_ids,stage=stage,state=state,max_bytes=max_bytes,representation=representation,output_mode=output_mode,checkpoint_operation=checkpoint_operation)
    else:
        _require(isinstance(prepared,PreparedContext),'An internal prepared context object is required.')
        _accept_run(prepared._state['data']['runs'][run['id']],run)
        _require(prepared.scope['stage']==normalize_stage(stage) and prepared.scope['attempt_id']==(run.get('active_attempt') or {}).get('token'),'Prepared task stage or attempt differs.')
        _require(prepared.source_bindings.get('envelope_hash')==digest(envelope)
            and prepared.scope['run_id']==run['id'] and prepared.scope['item_ids']==item_ids
            and prepared.scope['context_max_bytes']==resolve_brief_budget(max_bytes,data=prepared._state['data'],run=run) and prepared.scope['representation']==representation and prepared.scope['output_mode']==output_mode,
            'Prepared scope differs from this context request.')
    try:
        if owns_preparation and composition_inputs is not None:
            # Checkpoint routing is the only per-call scope field; everything else is parent-verified input.
            scope={k:v for k,v in prepared.scope.items() if k!='checkpoint_operation'}
            composition_inputs['current']=digest({'root':prepared.root,'journal_version':prepared.journal_version,'scope':scope,
                'payload':{**prepared.payload,'scope':scope},'source_bindings':prepared.source_bindings})
            if composition_inputs.get('prior')==composition_inputs['current']:
                # Identical parent-verified inputs compose to the identical brief; the worker adds nothing.
                from .context_preparation import assert_preparation_current
                assert_preparation_current(root,prepared,prepared._state)
                raise CompositionUnchanged()
        hook_limits=_effective_hook_limits(prepared._state['data'],prepared._state['data'].get('runs',{}).get(run['id']))
        response=_prepared_response(root,prepared,deadline_seconds=hook_limits['deadline'],max_bytes=hook_limits['wire'],
            reserve_bytes=hook_limits['reserve'],limit_source=hook_limits['wire_source'],input_max_bytes=hook_limits['input'],input_source=hook_limits['input_source'])
        if response['status']!='allow':raise WorkflowError(response['reason_code'],'Required context preparation failed.',add_limit_fields({'phase':'composition','hook':response,**response.get('details',{})},response['reason_code'],prepared))
        authority={**prepared.payload['envelope'],'preparation':{**prepared.payload['envelope']['preparation'],
            'journal_version':prepared.journal_version,'binding_hash':prepared.binding_hash}}
        result=load_control(root,response['result'],expected=authority,prepared=prepared,finished=True)
        from .context_preparation import assert_preparation_current
        assert_preparation_current(root,prepared,prepared._state)
        if on_prepared is not None:
            on_prepared(prepared)
            owns_preparation=False # The internal dispatcher now owns its lease.
        return result
    finally:
        if owns_preparation:prepared.release()


def verification_projection(root: Path, result: dict, *, report_format: str = 'json') -> dict:
    original = result.get('proof', result)
    response = run_lifecycle_hook('digest-verification', {'root': str(Path(root).resolve()),
        'result': {**original, 'report_format': report_format}, 'artifacts': {'root': str(Path(root).resolve())}})
    return {**result, 'failure_digest': response}
