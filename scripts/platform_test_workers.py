"""Bounded module execution. Worker data is evidence, never workflow authority."""
from __future__ import annotations

from collections import Counter
from concurrent.futures import ProcessPoolExecutor, as_completed
import hashlib
import importlib
import io
import json
import multiprocessing
import math
import os
from pathlib import Path
import sys
import time
import unittest


def identity(value):
    return hashlib.sha256(json.dumps(value,ensure_ascii=False,separators=(',',':')).encode('utf-8')).hexdigest()


def leaves(suite):
    for child in suite:
        if isinstance(child,unittest.BaseTestSuite):
            yield from leaves(child)
        else:
            yield child


def ordinary(suite,module):
    if type(suite) is not unittest.TestSuite:
        return False
    for child in suite:
        if isinstance(child,unittest.TestSuite):
            if not ordinary(child,module):return False
        elif (not isinstance(child,unittest.TestCase)
              or type(child).__module__!=module
              or type(child).__init__ is not unittest.TestCase.__init__
              or type(child).run is not unittest.TestCase.run
              or type(child).id is not unittest.TestCase.id):
            return False
    return True


class PlanningLoader(unittest.TestLoader):
    def __init__(self):
        super().__init__()
        self.jobs=[]
        self.serial_reasons=[]

    def loadTestsFromModule(self,module,*args,**kwargs):
        suite=super().loadTestsFromModule(module,*args,**kwargs)
        name=module.__name__
        # Empty/custom suites can have run effects without any static leaves.
        # Decide serial semantics before inspecting TestCase-only identities.
        if hasattr(module,'load_tests') or not ordinary(suite,name):
            self.serial_reasons.append('custom suite/case semantics: '+name)
            return suite
        cases=list(leaves(suite))
        if cases:
            source=getattr(module,'__file__',None)
            if source is None:
                self.serial_reasons.append('module has no source: '+name)
            else:
                source=Path(source).resolve()
                self.jobs.append({'module':name,'source':str(source),
                    'source_hash':hashlib.sha256(source.read_bytes()).hexdigest(),
                    'ids':[case.id() for case in cases],
                    'fixtures':fixture_plan(module,cases)})
        return suite


def result_id(test):
    method=getattr(test,'id',None)
    if not callable(method):return None
    try:value=method()
    except Exception:return None
    return value if isinstance(value,str) and value else None


def fixture_plan(module,cases):
    groups=[];previous=None
    for index,case in enumerate(cases):
        cls=type(case);name=cls.__module__+'.'+cls.__qualname__
        if cls is not previous:
            groups.append({'class':name,'start':index,'stop':index+1,
                'setup':callable(getattr(cls,'setUpClass',None)),
                'teardown':callable(getattr(cls,'tearDownClass',None)),
                'skipped':bool(getattr(cls,'__unittest_skip__',False))})
        else:groups[-1]['stop']=index+1
        previous=cls
    # Tear-down scopes also own dynamically registered class/module cleanups.
    return {'module_setup':callable(getattr(module,'setUpModule',None)),
        'module_teardown':callable(getattr(module,'tearDownModule',None)),
        'groups':groups}


