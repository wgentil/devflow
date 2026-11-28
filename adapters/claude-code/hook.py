#!/usr/bin/env python3
"""Claude protocol translation only; shared helper owns eligibility."""
import json
import re
from pathlib import Path
import subprocess
import sys
import time

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT/'skills/workflow/scripts'))
from workflow_lib.utf8_io import write_utf8, warn_utf8
from workflow_lib.hook_envelopes import HookReferenceError
from workflow_lib.limits import LIMITS, effective_limit, hook_settings, limit_error, project_settings_at, repository_top
from workflow_lib.store import WorkflowError
from workflow_lib.recovery import hook_attach, render

# The settings read runs git through the process runner bound at import, apart from the one helper call below.
GIT_RUN=subprocess.run
IO_LIMIT=LIMITS['claude_adapter.io_max_bytes']
HELPER_TIMEOUT=LIMITS['claude_adapter.helper_timeout_seconds']
WIRE_LIMIT=LIMITS['hook.wire_max_bytes']
LIMIT_FIELDS=('required_bytes','max_bytes','component_bytes','limit','measured','effective','source','setting')
def _hooks_timeout():
    try:
        hooks=json.loads((Path(__file__).with_name('hooks.json')).read_text(encoding='utf-8'))['hooks']
        return min(h['timeout'] for groups in hooks.values() for group in groups for h in group['hooks'])
    except (OSError,ValueError,KeyError,TypeError):return 10
HOOK_TIMEOUT=_hooks_timeout()
DEADLINE_MARGIN=1 # the helper must finish this many seconds before the host's own hook timeout
GIT_CALL_TIMEOUT=2
SETTINGS_BUDGET=3 # all settings reads together; a slower git leaves the defaults and an advisory


def helper_timeout(effective,started):
    """Seconds the helper may run. With no time left before the deadline the helper is not started: the caller takes
    its timeout branch (advisory on a prompt, blocking on a completion) rather than overrun the host's own timeout."""
    remaining=HOOK_TIMEOUT-DEADLINE_MARGIN-(time.monotonic()-started)
    if remaining<=0:raise subprocess.TimeoutExpired('host hook-evaluate',0)
    return min(effective,remaining)


def limits_context(payload,started):
    """Effective adapter limits and advisories. Settings come from the attached run's specification-pair
    repository (the source host_hook uses), else the working directory's repository. Never raises."""
    defaults={key:effective_limit(name) for key,name in (('io',IO_LIMIT.name),('timeout',HELPER_TIMEOUT.name),('wire',WIRE_LIMIT.name))}
    names=(('io',IO_LIMIT.name),('timeout',HELPER_TIMEOUT.name),('wire',WIRE_LIMIT.name))
    end=started+SETTINGS_BUDGET
    def runner(argv,**kwargs):
        remaining=end-time.monotonic()
        if remaining<=0:raise subprocess.TimeoutExpired(argv,SETTINGS_BUDGET)
        return GIT_RUN(argv,timeout=min(GIT_CALL_TIMEOUT,remaining),**kwargs)
    settings,run,advisory={},None,None
    try:
        top=repository_top(Path(payload['cwd']),runner=runner)
        data=None
        if not isinstance(top,str) and time.monotonic()<end: # a spent settings budget skips the unbounded attached-state read
            try:
                from workflow_lib.host_locators import read_locator
                from workflow_lib.host_projection import read_host
                from workflow_lib.hosts import binding_for_session
                locator=read_locator(top,'claude',payload['session_id'])
                if locator and time.monotonic()<end:
                    data=read_host(Path(locator['control_root']),host='claude',session_id=payload['session_id'],hint_binding_id=locator['binding_id'])['data']
                    binding=binding_for_session(data,'claude',payload['session_id'])
                    run=data.get('runs',{}).get(binding['run_id']) if binding else None
            except Exception:data=None;run=None # no usable attachment: the working directory's repository applies
        if data is not None and data.get('spec_pair'):
            settings,advisory=hook_settings(data,runner=runner)
        elif not isinstance(top,str):
            try:settings=project_settings_at(top,runner=runner)
            except WorkflowError as exc:advisory=f'docs/devflow-settings.json is ignored: {exc.message} (field {exc.details.get("field","")}); defaults and run overrides apply.'
            except subprocess.SubprocessError as exc:advisory='docs/devflow-settings.json could not be read in time; defaults apply.'
    except Exception as exc:advisory=f'docs/devflow-settings.json could not be read ({exc.__class__.__name__}); defaults apply.'
    if settings.get('unavailable'):settings={}
    effective={key:effective_limit(name,settings=settings,run=run) for key,name in names}
    return effective,[advisory] if advisory else []


