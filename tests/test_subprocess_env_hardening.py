import ast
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
from workflow_lib.store import WorkflowError
from platform_runners import abs_path, bare, make_runner

REAL_RUN = subprocess.run
PINNED_LEGACY_HASH = "e051d1b3004d6b8dc508aac9b47c122c325180d39c6caf3473b95a4f2ce7c42d"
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


# Ruling R50: exits 0 only when run with the venv's prefix, and writes the prefix it saw (outside the repository).
PREFIX_CHECK = ("import os,sys\nopen(sys.argv[1], 'w').write(sys.prefix)\n"
                "sys.exit(0 if os.path.realpath(sys.prefix) == os.path.realpath(sys.argv[2]) else 3)\n")


# A venv's interpreter directory and file name on this platform (Scripts\\python.exe on Windows).
VENV_BIN, VENV_PYTHON = ("Scripts", "python.exe") if os.name == "nt" else ("bin", "python")


class _NamedOs:
    """``os`` with another ``name``, swapped into subprocess_env only: pathlib keeps the real ``os``."""

    def __init__(self, name):
        self.name = name

    def __getattr__(self, attribute):
        return getattr(os, attribute)


def simulated_nt(pathext=".com;.exe"):
    """Simulated Windows for resolve_command: os.name 'nt' there and a lower-case PATHEXT (the host file system
    may be case-sensitive). Real Windows CI is the native evidence."""
    from workflow_lib import subprocess_env
    stack = contextlib.ExitStack()
    stack.enter_context(mock.patch.object(subprocess_env, "os", _NamedOs("nt")))
    stack.enter_context(mock.patch.dict(os.environ, {"PATHEXT": pathext}))
    return stack


def outside_interpreter(python: Path) -> str:
    """A venv interpreter's link target outside the repository: POSIX venv links point at the base interpreter;
    a Windows venv's python.exe is a copy inside the venv, so its link target is the running interpreter."""
    return os.path.realpath(sys.executable if os.name == "nt" else python)


def make_venv(test, repo: Path, name: str = ".venv"):
    """A real venv at repo/name (skipped when venv creation fails) and its interpreter; kept out of git."""
    venv = repo / name
    made = REAL_RUN([sys.executable, "-m", "venv", "--without-pip", str(venv)], capture_output=True, text=True)
    interpreter = venv / VENV_BIN / VENV_PYTHON
    if made.returncode != 0 or not interpreter.exists():
        test.skipTest(f"cannot create a venv with {sys.executable} -m venv: {made.stderr.strip()}")
    exclude = repo / ".git" / "info" / "exclude"
    if exclude.parent.is_dir():
        with exclude.open("a") as handle:
            handle.write(f"/{name}/\n")
    return venv, interpreter


def bounce_topology(repo: Path, outside: Path) -> str:
    """Codex re-review 4: <repo>/bounce -> outside/venv, whose bin (Scripts) and pyvenv.cfg link back into <repo>/.venv.

    The command's final directory and marker resolve inside the repository, but `bounce` leaves it."""
    venv = outside / "venv"
    venv.mkdir(parents=True)
    (venv / VENV_BIN).symlink_to(repo / ".venv" / VENV_BIN, target_is_directory=True)
    (venv / "pyvenv.cfg").symlink_to(repo / ".venv" / "pyvenv.cfg")
    (repo / "bounce").symlink_to(venv, target_is_directory=True)
    exclude_from_git(repo, "/bounce")
    return f"./bounce/{VENV_BIN}/{VENV_PYTHON}"


def exclude_from_git(repo: Path, pattern: str) -> None:
    exclude = repo / ".git" / "info" / "exclude"
    if exclude.parent.is_dir():
        with exclude.open("a") as handle:
            handle.write(pattern + "\n")