class ObservedResult(unittest.TextTestResult):
    """Observe original callbacks; occurrences and outcome events are distinct."""
    def __init__(self,*args,**kwargs):
        super().__init__(*args,**kwargs)
        self.started_ids=[];self.events=[];self.active=None;self.active_index=None
        self.fixture_context=None;self.identities_available=True;self.positions={}
        self.outcome_ids={}

    def startTest(self,test):
        name=result_id(test)
        if name is None:self.identities_available=False
        self.active=test;self.active_index=self.testsRun
        self.started_ids.append(name)
        self.events.append({'kind':'start','test':self.active_index,'id':name,
            'position':self.positions.get(id(test))})
        super().startTest(test)

    def stopTest(self,test):
        self.events.append({'kind':'stop','test':self.active_index,'id':result_id(test)})
        self.active=None;self.active_index=None
        super().stopTest(test)

    def addSuccess(self,test):
        super().addSuccess(test)
        self.events.append({'kind':'success','test':self.active_index,'id':result_id(test)})

    def record_outcome(self,key,test,err=None):
        subtest=getattr(test,'test_case',None) is self.active and self.active is not None
        owned=test is self.active or subtest
        phase='terminal' if key in ('expected_failures','unexpected_successes') else 'decorator'
        if err is None:
            err=sys.exc_info()
            if err[2] is None:
                frame=sys._getframe()
                while frame is not None:
                    info=frame.f_locals.get('info') if frame.f_code.co_name=='_createClassOrModuleLevelException' else None
                    if isinstance(info,tuple) and len(info)==3 and info[2] is not None:
                        err=info;break
                    frame=frame.f_back
                del frame
        origin='case' if owned else 'callback'
        parts={'_callSetUp':'setup','_callTestMethod':'body','_callTearDown':'teardown','_callCleanup':'cleanup'}
        tb=err[2]
        while tb is not None:
            frame=tb.tb_frame.f_code.co_name
            if frame in ('doModuleCleanups','doClassCleanups'):origin='cleanup'
            if phase=='decorator' and frame in parts:phase=parts[frame]
            tb=tb.tb_next
        if subtest:
            frame=sys._getframe()
            while frame is not None:
                if frame.f_code.co_name in parts:
                    phase=parts[frame.f_code.co_name];break
                frame=frame.f_back
            del frame
        group=None
        if not owned and self.fixture_context is not None:
            phase,group=self.fixture_context
        field={'failure_traces':'failures','error_traces':'errors','skips':'skipped',
            'expected_failures':'expectedFailures','unexpected_successes':'unexpectedSuccesses'}[key]
        name=result_id(test)
        self.outcome_ids.setdefault(key,[]).append(name)
        self.events.append({'kind':key,'index':len(getattr(self,field))-1,
            'id':name,'test':self.active_index if owned else None,
            'subtest':subtest,'phase':phase,'group':group,'origin':origin})

    def addFailure(self,test,err):
        super().addFailure(test,err);self.record_outcome('failure_traces',test,err)

    def addError(self,test,err):
        super().addError(test,err);self.record_outcome('error_traces',test,err)

    def addSkip(self,test,reason):
        super().addSkip(test,reason);self.record_outcome('skips',test)

    def addExpectedFailure(self,test,err):
        super().addExpectedFailure(test,err);self.record_outcome('expected_failures',test,err)

    def addUnexpectedSuccess(self,test):
        super().addUnexpectedSuccess(test);self.record_outcome('unexpected_successes',test)

    def addSubTest(self,test,subtest,err):
        super().addSubTest(test,subtest,err)
        if err is not None:
            key='failure_traces' if issubclass(err[0],test.failureException) else 'error_traces'
            self.record_outcome(key,subtest,err)


class ObservedSuite(unittest.TestSuite):
    """Delegate fixture execution unchanged, observing its existing scope."""
    def run(self,result,debug=False):
        result.positions=self.positions
        return super().run(result,debug)

    def group(self,test,previous=False):
        index=self.positions[id(test)] if test is not None else len(self.ids)
        if previous:index-=1
        return next((i for i,g in enumerate(self.plan['groups'])
            if g['start']<=index<g['stop']),None)

    def scoped(self,result,phase,group,method,*args):
        previous=result.fixture_context;result.fixture_context=(phase,group)
        start=len(result.events)
        result.events.append({'kind':'fixture-start','phase':phase,'group':group})
        try:return method(*args)
        finally:
            blocked=(getattr(result,'_moduleSetUpFailed',False) if phase=='setUpModule' else
                getattr(type(args[0]),'_classSetupFailed',False) if phase=='setUpClass' else False)
            outcome=('fixture-error' if any(e['kind']=='error_traces' for e in result.events[start+1:]) else 'fixture-skip') if blocked else None
            result.events.append({'kind':'fixture-stop','phase':phase,'group':group,'blocked':bool(blocked),'outcome':outcome})
            result.fixture_context=previous

    def _handleModuleFixture(self,test,result):
        previous=getattr(result,'_previousTestClass',None)
        if previous is not None and previous.__module__==type(test).__module__:
            return super()._handleModuleFixture(test,result)
        return self.scoped(result,'setUpModule',None,super()._handleModuleFixture,test,result)

    def _handleModuleTearDown(self,result):
        if getattr(result,'_previousTestClass',None) is None:
            return super()._handleModuleTearDown(result)
        return self.scoped(result,'tearDownModule',None,super()._handleModuleTearDown,result)

    def _handleClassSetUp(self,test,result):
        if type(test) is getattr(result,'_previousTestClass',None) or getattr(result,'_moduleSetUpFailed',False):
            return super()._handleClassSetUp(test,result)
        return self.scoped(result,'setUpClass',self.group(test),super()._handleClassSetUp,test,result)

    def _tearDownPreviousClass(self,test,result):
        previous=getattr(result,'_previousTestClass',None)
        if previous is None or previous is type(test) or getattr(result,'_moduleSetUpFailed',False):
            return super()._tearDownPreviousClass(test,result)
        return self.scoped(result,'tearDownClass',self.group(test,True),super()._tearDownPreviousClass,test,result)


