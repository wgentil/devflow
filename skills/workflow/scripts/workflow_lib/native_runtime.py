"""Production native discovery and scoped invocation coordinator; hooks never call it."""

from .action_policy import enforcement_version
from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import sys
import time
from .platform_lock import exclusive_file
from .process_liveness import process_alive
from contextlib import contextmanager,ExitStack
from .host_projection import read_host
from .storage_pins import reservation
from .store import WorkflowError, transact, HOST_CONTEXT, _atomic_json
from .hosts import validate_binding, invocation_scope
from .releases import PACKAGE_ROOT, release_descriptor, check_release
from .model_policy import effective_preferences, resolve_profile
from .native_models import NativeCache, CodexBackend, ClaudeBackend, NativeError
from .host_completion import host_brief
from .evidence import _blob
from .limits import brief_limit_fields, effective_value, invoke_timeout, limit_error, native_prompt_check, settings_for

def _message_blob(root, reference, expected_hash=None):
    """Read only the exact confined content-addressed native evidence object."""
    def refuse():
        raise WorkflowError('NATIVE_MESSAGE_EVIDENCE_INVALID', 'Missing, corrupt or substituted native message evidence.')
    if not isinstance(reference, str): refuse()
    parts = reference.split('/')
    if len(parts) != 4 or parts[:2] != ['artifacts', 'sha256']: refuse()
    identifier = parts[2] + parts[3]
    if len(parts[2]) != 2 or len(identifier) != 64 or any(c not in '0123456789abcdef' for c in identifier): refuse()
    if expected_hash is not None and identifier != expected_hash: refuse()
    root = Path(root).resolve(); path = root.joinpath(*parts)
    if any(candidate.is_symlink() for candidate in (path, path.parent, path.parent.parent, path.parent.parent.parent)): refuse()
    try:
        if not path.resolve().is_relative_to(root) or not path.is_file(): refuse()
        raw = path.read_bytes()
    except OSError as exc:
        raise WorkflowError('NATIVE_MESSAGE_EVIDENCE_INVALID', 'Native evidence is unavailable.') from exc
    if hashlib.sha256(raw).hexdigest() != identifier: refuse()
    return raw


def inspect_agent_messages(root, receipt):
    """Verify new evidence against its journal-held receipt; old receipts stay legacy."""
    fields = ('agent_messages_ref', 'agent_messages_hash', 'report_selection')
    if not any(field in receipt for field in fields): return None
    def need(value):
        if not value: raise WorkflowError('NATIVE_MESSAGE_EVIDENCE_INVALID', 'Native message evidence differs from its actual receipt.')
    need(all(field in receipt for field in fields))
    try:
        value = json.loads(_message_blob(root, receipt['agent_messages_ref'], receipt['agent_messages_hash']))
    except (ValueError, UnicodeError) as exc:
        raise WorkflowError('NATIVE_MESSAGE_EVIDENCE_INVALID', 'Malformed native message evidence.') from exc
    need(isinstance(value, dict) and set(value) == {'schema_version', 'invocation_id', 'invocation_ref', 'thread_id', 'scope', 'items'})
    need(value['schema_version'] == 1 and value['invocation_id'] == receipt.get('invocation_id')
         and value['invocation_ref'] == receipt.get('invocation_ref') and value['scope'] == receipt.get('scope'))
    need(isinstance(value['thread_id'], str) and value['invocation_ref'] == 'codex://' + value['thread_id'])
    need(isinstance(value['items'], list) and all(isinstance(item, dict) and item.get('type') == 'agentMessage' for item in value['items']))
    from .native_models import select_agent_message_output
    output, selection = select_agent_message_output(value['items'])
    need(selection == receipt['report_selection'])
    if receipt.get('transport_completed') is True:
        need(_message_blob(root, receipt.get('output_ref')) == output.encode('utf-8'))
    return value


def _retain_agent_messages(root, binding, identifier, scope, backend, result):
    if binding['host'] != 'codex': return
    items = result.pop('agent_messages', None)
    if items is None: items = getattr(backend, 'agent_messages', None)
    # Older injected/retained producers have no message stream; never invent one.
    if not isinstance(items, list): return
    from .native_models import select_agent_message_output
    _, selection = select_agent_message_output(items)
    configured = getattr(backend, 'configured', None)
    configured = configured if isinstance(configured, dict) else {}
    invocation = result.get('invocation_ref') or configured.get('invocation_ref')
    if not invocation: return
    result.setdefault('invocation_ref', invocation)
    value = {'schema_version': 1, 'invocation_id': identifier, 'invocation_ref': invocation,
             'thread_id': configured.get('thread_id'), 'scope': deepcopy(scope), 'items': deepcopy(items)}
    raw = json.dumps(value, sort_keys=True, ensure_ascii=True, separators=(',', ':')).encode('utf-8')
    result.update(agent_messages_ref=_blob(root, raw), agent_messages_hash=hashlib.sha256(raw).hexdigest(),
                  report_selection=selection)
    _message_blob(root, result['agent_messages_ref'], result['agent_messages_hash'])


@contextmanager
def _native_lease(path):
    with path.open('a+b') as handle:
        try:
            with exclusive_file(handle, blocking=False):
                yield handle
        except BlockingIOError as exc:
            raise WorkflowError('NATIVE_INVOCATION_ACTIVE', 'Native invocation lease is held.') from exc



def require_stable_backend(run,host,identity):
    """A run keeps its pinned host executable; a different one needs a re-pin or a new run.

    The pin is the first recorded receipt's backend, or the host's latest `backend-repin` receipt and the receipts
    after it (AUT-11). An identity without `version` (checked before the host has run at all) compares path and
    hashes only. The Windows launch chain and shim target compare when the earlier receipt recorded them too.
    """
    from .backend_pin import effective_receipts,refusal_details
    for receipt in effective_receipts(run,host):
        prior=receipt.get('backend')
        if not isinstance(prior,dict) or prior.get('host',host)!=host:continue
        keys=[k for k in ('path','sha256','version') if k in identity or k!='version']+[k for k in ('launch','shim') if k in prior]
        if any(prior.get(k)!=identity.get(k) for k in keys):
            details=refusal_details(host,prior,identity)
            attempt=run.get('active_attempt') if isinstance(run,dict) else None
            if isinstance(attempt,dict) and attempt.get('token'):
                details['attempt']={'attempt_id':attempt['token'],'item_id':attempt.get('item_id'),'run_id':run.get('id')}
            raise WorkflowError('WORKER_BACKEND_CHANGED','Native host executable changed within this run; '
                +('re-pin it with `host backend-repin`' if details['repinnable'] else 'start a new run')+' to use it.',details)


def protected_roots(root,data,run):
    """The control root and every registered repository location: trees a host may not be installed in."""
    locations=[str(root)] if root is not None else []
    for repositories in (data.get('repositories'),run.get('repositories') if isinstance(run,dict) else None):
        if isinstance(repositories,dict):
            locations+=[repo['location'] for repo in repositories.values() if isinstance(repo,dict) and isinstance(repo.get('location'),str)]
    return tuple(locations)


def pin_backend(backend,run,host,roots=()):
    """Resolve the backend's executable and check it against the run before any host process starts.

    `run` is any record holding `model_receipts`: a workflow run, or a standalone review session. A host
    inside the project or `roots` is refused, and so is a wrapper (ruling R42). Path and hashes are checked
    before the version probe runs the host; the full identity is checked after. Every entry point that
    starts a backend calls this first: native invocation, run model probe, `host model-discover`, handoff
    and repair discovery, and session reviews and repairs.
    """
    if roots:
        try:backend.protected_roots=tuple(roots)
        except AttributeError:pass
    pinned=getattr(backend,'executable_identity',None)
    pinned=pinned(check=lambda found:require_stable_backend(run,host,found)) if callable(pinned) else None
    if isinstance(pinned,dict):require_stable_backend(run,host,pinned)
    return pinned if isinstance(pinned,dict) else None


REVIEW_KEYS=('run_id','role','stage','package_hash','item_id','perspective')


def protocol_refusals(run,scope):
    """Task 27h (ruling HA5): which protocol refusal of this review in the run the current one is (1 for the first): the
    run's NATIVE_UNAVAILABLE receipts at the protocol phase whose scope names the same role, stage, package, item and
    perspective, whatever reviewer binding dispatched them, plus this one."""
    key=tuple((scope or {}).get(k) for k in REVIEW_KEYS)
    return 1+sum(1 for receipt in (run.get('model_receipts') or {}).values()
                 if isinstance(receipt,dict) and receipt.get('reason_code')=='NATIVE_UNAVAILABLE'
                 and receipt.get('phase')=='protocol' and isinstance(receipt.get('scope'),dict)
                 and tuple(receipt['scope'].get(k) for k in REVIEW_KEYS)==key)


