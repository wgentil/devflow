import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills/workflow/scripts"))
from workflow_lib.context import register_repo
from workflow_lib.hardening import verify_gate
from workflow_lib.verifiers import verify_eval_set
from workflow_lib.delivery import _repo_fingerprint
from workflow_lib.store import WorkflowError


def _git_init(folder):
    subprocess.run(["git", "init", "-q", folder], check=True)


class RepoLocationHardeningTests(unittest.TestCase):
    def assertInvalid(self, location):
        with self.assertRaises(WorkflowError) as caught:
            register_repo({}, "repo", location)
        self.assertEqual(caught.exception.code, "REPO_LOCATION_INVALID")

    def test_register_tilde_refused(self):
        self.assertInvalid("~")

    def test_register_tilde_subpath_refused(self):
        self.assertInvalid("~/src/project")

    def test_register_relative_refused(self):
        self.assertInvalid("some/relative/dir")

    def test_register_non_git_dir_refused(self):
        with tempfile.TemporaryDirectory() as folder:
            self.assertInvalid(folder)

    def test_absolute_git_worktree_accepted(self):
        with tempfile.TemporaryDirectory() as folder:
            _git_init(folder)
            result = register_repo({}, "repo", folder)
            self.assertEqual(result["repositories"]["repo"]["location"], str(Path(folder).resolve()))

    def test_stored_relative_or_tilde_location_fails_at_use_without_expansion(self):
        for stored in ("relative/repo", "~/repo"):
            with self.subTest(stored=stored), self.assertRaises(WorkflowError) as caught:
                _repo_fingerprint("repo", {"location": stored, "base": "a", "head": "b"})
            self.assertEqual(caught.exception.code, "REPO_LOCATION_INVALID")

    def test_verify_eval_set_stored_tilde_location_refused(self):
        with self.assertRaises(WorkflowError) as caught:
            verify_eval_set(["true"], Path("~"), "baseline", None, 0.5, 5)
        self.assertEqual(caught.exception.code, "REPO_LOCATION_INVALID")

    def test_verify_gate_stored_tilde_location_refused(self):
        with self.assertRaises(WorkflowError) as caught:
            verify_gate(Path("~"), "run", "gate", ["true"])
        self.assertEqual(caught.exception.code, "REPO_LOCATION_INVALID")


if __name__ == "__main__":
    unittest.main()
