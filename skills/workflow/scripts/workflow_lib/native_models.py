"""Supported native host transports. No credentials, model catalog scraping or updater."""
from __future__ import annotations
from copy import deepcopy
import hashlib
import json
import ntpath
import os
import re
from pathlib import Path
import selectors
import shutil
import signal
import subprocess
import threading
import time
import uuid
from .limits import LIMITS
from .store import WorkflowError, _atomic_json
from .model_discovery import discovery_key, cached_discovery, store_discovery
from .host_models import delegated_configuration
from .host_route_controls import execution_path_capabilities, collect_claude_overrides, CLAUDE_OVERRIDES
from .releases import PACKAGE_ROOT
from .subprocess_env import absolute_path, find_executable, minimal_env, pick, WORKER_BASE_NAMES, WORKER_CLAUDE_NAMES, WORKER_CODEX_NAMES, WORKER_WINDOWS_NAMES
from .process_transport import JsonLineProcess, STDERR_RAW, STDERR_TAIL, bounded_capture, stop_tree, stderr_tail_text
from .native_executables import npm_shim_reading, resolve_native_argv

MAX_OUTPUT=2*1024*1024
INVOKE_TIMEOUT = LIMITS['review.invoke_timeout_seconds'].default


def _cli_version(argv, project, host='claude'):
    """The version the pinned argv a backend resolved reports, under that host's environment; no bare name."""
    if isinstance(argv, str) or not argv:
        raise TypeError('_cli_version needs the pinned host argv')
    if not os.path.isabs(argv[0]):
        raise ValueError('_cli_version needs an absolute, resolved argv[0]')
    argv = list(argv)
    try:
        result = run_bounded([*argv, '--version'], project, 5, env=host_environment(host))
    except NativeError:
        return None
    match = re.search(r'\d+(?:\.\d+)+', result.stdout) if result.returncode == 0 else None
    return match.group() if match else None

_BACKEND_CACHE={}


def _sha256(path):
    """Content hash of one launched file, memoised by path, mtime and size."""
    path=Path(path)
    try:stat=path.stat();key=(str(path),stat.st_mtime_ns,stat.st_size)
    except OSError as exc:raise NativeError('unavailable','Native host executable is unavailable.') from exc
    if key not in _BACKEND_CACHE:
        digest=hashlib.sha256()
        try:
            with path.open('rb') as handle:
                for chunk in iter(lambda:handle.read(1<<20),b''):digest.update(chunk)
        except OSError as exc:raise NativeError('unavailable','Native host executable is unavailable.') from exc
        _BACKEND_CACHE[key]=digest.hexdigest()
    return _BACKEND_CACHE[key]


def launch_identity(host,located,*,platform_name=None,path_value):
    """The argv that runs `located` and the identity of each file it executes. Starts no process.

    POSIX runs the resolved file itself; for a `#!` script, `launch` hashes the interpreter (an absolute
    `#!` path, or `env <name>` found on the launch PATH) and the script (ruling R41), and `form` names what
    `refuse_indirect_host` checks (ruling R42). On Windows `path`/`sha256` stay the resolved file (an npm
    `.cmd`/`.ps1` shim or an `.exe`); `launch` hashes the node.exe and package entry actually started, and
    `shim` hashes the entry the shim names when its text can be read statically, else marks it `shim-only`
    with a `reason`. `path_value` is the launch PATH, on whose absolute entries node.exe is found.
    """
    platform_name=os.name if platform_name is None else platform_name
    path=Path(located).resolve()
    identity={'path':str(path),'sha256':_sha256(path)}
    if platform_name!='nt':
        interpreter,launchers,named=shebang_interpreter(path,path_value)
        if interpreter is not None:
            identity['launch']=[{'path':item,'sha256':_sha256(item)} for item in (interpreter,str(path))]
        return {'argv':[str(path)],'identity':identity,'launchers':launchers,
                'form':{'host':str(path),'interpreter':interpreter,'named':named}}
    try:argv=resolve_native_argv([str(path)],platform_name='nt',path=path_value)
    except OSError as exc:raise NativeError('unavailable',str(exc)) from exc
    if argv!=[str(path)]:identity['launch']=[{'path':item,'sha256':_sha256(item)} for item in argv]
    if path.suffix.lower() in {'.cmd','.bat','.ps1'}:
        try:target,reason=npm_shim_reading(path)
        except ValueError as exc:raise NativeError('unavailable','The npm shim names an entry outside its package.') from exc
        if target is not None and str(target)!=argv[-1]:
            raise NativeError('unavailable','The npm shim names a different entry than its package declares.')
        identity['shim']={'kind':'npm-ps1' if path.suffix.lower()=='.ps1' else 'npm-cmd',
                          'target_resolution':'static' if target is not None else 'shim-only',
                          'target':{'path':str(target),'sha256':_sha256(target)} if target is not None else None,
                          **({} if target is not None else {'reason':reason})}
    return {'argv':argv,'identity':identity}


_ENV_SPLIT=('-S','--split-string')


def shebang_interpreter(path,path_value):
    """The interpreter a POSIX `#!` host runs under, as its real path, the launcher (`env`) on the way, and
    the interpreter as the `#!` line names it.

    (None, [], None) for a file without `#!`. `#!/usr/bin/env [-S] [NAME=value ...] <name> ...`
    finds `<name>` on the launch PATH's absolute entries, as the child's env will. Any other form that does not
    name an absolute interpreter is unavailable: an interpreter DevFlow cannot determine cannot be checked.
    """
    try:
        with open(path,'rb') as handle:head=handle.read(512)
    except OSError as exc:raise NativeError('unavailable','Native host executable is unavailable.') from exc
    if not head.startswith(b'#!'):return None,[],None
    try:tokens=head[2:].split(b'\n',1)[0].decode('utf-8').split()
    except UnicodeError:tokens=[]
    unknown=NativeError('unavailable','The native host\'s #! interpreter could not be determined; install a host whose '
                        'interpreter is an absolute path or `env <name>`.')
    if not tokens or not os.path.isabs(tokens[0]):raise unknown
    if os.path.basename(tokens[0])!='env':return os.path.realpath(tokens[0]),[],tokens[0]
    arguments=tokens[1:]
    if arguments and arguments[0] in _ENV_SPLIT:arguments=arguments[1:]
    elif arguments and arguments[0].startswith('-S'):arguments=[arguments[0][2:],*arguments[1:]]
    while arguments and '=' in arguments[0] and not arguments[0].startswith('-'):
        # The child's env applies the assignment before its search, so PATH would move it (ruling R42).
        if arguments[0].split('=',1)[0]=='PATH':
            raise NativeError('unavailable','The native host\'s #! line sets PATH for its interpreter, so DevFlow cannot '
                              'tell which interpreter runs; '+_INDIRECT_REMEDY)
        arguments=arguments[1:]
    if not arguments or arguments[0].startswith('-'):raise unknown
    found=find_executable(arguments[0],path_value)
    if found is None:
        raise NativeError('unavailable','The native host\'s interpreter '+arguments[0]+' is not on an absolute PATH entry; '
                          'add its directory as an absolute PATH entry.')
    return os.path.realpath(found),[tokens[0]],arguments[0]