def commit_prefix_check(repo: Path, name: str = "check.py") -> None:
    (repo / name).write_text(PREFIX_CHECK)
    REAL_RUN(["git", "add", name], cwd=repo, check=True)
    REAL_RUN(["git", "-c", "user.name=x", "-c", "user.email=x@y", "commit", "-qm", "prefix check"], cwd=repo, check=True)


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
        path = abs_path("/p")  # a bare "/p" has no drive on Windows, so minimal_env would drop it
        self.assertEqual(worker_environment({"PATH": path, "HOME": "/h", "GITHUB_TOKEN": "x", "LANG": "C"}),
                         {"PATH": path, "HOME": "/h", "LANG": "C"})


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
        runner = make_runner(repo / "bin", "check", stdout="ok\n")
        REAL_RUN(["git", "add", "."], cwd=repo, check=True)
        REAL_RUN(["git", "-c", "user.name=x", "-c", "user.email=x@y", "commit", "-qm", "bin"], cwd=repo, check=True)
        elsewhere = self.root / "elsewhere"
        elsewhere.mkdir()
        (elsewhere / "bin").mkdir()
        make_runner(elsewhere / "bin", "check", exit_code=9)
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
        self.assertEqual([c[0] for c in calls if c[0] != "git"], [str(repo.resolve() / "bin" / runner.name)])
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

    def test_bare_command_executes_the_path_binary_that_was_checked(self):
        from workflow_lib.hardening import verify_gate
        repo = git_repo(self.root / "repo")
        bindir = self.root / "bin"
        bindir.mkdir()
        tool = make_runner(bindir, "devflow-check-tool", stdout="ok\n")
        calls = []

        def spy(argv, **kwargs):
            calls.append(argv)
            return REAL_RUN(argv, **kwargs)
        with mock.patch.dict(os.environ, {"PATH": f"{bindir}{os.pathsep}{os.environ['PATH']}"}), \
                mock.patch("subprocess.run", spy):
            result = verify_gate(repo, "r", "g", [bare("devflow-check-tool")])
        self.assertTrue(result["passed"], result)
        self.assertEqual(result["argv"], [bare("devflow-check-tool")])
        self.assertEqual([c[0] for c in calls if c[0] != "git"], [str(tool)])

    def test_relative_command_cannot_leave_the_repository(self):
        from workflow_lib.hardening import verify_gate
        repo = git_repo(self.root / "repo")
        outside = self.root / "outside"
        outside.mkdir()
        tool = outside / "check"
        tool.write_text("#!/bin/sh\nexit 0\n")
        tool.chmod(0o755)
        (repo / "link").symlink_to(outside)
        (repo / "sneaky").symlink_to(tool)
        REAL_RUN(["git", "add", "."], cwd=repo, check=True)
        REAL_RUN(["git", "-c", "user.name=x", "-c", "user.email=x@y", "commit", "-qm", "links"], cwd=repo, check=True)
        for command in ("../outside/check", "link/check", "./sneaky"):
            with self.subTest(command=command):
                self.assertEqual(verify_gate(repo, "r", "g", [command])["failure"], "COMMAND_UNAVAILABLE")

    def test_worker_names_are_defined_once_in_subprocess_env(self):
        import inspect
        from workflow_lib import native_models, subprocess_env
        self.assertEqual(subprocess_env.WORKER_BASE_NAMES, ("PATH", "HOME", "LANG"))
        self.assertIs(native_models.WORKER_BASE_NAMES, subprocess_env.WORKER_BASE_NAMES)
        self.assertIs(native_models.WORKER_WINDOWS_NAMES, subprocess_env.WORKER_WINDOWS_NAMES)
        self.assertTrue(hasattr(subprocess_env, "WORKER_CLAUDE_NAMES"), "worker-only names belong in subprocess_env")
        self.assertIs(getattr(native_models, "WORKER_CLAUDE_NAMES", None), subprocess_env.WORKER_CLAUDE_NAMES)
        self.assertNotIn("CLAUDE_CONFIG_DIR", subprocess_env.BASE_NAMES)  # worker-only, not gate/test commands
        self.assertNotIn("SYSTEMROOT", inspect.getsource(native_models))
        windows = set(subprocess_env.WINDOWS_NAMES)
        self.assertTrue({"SYSTEMROOT", "COMSPEC", "PATHEXT", "WINDIR", "SystemDrive", "ProgramData", "ProgramFiles",
                         *subprocess_env.WORKER_WINDOWS_NAMES} <= windows)
        self.assertTrue({"PATH", "HOME", "LANG", "LC_ALL", "TMPDIR"} <= set(subprocess_env.BASE_NAMES))

    def test_github_passes_gh_auth_host_and_proxy_settings(self):
        from workflow_lib.github_pr import GithubClient
        names = ["GH_HOST", "GH_ENTERPRISE_TOKEN", "GH_CONFIG_DIR", "XDG_CONFIG_HOME", "DBUS_SESSION_BUS_ADDRESS",
                 "HTTPS_PROXY", "HTTP_PROXY", "NO_PROXY", "SSL_CERT_FILE"]
        calls = []

        def fake(argv, **kwargs):
            calls.append(kwargs)
            return subprocess.CompletedProcess(argv, 0, stdout="{}", stderr="")
        with mock.patch.dict(os.environ, {name: "v-" + name for name in names}), mock.patch("subprocess.run", fake):
            GithubClient().api("GET", "/x")
        env = calls[0]["env"]
        for name in names:
            self.assertEqual(env.get(name), "v-" + name)
        self.assertNotIn("AWS_SECRET_ACCESS_KEY", env)

    def test_env_allow_is_validated_through_the_configure_reducer(self):
        from workflow_lib.journal_domains import reduce_event

        def configure(env_allow):
            state = {"runs": {"r": {"status": "active", "plan": {"work_items": [{"repo_id": "repo"}]}}},
                     "repositories": {"repo": {"location": "/owned"}}}
            request = {"run_id": "r", "actor_id": "human", "gates": {"g": {
                "repo_id": "repo", "command": [sys.executable], "env_allow": env_allow}}}
            return state, reduce_event(state, "domain.harden.configure", {"request": request}, 0)
        for bad in ("JAVA_HOME", ["A=B"], [3], ["X", "X"]):
            with self.subTest(bad=bad), self.assertRaises(WorkflowError) as caught:
                configure(bad)
            self.assertEqual(caught.exception.code, "INVALID_GATE_ENV_ALLOW")
        state, first = configure(["JAVA_HOME"])
        _, second = configure(["JAVA_HOME", "VIRTUAL_ENV"])
        self.assertEqual(state["runs"]["r"]["hardening_config"]["g"]["env_allow"], ["JAVA_HOME"])
        self.assertNotEqual(first["config_hash"], second["config_hash"])


