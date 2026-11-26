import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills/workflow/scripts"))
from workflow_lib.store import WorkflowError

REAL_RUN = subprocess.run
PLANTED = {"GITHUB_TOKEN": "planted-secret", "GH_TOKEN": "planted-gh", "AWS_SECRET_ACCESS_KEY": "planted-aws"}
DUMP = [sys.executable, "-c", "import json,os;print(json.dumps(sorted(os.environ)))"]


def recording(calls):
    def run(*args, **kwargs):
        calls.append(kwargs)
        return REAL_RUN(*args, **kwargs)
    return run


def git_repo(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    REAL_RUN(["git", "init", "-q"], cwd=path, check=True)
    REAL_RUN(["git", "-c", "user.name=x", "-c", "user.email=x@y", "commit", "--allow-empty", "-qm", "base"], cwd=path, check=True)
    return path


class MinimalEnvTests(unittest.TestCase):
    def test_base_and_extra_only(self):
        from workflow_lib.subprocess_env import minimal_env
        with mock.patch.dict(os.environ, {**PLANTED, "PATH": "/bin", "HOME": "/h", "LANG": "C", "JAVA_HOME": "/j"}):
            env = minimal_env()
            self.assertEqual(env["PATH"], "/bin")
            self.assertEqual(env["HOME"], "/h")
            self.assertEqual(set(env) & set(PLANTED), set())
            self.assertNotIn("JAVA_HOME", env)
            self.assertEqual(minimal_env({"GH_TOKEN": "t"})["GH_TOKEN"], "t")
            self.assertEqual(minimal_env(allow=["JAVA_HOME"])["JAVA_HOME"], "/j")
            self.assertNotIn("GITHUB_TOKEN", minimal_env(allow=["JAVA_HOME"]))

    def test_worker_environment_shares_the_definition(self):
        from workflow_lib.native_models import worker_environment
        self.assertEqual(worker_environment({"PATH": "/p", "HOME": "/h", "GITHUB_TOKEN": "x", "LANG": "C"}),
                         {"PATH": "/p", "HOME": "/h", "LANG": "C"})


class RunnerEnvTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        patch = mock.patch.dict(os.environ, {**PLANTED, "JAVA_HOME": "/opt/java"})
        patch.start()
        self.addCleanup(patch.stop)
        self.addCleanup(self.temp.cleanup)

    def assert_clean(self, calls):
        self.assertTrue(calls)
        for kwargs in calls:
            self.assertIn("env", kwargs)
            self.assertFalse(set(kwargs["env"]) & set(PLANTED), kwargs["env"].keys())

    def test_each_runner_passes_explicit_env(self):
        from workflow_lib import hardening, verifiers, improvement_eval, parity_runner, evidence
        repo = git_repo(self.root / "repo")
        calls = []
        with mock.patch("subprocess.run", recording(calls)):
            hardening.verify_gate(repo, "r", "g", DUMP)
            verifiers._run(DUMP, repo, 10)
            evidence.repository_fingerprint(repo)
            case = {"approved_by": "x", "command": [sys.executable, "-c", "print('{}')"], "expected": {},
                    "case_id": "c", "case_hash": "h", "scoring_version": "1"}
            improvement_eval.run_candidate_cases({"artifact_hash": "a"}, [case], repo)
            (repo / "f.txt").write_text("x")
            digest = hashlib.sha256(b"x").hexdigest()
            pilot = {"fixtures": [{"path": "f.txt", "sha256": digest}], "comparator": {"kind": "exact-bytes", "version": 1},
                     "legacy_argv": [sys.executable, "-c", "open('o','w').write('1')"], "legacy_output_path": "o",
                     "replacement_argv": [sys.executable, "-c", "open('o','w').write('1')"], "replacement_output_path": "o"}
            parity_runner.verify_pilot(pilot, repo, 10)
        self.assert_clean(calls)
        self.assertGreaterEqual(len(calls), 8)

    def test_github_adds_only_the_token_it_needs(self):
        from workflow_lib.github_pr import GithubClient
        calls = []

        def fake(argv, **kwargs):
            calls.append(kwargs)
            return subprocess.CompletedProcess(argv, 0, stdout="{}", stderr="")
        with mock.patch("subprocess.run", fake):
            GithubClient().api("GET", "/x")
        env = calls[0]["env"]
        self.assertEqual(env.get("GH_TOKEN"), "planted-gh")
        self.assertNotIn("GITHUB_TOKEN", env)
        self.assertNotIn("AWS_SECRET_ACCESS_KEY", env)
        with mock.patch.dict(os.environ):
            del os.environ["GH_TOKEN"]
            calls.clear()
            with mock.patch("subprocess.run", fake):
                GithubClient().api("GET", "/x")
            self.assertEqual(calls[0]["env"].get("GITHUB_TOKEN"), "planted-secret")
            self.assertNotIn("GH_TOKEN", calls[0]["env"])

    def gate_env_names(self, repo, **kwargs):
        from workflow_lib.hardening import verify_gate
        artifacts = self.root / "artifacts"
        result = verify_gate(repo, "r", "g", DUMP, artifacts_root=artifacts, **kwargs)
        self.assertTrue(result["passed"], result)
        return json.loads((artifacts / result["stdout_ref"]).read_text())

    def test_gate_allow_list_reaches_command_and_others_do_not(self):
        repo = git_repo(self.root / "repo")
        default = self.gate_env_names(repo)
        self.assertNotIn("JAVA_HOME", default)
        self.assertNotIn("GITHUB_TOKEN", default)
        allowed = self.gate_env_names(repo, env_allow=["JAVA_HOME"])
        self.assertIn("JAVA_HOME", allowed)
        self.assertNotIn("GITHUB_TOKEN", allowed)

    def test_verifier_allow_list(self):
        from workflow_lib.verifiers import _run
        repo = git_repo(self.root / "repo")
        self.assertNotIn("JAVA_HOME", json.loads(_run(DUMP, repo, 10)["stdout"]))
        names = json.loads(_run(DUMP, repo, 10, env_allow=["JAVA_HOME"])["stdout"])
        self.assertIn("JAVA_HOME", names)
        self.assertNotIn("GITHUB_TOKEN", names)

    def test_gate_config_validates_env_allow(self):
        from workflow_lib.subprocess_env import validate_env_allow
        self.assertEqual(validate_env_allow(["JAVA_HOME", "VIRTUAL_ENV"]), ["JAVA_HOME", "VIRTUAL_ENV"])
        for bad in ("JAVA_HOME", [1], ["A=B"], [""], ["GOOD", "GOOD"]):
            with self.assertRaises(WorkflowError):
                validate_env_allow(bad)

    def test_relative_command_resolved_against_repo(self):
        from workflow_lib.hardening import verify_gate
        repo = git_repo(self.root / "repo")
        (repo / "bin").mkdir()
        script = repo / "bin" / "check"
        script.write_text("#!/bin/sh\necho ok\n")
        script.chmod(0o755)
        REAL_RUN(["git", "add", "."], cwd=repo, check=True)
        REAL_RUN(["git", "-c", "user.name=x", "-c", "user.email=x@y", "commit", "-qm", "bin"], cwd=repo, check=True)
        elsewhere = self.root / "elsewhere"
        elsewhere.mkdir()
        (elsewhere / "bin").mkdir()
        decoy = elsewhere / "bin" / "check"
        decoy.write_text("#!/bin/sh\nexit 9\n")
        decoy.chmod(0o755)
        old = os.getcwd()
        os.chdir(elsewhere)
        self.addCleanup(os.chdir, old)
        calls = []

        def spy(argv, **kwargs):
            calls.append(argv)
            return REAL_RUN(argv, **kwargs)
        with mock.patch("subprocess.run", spy):
            result = verify_gate(repo, "r", "g", ["./bin/check"])
        self.assertTrue(result["passed"], result)
        self.assertEqual(result["argv"], ["./bin/check"])
        self.assertEqual([c[0] for c in calls if c[0] != "git"], [str(repo.resolve() / "bin" / "check")])
        missing = verify_gate(repo, "r", "g", ["./bin/absent"])
        self.assertEqual(missing["failure"], "COMMAND_UNAVAILABLE")

    def test_missing_git_reports_clear_error(self):
        from workflow_lib.evidence import repository_fingerprint
        repo = git_repo(self.root / "repo")
        with mock.patch("subprocess.run", side_effect=FileNotFoundError(2, "No such file or directory", "git")):
            with self.assertRaises(WorkflowError) as caught:
                repository_fingerprint(repo)
        self.assertEqual(caught.exception.code, "REPOSITORY_FINGERPRINT_FAILED")
        message = str(caught.exception)
        self.assertIn("git", message)
        self.assertIn("PATH", message)
        self.assertNotIn("Errno", message)


if __name__ == "__main__":
    unittest.main()