def recovery_parts(decision,payload,*,code=None):
    """(blocker IDs, next-step lines) of a decision or refusal. Pure data: no settings are read, nothing raises."""
    try:
        entries=decision.get('recovery') if isinstance(decision,dict) else None
        blockers=decision.get('blocker_ids') if isinstance(decision,dict) else None
        if not (isinstance(entries,list) and entries and all(isinstance(e,dict) for e in entries)):
            context={'project_dir':payload.get('cwd'),'session_id':payload.get('session_id'),'task_id':payload.get('task_id')}
            attached=hook_attach(code or decision.get('reason_code') or '',decision,context)
            entries,blockers=attached.get('recovery') or [],attached.get('blocker_ids')
        return (blockers if isinstance(blockers,list) else []),render(entries)
    except Exception:return [],''


def recovery_text(decision,payload,*,code=None):
    return recovery_parts(decision,payload,code=code)[1]


# Internal DevFlow failures: the prompt continues with the diagnostic on stderr only.
ADVISORY_PROMPT_REASONS=frozenset({'HOOK_OUTPUT_INVALID','HOOK_DEADLINE_EXCEEDED','HOOK_INTERNAL_ERROR'})
# Project state the reply to the agent can repair: the prompt continues and the agent receives the advisory with its
# recovery. Reference, scope and preparation refusals, and every TaskCompleted refusal, still block.
PROMPT_STATE_ADVISORIES=frozenset({'SPEC_NOT_APPROVED','SPEC_APPROVAL_STALE','PLAN_STALE','CONTEXT_BUDGET_EXCEEDED',
    'BINDING_DETACHED','LOCATOR_BINDING_MISMATCH','PROJECT_BINDING_MISMATCH'})


def state_advisory(reason,decision,steps):
    text=f"DevFlow advisory: {reason}. {decision.get('message') or 'Inspect host status.'}"
    return json.dumps({'hookSpecificOutput':{'hookEventName':'UserPromptSubmit',
        'additionalContext':text+(' Recovery: '+steps if steps else '')}},separators=(',',':'))+'\n'