# Mach-O (thin, both byte orders, 32/64-bit; fat), ELF and PE (MZ) headers.
_NATIVE_MAGIC=(b'\xfe\xed\xfa\xce',b'\xce\xfa\xed\xfe',b'\xfe\xed\xfa\xcf',b'\xcf\xfa\xed\xfe',b'\xca\xfe\xba\xbe',
               b'\xbe\xba\xfe\xca',b'\xca\xfe\xba\xbf',b'\xbf\xba\xfe\xca',b'\x7fELF',b'MZ')
_SHELL=re.compile(r'(?:sh|bash|zsh|dash|ksh|mksh|pdksh|ash|csh|tcsh|fish|yash|posh|busybox)[\d.]*')
_INDIRECT_REMEDY=('install the host with the npm or native installer, or put a real `node` binary first on an absolute '
                  'PATH entry outside the project.')


def native_executable(path):
    """Whether the file is a native executable (Mach-O, ELF or PE), by its magic bytes."""
    try:
        with open(path,'rb') as handle:head=handle.read(4)
    except OSError:return False
    return head.startswith(_NATIVE_MAGIC)


def refuse_indirect_host(host,launch):
    """A POSIX host is a native executable, or a `#!` script whose interpreter is one and not a shell (ruling R42).

    A shell wrapper (pnpm's `#!/bin/sh … exec node …`) or a script interpreter (an asdf-style shim) picks the
    program it runs from PATH or project config at run time, past what DevFlow resolved and hashed.
    """
    form=launch.get('form')
    if form is None:return
    interpreter=form['interpreter']
    if interpreter is None:
        if not native_executable(form['host']):
            raise NativeError('unavailable','Native host executable '+host+' is neither a native executable nor a #! script; '
                              +_INDIRECT_REMEDY)
        return
    names={os.path.basename(name) for name in (interpreter,form['named'])}
    if 'env' in names:
        raise NativeError('unavailable','Native host executable '+host+' runs under env ('+interpreter+'), which runs '
                          'whatever PATH names; '+_INDIRECT_REMEDY)
    if any(_SHELL.fullmatch(name) for name in names):
        raise NativeError('unavailable','Native host executable '+host+' is a shell wrapper ('+interpreter+'), which can run '
                          'any program PATH names; '+_INDIRECT_REMEDY)
    if not native_executable(interpreter):
        raise NativeError('unavailable','Native host executable '+host+' runs under '+interpreter+', which is not a native '
                          'executable (a version-manager shim or another script); '+_INDIRECT_REMEDY)


def resolve_backend(host,project,environment=None,*,platform_name=None,protected_roots=()):
    """Resolve the host once, on the PATH its launch uses: absolute entries only (ruling R39).

    The backend is the trusted host judging the project, so neither a relative or empty PATH entry nor any
    working directory (not the project's, not this process's) can supply it. The launch environments drop
    those entries too, so the host and anything it finds on PATH (such as `env node`) come from the same place.
    A host inside the project or `protected_roots` is refused even through an absolute entry (ruling R40).
    """
    source=os.environ if environment is None else environment
    env=host_environment(host,source)
    search=env.get('PATH',absolute_path(os.defpath))
    found=find_executable(host,search,platform_name=platform_name,pathext=source.get('PATHEXT'))
    if not found:
        raise NativeError('unavailable','Native host executable '+host+' is not on an absolute PATH entry; relative and '
                          'empty PATH entries are not searched for hosts, so add its directory as an absolute PATH entry.')
    launch=launch_identity(host,found,platform_name=platform_name,path_value=search)
    refuse_project_supplied(host,launch,[project,*protected_roots])
    refuse_indirect_host(host,launch)
    return launch


def _launched_files(identity):
    yield identity['path']
    for item in identity.get('launch') or ():yield item['path']
    target=(identity.get('shim') or {}).get('target')
    if target:yield target['path']


def _file_identity(path):
    """(device, inode), so differently cased or linked spellings of one directory compare equal."""
    try:stat=os.stat(path)
    except OSError:return None
    return (stat.st_dev,stat.st_ino) if stat.st_ino else ('path',os.path.normcase(os.path.realpath(path)))


def _within(path,roots):
    current=os.path.realpath(path)
    while True:
        if _file_identity(current) in roots:return True
        parent=os.path.dirname(current)
        if parent==current:return False
        current=parent


def refuse_project_supplied(host,launch,roots):
    """Refuse a host whose real path, or any file it launches (shim target, node.exe, `#!` interpreter or its
    `env`), is inside a project, control root or registered repository (rulings R40, R41): that tree is what
    the host judges, so it cannot supply the host. Containment compares file identity, not spelling."""
    identities={_file_identity(root) for root in roots if root}-{None}
    for path in [*_launched_files(launch['identity']),*launch.get('launchers',())]:
        real=os.path.realpath(path)
        if _within(path,identities):
            raise NativeError('unavailable','Native host executable '+host+' resolves to '+real+', inside the project, its '
                              'control root or a registered repository; the backend must be installed outside the project.')


def effective_codex_home(environment=None):
    """Task 27h (ruling HA3): the realpath of the Codex home the app-server would use (CODEX_HOME, else ~/.codex).
    Round 3: the user's home is os.path.expanduser's, which on Windows is USERPROFILE (HOME is ignored there), the
    profile directory Codex itself resolves; attach, refresh and refuse_codex_home all derive the home here."""
    environment=os.environ if environment is None else environment
    chosen=environment.get('CODEX_HOME') or os.path.join(os.path.expanduser('~'),'.codex')
    return os.path.realpath(os.path.expanduser(chosen))