def policy():return json.loads((PACKAGE_ROOT/'definitions/model-policy.json').read_text(encoding='utf-8'))


def invocation_context(binding, stage, brief, task, max_bytes, *, data=None, run=None):
    if type(max_bytes) is not int or max_bytes <= 0:
        raise WorkflowError('NATIVE_CONTEXT_BUDGET_INVALID', 'context_max_bytes must be a positive integer')
    actor = 'DevFlow actor ' + binding['actor_id'] + '; stage ' + stage + '.'
    configuration = actor + ' Follow the scoped authoritative brief in the turn input.' if binding['host'] == 'codex' else ''
    prompt = actor + '\nScoped authoritative brief:\n' + json.dumps(brief, ensure_ascii=False, separators=(',', ':')) + '\nTask:\n' + task
    size = len(configuration.encode('utf-8')) + len(prompt.encode('utf-8'))
    from .context_budget import reserved_context
    reserved_prompt = actor + '\nScoped authoritative brief:\n' + json.dumps(reserved_context(brief), ensure_ascii=False, separators=(',', ':')) + '\nTask:\n' + task
    admission_size = len(configuration.encode('utf-8')) + len(reserved_prompt.encode('utf-8'))
    reserved_bytes = len(reserved_prompt.encode('utf-8'))
    prompt_cap = effective_value('review.reviewer_prompt_max_bytes', data=data, run=run)
    if admission_size > max_bytes or reserved_bytes > prompt_cap['value']:
        message = 'known configuration/turn text exceeds budget; rescope or explicitly increase context_max_bytes'
        fields = (brief_limit_fields(max_bytes, admission_size, data=data, run=run) if admission_size > max_bytes
                  else limit_error('NATIVE_CONTEXT_OVERFLOW', 'review.reviewer_prompt_max_bytes', reserved_bytes, prompt_cap, message).details)
        raise WorkflowError('NATIVE_CONTEXT_OVERFLOW', message,
            {**fields, 'known_text_bytes': size, 'max_bytes': max_bytes, 'artifact_refs': brief.get('evidence_refs', [])})
    return {'configuration_text': configuration, 'prompt': prompt, 'known_text_bytes': size,
            'coverage': 'Known configuration/turn text; host/protocol envelopes and hidden context are outside coverage.'}

def pointer_path(root,binding):
    name=hashlib.sha256((binding['host']+':'+binding['binding_id']).encode()).hexdigest()
    return Path(root)/'native-model-context'/f'{name}.json'


def cached_context(root,binding):
    if root is None:return None
    try:pointer=json.loads(pointer_path(root,binding).read_text(encoding='utf-8'))
    except (OSError,ValueError):return None
    if not isinstance(pointer,dict) or pointer.get('binding_revision')!=binding.get('revision'):return None
    return NativeCache(root).get(binding['host'],pointer.get('account_key'),policy()['version'],release_descriptor()['fingerprint'],time.time())


def discover(root,binding,refresh=False,backend=None,*,data=None):
    """Discover the host's models. A backend made here is pinned before its first process starts.

    A caller that passes `backend` has already pinned it; otherwise the binding's run (from `data`, or read
    from the control root) supplies the earlier receipts and protected roots, as for a run model probe.
    """
    owned=backend is None;backend=backend or (CodexBackend if binding['host']=='codex' else ClaudeBackend)(binding['project_dir'])
    try:
        if owned:
            if data is None:data=read_host(root,binding_id=binding['binding_id'])['data']
            run=data.get('runs',{}).get(binding.get('run_id'))
            pin_backend(backend,run if isinstance(run,dict) else {},binding['host'],protected_roots(root,data,run))
        identity=backend.identity();version=policy()['version'];release=release_descriptor()['fingerprint'];cache=NativeCache(root);now=time.time()
        context=None if refresh or not identity.get('cacheable') else cache.get(binding['host'],identity['account_key'],version,release,now)
        reused=context is not None
        if context is None:context=backend.discover();cache.put(binding['host'],identity['account_key'],version,release,context,now,900)
        path=pointer_path(root,binding);path.parent.mkdir(parents=True,exist_ok=True)
        _atomic_json(path,{'account_key':identity['account_key'],'binding_revision':binding['revision']})
        return {**context,'account_key':identity['account_key'],'cache_hit':reused,'cacheable_account':identity.get('cacheable',False)}
    finally:
        if owned:backend.close()


def preferences(data,binding,stage):return {**effective_preferences(data['runs'][binding['run_id']],stage,binding['host']),'host':binding['host'],'stage':stage}

def prices(data,request):return data.get('prices',{}).get(request.get('price_version'))


def resolve(data,binding,stage,context=None,task=None):
    request=preferences(data,binding,stage);context=context or {}
    if task is not None:request['task']=task
    return resolve_profile(policy(),request,context.get('capabilities',{'configure':False,'observe':False,'models':[],'efforts':[]}),context.get('discovery',{}),prices(data,request))


def candidate_intent(data,binding,stage,context,task=None):
    """Only an explicit permitted advisory selection may await actual native access."""
    request=preferences(data,binding,stage);pin=request.get('pin');cap=context['capabilities']
    if not pin or request.get('mode','advisory')!='advisory' or not cap.get('configure'):return resolve(data,binding,stage,context,task)
    # This is eligibility of the requested intent, not an availability observation.
    proposed=deepcopy(context);proposed['capabilities']['models']=list(set(proposed['capabilities']['models'])|{pin})
    proposed['capabilities'].setdefault('model_efforts',{})[pin]=cap['efforts']
    proposed['discovery']['models'][pin]='available'
    decision=resolve(data,binding,stage,proposed,task)
    if decision['status']=='allow' and decision.get('resolved'):
        return {**decision,'status':'pending-access','reason_code':'NATIVE_ACCESS_PENDING','eligible_reason_code':decision['reason_code'],'dispatch':False}
    return decision


def invalidate(root,binding,context):
    NativeCache(root).invalidate(binding['host'],context['account_key'],policy()['version'],release_descriptor()['fingerprint'])


def remember_selected(root,binding,context,resolved):
    updated={k:deepcopy(context[k]) for k in ('capabilities','discovery')}
    model=resolved['model'];effort=resolved['effort']
    updated['discovery']['models'][model]='available'
    if model not in updated['capabilities']['models']:updated['capabilities']['models'].append(model)
    values=updated['capabilities'].setdefault('model_efforts',{}).setdefault(model,[])
    if effort not in values:values.append(effort)
    NativeCache(root).put(binding['host'],context['account_key'],policy()['version'],release_descriptor()['fingerprint'],updated,time.time(),900)


@reservation('native-dispatch')
def probe(root,binding,stage,refresh=False,*,estimated_cost=None,operation_id=None,budget_owner=None,data_override=None):
    data=data_override or read_host(root,binding_id=binding['binding_id'])['data']
    if enforcement_version(data['runs'][binding['run_id']]) is not None:
        from .probe_budget import budgeted_probe
        return budgeted_probe(root,binding,stage,refresh,estimated_cost,operation_id,
            lambda guard:_probe(root,binding,stage,refresh,data,guard),owner=budget_owner,data=data)
    return _probe(root,binding,stage,refresh,data)


