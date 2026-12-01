"""GitHub #10 (AUT-12): `build test-change propose` and `apply` hand git a byte-exact patch on every platform.

On native Windows a text-mode temp file turns each LF into CRLF, so `git apply --check` rejects a valid patch. A pure
byte check cannot fail on POSIX, so `windows_text_mode` simulates the Windows semantics: every text-mode
NamedTemporaryFile opened without an explicit newline writes CRLF, exactly as Windows text mode does."""
import contextlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/workflow/scripts'))
sys.path.insert(0, str(ROOT / 'tests'))
from workflow_lib import test_changes
from workflow_lib.store import read_state, transact
import test_test_changes

TestChangeTests = test_test_changes.TestChangeTests  # referenced, never collected here

REAL_TEMPFILE = tempfile.NamedTemporaryFile
REAL_RUN = subprocess.run


@contextlib.contextmanager
def windows_text_mode():
    def named(mode='w+b', *args, **kwargs):
        if 'b' not in mode and kwargs.get('newline') is None:
            kwargs['newline'] = '\r\n'  # Windows text mode: each written LF becomes CRLF
        return REAL_TEMPFILE(mode, *args, **kwargs)
    with mock.patch.object(tempfile, 'NamedTemporaryFile', named):
        yield


@contextlib.contextmanager
def patch_bytes_seen_by_git(seen):
    def run(argv, *args, **kwargs):
        if list(argv[:2]) == ['git', 'apply']:
            seen.append(Path(argv[-1]).read_bytes())
        return REAL_RUN(argv, *args, **kwargs)
    with mock.patch.object(test_changes.subprocess, 'run', run):
        yield


class PatchBytes(unittest.TestCase):
    def setUp(self):
        self.f = TestChangeTests('test_exact_approval_precedes_patch_application_and_records_hashes')
        self.f.setUp()
        self.addCleanup(self.f.tearDown)
        # git apply writes the working tree under the user's EOL policy (GitHub's Windows runners set core.autocrlf=true
        # globally). The byte assertions are about DevFlow, so pin the policy in the fixture repository.
        subprocess.run(['git', 'config', 'core.autocrlf', 'false'], cwd=self.f.repo, check=True)

    def test_propose_hands_git_the_exact_patch_bytes_under_windows_text_mode(self):
        seen = []
        with windows_text_mode(), patch_bytes_seen_by_git(seen):
            proposal = test_changes.propose_test_change(self.f.run, 'W1', self.f.patch, 'correct the expectation', self.f.repo)
        self.assertEqual(proposal['changed_paths'], ['tests/test_locked.py'])
        self.assertTrue(seen)
        self.assertTrue(all(data == self.f.patch.encode('utf-8') for data in seen), 'no CRLF added to the patch')

    def test_apply_hands_git_the_exact_patch_bytes_under_windows_text_mode(self):
        proposal = test_changes.propose_test_change(self.f.run, 'W1', self.f.patch, 'correct the expectation', self.f.repo)
        approval = test_changes.approve_test_change(proposal, proposal['proposal_hash'], 'human-1')
        seen = []
        with windows_text_mode(), patch_bytes_seen_by_git(seen):
            test_changes.apply_approved_patch(self.f.repo, proposal, approval)
        self.assertTrue(seen and all(data == self.f.patch.encode('utf-8') for data in seen))
        self.assertEqual(self.f.source.read_bytes(), b'def test_locked():\n    assert 1 == 2\n')

    def test_crlf_genuinely_in_the_patch_is_preserved(self):
        self.f.source.write_bytes(b'def test_locked():\r\n    assert 1 == 1\r\n')
        subprocess.run(['git', '-c', 'core.autocrlf=false', 'commit', '-qam', 'crlf test'], cwd=self.f.repo, check=True)
        import hashlib
        self.f.run['verification_proofs']['red-1']['test_hashes']['tests/test_locked.py'] = hashlib.sha256(self.f.source.read_bytes()).hexdigest()
        crlf = self.f.patch.replace(' def test_locked():\n', ' def test_locked():\r\n').replace(
            '-    assert 1 == 1\n', '-    assert 1 == 1\r\n').replace('+    assert 1 == 2\n', '+    assert 1 == 2\r\n')
        seen = []
        with windows_text_mode(), patch_bytes_seen_by_git(seen):
            proposal = test_changes.propose_test_change(self.f.run, 'W1', crlf, 'correct the expectation', self.f.repo)
            approval = test_changes.approve_test_change(proposal, proposal['proposal_hash'], 'human-1')
            test_changes.apply_approved_patch(self.f.repo, proposal, approval)
        self.assertTrue(seen and all(data == crlf.encode('utf-8') for data in seen))
        self.assertEqual(self.f.source.read_bytes(), b'def test_locked():\r\n    assert 1 == 2\r\n')

    def test_the_temp_patch_is_removed_after_use(self):
        seen_paths = []

        def run(argv, *args, **kwargs):
            if list(argv[:2]) == ['git', 'apply']:
                seen_paths.append(Path(argv[-1]))
            return REAL_RUN(argv, *args, **kwargs)
        with mock.patch.object(test_changes.subprocess, 'run', run):
            test_changes.propose_test_change(self.f.run, 'W1', self.f.patch, 'correct the expectation', self.f.repo)
        self.assertTrue(seen_paths)
        self.assertFalse(any(path.exists() for path in seen_paths))


class ProposeCommand(unittest.TestCase):
    """End to end: `build test-change propose` through the CLI on a repository with core.autocrlf=true."""

    def test_propose_on_an_autocrlf_repository(self):
        f = TestChangeTests('test_exact_approval_precedes_patch_application_and_records_hashes')
        f.setUp()
        self.addCleanup(f.tearDown)
        subprocess.run(['git', 'config', 'core.autocrlf', 'true'], cwd=f.repo, check=True)
        root = Path(f.temp.name) / 'control'
        run = {**f.run, 'status': 'active', 'plan': {'work_items': [{'id': 'W1', 'repo_id': 'repo-1'}]}}
        transact(root, 0, 'fixture', {'kind': 'fixture', 'payload': {
            'repositories': {'repo-1': {'location': str(f.repo)}}, 'runs': {'run-1': run}}})
        patch_file = Path(f.temp.name) / 'change.patch'
        patch_file.write_bytes(f.patch.encode('utf-8'))
        import io
        import run as devflow_run
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = devflow_run.main(['build', 'test-change', 'propose', '--root', str(root), '--run-id', 'run-1', '--item', 'W1',
                                     '--patch-file', str(patch_file), '--reason', 'correct the expectation'])
        result = json.loads(out.getvalue())
        self.assertEqual(code, 0, result)
        self.assertEqual(result['proposal']['changed_paths'], ['tests/test_locked.py'])
        self.assertEqual(result['proposal']['patch'], f.patch, 'the patch is read byte-exact')
        self.assertIn(result['proposal']['id'], read_state(root)['data']['runs']['run-1']['test_change_proposals'])


if __name__ == '__main__':
    unittest.main()