def codex_home_id(path, pathmod=os.path):
    """Task 27i-2 (ruling IB1): the stored identity of a Codex home, the sha256 of its realpath. Round 3: normalized with
    ``normcase`` first, so on Windows the case and separator spelling of the same directory give the same identity (an
    identity on POSIX, where normcase changes nothing)."""
    return hashlib.sha256(pathmod.normcase(path).encode('utf-8')).hexdigest()


def codex_home_pin(environment=None):
    """Task 27i-2 (ruling IB1): the pin `host attach` stores on a Codex binding: the hash of the effective home's realpath
    and its "~" display form, never the expanded path."""
    home=effective_codex_home(environment)
    return {'codex_home_id':codex_home_id(home),'codex_home_shown':_shown(home)}


def _legacy_shown(path):
    """Round 1 (M2): the display form of a pin stored expanded before 27i-2: ``~`` when it lies under this HOME, else only
    its hash, never the expanded path."""
    shown=_shown(path)
    return shown if shown.startswith('~') else 'codex-home sha256:'+codex_home_id(path)[:12]


def _pinned(binding):
    """The (id, shown) pin of a binding; a binding stored before 27i-2 holds the expanded realpath, hashed here."""
    if isinstance(binding.get('codex_home_id'),str):
        return binding['codex_home_id'],binding.get('codex_home_shown') or '~'
    if isinstance(binding.get('codex_home'),str):
        return codex_home_id(binding['codex_home']),_legacy_shown(binding['codex_home'])
    return None


def refreshed_pin(prior, host):
    """Round 1 (M2): the pin a refresh or resume of ``prior`` writes. A Codex binding keeps its first pin, migrated to the
    hashed form when it was stored expanded; any other binding carries none."""
    if host!='codex' or not isinstance(prior,dict):return {}
    found=_pinned(prior)
    return {'codex_home_id':found[0],'codex_home_shown':found[1]} if found else {}


def _shown(path, pathmod=os.path, home=None):
    """``path`` with the user's home shown as ``~``. Round 3: the home prefix matches without regard to case where the
    platform ignores it (normcase), and the shown form always uses "/" as its separator."""
    home=pathmod.expanduser('~') if home is None else home
    if home and home!='~' and isinstance(path,str):
        real=pathmod.realpath(home)
        seen=pathmod.normcase(path)
        for prefix in sorted({home,real},key=len,reverse=True):
            folded=pathmod.normcase(prefix).rstrip(pathmod.sep)
            if seen==folded or seen.startswith(folded+pathmod.sep):
                return '~'+path[len(folded):].replace(pathmod.sep,'/')
    return path


def _temporary_roots():
    import tempfile
    # Round 1 (ruling HC3): the resolved temp directory and $TMPDIR only, not /tmp broadly; the attach pin is the main
    # protection (any other home is refused as changed).
    roots={tempfile.gettempdir(),os.environ.get('TMPDIR')}
    return {_file_identity(os.path.realpath(path)) for path in roots if path}-{None}


def refuse_codex_home(bindings,run,project,roots,environment=None):
    """Task 27h (rulings HA3, CX3-F2): before any Codex process starts, the effective Codex home must be the one pinned at
    `host attach` for this run (when one was pinned) and must not lie under the project, its .git, the control root, a
    registered repository or the temporary directory. A home the host built for the run is never DevFlow's launch
    environment, so its reviewer could be routed or configured anywhere."""
    home=effective_codex_home(environment)
    pinned=dict(sorted({_pinned(b) for b in (bindings or {}).values() if isinstance(b,dict) and b.get('run_id')==run.get('id')
                        and b.get('status','active')=='active' and _pinned(b)}))
    pins=set(pinned)
    details={'effective_home':_shown(home)}
    if pins:details['pinned_home']=next(iter(pinned.values())) if len(pinned)==1 else sorted(pinned.values())
    protected={_file_identity(path) for path in [project,*roots] if path}-{None}
    if _within(home,protected):
        reason='inside-protected-tree'
    elif _within(home,_temporary_roots()):
        reason='temporary-directory'
    elif pins and codex_home_id(home) not in pins:
        reason='changed'
    else:
        return home
    raise WorkflowError('NATIVE_HOME_CHANGED','The Codex home for this launch is not the one pinned at host attach, or lies '
                        'in the project, the control root, a registered repository or a temporary directory ('+reason+'); '
                        'DevFlow launches reviewers only in the host\'s own Codex home.',{**details,'reason':reason})


_SECRET_PATTERNS=(re.compile(r'(?i)\b(bearer|basic)\s+[A-Za-z0-9._~+/=-]+'),
                  re.compile(r'(?i)\b([A-Za-z_]*(?:token|secret|password|passwd|api[_-]?key|auth[A-Za-z_]*|key))(\s*[=:]\s*)("[^"]*"|\'[^\']*\'|\S+)'),
                  re.compile(r'\b(?:sk|pk|rk|ghp|gho|ghs|xox[abp])[-_][A-Za-z0-9_-]{8,}'),
                  re.compile(r'\beyJ[A-Za-z0-9_-]{8,}(?:\.[A-Za-z0-9_-]+)*'),
                  re.compile(r'[A-Za-z0-9+/_=-]{32,}'))


def redact_diagnostic(text,limit=4096):
    """Task 27h (ruling HA4): the tail of a host process's diagnostic output, at most ``limit`` UTF-8 bytes, with the
    home directory shown as ~ and token-like strings (bearer values, key=value secrets, sk-/ghp- style keys, JWTs and
    long base64 or hex runs) replaced, so a refusal never echoes credentials."""
    text=str(text or '')
    for pattern in _SECRET_PATTERNS:
        if pattern.groups>=3:text=pattern.sub(lambda m:m.group(1)+m.group(2)+'[redacted]',text)
        elif pattern.groups==1:text=pattern.sub(lambda m:m.group(1)+' [redacted]',text)
        else:text=pattern.sub('[redacted]',text)
    home=os.path.expanduser('~')
    if home and home!='~':
        for prefix in sorted({home,os.path.realpath(home)},key=len,reverse=True):text=text.replace(prefix,'~')
    data=text.encode('utf-8')[-limit:]
    return data.decode('utf-8','ignore')