import contextlib


@contextlib.contextmanager
def inline_code_on_stdin(code: str):
    """Put `code` on this process's fd 0, as a parent shell might, so an inheriting `-` script would run it."""
    with tempfile.TemporaryFile() as source:
        source.write(code.encode("utf-8"))
        source.seek(0)
        saved = os.dup(0)
        os.dup2(source.fileno(), 0)
        try:
            yield
        finally:
            os.dup2(saved, 0)
            os.close(saved)


class RunnerInputTests(unittest.TestCase):
    """Runner inputs: commands get no stdin (`python3 - t.py` cannot run inline code); relative PATH entries resolve in the repository."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.repo = git_repo(Path(temp.name) / "repo")
        self.marker = Path(temp.name) / "inline-ran"
        self.code = f"open({str(self.marker)!r}, 'w').write('x')\n"

    def test_relative_path_entry_resolves_against_the_repository(self):
        from workflow_lib.subprocess_env import resolve_command
        tool = make_runner(self.repo / "bin", "devflow-relative-tool")
        decoy_root = Path(tempfile.mkdtemp(dir=self.repo.parent))
        make_runner(decoy_root / "bin", "devflow-relative-tool", exit_code=1)
        here = os.getcwd()
        os.chdir(decoy_root)
        self.addCleanup(os.chdir, here)
        resolved = resolve_command([bare("devflow-relative-tool"), "x"], self.repo, {"PATH": "bin"})
        self.assertEqual(resolved, [str(tool.resolve()), "x"])

    def test_extensionless_relative_command_resolves_through_pathext(self):
        from workflow_lib.subprocess_env import resolve_command
        tools = self.repo / "tools"
        tools.mkdir()
        (tools / "check.exe").write_bytes(b"x")
        (tools / "check.exe").chmod(0o755)
        outside = Path(self.marker.parent) / "outside"
        outside.mkdir()
        (outside / "evil.exe").write_bytes(b"x")
        (outside / "evil.exe").chmod(0o755)
        (tools / "evil.exe").symlink_to(outside / "evil.exe")
        (self.repo / "leave").symlink_to(outside, target_is_directory=True)
        base = self.repo.resolve()
        with simulated_nt():
            for command in ("./tools/check", "tools/check"):
                self.assertEqual(resolve_command([command, "a"], self.repo, {}),
                                 [str(base / "tools" / "check.exe"), "a"], command)
            self.assertEqual(resolve_command([str(base / "tools" / "check")], self.repo, {}),
                             [str(base / "tools" / "check.exe")])
            self.assertEqual(resolve_command(["./tools/check"], self.repo, {"PATHEXT": ".exe"}),
                             [str(base / "tools" / "check.exe")])
            # Confinement still applies to the resolved file: a file link or a directory link leaving the repository.
            for command in ("./tools/evil", "./leave/evil", "./tools/missing", "./tools"):
                self.assertIsNone(resolve_command([command], self.repo, {}), command)
        # Not Windows (simulated on every host): no PATHEXT search.
        from workflow_lib import subprocess_env
        with mock.patch.object(subprocess_env, "os", _NamedOs("posix")), \
                mock.patch.dict(os.environ, {"PATHEXT": ".com;.exe"}):
            self.assertIsNone(resolve_command(["./tools/check"], self.repo, {}))

    def test_extensionless_command_spells_the_on_disk_name(self):
        from workflow_lib.subprocess_env import resolve_command
        (self.repo / "tools").mkdir()
        (self.repo / "tools" / "check.exe").write_bytes(b"x")
        (self.repo / "tools" / "check.exe").chmod(0o755)
        if not (self.repo / "tools" / "CHECK.EXE").exists():
            self.skipTest("a case-sensitive file system cannot find the upper-case spelling")
        with simulated_nt(".COM;.EXE"):
            self.assertEqual(resolve_command(["./tools/check"], self.repo, {}),
                             [str(self.repo.resolve() / "tools" / "check.exe")])

    def test_gate_command_does_not_read_inline_code_from_stdin(self):
        from workflow_lib.hardening import verify_gate
        with inline_code_on_stdin(self.code):
            verify_gate(self.repo, "r", "g", [sys.executable, "-", "t.py"])
        self.assertFalse(self.marker.exists(), "the gate ran inline code read from stdin")

    def test_verifier_command_does_not_read_inline_code_from_stdin(self):
        from workflow_lib import verifiers
        with inline_code_on_stdin(self.code):
            verifiers._run([sys.executable, "-", "t.py"], self.repo, 10)
        self.assertFalse(self.marker.exists(), "the verifier ran inline code read from stdin")


class VenvCommandTests(unittest.TestCase):
    """Ruling R50: a venv interpreter keeps its launch path (and so its prefix) however the command names it."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.temp = Path(temp.name)
        self.repo = git_repo(self.temp / "repo")
        self.venv, self.python = make_venv(self, self.repo)
        commit_prefix_check(self.repo)
        self.seen = self.temp / "seen-prefix"

    def test_venv_interpreter_gate_keeps_its_prefix_for_every_command_form(self):
        from workflow_lib.hardening import verify_gate
        from workflow_lib.subprocess_env import resolve_command
        relative = self.python.relative_to(self.repo).as_posix()
        lexical = str(self.repo.resolve() / relative)
        path = f"{self.python.parent}{os.pathsep}{os.environ.get('PATH', '')}"
        forms = {"./" + relative: (lexical, {}), relative: (lexical, {}),
                 str(self.python): (str(self.python), {}), "python": (str(self.python), {"PATH": path})}
        for command, (launched, environment) in forms.items():
            with self.subTest(command=command), mock.patch.dict(os.environ, environment):
                self.seen.unlink(missing_ok=True)
                argv = [command, "check.py", str(self.seen), str(self.venv)]
                self.assertEqual(resolve_command(argv, self.repo, {"PATH": os.environ["PATH"]}),
                                 [launched, *argv[1:]])
                result = verify_gate(self.repo, "r", "g", argv)
                self.assertTrue(result["passed"], result)
                self.assertEqual(os.path.realpath(self.seen.read_text()), os.path.realpath(self.venv))
                self.assertEqual(result["runner"]["path"], launched)
                self.assertEqual(result["runner"]["sha256"],
                                 hashlib.sha256(Path(os.path.realpath(self.python)).read_bytes()).hexdigest())

    def test_windows_scripts_spelling_is_the_on_disk_name(self):
        from workflow_lib.subprocess_env import resolve_command
        scripts = self.temp / "other" / "Scripts"
        scripts.mkdir(parents=True)
        (scripts / "python.exe").write_bytes(b"x")
        (scripts / "python.exe").chmod(0o755)
        for pathext in (".com;.exe", ".COM;.EXE"):
            if pathext.isupper() and not (scripts / "PYTHON.EXE").exists():
                continue  # a case-sensitive file system cannot find the upper-case spelling
            with self.subTest(pathext=pathext), simulated_nt(pathext):
                for name in ("python", "python.exe"):
                    self.assertEqual(resolve_command([name, "-V"], self.repo, {"PATH": str(scripts)}),
                                     [str(scripts / "python.exe"), "-V"])

    def test_bare_name_resolves_through_pathext(self):
        from workflow_lib.subprocess_env import resolve_command
        d = self.temp / "bins"
        d.mkdir()
        (d / "check.exe").write_bytes(b"x")
        (d / "check.exe").chmod(0o755)
        with simulated_nt():
            self.assertEqual(resolve_command(["check"], self.repo, {"PATH": str(d)})[0], str(d / "check.exe"))
            self.assertIsNone(resolve_command(["absent"], self.repo, {"PATH": str(d)}))

    def test_in_repository_relative_link_is_launched_by_its_own_path(self):
        from workflow_lib.hardening import verify_gate
        seen = self.temp / "seen-argv0"
        real = make_runner(self.repo / "tools", "real-check", argv0_to=seen)
        # On Windows the link is check.exe (the on-disk file ./tools/check resolves to through PATHEXT).
        link = "check" + real.suffix
        (self.repo / "tools" / link).symlink_to(real.name)
        REAL_RUN(["git", "add", "."], cwd=self.repo, check=True)
        REAL_RUN(["git", "-c", "user.name=x", "-c", "user.email=x@y", "commit", "-qm", "tools"], cwd=self.repo, check=True)
        result = verify_gate(self.repo, "r", "g", ["./tools/check"])
        self.assertTrue(result["passed"], result)
        self.assertEqual(seen.read_text().strip(), str(self.repo.resolve() / "tools" / link))

    def test_outside_link_without_pyvenv_cfg_is_unavailable(self):
        from workflow_lib.hardening import verify_gate
        fake = self.repo / "fake" / VENV_BIN
        fake.mkdir(parents=True)
        (fake / VENV_PYTHON).symlink_to(outside_interpreter(self.python))
        for command in (f"./fake/{VENV_BIN}/{VENV_PYTHON}", f"fake/{VENV_BIN}/{VENV_PYTHON}"):
            with self.subTest(command=command):
                result = verify_gate(self.repo, "r", "g", [command, "check.py", str(self.seen), str(self.venv)])
                self.assertEqual(result["failure"], "COMMAND_UNAVAILABLE", result)
        self.assertFalse(self.seen.exists())

    def test_venv_reached_through_a_directory_symlink_is_refused(self):
        from workflow_lib.hardening import verify_gate
        outside = self.temp / "outside"
        outside.mkdir()
        _, outside_python = make_venv(self, outside, "venv")
        (self.repo / "linked").symlink_to(outside / "venv", target_is_directory=True)
        relative = outside_python.relative_to(outside / "venv").as_posix()
        for command in ("./linked/" + relative, "linked/" + relative, "./linked/../.venv/../../outside/venv/" + relative):
            with self.subTest(command=command):
                result = verify_gate(self.repo, "r", "g", [command, "check.py", str(self.seen), str(self.venv)])
                self.assertEqual(result["failure"], "COMMAND_UNAVAILABLE", result)
        self.assertFalse(self.seen.exists())

    def outside_tool(self):
        tool = self.temp / "outside-tools" / "curl"
        tool.parent.mkdir(exist_ok=True)
        tool.write_text("#!/bin/sh\nexit 0\n")
        tool.chmod(0o755)
        return tool

    def test_venv_exception_needs_a_bin_or_scripts_directory(self):
        # Review M1: a pyvenv.cfg at the repository root does not make ./tool/curl a venv interpreter.
        from workflow_lib.hardening import verify_gate
        from workflow_lib.subprocess_env import resolve_command
        (self.repo / "pyvenv.cfg").write_text("home = /usr/bin\n")
        (self.repo / "tool").mkdir()
        (self.repo / "tool" / "curl").symlink_to(self.outside_tool())
        for command in ("./tool/curl", "tool/curl"):
            with self.subTest(command=command):
                self.assertIsNone(resolve_command([command], self.repo, {"PATH": os.defpath}))
                self.assertEqual(verify_gate(self.repo, "r", "g", [command])["failure"], "COMMAND_UNAVAILABLE")

    def test_linked_pyvenv_cfg_outside_the_repository_is_refused(self):
        from workflow_lib.subprocess_env import resolve_command
        outside_cfg = self.temp / "outside-pyvenv.cfg"
        outside_cfg.write_text("home = /usr/bin\n")
        (self.repo / "lcfg" / VENV_BIN).mkdir(parents=True)
        (self.repo / "lcfg" / "pyvenv.cfg").symlink_to(outside_cfg)
        (self.repo / "lcfg" / VENV_BIN / VENV_PYTHON).symlink_to(outside_interpreter(self.python))
        self.assertIsNone(resolve_command([f"./lcfg/{VENV_BIN}/{VENV_PYTHON}"], self.repo, {"PATH": os.defpath}))

    def test_repository_root_link_cannot_use_a_marker_above_the_repository(self):
        # The marker would be the repository's parent; a root named bin (Scripts) is checked too, so only the
        # marker refuses it.
        from workflow_lib.subprocess_env import resolve_command
        base = outside_interpreter(self.python)
        (self.repo / VENV_PYTHON).symlink_to(base)
        (self.temp / "pyvenv.cfg").write_text("home = /usr/bin\n")
        self.assertIsNone(resolve_command(["./" + VENV_PYTHON], self.repo, {"PATH": os.defpath}))
        holder = self.temp / "holder"
        bin_repo = git_repo(holder / VENV_BIN)
        (holder / "pyvenv.cfg").write_text("home = /usr/bin\n")
        (bin_repo / VENV_PYTHON).symlink_to(base)
        self.assertIsNone(resolve_command(["./" + VENV_PYTHON], bin_repo, {"PATH": os.defpath}))

    def test_repository_root_and_directories_are_unavailable(self):
        from workflow_lib.subprocess_env import resolve_command
        for command in ("./", "./.venv/..", f".venv/{VENV_BIN}/", f"./.venv/{VENV_BIN}/."):
            with self.subTest(command=command):
                self.assertIsNone(resolve_command([command], self.repo, {"PATH": os.defpath}))

    def test_directory_that_leaves_and_returns_to_the_repository_is_refused(self):
        from workflow_lib.hardening import verify_gate
        from workflow_lib.subprocess_env import resolve_command
        command = bounce_topology(self.repo, self.temp / "outside")
        argv = [command, "check.py", str(self.seen), str(self.venv)]
        self.assertIsNone(resolve_command(argv, self.repo, {"PATH": os.defpath}))
        self.assertEqual(verify_gate(self.repo, "r", "g", argv)["failure"], "COMMAND_UNAVAILABLE")
        self.assertFalse(self.seen.exists())

    def test_in_repository_directory_link_to_the_venv_is_allowed(self):
        from workflow_lib.hardening import verify_gate
        from workflow_lib.subprocess_env import resolve_command
        (self.repo / "alias").symlink_to(".venv", target_is_directory=True)
        exclude_from_git(self.repo, "/alias")
        suffix = self.python.relative_to(self.venv)
        argv = ["./alias/" + suffix.as_posix(), "check.py", str(self.seen), str(self.venv)]
        self.assertEqual(resolve_command(argv, self.repo, {"PATH": os.defpath}),
                         [str(self.repo.resolve() / "alias" / suffix), *argv[1:]])
        result = verify_gate(self.repo, "r", "g", argv)
        self.assertTrue(result["passed"], result)
        self.assertEqual(os.path.realpath(self.seen.read_text()), os.path.realpath(self.venv))


