"""The control root must never be authorised by repository content."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'skills/workflow/scripts'));sys.path.insert(0,str(ROOT/'skills/workflow/scripts/commands'))
from workflow_lib.bootstrap import initialize_project
from workflow_lib.storage_access import read_current
from workflow_lib.store import WorkflowError
from unittest.mock import patch
from workflow_lib import storage_format

def git(project,*args):
    subprocess.run(['git','-C',str(project),'-c','user.name=t','-c','user.email=t@example.invalid',*args],check=True,capture_output=True)

class ControlRootHardeningTests(unittest.TestCase):
    def setUp(self):
        self.base=Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.project=self.base/'project';self.project.mkdir();git(self.project,'init','-q')
    def test_tracked_check_pathspec_uses_forward_slashes(self):
        # git pathspecs use '/'; a Windows relative path would otherwise reach ls-files with backslashes.
        from pathlib import PureWindowsPath
        self.assertTrue(hasattr(storage_format,'_tracked_pathspec'),'the ls-files pathspec has one definition')
        self.assertEqual(storage_format._tracked_pathspec(PureWindowsPath('C:/p'),PureWindowsPath('C:/p/.devflow/control')),'.devflow/control')
        calls=[];real=subprocess.run
        def spy(argv,*args,**kwargs):
            calls.append(list(argv));return real(argv,*args,**kwargs)
        storage_format._TRACKED_CLEAR.clear()
        with patch('workflow_lib.storage_format.subprocess.run',side_effect=spy):initialize_project(self.project,None,'op-1',None)
        self.assertIn(['git','ls-files','--','.devflow/control'],calls)
    def test_tracked_control_root_refused(self):
        control=self.project/'.devflow/control';control.mkdir(parents=True);(control/'x').write_text('x',encoding='utf-8')
        git(self.project,'add','-f','.devflow/control/x');git(self.project,'commit','-qm','track')
        with self.assertRaises(WorkflowError) as caught:initialize_project(self.project,None,'op-1',None)
        self.assertEqual(caught.exception.code,'CONTROL_ROOT_TRACKED')
        with self.assertRaises(WorkflowError) as caught:read_current(control)
        self.assertEqual(caught.exception.code,'CONTROL_ROOT_TRACKED')
    def test_symlinked_control_root_refused_and_target_untouched(self):
        target=self.base/'x';target.mkdir();(self.project/'.devflow').mkdir()
        try:os.symlink(target,self.project/'.devflow/control',target_is_directory=True)
        except (OSError,NotImplementedError):self.skipTest('platform cannot create symlinks')
        with self.assertRaises(WorkflowError) as caught:initialize_project(self.project,None,'op-1',None)
        self.assertEqual(caught.exception.code,'STORAGE_PATH_INVALID')
        self.assertEqual(list(target.iterdir()),[])
    def _link(self,where,target):
        try:os.symlink(target,where,target_is_directory=True)
        except (OSError,NotImplementedError):self.skipTest('platform cannot create symlinks')
    def _cli(self,*args):
        run=subprocess.run([sys.executable,'-B',str(ROOT/'skills/workflow/scripts/run.py'),*args],capture_output=True,text=True,encoding='utf-8')
        return run.returncode,(json.loads(run.stdout) if run.stdout.strip() else {})
    def test_explicit_symlinked_control_root_refused_and_target_untouched(self):
        target=self.base/'x';target.mkdir();(self.project/'.devflow').mkdir()
        self._link(self.project/'.devflow/control',target)
        with self.assertRaises(WorkflowError) as caught:initialize_project(self.project,self.project/'.devflow/control','op-1',None)
        self.assertEqual(caught.exception.code,'STORAGE_PATH_INVALID')
        self.assertEqual(list(target.iterdir()),[])
    def test_explicit_symlinked_root_outside_project_refused(self):
        target=self.base/'x';target.mkdir();self._link(self.base/'link',target)
        with self.assertRaises(WorkflowError) as caught:initialize_project(self.project,self.base/'link','op-1',None)
        self.assertEqual(caught.exception.code,'STORAGE_PATH_INVALID')
        self.assertEqual(list(target.iterdir()),[])
    def test_explicit_root_through_symlinked_ancestor_refused(self):
        elsewhere=self.base/'elsewhere';elsewhere.mkdir();self._link(self.project/'.devflow',elsewhere)
        with self.assertRaises(WorkflowError) as caught:initialize_project(self.project,self.project/'.devflow/control','op-1',None)
        self.assertEqual(caught.exception.code,'STORAGE_PATH_INVALID')
        self.assertEqual(list(elsewhere.iterdir()),[])
    def test_project_setup_explicit_symlinked_root_refused(self):
        from workflow_lib import project_setup
        target=self.base/'x';target.mkdir();(self.project/'.devflow').mkdir()
        self._link(self.project/'.devflow/control',target)
        with self.assertRaises(WorkflowError) as caught:
            project_setup.initialize_project_documents(self.project,{'mode':'project-only','documents':[]},'op-1',self.project/'.devflow/control')
        self.assertEqual(caught.exception.code,'STORAGE_PATH_INVALID')
        self.assertEqual(list(target.iterdir()),[])
        self.assertFalse((self.project/'docs/devflow-context.json').exists())
    def test_cli_symlinked_root_refused_and_target_untouched(self):
        target=self.base/'x';target.mkdir();(self.project/'.devflow').mkdir()
        self._link(self.project/'.devflow/control',target)
        code,out=self._cli('state','verify','--root',str(self.project/'.devflow/control'))
        self.assertEqual((code,out.get('error')),(2,'STORAGE_PATH_INVALID'))
        self.assertEqual(list(target.iterdir()),[])
    def test_cli_root_through_symlinked_ancestor_refused(self):
        elsewhere=self.base/'elsewhere';(elsewhere/'control').mkdir(parents=True);self._link(self.project/'.devflow',elsewhere)
        code,out=self._cli('state','verify','--root',str(self.project/'.devflow/control'))
        self.assertEqual((code,out.get('error')),(2,'STORAGE_PATH_INVALID'))
    def test_cli_untracked_plain_root_still_works(self):
        initialize_project(self.project,None,'op-1',None)
        code,out=self._cli('state','verify','--root',str(self.project/'.devflow/control'))
        self.assertEqual((code,out.get('valid')),(0,True))
    def test_project_alias_spelling_does_not_hide_ancestor_link(self):
        elsewhere=self.base/'elsewhere';elsewhere.mkdir();self._link(self.project/'.devflow',elsewhere)
        alias=self.base/'alias';self._link(alias,self.project)
        with self.assertRaises(WorkflowError) as caught:initialize_project(alias,alias/'.devflow/control','op-1',None)
        self.assertEqual(caught.exception.code,'STORAGE_PATH_INVALID')
        self.assertEqual(list(elsewhere.iterdir()),[])
        from workflow_lib import project_setup
        with self.assertRaises(WorkflowError) as caught:
            project_setup.initialize_project_documents(alias,{'mode':'project-only','documents':[]},'op-2',alias/'.devflow/control')
        self.assertEqual(caught.exception.code,'STORAGE_PATH_INVALID')
        self.assertEqual(list(elsewhere.iterdir()),[])
    def test_reparse_point_counts_as_link_and_plain_directory_does_not(self):
        import types,stat
        def info(attributes,tag):return types.SimpleNamespace(st_mode=stat.S_IFDIR,st_file_attributes=attributes,st_reparse_tag=tag)
        self.assertTrue(storage_format._is_link(info(0x400,0x20000000)))  # name-surrogate reparse point (junction, symlink)
        self.assertFalse(storage_format._is_link(info(0x400,0x80000017)))  # other reparse tag
        self.assertFalse(storage_format._is_link(info(0x10,0)))
        junction=self.project/'.devflow/control';junction.mkdir(parents=True)
        real=junction.lstat()
        mocked=types.SimpleNamespace(st_mode=real.st_mode,st_file_attributes=0x400,st_reparse_tag=0x20000000)
        original=Path.lstat
        def fake(path,*args,**kwargs):return mocked if path==junction else original(path,*args,**kwargs)
        with patch.object(Path,'lstat',fake),patch('os.path.isjunction',lambda p:str(p)==str(junction),create=True):
            with self.assertRaises(WorkflowError) as caught:initialize_project(self.project,None,'op-1',None)
            self.assertEqual(caught.exception.code,'STORAGE_PATH_INVALID')
    def test_untracked_root_still_works(self):
        result=initialize_project(self.project,None,'op-1',None)
        self.assertEqual(Path(result['control_root']),self.project/'.devflow/control')
        self.assertEqual(read_current(self.project/'.devflow/control')['version'],1)
    def test_untracked_root_outside_project_still_works(self):
        outside=self.base/'elsewhere'/'control'
        result=initialize_project(self.project,outside,'op-1',None)
        self.assertEqual(Path(result['control_root']),outside)
        self.assertEqual(read_current(outside)['version'],1)
    def test_git_failure_refuses_unverified(self):
        for failure in (subprocess.CompletedProcess([],128,'','fatal: detected dubious ownership'),FileNotFoundError('git'),subprocess.TimeoutExpired('git',30)):
            with self.subTest(failure=repr(failure)):
                storage_format._TRACKED_CLEAR.clear()
                kwargs={'return_value':failure} if isinstance(failure,subprocess.CompletedProcess) else {'side_effect':failure}
                with patch.object(storage_format.subprocess,'run',**kwargs):
                    with self.assertRaises(WorkflowError) as caught:read_current(self.project/'.devflow/control')
                self.assertEqual(caught.exception.code,'CONTROL_ROOT_UNVERIFIED')
    def test_symlinked_ancestor_refused_through_read_current(self):
        elsewhere=self.base/'elsewhere';(elsewhere/'control').mkdir(parents=True)
        try:os.symlink(elsewhere,self.project/'.devflow',target_is_directory=True)
        except (OSError,NotImplementedError):self.skipTest('platform cannot create symlinks')
        with self.assertRaises(WorkflowError) as caught:read_current(self.project/'.devflow/control')
        self.assertEqual(caught.exception.code,'STORAGE_PATH_INVALID')
    def test_file_ancestor_is_not_a_raw_oserror(self):
        (self.project/'.devflow').write_text('x',encoding='utf-8')
        try:read_current(self.project/'.devflow/control')
        except WorkflowError:pass
if __name__=='__main__':unittest.main()
