"""Exact exception and raw-output behavior; fault injections are owned fixtures."""
import errno
import hashlib
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'skills/workflow/scripts'))
from workflow_lib import hardening,tool_execution


class GateFailureEvidenceTests(unittest.TestCase):
    def repository(self):
        root=Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        for args in (['init','-q'],['-c','user.name=PERF6','-c','user.email=perf6@example.invalid','commit','--allow-empty','-qm','owned gate fixture']):
            subprocess.run(['git',*args],cwd=root,check=True,capture_output=True)
        return root

    def injected(self,exception):
        root=self.repository();artifacts=Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        command=[sys.executable,'-c','pass'];real=subprocess.run;seen=[]
        def execute(argv,**kwargs):
            if argv==command:seen.append(kwargs);raise exception
            return real(argv,**kwargs)
        with mock.patch.object(hardening.subprocess,'run',side_effect=execute):
            result=hardening.verify_gate(root,'owned-run','owned-gate',command,artifacts_root=artifacts)
        self.assertEqual(len(seen),1)
        self.assertEqual(seen[0]['timeout'],900,'The existing effective timeout cannot be raised.')
        return result,artifacts

    def test_timeout_is_distinct_and_keeps_partial_raw_bytes(self):
        stdout=b'{"success":true}\r\n\xff';stderr=b'owned partial stderr\r\n\xfe'
        result,artifacts=self.injected(subprocess.TimeoutExpired('owned-command',900,output=stdout,stderr=stderr))
        self.assertFalse(result['passed'])
        self.assertEqual(result['failure'],'TIMEOUT','Timeout must not be reported as unavailable executable.')
        self.assertEqual(result.get('exception_type'),'TimeoutExpired')
        self.assertEqual(result.get('timeout_seconds'),900)
        for field,raw in [('stdout_ref',stdout),('stderr_ref',stderr)]:
            self.assertIsInstance(result.get(field),str)
            self.assertEqual((artifacts/result[field]).read_bytes(),raw)
        self.assertEqual(result.get('output_hash'),hashlib.sha256(stdout+stderr).hexdigest())
        self.assertIsNone(result.get('exit_code'))
        self.assertIsInstance(result.get('command_elapsed_seconds'),(int,float))
        self.assertGreaterEqual(result['command_elapsed_seconds'],0)

    def test_oserror_is_distinct_and_retains_actual_cause(self):
        exception=OSError(errno.EACCES,'owned denied')
        result,_=self.injected(exception)
        self.assertFalse(result['passed']);self.assertEqual(result['failure'],'COMMAND_UNAVAILABLE')
        self.assertEqual(result.get('exception_type'),type(exception).__name__)
        self.assertEqual(result.get('message'),str(exception))
        self.assertEqual(result.get('errno'),errno.EACCES)

    def test_partial_success_never_passes_or_reconciles_timeout(self):
        root=self.repository();artifacts=Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        command=[sys.executable,'-c','pass'];real=subprocess.run
        def execute(argv,**kwargs):
            if argv==command:raise subprocess.TimeoutExpired(command,900,output=b'{"findings":[]}',stderr=b'')
            return real(argv,**kwargs)
        with mock.patch.object(hardening.subprocess,'run',side_effect=execute),mock.patch.object(tool_execution,'ended') as ended,\
                mock.patch.object(hardening,'parse_gate_report') as parser:
            result=hardening.verify_gate(root,'r','g',command,{'kind':'json-report','version':1},artifacts_root=artifacts)
        self.assertFalse(result['passed']);parser.assert_not_called();ended.assert_not_called()

    def test_success_staleness_and_output_hash_paths_unchanged(self):
        root=self.repository();artifacts=Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        raw=b'caf\xe9\r\n';command=[sys.executable,'-c','import sys;sys.stdout.buffer.write('+repr(raw)+')']
        result=hardening.verify_gate(root,'r','g',command,artifacts_root=artifacts)
        self.assertTrue(result['passed']);self.assertEqual(result['output_hash'],hashlib.sha256(raw).hexdigest())
        self.assertEqual((artifacts/result['stdout_ref']).read_bytes(),raw)
        stale=hardening.verify_gate(root,'r','g',[sys.executable,'-c',"from pathlib import Path;Path('new').write_text('changed')"])
        self.assertEqual(stale['failure'],'STALE_CONFIGURATION')