def _probe(root,binding,stage,refresh,data,before_invoke=None):
    backend=(CodexBackend if binding['host']=='codex' else ClaudeBackend)(binding['project_dir'])
    try:
        run=data.get('runs',{}).get(binding.get('run_id'))
        pin_backend(backend,run if isinstance(run,dict) else {},binding['host'],protected_roots(root,data,run))
        context=discover(root,binding,refresh,backend);decision=resolve(data,binding,stage,context)
        if not decision.get('resolved'):decision=candidate_intent(data,binding,stage,context)
        if decision['status'] not in {'allow','pending-access'} or not decision.get('resolved'):return decision
        selected=decision['resolved']
        if binding['host']=='codex':
            backend.configure(selected,'DevFlow selected-model configuration validation. No tools, file access or external actions.','read-only')
            timeout=before_invoke() if before_invoke else 60
            result=backend.invoke(selected,'Reply exactly DEVFLOW_MODEL_PROBE. Do not use tools or inspect files.',binding['actor_id'],'read-only',timeout)
        else:
            timeout=before_invoke() if before_invoke else 60
            result=backend.invoke(selected,'Reply exactly DEVFLOW_MODEL_PROBE. Do not inspect files or use tools.',binding['actor_id'],'none',timeout)
        from .context_metrics import explicit_runtime_usage
        observed_usage=explicit_runtime_usage(result.get('usage'))
        usage={'runtime_usage':observed_usage} if observed_usage else {}
        observed=result.get('observed',{})
        if observed.get('model')!=selected['model'] or observed.get('provider') and observed['provider']!=selected['provider']:
            invalidate(root,binding,context);return {'status':'block','reason_code':'MODEL_SUBSTITUTED','requested':selected,'observed':observed,'invocation_ref':result.get('invocation_ref'),**usage}
        if binding['host']=='codex' and observed.get('effort')!=selected['effort']:
            invalidate(root,binding,context);return {'status':'block','reason_code':'MODEL_SUBSTITUTED','requested':selected,'observed':observed,'invocation_ref':result.get('invocation_ref'),**usage}
        remember_selected(root,binding,context,selected)
        return {'status':'allow','reason_code':'NATIVE_SELECTION_VALIDATED','requested':selected,'observed':observed,'observation_source':result['observation_source'],'invocation_ref':result['invocation_ref'],'capability_validated':False,'mode':decision['mode'],**usage}
    except NativeError as exc:
        if 'context' in locals():invalidate(root,binding,context)
        return {'status':'block','reason_code':exc.code,'error_kind':exc.error_kind,'message':str(exc),**(exc.details or {})}
    finally:backend.close()


def _commit(root,identifier,kind,request,binding,*,prepared=None):
    if kind=='native-start' and prepared is None:
        raise WorkflowError('CONTEXT_PREPARATION_STALE','Dispatch requires its internal prepared context; rebuild before retrying.')
    token=HOST_CONTEXT.set({'binding_id':binding['binding_id'],'revision':binding['revision'],'release':binding['release']})
    try:
        event={'kind':'domain.host.'+kind,'payload':{'request':request}}
        for attempt in range(8):
            state=read_host(root,binding_id=binding['binding_id'],operation_id=identifier);previous=state['operations'].get(identifier)
            if previous and (previous['kind']!=event['kind'] or previous['payload']!=event['payload']):raise WorkflowError('OPERATION_CONFLICT','Native operation ID belongs to another request.')
            from .context_preparation import assert_preparation_current
            guard=(lambda current:assert_preparation_current(Path(root),prepared,current,phase='dispatch')) if prepared is not None else None
            try:receipt=transact(Path(root),state['version'],identifier,event,**({'precommit':guard} if prepared is not None else {}))
            except WorkflowError as exc:
                if exc.code!='STALE_STATE' or attempt==7:raise
                continue
            return receipt['state']['data']['domain_receipts'][identifier]
    finally:HOST_CONTEXT.reset(token)


def nested_codex_sandbox(host):
    """Task 27f G4-a (ruling AX4): this helper runs inside a Codex sandbox on macOS, where Seatbelt cannot be nested, so
    a Codex reviewer it launches cannot apply its own sandbox to read files."""
    return host == 'codex' and sys.platform == 'darwin' and bool(os.environ.get('CODEX_SANDBOX'))


ACCEPTANCE_OUTPUT_RULE = ('\nFor independent requirements acceptance, include a requirements array covering every '
                          'planned requirement exactly once with id, verdict MET/NOT MET/CANNOT VERIFY, '
                          'citations (repo_id/path/line), and rationale. Overall pass requires every requirement '
                          'MET with evidence. These exact verdicts and citations are sealed into this output; '
                          'the implementer cannot substitute a separate acceptance decision. ')


def _reviewer_task(prompt, specialist, acceptance_controlled):
    """The Task text with DevFlow's own suffixes: the specialist report rule, or the acceptance output rule and (task 27h:
    the acceptance output is sealed exactly as returned) the review stage's raw-JSON rule."""
    if specialist:
        from .adversarial_reviews import specialist_prompt
        prompt = specialist_prompt(prompt)
    if acceptance_controlled:
        from .adversarial_reviews import RAW_JSON_RULE
        prompt += ACCEPTANCE_OUTPUT_RULE + RAW_JSON_RULE
    return prompt


TURN_HEADERS = '\nScoped authoritative brief:\n' + '\nTask:\n'


def reviewer_prompt_budget(binding, run, data, task, context_max_bytes, stage='review'):
    """Task 27i-3 (item 4): the fixed reviewer text (brief and suffixes) and the turn headers must fit the effective
    review.reviewer_prompt_max_bytes; for a nested Codex reviewer, its inline review input plus the larger of the brief
    budget (which bounds the whole invocation context: actor, headers, scoped brief and Task) and the fixed text with its
    headers, which is exactly the 27f nested bound whenever the fixed text fits the brief budget. The fixed text is never truncated: a setting too small for it refuses
    by name with the size it needs. A non-nested reviewer's scoped brief is still bounded by its actual reserved size in
    invocation_context (NATIVE_CONTEXT_OVERFLOW), as before, so a large brief budget alone does not refuse."""
    from .limits import request_brief_budget, limit_error
    fixed = len(task.encode('utf-8'))
    inline = budget = 0
    if nested_codex_sandbox(binding.get('host')) and binding.get('package_hash'):
        from .stored_records import require_package
        package = require_package(run.get('review_packages', {}).get(binding['package_hash']))
        if isinstance(package, dict):
            inline = len(inline_block(inline_review_input(package)).encode('utf-8'))
            budget = request_brief_budget(context_max_bytes, data=data, run=run)
    actor = 'DevFlow actor ' + str(binding.get('actor_id')) + '; stage ' + str(stage) + '.'
    needed = inline + max(budget, fixed + len((actor + TURN_HEADERS).encode('utf-8')))
    cap = effective_value('review.reviewer_prompt_max_bytes', data=data, run=run)
    if needed > cap['value']:
        error = limit_error('REVIEWER_BRIEF_OVER_LIMIT', 'review.reviewer_prompt_max_bytes', needed, cap,
                            f'review.reviewer_prompt_max_bytes ({cap["value"]} bytes) is too small for DevFlow\'s fixed '
                            f'reviewer brief: it needs {needed} bytes (fixed brief and rules {fixed}, inline review input '
                            f'{inline}, nested brief budget {budget}, headers). The brief is never truncated; raise the setting.')
        error.details.update(needed=needed, fixed_bytes=fixed, inline_bytes=inline, brief_budget_bytes=budget)
        raise error


def inline_budget(data, run):
    """The inline review input's own budget: the effective review.reviewer_prompt_max_bytes (not the 64 KB brief or
    host prompt limits, which stay as they are)."""
    return effective_value('review.reviewer_prompt_max_bytes', data=data, run=run)['value']


def inline_review_input(package):
    """The exact canonical bytes of the published review input value, with their sha256 and artifact id."""
    from .adversarial_reviews import review_input_id
    text = json.dumps({'package': package}, sort_keys=True, ensure_ascii=False, separators=(',', ':'))
    data = text.encode('utf-8')
    return {'text': text, 'record': {'mode': 'inline', 'reason': 'nested-codex-sandbox', 'artifact_id': review_input_id(package),
                                     'sha256': hashlib.sha256(data).hexdigest(), 'bytes': len(data)}}


def inline_block(nested):
    """The exact text appended to the reviewer prompt for an inline review input."""
    record = nested['record']
    return ('\nReview input, delivered inline by DevFlow because this reviewer cannot read files in a nested '
            'macOS sandbox (artifact ' + record['artifact_id'] + ', sha256 ' + record['sha256'] + ', '
            + str(record['bytes']) + ' bytes). It is the complete review_input value; use it in place of reading the '
            'artifact file:\n' + nested['text'])


def _inline_refusal(measured, budget, host):
    return WorkflowError('NESTED_SANDBOX_UNAVAILABLE', f'A nested Codex reviewer cannot read files here (CODEX_SANDBOX on '
                         f'macOS), and the inline review input with its prompt is {measured} bytes, over '
                         f'review.reviewer_prompt_max_bytes ({budget}).',
                         {'host': host, 'platform': sys.platform, 'sandbox': os.environ.get('CODEX_SANDBOX'),
                          'limit': 'review.reviewer_prompt_max_bytes', 'measured': measured, 'effective': budget})


