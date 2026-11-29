"""Configured local gates and stable cross-repository work ordering."""
from __future__ import annotations
from pathlib import Path
import hashlib,subprocess
import base64,time
from .context import literal_repo_path
from .subprocess_env import gate_env,resolve_command,launch_executable,runner_still_selected,selected_runner
from .limits import limit_at
from .store import WorkflowError
from .gate_reports import parse_gate_report

RESOLVE=object()  # verify_gate's default: look the command up itself (exactly once)

def check_gate_runner(argv:list[str],expected:dict|None,executable:str|None=None,*,gate_id:str|None=None)->dict|None:
 """Hash the already-resolved runner (never looked up again) and refuse GATE_RUNNER_CHANGED when it is not the configured one.

 `executable` is the file that will be launched (argv[0]'s realpath by default); its bytes are hashed while the identity's
 path stays argv[0], as harden configure recorded it. Returns that identity (path, sha256), or None when it cannot be
 read. A refusal names the gate in `gate_ids` when `gate_id` is given. A missing or empty expected runner (a configuration recorded before runner identities existed) is never compared.
 """
 try:identity=selected_runner(argv,executable or launch_executable(argv))
 except OSError:identity=None
 which=(expected or {}).get('which');sha=(expected or {}).get('sha256')
 if which and sha and (identity is None or identity['path']!=which or identity['sha256']!=sha):
  now=identity or {'path':argv[0],'sha256':None}
  raise WorkflowError('GATE_RUNNER_CHANGED','The gate runner is not the one recorded by harden configure: configured '+which+' sha256 '+sha+', current '+now['path']+' sha256 '+str(now['sha256'])+'. Re-run harden configure to record the current runner.',
   {'gate_ids':[gate_id] if gate_id else [],'configured':{'path':which,'sha256':sha},'current':now})
 return identity

def resolve_gate_runner(root:Path,command:list[str],env_allow:list[str]|None,expected:dict|None,env_values:dict|None=None,*,gate_id:str|None=None)->list[str]|None:
 """The gate's single lookup: the argv execution will use (None when unavailable), already checked against the configured runner.

 Pass the result to verify_gate(resolved=...) so the executed, hashed and recorded runner is this exact path.
 """
 if not command:return None
 argv=resolve_command(command,literal_repo_path(root),gate_env(env_allow,env_values))
 if argv is not None:check_gate_runner(argv,expected,gate_id=gate_id)
 return argv