def _host_version(launch,project,host='claude'):
    key=('version',host,json.dumps(launch['identity'],sort_keys=True),tuple(launch['argv']))
    if key not in _BACKEND_CACHE:_BACKEND_CACHE[key]=_cli_version(launch['argv'],project,host)
    return _BACKEND_CACHE[key]


class _PinnedHost:
    """Resolves its host once; every process the backend starts runs that argv."""
    host=None
    _launch=None
    # The control root and registered repositories, set by the runtime before the host is resolved.
    protected_roots=()
    def launch(self):
        if self._launch is None:
            launch=resolve_backend(self.host,self.project)
            refuse_project_supplied(self.host,launch,self.protected_roots)
            self._launch=launch
        return self._launch
    def executable_identity(self,check=None):
        """Path and hashes go to `check` before any host process runs; then the pinned argv reports its version."""
        launch=self.launch();identity=dict(launch['identity'])
        if check is not None:check(identity)
        identity['version']=_host_version(launch,self.project,self.host)
        return identity
    def host_version(self):
        try:return _host_version(self.launch(),self.project,self.host)
        except NativeError:return None


def _path_rule(tool,path):
    """The permission rules for `path` (realpath'd here); see _path_rules_for."""
    return _path_rules_for(tool,os.path.realpath(path))


def _path_rules_for(tool,resolved):
    """Claude Code permission rules for an already resolved path: `Tool(//<path>/**)` with forward slashes, as before.

    A drive-letter path (`C:\\Users\\a`) also gets Claude Code's documented form, which matches Windows paths after
    normalising them to POSIX form (`/c/Users/a`, drive lower-cased): `Tool(//c/Users/a/**)`. A UNC path
    (`\\\\server\\share`) has no drive letter and gets only the first rule. A POSIX path (which never starts with a
    drive) gets exactly the one rule it always did."""
    rules=[tool+'(//'+resolved.replace('\\','/').lstrip('/')+'/**)']
    drive,rest=ntpath.splitdrive(resolved)
    # Only `X:` drives: a UNC drive (\\server\share) gets no extra rule, as its normalised form is not documented.
    if len(drive)==2 and drive[1]==':' and drive[0].isascii() and drive[0].isalpha():
        tail=rest.replace('\\','/').strip('/')
        rules.append(tool+'(//'+drive[0].lower()+('/'+tail if tail else '')+'/**)')
    return rules


def worker_environment(environment=None):
    """Only what the host needs to run and reach its API, plus the routing overrides the adapter reports."""
    environment=os.environ if environment is None else environment
    names=[*WORKER_BASE_NAMES,*WORKER_CLAUDE_NAMES]
    if os.name=='nt':names+=WORKER_WINDOWS_NAMES
    return _absolute_launch_path(pick((*names,*CLAUDE_OVERRIDES),environment))


def host_environment(host,environment=None):
    """The narrowed environment a host's workers launch with: the Codex app-server's for codex, Claude workers' otherwise."""
    return (codex_environment if host=='codex' else worker_environment)(environment)


def _absolute_launch_path(env):
    """A host launch PATH keeps only absolute entries (ruling R39)."""
    if 'PATH' in env:env['PATH']=absolute_path(env['PATH'])
    return env


def codex_environment(environment=None):
    """The Codex app-server's environment: the minimal base plus its own auth, endpoint, proxy and CA names."""
    return _absolute_launch_path(minimal_env(pick(WORKER_CODEX_NAMES, environment), environment=environment))


class NativeError(WorkflowError):
    def __init__(self, kind, message='Native invocation failed; inspect host authentication or permissions.', details=None):
        super().__init__('NATIVE_'+kind.upper().replace('-','_'),message,details)
        self.error_kind=kind


def protocol_error(error, stderr=None):
    """Task 27f G4 (CX-F3, ruling AX5): a JSON-RPC error the host's app-server returned, as a NativeError that keeps the
    server's own text (bounded, the home directory shown as ~) and says the executable resolved and spoke the protocol."""
    text = error.get('message') if isinstance(error, dict) else error
    text = ' '.join(str(text if text is not None else error).split())[:4096]
    # Task 27h round 1: the server's text is echoed into recovery notes, so it is redacted like the stderr tail.
    text = redact_diagnostic(text, limit=len(text.encode('utf-8')) + 1)[:500]
    details = {'phase': 'protocol', 'server_error': text}
    if stderr:  # task 27h (ruling HA4): the app-server's own diagnostic, bounded and redacted
        details['server_stderr_tail'] = redact_diagnostic(stderr)
    if os.environ.get('CODEX_SANDBOX_NETWORK_DISABLED'):
        details['sandbox_network_disabled'] = True
    return NativeError(error_kind(error), 'The host app-server refused the request: ' + text, details)


def error_kind(message):
    text=str(message).lower()
    for kind,terms in (('retired',('retired','deprecated model')),('auth',('unauthorized','authentication','not logged in','invalid api key','401')),('quota',('quota','credit balance','insufficient credits','usagelimit')),('rate-limit',('rate limit','rate_limit','ratelimit','429')),('context',('context length','context window','too many tokens','contextwindow','contextlength')),('unavailable',('model not found','model_not_found','not available','unsupported model','not supported','permission denied','403')),('network',('network','connection','timed out','timeout','502','503'))):
        if any(term in text for term in terms):return kind
    return 'unavailable'


def _stop(process):
    if os.name == 'nt':
        try: stop_tree(process)
        except (OSError, RuntimeError, subprocess.TimeoutExpired) as exc:
            raise NativeError('unavailable', 'Native process tree cleanup could not be confirmed.') from exc
        return
    # The group can outlive its leader. Always stop descendants too.
    process.poll()
    try:os.killpg(process.pid,signal.SIGTERM)
    except ProcessLookupError:pass
    except PermissionError as exc:raise NativeError('unavailable','Native process group cleanup could not be confirmed.') from exc
    try:process.wait(timeout=1)
    except subprocess.TimeoutExpired:pass
    try:os.killpg(process.pid,signal.SIGKILL)
    except ProcessLookupError:pass
    except PermissionError as exc:raise NativeError('unavailable','Native process group cleanup could not be confirmed.') from exc
    process.wait(timeout=2)