class TypedClientHashTests(unittest.TestCase):
    def test_absent_env_allow_keeps_the_pre_change_client_hash(self):
        from argparse import Namespace
        from commands.build import typed_client_hash
        from workflow_lib.document_units import digest
        args = dict(command="build", build_command="verify-iac-plan", root="/r", run_id="run-1", attempt_id="a",
                    plan_argv_json="[\"p\"]", policy_argv_json="[\"q\"]", timeout=900, operation_id="op")
        legacy = digest(args)
        self.assertEqual(typed_client_hash(Namespace(**args, env_allow_json=None)), legacy)
        self.assertEqual(legacy, PINNED_LEGACY_HASH)
        self.assertNotEqual(typed_client_hash(Namespace(**args, env_allow_json='["JAVA_HOME"]')), legacy)


class EvidenceEnvAllowTests(unittest.TestCase):
    def test_verify_cli_env_allow_reaches_command_and_is_recorded(self):
        from test_evidence import EvidenceTests, ENTRY
        from workflow_lib.store import read_state
        case = EvidenceTests("test_build_command_records_proof_and_rejects_stale_tokens")
        case.setUp()
        self.addCleanup(case.tearDown)
        script = ("import json,os;ok='JAVA_HOME' in os.environ and 'GITHUB_TOKEN' not in os.environ;"
                  "print(json.dumps({'tests':[{'id':'test_target','outcome':'failed' if ok else 'passed'}]}));"
                  "raise SystemExit(1 if ok else 0)")
        environment = {**os.environ, "JAVA_HOME": "/opt/java", "GITHUB_TOKEN": "secret"}

        def verify(*extra):
            return subprocess.run([sys.executable, str(ENTRY), "build", "verify", "--root", str(case.root),
                "--run-id", "run-1", "--attempt-id", "attempt-1", "--phase", "red",
                "--argv-json", json.dumps([sys.executable, "-c", script, "test_target.py"]), "--test-path", "test_target.py",
                "--target-id", "test_target", *extra], capture_output=True, text=True, env=environment)
        denied = json.loads(verify().stdout)
        self.assertFalse(denied["passed"])
        allowed = json.loads(verify("--env-allow-json", '["JAVA_HOME"]').stdout)
        self.assertTrue(allowed["passed"], allowed)
        self.assertEqual(allowed["env_allow"], ["JAVA_HOME"])
        proofs = read_state(case.root)["data"]["runs"]["run-1"]["verification_proofs"]
        self.assertEqual([p.get("env_allow") for p in proofs.values()], [["JAVA_HOME"]])