def verify_gate(root:Path,run_id:str,gate_id:str,command:list[str],contract:dict|None=None,*,artifacts_root:Path|None=None,timeout_seconds:int|None=None,env_allow:list[str]|None=None,expected_runner:dict|None=None,resolved=RESOLVE,env_values:dict|None=None)->dict:
 root=literal_repo_path(root)
 if not command:return {'passed':False,'failure':'COMMAND_UNAVAILABLE'}
 env=gate_env(env_allow,env_values)
 # One lookup only: this argv is hashed, compared, executed as argv[0] and recorded; nothing resolves the name again.
 argv=resolve_command(command,root,env) if resolved is RESOLVE else resolved
 if argv is None:return {'passed':False,'failure':'COMMAND_UNAVAILABLE'}
 # argv[0]'s realpath, fixed now: it is hashed before launch and must still be what argv[0] leads to after the run.
 executable=launch_executable(argv)
 try:
  from .evidence import repository_fingerprint
  before=repository_fingerprint(root)
 except Exception: return {'passed':False,'failure':'REPOSITORY_NOT_REGISTERED','run_id':run_id,'gate_id':gate_id}
 from .tool_execution import before_command,started,ended
 before_command()
 configured_timeout=limit_at('gate.timeout_seconds',root)['value'] if timeout_seconds is None else timeout_seconds
 timeout=configured_timeout
 from .tool_execution import CURRENT_TOOL
 context=CURRENT_TOOL.get()
 if context:
  from .storage_access import read_current
  from .review_orchestration import remaining_seconds
  remaining=remaining_seconds(read_current(context['root'],run_id=context['run_id'])['data']['runs'][context['run_id']],int(time.time()*1000))
  if remaining is not None:timeout=min(timeout,remaining)
 timeout_fields={'timeout_seconds':configured_timeout,'effective_timeout_seconds':timeout}
 command_started=time.monotonic()
 def failed_command(exc, timed_out):
  def raw(value):return value.encode("utf-8") if isinstance(value,str) else (value or b"")
  stdout=raw(getattr(exc,"stdout",None));stderr=raw(getattr(exc,"stderr",None))
  details={"passed":False,"failure":"TIMEOUT" if timed_out else "COMMAND_UNAVAILABLE",
   "exception_type":type(exc).__name__,"message":str(exc),"run_id":run_id,"gate_id":gate_id,
   "argv":command,"timeout_seconds":configured_timeout,"effective_timeout_seconds":timeout,"command_elapsed_seconds":time.monotonic()-command_started,
   "output_hash":hashlib.sha256(stdout+stderr).hexdigest(),"exit_code":None,**runner_fields}
  if getattr(exc,"errno",None) is not None:details["errno"]=exc.errno
  if artifacts_root is not None:
   from .evidence import _blob
   details.update(stdout_ref=_blob(artifacts_root,stdout),stderr_ref=_blob(artifacts_root,stderr))
  else:
   details.update(stdout_base64=base64.b64encode(stdout).decode("ascii"),stderr_base64=base64.b64encode(stderr).decode("ascii"),stdout_bytes=len(stdout),stderr_bytes=len(stderr))
  return details
 # Hash and compare after the `before` fingerprint, just before launch: a swap before the fingerprint is refused here,
 # one after it is STALE_CONFIGURATION.
 identity=check_gate_runner(argv,expected_runner,executable,gate_id=gate_id)
 runner_fields={'runner':identity} if identity else {}
 try:
  started();result=subprocess.run(argv,cwd=root,capture_output=True,timeout=timeout,check=False,env=env,stdin=subprocess.DEVNULL);ended()
 except subprocess.TimeoutExpired as exc:return failed_command(exc,True)
 except OSError as exc:return failed_command(exc,False)
 digest=hashlib.sha256(result.stdout+result.stderr).hexdigest()
 try: after=repository_fingerprint(root)
 except Exception: after=None
 refs={}
 if artifacts_root is not None:
  from .evidence import _blob
  refs={'stdout_ref':_blob(artifacts_root,result.stdout),'stderr_ref':_blob(artifacts_root,result.stderr),'exit_code':result.returncode}
 # Launched as argv[0] (ruling R47); a symlink retargeted or a runner rewritten during the run fails the gate.
 if identity is not None and not runner_still_selected(argv,executable,identity):
  return {'passed':False,'failure':'GATE_RUNNER_CHANGED','run_id':run_id,'gate_id':gate_id,'output_hash':digest,**refs,**timeout_fields,**runner_fields}
 if after!=before:return {'passed':False,'failure':'STALE_CONFIGURATION','run_id':run_id,'gate_id':gate_id,'output_hash':digest,**refs,**timeout_fields,**runner_fields}
 selected=contract or {'kind':'exit-status'}
 try:
  stdout=result.stdout.decode('utf-8') if selected.get('kind')=='json-report' else ''
 except UnicodeError:
  return {'passed':False,'failure':'INVALID_REPORT_ENCODING','run_id':run_id,'gate_id':gate_id,'output_hash':digest,**refs,**timeout_fields,**runner_fields}
 report=parse_gate_report(selected,stdout,'',result.returncode)
 return {**report,'run_id':run_id,'gate_id':gate_id,'argv':command,'output_hash':digest,**refs,**timeout_fields,**runner_fields}

def repository_schedule(plan:dict,repositories:dict)->dict:
 items={x['id']:x for x in plan.get('work_items',[])}; order=[]; done=set(); visiting=set()
 def visit(k):
  if k in visiting: raise ValueError('dependency cycle')
  if k in done:return
  if k not in items: raise ValueError('unknown dependency')
  visiting.add(k)
  for dep in items[k].get('dependencies',[]):visit(dep)
  visiting.remove(k);done.add(k);order.append(k)
 for k in items:visit(k)
 missing=sorted({x.get('repo_id') for x in items.values()}-set(repositories))
 return {'order':order,'repositories':sorted(set(x.get('repo_id') for x in items.values())),'missing_repositories':missing,'valid':not missing}
