#!/usr/bin/env python3
"""Claude protocol translation only; shared helper owns eligibility."""
import json
import re
from pathlib import Path
import subprocess
import sys

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT/'skills/workflow/scripts'))
from workflow_lib.utf8_io import write_utf8, warn_utf8
from workflow_lib.hook_envelopes import HookReferenceError
from workflow_lib.limits import LIMITS, effective_limit, limit_error, project_settings_at
from workflow_lib.store import WorkflowError

# The settings read runs git through the process runner bound at import, apart from the one helper call below.
GIT_RUN=subprocess.run
IO_LIMIT=LIMITS['claude_adapter.io_max_bytes']
HELPER_TIMEOUT=LIMITS['claude_adapter.helper_timeout_seconds']
WIRE_LIMIT=LIMITS['hook.wire_max_bytes']
LIMIT_FIELDS=('required_bytes','max_bytes','component_bytes','limit','measured','effective','source','setting')
# Internal DevFlow failures only; authority, protection, budget and reference refusals always block.
ADVISORY_PROMPT_REASONS=frozenset({'HOOK_OUTPUT_INVALID','HOOK_DEADLINE_EXCEEDED','HOOK_INTERNAL_ERROR'})


def main():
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
        effective={'io':effective_limit(IO_LIMIT.name),'timeout':effective_limit(HELPER_TIMEOUT.name),'wire':effective_limit(WIRE_LIMIT.name)}
        try:
            settings=project_settings_at(Path(payload['cwd']),runner=GIT_RUN)
            effective={key:effective_limit(name,settings=settings) for key,name in (('io',IO_LIMIT.name),('timeout',HELPER_TIMEOUT.name),('wire',WIRE_LIMIT.name))}
        except (WorkflowError,OSError):pass # Unreadable settings leave the defaults; the adapter never blocks for them.
        if len(raw)>effective['io']['value']:
            raise limit_error('HOOK_INPUT_OVER_LIMIT',IO_LIMIT.name,len(raw),effective['io'],'hook input exceeds its adapter limit')
        argv=[sys.executable,'-B',str(ROOT/'skills/workflow/scripts/run.py'),'host','hook-evaluate',
              '--project-dir',payload['cwd'],'--session-id',payload['session_id'],'--event',event]
        if event == 'TaskCompleted':argv+=['--task-id',payload['task_id']]
        result=subprocess.run(argv,capture_output=True,timeout=effective['timeout']['value'])
        if len(result.stdout)>effective['io']['value'] or len(result.stderr)>effective['io']['value']:
            raise limit_error('HOOK_OUTPUT_OVER_LIMIT',IO_LIMIT.name,max(len(result.stdout),len(result.stderr)),effective['io'],'helper output exceeds budget; inspect host status')
        decision=json.loads(result.stdout)
        if result.returncode or decision.get('status') == 'block':
            reason=decision.get('reason_code') or decision.get('error') or 'HOST_CHECK_FAILED'
            detail=''
            if reason=='CONTEXT_BUDGET_EXCEEDED':
                detail=' '+json.dumps({k:decision[k] for k in LIMIT_FIELDS if k in decision},sort_keys=True,separators=(',',':'))
            write_utf8('DevFlow: '+reason+'. '+decision.get('message','Inspect host status and rework the mapped task.')+detail+'\n',stream=sys.stderr)
            if event=='UserPromptSubmit' and reason in ADVISORY_PROMPT_REASONS:return 0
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
        write_utf8('DevFlow hook diagnostic: '+exc.code+': '+str(exc)[:500]+' '+json.dumps(fields,sort_keys=True,separators=(',',':'))+'. Inspect attachment before completing mapped work.\n',stream=sys.stderr)
        if exc.code=='HOOK_OUTPUT_OVERFLOW':return 1 # unchanged: an overflow never blocked before limits named it
        return 2 if event in {'TaskCompleted', 'UserPromptSubmit'} else 0
    except (OSError,ValueError,TypeError) as exc:
        write_utf8('DevFlow hook diagnostic: '+str(exc)[:1000]+'. Inspect attachment before completing mapped work.\n',stream=sys.stderr)
        return 2 if event in {'TaskCompleted', 'UserPromptSubmit'} else 0


if __name__ == '__main__':raise SystemExit(main())