def run_bounded(argv, cwd, timeout=30, *, raw=False, env=None, input=None):
    """Bound bytes during capture, not after an unbounded communicate()."""
    if os.name == 'nt':
        try: return bounded_capture(resolve_native_argv(argv, path=absolute_path((os.environ if env is None else env).get('PATH'))), cwd, timeout, MAX_OUTPUT, raw=raw, env=env, input=input)
        except TimeoutError as exc: raise NativeError('timeout', str(exc), {'timeout_seconds': timeout}) from exc
        except ValueError as exc: raise NativeError('context', str(exc)) from exc
        except (OSError, RuntimeError) as exc: raise NativeError('unavailable', str(exc)) from exc
    try:process=subprocess.Popen(argv,cwd=cwd,stdin=subprocess.DEVNULL if input is None else subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,start_new_session=True,env=env)
    except OSError as exc:raise NativeError('unavailable','Native host executable is unavailable.') from exc
    if input is not None:
        def feed():
            try:process.stdin.write(input)
            except OSError:pass
            finally:
                try:process.stdin.close()
                except OSError:pass
        threading.Thread(target=feed,daemon=True).start()
    selector=selectors.DefaultSelector();buffers={}
    for pipe in (process.stdout,process.stderr):selector.register(pipe,selectors.EVENT_READ);buffers[pipe]=bytearray()
    deadline=time.monotonic()+timeout
    try:
        while selector.get_map():
            remaining=deadline-time.monotonic()
            if remaining<=0:raise NativeError('timeout','Native host timed out; invocation is interrupted.',{'timeout_seconds':timeout})
            for key,_ in selector.select(min(remaining,1)):
                data=os.read(key.fileobj.fileno(),65536)
                if not data:selector.unregister(key.fileobj);continue
                if len(buffers[key.fileobj])+len(data)>MAX_OUTPUT:raise NativeError('context','Native output exceeds the supported bound.')
                buffers[key.fileobj].extend(data)
        remaining=deadline-time.monotonic()
        if remaining<=0:raise NativeError('timeout','Native host timed out.',{'timeout_seconds':timeout})
        process.wait(timeout=remaining)
        return subprocess.CompletedProcess(argv,process.returncode,bytes(buffers[process.stdout]) if raw else buffers[process.stdout].decode('utf-8','replace'),bytes(buffers[process.stderr]) if raw else buffers[process.stderr].decode('utf-8','replace'))
    finally:
        selector.close()
        try:_stop(process)
        finally:process.stdout.close();process.stderr.close()