SECRETS = {"GITHUB_TOKEN": "planted-secret", "GH_TOKEN": "planted-gh", "SECRET_X": "planted-x"}
SCRIPTS = Path(__file__).resolve().parents[1] / "skills/workflow/scripts"


class InternalSubprocessEnvTests(unittest.TestCase):
    """SEC-6 / R31: internal git, gh and the Codex app-server get explicit, narrowed environments."""

    def setUp(self):
        patch = mock.patch.dict(os.environ, SECRETS)
        patch.start()
        self.addCleanup(patch.stop)

    def test_internal_git_calls_get_the_minimal_environment(self):
        from workflow_lib import gates, governing_docs
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        repo = git_repo(Path(temp.name) / "repo")
        calls = []
        with mock.patch("subprocess.run", recording(calls)):
            gates._git_text(repo, "rev-parse", "HEAD")
            governing_docs._git(repo, "rev-parse", "HEAD")
        self.assertEqual(len(calls), 2)
        for kwargs in calls:
            self.assertIn("env", kwargs)
            self.assertFalse(set(kwargs["env"]) & set(SECRETS), sorted(kwargs["env"]))
        self.assertEqual(calls[1]["env"].get("GIT_TERMINAL_PROMPT"), "0")

    def test_gh_gets_its_token_but_no_unrelated_variable(self):
        from workflow_lib.github_pr import GithubClient
        calls = []

        def fake(argv, **kwargs):
            calls.append(kwargs)
            return subprocess.CompletedProcess(argv, 0, stdout="{}", stderr="")
        with mock.patch("subprocess.run", fake):
            GithubClient().api("GET", "/x")
        env = calls[0]["env"]
        self.assertEqual(env.get("GH_TOKEN"), "planted-gh")
        self.assertNotIn("SECRET_X", env)

    def codex_spawn_env(self):
        from workflow_lib import native_models
        calls = []

        def fake(argv, **kwargs):
            calls.append(kwargs)
            raise OSError("no codex")
        with mock.patch.object(native_models.subprocess, "Popen", fake), \
                self.assertRaises(native_models.NativeError):
            native_models.RPC("/nonexistent", ["/nonexistent/codex", "app-server"])
        self.assertEqual(len(calls), 1)
        self.assertIn("env", calls[0])
        return calls[0]["env"]

    @unittest.skipIf(os.name == "nt", "the POSIX spawn path")
    def test_codex_app_server_gets_the_worker_environment(self):
        names = {"CODEX_HOME": "/c", "OPENAI_API_KEY": "k", "OPENAI_BASE_URL": "u", "OPENAI_ORG_ID": "o",
                 "HTTPS_PROXY": "p", "https_proxy": "p", "NO_PROXY": "n", "NODE_EXTRA_CA_CERTS": "ca", "SSL_CERT_FILE": "s"}
        with mock.patch.dict(os.environ, names):
            env = self.codex_spawn_env()
        for name, value in names.items():
            self.assertEqual(env.get(name), value, name)
        self.assertFalse(set(env) & set(SECRETS), sorted(env))
        self.assertEqual(env.get("PATH"), os.environ.get("PATH"))

    @unittest.skipIf(os.name == "nt", "the POSIX spawn path")
    def test_codex_app_server_omits_unset_names(self):
        with mock.patch.dict(os.environ):
            os.environ.pop("OPENAI_API_KEY", None)
            env = self.codex_spawn_env()
        self.assertNotIn("OPENAI_API_KEY", env)
        self.assertFalse(set(env) & set(SECRETS))

    def test_codex_names_are_defined_once_beside_the_claude_names(self):
        from workflow_lib import subprocess_env
        names = getattr(subprocess_env, "WORKER_CODEX_NAMES", ())
        self.assertTrue({"CODEX_HOME", "OPENAI_API_KEY", "OPENAI_BASE_URL", "OPENAI_ORG_ID", "HTTPS_PROXY", "HTTP_PROXY",
                         "NO_PROXY", "https_proxy", "http_proxy", "no_proxy", "NODE_EXTRA_CA_CERTS", "SSL_CERT_FILE"}
                        <= set(names), names)
        self.assertFalse({"GITHUB_TOKEN", "GH_TOKEN"} & set(names))


