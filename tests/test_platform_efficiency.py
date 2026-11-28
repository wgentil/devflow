"""PERF-6 independent fixtures; no real target or corpus is reduced."""
import base64
import contextlib
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import types
import unittest
from unittest import mock
import uuid

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'scripts'),str(ROOT/'skills/workflow/scripts')]
import run_platform_tests as platform_runner
from workflow_lib import protected_changes
from workflow_lib.document_units import digest
from workflow_lib.store import WorkflowError


class PlatformEfficiencyTests(unittest.TestCase):
    def temporary(self):
        return Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()

    def modules(self,root,bodies):
        names=[]
        for body in bodies:
            name='test_perf6_'+uuid.uuid4().hex
            (root/(name+'.py')).write_text(body,encoding='utf-8')
            names.append(name)
        return names

    def run_fixture(self,root,*,failfast=False,patterns=None):
        with contextlib.redirect_stderr(io.StringIO()):
            return platform_runner.run_suite(root,patterns or ['test_*.py'],root/'result.json',failfast=failfast)

    def cli_fixture(self,root):
        process=subprocess.run([sys.executable,'-B',str(ROOT/'scripts/run_platform_tests.py'),
            '--start-dir',str(root),'--output',str(root/'result.json')],capture_output=True,timeout=40)
        path=root/'result.json'
        return process,json.loads(path.read_text()) if path.exists() else None

    def test_default_complete_suite_uses_two_isolated_workers(self):
        root=self.temporary()
        bodies=[]
        for index in (0,1):
            bodies.append('import unittest,os,time\nfrom pathlib import Path\n'
                'class Case(unittest.TestCase):\n def test_owned(self):\n'
                '  root=Path('+repr(str(root))+')\n'
                '  (root/'+repr(str(index)+'.ready')+').write_text(str(os.getpid()))\n'
                '  end=time.monotonic()+8\n'
                '  while not (root/'+repr(str(1-index)+'.ready')+').exists() and time.monotonic()<end: time.sleep(.01)\n')
        self.modules(root,bodies)
        report=self.run_fixture(root)
        self.assertTrue(report['success'],report)
        pids=[int((root/(str(i)+'.ready')).read_text()) for i in (0,1)]
        self.assertEqual(len(set(pids)),2,'Ordinary complete modules must use two independent workers.')
        self.assertNotIn(os.getpid(),pids,'The coordinator must not execute parallel test modules.')

    def test_parallel_manifest_and_outcomes_equal_serial(self):
        root=self.temporary()
        names=self.modules(root,[
            'import unittest\nclass Case(unittest.TestCase):\n def test_ok(self): self.assertEqual(2+2,4)\n def test_bad(self): self.fail("owned assertion")\n',
            'import unittest\nclass Case(unittest.TestCase):\n def test_error(self): raise ValueError("owned error")\n @unittest.skip("owned fixture skip")\n def test_skip(self): pass\n @unittest.expectedFailure\n def test_expected(self): self.fail("owned expected")\n @unittest.expectedFailure\n def test_unexpected(self): pass\n'])
        report=self.run_fixture(root)
        self.assertFalse(report['success'])
        self.assertEqual(report['tests_run'],6)
        self.assertEqual(report['failures'],[names[0]+'.Case.test_bad'])
        self.assertEqual(report['errors'],[names[1]+'.Case.test_error'])
        self.assertEqual(report['skips'],[{'id':names[1]+'.Case.test_skip','reason':'owned fixture skip'}])
        self.assertEqual(report['expected_failures'],[names[1]+'.Case.test_expected'])
        self.assertEqual(report['unexpected_successes'],[names[1]+'.Case.test_unexpected'])
        self.assertIn('owned assertion',report['failure_traces'][0]['traceback'])
        self.assertIn('owned error',report['error_traces'][0]['traceback'])

    def test_missing_worker_result_or_inventory_mismatch_fails_closed(self):
        # Deliberate disposable infrastructure faults, not real-suite mismatches.
        for fault in ('worker-exit','changed-collection'):
            with self.subTest(fault=fault):
                root=self.temporary()
                if fault=='worker-exit':
                    body='import unittest,os\nclass Case(unittest.TestCase):\n def test_owned(self): os._exit(7)\n'
                else:
                    body=('import unittest\nfrom pathlib import Path\n'
                        'marker=Path('+repr(str(root/'imported'))+')\nchanged=marker.exists()\nmarker.touch()\n'
                        'class Case(unittest.TestCase):\n def test_owned(self): pass\n'
                        'if changed: Case.test_added=lambda self: None\n')
                self.modules(root,[body,'import unittest\nclass Case(unittest.TestCase):\n def test_other(self): pass\n'])
                process,report=self.cli_fixture(root)
                self.assertIsNotNone(report,'A failed worker must produce a failing complete coordinator report.')
                self.assertNotEqual(process.returncode,0)
                self.assertFalse(report['success'])
                execution=report['metadata'].get('execution',{})
                self.assertIs(execution.get('complete'),False)
                self.assertTrue(execution.get('worker_errors'),'Never manufacture a passed/skipped occurrence for missing execution.')

    def test_failfast_locale_and_custom_suite_keep_serial_contract(self):
        root=self.temporary();later=root/'later'
        names=self.modules(root,['import unittest\nfrom pathlib import Path\nclass Case(unittest.TestCase):\n def test_a_bad(self): self.fail("owned first")\n def test_b_later(self): Path('+repr(str(later))+').touch()\n'])
        report=self.run_fixture(root,failfast=True)
        self.assertFalse(report['success']);self.assertEqual(report['tests_run'],1)
        self.assertEqual(report['failures'],[names[0]+'.Case.test_a_bad']);self.assertFalse(later.exists())
        self.assertEqual(report['metadata']['utf8_mode'],sys.flags.utf8_mode)
        custom=self.temporary();marker=custom/'custom-run'
        self.modules(custom,['import unittest\nfrom pathlib import Path\n'
            'class Case(unittest.TestCase):\n def test_owned(self): pass\n'
            'class Suite(unittest.TestSuite):\n def run(self,result,debug=False):\n'
            '  Path('+repr(str(marker))+').write_text("retained custom suite")\n  return super().run(result,debug)\n'
            'def load_tests(loader,tests,pattern): return Suite([Case("test_owned")])\n'])
        report=self.run_fixture(custom)
        self.assertTrue(report['success']);self.assertEqual(report['tests_run'],1)
        self.assertEqual(marker.read_text(),'retained custom suite')

    def test_every_collection_occurrence_is_preserved(self):
        root=self.temporary();marker=root/'occurrences'
        names=self.modules(root,['import unittest\nfrom pathlib import Path\nclass Case(unittest.TestCase):\n def test_owned(self):\n  p=Path('+repr(str(marker))+')\n  p.write_text((p.read_text() if p.exists() else "")+"x")\n'])
        report=self.run_fixture(root,patterns=[names[0]+'.py',names[0]+'.py'])
        self.assertTrue(report['success']);self.assertEqual(report['tests_run'],2)
        self.assertEqual(marker.read_text(),'xx','Even identical collected IDs retain both occurrences.')

    def test_module_class_fixtures_subtests_and_later_failures_survive(self):
        root=self.temporary();log=root/'fixture-order'
        body=('import unittest\nfrom pathlib import Path\n'
            'def mark(s):\n p=Path('+repr(str(log))+')\n p.write_text((p.read_text() if p.exists() else "")+s+"\\n")\n'
            'def setUpModule(): mark("module-start")\ndef tearDownModule(): mark("module-end")\n'
            'class Case(unittest.TestCase):\n @classmethod\n def setUpClass(cls): mark("class-start")\n @classmethod\n def tearDownClass(cls): mark("class-end")\n'
            ' def test_a_subtests(self):\n  self.addCleanup(mark,"cleanup")\n  for n in (1,2):\n   with self.subTest(n=n): self.assertEqual(n,1)\n'
            ' def test_b_later(self): mark("later"); self.fail("later retained")\n')
        self.modules(root,[body,'import unittest\nclass Other(unittest.TestCase):\n def test_ok(self): pass\n'])
        report=self.run_fixture(root)
        self.assertFalse(report['success']);self.assertEqual(report['tests_run'],3)
        self.assertEqual(len(report['failures']),2)
        self.assertIn('(n=2)',report['failures'][0]);self.assertIn('later retained',report['failure_traces'][1]['traceback'])
        self.assertEqual(log.read_text().splitlines(),['module-start','class-start','cleanup','later','class-end','module-end'])