class RPC:
    """JSON Lines Codex app-server transport; reject unsupported server requests."""
    def __init__(self,cwd,argv):
        """`argv` is the pinned app-server argv; there is no bare-name default."""
        if isinstance(argv,str) or not argv or not os.path.isabs(argv[0]):
            raise ValueError('Codex app-server needs the pinned absolute argv')
        self.transport = None
        if os.name == 'nt':
            try: self.transport = JsonLineProcess(list(argv), cwd, MAX_OUTPUT, env=codex_environment())
            except OSError as exc: raise NativeError('unavailable','Codex app-server is unavailable.') from exc
            self.process = self.transport.process
            self.sequence=0;self.notifications=[];self.total=0
            try:
                version=json.loads((PACKAGE_ROOT/'plugin.json').read_text(encoding='utf-8'))['version']
                self.request('initialize',{'clientInfo':{'name':'devflow','title':'DevFlow','version':version}})
                self.send({'method':'initialized','params':{}})
            except BaseException:self.close();raise
            return
        # Task 27h (ruling HA4): stderr is drained into a bounded tail, never left to fill its pipe, and never DEVNULL.
        try:self.process=subprocess.Popen(list(argv),cwd=cwd,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,start_new_session=True,env=codex_environment())
        except OSError as exc:raise NativeError('unavailable','Codex app-server is unavailable.') from exc
        os.set_blocking(self.process.stdin.fileno(),False);os.set_blocking(self.process.stderr.fileno(),False)
        self.stderr_tail=bytearray();self.stderr_open=True
        self.selector=selectors.DefaultSelector();self.selector.register(self.process.stdout,selectors.EVENT_READ)
        self.selector.register(self.process.stderr,selectors.EVENT_READ)
        self.buffer=bytearray();self.sequence=0;self.notifications=[];self.total=0
        try:
            version=json.loads((PACKAGE_ROOT/'plugin.json').read_text(encoding='utf-8'))['version']
            self.request('initialize',{'clientInfo':{'name':'devflow','title':'DevFlow','version':version}})
            self.send({'method':'initialized','params':{}})
        except BaseException:self.close();raise
    def drain_stderr(self):
        """Read whatever stderr holds now into the last STDERR_TAIL bytes."""
        if self.transport is not None or not getattr(self,'stderr_open',False):return
        while True:
            try:data=os.read(self.process.stderr.fileno(),65536)
            except BlockingIOError:return
            except OSError:data=b''
            if not data:
                self.stderr_open=False
                try:self.selector.unregister(self.process.stderr)
                except (KeyError,ValueError):pass
                return
            self.stderr_tail.extend(data)
            if len(self.stderr_tail) > STDERR_RAW:
                del self.stderr_tail[:-STDERR_RAW]
                self.stderr_cut = True
    def stderr_text(self):
        return self.finish_stderr()
    def finish_stderr(self,grace=1.0,timeout=2.0):
        """End the exchange and return the app-server's stderr tail. Task 27i-2 (CI at 09e17ab): on POSIX as on Windows
        (27h round 4), the tail is read once the process can write no more: stdin is closed, the server gets a bounded
        ``grace`` to exit, its process group is stopped, and stderr is drained to EOF (bounded by ``timeout``). The result
        is kept, so a later call returns the same tail."""
        if self.transport is not None:  # the refusal ends the exchange: stop, drain to EOF (bounded), then read
            return self.transport.finish_stderr(timeout=timeout)
        if getattr(self,'stderr_final',None) is not None:return self.stderr_final
        try:self.process.stdin.close()
        except OSError:pass
        if grace:
            try:self.process.wait(timeout=grace)
            except subprocess.TimeoutExpired:pass
        try:_stop(self.process)
        except (NativeError,subprocess.TimeoutExpired):pass
        end=time.monotonic()+timeout
        while getattr(self,'stderr_open',False):
            self.drain_stderr()
            remaining=end-time.monotonic()
            if not getattr(self,'stderr_open',False) or remaining<=0:break
            try:  # round 1 (M4): selectors, not select.select, so a descriptor of 1024 or more still waits
                with selectors.DefaultSelector() as waiter:
                    waiter.register(self.process.stderr,selectors.EVENT_READ)
                    waiter.select(min(remaining,0.2))
            except (OSError,ValueError):break
        self.stderr_final=stderr_tail_text(getattr(self,'stderr_tail',b''),getattr(self,'stderr_cut',False))
        return self.stderr_final
    def _with_tail(self,exc):
        """Task 27i-2: every NativeError the RPC lifecycle raises ends the exchange and carries the bounded, redacted
        stderr tail (when the server wrote any)."""
        if isinstance(exc,NativeError) and 'server_stderr_tail' not in exc.details:
            # The error already ends the exchange (a passed deadline, a closed or malformed stream): stop at once, with no
            # grace, so the caller's deadline still holds; only a protocol refusal waits for the server to exit.
            try:tail=self.finish_stderr(grace=0,timeout=0.5)
            except (OSError,RuntimeError,ValueError,subprocess.TimeoutExpired):tail=''
            if tail:exc.details['server_stderr_tail']=redact_diagnostic(tail)
        return exc
    def send(self,value,deadline=None):
        try:return self._send(value,deadline)
        except NativeError as exc:raise self._with_tail(exc)
    def next(self,deadline):
        try:return self._next(deadline)
        except NativeError as exc:raise self._with_tail(exc)
    def _send(self,value,deadline=None):
        deadline=deadline or time.monotonic()+20
        if self.transport is not None:
            try: self.transport.send(value, max(deadline-time.monotonic(), 0))
            except TimeoutError as exc: raise NativeError('timeout', str(exc)) from exc
            except ValueError as exc: raise NativeError('context', str(exc)) from exc
            except OSError as exc: raise NativeError('unavailable', str(exc)) from exc
            return
        encoded=(json.dumps(value,separators=(',',':'))+'\n').encode()
        if len(encoded)>MAX_OUTPUT:raise NativeError('context','Native request exceeds supported bound.')
        pending=memoryview(encoded)
        with selectors.DefaultSelector() as writer:
            writer.register(self.process.stdin,selectors.EVENT_WRITE)
            while pending:
                remaining=deadline-time.monotonic()
                if remaining<=0:raise NativeError('timeout','Codex request write timed out.')
                self.drain_stderr()
                if not writer.select(min(remaining,1)):continue
                try:count=os.write(self.process.stdin.fileno(),pending[:65536])
                except BlockingIOError:continue
                except OSError as exc:raise NativeError('network','Codex connection closed.') from exc
                pending=pending[count:]
    def _next(self,deadline):
        if self.transport is not None:
            try: value=self.transport.next(max(deadline-time.monotonic(), 0))
            except TimeoutError as exc: raise NativeError('timeout', str(exc)) from exc
            except (ValueError, EOFError) as exc: raise NativeError('unavailable', str(exc)) from exc
            if not isinstance(value,dict):raise NativeError('unavailable','Codex returned unsupported protocol data.')
            if value.get('method') and 'id' in value:
                self.send({'id':value['id'],'error':{'code':-32601,'message':'DevFlow does not authorize this server request.'}},deadline)
            return value
        while b'\n' not in self.buffer:
            remaining=deadline-time.monotonic()
            if remaining<=0:raise NativeError('timeout','Codex app-server timed out.')
            events=self.selector.select(min(remaining,1))
            if any(key.fileobj is self.process.stderr for key,_ in events):self.drain_stderr()
            if not any(key.fileobj is self.process.stdout for key,_ in events):continue
            data=os.read(self.process.stdout.fileno(),65536)
            if not data:raise NativeError('network','Codex app-server closed before a result.')
            self.total+=len(data)
            if len(self.buffer)+len(data)>MAX_OUTPUT or self.total>32*MAX_OUTPUT:raise NativeError('context','Codex protocol output exceeds the supported bound.')
            self.buffer.extend(data)
        line,_,remaining=self.buffer.partition(b'\n');self.buffer=bytearray(remaining)
        try:value=json.loads(line)
        except (ValueError,UnicodeError) as exc:raise NativeError('unavailable','Codex returned malformed protocol data.') from exc
        if not isinstance(value,dict):raise NativeError('unavailable','Codex returned unsupported protocol data.')
        if value.get('method') and 'id' in value:
            self.send({'id':value['id'],'error':{'code':-32601,'message':'DevFlow does not authorize this server request.'}},deadline)
        return value
    def request(self,method,params,timeout=20):
        try:return self._request(method,params,timeout)
        except NativeError as exc:raise self._with_tail(exc)  # round 1 (M3): its own refusals carry the tail too
    def _request(self,method,params,timeout=20):
        self.sequence+=1;identifier=self.sequence;deadline=time.monotonic()+timeout;self.send({'id':identifier,'method':method,'params':params},deadline)
        while True:
            value=self.next(deadline)
            if value.get('id')==identifier and not value.get('method'):
                if value.get('error'):raise protocol_error(value['error'],self.finish_stderr())
                result=value.get('result')
                if not isinstance(result,dict):raise NativeError('unavailable','Codex response requires an object result.')
                return result
            if value.get('method') and 'id' not in value:
                if len(self.notifications)>=4096:raise NativeError('context','Too many native notifications.')
                self.notifications.append(value)
    def close(self):
        if self.transport is not None:
            try: self.transport.close()
            except (OSError, RuntimeError, subprocess.TimeoutExpired) as exc:
                raise NativeError('unavailable','Native process cleanup could not be confirmed.') from exc
            return
        self.selector.close()
        try:_stop(self.process)
        finally:self.process.stdin.close();self.process.stdout.close();self.process.stderr.close()