@reservation('native-dispatch')
def invoke(root,request,operation_id):
    root=Path(root);state=read_host(root,request=request,operation_id=operation_id);data=state['data'];binding=data.get('host_bindings',{}).get(request.get('binding_id'))
    if not binding:raise WorkflowError('BINDING_REQUIRED','Known native binding required.')
    identifier=request.get('invocation_id');stage=request.get('stage');prompt=request.get('prompt');access=request.get('access','read-only')
    # Task 27i-3 (AUT-8, CX4-F1): DevFlow owns a reviewer turn's Task section, so a reviewer request needs no prompt.
    from .reviewer_briefs import reviewer_route
    reviewer=reviewer_route(binding,stage)
    if not isinstance(identifier,str) or not identifier or not reviewer and (not isinstance(prompt,str) or not prompt.strip()):raise WorkflowError('NATIVE_INPUT_REQUIRED','Invocation ID, stage and bounded nonempty prompt are required.')
    if access not in {'read-only','workspace-write'} or access=='workspace-write' and (binding['role']!='implementer' or stage!='implementation'):raise WorkflowError('NATIVE_ACCESS_DENIED','Write access is explicit and restricted to implementation work.')
    request_hash=hashlib.sha256(json.dumps(request,sort_keys=True,separators=(',',':')).encode()).hexdigest()
    run=data['runs'][binding['run_id']];prior=run.get('native_invocations',{}).get(identifier)
    if prior is None:
        cached=run.get('model_receipts',{}).get(identifier,{})
        if cached.get('dispatch') is False and cached.get('request_hash'):
            if cached['request_hash']!=request_hash or cached.get('operation_id')!=operation_id:
                raise WorkflowError('OPERATION_CONFLICT','Unlaunched review identity belongs to another request.')
            return {**cached,'replayed':True}
    if prior:
        if prior.get('request_hash')!=request_hash or prior.get('operation_id')!=operation_id:raise WorkflowError('OPERATION_CONFLICT','Invocation ID belongs to another request.')
        if prior['status']=='running':raise WorkflowError('NATIVE_INVOCATION_ACTIVE','Invocation is already running; inspect native status and reconcile only after it stops.')
        inspect_agent_messages(root, run['model_receipts'][identifier])
        return {**run['model_receipts'][identifier],'replayed':True}
    # Checked after the replay lookups, so an exact retry of a recorded invocation survives a lowered limit.
    if not reviewer:native_prompt_check(len(prompt.encode()),settings=settings_for(data),run=data['runs'].get(binding['run_id']))
    # Task 27f G4 (ruling AX5): the brief budget is a pure input check, so it runs before any effect is reserved; a refusal
    # then leaves nothing to replay and the printed rerun works after `run set-limit`.
    from .limits import request_brief_budget
    request_brief_budget(request.get('context_max_bytes'), data=data, run=data['runs'].get(binding['run_id']))
    binding=validate_binding(data,request['binding_id'],request['revision'])
    brief=ignored=correction=None
    if reviewer:
        # Task 27i-3: the fixed brief for the binding's role and perspective is the whole host-independent Task text; a
        # host prompt (any route: dispatch, driver, model-run) is ignored, and only its sha256 is recorded.
        from .reviewer_briefs import binding_brief,host_prompt_disclosure
        brief=binding_brief(binding);ignored=host_prompt_disclosure(request);prompt=brief['text']
        if request.get('correction_of') is not None:
            # Task 27i-3 item 5: DevFlow's own correction note for the refused report the redispatch names.
            from .reviewer_briefs import correction_note
            correction=correction_note(root,run,binding,request['correction_of']);prompt+=correction['note']
    parity=check_release(binding['release'],release_descriptor(),1,binding=binding)
    if parity['status']!='allow':raise WorkflowError('RELEASE_MISMATCH',parity['message'],parity)
    if binding['host']=='codex':  # task 27h (HA3): DevFlow's launch environment, checked before any Codex process
        from .native_models import refuse_codex_home
        refuse_codex_home(data.get('host_bindings'),run,binding.get('project_dir'),protected_roots(root,data,run))
    if stage not in policy()['stages']:raise WorkflowError('PROFILE_UNAVAILABLE','Known native stage required.')
    if request.get('execution_path', 'isolated-native') != 'isolated-native':
        raise WorkflowError('NATIVE_PATH_INVALID', 'Use interactive delegation preparation for interactive paths.')
    task_facts = task_ignored = None
    if request.get('task') is not None:
        from .task_routing import normalize_task_facts
        task_facts = normalize_task_facts(request['task'], invocation_scope(binding, run, stage, {}))
        if reviewer:  # task 27i-3 (review I1): host free text in task facts never reaches a reviewer, nor is it stored
            from .reviewer_briefs import reviewer_task_facts
            task_facts, task_ignored = reviewer_task_facts(task_facts)
    if policy()['stages'][stage]=='deterministic':return {'status':'allow','reason_code':'DETERMINISTIC','dispatch':False}
    timeout=invoke_timeout(request,data=data,run=data['runs'][binding['run_id']],settings=settings_for(data))
    from .review_policy import review_version
    specialist=review_version(run)==1 and stage=='review'
    authorization_hash = request.get('review_authorization_hash')
    if authorization_hash:
        if type(request.get('context_max_bytes')) is not int or request['context_max_bytes'] <= 0:
            raise WorkflowError('REVIEW_AUTHORIZATION_BLOCKED', 'Authorized reviewer execution requires an explicit positive context_max_bytes.')
        from .review_authorizations import authorization_scope, current_authorization
        current_authorization(run, authorization_hash, authorization_scope(binding, stage))
    from .review_authorizations import controlled_acceptance
    acceptance_controlled = stage == 'acceptance' and controlled_acceptance(run)
    controlled_review = specialist or bool(authorization_hash) or acceptance_controlled
    if specialist:
        from .review_dispatch import specialist_scope,static_route_available
        selected_scope=specialist_scope(run,binding)
        if request.get('perspective')!=selected_scope['perspective'] or task_facts is not None:
            raise WorkflowError('REVIEW_MODEL_BLOCKED','Exact specialist perspective cannot be replaced by task classification.')
        if not authorization_hash and not static_route_available(policy(),{**preferences(data,binding,stage),'perspective':selected_scope['perspective'],'assessment':selected_scope['assessment']}):
            return {'status':'block','reason_code':'NO_VALIDATED_PERMITTED_MODEL'}
    if reviewer:  # a pure input check: before the lease and any reservation, so a refusal leaves nothing to replay
        reviewer_prompt_budget(binding,run,data,_reviewer_task(prompt,specialist,acceptance_controlled),request.get('context_max_bytes'),stage)
    backend=None;context=None;started=False;result=None;invoked=False;review_package=None;input_before=None
    lease=root/'native-invocations'/hashlib.sha256((binding['run_id']+':'+identifier).encode()).hexdigest();lease.parent.mkdir(parents=True,exist_ok=True)
    with _native_lease(lease) as lock,ExitStack() as preparation_pins:
        preparations=[]
        def retain(prepared):
            preparations.append(prepared);preparation_pins.callback(prepared.release)
        # Another launcher may have completed between the initial read and lease acquisition.
        from .context_preparation import read_context_state
        authoritative=read_context_state(root,binding_id=binding['binding_id']);data=authoritative['data'];run=data['runs'][binding['run_id']]
        prior=run.get('native_invocations',{}).get(identifier)
        if prior:
            if prior.get('request_hash')!=request_hash or prior.get('operation_id')!=operation_id:raise WorkflowError('OPERATION_CONFLICT','Invocation ID belongs to another request.')
            if prior['status']=='running':raise WorkflowError('NATIVE_INVOCATION_ACTIVE','Interrupted launcher requires explicit stopped-worker reconciliation.')
            inspect_agent_messages(root, run['model_receipts'][identifier])
            return {**run['model_receipts'][identifier],'replayed':True}
        binding=validate_binding(data,request['binding_id'],request['revision'])
        nested=None
        if nested_codex_sandbox(binding.get('host')) and binding.get('package_hash'):
            # Task 27f G4-a (ruling AX4): DevFlow delivers the review input inline, under its own budget, checked here on
            # the authoritative state and before any effect is reserved.
            from .stored_records import require_package
            package=require_package(run.get('review_packages',{}).get(binding['package_hash']))
            if isinstance(package,dict):
                nested=inline_review_input(package)
                # Review F3 (27f round 1): bound the whole final prompt before any effect: the inline block plus the
                # invocation context (actor line, scoped brief and task), which invocation_context keeps within the
                # brief budget. A prompt that passes here cannot fail the check after the reserve.
                from .limits import request_brief_budget
                measured=len(inline_block(nested).encode())+request_brief_budget(request.get('context_max_bytes'),data=data,run=run)
                budget=inline_budget(data,run)
                if measured>budget:raise _inline_refusal(measured,budget,binding['host'])
        enforcement_effect = None
        if enforcement_version(run) is not None:
            from .effect_dispatch import reserve_dispatch
            action_scope = {'item_id': run['active_attempt']['item_id']} if run.get('active_attempt') and stage == 'implementation' else ({'item_id': binding['item_id']} if binding.get('item_id') else {})
            if request.get('repair_scope') is not None:
                repair=request['repair_scope']
                if stage!='implementation' or binding['role']!='implementer' or not isinstance(repair,dict) or set(repair)-{'finding_ids','gate_ids'}:
                    raise WorkflowError('NATIVE_ACCESS_DENIED','Repair purpose must select actual findings/checks under the active implementation scope.')
                ids=repair.get('finding_ids',[]);gates=repair.get('gate_ids',[]);known={f['id']:f for f in run.get('unresolved_findings',[])}
                from .implementation_contracts import gate_failure_binding
                if (not isinstance(ids,list) or not isinstance(gates,list) or not (ids or gates) or any(not isinstance(t,str) for t in ids+gates)
                        or any(fid not in known or known[fid].get('item_id') not in {None,action_scope.get('item_id')} for fid in ids)
                        or any(gate_failure_binding(run,g,action_scope) is None for g in gates)):
                    raise WorkflowError('NATIVE_ACCESS_DENIED','Repair targets must be actual failed checks/findings mapped to this item scope.')
                action_scope.update(purpose='repair',finding_ids=ids,**({'gate_ids':gates} if gates else {}))
            exclusive_scope = 'implementation' if stage == 'implementation' else 'review:' + binding['role'] + ':' + str(binding.get('package_hash', ''))
            host_token = HOST_CONTEXT.set({'binding_id': binding['binding_id'], 'revision': binding['revision'], 'release': binding['release']})
            try:
                enforcement_effect = reserve_dispatch(root, binding['run_id'], identifier, exclusive_scope,
                    request.get('estimated_cost'), operation_id, action_scope, owner_binding=binding,expected_source_identity=request.get('expected_source_identity'))
            finally: HOST_CONTEXT.reset(host_token)
            authoritative = read_context_state(root, binding_id=binding['binding_id'])
            data = authoritative['data']; run = data['runs'][binding['run_id']]
        def abort_specialist(failure):
            return _commit(root,operation_id+':native-abort','native-abort',{
                'binding_id':binding['binding_id'],'revision':binding['revision'],'invocation_id':identifier,
                'stage':stage,'now_ms':int(time.time()*1000),'request_hash':request_hash,
                'review_request_hash':request.get('review_request_hash'),'operation_id':operation_id,'failure':failure},binding)
        def finish_request(worker_result):
            payload = {'binding_id': binding['binding_id'], 'revision': binding['revision'],
                'invocation_id': identifier, 'result': worker_result}
            if enforcement_effect is not None:
                payload['enforcement_transition_ms'] = int(time.time()*1000)
            return payload
        try:
            from .context_checkpoints import checkpoint_read
            from .limits import request_brief_budget
            context_limit = request_brief_budget(request.get('context_max_bytes'), data=data, run=data.get('runs', {}).get(binding['run_id']))
            full_view = host_brief(data, binding, control_root=root, max_bytes=context_limit, stage_override=stage,authoritative_state=authoritative,preparation_consumer=retain)
            full_view = checkpoint_read(root, full_view, {'consumer_id': identifier, 'run_id': binding['run_id'],
                'binding_id': binding['binding_id'], 'session_id': binding['session_id'], 'revision': binding['revision'],
                'stage': stage, 'role': binding['role'], 'task_ids': [item['id'] for item in full_view['work_items']]},
                recovery_reason='new-native-worker')
            if task_facts is not None:
                from .routing_receipts import worker_task_prompt
                prompt = worker_task_prompt(prompt,task_facts,invocation_scope(binding,run,stage,{}))
            prompt=_reviewer_task(prompt,specialist,acceptance_controlled)
            from .review_policy import review_version
            if review_version(run)==1 and binding.get('package_hash'):
                from .stored_records import require_package
                review_package=require_package(run.get('review_packages',{}).get(binding['package_hash']))
            native_input = invocation_context(binding, stage, full_view, prompt, context_limit, data=data, run=run)
            backend=(CodexBackend if binding['host']=='codex' else ClaudeBackend)(binding['project_dir'])
            # Resolve and check the executable before any host process (Codex app-server or --version) starts.
            pin_backend(backend,run,binding['host'],protected_roots(root,data,run))
            context=discover(root,binding,request.get('refresh',False) or task_facts is not None,backend)
            if controlled_review:
                from .review_dispatch import resolve_workflow_review
                decision=resolve_workflow_review(data,binding,context,policy(),diagnostic=request.get('diagnostic') is True, authorization_hash=authorization_hash)
            else:decision=resolve(data,binding,stage,context,task_facts)
            retry = None
            if task_facts is not None and request.get('replacement_of') and not request.get('predecessor_invocation_id'):
                from .routing_escalation import resolve_routing_retry
                retry = resolve_routing_retry(policy(),run,task_facts,request['replacement_of'],
                    preferences(data,binding,stage),context,prices(data,preferences(data,binding,stage)))
                if retry is not None: decision = retry['decision']
            if not controlled_review and not decision.get('resolved'):decision=candidate_intent(data,binding,stage,context,task_facts)
            if decision['status'] not in {'allow','pending-access'} or not decision.get('resolved'):
                failure={**decision,'message':'Choose a permitted model or resolve the reported policy blocker before native work.'}
                return abort_specialist(failure) if controlled_review else failure
            if acceptance_controlled:
                decision['review_report_kind'] = 'observed-acceptance-output/v1'
            if task_facts is not None:
                from .host_route_controls import assess_route_controls, native_control_evidence
                from .routing_receipts import routing_lineage_id
                from .document_units import digest
                controls_evidence = native_control_evidence(binding['host'], context, decision['resolved'])
                controls = assess_route_controls(binding['host'], 'isolated-native', decision['resolved'], controls_evidence)
                if controls['status'] in {'conflict', 'unsupported'} or controls['status']=='unknown' and decision['mode']=='strict':
                    return {'status':'block','reason_code':'ROUTING_CONTROLS_'+controls['status'].upper(),'controls':controls}
                if request.get('predecessor_invocation_id'):
                    from .routing_escalation import plan_escalation
                    predecessor = run.get('native_invocations', {}).get(request['predecessor_invocation_id'], {})
                    lineage_id = routing_lineage_id(task_facts)
                    lineage = {**run.get('routing_lineages', {}).get(lineage_id, {}),
                        'lineage_id':lineage_id,'task_hash':digest(task_facts),'policy_hash':digest(policy()),
                        'configuration_hash':controls_evidence['configuration_hash'],'host':binding['host'],'stage':stage,
                        'current':predecessor.get('decision',{}).get('resolved'),
                        'predecessor_invocation_id':request['predecessor_invocation_id'],
                        'preferences':preferences(data,binding,stage),'capabilities':context['capabilities'],
                        'discovery':context['discovery'],'prices':prices(data,preferences(data,binding,stage))}
                    escalation=plan_escalation(policy(),lineage,request.get('escalation_evidence',{}),request.get('escalation_authorization',{}))
                    if escalation['status']!='eligible':return escalation
                    decision=escalation['candidate']
                    controls_evidence = native_control_evidence(binding['host'],context,decision['resolved'])
                    controls=assess_route_controls(binding['host'],'isolated-native',decision['resolved'],controls_evidence)
                    if controls['status'] in {'conflict','unsupported'} or controls['status']=='unknown' and decision['mode']=='strict':
                        return {'status':'block','reason_code':'ROUTING_ESCALATION_CONTROLS','controls':controls}
                fresh = {**backend.discover(), 'account_key':backend.identity()['account_key']}
                fresh_evidence = native_control_evidence(binding['host'],fresh,decision['resolved'])
                if (fresh_evidence['configuration_hash'] != controls_evidence['configuration_hash']
                        or any(fresh.get(key) != context.get(key) for key in ('account_key','capabilities','discovery'))):
                    invalidate(root,binding,context)
                    return {'status':'block','reason_code':'ROUTING_CONFIGURATION_CHANGED'}
                scope=invocation_scope(binding,run,stage,{})
                routing={**decision.get('routing',{}),'routing_schema_version':1,'task_facts':task_facts,
                    'task_hash':digest(task_facts),'policy_hash':digest(policy()),'lineage_id':routing_lineage_id(task_facts),
                    'scope_hash':digest(scope),'execution_path':'isolated-native','controls':controls,
                    'configuration_hash':controls_evidence['configuration_hash'],'classification_origin':task_facts['origin'],
                    'reasons':decision.get('routing',{}).get('reasons',['AUTHORIZED_ESCALATION'])}
                if request.get('predecessor_invocation_id'):
                    routing.update(escalation_index=escalation['escalation_index'],
                        predecessor_invocation_id=request['predecessor_invocation_id'],
                        escalation_authorization=request.get('escalation_authorization'),escalation_evidence=request.get('escalation_evidence'))
                if retry is not None:
                    routing.update(escalation_index=retry['escalation_index'],retry_of=request['replacement_of'])
                decision={**decision,'routing':routing}
            if task_facts is not None:
                from .interactive_routing import measure_delegation_payload
                from .host_models import delegated_configuration
                rendered=delegated_configuration({**decision,'status':'allow'},binding['host'],binding['actor_id'])
                measured=measure_delegation_payload({'configuration_text':native_input['configuration_text'],'launch':rendered},
                    native_input['prompt'],request.get('preloaded_units',[]))
                if request.get('preloaded_units'):
                    raise WorkflowError('CONTEXT_PRELOAD_REJECTED','Full task view already owns required skill content.')
                from .context_budget import reserved_context
                reserved_input=invocation_context(binding,stage,reserved_context(full_view),prompt,context_limit,data=data,run=run)
                admission=measure_delegation_payload({'configuration_text':native_input['configuration_text'],'launch':rendered},
                    reserved_input['prompt'],request.get('preloaded_units',[]))
                if admission['known_payload_bytes']>context_limit:
                    raise WorkflowError('CONTEXT_BUDGET_EXCEEDED','Known native payload exceeds budget; rescope task.',{'known_payload':measured})
                decision['routing']['known_payload']=measured
            prompt = native_input['prompt']
            if nested is not None:
                prompt += inline_block(nested)
                if len(prompt.encode())>inline_budget(data,run):  # unreachable while the bound above holds
                    raise _inline_refusal(len(prompt.encode()),inline_budget(data,run),binding['host'])
            start={'binding_id':binding['binding_id'],'revision':binding['revision'],'invocation_id':identifier,'stage':stage,'decision':decision,'request_hash':request_hash,'operation_id':operation_id,'policy_revision':len(run.get('model_overrides',[])),'expected_scope':invocation_scope(binding,run,stage,{}),'launcher_pid':os.getpid(),'account_key':context['account_key'],'replacement_of':request.get('replacement_of'),'replacement_authorization':request.get('replacement_authorization')}
            if controlled_review:start['diagnostic']=request.get('diagnostic') is True
            if reviewer:
                from .reviewer_briefs import receipt_fields
                start.update(receipt_fields(brief,ignored))
                if correction:start['review_correction']=correction['record']
                if task_ignored:start['host_task_ignored']=task_ignored
            if request.get('review_request_hash'):start['review_request_hash']=request['review_request_hash']
            if task_facts is not None and request.get('predecessor_invocation_id'):
                predecessor = request['predecessor_invocation_id']
                if request.get('replacement_of', predecessor) != predecessor:
                    return {'status':'block','reason_code':'ESCALATION_PREDECESSOR_MISMATCH'}
                start['replacement_of'] = predecessor
                auth = request['escalation_authorization']
                start['replacement_authorization'] = {'approved':auth['approved'],'actor_id':auth['actor_id']}
            if enforcement_effect is not None:
                start['enforcement_effect_id'] = identifier
                start['enforcement_transition_ms'] = int(time.time()*1000)
            _commit(root,operation_id+':native-start','native-start',start,binding,prepared=preparations[-1] if preparations else None);started=True
            if request.get('task_id'):
                scope=invocation_scope(binding,run,stage,{})
                task={'binding_id':binding['binding_id'],'revision':binding['revision'],'task_id':request['task_id'],'invocation_id':identifier,'scope':'item' if stage=='implementation' else 'review',**{k:scope[k] for k in ('item_id','token','package_hash') if k in scope}}
                if stage not in {'implementation','review','acceptance'}:raise WorkflowError('NATIVE_TASK_SCOPE','Only implementation/review/acceptance can map a native host task.')
                task.update({k:request[k] for k in ('replace','previous_mapping_hash') if k in request})
                _commit(root,operation_id+':native-map','task-bind',task,binding)
                from .host_locators import write_task_index
                now=read_host(root,binding_id=binding['binding_id'])['data'];tasks=[t['task_id'] for t in now.get('host_tasks',{}).values() if t['host']==binding['host'] and t['session_id']==binding['session_id']]
                write_task_index(Path(binding['project_dir']),binding['host'],binding['session_id'],root,tasks)
            if enforcement_effect is not None:
                from .enforcement_live import source_observation
                from .effect_claims import validate_active_dispatch
                current = read_host(root, binding_id=binding['binding_id'])['data']['runs'][binding['run_id']]
                from .action_policy import subject_decision, require_action
                require_action(subject_decision(current, enforcement_effect.get('decision_action', 'dispatch'), enforcement_effect['action_scope']))
                validate_active_dispatch(current, identifier, {**source_observation(current), 'now_ms': int(time.time()*1000)})
            if binding['host']=='codex':
                configuration=backend.configure(decision['resolved'],native_input['configuration_text'],access)
                observed=configuration['observed'];resolved=decision['resolved']
                if authorization_hash and configuration.get('observation_source') not in {'host-effective-configuration','host-invocation-metadata'}:
                    raise WorkflowError('REVIEW_AUTHORIZATION_BLOCKED', 'Trusted effective configuration is required before review execution.')
                if any(observed.get(k)!=resolved.get(k) for k in ('model','effort','provider')):
                    result={**configuration,'status':'interrupted','error_kind':'unavailable','reason_code':'MODEL_SUBSTITUTED'}
            from .action_policy import subject_decision, require_action
            latest = read_host(root, binding_id=binding['binding_id'])['data']['runs'][binding['run_id']]
            require_action(subject_decision(latest, 'dispatch' if access == 'workspace-write' else 'review-report',
                {'item_id': latest['active_attempt']['item_id']} if latest.get('active_attempt') else {}))
            if enforcement_effect is not None:
                validate_active_dispatch(latest, identifier, {**source_observation(latest), 'now_ms': int(time.time()*1000)})
            timeout_seconds = timeout
            if enforcement_effect is not None:
                remaining_ms = (latest['effect_policy']['max_elapsed_ms']
                    - (int(time.time()*1000) - latest['effects_started_ms']))
                if remaining_ms <= 0:
                    raise WorkflowError('EFFECT_BLOCKED', 'Elapsed dispatch budget exhausted before invocation.')
                timeout_seconds = min(timeout_seconds, remaining_ms / 1000)
            from .review_orchestration import remaining_seconds
            loop_remaining=remaining_seconds(latest,int(time.time()*1000))
            if loop_remaining is not None:timeout_seconds=min(timeout_seconds,loop_remaining)
            if controlled_review:
                current_scope=invocation_scope(binding,latest,stage,{})
                if current_scope!=start['expected_scope']:
                    raise WorkflowError('REVIEW_MODEL_BLOCKED','Specialist source, risk, questions or contracts changed before invocation.')
                live_data={**data,'runs':{**data['runs'],binding['run_id']:latest}}
                current_decision=resolve_workflow_review(live_data,binding,context,policy(),diagnostic=request.get('diagnostic') is True, authorization_hash=authorization_hash)
                if current_decision.get('status') not in {'allow','pending-access'} or current_decision.get('resolved')!=decision.get('resolved'):
                    raise WorkflowError('REVIEW_MODEL_BLOCKED','Specialist eligibility or prerequisites changed before invocation.')
            if result is None:
                if review_package:
                    from .adversarial_reviews import verify_review_input
                    input_before=verify_review_input(root,review_package)
                backend_id=getattr(backend,'executable_identity',lambda:None)()
                backend_id=backend_id if isinstance(backend_id,dict) else None
                if backend_id:require_stable_backend(latest,binding['host'],backend_id)
                invoked=True
                extra={}
                if review_package and binding['host']=='claude':
                    # Exactly what the reviewer must read: the review input artifact and cited repositories.
                    cited={row.get('repo_id') for row in review_package.get('review_inputs',[]) if isinstance(row,dict)}
                    roots=[str(Path(root).resolve()/'context-artifacts')]+sorted({repo['location'] for repo_id,repo in review_package.get('repositories',{}).items() if repo_id in cited and isinstance(repo,dict) and repo.get('location')})
                    extra['read_roots']=roots
                result=backend.invoke(decision['resolved'],prompt,binding['actor_id'],access,timeout_seconds,**extra)
                if backend_id:result['backend']={**backend_id,'host':binding['host']}
                if review_package:
                    input_after=verify_review_input(root,review_package)
                    result['review_input_validation']={'before':input_before,'after':input_after}
                if nested is not None:result['review_input_delivery']=dict(nested['record'])
            else:result['dispatch']=False
            # Backend completion is independent of the worker's semantic report.
            result['transport_completed'] = result.get('status') == 'completed' and bool(result.get('invocation_ref'))
            if result.get('report_selection', {}).get('reason_code') == 'UNENCODABLE_FINAL_ANSWER':
                result.update(status='interrupted', error_kind='unavailable',
                              reason_code='UNENCODABLE_FINAL_ANSWER')
            if task_facts is not None and result.get('status') == 'completed':
                from .routing_receipts import project_worker_result
                result=project_worker_result(result,invocation_scope(binding,run,stage,{}))
            from .context_metrics import record_context_view, explicit_runtime_usage
            record_context_view(root, full_view, operation_id=operation_id + ':native-context', operation='native.input',
                invocation_id=identifier, consumer_id=binding['session_id'],
                configuration_bytes=len(native_input['configuration_text'].encode('utf-8')), turn_bytes=len(prompt.encode('utf-8')),
                runtime_usage=explicit_runtime_usage(result.get('usage')))
            if controlled_review and result.get('status') == 'completed':
                from .adversarial_reviews import seal_actual_report
                if acceptance_controlled:
                    from .review_authorizations import seal_acceptance_output
                    result['review_report_hash'] = seal_acceptance_output(result.get('output', ''), run=run)
                else:
                    result['review_report_hash']=seal_actual_report(result.get('output',''),run=run)
            _retain_agent_messages(root,binding,identifier,start['expected_scope'],backend,result)
            result['output_ref']=_blob(root,result.pop('output',''))
        except NativeError as exc:
            if context:invalidate(root,binding,context)
            if not started:
                failure={'status':'block','reason_code':exc.code,'error_kind':exc.error_kind,'message':str(exc),**(exc.details or {})}
                if controlled_review and failure.get('phase')=='protocol':
                    try:failure['protocol_refusals']=protocol_refusals(run,invocation_scope(binding,run,stage,{}))
                    except WorkflowError:pass
                return abort_specialist(failure) if controlled_review else failure
            result={'status':'interrupted','error_kind':exc.error_kind,'reason_code':exc.code}
            _retain_agent_messages(root,binding,identifier,start['expected_scope'],backend,result)
        except WorkflowError as exc:
            if started:
                actual=result if isinstance(result,dict) else {}
                failed={**actual,'status':'interrupted','error_kind':'unavailable','reason_code':exc.code}
                if actual.get('status')=='completed' and actual.get('invocation_ref'):
                    failed['transport_completed']=True
                    failed['output_ref']=_blob(root,failed.pop('output',''))
                if not invoked:failed['dispatch']=False
                _retain_agent_messages(root,binding,identifier,start['expected_scope'],backend,failed)
                _commit(root,operation_id+':native-finish','native-finish',finish_request(failed),binding)
            raise
        except BaseException:
            if started:
                failed={'status':'interrupted','error_kind':'unavailable','reason_code':'NATIVE_EXECUTION_INTERRUPTED'}
                _retain_agent_messages(root,binding,identifier,start['expected_scope'],backend,failed)
                if backend:backend.close();backend=None
                _commit(root,operation_id+':native-finish','native-finish',finish_request(failed),binding)
            raise
        finally:
            if backend:backend.close()
            if controlled_review and not started and enforcement_effect is not None:
                current=read_host(root,binding_id=binding['binding_id'])['data']['runs'][binding['run_id']]
                if current.get('effects',{}).get(identifier,{}).get('status')=='claimed' and identifier not in current.get('native_invocations',{}):
                    _commit(root,operation_id+':native-abort','native-abort',{
                        'binding_id':binding['binding_id'],'revision':binding['revision'],'invocation_id':identifier,
                        'stage':stage,'now_ms':int(time.time()*1000),'request_hash':request_hash,
                        'review_request_hash':request.get('review_request_hash'),'operation_id':operation_id},binding)
        receipt=_commit(root,operation_id+':native-finish','native-finish',finish_request(result),binding)
        if receipt['status']=='allow' and context:remember_selected(root,binding,context,receipt['resolved'])
        elif context:invalidate(root,binding,context)
        return receipt


