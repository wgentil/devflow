"""Task 27h round 1, Minor 4: files a verify argv names are bound by their bytes, so a runner manifest or configuration
the fix itself edits (`-c pyproject.toml`, `--manifest-path=Cargo.toml`) refuses GREEN with VERIFY_RUNNER_CHANGED. The
recovery says to commit such a change before capturing RED; the build-work REFERENCE says the PATH-resolved handling
applies to argv[0] only."""
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/workflow/scripts'))
from workflow_lib.recovery import attach  # noqa: E402


class Note(unittest.TestCase):
    def test_the_recovery_says_to_commit_a_manifest_change_before_red(self):
        argv = ['build', 'verify', '--root', '/c', '--run-id', 'r', '--attempt-id', 't', '--phase', 'green',
                '--argv-json', '["python3", "-m", "pytest", "-c", "pyproject.toml", "tests/test_x.py"]',
                '--test-path', 'tests/test_x.py', '--target-id', 't1', '--operation-id', 'g-1']
        recovery = attach('VERIFY_RUNNER_CHANGED', {'argv_files_changed': ['pyproject.toml']},
                          {'root': '/c', 'run_id': 'r', 'argv': argv})['recovery']
        self.assertIn('commit', str(recovery).lower())
        self.assertIn('before capturing red', str(recovery).lower())

    def test_the_reference_scopes_path_resolution_to_argv0(self):
        text = (ROOT / 'skills/build-work/REFERENCE.md').read_text(encoding='utf-8')
        self.assertIn('argv_file_hashes', text)
        self.assertIn('argv[0] only', text)


if __name__ == '__main__':
    unittest.main()