def main():
    started=time.monotonic()
    event=None
    try:
        raw=sys.stdin.buffer.read(IO_LIMIT.hard_max+1)
        known_event = re.search(rb'"hook_event_name"\s*:\s*"(TaskCompleted|UserPromptSubmit)"', raw)
        if known_event:event=known_event[1].decode('ascii')
        if len(raw)>IO_LIMIT.hard_max:
            raise limit_error('HOOK_INPUT_OVER_LIMIT',IO_LIMIT.name,len(raw),{'value':IO_LIMIT.hard_max,'source':'hard-bound','setting':IO_LIMIT.setting},
                'hook input exceeds the hard bound of its adapter limit')
        payload=json.loads(raw)
        if not isinstance(payload,dict):raise ValueError('hook payload must be an object')
        event=payload.get('hook_event_name')
        if event == 'Stop':return 0
        if event not in {'SessionStart','UserPromptSubmit','TaskCompleted'}:raise ValueError('unsupported hook event')
        for field in ('cwd','session_id'):
            if not isinstance(payload.get(field),str) or not payload[field] or len(payload[field])>4096:raise ValueError('missing or oversized '+field)
        if event == 'TaskCompleted' and (not isinstance(payload.get('task_id'),str) or not payload['task_id'] or len(payload['task_id'])>1024):raise ValueError('task_id required')
        effective,advisories=limits_context(payload,started)
        if len(raw)>effective['io']['value']:
            raise limit_error('HOOK_INPUT_OVER_LIMIT',IO_LIMIT.name,len(raw),effective['io'],'hook input exceeds its adapter limit')
        for text in advisories:write_utf8('DevFlow advisory: '+text+'\n',stream=sys.stderr)
        argv=[sys.executable,'-B',str(ROOT/'skills/workflow/scripts/run.py'),'host','hook-evaluate',
              '--project-dir',payload['cwd'],'--session-id',payload['session_id'],'--event',event]
        if event == 'TaskCompleted':argv+=['--task-id',payload['task_id']]
        result=subprocess.run(argv,capture_output=True,timeout=helper_timeout(effective['timeout']['value'],started))
        try:
            if len(result.stdout)>effective['io']['value'] or len(result.stderr)>effective['io']['value']:
                raise limit_error('HOOK_OUTPUT_OVER_LIMIT',IO_LIMIT.name,max(len(result.stdout),len(result.stderr)),effective['io'],'helper output exceeds budget; inspect host status')
            decision=json.loads(result.stdout)
            if not isinstance(decision,dict):raise ValueError('helper output is not a decision object')
        except (WorkflowError,ValueError) as exc:
            if event!='UserPromptSubmit':raise
            # A helper that returned unusable output cannot say the prompt is unsafe: continue and say why.
            write_utf8('DevFlow advisory: helper output unusable on a prompt ('+(exc.code if isinstance(exc,WorkflowError) else 'HOOK_OUTPUT_INVALID')
                +'): '+str(exc)[:500]+'. Inspect attachment before starting workflow work.\n',stream=sys.stderr)
            return 0
        if decision.get('advisory') and not advisories:write_utf8('DevFlow advisory: '+str(decision['advisory'])[:1000]+'\n',stream=sys.stderr)
        if result.returncode or decision.get('status') == 'block':
            reason=decision.get('reason_code') or decision.get('error') or 'HOST_CHECK_FAILED'
            detail=''
            if reason=='CONTEXT_BUDGET_EXCEEDED':
                detail=' '+json.dumps({k:decision[k] for k in LIMIT_FIELDS if k in decision},sort_keys=True,separators=(',',':'))
            blockers,steps=recovery_parts(decision,payload)
            write_utf8('DevFlow: '+reason+'. '+decision.get('message','Inspect host status and rework the mapped task.')+detail+'\n'
                +('Blockers: '+', '.join(str(b) for b in blockers[:8])+(f' (+{len(blockers)-8} more)' if len(blockers)>8 else '')+'\n' if blockers else '')
                +(steps+'\n' if steps else ''),stream=sys.stderr)
            if event=='UserPromptSubmit' and reason in ADVISORY_PROMPT_REASONS:return 0
            if event=='UserPromptSubmit' and reason in PROMPT_STATE_ADVISORIES:
                write_utf8(state_advisory(reason,decision,steps));return 0
            return 2 if event in {'TaskCompleted', 'UserPromptSubmit'} else 0
        if decision.get('brief'):
            from workflow_lib.bootstrap import discover_project
            from workflow_lib.host_locators import read_locator
            from workflow_lib.hook_envelopes import load_control,project_control,HOST_OMITTED,HOST_MESSAGE
            from workflow_lib.document_units import canonical
            project=discover_project(Path(payload['cwd']))
            locator=read_locator(project,'claude',payload['session_id'])
            if not locator:raise HookReferenceError(('locator',))
            root=Path(locator['control_root'])
            from workflow_lib.host_projection import read_host
            from workflow_lib.hosts import validate_binding
            state=read_host(root,binding_id=locator['binding_id'])
            binding=state['data'].get('host_bindings',{}).get(locator['binding_id'])
            if not binding or binding.get('host')!='claude' or binding.get('session_id')!=payload['session_id'] or Path(binding.get('project_dir','')).resolve()!=project:
                raise HookReferenceError(('scope','binding_id'))
            validate_binding(state['data'],binding['binding_id'],binding['revision'])
            scope={k:binding[k] for k in ('binding_id','revision','run_id','role','session_id','project_dir')}
            full=load_control(root,decision['brief'],required_scope=scope)
            if isinstance(decision['brief'].get('artifact_ref'),dict):
                decision['brief']={**project_control(full,omitted=HOST_OMITTED),
                    'artifact_ref':decision['brief']['artifact_ref'],'reason_code':'FULL_CONTEXT_REFERENCE',
                    'context_complete':False,'message':HOST_MESSAGE}
            wire=json.dumps({'hookSpecificOutput':{'hookEventName':event,
                'additionalContext':'DevFlow resume: '+json.dumps(decision['brief'],separators=(',',':'))}},separators=(',',':'))+'\n'
            from workflow_lib.context_budget import reserved_wire_bytes
            reserved_size=len(wire.encode('utf-8'))+reserved_wire_bytes(decision['brief'],full['budget']['max_bytes'])-len(canonical(decision['brief']))
            if reserved_size>effective['wire']['value']:
                raise limit_error('HOOK_OUTPUT_OVERFLOW',WIRE_LIMIT.name,reserved_size,effective['wire'],'Claude hook wire exceeds its unchanged bound.')
            write_utf8(json.dumps({'hookSpecificOutput':{'hookEventName':event,'additionalContext':'DevFlow resume: '+json.dumps(decision['brief'],separators=(',',':'))}},separators=(',',':'))+'\n')
        elif decision.get('message'):write_utf8('DevFlow: '+decision['message']+'\n',stream=sys.stderr)
        return 0
    except HookReferenceError as exc:
        write_utf8('DevFlow: '+exc.code+': '+exc.details.get('field','')+'\n',stream=sys.stderr)
        return 2
    except subprocess.TimeoutExpired:
        if event == 'UserPromptSubmit':
            warn_utf8('DevFlow context refresh timed out; your prompt can continue. Check attachment and required context before starting workflow work.')
        else:
            warn_utf8('DevFlow hook diagnostic: helper timed out. Inspect attachment and retry before completing mapped work.')
        return 2 if event == 'TaskCompleted' else 0
    except WorkflowError as exc:
        if exc.code not in {'HOOK_INPUT_OVER_LIMIT','HOOK_OUTPUT_OVER_LIMIT','HOOK_OUTPUT_OVERFLOW'}:raise
        fields={k:exc.details[k] for k in LIMIT_FIELDS if k in exc.details}
        try:steps=recovery_text(fields,locals().get('payload') or {},code=exc.code)
        except Exception:steps=''
        write_utf8('DevFlow hook diagnostic: '+exc.code+': '+str(exc)[:500]+' '+json.dumps(fields,sort_keys=True,separators=(',',':'))+'. Inspect attachment before completing mapped work.\n'
            +(steps+'\n' if steps else ''),stream=sys.stderr)
        if exc.code=='HOOK_OUTPUT_OVERFLOW':return 1 # unchanged: an overflow never blocked before limits named it
        return 2 if event in {'TaskCompleted', 'UserPromptSubmit'} else 0
    except (OSError,ValueError,TypeError) as exc:
        write_utf8('DevFlow hook diagnostic: '+str(exc)[:1000]+'. Inspect attachment before completing mapped work.\n',stream=sys.stderr)
        return 2 if event in {'TaskCompleted', 'UserPromptSubmit'} else 0


if __name__ == '__main__':raise SystemExit(main())