def handoff_preflight(root,data,target,*,probe_operation_id=None,estimated_cost=None,budget_owner=None):
    """Native destination access validation occurs before ownership changes."""
    target={**target,'revision':1}
    request=preferences(data,target,'implementation')
    revision=len(data['runs'][target['run_id']].get('model_overrides',[]))
    if not request.get('pin') and request.get('mode','advisory')=='advisory' and not any(policy().get('hosts',{}).get(target['host'],{}).values()):
        return {**resolve(data,target,'implementation'),'policy_revision':revision}
    context=discover(root,target,data=data)
    decision=resolve(data,target,'implementation',context)
    if request.get('mode','advisory')=='strict' and not context['capabilities'].get('observe'):
        return {**decision,'status':'block','reason_code':'EFFECTIVE_CONFIGURATION_UNOBSERVABLE','policy_revision':revision}
    selected=(probe(root,target,'implementation',estimated_cost=estimated_cost,operation_id=probe_operation_id,
        budget_owner=budget_owner,data_override=data) if enforcement_version(data['runs'][target['run_id']]) is not None else probe(root,target,'implementation'))
    if selected['status']!='allow':return {**selected,'policy_revision':revision}
    decision=resolve(data,target,'implementation',cached_context(root,target))
    return {**decision,'observed':selected.get('observed'),'observation_source':selected.get('observation_source'),'invocation_ref':selected.get('invocation_ref'),'policy_revision':revision}