# Spawning functions whose call sites must pass env=: subprocess's, and DevFlow's own wrappers around them.
SUBPROCESS_FUNCTIONS = {"run", "Popen", "check_output", "check_call", "call", "getoutput", "getstatusoutput"}
WRAPPERS = {"JsonLineProcess", "spawn", "bounded_capture", "run_bounded"}
# Justified exceptions: (path relative to scripts/, function, line text fragment) -> reason. Keep empty unless needed.
ENV_ALLOW_LIST: dict = {}


def spawn_calls_without_env():
    missing = []
    files = [*sorted((SCRIPTS / "workflow_lib").rglob("*.py")), *sorted((SCRIPTS / "commands").rglob("*.py")), SCRIPTS / "run.py"]
    for path in files:
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            spawning = ((isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name)
                         and func.value.id == "subprocess" and func.attr in SUBPROCESS_FUNCTIONS)
                        or (isinstance(func, ast.Name) and func.id in WRAPPERS)
                        or (isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name)
                            and func.value.id == "process_transport" and func.attr in WRAPPERS))
            if spawning and not any(k.arg == "env" for k in node.keywords):
                key = f"{path.relative_to(SCRIPTS).as_posix()}:{ast.unparse(func)}"
                if key not in ENV_ALLOW_LIST:
                    missing.append(f"{path.relative_to(SCRIPTS).as_posix()}:{node.lineno} {ast.unparse(func)}")
    return missing