class VerifiedBlobReuseTests(unittest.TestCase):
    def git(self,repo,*args,input=None,check=True):
        return subprocess.run(['git','-c','user.name=PERF6 fixture','-c','user.email=perf6@example.invalid',*args],cwd=repo,input=input,capture_output=True,check=check)

    def repository(self,object_format=None):
        repo=Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        args=['init','-q']+(['--object-format='+object_format] if object_format else [])
        result=self.git(repo,*args,check=False)
        self.assertEqual(result.returncode,0,result.stderr)
        for name in ('a.txt','b.txt'):(repo/name).write_bytes(b'same immutable preimage\n')
        (repo/'empty').write_bytes(b'')
        self.git(repo,'add','.');self.git(repo,'commit','-qm','owned original bytes')
        return repo

    def oracle(self):
        # Vendored byte-exact copy (git blob 133545f17d7ae609669faa5de4e91506f0fb9a1f): no git history needed.
        raw=(ROOT/'tests/fixtures/protected_changes_uncached_baseline.py.txt').read_bytes()
        self.assertEqual(hashlib.sha256(raw).hexdigest(),'8b92d69f003497c6448a38b4eaa96c68416f83b690e240328eab1b0e7c95ba77')
        module=types.ModuleType('workflow_lib._perf6_uncached_baseline');module.__package__='workflow_lib'
        exec(compile(raw,'<approved-admission-uncached-protection>','exec'),module.__dict__)
        return module

    def parity(self,repo,paths):
        inventory={'paths':paths,'governing_digest':'owned fixture'}
        expected=self.oracle().snapshot_protected(repo,inventory)
        actual=protected_changes.snapshot_protected(repo,inventory)
        self.assertEqual(actual,expected)
        self.assertEqual(digest(actual),digest(expected))
        return actual

    def test_each_verified_blob_is_fetched_once_per_capture(self):
        repo=self.repository();real=protected_changes._git;calls=[]
        def observe(repo,*args):
            if args[:2]==('cat-file','blob'):calls.append(args[2])
            return real(repo,*args)
        with mock.patch.object(protected_changes,'_git',side_effect=observe):
            protected_changes.snapshot_protected(repo,{'paths':['a.txt','b.txt']})
        self.assertEqual(len(set(calls)),1)
        self.assertEqual(len(calls),1,'One verified immutable OID should require one fetch in this capture.')

    def test_complete_real_git_snapshots_and_hashes_match_uncached(self):
        repo=self.repository();self.parity(repo,['a.txt','b.txt','empty','missing'])
        (repo/'a.txt').write_bytes(b'staged bytes\n');self.git(repo,'add','a.txt')
        (repo/'a.txt').write_bytes(b'working bytes\n');(repo/'b.txt').unlink()
        self.parity(repo,['a.txt','b.txt','empty','missing'])

    def test_reuse_keeps_live_path_index_head_and_confinement_checks(self):
        repo=self.repository();real=protected_changes._git;calls=[]
        def observe(repo,*args):calls.append(args);return real(repo,*args)
        with mock.patch.object(protected_changes,'_git',side_effect=observe):
            before=protected_changes.snapshot_protected(repo,{'paths':['a.txt','b.txt']})
        for name in ('a.txt','b.txt'):
            self.assertIn(('ls-files','--stage','-z','--',name),calls)
            self.assertIn(('ls-tree','-z','HEAD','--',name),calls)
        (repo/'a.txt').write_text('mutable changed')
        after=self.parity(repo,['a.txt','b.txt'])
        self.assertNotEqual(after['entries']['a.txt']['worktree'],before['entries']['a.txt']['worktree'])
        self.assertEqual(after['entries']['b.txt'],before['entries']['b.txt'])
        with self.assertRaises(WorkflowError):protected_changes.snapshot_protected(repo,{'paths':['../escape']})
        with self.assertRaises(WorkflowError):protected_changes.snapshot_protected(repo,{'paths':['.git']})

    def test_later_capture_refetches_and_detects_changes(self):
        repo=self.repository();real=protected_changes._git;calls=[]
        def observe(repo,*args):
            if args[:2]==('cat-file','blob'):calls.append(args[2])
            return real(repo,*args)
        with mock.patch.object(protected_changes,'_git',side_effect=observe):
            one=protected_changes.snapshot_protected(repo,{'paths':['a.txt']});first=len(calls)
            two=protected_changes.snapshot_protected(repo,{'paths':['a.txt']})
            self.assertGreater(len(calls),first,'No cross-capture cache.')
            self.assertEqual(one,two)
            (repo/'a.txt').write_text('new index and worktree');self.git(repo,'add','a.txt')
            three=protected_changes.snapshot_protected(repo,{'paths':['a.txt']})
        self.assertNotEqual(one,three)
        self.assertEqual(three,self.oracle().snapshot_protected(repo,{'paths':['a.txt']}))

    def test_unverified_bytes_and_git_errors_are_not_cached(self):
        repo=self.repository();real=protected_changes._git;calls=[]
        def unverified(repo,*args):
            if args[:2]==('cat-file','blob'):calls.append(args[2]);return b'not the requested object preimage'
            return real(repo,*args)
        with mock.patch.object(protected_changes,'_git',side_effect=unverified):
            protected_changes.snapshot_protected(repo,{'paths':['a.txt','b.txt']})
        self.assertEqual(len(calls),4,'An unverified identity must retain uncached legacy fetches.')
        def failure(repo,*args):
            if args[:2]==('cat-file','blob'):raise WorkflowError('PROTECTION_OBSERVATION_FAILED','owned Git retrieval failure')
            return real(repo,*args)
        with mock.patch.object(protected_changes,'_git',side_effect=failure),self.assertRaises(WorkflowError) as caught:
            protected_changes.snapshot_protected(repo,{'paths':['a.txt']})
        self.assertEqual(caught.exception.code,'PROTECTION_OBSERVATION_FAILED')

    def test_sha256_empty_conflict_symlink_and_gitlink_cases(self):
        for fmt in ('sha1','sha256'):
            with self.subTest(object_format=fmt):
                repo=self.repository(fmt)
                self.parity(repo,['a.txt','empty'])
                oids=[]
                for raw in (b'base\n',b'ours\n',b'theirs\n'):
                    oids.append(self.git(repo,'hash-object','-w','--stdin',input=raw).stdout.decode().strip())
                self.git(repo,'update-index','--force-remove','a.txt')
                data=''.join('100644 '+oid+' '+str(i)+'\ta.txt\n' for i,oid in enumerate(oids,1)).encode()
                self.git(repo,'update-index','--index-info',input=data)
                self.parity(repo,['a.txt'])
                head=self.git(repo,'rev-parse','HEAD').stdout.decode().strip()
                self.git(repo,'update-index','--add','--cacheinfo','160000,'+head+',submodule')
                self.parity(repo,['submodule'])
                link=repo/'link'
                try:link.symlink_to('b.txt')
                except (OSError,NotImplementedError):
                    # Windows privilege support is disclosed, never a skipped target.
                    self.assertEqual(self.parity(repo,['b.txt'])['entries']['b.txt']['worktree']['type'],'file')
                else:
                    self.git(repo,'add','link');self.parity(repo,['link'])
                    outside=repo.parent/(repo.name+'-outside');outside.write_bytes(b'outside')
                    self.addCleanup(outside.unlink)
                    link.unlink();link.symlink_to(outside)
                    with self.assertRaises(WorkflowError) as caught:protected_changes.snapshot_protected(repo,{'paths':['link']})
                    self.assertEqual(caught.exception.code,'PROTECTED_PATH_ESCAPE')


if __name__=='__main__':
    # Module imports, rather than imported TestCase names, prevent duplicate collection.
    import test_hook_body_refs as reports
    import test_gate_failure_evidence as gate_cases
    class Report(reports._Report):
        def key(self,test):return test.id().replace('__main__.','test_platform_efficiency.')
    suite=unittest.TestSuite([unittest.defaultTestLoader.loadTestsFromTestCase(PlatformEfficiencyTests),
        unittest.defaultTestLoader.loadTestsFromTestCase(VerifiedBlobReuseTests),
        unittest.defaultTestLoader.loadTestsFromModule(gate_cases)])
    result=unittest.TextTestRunner(stream=sys.stderr,resultclass=Report,verbosity=2).run(suite)
    print(json.dumps({'schema':'devflow-test-report-v2','tests':list(result.rows.values())}))
    raise SystemExit(0 if result.wasSuccessful() else 1)