@reservation('native-dispatch')
def reconcile(root,request,operation_id):
    """Never kill or restart a worker; explicit stop attestation closes an orphan."""
    root=Path(root);state=read_host(root,request=request,operation_id=operation_id);data=state['data']
    scoped=data['runs'].get(data.get('host_bindings',{}).get(request.get('binding_id'),{}).get('run_id'),{})
    if enforcement_version(scoped) is not None:
        from .enforcement_recovery import reconcile_native
        return reconcile_native(root,request,operation_id)
    finish={'binding_id':request.get('binding_id'),'revision':request.get('revision'),'invocation_id':request.get('invocation_id'),'client_request_hash':hashlib.sha256(json.dumps(request,sort_keys=True,separators=(',',':')).encode()).hexdigest(),'result':{'status':'interrupted','error_kind':'unavailable','reason_code':'NATIVE_ORPHAN_RECONCILED','worker_stop_confirmation':request.get('worker_stop_confirmation')}}
    previous=state['operations'].get(operation_id)
    if previous:
        if previous['kind']!='domain.host.native-finish' or previous['payload']!={'request':finish}:raise WorkflowError('OPERATION_CONFLICT','Reconciliation operation belongs to another request.')
        return {**data['domain_receipts'][operation_id],'replayed':True}
    binding=validate_binding(data,request.get('binding_id'),request.get('revision'))
    identifier=request.get('invocation_id');record=data['runs'][binding['run_id']].get('native_invocations',{}).get(identifier,{})
    if record.get('status')!='running' or record.get('scope',{}).get('binding_id')!=binding['binding_id']:
        raise WorkflowError('NATIVE_INVOCATION_REQUIRED','This binding needs a running invocation.')
    confirmation=request.get('worker_stop_confirmation') or {}
    if not isinstance(confirmation,dict) or confirmation.get('approved') is not True or not isinstance(confirmation.get('actor_id'),str) or not confirmation['actor_id']:
        raise WorkflowError('NATIVE_STOP_CONFIRMATION_REQUIRED','After inspecting and stopping the native process and its children, record the human actor confirming they stopped.')
    lease=root/'native-invocations'/hashlib.sha256((binding['run_id']+':'+identifier).encode()).hexdigest();lease.parent.mkdir(parents=True,exist_ok=True)
    with _native_lease(lease) as lock:
        pid=record.get('launcher_pid')
        if isinstance(pid,int) and pid>0:
            if process_alive(pid) is not False:
                raise WorkflowError('NATIVE_INVOCATION_ACTIVE','Recorded launcher is alive or its liveness cannot be disproved; PID reuse also fails closed.')
        return _commit(root,operation_id,'native-finish',finish,binding)