class StaticSpawnEnvTests(unittest.TestCase):
    def test_every_spawn_call_site_passes_env(self):
        self.assertEqual(spawn_calls_without_env(), [])

    def test_allow_list_entries_carry_a_reason(self):
        for key, reason in ENV_ALLOW_LIST.items():
            self.assertTrue(isinstance(reason, str) and reason.strip(), key)

    def test_scan_detects_a_call_without_env(self):
        tree = ast.parse("import subprocess\nsubprocess.run(['git'])\n")
        call = next(n for n in ast.walk(tree) if isinstance(n, ast.Call))
        self.assertFalse(any(k.arg == "env" for k in call.keywords))


class RunnerStdinTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.repo = git_repo(Path(temp.name) / "repo")
        self.marker = Path(temp.name) / "inline-ran"
        self.code = f"open({str(self.marker)!r}, 'w').write('x')\n"

    def test_improvement_case_does_not_read_inline_code_from_stdin(self):
        from workflow_lib import improvement_eval
        case = {"approved_by": "x", "command": [sys.executable, "-", "t.py"], "expected": {},
                "case_id": "c", "case_hash": "h", "scoring_version": "1"}
        with inline_code_on_stdin(self.code):
            improvement_eval.run_candidate_cases({"artifact_hash": "a"}, [case], self.repo)
        self.assertFalse(self.marker.exists(), "the improvement case ran inline code read from stdin")

    def test_parity_pilot_does_not_read_inline_code_from_stdin(self):
        from workflow_lib import parity_runner
        (self.repo / "f.txt").write_text("x")
        pilot = {"fixtures": [{"path": "f.txt", "sha256": hashlib.sha256(b"x").hexdigest()}],
                 "comparator": {"kind": "exact-bytes", "version": 1},
                 "legacy_argv": [sys.executable, "-", "t.py"], "legacy_output_path": "o",
                 "replacement_argv": [sys.executable, "-", "t.py"], "replacement_output_path": "o"}
        with inline_code_on_stdin(self.code):
            parity_runner.verify_pilot(pilot, self.repo, 10)
        self.assertFalse(self.marker.exists(), "the parity pilot ran inline code read from stdin")


if __name__ == "__main__":
    unittest.main()
