"""B3 additive worker regressions; inherited targets remain byte-identical."""
import copy
import unittest
import test_platform_efficiency_b2 as b2

workers = b2.workers


class PlatformB3Tests(unittest.TestCase):
    temporary = b2.PlatformB2Tests.temporary
    module = b2.PlatformB2Tests.module
    validate_error = b2.PlatformB2Tests.validate_error

    def test_mutable_subtest_identity_is_captured_at_outcome(self):
        body = '''import unittest
class Label:
 def __init__(self): self.value="before"
 def __str__(self): return self.value
class Case(unittest.TestCase):
 def test_owned(self):
  for kind in ("skip","failure","error"):
   label=Label();values=[]
   with self.subTest(msg=label,values=values,kind=kind):
    if kind=="skip": self.skipTest("retained skip")
    if kind=="failure": self.fail("retained failure")
    raise ValueError("retained error")
   label.value="after";values.append("after")
'''
        root, name, loader, suite = self.module(body)
        job = loader.jobs[0]
        value = workers.run_module(job)
        self.assertIsNone(self.validate_error(job, value), 'Later label mutation must not invalidate a genuine outcome.')
        for key in ('skips', 'failure_traces', 'error_traces'):
            self.assertEqual(len(value['result'][key]), 1)
            row = value['result'][key][0]
            event = next(e for e in value['events'] if e['kind'] == key)
            self.assertEqual(row['id'], event['id'])
            self.assertIn('[before]', row['id'])
            self.assertIn('values=[]', row['id'])
            self.assertNotIn('after', row['id'])
            forged = copy.deepcopy(value)
            forged['result'][key][0]['id'] += ' [foreign]'
            self.assertIsInstance(self.validate_error(job, forged), RuntimeError)
            forged = copy.deepcopy(value)
            forged['result'][key][0]['id'] = 'foreign.test (n=1)'
            next(e for e in forged['events'] if e['kind'] == key)['id'] = 'foreign.test (n=1)'
            self.assertIsInstance(self.validate_error(job, forged), RuntimeError)

    def test_teardown_disposition_requires_real_ordered_callback(self):
        for phase in ('tearDownModule', 'tearDownClass'):
            with self.subTest(forged=phase):
                body = 'import unittest\nclass Case(unittest.TestCase):\n tearDownClass=None\n def test_owned(self): pass\n'
                root, name, loader, suite = self.module(body)
                job = loader.jobs[0]
                value = workers.run_module(job)
                scope = phase + ' (' + name + ('.Case' if phase == 'tearDownClass' else '') + ')'
                value['result']['skips'].append({'id': scope, 'reason': 'fabricated teardown'})
                value['events'].append({'kind': 'skips', 'index': 0, 'id': scope, 'test': None,
                    'subtest': False, 'phase': phase, 'group': 0 if phase == 'tearDownClass' else None,
                    'origin': 'callback'})
                self.assertIsInstance(self.validate_error(job, value), RuntimeError, 'An absent teardown callback cannot supply a disposition.')
        for fixture in ('module', 'class', 'module-cleanup', 'class-cleanup'):
            with self.subTest(genuine=fixture):
                body = 'import unittest\ndef skipped(): raise unittest.SkipTest("retained cleanup")\n'
                if fixture == 'module': body += 'def tearDownModule(): skipped()\n'
                body += 'class Case(unittest.TestCase):\n'
                if fixture == 'class': body += ' @classmethod\n def tearDownClass(cls): skipped()\n'
                if fixture == 'class-cleanup': body += ' @classmethod\n def setUpClass(cls): cls.addClassCleanup(skipped)\n'
                body += ' def test_owned(self):\n'
                body += '  unittest.addModuleCleanup(skipped)\n' if fixture == 'module-cleanup' else '  pass\n'
                root, name, loader, suite = self.module(body)
                job = loader.jobs[0]
                value = workers.run_module(job)
                self.assertIsNone(self.validate_error(job, value), 'Real callbacks and dynamic cleanups must remain valid.')
                self.assertEqual(len(value['result']['skips']), 1)
                if fixture == 'module':
                    forged = copy.deepcopy(value)
                    forged['events'].insert(0, forged['events'].pop())
                    self.assertIsInstance(self.validate_error(job, forged), RuntimeError)


if __name__ == '__main__':
    unittest.main()