def _shape(identity):
    """The files an identity launches, without their hashes: a re-pin may change hashes, never what is launched."""
    return {'launch':[item.get('path') for item in identity.get('launch') or ()],
            'shim':[(identity.get('shim') or {}).get('kind'),((identity.get('shim') or {}).get('target') or {}).get('path')]}


def assess_repin(root,data,binding,probe=True):
    """Decide whether the host's executable is an in-place update of the run's pin. Starts no process but the probe.

    Returns {'status': 'unpinned' | 'unchanged' | 'refused' | 'repin' | 'candidate', ...} ('candidate' only with probe=False). Resolution (project, control root and
    registered-repository refusal, wrapper refusal, interpreter rules) and hashing run first and raise their
    NativeError unchanged; the version probe runs only for the same path with a different sha256.
    """
    from .backend_pin import pinned_backend,refusal_details,pair
    host=binding['host'];run=data['runs'][binding['run_id']]
    pinned=pinned_backend(run,host)
    if pinned is None:return {'status':'unpinned'}
    backend=(CodexBackend if host=='codex' else ClaudeBackend)(binding['project_dir'])
    try:
        backend.protected_roots=tuple(protected_roots(root,data,run))
        launch=backend.launch();identity=dict(launch['identity'])
        keys=['path','sha256']+[k for k in ('launch','shim') if k in pinned]
        if all(pinned.get(k)==identity.get(k) for k in keys):return {'status':'unchanged','identity':identity}
        def refuse(found):
            # The step has adjudicated: whatever it refuses is never offered the re-pin again (no recovery loop).
            return {'status':'refused','details':{**refusal_details(host,pinned,found),'repinnable':False}}
        if identity.get('path')!=pinned.get('path') or identity.get('sha256')==pinned.get('sha256'):return refuse(identity)
        if any(k in pinned and _shape(pinned).get(k)!=_shape(identity).get(k) for k in ('launch','shim')):return refuse(identity)
        if not probe:return {'status':'candidate','identity':identity}   # same path, new sha256: only the probe can tell more
        version=backend.host_version()  # the pinned backend's own bounded probe, on the argv it resolved
        identity['version']=version
        if not isinstance(version,str) or not isinstance(pinned.get('version'),str) or version==pinned['version']:return refuse(identity)
        event={'binding_id':binding['binding_id'],'revision':binding['revision'],'host':host,'path':identity['path'],
               'previous':{'version':pinned['version'],'sha256':pinned['sha256']},
               'current':{'version':version,'sha256':identity['sha256']},'identity':identity,
               'previous_identity':pair(pinned)}
        return {'status':'repin','event':event}
    finally:backend.close()


