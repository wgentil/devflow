"""B2 draft regressions against exact held Run B production; no workflow proof."""
import contextlib
import copy
import importlib
import io
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time
import unittest
import uuid

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
import platform_test_workers as workers


class PlatformB2Tests(unittest.TestCase):
    def temporary(self):
        return Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()

    def module(self, body):
        root = self.temporary()
        name = 'test_b2_' + uuid.uuid4().hex
        (root / (name + '.py')).write_text(body)
        loader = workers.PlanningLoader()
        suite = loader.discover(str(root))
        return root, name, loader, suite

    def validate_error(self, job, value):
        try:
            workers.validate_worker(job, value)
        except Exception as exc:
            return exc
        return None

    def test_multiple_lifecycle_outcomes_are_preserved(self):
        bodies = [
            'import unittest\nclass Case(unittest.TestCase):\n def test_owned(self): self.fail("body retained")\n def tearDown(self): raise ValueError("teardown retained")\n',
            'import unittest\nclass Case(unittest.TestCase):\n def test_owned(self):\n  self.addCleanup(self.bad,"cleanup retained")\n  self.addCleanup(self.bad,"cleanup retained")\n def bad(self,message): raise ValueError(message)\n',
        ]
        for index, body in enumerate(bodies):
            with self.subTest(kind=index):
                root, name, loader, suite = self.module(body)
                job = loader.jobs[0]
                value = workers.run_module(job)
                self.assertIsNone(self.validate_error(job, value), 'Valid body/teardown/cleanup outcomes must survive worker validation.')
                serial = unittest.TextTestRunner(stream=io.StringIO(), verbosity=2).run(unittest.TestLoader().loadTestsFromModule(importlib.import_module(name)))
                self.assertEqual(value['result'], workers.result_value(serial))
                self.assertEqual(len(value['result']['error_traces']), index + 1)
                self.assertEqual(len(value['result']['failure_traces']), 1 - index)
                self.assertFalse(value['result']['successful'])

    def test_fixture_evidence_requires_actual_coherent_scopes(self):
        for fixture in ('absent', 'class', 'duplicate'):
            with self.subTest(fixture=fixture):
                body = 'import unittest\n'
                if fixture == 'duplicate':
                    body += 'def setUpModule(): raise unittest.SkipTest("owned skip")\n'
                body += 'class Case(unittest.TestCase):\n'
                if fixture == 'class':
                    body += ' @classmethod\n def setUpClass(cls): pass\n'
                body += ' def test_a(self): pass\n def test_b(self): pass\n'
                root, name, loader, suite = self.module(body)
                job = loader.jobs[0]
                value = workers.run_module(job)
                if fixture == 'duplicate':
                    value['result']['skips'].append(copy.deepcopy(value['result']['skips'][0]))
                else:
                    by = 'setUpModule (' + name + ')' if fixture == 'absent' else 'setUpClass (' + name + '.Case)'
                    removed = job['ids'] if fixture == 'absent' else job['ids'][1:]
                    value['started_ids'] = [] if fixture == 'absent' else job['ids'][:1]
                    value['result']['tests_run'] = len(value['started_ids'])
                    value['result']['skips'] = [{'id': by, 'reason': 'forged setup skip'}]
                    value['fixture_dispositions'] = [{'id': n, 'by': by, 'outcome': 'fixture-skip'} for n in removed]
                self.assertIsInstance(self.validate_error(job, coherent_fixture_claim(job, value, fixture)), RuntimeError, 'Nonexistent, contradictory or duplicated fixture evidence must refuse deliberately.')

    def test_custom_callable_serial_execution_requires_no_id(self):
        body = '''import unittest
class Runnable:
 def __call__(self,result):
  result.startTest(self)
  result.addSuccess(self)
  result.stopTest(self)
 def countTestCases(self): return 1
 def shortDescription(self): return None
 def __str__(self): return "owned callable"
def load_tests(loader,tests,pattern): return unittest.BaseTestSuite([Runnable()])
'''
        root, name, loader, suite = self.module(body)
        error = None
        try:
            with contextlib.redirect_stderr(io.StringIO()):
                result, metadata = workers.execute(suite, loader)
        except Exception as exc:
            error = exc
        self.assertIsNone(error, 'The genuine serial fallback must run a callable without TestCase.id().')
        self.assertTrue(result['successful'])
        self.assertEqual(result['tests_run'], 1)
        self.assertEqual(metadata['strategy'], 'serial')
        self.assertIs(metadata['complete'], False)
        self.assertIsNone(metadata['plan_hash'])

    def test_all_genuine_subtest_labels_keep_parent_relationships(self):
        body = '''import unittest
class Case(unittest.TestCase):
 def test_owned(self):
  with self.subTest(msg="owned message"): self.skipTest("message skip")
  with self.subTest(msg="owned message", n=1): self.fail("message parameter")
  with self.subTest(): self.fail("unlabelled")
  for n in (1,1):
   with self.subTest(n=n): self.fail("repeated")
'''
        root, name, loader, suite = self.module(body)
        job = loader.jobs[0]
        value = workers.run_module(job)
        self.assertIsNone(self.validate_error(job, value), 'Message-only, message/parameter, unlabelled and repeated-label subtests must remain valid.')
        serial = unittest.TextTestRunner(stream=io.StringIO(), verbosity=2).run(unittest.TestLoader().loadTestsFromModule(importlib.import_module(name)))
        self.assertEqual(value['result'], workers.result_value(serial))
        self.assertEqual(len(value['result']['skips']), 1)
        self.assertEqual(len(value['result']['failure_traces']), 4)

    def test_cancellation_keeps_completed_evidence_and_stops_queued_work(self):
        root = self.temporary()
        (root/'test_00_done.py').write_text('import unittest\nclass Case(unittest.TestCase):\n def test_done(self): self.fail("retained completed failure")\n')
        (root/'test_01_done.py').write_text('import unittest\nclass Case(unittest.TestCase):\n @unittest.skip("retained completed skip")\n def test_done(self): pass\n')
        for i in (2, 3):
            (root/('test_0'+str(i)+'_active.py')).write_text('import unittest,time,os\nfrom pathlib import Path\nclass Case(unittest.TestCase):\n def test_active(self):\n  Path('+repr(str(root/('active'+str(i))))+').write_text(str(os.getpid()))\n  time.sleep(20)\n')
        for i in (4, 5):
            (root/('test_0'+str(i)+'_queued.py')).write_text('import unittest\nfrom pathlib import Path\nclass Case(unittest.TestCase):\n def test_queued(self): Path('+repr(str(root/('queued'+str(i))))+').touch()\n')
        program = root/'control.py'
        answer = root/'answer.json'
        program.write_text('''import contextlib,io,json,subprocess,sys,time
from pathlib import Path
sys.path.insert(0,'''+repr(str(ROOT/'scripts'))+''')
import platform_test_workers as w
def main():
 root=Path('''+repr(str(root))+''');loader=w.PlanningLoader();suite=loader.discover(str(root))
 ready={}
 def interrupted(futures):
  fs=list(futures);end=time.monotonic()+8
  while not (fs[0].done() and fs[1].done() and all((root/('active'+str(i))).exists() for i in (2,3))) and time.monotonic()<end:time.sleep(.01)
  ready['completed']=fs[0].done() and fs[1].done()
  ready['active']=all((root/('active'+str(i))).exists() for i in (2,3))
  ready['queued_not_started']=all(not (root/('queued'+str(i))).exists() for i in (4,5))
  yield fs[0]
  raise KeyboardInterrupt('owned cancellation after one consumed and one available result')
 w.as_completed=interrupted
 unrelated=subprocess.Popen([sys.executable,'-c','import time;time.sleep(30)'])
 try:
  stream=io.StringIO();start=time.monotonic()
  with contextlib.redirect_stderr(stream):result,meta=w.execute(suite,loader)
  Path('''+repr(str(answer))+''').write_text(json.dumps({'result':result,'meta':meta,'ready':ready,'stderr':stream.getvalue(),'seconds':time.monotonic()-start,'unrelated_alive':unrelated.poll() is None}))
 finally:unrelated.terminate();unrelated.wait()
if __name__=='__main__':main()
''')
        child = subprocess.Popen([sys.executable, '-B', str(program)], stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=os.name!='nt')
        timed_out = False
        try:
            stdout, stderr = child.communicate(timeout=12)
        except subprocess.TimeoutExpired:
            timed_out = True
            if os.name != 'nt': os.killpg(child.pid, signal.SIGKILL)
            else: child.kill()
            stdout, stderr = child.communicate(timeout=5)
        self.assertFalse(timed_out, 'Owned cancellation must not wait for active sleeping tests.')
        self.assertEqual(child.returncode, 0, stderr.decode())
        value = json.loads(answer.read_text())
        self.assertTrue(all(value['ready'].values()), 'The fixture must have completed, active and queued work before interrupt.')
        self.assertEqual(value['result']['tests_run'], 2)
        self.assertEqual([x['id'] for x in value['result']['failure_traces']], ['test_00_done.Case.test_done'])
        self.assertEqual(value['result']['skips'], [{'id':'test_01_done.Case.test_done','reason':'retained completed skip'}])
        self.assertIn('retained completed failure', value['stderr'])
        self.assertIn('retained completed skip', value['stderr'])
        self.assertFalse(value['result']['successful'])
        self.assertFalse(value['meta']['complete'])
        self.assertTrue(value['meta']['cancelled'])
        self.assertEqual(value['meta']['started_occurrences'], 2)
        self.assertEqual(value['meta']['planned_occurrences'], 6)
        self.assertEqual([x['module'] for x in value['meta']['module_counts'] if x['complete']], ['test_00_done', 'test_01_done'])
        self.assertTrue(value['unrelated_alive'])
        self.assertLess(value['seconds'], 6)
        owned = value['meta']['owned_workers']
        self.assertEqual({x['pid'] for x in owned}, {int((root/('active'+str(i))).read_text()) for i in (2,3)})
        self.assertTrue(all(x['stopped'] for x in owned))
        self.assertTrue(value['meta']['worker_errors'])
        self.assertTrue(all(not (root/('queued'+str(i))).exists() for i in (4,5)))


def coherent_fixture_claim(job, value, variant):
    """A forged result and its callback ledger agree; parent authority must refuse."""
    if 'events' not in value:return value
    if variant=='duplicate':
        event=copy.deepcopy(next(e for e in value['events'] if e['kind']=='skips'))
        event['index']=1;value['events'].append(event)
        return value
    by=value['result']['skips'][0]['id']
    event={'kind':'skips','index':0,'id':by,'test':None,'subtest':False,
        'phase':'setUpModule' if variant=='absent' else 'setUpClass',
        'group':None if variant=='absent' else 0}
    if any('origin' in e for e in value['events']):event['origin']='callback'
    value['events']=[event]+[e for e in value['events']
        if type(e.get('test')) is int and e['test']<len(value['started_ids'])]
    return value


if __name__ == '__main__':
    unittest.main(verbosity=2)
