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
from platform_runners import bare, make_runner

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

    def describe(self, result):
        # Diagnostic only: the result plus the captured output it references, so a CI failure names its cause.
        streams = {}
        for field in ("stdout_ref", "stderr_ref"):
            if result.get(field):
                streams[field] = (self.root / result[field]).read_bytes()[:4000].decode("utf-8", "replace")
        return json.dumps({"result": result, "streams": streams}, indent=1, default=str)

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

    def test_verification_does_not_read_inline_code_from_stdin(self):
        from test_subprocess_env_hardening import inline_code_on_stdin
        marker = self.tools / "inline-ran"
        with inline_code_on_stdin(f"open({str(marker)!r}, 'w').write('x')\n"):
            self.capture("RED", [sys.executable, "-", "test_target.py"])
        self.assertFalse(marker.exists(), "verification ran inline code read from stdin")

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
        tool = make_runner(self.tools, "runner", passthrough=True)
        self.assertTrue(self.capture("RED", [str(tool), str(self.reporter), "failed", "test_target.py"])["passed"])
        make_runner(self.tools, "runner", passthrough=True, salt="replaced")
        self.refused("VERIFY_RUNNER_CHANGED", "GREEN", [str(tool), str(self.reporter), "passed", "test_target.py"])

    def python_runner(self, directory, **options):
        return make_runner(directory, "verify-runner", passthrough=True, **options)

    def test_symlink_retargeted_after_hashing_is_refused(self):
        # Codex re-review 2 finding 2: GREEN hashed the approved symlink target, then launched the symlink, so a
        # retarget in between ran the replacement while recording the approved hash. Ruling R47: argv[0] is still
        # launched (symlinked venvs need it), and the retarget is detected after the run, so GREEN cannot pass.
        approved = self.python_runner(self.tools / "approved")
        marker = self.tools / "replacement-ran"
        replacement = self.python_runner(self.tools / "replacement", touch=marker)
        link = self.tools / "links" / approved.name
        link.parent.mkdir()
        link.symlink_to(approved)
        self.assertTrue(self.capture("RED", [str(link), str(self.reporter), "failed", "test_target.py"])["passed"])
        from workflow_lib import tool_execution
        real_started = tool_execution.started

        def retarget_then_start():
            link.unlink()
            link.symlink_to(replacement)
            return real_started()
        with mock.patch.object(tool_execution, "started", side_effect=retarget_then_start):
            green = self.capture("GREEN", [str(link), str(self.reporter), "passed", "test_target.py"])
        self.assertFalse(green["passed"], green)
        self.assertEqual(green["failure"], "VERIFY_RUNNER_CHANGED", green)
        proofs = read_state(self.root)["data"]["runs"]["run-1"].get("verification_proofs", {}).values()
        self.assertFalse([p for p in proofs if p.get("phase") == "GREEN" and p.get("passed")])

    def test_symlinked_runner_is_launched_by_its_argv0_path(self):
        # Ruling R47: a venv's bin/python is a symlink whose prefix comes from the path it is exec'd as, so
        # verification launches argv[0] as resolved, never its realpath.
        seen = self.tools / "seen"
        real = self.python_runner(self.tools / "base", argv0_to=seen)
        link = self.tools / "venv" / "bin" / real.name
        link.parent.mkdir(parents=True)
        link.symlink_to(real)
        red = self.capture("RED", [str(link), str(self.reporter), "failed", "test_target.py"])
        self.assertTrue(red["passed"], red)
        self.assertEqual(seen.read_text().strip(), str(link))
        self.assertEqual(red["runner"], {"path": str(link), "sha256": sha(real)})

    def test_relative_venv_interpreter_verifies_with_its_prefix(self):
        # Ruling R50: build verify accepts ./.venv/bin/python (its target is outside the repository), launches that
        # path so the venv prefix applies, and records it with the hash of the interpreter it runs.
        import test_subprocess_env_hardening as subprocess_env_tests
        venv, python = subprocess_env_tests.make_venv(self, self.repo)
        seen = self.tools / "seen-prefix"
        reporter = self.tools / "venv_report.py"
        reporter.write_text("import sys;open(sys.argv[2],'w').write(sys.prefix)\n" + REPORT)
        relative = "./" + python.relative_to(self.repo).as_posix()
        runner = {"path": str(self.repo.resolve() / relative[2:]), "sha256": sha(os.path.realpath(python))}
        for phase, outcome in (("RED", "failed"), ("GREEN", "passed")):
            with self.subTest(phase=phase):
                seen.unlink(missing_ok=True)
                proof = self.capture(phase, [relative, str(reporter), outcome, str(seen), "test_target.py"])
                self.assertTrue(proof["passed"], proof)
                self.assertEqual(proof["runner"], runner)
                self.assertEqual(os.path.realpath(seen.read_text()), os.path.realpath(venv))

    def test_venv_reached_by_leaving_and_returning_to_the_repository_is_not_found(self):
        # Codex re-review 4: build verify refuses a directory that leaves the repository and links back.
        import test_subprocess_env_hardening as subprocess_env_tests
        subprocess_env_tests.make_venv(self, self.repo)
        command = subprocess_env_tests.bounce_topology(self.repo, self.tools / "outside")
        proof = self.capture("RED", [command, str(self.reporter), "failed", "test_target.py"])
        self.assertFalse(proof["passed"], proof)
        self.assertEqual((proof["failure"], proof.get("message")), ("COMMAND_FAILED", "command not found"), proof)

    def test_runner_swapped_during_the_source_checks_is_refused(self):
        # The runner is hashed after the repository fingerprint, just before launch, so a swap during the
        # repository and source checks is compared with the RED runner instead of being run.
        tool = self.python_runner(self.tools / "approved")
        self.assertTrue(self.capture("RED", [str(tool), str(self.reporter), "failed", "test_target.py"])["passed"])
        from workflow_lib import evidence
        real_fingerprint = evidence.repository_fingerprint

        def swap_then_fingerprint(root):
            if b"swapped" not in tool.read_bytes():
                self.python_runner(self.tools / "approved", salt="swapped")
            return real_fingerprint(root)
        with mock.patch.object(evidence, "repository_fingerprint", side_effect=swap_then_fingerprint):
            self.refused("VERIFY_RUNNER_CHANGED", "GREEN", [str(tool), str(self.reporter), "passed", "test_target.py"])

    def test_interpreter_check_uses_the_selected_executable(self):
        # The shell check judges the very file that is launched: the command name is looked up once.
        shell = self.tools / "shell" / "verify-runner"
        shell.parent.mkdir()
        shell.symlink_to("/bin/sh")
        harmless = self.python_runner(self.tools / "harmless")
        from workflow_lib import evidence
        calls = []

        def switching(command, root, env):
            calls.append(list(command))
            return [str(shell if len(calls) == 1 else harmless), *command[1:]]
        with mock.patch.object(evidence, "resolve_command", side_effect=switching):
            self.refused("VERIFY_INTERPRETER_FORBIDDEN", "RED", ["verify-runner", str(self.reporter), "failed", "test_target.py"])
        self.assertEqual(calls, [["verify-runner", str(self.reporter), "failed", "test_target.py"]])

    def test_legacy_red_without_runner_pairs_with_new_green(self):
        red = self.capture("RED", self.runner("failed", "test_target.py"))
        state = read_state(self.root)
        run = state["data"]["runs"]["run-1"]
        del run["verification_proofs"][red["id"]]["runner"]
        transact(self.root, state["version"], "legacy-red", {"kind": "fixture", "payload": {"runs": {"run-1": run}}})
        green = self.capture("GREEN", [str(Path(sys.executable)), str(self.reporter), "passed", "test_target.py"])
        self.assertTrue(green["passed"], green)
        self.assertIn("runner", green)

    def test_wrapped_and_symlinked_interpreters_refused(self):
        link = self.tools / "harmless-name"
        link.symlink_to("/bin/bash")
        for command in (["env", "bash", "-c", "exit 1"], ["/usr/bin/env", "python3", "-c", "1"],
                        ["env", "-i", "-u", "HOME", "X=1", "sh", "-c", "1"], ["uv", "run", "python", "-c", "1"],
                        ["npx", "node", "-e", "1"], ["timeout", "5", "sh", "-c", "1"], ["nice", "-n", "5", "bash", "x"],
                        ["command", "bash", "x"], ["exec", "zsh", "x"], ["env", "timeout", "5", "env", "bash", "x"],
                        [str(link), "-c", "exit 1"], ["env", str(link), "-c", "exit 1"]):
            with self.subTest(command=command):
                self.refused("VERIFY_INTERPRETER_FORBIDDEN", "RED", [*command, "test_target.py"])
        from workflow_lib.subprocess_env import forbidden_interpreter
        for command in (["env", "python3", "script.py", "-c"], ["timeout", "5", "python3", "-m", "unittest"],
                        ["uv", "run", "pytest", "-c", "cfg"]):
            self.assertIsNone(forbidden_interpreter(command), command)

    def test_uncertain_launcher_forms_fail_closed(self):
        from workflow_lib.subprocess_env import forbidden_interpreter
        cases = {("env", "-", "bash", "-c", "x"): "env -", ("env", "-S", "bash -c x"): "env -S",
                 ("env", "--split-string=bash -c x"): "env --split-string", ("env", "-P", "/bin", "bash", "-c", "x"): "env -P",
                 ("env", "--frobnicate", "bash"): "env --frobnicate", ("npx", "-c", "bash -c x"): "npx -c",
                 ("npx", "--call", "bash -c x"): "npx --call", ("uv", "run", "--with-editable", ".", "bash", "-c", "x"): "uv run --with-editable",
                 ("uv", "run", "--mystery", "bash"): "uv run --mystery", ("timeout", "--odd", "5", "bash"): "timeout --odd",
                 ("nice", "-z", "bash"): "nice -z", ("command", "-v", "bash"): "command -v", ("exec", "-q", "bash"): "exec -q",
                 ("/usr/bin/env", "-S", "sh -c x"): "env -S"}
        for command, label in cases.items():
            with self.subTest(command=command):
                self.assertEqual(forbidden_interpreter(list(command)), label)
                self.refused("VERIFY_INTERPRETER_FORBIDDEN", "RED", [*command, "test_target.py"])
        # Recognised forms keep unwrapping, and an exact launcher form can be allow-listed.
        for command in (["env", "-i", "-u", "HOME", "--unset=PATH", "X=1", "python3", "s.py"], ["npx", "-y", "--package=x", "tool"],
                        ["timeout", "--signal=KILL", "-k", "1", "5", "python3", "s.py"], ["nice", "-n5", "python3", "s.py"],
                        ["uv", "run", "--with", "pytest", "--isolated", "pytest"]):
            self.assertIsNone(forbidden_interpreter(command), command)
        self.update_run(verify_interpreter_allow=["env -S"])
        # GNU env -S reads backslashes as escape sequences even inside single quotes (Windows CI: "invalid sequence '\h'
        # in -S"), so the split string uses forward-slash paths, which Windows accepts; quotes keep spaces literal.
        split = f"'{Path(sys.executable).as_posix()}' '{self.reporter.as_posix()}' failed"
        split_result = self.capture("RED", ["env", "-S", split, "test_target.py"])
        self.assertTrue(split_result["passed"], self.describe(split_result))
        from workflow_lib.subprocess_env import validate_interpreter_allow
        self.assertEqual(validate_interpreter_allow(["env -S", "uv run --mystery", "python -c"]), ["env -S", "uv run --mystery", "python -c"])
        with self.assertRaises(WorkflowError):
            validate_interpreter_allow(["sudo -s"])

    def test_repository_relative_symlink_to_shell_refused_directly_and_wrapped(self):
        (self.repo / "tools").mkdir()
        (self.repo / "tools" / "harmless-name").symlink_to("/bin/bash")
        (self.repo / "tools" / "runner").symlink_to(os.path.realpath(sys.executable))
        for command in (["tools/harmless-name", "-c", "x"], ["timeout", "5", "tools/harmless-name", "-c", "x"],
                        ["./tools/runner", "-c", "x"], ["env", "tools/runner", "-c", "x"]):
            with self.subTest(command=command):
                self.refused("VERIFY_INTERPRETER_FORBIDDEN", "RED", [*command, "test_target.py"])

    def test_uv_global_options_before_run_are_looked_through(self):
        from workflow_lib.subprocess_env import forbidden_interpreter
        for command, label in ((["uv", "-q", "run", "bash", "-c", "x"], "bash"),
                               (["uv", "--directory", ".", "run", "bash", "-c", "x"], "bash"),
                               (["uv", "--quiet", "run", "--", "bash", "-c", "x"], "bash"),
                               (["uv", "-q", "run", "--no-project", "bash", "-c", "x"], "bash"),
                               (["uv", "--color=never", "--python", "3.12", "run", "python", "-c", "x"], "python -c"),
                               (["uv", "--mystery", "run", "bash"], "uv --mystery"),
                               (["uv", "-x", "pip", "list"], "uv -x")):
            with self.subTest(command=command):
                self.assertEqual(forbidden_interpreter(command), label)
                self.refused("VERIFY_INTERPRETER_FORBIDDEN", "RED", [*command, "test_target.py"])
        for command in (["uv", "pip", "install", "bash"], ["uv", "-q", "pip", "list"], ["uv", "sync"]):
            self.assertIsNone(forbidden_interpreter(command), command)

    def test_uv_run_common_options_are_allowed(self):
        from workflow_lib.subprocess_env import forbidden_interpreter
        for command in (["uv", "run", "-m", "pytest", "tests/a.py"], ["uv", "run", "--module", "pytest", "-c", "cfg"],
                        ["uv", "run", "--script", "t.py"], ["uv", "run", "--all-groups", "--refresh", "--reinstall", "pytest"],
                        ["uv", "run", "--group", "dev", "--no-group", "lint", "--only-group", "test", "pytest"],
                        ["uv", "run", "-v", "--verbose", "-q", "--quiet", "--no-editable", "pytest"]):
            self.assertIsNone(forbidden_interpreter(command), command)
        self.assertEqual(forbidden_interpreter(["uv", "run", "--group", "dev", "bash", "-c", "x"]), "bash")

    def test_interpreter_names_compare_case_insensitively(self):
        from workflow_lib.subprocess_env import forbidden_interpreter
        self.assertEqual(forbidden_interpreter(["BASH", "-c", "x"]), "bash")
        self.assertEqual(forbidden_interpreter(["/bin/BASH", "-c", "x"]), "bash")
        self.assertEqual(forbidden_interpreter(["ENV", "Sh", "-c", "x"]), "sh")
        self.assertEqual(forbidden_interpreter(["Python3", "-c", "x"]), "python -c")

    PLATFORM_SHELLS = {
            "dash": (["dash", "-c", "x"], ["/usr/bin/DASH", "x.sh"]),
            "ksh": (["ksh", "-c", "x"], ["/bin/KSH", "x.sh"]),
            "mksh": (["mksh", "-c", "x"], ["/system/bin/mksh", "x.sh"]),
            "fish": (["fish", "-c", "x"], ["/usr/local/bin/Fish", "--command", "x"]),
            "cmd": (["cmd.exe", "/c", "x"], ["CMD", "/K", "x"], ["cmd", "/C", "x"], ["cmd", "/k", "x"],
                    ["C:\\Windows\\System32\\cmd.exe", "/c", "x"], ["c:/windows/system32/CMD.EXE", "/c", "x"]),
            "powershell": (["powershell.exe", "-Command", "x"], ["POWERSHELL", "-command", "x"],
                           ["powershell", "-enc", "AAAA"], ["powershell", "-EncodedCommand", "AAAA"],
                           ["powershell", "-File", "x.ps1"],
                           ["C:\\Windows\\System32\\WindowsPowerShell\\v1.0\\powershell.exe", "-c", "x"]),
            "pwsh": (["pwsh", "-c", "x"], ["pwsh.exe", "-Command", "x"], ["PWSH", "-EC", "AAAA"],
                     ["C:\\Program Files\\PowerShell\\7\\pwsh.exe", "-File", "x.ps1"],
                     ["/usr/local/microsoft/powershell/7/pwsh", "-command", "x"]),
    }

    def check_platform_shell(self, name):
        from workflow_lib.subprocess_env import forbidden_interpreter
        for command in self.PLATFORM_SHELLS[name]:
            with self.subTest(command=command[:2]):
                self.assertEqual(forbidden_interpreter(command), name)
                self.refused("VERIFY_INTERPRETER_FORBIDDEN", "RED", [*command, "test_target.py"])

    def test_platform_shell_dash_refused(self):
        self.check_platform_shell("dash")

    def test_platform_shell_ksh_refused(self):
        self.check_platform_shell("ksh")

    def test_platform_shell_mksh_refused(self):
        self.check_platform_shell("mksh")

    def test_platform_shell_fish_refused(self):
        self.check_platform_shell("fish")

    def test_platform_shell_cmd_refused(self):
        self.check_platform_shell("cmd")

    def test_platform_shell_powershell_refused(self):
        self.check_platform_shell("powershell")

    def test_platform_shell_pwsh_refused(self):
        self.check_platform_shell("pwsh")

    def test_platform_shell_behind_launcher_and_scripts(self):
        from workflow_lib.subprocess_env import forbidden_interpreter
        self.assertEqual(forbidden_interpreter(["env", "pwsh", "-c", "x"]), "pwsh")
        self.assertIsNone(forbidden_interpreter(["python3", "-B", "-m", "unittest", "cmd.py"]))

    def test_platform_shell_noop_gates_are_noops(self):
        from workflow_lib.subprocess_env import is_noop_command
        for command in (["cmd", "/c", "exit 0"], ["CMD.EXE", "/C", "exit"], ["pwsh", "-c", "exit 0"],
                        ["powershell.exe", "-Command", "exit 0"], ["dash", "-c", "true"], ["fish", "-c", ":"]):
            with self.subTest(command=command):
                self.assertTrue(is_noop_command(command))
        self.assertFalse(is_noop_command(["cmd", "/c", "echo hi"]))

    def test_windows_argv0_spellings_normalised(self):
        from workflow_lib.subprocess_env import forbidden_interpreter
        for command, name in ((["cmd.exe.", "/c", "x"], "cmd"), (["cmd.exe ", "/c", "x"], "cmd"),
                              (['"C:\\Windows\\System32\\cmd.exe"', "/c", "x"], "cmd"),
                              (["'pwsh'", "-c", "x"], "pwsh"), (["cmd.com", "/c", "x"], "cmd"),
                              (["pwsh.cmd", "-c", "x"], "pwsh"), (["powershell.bat", "-File", "x"], "powershell"),
                              (["pwsh.ps1", "-c", "x"], "pwsh"), (["C:\\x\\CMD.COM", "/k", "x"], "cmd")):
            with self.subTest(command=command[:2]):
                self.assertEqual(forbidden_interpreter(command), name)
        self.assertIsNone(forbidden_interpreter(["python3", "tool.cmd", "-c"]))

    def test_more_shells_and_busybox_refused(self):
        from workflow_lib.subprocess_env import forbidden_interpreter
        for name in ("ash", "csh", "tcsh", "rbash", "nu"):
            for command in ([name, "-c", "x"], [f"/usr/bin/{name.upper()}", "-c", "x"]):
                with self.subTest(command=command[:2]):
                    self.assertEqual(forbidden_interpreter(command), name)
        self.assertEqual(forbidden_interpreter(["nu", "--commands", "x"]), "nu")
        self.assertEqual(forbidden_interpreter(["busybox", "sh", "-c", "x"]), "sh")
        self.assertEqual(forbidden_interpreter(["/bin/BusyBox.exe", "ash", "-c", "x"]), "ash")
        self.assertIsNone(forbidden_interpreter(["busybox", "ls"]))

    def test_noop_matching_is_scoped_to_windows_shells(self):
        from workflow_lib.subprocess_env import is_noop_command
        for command in (["cmd", "/s", "/c", "exit 0"], ["pwsh", "-NoProfile", "-c", "exit 0"],
                        ["pwsh", "-co", "exit 0"], ["powershell", "-NoProfile", "-Command", "exit"],
                        ["cmd", "/c", "exit", "0"], ["nu", "-c", "true"], ["ash", "-c", ":"]):
            with self.subTest(command=command):
                self.assertTrue(is_noop_command(command))
        for command in (["bash", "-C", "true"], ["sh", "/c", "true"], ["bash", "-Command", "true"],
                        ["cmd", "/s", "/c", "echo hi"], ["pwsh", "-NoProfile", "-File", "exit 0"]):
            with self.subTest(command=command):
                self.assertFalse(is_noop_command(command))

    def test_allowlisted_platform_shell_accepted(self):
        from workflow_lib.evidence import refuse_inline_interpreter
        from workflow_lib.subprocess_env import validate_interpreter_allow
        names = ["dash", "ksh", "mksh", "fish", "cmd", "powershell", "pwsh"]
        try:
            self.assertEqual(validate_interpreter_allow(names), names)
        except WorkflowError as error:
            self.fail(f"allow-list refused: {error}")
        self.assertEqual(refuse_inline_interpreter(["C:\\Windows\\System32\\cmd.exe", "/c", "x"], ["cmd"]), "cmd")
        self.assertEqual(refuse_inline_interpreter(["PWSH.EXE", "-Command", "x"], ["pwsh"]), "pwsh")
        with self.assertRaises(WorkflowError):
            refuse_inline_interpreter(["pwsh", "-c", "x"], ["cmd"])

    def test_dot_slash_mention_binds_in_runner_config(self):
        (self.repo / "tests").mkdir()
        (self.repo / "tests" / "a.py").write_text("# locked\n")
        (self.repo / "dot.cfg").write_text("files = ./tests/a.py\n")
        (self.repo / "dotweak.cfg").write_text("files = x./tests/a.py\n")
        self.commit()
        self.assertTrue(self.capture("RED", self.runner("failed", "dot.cfg"), ("tests/a.py", "dot.cfg"))["passed"])
        self.assertTrue(self.capture("RED", self.runner("failed", "dot.cfg"), ("./tests/a.py", "dot.cfg"))["passed"])
        self.refused("VERIFY_ARGV_UNBOUND", "RED", self.runner("failed", "dotweak.cfg"), ("tests/a.py", "dotweak.cfg"))

    def test_binding_is_separator_independent(self):
        import ntpath
        from workflow_lib import evidence
        command, paths = ['runner', 'dot.cfg'], ['tests/a.py', 'dot.cfg']
        with mock.patch.object(evidence.os, 'path', ntpath):
            for content in (b'./tests/a.py\n', b'tests\\a.py', b'.\\tests\\a.py'):
                with self.subTest(content=content):
                    self.assertIsNone(evidence.bind_argv_inputs(command, paths, {'dot.cfg': content}))
            for content in (b'xtests/a.py', b'xtests\\a.py', b'tests/a.pyc'):
                with self.subTest(content=content), self.assertRaises(WorkflowError) as caught:
                    evidence.bind_argv_inputs(command, paths, {'dot.cfg': content})
                self.assertEqual(caught.exception.code, 'VERIFY_ARGV_UNBOUND')
        # POSIX: `/` is the only separator and a backslash is an ordinary name character.
        if os.name != 'nt':
            for content in (b'tests\\a.py', b'.\\tests\\a.py'):
                with self.subTest(posix_config=content), self.assertRaises(WorkflowError) as caught:
                    evidence.bind_argv_inputs(command, paths, {'dot.cfg': content})
                self.assertEqual(caught.exception.code, 'VERIFY_ARGV_UNBOUND')
            with self.assertRaises(WorkflowError) as caught:
                evidence.bind_argv_inputs(['runner', 'tests\\a.py'], ['tests/a.py'], {})
            self.assertEqual(caught.exception.code, 'VERIFY_ARGV_UNBOUND')
            with self.assertRaises(WorkflowError):
                evidence.bind_argv_inputs(['runner', 'a/b.py'], ['a\\b.py'], {})
            self.assertIsNone(evidence.bind_argv_inputs(command, paths, {'dot.cfg': b'./tests/a.py'}))

    def test_node_option_value_forms_refused(self):
        for command in (["node", "--eval=1", "test_target.py"], ["node", "--print=1", "test_target.py"]):
            with self.subTest(command=command):
                self.refused("VERIFY_INTERPRETER_FORBIDDEN", "RED", command)

    def test_runner_config_binding_requires_path_boundary(self):
        (self.repo / "tests").mkdir()
        (self.repo / "tests" / "a.py").write_text("# locked\n")
        for index, text in enumerate(("tests/a.pyc", "tests/a.py.bak", "xtests/a.py", "attests/a.py_old")):
            (self.repo / f"weak{index}.cfg").write_text(f"files = {text}\n")
        (self.repo / "good.cfg").write_text('files = ["tests/a.py"]\n')
        self.commit()
        for index in range(4):
            with self.subTest(config=index):
                self.refused("VERIFY_ARGV_UNBOUND", "RED", self.runner("failed", f"weak{index}.cfg"),
                             ("tests/a.py", f"weak{index}.cfg"))
        self.assertTrue(self.capture("RED", self.runner("failed", "good.cfg"), ("tests/a.py", "good.cfg"))["passed"])

    def test_pytest_node_id_binds_its_path(self):
        self.refused("VERIFY_ARGV_UNBOUND", "RED", self.runner("failed", "test_target.pyx::test_target"))
        self.assertTrue(self.capture("RED", self.runner("failed", "test_target.py::test_target"))["passed"])

    def test_allowlist_entry_is_bound_from_red_to_green(self):
        inline = lambda outcome: [sys.executable, "-c", REPORT, outcome, "test_target.py"]
        self.update_run(verify_interpreter_allow=["python -c"])
        red = self.capture("RED", inline("failed"))
        self.assertEqual(red["interpreter_allowed"], "python -c")
        self.refused("VERIFY_INTERPRETER_FORBIDDEN", "GREEN", self.runner("passed", "test_target.py"))
        green = self.capture("GREEN", inline("passed"))
        self.assertTrue(green["passed"], green)
        self.assertEqual(green["interpreter_allowed"], "python -c")

    def test_allowlist_widened_after_red_refuses_inline_green(self):
        red = self.capture("RED", self.runner("failed", "test_target.py"))
        self.assertNotIn("interpreter_allowed", red)
        self.update_run(verify_interpreter_allow=["python -c"])
        self.refused("VERIFY_INTERPRETER_FORBIDDEN", "GREEN", [sys.executable, "-c", REPORT, "passed", "test_target.py"])

    def test_pre_gate3_red_pairs_with_allowlisted_green(self):
        red = self.capture("RED", self.runner("failed", "test_target.py"))
        state = read_state(self.root)
        run = state["data"]["runs"]["run-1"]
        del run["verification_proofs"][red["id"]]["runner"]
        run["verify_interpreter_allow"] = ["python -c"]
        transact(self.root, state["version"], "legacy-red", {"kind": "fixture", "payload": {"runs": {"run-1": run}}})
        green = self.capture("GREEN", [sys.executable, "-c", REPORT, "passed", "test_target.py"])
        self.assertTrue(green["passed"], green)

    def configure(self, operation, gates, **extra):
        request = self.tools / f"{operation}.json"
        request.write_text(json.dumps({"run_id": "run-1", "actor_id": "human", "gates": gates, **extra}))
        return subprocess.run([sys.executable, str(ENTRY), "harden", "configure", "--root", str(self.root),
                               "--operation-id", operation, "--input", str(request)], capture_output=True, text=True)

    def test_harden_configure_records_which_and_sha(self):
        self.update_run(status="active")
        bindir = self.tools / "bin"
        bindir.mkdir()
        check = make_runner(bindir, "devflow-check", stdout="ok\n")
        environment = {**os.environ, "PATH": f"{bindir}{os.pathsep}{os.environ['PATH']}"}
        with mock.patch.dict(os.environ, environment):
            result = self.configure("cfg", {"g": {"repo_id": "repo-1", "command": [bare("devflow-check"), "--all"]}})
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            config = read_state(self.root)["data"]["runs"]["run-1"]["hardening_config"]["g"]
            self.assertEqual(config["runner"], {"which": str(check), "sha256": sha(check)})
            again = self.configure("cfg", {"g": {"repo_id": "repo-1", "command": [bare("devflow-check"), "--all"]}})
            self.assertTrue(json.loads(again.stdout)["replayed"], again.stdout)
            # A configure operation recorded before runner identities existed still replays exactly.
            legacy = {"run_id": "run-1", "actor_id": "human",
                      "gates": {"g": {"repo_id": "repo-1", "command": [bare("devflow-check")], "contract": {"kind": "exit-status"}}}}
            from workflow_lib import store  # committed history: fresh appends now need a runner identity
            with mock.patch.object(store, "_guard_fresh_markers"):
                transact(self.root, read_state(self.root)["version"], "legacy-cfg",
                         {"kind": "domain.harden.configure", "payload": {"request": legacy}})
            replay = self.configure("legacy-cfg", {"g": {"repo_id": "repo-1", "command": [bare("devflow-check")]}})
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