def select_agent_message_output(items):
    """Select protocol-declared final text, never search message content for JSON."""
    counts = {name: 0 for name in ('commentary', 'partial_answer', 'final_answer', 'null', 'unknown')}
    for item in items:
        phase = item.get('phase')
        name = ('null' if phase is None else phase if isinstance(phase, str)
                and phase in counts and phase not in {'null', 'unknown'} else 'unknown')
        counts[name] += 1
    phased = any(item.get('phase') is not None for item in items)
    metadata = {'mode': 'phased' if phased else 'legacy-null', 'message_count': len(items),
                'phase_counts': counts, 'final_answer_count': counts['final_answer'],
                'selected_item_id': None, 'status': 'selected', 'reason_code': 'LEGACY_NULL_PHASES'}
    if not phased:
        return '\n'.join(item['text'] for item in items if isinstance(item.get('text'), str)), metadata
    final = [item for item in items if item.get('phase') == 'final_answer']
    reason = ('UNKNOWN_MESSAGE_PHASE' if counts['unknown'] else
              'FINAL_ANSWER_COUNT' if len(final) != 1 else
              'INVALID_FINAL_ANSWER_ITEM' if not isinstance(final[0].get('id'), str)
              or not final[0]['id'] or not isinstance(final[0].get('text'), str) else None)
    if reason:
        return '', {**metadata, 'status': 'refused', 'reason_code': reason}
    try:
        final[0]['text'].encode('utf-8')
    except UnicodeEncodeError:
        return '', {**metadata, 'status': 'refused', 'reason_code': 'UNENCODABLE_FINAL_ANSWER'}
    selected_id = final[0]['id']
    id_encoding = {}
    try:
        selected_id.encode('utf-8')
    except UnicodeEncodeError:
        selected_id = json.dumps(selected_id, ensure_ascii=True)
        id_encoding = {'selected_item_id_encoding': 'json-string-ascii'}
    return final[0]['text'], {**metadata, 'selected_item_id': selected_id, **id_encoding,
                             'reason_code': 'SINGLE_FINAL_ANSWER'}


class CodexBackend(_PinnedHost):
    host='codex'
    def __init__(self,project,rpc=None):self.project=str(project);self._rpc=rpc;self.configured=None
    @property
    def rpc(self):
        # Started on first use, so the executable can be checked before the app-server exists.
        if self._rpc is None:self._rpc=RPC(self.project,[*self.launch()['argv'],'app-server'])
        return self._rpc
    @rpc.setter
    def rpc(self,value):self._rpc=value
    def identity(self):
        result=self.rpc.request('account/read',{'refreshToken':False});account=result.get('account')
        if account is None and result.get('requiresOpenaiAuth',True):raise NativeError('auth')
        # APIs without an account identity cannot share discovery across connections.
        stable=isinstance(account,dict) and any(account.get(k) for k in ('email','id','accountId'))
        stamp=account if stable else {'account':account,'connection':uuid.uuid4().hex}
        return {'account_key':hashlib.sha256(json.dumps(stamp,sort_keys=True).encode()).hexdigest(),'cacheable':stable}
    def discover(self):
        models={};efforts={};revisions={};cursor=None;seen=set()
        for _ in range(32):
            params={'limit':100,'includeHidden':False}
            if cursor:params['cursor']=cursor
            result=self.rpc.request('model/list',params)
            for entry in result.get('data',[]):
                model=entry.get('model')
                if isinstance(model,str) and model:
                    models[model]='available';efforts[model]=[e['reasoningEffort'] for e in entry.get('supportedReasoningEfforts',[]) if isinstance(e,dict) and isinstance(e.get('reasoningEffort'),str)]
                    if isinstance(entry.get('revision'),str) and entry['revision']:
                        revisions[model]=entry['revision']
            cursor=result.get('nextCursor')
            if not cursor:break
            if cursor in seen:raise NativeError('unavailable','Native model pagination is inconsistent.')
            seen.add(cursor)
        else:raise NativeError('context','Native model inventory exceeds supported pages.')
        return {'capabilities':{'configure':True,'observe':True,'execution_paths':execution_path_capabilities(True,True),'models':list(models),'efforts':sorted({e for values in efforts.values() for e in values}),'model_efforts':efforts},'discovery':{'models':models,'model_revisions':revisions,'host_version':self.host_version(),'source':'codex-app-server-model-list'}}
    def configure(self,resolved,brief,access='read-only'):
        settings=self.rpc.request('config/read',{'includeLayers':False,'cwd':self.project}).get('config',{})
        servers=settings.get('mcp_servers',{}) if isinstance(settings,dict) else {}
        overrides={'model_reasoning_effort':resolved['effort'],'features':{'apps':False}}
        if isinstance(servers,dict):overrides['mcp_servers']={name:{'enabled':False} for name in servers}
        result=self.rpc.request('thread/start',{'model':resolved['model'],'config':overrides,'cwd':self.project,'ephemeral':True,'approvalPolicy':'never','sandbox':'workspace-write' if access=='workspace-write' else 'read-only','developerInstructions':brief,'serviceName':'devflow'})
        thread=result.get('thread',{});identifier=thread.get('id')
        if not isinstance(identifier,str) or not identifier:raise NativeError('unavailable','Codex did not return a native thread identity.')
        self.configured={'observed':{'provider':result.get('modelProvider'),'model':result.get('model'),'effort':result.get('reasoningEffort')},'observation_source':'host-effective-configuration','invocation_ref':'codex://'+identifier,'native_session_id':thread.get('sessionId'),'thread_id':identifier}
        return self.configured
    def invoke(self,resolved,prompt,actor,access='read-only',timeout=INVOKE_TIMEOUT):
        if not self.configured:self.configure(resolved,'DevFlow actor '+actor,access)
        self.agent_messages=[]
        thread=self.configured['thread_id'];self.rpc.request('turn/start',{'threadId':thread,'input':[{'type':'text','text':prompt}]})
        deadline=time.monotonic()+timeout;usage=None;rerouted=False
        while True:
            value=self.rpc.notifications.pop(0) if self.rpc.notifications else self.rpc.next(deadline)
            params=value.get('params',{})
            if params.get('threadId') not in {None,thread}:continue
            if value.get('method')=='model/rerouted':
                rerouted=True;self.configured['observed']={**self.configured['observed'],'model':params.get('toModel')}
            if value.get('method')=='item/completed':
                item=params.get('item',{})
                if item.get('type')=='agentMessage':self.agent_messages.append(deepcopy(item))
            if value.get('method')=='thread/tokenUsage/updated':usage=params.get('tokenUsage')
            if value.get('method')=='turn/completed':
                turn=params.get('turn',{})
                if turn.get('status')!='completed':raise NativeError(error_kind(turn.get('error') or 'unavailable'))
                output, selection = select_agent_message_output(self.agent_messages)
                return {**self.configured,'status':'interrupted' if rerouted else 'completed','error_kind':'unavailable' if rerouted else None,'reason_code':'MODEL_SUBSTITUTED' if rerouted else 'NATIVE_INVOCATION_COMPLETED','output':output,'agent_messages':deepcopy(self.agent_messages),'report_selection':selection,'usage':usage}
    def close(self):
        if self._rpc is not None:self._rpc.close()