def observed_suite(suite,plan,cases):
    positions={id(case):i for i,case in enumerate(cases)}
    def convert(part):
        if type(part) is not unittest.TestSuite:return part
        result=ObservedSuite([convert(child) for child in part])
        result.positions=positions;result.plan=plan;result.ids=cases
        return result
    return convert(suite)


def traces(rows,names=None):
    limit=65536
    return [{'id':names[index] if names is not None else result_id(test),'traceback':trace if len(trace)<=limit else
        trace[:limit//2]+'\n[traceback excerpt truncated]\n'+trace[-limit//2:],
        'truncated':len(trace)>limit} for index,(test,trace) in enumerate(rows)]


def result_value(result):
    # Retain callback-time identities, including mutable subtest parameters or
    # messages. Re-rendering later is neither stable identity nor new evidence.
    def names(key,rows):
        captured=getattr(result,'outcome_ids',{})
        return captured[key] if key in captured else [result_id(test) for test in rows]
    return {'successful':result.wasSuccessful(),'tests_run':result.testsRun,
        'failure_traces':traces(result.failures,names('failure_traces',[case for case,_ in result.failures])),
        'error_traces':traces(result.errors,names('error_traces',[case for case,_ in result.errors])),
        'skips':[{'id':name,'reason':reason} for name,(_,reason) in
            zip(names('skips',[case for case,_ in result.skipped]),result.skipped,strict=True)],
        'expected_failures':names('expected_failures',[case for case,_ in result.expectedFailures]),
        'unexpected_successes':names('unexpected_successes',result.unexpectedSuccesses)}


def install_guard():
    """Install the suite-wide real-host guard from this repository's tests directory."""
    directory=str(Path(__file__).resolve().parents[1]/'tests')
    if directory not in sys.path:sys.path.insert(0,directory)
    import host_isolation
    host_isolation.install_suite_guard()


def run_module(job):
    """Rediscover ordinary source, compare before running, then keep raw outcomes."""
    started=time.monotonic()
    source=Path(job['source'])
    if hashlib.sha256(source.read_bytes()).hexdigest()!=job['source_hash']:
        raise RuntimeError('worker source differs: '+job['module'])
    install_guard()
    module=importlib.import_module(job['module'])
    if Path(module.__file__).resolve()!=source or hasattr(module,'load_tests'):
        raise RuntimeError('worker module identity/custom suite differs: '+job['module'])
    suite=unittest.TestLoader().loadTestsFromModule(module)
    cases=list(leaves(suite));ids=[test.id() for test in cases]
    plan=fixture_plan(module,cases)
    if not ordinary(suite,job['module']) or ids!=job['ids'] or plan!=job['fixtures']:
        raise RuntimeError('worker occurrence inventory differs: '+job['module'])
    return run_cases(job,suite,cases)


def run_cases(job,suite,cases):
    """Run the original cases unchanged; used by workers and parent fallback."""
    started=time.monotonic();stream=io.StringIO()
    result=unittest.TextTestRunner(stream=stream,verbosity=2,resultclass=ObservedResult).run(
        observed_suite(suite,job['fixtures'],cases))
    value=result_value(result)
    dispositions=fixture_accounting(job,result.events)
    return {'module':job['module'],'source_hash':job['source_hash'],'collected_ids':job['ids'],
        'started_ids':result.started_ids,'events':result.events,'fixture_dispositions':dispositions,
        'result':value,'runner_log':stream.getvalue(),'pid':os.getpid(),'elapsed_seconds':time.monotonic()-started}


def fixture_accounting(job,events):
    blocked={(e['phase'],e['group']):e['outcome'] for e in events if e['kind']=='fixture-stop' and e['blocked']}
    rows=[]
    for i,g in enumerate(job['fixtures']['groups']):
        key=('setUpModule',None) if ('setUpModule',None) in blocked else ('setUpClass',i)
        if key in blocked:
            scope=key[0]+' ('+(job['module'] if key[1] is None else g['class'])+')'
            rows.extend({'id':n,'by':scope,'outcome':blocked[key]} for n in job['ids'][g['start']:g['stop']])
    return rows


def validate_outcomes(job,value):
    """Bind each typed result row to one ordered callback and occurrence."""
    def reject():raise RuntimeError('invalid worker outcome entry: '+job['module'])
    started=value['started_ids'];result=value['result']
    if not isinstance(started,list) or any(type(n) is not str or not n for n in started):reject()
    keys=('failure_traces','error_traces','skips','expected_failures','unexpected_successes')
    for key in keys:
        for row in result[key]:
            if key in ('failure_traces','error_traces'):
                if (not isinstance(row,dict) or set(row)!={'id','traceback','truncated'}
                    or type(row['traceback']) is not str or not row['traceback']
                    or type(row['truncated']) is not bool):reject()
                name=row['id']
            elif key=='skips':
                if not isinstance(row,dict) or set(row)!={'id','reason'} or type(row['reason']) is not str:reject()
                name=row['id']
            else:name=row
            if type(name) is not str or not name:reject()
    events=value['events']
    if not isinstance(events,list) or any(not isinstance(e,dict) or type(e.get('kind')) is not str for e in events):reject()
    indices=Counter();cursor=0;test_index=0
    def matches(actual,expected):
        return actual==expected and all(type(actual[k]) is type(v) for k,v in expected.items())
    def take():
        nonlocal cursor
        if cursor>=len(events):reject()
        event=events[cursor];cursor+=1
        return event
    def outcome(event,phase=None,group=None,test=None,callback=False):
        kind=event.get('kind')
        if kind not in keys or set(event)!={'kind','index','id','test','subtest','phase','group','origin'}:reject()
        index=event['index']
        if type(index) is not int or index!=indices[kind] or index>=len(result[kind]):reject()
        indices[kind]+=1;row=result[kind][index]
        name=row['id'] if isinstance(row,dict) else row
        if event['id']!=name or type(event['subtest']) is not bool or type(event['phase']) is not str:reject()
        if test is None:
            if (event['test'] is not None or event['subtest'] or kind not in ('error_traces','skips')
                or event['phase']!=phase or event['group']!=group or type(event['group']) is not type(group) or event['origin'] not in ('callback','cleanup')):reject()
            label=job['module'] if group is None else job['fixtures']['groups'][group]['class']
            if name!=phase+' ('+label+')' or (event['origin']=='callback' and not callback):reject()
        else:
            if type(event['test']) is not int or event['test']!=test or event['group'] is not None or event['origin']!='case':reject()
            if event['subtest']:
                if event['phase'] not in ('setup','body','teardown','cleanup'):reject()
                if not name.startswith((started[test]+' (',started[test]+' [')):reject()
            elif name!=started[test]:reject()
        return kind
    def fixture(phase,group,callback,allowed=True):
        if not matches(take(),{'kind':'fixture-start','phase':phase,'group':group}):reject()
        rows=0;callbacks=0;error=False
        while cursor<len(events) and events[cursor].get('kind')!='fixture-stop':
            event=take()
            if not allowed or (phase.startswith('setUp') and not callback):reject()
            error=outcome(event,phase,group,callback=callback)=='error_traces' or error;rows+=1
            callbacks+=event['origin']=='callback'
        end=take();blocked=bool(rows) and phase.startswith('setUp')
        expected={'kind':'fixture-stop','phase':phase,'group':group,'blocked':blocked,
            'outcome':('fixture-error' if error else 'fixture-skip') if blocked else None}
        if callbacks>1 or not matches(end,expected):reject()
        return end['blocked']
    def case(position):
        nonlocal test_index
        test=test_index;test_index+=1;name=job['ids'][position]
        if test>=len(started) or started[test]!=name:reject()
        if not matches(take(),{'kind':'start','test':test,'id':name,'position':position}):reject()
        success=False;rows=0;plain=Counter();last=-1;terminal=False;seen=set()
        phases=('decorator','setup','body','teardown','cleanup','terminal')
        while cursor<len(events) and events[cursor].get('kind')!='stop':
            event=take()
            if event.get('kind')=='success':
                if success or rows or not matches(event,{'kind':'success','test':test,'id':name}):reject()
                success=True
            else:
                if success:reject()
                kind=outcome(event,test=test);phase=event['phase']
                if phase not in phases or phases.index(phase)<last or terminal:reject()
                if 'decorator' in seen:reject()
                if 'setup' in seen and phase in ('body','teardown'):reject()
                if phase=='terminal' and seen:reject()
                seen.add(phase);last=phases.index(phase)
                if not event['subtest']:
                    plain[phase]+=1
                    if phase!='cleanup' and plain[phase]>1:reject()
                terminal=kind in ('expected_failures','unexpected_successes')
                if terminal!=(phase=='terminal'):reject()
                rows+=1
        if not (rows or success) or not matches(take(),{'kind':'stop','test':test,'id':name}):reject()
    module_blocked=fixture('setUpModule',None,job['fixtures']['module_setup'])
    if not module_blocked:
        for i,group in enumerate(job['fixtures']['groups']):
            blocked=fixture('setUpClass',i,group['setup'] and not group['skipped'])
            if not blocked:
                for position in range(group['start'],group['stop']):case(position)
            fixture('tearDownClass',i,group['teardown'] and not group['skipped'],not blocked and not group['skipped'])
    fixture('tearDownModule',None,job['fixtures']['module_teardown'],not module_blocked)
    if cursor!=len(events) or test_index!=len(started) or any(indices[k]!=len(result[k]) for k in keys):reject()


def validate_worker(job,value):
    if not isinstance(value,dict) or set(value)!={'module','source_hash','collected_ids','started_ids','events','fixture_dispositions','result','runner_log','pid','elapsed_seconds'}:
        raise RuntimeError('malformed worker result: '+job['module'])
    if value['module']!=job['module'] or value['source_hash']!=job['source_hash'] or value['collected_ids']!=job['ids']:
        raise RuntimeError('worker result names a different inventory: '+job['module'])
    result=value['result']
    fields={'successful','tests_run','failure_traces','error_traces','skips','expected_failures','unexpected_successes'}
    if (not isinstance(result,dict) or set(result)!=fields or type(result['successful']) is not bool
            or type(result['tests_run']) is not int
            or any(not isinstance(result[key],list) for key in fields-{'successful','tests_run'})
            or not isinstance(value['runner_log'],str) or type(value['pid']) is not int or value['pid']<=0
            or type(value['elapsed_seconds']) not in (int,float) or value['elapsed_seconds']<0):
        raise RuntimeError('invalid worker counts/outcomes: '+job['module'])
    try:finite=math.isfinite(value['elapsed_seconds'])
    except OverflowError:finite=False
    if not finite:raise RuntimeError('invalid worker elapsed time: '+job['module'])
    validate_outcomes(job,value)
    if result['tests_run']!=len(value['started_ids']):
        raise RuntimeError('invalid worker test count: '+job['module'])
    if result['successful']!=not_failed(result):
        raise RuntimeError('worker success disagrees with its outcomes: '+job['module'])
    if value['fixture_dispositions']!=fixture_accounting(job,value['events']):
        raise RuntimeError('unsubstantiated fixture disposition: '+job['module'])
    return value


def not_failed(result):
    return not (result['failure_traces'] or result['error_traces'] or result['unexpected_successes'])


def worker_exited(child):
    """Whether an owned worker has exited, whoever reaped it: its exit code is known or its sentinel is ready. A Process
    the executor already closed (its sentinel raises ValueError) has exited (task 27h round 1)."""
    from multiprocessing.connection import wait as ready
    try:
        return child.exitcode is not None or bool(ready([child.sentinel],0))
    except ValueError:
        return True


def execute(suite,loader,*,failfast=False):
    jobs=loader.jobs
    reasons=list(loader.serial_reasons)
    names=[job['module'] for job in jobs]
    if len(set(names))!=len(names):reasons.append('repeated module selections retain serial fixture ordering')
    if failfast:reasons.append('explicit failfast')
    if len(jobs)<2:reasons.append('fewer than two module jobs')
    if reasons:
        # Do not iterate a custom suite to predict its execution: even an empty
        # suite may have dynamic selection or iterator/run effects. Preserve the
        # original serial runner and report unavailable static inventory honestly.
        custom=any(reason.startswith('custom') for reason in reasons)
        planned=None if custom else [name for job in jobs for name in job['ids']]
        result=unittest.TextTestRunner(verbosity=2,failfast=failfast,resultclass=ObservedResult).run(suite)
        value=result_value(result)
        return value,{'strategy':'serial','workers':0,'complete':planned is not None and result.started_ids==planned,
            'planned_occurrences':None if planned is None else len(planned),'started_occurrences':result.testsRun,
            'plan_hash':None if planned is None else identity(planned),'execution_hash':identity(result.started_ids) if result.identities_available else None,
            'worker_errors':[],'serial_reasons':reasons,'module_counts':[]}
    cases=list(leaves(suite))
    if any(not callable(getattr(test,'id',None)) for test in cases):
        loader.serial_reasons.append('custom suite inventory requires original serial execution')
        return execute(suite,loader,failfast=failfast)
    planned=[test.id() for test in cases]
    expected=[case for job in jobs for case in job['ids']]
    if expected!=planned:
        # A discovery shape not represented by the jobs must not be repartitioned.
        loader.serial_reasons.append('suite order differs from module job sequence')
        return execute(suite,loader,failfast=failfast)
    values={};errors=[];invalid={};fallbacks=[]
    # Spawn avoids inheriting unrelated modules, locks, fixtures or test state.
    pool=ProcessPoolExecutor(max_workers=2,mp_context=multiprocessing.get_context('spawn'))
    futures={};cancelled=False;owned=[]
    try:
        for index,job in enumerate(jobs):
            try:futures[pool.submit(run_module,job)]=index
            except Exception as exc:
                errors.append({'module':job['module'],'reason':type(exc).__name__+': '+str(exc)})
        for future in as_completed(futures):
            index=futures[future];job=jobs[index]
            try:returned=future.result()
            except Exception as exc:
                errors.append({'module':job['module'],'reason':type(exc).__name__+': '+str(exc)})
                continue
            try:values[index]=validate_worker(job,returned)
            except RuntimeError as exc:invalid[index]=str(exc)
    except KeyboardInterrupt as exc:
        cancelled=True
        errors.append({'module':'<coordinator>','reason':type(exc).__name__+': '+str(exc)})
        # Capture only Process objects created by this executor, never a process
        # search or a process group that might contain unrelated children.
        children=list((getattr(pool,'_processes',None) or {}).values())
        for future in futures:future.cancel()
        # The executor's manager thread may reap a worker first; is_alive() then stays True (its poll gets ECHILD).
        # A worker has exited once its sentinel is ready, whoever reaped it, and an exited worker is never signalled:
        # its PID may already belong to another process.
        from multiprocessing.connection import wait as ready
        exited=worker_exited
        def settle(seconds):
            deadline=time.monotonic()+seconds
            while True:
                waiting=[child.sentinel for child in children if not exited(child)]  # exited() covers a closed one
                remaining=deadline-time.monotonic()
                if not waiting or remaining<=0:return
                ready(waiting,remaining)
        for child in children:
            if not exited(child):child.terminate()
        settle(2)
        for child in children:
            if not exited(child):child.kill()
        settle(1)
        for child in children:
            owned.append({'pid':child.pid,'exit_code':child.exitcode,'stopped':exited(child)})
        # Preserve results already available at cancellation; never wait for or
        # fabricate a missing occurrence, and never reinterpret cancellation.
        for future,index in futures.items():
            if index in values or not future.done() or future.cancelled():continue
            try:values[index]=validate_worker(jobs[index],future.result())
            except BaseException as failure:
                errors.append({'module':jobs[index]['module'],'reason':type(failure).__name__+': '+str(failure)})
    finally:
        pool.shutdown(wait=not cancelled,cancel_futures=cancelled)
    # Only completed, rejected advisory data is recoverable. Missing results,
    # worker exceptions and cancellation remain uncertain and never run again.
    if invalid and not cancelled and not errors:
        offset=0
        for index,job in enumerate(jobs):
            selected=cases[offset:offset+len(job['ids'])];offset+=len(job['ids'])
            if index not in invalid:continue
            try:
                module=sys.modules[job['module']]
                if (Path(module.__file__).resolve()!=Path(job['source'])
                    or hashlib.sha256(Path(job['source']).read_bytes()).hexdigest()!=job['source_hash']
                    or [case.id() for case in selected]!=job['ids']
                    or fixture_plan(module,selected)!=job['fixtures']):
                    raise RuntimeError('parent inputs changed before serial fallback')
                value=run_cases(job,unittest.TestSuite(selected),selected)
                values[index]=value
                fallbacks.append({'module':job['module'],'reason':invalid[index],'parent_pid':os.getpid()})
            except KeyboardInterrupt as exc:
                cancelled=True
                errors.append({'module':'<coordinator>','reason':type(exc).__name__+': '+str(exc)})
                break
            except Exception as exc:
                errors.append({'module':job['module'],'reason':type(exc).__name__+': '+str(exc)})
    else:
        errors.extend({'module':jobs[index]['module'],'reason':reason} for index,reason in invalid.items())
    merged={'successful':not errors,'tests_run':0,'failure_traces':[],'error_traces':[],
        'skips':[],'expected_failures':[],'unexpected_successes':[]}
    observed=[];accounted=[];counts=[]
    for index,job in enumerate(jobs):
        value=values.get(index)
        if value is None:
            counts.append({'module':job['module'],'planned':len(job['ids']),'started':0,
                'plan_hash':identity(job['ids']),'execution_hash':None,'complete':False})
            continue
        sys.stderr.write(value['runner_log'])
        part=value['result'];merged['tests_run']+=part['tests_run']
        merged['successful']=merged['successful'] and part['successful']
        for key in ('failure_traces','error_traces','skips','expected_failures','unexpected_successes'):
            merged[key].extend(part[key])
        observed.extend(value['started_ids'])
        accounted.extend(job['ids'])
        counts.append({'module':job['module'],'planned':len(job['ids']),'started':len(value['started_ids']),
            'plan_hash':identity(job['ids']),'execution_hash':identity(value['started_ids']),
            'complete':True,'fixture_dispositions':value['fixture_dispositions'],
            'pid':value['pid'],'elapsed_seconds':value['elapsed_seconds']})
    complete=not errors and accounted==planned
    merged['successful']=merged['successful'] and complete
    return merged,{'strategy':'parallel-modules','workers':2,'complete':complete,
        'planned_occurrences':len(planned),'started_occurrences':len(observed),
        'plan_hash':identity(planned),'execution_hash':identity(observed),
        'accounted_hash':identity(accounted),
        'worker_errors':errors,'module_counts':counts,'fallbacks':fallbacks,
        **({'cancelled':True,'owned_workers':owned} if cancelled else {})}
