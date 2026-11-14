"""Additive PERF-6 regressions; original fixtures/targets remain byte-exact."""
import base64
import copy
import hashlib
import importlib
import io
import json
import os
from pathlib import Path
import signal
import stat
import subprocess
import sys
import time
import unittest
from unittest import mock
import zlib

import test_platform_efficiency as fixtures
import platform_test_workers as workers
from workflow_lib import hardening, protected_changes
from workflow_lib.store import WorkflowError


class PlatformRegressionTests(unittest.TestCase):
    temporary = fixtures.PlatformEfficiencyTests.temporary
    modules = fixtures.PlatformEfficiencyTests.modules
    cli_fixture = fixtures.PlatformEfficiencyTests.cli_fixture
    repository = fixtures.VerifiedBlobReuseTests.repository
    git = fixtures.VerifiedBlobReuseTests.git
    oracle = fixtures.VerifiedBlobReuseTests.oracle

    def test_empty_load_tests_and_custom_suites_force_serial(self):
        for custom in (False, True):
            with self.subTest(custom=custom):
                root=self.temporary();marker=root/'custom-ran'
                ordinary='import unittest\nclass Case(unittest.TestCase):\n def test_ok(self): pass\n'
                empty=('import unittest\nfrom pathlib import Path\n'
                    'class Empty(unittest.TestSuite):\n def run(self,result,debug=False):\n'
                    '  Path('+repr(str(marker))+').touch()\n  return super().run(result,debug)\n'
                    'def load_tests(loader,tests,pattern): return '+('Empty()' if custom else 'unittest.TestSuite()')+'\n')
                self.modules(root,[ordinary,ordinary,empty]);p,r=self.cli_fixture(root)
                self.assertEqual(p.returncode,0,p.stderr.decode());self.assertTrue(r['success'])
                self.assertEqual(r['metadata']['execution']['strategy'],'serial','Empty load_tests/custom suites must force genuine serial execution.')
                self.assertEqual(marker.exists(),custom)

    def test_nested_and_direct_base_test_suite_keep_serial_execution(self):
        for nested in (False,True):
            with self.subTest(nested=nested):
                root=self.temporary()
                ordinary='import unittest\nclass Case(unittest.TestCase):\n def test_ok(self): pass\n'
                special=ordinary+'def load_tests(loader,tests,pattern): return '+('unittest.TestSuite([unittest.BaseTestSuite([Case("test_ok")])])' if nested else 'unittest.BaseTestSuite([Case("test_ok")])')+'\n'
                self.modules(root,[ordinary,ordinary,special]);p,r=self.cli_fixture(root)
                self.assertEqual(p.returncode,0,'Unsupported suite must reach serial, not crash before fallback: '+p.stderr.decode())
                self.assertIsNotNone(r);self.assertTrue(r['success']);self.assertEqual(r['tests_run'],3)
                self.assertEqual(r['metadata']['execution']['strategy'],'serial')

    def valid_worker(self):
        root=self.temporary();self.modules(root,['import unittest\nclass Case(unittest.TestCase):\n def test_ok(self): pass\n'])
        loader=workers.PlanningLoader();loader.discover(str(root))
        job=loader.jobs[0];value=workers.run_module(job)
        self.assertEqual(workers.validate_worker(job,copy.deepcopy(value)),value)
        return job,value

    def refused(self,job,value):
        caught=None
        try:workers.validate_worker(job,value)
        except Exception as exc:caught=exc
        self.assertIsInstance(caught,RuntimeError,'Malformed worker evidence must have a deliberate fail-closed refusal, not acceptance or incidental indexing failure.')

    def test_every_outcome_list_validates_entry_shapes_and_identity(self):
        job,good=self.valid_worker()
        for key in ('failure_traces','error_traces','skips','expected_failures','unexpected_successes'):
            for bad in (None,{},17,'foreign.Case.test_forged'):
                with self.subTest(key=key,bad=bad):
                    v=copy.deepcopy(good);v['result'][key]=[bad]
                    v['result']['successful']=key not in ('failure_traces','error_traces','unexpected_successes');self.refused(job,v)
        for key in ('failure_traces','error_traces'):
            for row in ({'id':job['ids'][0],'traceback':3,'truncated':False},{'id':job['ids'][0],'traceback':'x','truncated':0}):
                v=copy.deepcopy(good);v['result'][key]=[row];v['result']['successful']=False;self.refused(job,v)
        for field,bad in (('elapsed_seconds',float('nan')),('elapsed_seconds',True),('started_ids',[{}])):
            v=copy.deepcopy(good);v[field]=bad;self.refused(job,v)

    def test_outcome_occurrences_fixtures_and_subtests_cannot_be_forged(self):
        job,good=self.valid_worker();name=job['ids'][0]
        badrows=[('expected_failures',['foreign.Case.test_forged']),('unexpected_successes',[name,name]),
            ('failure_traces',[{'id':name,'traceback':'x','truncated':False}]*2),
            ('failure_traces',[{'id':'foreign.Case.test_forged (n=1)','traceback':'x','truncated':False}]),
            ('skips',[{'id':'setUpClass (foreign.Case)','reason':'not this class'}]),
            ('skips',[{'id':name,'reason':None}])]
        for key,rows in badrows:
            with self.subTest(key=key,rows=rows):
                v=copy.deepcopy(good);v['result'][key]=rows;v['result']['successful']=key not in ('failure_traces','error_traces','unexpected_successes');self.refused(job,v)
        v=copy.deepcopy(good);v['started_ids']=[];v['result']['tests_run']=0;v['result']['successful']=False
        v['result']['error_traces']=[{'id':'setUpClass (foreign.Case)','traceback':'x','truncated':False}]
        v['fixture_dispositions']=[{'id':name,'by':'setUpClass (foreign.Case)','outcome':'fixture-error'}];self.refused(job,v)

    def test_cancellation_stops_only_owned_workers_and_keeps_available_evidence(self):
        root=self.temporary();self.modules(root,['import unittest,time,os\nfrom pathlib import Path\nclass Case(unittest.TestCase):\n def test_slow(self):\n  Path('+repr(str(root/str(i)))+').write_text(str(os.getpid()))\n  time.sleep(20)\n' for i in range(2)])
        program=root/'control.py';answer=root/'answer.json'
        program.write_text('''import json,subprocess,sys,time,unittest
from pathlib import Path
sys.path.insert(0,'''+repr(str(fixtures.ROOT/'scripts'))+''')
import platform_test_workers as w
def main():
 root=Path('''+repr(str(root))+'''); loader=w.PlanningLoader();suite=loader.discover(str(root))
 real=w.as_completed
 def interrupted(futures):
  end=time.monotonic()+4
  while not all((root/str(i)).exists() for i in range(2)) and time.monotonic()<end:time.sleep(.01)
  raise KeyboardInterrupt('owned cancellation')
 w.as_completed=interrupted
 other=subprocess.Popen([sys.executable,'-c','import time;time.sleep(30)'])
 try:
  start=time.monotonic();result,meta=w.execute(suite,loader)
  Path('''+repr(str(answer))+''').write_text(json.dumps({'result':result,'meta':meta,'seconds':time.monotonic()-start,'unrelated_alive':other.poll() is None}))
 finally:other.terminate();other.wait()
if __name__=='__main__':main()
''')
        child=subprocess.Popen([sys.executable,'-B',str(program)],stdout=subprocess.PIPE,stderr=subprocess.PIPE,start_new_session=os.name!='nt')
        self.addCleanup(lambda: child.poll() is None and child.kill())
        timed_out=False
        try:stdout,stderr=child.communicate(timeout=7)
        except subprocess.TimeoutExpired:
            timed_out=True
            if os.name!='nt':os.killpg(child.pid,signal.SIGKILL)
            else:child.kill()
            stdout,stderr=child.communicate(timeout=5)
        self.assertFalse(timed_out,'Cancellation waited for the20-second jobs instead of bounded owned-worker cleanup.')
        self.assertEqual(child.returncode,0,stderr.decode());self.assertTrue(answer.exists())
        v=json.loads(answer.read_text());self.assertFalse(v['result']['successful']);self.assertIs(v['meta'].get('cancelled'),True)
        self.assertTrue(v['unrelated_alive']);self.assertLess(v['seconds'],6)
        owned=v['meta'].get('owned_workers',[]);self.assertEqual({x['pid'] for x in owned},{int((root/str(i)).read_text()) for i in range(2)})
        self.assertTrue(all(x['stopped'] for x in owned));self.assertTrue(v['meta']['worker_errors'])

    def test_fixture_error_and_fixture_skip_dispositions_keep_all_occurrences(self):
        for kind in ('error','skip'):
            root=self.temporary();raiseit='raise RuntimeError("fixture failed")' if kind=='error' else 'raise unittest.SkipTest("fixture skipped")'
            self.modules(root,['import unittest\ndef setUpModule(): '+raiseit+'\nclass Case(unittest.TestCase):\n def test_one(self): pass\n def test_two(self): pass\n','import unittest\nclass Other(unittest.TestCase):\n def test_ok(self): pass\n'])
            p,r=self.cli_fixture(root);self.assertIsNotNone(r,p.stderr.decode());self.assertEqual(p.returncode,1 if kind=='error' else 0)
            e=r['metadata']['execution'];self.assertTrue(e['complete']);self.assertEqual(e['planned_occurrences'],3);self.assertEqual(e['started_occurrences'],1)
            rows=[x for m in e['module_counts'] for x in m.get('fixture_dispositions',[])];self.assertEqual(len(rows),2)
            self.assertEqual({x['outcome'] for x in rows},{'fixture-'+kind})

    def test_worker_locale_encoding_and_flags_are_measured_in_workers(self):
        root=self.temporary()
        self.modules(root,['import unittest,os,sys,json,locale,time\nfrom pathlib import Path\nclass Case(unittest.TestCase):\n def test_owned(self):\n  root=Path('+repr(str(root))+')\n  (root/'+repr(str(i)+'.json')+').write_text(json.dumps({"pid":os.getpid(),"utf8":sys.flags.utf8_mode,"no_bytecode":sys.flags.dont_write_bytecode,"encoding":locale.getpreferredencoding(False),"cwd":str(Path.cwd()),"executable":sys.executable}))\n  end=time.monotonic()+2\n  while not (root/'+repr(str(1-i)+'.json')+').exists() and time.monotonic()<end:time.sleep(.01)\n' for i in range(2)])
        env={**os.environ,'PYTHONUTF8':'1','PYTHONIOENCODING':'utf-8'}
        p=subprocess.run([sys.executable,'-B',str(fixtures.ROOT/'scripts/run_platform_tests.py'),'--start-dir',str(root),'--output',str(root/'r.json')],capture_output=True,timeout=30,env=env)
        self.assertEqual(p.returncode,0,p.stderr.decode());rows=[json.loads((root/(str(i)+'.json')).read_text()) for i in range(2)]
        self.assertEqual(len({x['pid'] for x in rows}),2)
        for x in rows:self.assertEqual((x['utf8'],x['no_bytecode']),(1,1));self.assertEqual(x['encoding'].lower(),'utf-8');self.assertEqual(x['cwd'],str(Path.cwd()));self.assertEqual(x['executable'],sys.executable)

    def test_zero_and_unsupported_object_ids_keep_the_uncached_contract(self):
        repo=self.repository();oid=self.git(repo,'rev-parse','HEAD:a.txt').stdout.strip();real=protected_changes._git
        for replacement in (b'0'*40,b'f'*42):
            calls=[]
            def fake(repo,*args):
                if args[:2]==('cat-file','blob'):calls.append(args[2]);return b'same immutable preimage\n'
                return real(repo,*args).replace(oid,replacement)
            oracle=self.oracle();oracle._git=fake
            expected=oracle.snapshot_protected(repo,{'paths':['a.txt','b.txt']});calls.clear()
            with mock.patch.object(protected_changes,'_git',side_effect=fake):actual=protected_changes.snapshot_protected(repo,{'paths':['a.txt','b.txt']})
            self.assertEqual(actual,expected);self.assertEqual(len(calls),0 if set(replacement)=={48} else 4)

    def test_same_capture_object_removal_and_replacement_boundary_is_explicit(self):
        repo=self.repository();oid=self.git(repo,'rev-parse','HEAD:a.txt').stdout.decode().strip();obj=repo/'.git/objects'/oid[:2]/oid[2:];original=obj.read_bytes();real=protected_changes._git
        original_bytes=b'same immutable preimage\n';different=b'replaced object bytes\n'
        mode=obj.stat().st_mode
        os.chmod(obj,mode | stat.S_IWUSR)
        try:
            for remove in (True,False):
                def interfere(repo,*args):
                    if args==('ls-files','--stage','-z','--','b.txt'):
                        if remove:obj.unlink()
                        else:
                            os.chmod(obj,mode | stat.S_IWUSR)
                            obj.write_bytes(zlib.compress(b'blob '+str(len(different)).encode()+b'\0'+different))
                    return real(repo,*args)
                obj.write_bytes(original);os.chmod(obj,mode | stat.S_IWUSR)
                with mock.patch.object(protected_changes,'_git',side_effect=interfere):cached=protected_changes.snapshot_protected(repo,{'paths':['a.txt','b.txt']})
                self.assertEqual(base64.b64decode(cached['entries']['b.txt']['index_preimages'][0]['content_base64']),original_bytes)
                obj.write_bytes(original);os.chmod(obj,mode | stat.S_IWUSR);oracle=self.oracle();oracle._git=interfere
                if remove:
                    with self.assertRaises(WorkflowError) as error:oracle.snapshot_protected(repo,{'paths':['a.txt','b.txt']})
                    self.assertEqual(error.exception.code,'PROTECTION_OBSERVATION_FAILED')
                else:self.assertNotEqual(oracle.snapshot_protected(repo,{'paths':['a.txt','b.txt']}),cached)
        finally:
            if obj.exists():os.chmod(obj,mode | stat.S_IWUSR)
            obj.write_bytes(original)
            os.chmod(obj,mode)

    def test_partial_output_without_artifact_store_keeps_exact_bytes(self):
        repo=self.repository();cmd=[sys.executable,'-c','pass'];real=subprocess.run
        for error in (subprocess.TimeoutExpired(cmd,900,output=b'\xff\r\n',stderr=b'\xfe\r\n'),OSError(13,'owned denied')):
            if isinstance(error,OSError):error.stdout=b'\xff\r\n';error.stderr=b'\xfe\r\n'
            def fake(argv,**kw):
                if argv==cmd:raise error
                return real(argv,**kw)
            with mock.patch.object(hardening.subprocess,'run',side_effect=fake):v=hardening.verify_gate(repo,'owned','owned',cmd)
            self.assertFalse(v['passed']);self.assertEqual(base64.b64decode(v['stdout_base64']),b'\xff\r\n');self.assertEqual(base64.b64decode(v['stderr_base64']),b'\xfe\r\n')
            self.assertEqual(v['output_hash'],hashlib.sha256(b'\xff\r\n\xfe\r\n').hexdigest())
