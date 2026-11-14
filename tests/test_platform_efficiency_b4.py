"""B4 draft diagnostics; no proof."""
import contextlib, copy, importlib, io, os, unittest, uuid
from unittest import mock








import test_platform_efficiency_b2 as fixtures

workers = fixtures.workers


def corrupt_worker(job):
    value = workers.run_module(job)
    if job['module'].endswith('_victim'):
        value['collected_ids'] = ['foreign.Case.test_other']
    return value


class PlatformB4Tests(unittest.TestCase):
    temporary = fixtures.PlatformB2Tests.temporary
    module = fixtures.PlatformB2Tests.module
    validate_error = fixtures.PlatformB2Tests.validate_error

    def test_fixture_order_rejects_later_setup_before_earlier_teardown(self):
        body = '''import unittest
class A(unittest.TestCase):
 def test_owned(self): pass
 @classmethod
 def tearDownClass(cls): raise unittest.SkipTest("A teardown")
class B(unittest.TestCase):
 @classmethod
 def setUpClass(cls): raise unittest.SkipTest("B setup")
 def test_owned(self): pass
'''
        root, name, loader, suite = self.module(body)
        job = loader.jobs[0]
        value = workers.run_module(job)
        self.assertIsNone(self.validate_error(job, value))
        slots = [i for i,e in enumerate(value['events']) if e['kind'] == 'skips']
        self.assertEqual(len(slots), 2)
        forged = copy.deepcopy(value)
        forged['result']['skips'].reverse()
        first, last = slots
        forged['events'][first], forged['events'][last] = forged['events'][last], forged['events'][first]
        forged['events'][first]['index'], forged['events'][last]['index'] = 0, 1
        self.assertIsInstance(self.validate_error(job, forged), RuntimeError, 'A later class setup cannot precede an earlier class teardown.')

    def test_same_qualified_name_keeps_real_class_boundaries(self):
        for genuine in (True, False):
            with self.subTest(genuine=genuine):
                body = '''import unittest
def make(teardown):
 class Case(unittest.TestCase):
  def test_owned(self): pass
 Case.tearDownClass=teardown
 return Case
def finish(cls): ''' + ('raise unittest.SkipTest("A teardown")' if genuine else 'pass') + '''
A=make(classmethod(finish))
B=make(None)
'''
                root, name, loader, suite = self.module(body)
                job = loader.jobs[0]
                value = workers.run_module(job)
                if genuine:
                    self.assertIsNone(self.validate_error(job, value), 'The first real class teardown must retain its own boundary.')
                    self.assertEqual(len(value['result']['skips']), 1)
                else:
                    cls = importlib.import_module(name).B
                    label = 'tearDownClass (' + cls.__module__ + '.' + cls.__qualname__ + ')'
                    value['result']['skips'].append({'id': label, 'reason': 'invented B teardown'})
                    value['events'].append({'kind': 'skips', 'index': 0, 'id': label, 'test': None,
                        'subtest': False, 'phase': 'tearDownClass',
                        'group': len(job['fixtures']['groups'])-1, 'origin': 'callback'})
                    self.assertIsInstance(self.validate_error(job, value), RuntimeError, 'A class sharing a label cannot borrow another class callback.')

    def test_invalid_return_is_replaced_once_by_parent_serial_outcome(self):
        for corrupt in (False, True):
            with self.subTest(corrupt=corrupt):
                root = self.temporary()
                prefix = 'test_b4_' + uuid.uuid4().hex
                names = [prefix+'_healthy', prefix+'_victim']
                for name in names:
                    body = ('import unittest,os\nfrom pathlib import Path\nclass Case(unittest.TestCase):\n'
                        ' def test_owned(self):\n  p=Path('+repr(str(root/(name+'.pids')))+')\n'
                        '  p.write_text((p.read_text() if p.exists() else "")+str(os.getpid())+"\\n")\n')
                    (root/(name+'.py')).write_text(body)
                loader = workers.PlanningLoader()
                suite = loader.discover(str(root))
                patch = mock.patch.object(workers, 'run_module', corrupt_worker) if corrupt else contextlib.nullcontext()
                with patch, contextlib.redirect_stderr(io.StringIO()):
                    result, metadata = workers.execute(suite, loader)
                self.assertTrue(result['successful'], 'Invalid advisory data must be replaced by the actual parent serial outcome.')
                self.assertEqual(result['tests_run'], 2)
                self.assertTrue(metadata['complete'])
                self.assertFalse(metadata['worker_errors'])
                pids = [[int(x) for x in (root/(n+'.pids')).read_text().splitlines()] for n in names]
                self.assertEqual(len(pids[0]), 1)
                self.assertNotEqual(pids[0][0], os.getpid())
                self.assertEqual(len(pids[1]), 2 if corrupt else 1)
                self.assertNotEqual(pids[1][0], os.getpid())
                fallbacks = metadata.get('fallbacks', [])
                if corrupt:
                    self.assertEqual(pids[1][1], os.getpid())
                    self.assertEqual(len(fallbacks), 1)
                    self.assertEqual(fallbacks[0]['module'], names[1])
                    self.assertEqual(fallbacks[0]['parent_pid'], os.getpid())
                    self.assertTrue(fallbacks[0]['reason'])
                else:
                    self.assertEqual(fallbacks, [])


    def test_consistency_gaps(self):
     for gap in ('group', 'duplicate', 'terminal', 'phase', 'decorator', 'setup', 'late-terminal', 'subtest-decorator', 'subtest-terminal'):
      with self.subTest(gap=gap):
       if gap == 'group':
        body = 'import unittest\ndef make(kind):\n class C(unittest.TestCase):\n  @classmethod\n  def setUpClass(cls):\n   if kind: raise unittest.SkipTest("skip")\n   raise ValueError("error")\n  def test_x(self): pass\n return C\nA=make(True)\nB=make(False)\n'
       else:
        body = 'import unittest\nclass C(unittest.TestCase):\n' + (' @unittest.expectedFailure\n' if gap == 'terminal' else '') + ' def test_x(self): self.fail("owned")\n'
       _, _, loader, _ = self.module(body)
       job = loader.jobs[0]; value = workers.run_module(job)

       if gap == 'group':
        self.assertEqual([d['outcome'] for d in value['fixture_dispositions']], ['fixture-skip', 'fixture-error'])
        self.assertIsNone(self.validate_error(job, value))
        value['fixture_dispositions'][0]['outcome'] = 'fixture-error'
       else:
        key = 'expected_failures' if gap == 'terminal' else 'failure_traces'
        pos = next(i for i,e in enumerate(value['events']) if e['kind'] == key)
        event = copy.deepcopy(value['events'][pos])
        if gap.startswith('subtest-'):
         e = value['events'][pos]; label = job['ids'][0]+' (n=1)'
         value['result'][key][0]['id'] = label
         e.update(id=label, subtest=True, phase=gap[8:])
         if gap == 'subtest-terminal':
          value['result'].update(failure_traces=[], expected_failures=[label], successful=True)
          e.update(kind='expected_failures')
        elif gap == 'phase':
         value['events'][pos]['phase'] = 'unknown'
        else:
         if gap in ('terminal', 'late-terminal', 'subtest-decorator', 'subtest-terminal'):
          key = 'unexpected_successes'; value['result'][key].append(job['ids'][0])

          value['result']['successful'] = False
         else:
          value['result'][key].append(copy.deepcopy(value['result'][key][0]))
          if gap in ('decorator', 'setup'): value['events'][pos]['phase'] = gap
         event.update(kind=key, index=len(value['result'][key])-1, phase='terminal' if gap == 'late-terminal' else event['phase'])
         value['events'].insert(pos+1, event)
       self.assertIsInstance(self.validate_error(job, value), RuntimeError)


if __name__ == '__main__':
    unittest.main()
