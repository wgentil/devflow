"""Task 27h round 1, Minor 2 (ruling HC3): "a temporary directory" is the resolved tempfile.gettempdir() and $TMPDIR when
set, not /tmp or /private/tmp broadly. The pin at attach stays the main protection: a home other than the pinned one, or
one under the project, its .git or the control root, is still refused."""
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/workflow/scripts'))
from workflow_lib.store import WorkflowError  # noqa: E402


class TempMeansTheTempDirectory(unittest.TestCase):
    def setUp(self):
        self.fake_tmp = tempfile.mkdtemp(prefix='devflow-27h-gettempdir-')
        self.addCleanup(os.rmdir, self.fake_tmp)
        self.project = tempfile.mkdtemp(prefix='devflow-27h-project-')
        self.addCleanup(os.rmdir, self.project)

    def refuse(self, home, env=None):
        from workflow_lib import native_models
        with mock.patch('tempfile.gettempdir', return_value=self.fake_tmp), mock.patch.dict(os.environ, env or {}, clear=False):
            if 'TMPDIR' not in (env or {}):
                os.environ.pop('TMPDIR', None)
            return native_models.refuse_codex_home({}, {'id': 'run'}, self.project, (), {'CODEX_HOME': home})

    def test_a_home_under_slash_tmp_is_not_a_temp_refusal(self):
        self.refuse('/tmp/devflow-27h-operator-codex-home')

    def test_a_home_under_gettempdir_is_refused(self):
        with self.assertRaises(WorkflowError) as caught:
            self.refuse(os.path.join(self.fake_tmp, 'home'))
        self.assertEqual(caught.exception.details['reason'], 'temporary-directory')

    def test_a_home_under_tmpdir_is_refused(self):
        other = tempfile.mkdtemp(prefix='devflow-27h-tmpdir-')
        self.addCleanup(os.rmdir, other)
        with self.assertRaises(WorkflowError):
            self.refuse(os.path.join(other, 'home'), {'TMPDIR': other})


if __name__ == '__main__':
    unittest.main()