class ClaudeBackend(_PinnedHost):
    host='claude'
    def __init__(self,project):self.project=str(project)
    def identity(self):
        result=run_bounded([*self.launch()['argv'],'auth','status','--json'],self.project,15,env=worker_environment())
        if result.returncode:raise NativeError('auth')
        try:account=json.loads(result.stdout)
        except ValueError as exc:raise NativeError('auth','Claude auth status is unavailable.') from exc
        if not isinstance(account,dict) or account.get('loggedIn') is not True:raise NativeError('auth')
        if account.get('apiProvider') not in {None,'firstParty','anthropic'}:raise NativeError('unavailable','This adapter requires first-party Claude authentication; other provider identity is unsupported.')
        stable=any(account.get(k) for k in ('email','accountId','orgId'))
        stamp=account if stable else {'authMethod':account.get('authMethod'),'connection':uuid.uuid4().hex}
        return {'account_key':hashlib.sha256(json.dumps(stamp,sort_keys=True).encode()).hexdigest(),'cacheable':stable}
    def discover(self):
        result=run_bounded([*self.launch()['argv'],'--help'],self.project,15,env=worker_environment())
        supported=result.returncode==0 and all(flag in result.stdout for flag in ('--agents','--agent','--model','--effort','--tools','--output-format','--strict-mcp-config','--setting-sources','--settings','--disable-slash-commands'))
        return {'capabilities':{'configure':supported,'observe':False,'execution_paths':execution_path_capabilities(supported,False),'models':[],'efforts':['low','medium','high','xhigh','max'] if supported else [],'model_efforts':{}},'discovery':{'models':{},'model_revisions':{},'host_version':self.host_version(),'source':'selected-model-native-launch-required','overrides':collect_claude_overrides(os.environ)}}
    def invoke(self,resolved,prompt,actor,access='read-only',timeout=INVOKE_TIMEOUT,bash_allowlist=(),read_roots=()):
        name='devflow-'+hashlib.sha256(actor.encode()).hexdigest()[:16]
        rendered=delegated_configuration({'status':'allow','resolved':resolved},'claude',name)
        agents=rendered['agents'];agents[name]['prompt']='You are the scoped DevFlow actor '+actor+'. Preserve work identity. '+agents[name]['prompt']
        bash=[str(rule) for rule in bash_allowlist] if access=='workspace-write' else []
        tools='' if access=='none' else 'Read,Glob,Grep' if access=='read-only' else 'Read,Glob,Grep,Edit,Write'+(',Bash' if bash else '')
        permissions={'defaultMode':'dontAsk','additionalDirectories':[],'allow':[rule for rules in [_path_rule('Read',self.project),*(_path_rule('Read',r) for r in read_roots),*([_path_rule('Edit',self.project),_path_rule('Write',self.project)] if access=='workspace-write' else [])] for rule in rules]}
        settings={'disableAllHooks':True,'permissions':permissions}
        argv=[*self.launch()['argv'],'-p','--setting-sources','','--settings',json.dumps(settings,separators=(',',':')),'--agents',json.dumps(agents,separators=(',',':')),'--agent',name,'--model',resolved['model'],'--effort',resolved['effort'],'--output-format','json','--tools',tools,'--permission-mode','dontAsk','--strict-mcp-config','--mcp-config','{"mcpServers":{}}','--no-session-persistence','--disable-slash-commands']
        if bash:argv.extend(['--allowedTools',','.join(f'Bash({rule})' for rule in bash)])
        result=run_bounded(argv,self.project,timeout,env=worker_environment(),input=prompt.encode('utf-8'))
        if result.returncode:raise NativeError(error_kind(result.stderr+' '+result.stdout))
        try:payload=json.loads(result.stdout)
        except ValueError as exc:raise NativeError('unavailable','Claude returned malformed native output.') from exc
        if not isinstance(payload,dict) or payload.get('is_error'):raise NativeError(error_kind(payload.get('result','unavailable') if isinstance(payload,dict) else 'unavailable'))
        # One reported model is the observation; with several (helper models), only the requested one
        # counts as observed, otherwise the model stays unknown and the route fails closed (ruling R27).
        models=list(payload.get('modelUsage',{}));model=models[0] if len(models)==1 else resolved['model'] if resolved['model'] in models else None
        # Claude reports the model it used but not its effective effort: that stays None, and the
        # launch value is recorded separately as declared evidence, never as an observation.
        return {'status':'completed','observed':{'provider':'anthropic','model':model,'effort':None},'observation_source':'declared','declared':{'provider':resolved['provider'],'model':resolved['model'],'effort':resolved['effort']},'invocation_ref':'claude://'+str(payload.get('session_id','')),'native_session_id':payload.get('session_id'),'output':payload.get('result',''),'usage':payload.get('usage')}
    def close(self):pass


class NativeCache:
    def __init__(self,root):self.path=Path(root)/'native-model-discovery.json'
    def read(self):
        try:value=json.loads(self.path.read_text(encoding='utf-8'));return value if isinstance(value,dict) else {}
        except (OSError,ValueError):return {}
    def key(self,host,account,policy,release):return discovery_key(host,account,policy+':'+release)
    def put(self,host,account,policy,release,result,now,ttl=900):
        cache={k:v for k,v in self.read().items() if isinstance(v,dict) and isinstance(v.get('expires_at'),(int,float)) and v['expires_at']>now}
        store_discovery(cache,self.key(host,account,policy,release),result,now,ttl)
        if len(cache)>128:cache=dict(sorted(cache.items(),key=lambda item:item[1].get('recorded_at',0),reverse=True)[:128])
        self.path.parent.mkdir(parents=True,exist_ok=True);_atomic_json(self.path,cache)
    def get(self,host,account,policy,release,now):
        try:return cached_discovery(self.read(),self.key(host,account,policy,release),now)
        except (KeyError,TypeError,ValueError):return None
    def invalidate(self,host,account,policy,release):
        cache=self.read();cache.pop(self.key(host,account,policy,release),None);self.path.parent.mkdir(parents=True,exist_ok=True);_atomic_json(self.path,cache)