def repin_refusal(details):
    """WORKER_BACKEND_CHANGED for a change the re-pin step adjudicated as not re-pinnable (never offers a re-pin)."""
    return WorkflowError('WORKER_BACKEND_CHANGED','Native host executable changed within this run and is not an update of the pinned '
        +('one (same version, different sha256, or an unreadable version); ' if details.get('same_path') else 'one (a different path); ')
        +'start a new run to use it.',details)


def repin_backend(root,data,binding):
    """The `backend-repin` event for an updated host executable, or None when there is nothing to re-pin.

    Only the same resolved path with a different sha256 and a different version, passing every backend identity
    check, yields an event. Any other difference returns None, and `pin_backend` refuses later exactly as before.
    Resolution failures are the existing backend refusals and are left to the next invocation to report.
    """
    try:assessed=assess_repin(root,data,binding)
    except (NativeError,OSError):return None
    return assessed.get('event')


def commit_repin(root,event,binding):
    """Record one re-pin event under the next free `backend-repin:<n>` receipt id.

    The operation ID names the pin it replaces, so a repeated re-pin replays; the receipt id reported is the one
    the reducer committed.
    """
    from .backend_pin import next_receipt_id
    state=read_host(root,binding_id=binding['binding_id'])
    receipt_id=next_receipt_id(state['data']['runs'][binding['run_id']])
    event={**event,'receipt_id':receipt_id}
    identifier='backend-repin:%s:%s:%s'%(binding['binding_id'],receipt_id.rpartition(':')[2],event['current']['sha256'][:16])
    receipt=_commit(root,identifier,'backend-repin',event,binding)
    return {'status':'repinned','operation_id':identifier,'receipt_id':receipt['receipt_id'],'event':event,'receipt':receipt}


# Refusals of the re-pin itself that leave the run as it was: another process re-pinned first, or a worker is active.
EXPECTED_REPIN_REFUSALS={'BACKEND_PIN_SUPERSEDED','NATIVE_INVOCATION_ACTIVE','ATTEMPT_ACTIVE'}


def repin_run_backends(root,run_id,run=None):
    """Before an attempt: re-pin each host of the run's active bindings whose executable was updated in place.

    Best effort and never a refusal of its own: a host that cannot be resolved, or that changed in any other way,
    is left for the next invocation to refuse. Returns the committed re-pins.
    """
    if isinstance(run,dict) and not any(isinstance(row,dict) and isinstance(row.get('backend'),dict) for row in run.get('model_receipts',{}).values()):
        return []   # nothing is pinned yet, so there is nothing to re-pin (and no extra state read)
    from .storage_access import read_current
    from .storage_scopes import EntityQuery
    data=read_current(root,run_ids=(run_id,),queries=(EntityQuery('host_bindings',(('run_id',run_id),)),))['data']
    run=data.get('runs',{}).get(run_id)
    if not isinstance(run,dict):return []
    bindings=sorted((b for b in data.get('host_bindings',{}).values() if isinstance(b,dict) and b.get('run_id')==run_id and b.get('status')=='active'),
                    key=lambda b:(b.get('role')!='implementer',b.get('binding_id','')))
    done=[];seen=set()
    for binding in bindings:
        if binding['host'] in seen:continue
        seen.add(binding['host'])
        try:
            assessed=assess_repin(root,data,binding)
            if assessed['status']=='refused':raise repin_refusal(assessed['details'])   # never issue an attempt over it
            if assessed['status']=='repin':done.append(commit_repin(root,assessed['event'],binding))
        except WorkflowError as exc:
            if exc.code=='WORKER_BACKEND_CHANGED':raise
            if isinstance(exc,NativeError) or exc.code in EXPECTED_REPIN_REFUSALS:continue   # the next invocation reports it
            raise
        except OSError:continue
    return done


@reservation('native-dispatch')
def backend_repin(root,binding_id,revision):
    """`host backend-repin`: re-pin the binding's host between attempts, or say exactly why it is not re-pinnable.

    The Phase 1 refusals are unchanged: a host outside the identity checks raises its NativeError, and anything but
    a same-path version and sha256 update raises WORKER_BACKEND_CHANGED (without a re-pin recovery for a same-version
    swap). Only a real update is journaled.
    """
    root=Path(root);state=read_host(root,binding_id=binding_id);data=state['data']
    binding=validate_binding(data,binding_id,revision)
    parity=check_release(binding['release'],release_descriptor(),1,binding=binding)
    if parity['status']!='allow':raise WorkflowError('RELEASE_MISMATCH',parity['message'],parity)
    run=data['runs'][binding['run_id']]
    attempt=run.get('active_attempt')
    active=isinstance(attempt,dict) and bool(attempt.get('token'))
    assessed=assess_repin(root,data,binding,probe=not active)   # inside an attempt: path and hash only, no probe
    status=assessed['status']
    if status in {'unpinned','unchanged'}:
        return {'status':status,'host':binding['host'],'binding_id':binding['binding_id'],
                **({'path':assessed['identity']['path'],'sha256':assessed['identity']['sha256']} if status=='unchanged' else {})}
    if status=='refused':raise repin_refusal(assessed['details'])
    if active:   # a possible update: it is re-pinned between attempts, which `run retry` does
        from .recovery import _worker_backend
        details={'repinnable':True,'path':assessed['identity']['path'],'attempt':{'attempt_id':attempt['token'],'item_id':attempt.get('item_id'),'run_id':run.get('id')}}
        raise WorkflowError('ATTEMPT_ACTIVE','A host is re-pinned between attempts, not inside one; abandon the active attempt, then retry.',
            {**details,'recovery':_worker_backend(details,{'root':str(root),'run_id':run.get('id'),'binding_id':binding['binding_id'],'revision':binding['revision']})})
    return commit_repin(root,assessed['event'],binding)
