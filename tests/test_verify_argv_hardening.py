"""GATE-3: verification argv is bound to declared inputs, refuses inline interpreters, and pins the runner."""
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
sys.path.insert(0, str(Path(__file__).resolve().parent))
from workflow_lib.store import WorkflowError, read_state, transact

ENTRY = Path(__file__).resolve().parents[1] / "skills/workflow/scripts/run.py"
REPORT = "import json,sys;o=sys.argv[1];print(json.dumps({'tests':[{'id':'test_target','outcome':o}]}));sys.exit(o!='passed')"


def sha(path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


class VerifyArgvTests(unittest.TestCase):
    def setUp(self):
        from test_evidence import EvidenceTests
        case = EvidenceTests("test_build_command_records_proof_and_rejects_stale_tokens")
        case.setUp()
        self.addCleanup(case.tearDown)
        self.root, self.repo = case.root, case.repo
        self.tools = Path(case.temp.name) / "tools"
        self.tools.mkdir()
        self.reporter = self.tools / "report.py"
        self.reporter.write_text(REPORT)
        state = read_state(self.root)  # The shared fixture permits python -c; these tests start without an allow-list.
        run = state["data"]["runs"]["run-1"]
        run.pop("verify_interpreter_allow")
        transact(self.root, state["version"], "no-allow", {"kind": "fixture", "payload": {"runs": {"run-1": run}}})

    def runner(self, outcome, *tokens):
        return [sys.executable, str(self.reporter), outcome, *tokens]

    def capture(self, phase, command, test_paths=("test_target.py",), **kwargs):
        from workflow_lib.evidence import capture_evidence
        return capture_evidence(self.root, "run-1", "attempt-1", phase, command, list(test_paths),
                                ["test_target"], 30, **kwargs)

    def commit(self, message="fixture"):
        subprocess.run(["git", "add", "."], cwd=self.repo, check=True)
        subprocess.run(["git", "commit", "-qm", message], cwd=self.repo, check=True)

    def refused(self, code, phase, command, test_paths=("test_target.py",)):
        calls = []
        real = subprocess.run

        def spy(argv, *args, **kwargs):
            if argv and argv[0] != "git":
                calls.append(argv)
            return real(argv, *args, **kwargs)
        with mock.patch("workflow_lib.evidence.subprocess.run", side_effect=spy), \
                self.assertRaises(WorkflowError) as caught:
            self.capture(phase, command, test_paths)
        self.assertEqual(caught.exception.code, code)
        self.assertEqual(calls, [], "a refused verification must not run the test command")

    def update_run(self, **fields):
        state = read_state(self.root)
        run = state["data"]["runs"]["run-1"]
        run.update(fields)
        transact(self.root, state["version"], "update-run", {"kind": "fixture", "payload": {"runs": {"run-1": run}}})

    def test_declared_test_path_must_appear_in_argv(self):
        self.refused("VERIFY_ARGV_UNBOUND", "RED", self.runner("failed"))
        self.refused("VERIFY_ARGV_UNBOUND", "RED", self.runner("failed", "other_test.py"))
        self.assertTrue(self.capture("RED", self.runner("failed", "test_target.py"))["passed"])
        self.assertTrue(self.capture("RED", self.runner("failed", "./test_target.py"))["passed"])
        self.assertTrue(self.capture("RED", self.runner("failed", "--file=test_target.py"))["passed"])

    def test_hashed_runner_config_satisfies_binding(self):
        (self.repo / "runner.cfg").write_text("[run]\nfiles = test_target.py\n")
        (self.repo / "empty.cfg").write_text("[run]\nfiles =\n")
        self.commit()
        self.assertTrue(self.capture("RED", self.runner("failed", "runner.cfg"),
                                     ("test_target.py", "runner.cfg"))["passed"])
        # The configuration must itself be a declared (hashed) input, and must name the path.
        self.refused("VERIFY_ARGV_UNBOUND", "RED", self.runner("failed", "runner.cfg"))
        self.refused("VERIFY_ARGV_UNBOUND", "RED", self.runner("failed", "empty.cfg"),
                     ("test_target.py", "empty.cfg"))

    def test_shell_interpreter_argv0_refused(self):
        script = "echo ok"
        for command in (["sh", "-c", script, "test_target.py"], ["bash", "test_target.py"],
                        ["zsh", "-c", script, "test_target.py"], ["/bin/sh", "test_target.py"],
                        [sys.executable, "-c", REPORT, "failed", "test_target.py"],
                        [sys.executable, "-B", "-c", REPORT, "failed", "test_target.py"],
                        [sys.executable, "-Bc", REPORT, "failed", "test_target.py"],
                        ["python3", "-W", "error", "-c", REPORT, "test_target.py"],
                        ["node", "-e", "1", "test_target.py"], ["node", "--eval", "1", "test_target.py"]):
            with self.subTest(command=command[:2]):
                self.refused("VERIFY_INTERPRETER_FORBIDDEN", "RED", command)
        # Running a script or module with an interpreter is not inline code.
        from workflow_lib.subprocess_env import forbidden_interpreter
        for command in (["python3", "-B", "-m", "unittest", "-c"], ["python3", "script.py", "-c"],
                        ["python3", "-Wignore::DeprecationWarning", "x.py"], ["node", "x.js", "-e"]):
            self.assertIsNone(forbidden_interpreter(command), command)

    def test_allowlisted_interpreter_accepted(self):
        inline = [sys.executable, "-c", REPORT, "failed", "test_target.py"]
        self.update_run(status="active")
        configured = self.configure("allow", {"g": {"repo_id": "repo-1", "command": [sys.executable, "-V"]}},
                                    interpreter_allow=["python -c"])
        self.assertEqual(configured.returncode, 0, configured.stdout + configured.stderr)
        self.assertEqual(read_state(self.root)["data"]["runs"]["run-1"]["verify_interpreter_allow"], ["python -c"])
        self.assertTrue(self.capture("RED", inline)["passed"])
        self.refused("VERIFY_INTERPRETER_FORBIDDEN", "RED", ["sh", "-c", "exit 1", "test_target.py"])
        bad = self.configure("bad-allow", {"g": {"repo_id": "repo-1", "command": [sys.executable, "-V"]}},
                             interpreter_allow=["perl -e"])
        self.assertEqual(json.loads(bad.stdout)["error"], "INVALID_INTERPRETER_ALLOW", bad.stdout)

    def test_proof_records_runner_sha256(self):
        proof = self.capture("RED", self.runner("failed", "test_target.py"))
        self.assertEqual(proof["runner"], {"path": sys.executable, "sha256": sha(sys.executable)})
        stored = read_state(self.root)["data"]["runs"]["run-1"]["verification_proofs"][proof["id"]]
        self.assertEqual(stored["runner"], proof["runner"])

    def test_red_green_runner_mismatch_refused(self):
        tool = self.tools / "runner"
        tool.write_text(f"#!/bin/sh\nexec {sys.executable} \"$@\"\n")
        tool.chmod(0o755)
        self.assertTrue(self.capture("RED", [str(tool), str(self.reporter), "failed", "test_target.py"])["passed"])
        tool.write_text(f"#!/bin/sh\n# replaced\nexec {sys.executable} \"$@\"\n")
        self.refused("VERIFY_RUNNER_CHANGED", "GREEN", [str(tool), str(self.reporter), "passed", "test_target.py"])

    def test_legacy_red_without_runner_pairs_with_new_green(self):
        red = self.capture("RED", self.runner("failed", "test_target.py"))
        state = read_state(self.root)
        run = state["data"]["runs"]["run-1"]
        del run["verification_proofs"][red["id"]]["runner"]
        transact(self.root, state["version"], "legacy-red", {"kind": "fixture", "payload": {"runs": {"run-1": run}}})
        green = self.capture("GREEN", [str(Path(sys.executable)), str(self.reporter), "passed", "test_target.py"])
        self.assertTrue(green["passed"], green)
        self.assertIn("runner", green)

    def configure(self, operation, gates, **extra):
        request = self.tools / f"{operation}.json"
        request.write_text(json.dumps({"run_id": "run-1", "actor_id": "human", "gates": gates, **extra}))
        return subprocess.run([sys.executable, str(ENTRY), "harden", "configure", "--root", str(self.root),
                               "--operation-id", operation, "--input", str(request)], capture_output=True, text=True)

    def test_harden_configure_records_which_and_sha(self):
        self.update_run(status="active")
        bindir = self.tools / "bin"
        bindir.mkdir()
        check = bindir / "devflow-check"
        check.write_text("#!/bin/sh\necho ok\n")
        check.chmod(0o755)
        environment = {**os.environ, "PATH": f"{bindir}{os.pathsep}{os.environ['PATH']}"}
        with mock.patch.dict(os.environ, environment):
            result = self.configure("cfg", {"g": {"repo_id": "repo-1", "command": ["devflow-check", "--all"]}})
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            config = read_state(self.root)["data"]["runs"]["run-1"]["hardening_config"]["g"]
            self.assertEqual(config["runner"], {"which": str(check), "sha256": sha(check)})
            again = self.configure("cfg", {"g": {"repo_id": "repo-1", "command": ["devflow-check", "--all"]}})
            self.assertTrue(json.loads(again.stdout)["replayed"], again.stdout)
            # A configure operation recorded before runner identities existed still replays exactly.
            legacy = {"run_id": "run-1", "actor_id": "human",
                      "gates": {"g": {"repo_id": "repo-1", "command": ["devflow-check"], "contract": {"kind": "exit-status"}}}}
            transact(self.root, read_state(self.root)["version"], "legacy-cfg",
                     {"kind": "domain.harden.configure", "payload": {"request": legacy}})
            replay = self.configure("legacy-cfg", {"g": {"repo_id": "repo-1", "command": ["devflow-check"]}})
            self.assertTrue(json.loads(replay.stdout)["replayed"], replay.stdout)

    def test_noop_commands_refused(self):
        self.update_run(status="active")
        before = read_state(self.root)["version"]
        for index, command in enumerate((["true"], [":"], ["exit", "0"], ["exit 0"], ["/usr/bin/true"],
                                         ["true", "--verbose"], ["sh", "-c", "exit 0"], ["bash", "-c", ":"])):
            with self.subTest(command=command):
                result = self.configure(f"noop-{index}", {"g": {"repo_id": "repo-1", "command": command}})
                self.assertEqual(json.loads(result.stdout)["error"], "GATE_COMMAND_NOOP", result.stdout)
        self.assertEqual(read_state(self.root)["version"], before)


if __name__ == "__main__":
    unittest.main()
