"""Fresh command evidence bound to a registered run, repository, and attempt."""

from __future__ import annotations

from .action_policy import enforcement_version
from .subprocess_env import (forbidden_interpreter, launch_executable, minimal_env, resolve_command, runner_still_selected,
                             selected_runner, validate_env_allow)

from datetime import datetime, timezone
import hashlib
import json
import os
import posixpath
import re
from pathlib import Path
from .bounded_io import update_from_file
from .context import literal_repo_path
import subprocess
import time
import uuid
import xml.etree.ElementTree as ET

from .store import WorkflowError, transact
from .storage_access import read_current


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _blob(root: Path, text: str | bytes) -> str:
    data = text.encode("utf-8") if isinstance(text, str) else text
    digest = _sha(data)
    relative = Path("artifacts") / "sha256" / digest[:2] / digest[2:]
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
        try:
            with temporary.open("xb") as handle:
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())
            try:
                os.link(temporary, path)
            except FileExistsError:
                pass
        finally:
            temporary.unlink(missing_ok=True)
    return relative.as_posix()


def repository_fingerprint(location: Path) -> dict:
    repo = Path(location).resolve()
    try:
        env = minimal_env()
        head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo, check=True, env=env,
                              capture_output=True, text=True, encoding="utf-8", timeout=10).stdout.strip()
        status = subprocess.run(["git", "status", "--porcelain", "--untracked-files=all"], cwd=repo, env=env,
                                check=True, capture_output=True, text=True, encoding="utf-8", timeout=10).stdout
        changed = subprocess.run(["git", "diff", "--binary", "HEAD"], cwd=repo, check=True, env=env,
                                 capture_output=True, timeout=10).stdout
        from .git_paths import git_paths, resolve_repo_path
        untracked = git_paths(repo, "ls-files", "--others", "--exclude-standard")
        digest = hashlib.sha256(status.encode("utf-8") + changed)
        for name in sorted(untracked):
            path = resolve_repo_path(repo, name)
            if not path.is_relative_to(repo) or not path.is_file():
                raise WorkflowError("INVALID_REPOSITORY_PATH", "untracked path leaves the repository")
            digest.update(name.encode("utf-8"))
            update_from_file(digest, path)
    except FileNotFoundError as exc:
        if exc.filename == "git":
            raise WorkflowError("REPOSITORY_FINGERPRINT_FAILED",
                                "git was not found on PATH; install git to fingerprint the repository") from exc
        raise WorkflowError("REPOSITORY_FINGERPRINT_FAILED", str(exc)) from exc
    except (OSError, subprocess.SubprocessError) as exc:
        raise WorkflowError("REPOSITORY_FINGERPRINT_FAILED", str(exc)) from exc
    return {"head": head, "worktree_digest": digest.hexdigest()}


def memoized_fingerprint(memo: dict | None, location: Path) -> dict:
    """repository_fingerprint with an optional per-invocation memo (location -> result or raised error)."""
    if memo is None:
        return repository_fingerprint(location)
    key = str(location)
    if key not in memo:
        try:
            memo[key] = repository_fingerprint(location)
        except WorkflowError as exc:
            memo[key] = exc
    if isinstance(memo[key], WorkflowError):
        raise memo[key]
    return memo[key]


def _requested_lineage(run: dict, item: dict, integrity_contract: dict, repo: Path, run_id: str):
    """AP1: (red_source, None) for a GREEN in a retried, test-only attempt whose extension a review finding requested, when
    no RED of this attempt has the same contract; else (None, why the lineage does not apply, or None)."""
    if not (run.get('test_extensions') or {}).get(item['id'], {}).get('requested_by_finding'):
        return None, None
    if any(p.get('phase') == 'RED' and p.get('token') == (run.get('active_attempt') or {}).get('token')
           and (p.get('integrity') or {}).get('contract') == integrity_contract for p in run.get('verification_proofs', {}).values()):
        return None, None  # an ordinary RED of this attempt is the baseline
    carried = _carried_lineage(run, item, integrity_contract, run_id)
    if carried is not None:
        return carried, None
    from .requested_lineage import changed_since, lineage_source, prior_passed_attempt
    from .test_extensions import current_extension
    try:
        _, green = prior_passed_attempt(run, item['id'])
        changed = changed_since(repo, green.get('repository_head'))
        return lineage_source(run, item, current_extension(run, item), integrity_contract, changed, run_id), None
    except WorkflowError as exc:
        if exc.code != 'TEST_EXTENSION_BLOCKED':
            raise
        return None, exc.message


def _carried_lineage(run: dict, item: dict, integrity_contract: dict, run_id: str, red_proof_id=None):
    """Task 27i (W8-F3, ruling IA3): the carried lineage source, or None when it does not apply. With ``red_proof_id``
    (the reverify recovery's RED), only a carry that pairs with that RED."""
    from .requested_lineage import carried_lineage_source
    try:
        carried = carried_lineage_source(run, item, integrity_contract, run_id)
    except WorkflowError as exc:
        if exc.code != 'TEST_EXTENSION_BLOCKED':
            raise
        return None
    return carried if red_proof_id is None or carried.get('proof_id') == red_proof_id else None


def _targets_already_passing(run: dict, item: dict, repo: Path, exit_code, target_ids, target_outcomes) -> bool:
    """Task 27g (ruling BX2): this GREEN capture shows every target passing, on an implementation unchanged since the prior
    passed GREEN (only the extension's new files added). No RED of this attempt can then fail honestly."""
    if exit_code != 0 or not target_ids or any(target_outcomes.get(t) != 'passed' for t in target_ids):
        return False
    from .requested_lineage import implementation_unchanged
    extension = (run.get('test_extensions') or {}).get(item['id'])
    if not isinstance(extension, dict) or extension.get('token') != (run.get('active_attempt') or {}).get('token'):
        return False
    return implementation_unchanged(run, item, extension, repo)


def _ordinary_path(root, run_id: str, item_id: str, token: str, refused: str, already_passing: bool = False) -> dict:
    """Review N1: a GREEN the reviewer-requested lineage no longer covers names the ordinary path (a RED of this attempt
    first) in its recovery, instead of leaving the agent to infer it. Ruling BX2: when the requested targets already pass
    on the unchanged implementation, no honest RED exists, so the recovery is the person's red-evidence-decision."""
    from .recovery import attach
    from .test_integrity import LINKED_RED_MISSING_BLOCKER
    stop = attach('TEST_INTEGRITY_BLOCKED', {'item_id': item_id, 'lineage_refused': refused,
                                              **({'requested_targets_passing': True} if already_passing else {}),
                                              'blocker_ids': [LINKED_RED_MISSING_BLOCKER, 'item:' + item_id]},
                  {'root': str(root), 'run_id': run_id, 'item_id': item_id, 'attempt_id': token})
    return {'recovery': stop['recovery']} if stop.get('recovery') else {}


def _report(stdout: str, stderr: str = "", report_format: str = "json", red_proof_id: str | None = None,
                     red_run_id: str | None = None, operation_id: str | None = None, expected_source_identity: str | None = None) -> dict:
    if report_format == "unittest":
        import re
        result = {}
        for line in (stdout + "\n" + stderr).splitlines():
            match = re.match(r"^(\S+) \(([^)]+)\) \.\.\. (ok|FAIL|ERROR|skipped(?: .*)?)$", line.strip())
            if match:
                name, cls, status = match.groups()
                # Python 3.11+ prints the full test id in the parenthesis; 3.10 and earlier print the class only.
                test_id = cls if cls == name or cls.endswith("." + name) else f"{cls}.{name}"
                result[test_id] = ("passed" if status == "ok" else "failed" if status == "FAIL"
                                           else "error" if status == "ERROR" else "skipped")
        if result:
            return result
        raise WorkflowError("UNSUPPORTED_TEST_REPORT", "unittest output contained no structured test results")
    try:
        value = json.loads(stdout)
        if isinstance(value, dict) and isinstance(value.get("tests"), list):
            result = {}
            for item in value["tests"]:
                if (not isinstance(item, dict) or not isinstance(item.get("id"), str)
                        or not isinstance(item.get("outcome"), str)
                        or item.get("outcome") not in {"passed", "failed", "skipped", "error"}
                        or item["id"] in result):
                    raise WorkflowError("INVALID_TEST_REPORT", "tests must contain unique IDs and supported outcomes")
                result[item["id"]] = item["outcome"]
            return result
    except json.JSONDecodeError:
        pass
    try:
        xml = ET.fromstring(stdout)
        if xml.tag not in {"testsuite", "testsuites"}:
            raise ValueError("unsupported XML root")
        cases = xml.findall(".//testcase")
        if not cases:
            raise ValueError("no test cases")
        result = {}
        for case in cases:
            identity = ".".join(part for part in (case.get("classname"), case.get("name")) if part)
            children = list(case)
            outcome = ("error" if any(child.tag == "error" for child in children) else
                       "failed" if any(child.tag == "failure" for child in children) else
                       "skipped" if any(child.tag == "skipped" for child in children) else "passed")
            if not identity or identity in result:
                raise ValueError("missing or duplicate test identity")
            result[identity] = outcome
        return result
    except (ET.ParseError, ValueError) as exc:
        raise WorkflowError("UNSUPPORTED_TEST_REPORT", "command must emit supported JSON or JUnit test results") from exc


_PYTHON = re.compile(r'python(\d+(\.\d+)*)?(\.exe)?', re.IGNORECASE)


def _lf_sha(data: bytes) -> str:
    """M2 (task 27d): the sha256 of ``data`` with CRLF line endings normalised to LF."""
    return hashlib.sha256(data.replace(b'\r\n', b'\n')).hexdigest()


def _shipped_runner_sha() -> str | None:
    from .releases import PACKAGE_ROOT
    try:
        return _lf_sha((PACKAGE_ROOT / 'docs/examples/test_runner_v2.py').read_bytes())
    except OSError:
        return None


# Interpreter flags that take a separate argument, and those under which `-m unittest` no longer imports the
# repository's packages the usual way (isolated mode, no safe-path insertion, ignored environment).
_ARG_FLAGS = frozenset({'-W', '-X', '-Q'})
_ISOLATING = frozenset('IPE')
# unittest options that take an argument; their arguments are never modules.
_UNITTEST_ARG_OPTIONS = frozenset({'-k', '-s', '-p', '-t', '--start-directory', '--pattern', '--top-level-directory'})


def _trusted_interpreter(first: str, repo) -> bool:
    """M1 (task 27d): argv[0] resolves, by ``resolve_command``'s own decision, to an interpreter outside the repository,
    or to a venv interpreter (``<venv>/bin`` with ``pyvenv.cfg``) inside it. A repository script named python does not."""
    if repo is None:
        return False
    base = Path(repo).resolve()
    try:
        resolved = resolve_command([first], base, minimal_env())
    except (OSError, WorkflowError, ValueError):
        return False
    if not resolved:
        return False
    path = resolved[0]
    if not Path(os.path.realpath(path)).is_relative_to(base):
        return True
    directory = os.path.dirname(path)
    scripts = os.path.basename(directory).lower() == 'scripts' if os.name == 'nt' else os.path.basename(directory) == 'bin'
    return scripts and os.path.isfile(os.path.join(os.path.dirname(directory), 'pyvenv.cfg'))


def importing_runner_arguments(command: list[str], repo=None) -> list[str] | None:
    """Rulings AW2 and AW3 (task 27d): the positional module, target or path arguments of a runner that imports them,
    or None for any other runner.

    Only two runners import their arguments: ``python* [flags] -m unittest ...``, and a script whose bytes in ``repo``
    equal the shipped docs/examples/test_runner_v2.py (sha256 with line endings normalised, never by file name). Either
    way argv[0] must be a trusted interpreter (M1) and no isolating flag (-I, -P, -E) may be given. Option values and
    option arguments are never returned."""
    if not command or not _PYTHON.fullmatch(posixpath.basename(str(command[0]).replace('\\', '/'))):
        return None
    rest = [str(a) for a in command[1:]]
    while rest and rest[0].startswith('-') and rest[0] not in ('-m', '-c'):
        flag = rest.pop(0)
        if not flag.startswith('--') and _ISOLATING & set(flag[1:]):
            return None
        if flag in _ARG_FLAGS and rest:
            rest.pop(0)
    if not _trusted_interpreter(str(command[0]), repo):
        return None
    if rest[:2] == ['-m', 'unittest']:
        arguments, skip = [], False
        for token in rest[2:]:
            if skip:
                skip = False
            elif token.startswith('-'):
                skip = token in _UNITTEST_ARG_OPTIONS
            else:
                arguments.append(token)
        return [] if arguments[:1] == ['discover'] else arguments
    if not rest or rest[0].startswith('-'):
        return None
    script = Path(repo) / rest[0]
    try:
        if not script.resolve().is_relative_to(Path(repo).resolve()) or not script.is_file():
            return None
        current = _lf_sha(script.read_bytes())
    except (OSError, ValueError):
        return None
    shipped = _shipped_runner_sha()
    if shipped is None or current != shipped:
        return None
    return [token for token in rest[1:] if not token.startswith('-')]


def imports_path_modules(command: list[str], repo=None) -> bool:
    """Whether ``command`` is one of the importing runners of ``importing_runner_arguments``."""
    return importing_runner_arguments(command, repo) is not None


def bind_argv_inputs(command: list[str], test_paths: list[str], contents: dict[str, bytes], *, repo=None) -> None:
    """Every declared input is an argv token, or is named inside a declared (hashed) input that is itself an argv token.

    Rulings AW1, AW2 and AW3 (task 27d): under an importing runner (``importing_runner_arguments``, which reads the
    runner script from ``repo``), a package ``__init__.py`` is also bound when its package is an ancestor of a positional
    dotted module or target (``tests.test_slug`` or ``tests.test_slug.Case.test_x`` binds tests/__init__.py; ``a.b.c``
    binds a/__init__.py and a/b/__init__.py) or of a relative ``.py`` path argument taken as its module, because
    importing that module runs it. Nothing else binds this way."""
    # Backslash separates path parts only where the platform path module says so (Windows); on POSIX it is a name character.
    folds = '\\' in (os.path.sep, os.path.altsep)

    def normal(value: str) -> str:
        if not value:
            return value
        return posixpath.normpath(value.replace('\\', '/') if folds else value)
    tokens = set()
    for token in command[1:]:
        values = [token, token.split('=', 1)[1]] if token.startswith('-') and '=' in token else [token]
        for value in values:
            tokens.add(normal(value))
            if '::' in value:  # A pytest node ID binds its path.
                tokens.add(normal(value.split('::', 1)[0]))
    named = [name for name in test_paths if normal(name) in tokens]
    # Modules an importing runner imports: positional dotted names (every segment an identifier) and relative .py paths.
    dotted = []
    for value in (normal(token) for token in importing_runner_arguments(command, repo) or []):
        if value.endswith('.py') and not value.startswith('/'):
            parts = value[:-3].split('/')
        elif value and '/' not in value:
            parts = value.split('.')
        else:
            continue
        if all(part.isidentifier() for part in parts):
            dotted.append(parts)

    def imported_init(name: str) -> bool:
        parts = normal(name).split('/')
        if parts[-1] != '__init__.py' or len(parts) < 2 or not all(part.isidentifier() for part in parts[:-1]):
            return False
        package = parts[:-1]
        return any(len(module) > len(package) and module[:len(package)] == package for module in dotted)

    def mentioned(name: str, data: bytes) -> bool:
        boundary = rb'[\w./\\-]'
        # A leading ./ on either side refers to the same repository path; on Windows either separator spells it.
        if folds:
            spelled = rb'[/\\]'.join(re.escape(part.encode('utf-8')) for part in normal(name).split('/'))
            prefix = rb'(?:\.[/\\])?'
        else:
            spelled = re.escape(normal(name).encode('utf-8'))
            prefix = rb'(?:\./)?'
        return re.search(rb'(?<!' + boundary + rb')' + prefix + spelled + rb'(?!' + boundary + rb')', data) is not None
    unbound = [name for name in test_paths if name not in named and not imported_init(name)
               and not any(mentioned(name, contents[config]) for config in named)]
    if unbound:
        raise WorkflowError('VERIFY_ARGV_UNBOUND',
                            'Name each declared test path as an argv token or inside a declared runner configuration named in argv.',
                            {'unbound_test_paths': unbound})


def _file_sha(path: Path) -> str:
    """The sha256 of a file read in 1 MiB chunks (task 27h round 1: an argv-named file can be large)."""
    digest = hashlib.sha256()
    with open(path, 'rb') as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b''):
            digest.update(chunk)
    return digest.hexdigest()


def argv_file_hashes(command: list[str], repo, test_paths) -> dict[str, str]:
    """Task 27h (rulings HA1, HA2): the sha256 of every existing regular file named in argv after argv[0] (a token, or
    the value of an ``--option=value`` token) that is not a declared test input, keyed by its argv spelling.

    The interpreter (argv[0]) is hashed as the runner already. A named file that resolves outside the repository is
    refused: it cannot be declared or protected, and reviewers never see it."""
    repo_real = Path(repo).resolve()
    declared = set()
    for name in test_paths or ():
        try:
            declared.add((repo_real / name).resolve())
        except (OSError, ValueError):
            continue
    hashes, outside = {}, []
    for token in command[1:]:
        values = [token, token.split('=', 1)[1]] if token.startswith('-') and '=' in token else [token]
        for value in values:
            if not value:
                continue
            try:
                real = (Path(value) if os.path.isabs(value) else repo_real / value).resolve()
                if not real.is_file():
                    continue
                if not real.is_relative_to(repo_real):
                    outside.append(value)
                    continue
                if real in declared:
                    continue
                hashes[value] = _file_sha(real)
            except (OSError, ValueError):
                continue
    if outside:
        raise WorkflowError('VERIFY_ARGV_OUTSIDE_REPOSITORY',
                            'A file named in the verify argv lies outside the repository; commit the runner into the '
                            'project and name it by its repository path.', {'paths': sorted(set(outside))})
    return hashes


def refuse_changed_argv_files(argv_files: dict, baselines: list[dict]) -> None:
    """Task 27h: GREEN runs the argv files its RED ran, byte for byte. A RED recorded before the binding carries none,
    so it pairs only with an argv that names no such file."""
    recorded = [(proof.get('integrity') or {}).get('contract', {}).get('argv_file_hashes') or {}
                for proof in baselines if isinstance(proof.get('integrity'), dict)]
    if recorded and argv_files not in recorded:
        changed = sorted({name for row in recorded for name in set(row) | set(argv_files)
                          if row.get(name) != argv_files.get(name)})
        raise WorkflowError('VERIFY_RUNNER_CHANGED', 'A file named in the verify argv differs from the RED proof.',
                            {'argv_files_changed': changed})


def _argv_files_now(command, repo, test_paths):
    try:
        return argv_file_hashes(command, repo, test_paths)
    except WorkflowError:
        return None


def refuse_inline_interpreter(command: list[str], allowed, resolve=None) -> str | None:
    """The allow-list entry that permits this command's inline interpreter, or None when it runs none."""
    interpreter = forbidden_interpreter(command, resolve)
    if interpreter is not None and interpreter not in (allowed or ()):
        raise WorkflowError('VERIFY_INTERPRETER_FORBIDDEN',
                            f'{interpreter} as argv[0] needs the hardening configuration interpreter_allow list.',
                            {'interpreter': interpreter})
    return interpreter


def refuse_unpaired_interpreter(interpreter: str | None, baselines: list[dict]) -> None:
    """GREEN uses the permitted inline interpreter its RED used, or neither uses one; pre-GATE-3 RED is not compared."""
    current = [proof for proof in baselines if isinstance(proof.get('runner'), dict)]
    if current and not any(proof.get('interpreter_allowed') == interpreter for proof in current):
        raise WorkflowError('VERIFY_INTERPRETER_FORBIDDEN',
                            'GREEN must use the same permitted inline interpreter as its RED proof, or none.',
                            {'interpreter': interpreter})


def refuse_changed_runner(runner: dict, baselines: list[dict]) -> None:
    """GREEN must run the RED runner binary; legacy RED proofs without a runner hash are not compared."""
    recorded = [proof['runner']['sha256'] for proof in baselines if isinstance(proof.get('runner'), dict)]
    if recorded and runner['sha256'] not in recorded:
        raise WorkflowError('VERIFY_RUNNER_CHANGED', 'The resolved runner executable differs from the RED proof runner.',
                            {'runner': runner})


def capture_evidence(root: Path, run_id: str, token: str, phase: str, command: list[str],
                     test_paths: list[str], target_ids: list[str], timeout: int,
                     report_format: str = "json", red_proof_id: str | None = None,
                     red_run_id: str | None = None, operation_id: str | None = None, expected_source_identity: str | None = None,
                     env_allow: list[str] | None = None) -> dict:
    if phase not in {"RED", "GREEN"} or not isinstance(command, list) or not command or any(not isinstance(arg, str) for arg in command):
        raise WorkflowError("INVALID_EVIDENCE_REQUEST", "phase and argv are invalid")
    if (type(timeout) is not int or timeout <= 0 or not isinstance(test_paths, list)
            or not test_paths or any(not isinstance(name, str) or not name for name in test_paths)
            or not isinstance(target_ids, list) or not target_ids
            or any(not isinstance(name, str) or not name for name in target_ids)):
        raise WorkflowError("INVALID_EVIDENCE_REQUEST", "timeout, test paths, and target IDs are required")
    if env_allow is not None:
        validate_env_allow(env_allow)
    root = Path(root).expanduser().resolve()
    from .tool_execution import cached,execution,CURRENT_TOOL
    client_material=[run_id,token,phase,command,test_paths,target_ids,timeout,report_format,red_proof_id,red_run_id]
    if expected_source_identity is not None:client_material.append({'expected_source_identity':expected_source_identity})
    if env_allow is not None:client_material.append({'env_allow':env_allow})
    client_hash=__import__('hashlib').sha256(__import__('json').dumps(client_material,sort_keys=True).encode()).hexdigest()
    if operation_id and CURRENT_TOOL.get() is None:
        previous=cached(root,run_id,operation_id,client_hash)
        if previous:return previous
    state = read_current(root, run_id=run_id, run_ids=(red_run_id,) if red_run_id else ())
    run = state["data"].get("runs", {}).get(run_id)
    if run and enforcement_version(run) is not None and CURRENT_TOOL.get() is None:
        with execution(root,run_id,token,operation_id,client_hash,timeout_seconds=timeout) as tool:
            result=capture_evidence(root,run_id,token,phase,command,test_paths,target_ids,timeout,report_format,red_proof_id,red_run_id,operation_id,expected_source_identity,env_allow)
            tool['result']=result
            return result
    active = run.get("active_attempt") if run else None
    if not active or active.get("token") != token:
        from .runs import attempt_token_refusal
        raise attempt_token_refusal(run, token, "evidence requires the active attempt token")
    item_id = active["item_id"]
    work_item = next((item for item in run["plan"]["work_items"] if item["id"] == item_id), None)
    if not work_item or work_item.get("kind") != "code":
        raise WorkflowError("VERIFICATION_PROOF_MISMATCH", "code test evidence applies only to code work items")
    repo_id = work_item.get("repo_id") if work_item else None
    repository = state["data"].get("repositories", {}).get(repo_id) if repo_id else None
    if not repository or not repository.get("location"):
        raise WorkflowError("REPOSITORY_NOT_REGISTERED", "active work item requires a registered repo_id")
    repo = literal_repo_path(repository["location"])
    resolved_paths = {}
    for name in test_paths:
        source = (repo / name).resolve()
        if not source.is_relative_to(repo):
            return {"passed": False, "failure": "TEST_PATH_OUTSIDE_REPOSITORY"}
        if not source.is_file():
            raise WorkflowError("TEST_FILE_NOT_FOUND", f"test file does not exist: {name}")
        resolved_paths[name] = source
    contents = {name: path.read_bytes() for name, path in resolved_paths.items()}
    before_tests = {name: _sha(data) for name, data in contents.items()}
    try:
        bind_argv_inputs(command, test_paths, contents, repo=repo)
    except WorkflowError as exc:  # Task 27d W4-F1: the recovery reruns this --argv-json naming the unbound paths
        raise WorkflowError(exc.code, exc.message, {**exc.details, 'source': 'argv-json', 'item_id': item_id}) from exc
    env = minimal_env(allow=env_allow)
    # One lookup only (as for configured gates): this argv is checked for interpreters, hashed, compared with the RED
    # runner and launched as argv[0] (ruling R47: symlinked venvs need that path); `executable` is its realpath, fixed now,
    # hashed before launch and checked again after the run.
    argv = resolve_command(command, repo, env)
    executable = launch_executable(argv) if argv is not None else None
    def locate(name: str) -> str | None:
        """Where a program name points, for detection only: a path is not confined, so a symlink anywhere is seen.

        The command's own program is the selection above, never looked up again."""
        if executable is not None and name == command[0]:
            return executable
        if os.path.isabs(name) or '/' in name or os.sep in name:
            return str(repo / name)
        return (resolve_command([name], repo, env) or [None])[0]
    interpreter = refuse_inline_interpreter(command, run.get('verify_interpreter_allow'), locate)
    integrity_contract = None
    if enforcement_version(run) is not None:
        from .action_policy import subject_decision, require_action
        require_action(subject_decision(run, 'proof', {'item_id': item_id}))
        from .test_integrity import verification_integrity_contract
        from .test_inputs import capture_input_bindings
        input_bindings = capture_input_bindings(repo, test_paths)
        from .enforcement_live import assert_protection_current
        protection_before = assert_protection_current(run)
        try:
            argv_files = argv_file_hashes(command, repo, test_paths)
        except WorkflowError as exc:
            raise WorkflowError(exc.code, exc.message, {**exc.details, 'source': 'argv-json', 'item_id': item_id}) from exc
        integrity_contract = verification_integrity_contract(run, work_item, before_tests, target_ids, command, report_format,
                                                             input_bindings, protection_before, argv_files=argv_files)
    from .red_reuse import verification_contract, select_red_source
    from .document_units import digest
    contract = verification_contract(run,work_item,repo_id,before_tests,target_ids,command,report_format)
    red_source = None
    if red_run_id and not red_proof_id or red_proof_id and phase != 'GREEN':
        raise WorkflowError('RED_REUSE_MISMATCH', 'Explicit RED source is valid only for GREEN verification.')
    if red_proof_id:
        if phase == 'GREEN' and integrity_contract is not None and red_run_id in (None, run_id):
            red_source = _carried_lineage(run, work_item, integrity_contract, run_id, red_proof_id)  # task 27i (W8-F3)
        if red_source is None:
            red_source = select_red_source(state['data'],run_id,item_id,contract,red_proof_id,red_run_id)
    lineage_refused = None
    if phase == 'GREEN' and red_source is None and integrity_contract is not None:
        red_source, lineage_refused = _requested_lineage(run, work_item, integrity_contract, repo, run_id)
    if argv is None:
        return {"passed": False, "failure": "COMMAND_FAILED", "message": "command not found", "exit_code": None}
    red = [proof for proof in run.get("verification_proofs", {}).values()
           if proof.get("phase") == "RED" and proof.get("token") == token
           and proof.get("item_id") == item_id and proof.get("passed") is True]
    if phase == 'GREEN':
        if red_source is not None:
            baselines = [state['data']['runs'][red_source['run_id']]['verification_proofs'][red_source['proof_id']]]
        else:
            baselines = [proof for proof in red if proof.get("test_hashes") == before_tests]
        refuse_unpaired_interpreter(interpreter, baselines)
        if integrity_contract is not None:
            refuse_changed_argv_files(integrity_contract.get('argv_file_hashes') or {}, baselines)
    before_repo = repository_fingerprint(repo)
    before_observation = None
    if integrity_contract is not None:
        from .enforcement_live import source_observation
        before_observation = source_observation({**run, 'repositories': run.get('repositories') or {repo_id: repository}})
    if expected_source_identity is not None and (not before_observation or before_observation['source_identity']!=expected_source_identity):
        raise WorkflowError('SOURCE_BINDING_STALE','Source changed before this bound verification action.')
    started = _now()
    try:
        from .tool_execution import started as mark_tool_started,ended as mark_tool_ended
        from .tool_execution import before_command
        before_command()
        from .review_orchestration import remaining_seconds
        remaining=remaining_seconds(read_current(root,run_id=run_id)['data']['runs'][run_id],int(time.time()*1000))
        if remaining is not None:timeout=min(timeout,remaining)
        # Hashed after the repository and source checks, just before launch; an unreadable runner is COMMAND_FAILED.
        runner = selected_runner(argv, executable)
        if phase == 'GREEN':
            refuse_changed_runner(runner, baselines)
        mark_tool_started()
        completed = subprocess.run(argv, cwd=repo, capture_output=True, env=env,
                                   stdin=subprocess.DEVNULL, timeout=timeout, check=False)
        mark_tool_ended()
        exit_code, stdout_raw, stderr_raw = completed.returncode, completed.stdout, completed.stderr
    except subprocess.TimeoutExpired as exc:
        finished = _now()
        stdout_value = exc.stdout or b""
        stderr_value = exc.stderr or b""
        return {"passed": False, "failure": "TIMEOUT", "exit_code": None,
                "started_at": started, "finished_at": finished,
                "stdout_ref": _blob(root, stdout_value), "stderr_ref": _blob(root, stderr_value)}
    except OSError as exc:
        return {"passed": False, "failure": "COMMAND_FAILED", "message": str(exc), "exit_code": None}
    finished = _now()
    if not runner_still_selected(argv, executable, runner):
        # argv[0] was retargeted or its file rewritten during the run: what ran is not what was hashed and compared.
        return {"passed": False, "failure": "VERIFY_RUNNER_CHANGED", "exit_code": exit_code,
                "started_at": started, "finished_at": finished,
                "stdout_ref": _blob(root, stdout_raw), "stderr_ref": _blob(root, stderr_raw)}
    try:
        stdout = stdout_raw.decode('utf-8')
        stderr = stderr_raw.decode('utf-8', errors='strict' if report_format == 'unittest' else 'replace')
    except UnicodeError:
        return {"passed": False, "failure": "INVALID_TEST_REPORT_ENCODING", "exit_code": exit_code,
                "started_at": started, "finished_at": finished,
                "stdout_ref": _blob(root, stdout_raw), "stderr_ref": _blob(root, stderr_raw)}
    after_repo = repository_fingerprint(repo)
    if after_repo != before_repo:
        return {"passed": False, "failure": "REPOSITORY_CHANGED_DURING_VERIFICATION", "exit_code": exit_code,
                "started_at": started, "finished_at": finished,
                "stdout_ref": _blob(root, stdout_raw), "stderr_ref": _blob(root, stderr_raw)}
    if integrity_contract is not None and (capture_input_bindings(repo, test_paths) != input_bindings
                                           or _argv_files_now(command, repo, test_paths) != argv_files):
        return {'passed': False, 'failure': 'TEST_INPUTS_CHANGED_DURING_VERIFICATION', 'exit_code': exit_code,
                'stdout_ref': _blob(root, stdout_raw), 'stderr_ref': _blob(root, stderr_raw)}
    try:
        outcomes = _report(stdout, stderr, report_format)
    except WorkflowError as exc:
        return {"passed": False, "failure": exc.code, "exit_code": exit_code,
                "started_at": started, "finished_at": finished,
                "stdout_ref": _blob(root, stdout_raw), "stderr_ref": _blob(root, stderr_raw)}
    target_outcomes = {name: outcomes[name] for name in target_ids if name in outcomes}
    test_counts = {kind: sum(outcome == kind for outcome in outcomes.values()) for kind in ('failed', 'error', 'skipped', 'passed')}
    if phase == "RED":
        passed = exit_code != 0 and any(outcome == "failed" for outcome in target_outcomes.values())
        failure = None if passed else "TARGET_FAILURE_NOT_PROVEN"
    else:
        same_baseline = red_source is not None or any(proof.get("test_hashes") == before_tests for proof in red)
        after_tests = {name: _sha(path.read_bytes()) for name, path in resolved_paths.items()}
        passed = (exit_code == 0 and all(target_outcomes.get(name) == "passed" for name in target_ids)
                  and before_tests == after_tests and same_baseline)
        failure = None if passed else ("LOCKED_TESTS_CHANGED" if before_tests != after_tests or red and not same_baseline
                                       else "RED_PROOF_REQUIRED" if not same_baseline else "TARGETS_NOT_GREEN")
    if not passed:
        failed_integrity={}
        if integrity_contract is not None:
            from .test_integrity import parse_test_evidence
            failed_integrity={**parse_test_evidence(stdout,stderr,report_format,
                governing_receipt=state['data'].get('governing_input_receipt')),'contract':integrity_contract,'passed':False,
                'source_identity':before_observation['source_identity'],'exit_code':exit_code,
                'stdout_ref':_blob(root,stdout_raw),'stderr_ref':_blob(root,stderr_raw)}
        return {"passed": False, "failure": failure, "exit_code": exit_code,'phase':phase,
                **({'lineage_refused': lineage_refused} if lineage_refused else {}),
                **(_ordinary_path(root, run_id, item_id, token, lineage_refused,
                                  _targets_already_passing(run, work_item, repo, exit_code, target_ids, target_outcomes))
                   if lineage_refused and failure == 'RED_PROOF_REQUIRED' else {}),
                **({'integrity':failed_integrity} if failed_integrity else {}),
                "target_outcomes": target_outcomes, "test_counts": test_counts, "started_at": started, "finished_at": finished,
                "stdout_ref": _blob(root, stdout_raw), "stderr_ref": _blob(root, stderr_raw)}
    proof = {"id": uuid.uuid4().hex, "kind": work_item["kind"], "phase": phase, "run_id": run_id,
             "item_id": item_id, "token": token, "repo_id": repo_id, "argv": command,
             "exit_code": exit_code, "started_at": started, "finished_at": finished,
             "repository_head": before_repo["head"], "worktree_digest": before_repo["worktree_digest"],
             "test_hashes": before_tests, "target_outcomes": target_outcomes, "test_counts": test_counts, "passed": True,
             "stdout_ref": _blob(root, stdout_raw), "stderr_ref": _blob(root, stderr_raw)}
    if env_allow is not None:
        proof["env_allow"] = list(env_allow)
    proof["runner"] = runner
    if interpreter is not None:
        proof["interpreter_allowed"] = interpreter
    if integrity_contract is not None:
        from .test_integrity import parse_test_evidence, validate_test_pair
        from .enforcement_live import source_observation
        observation = source_observation({**run, 'repositories': run.get('repositories') or {repo_id: repository}})
        if observation != before_observation:
            return {'passed': False, 'failure': 'REPOSITORY_CHANGED_DURING_VERIFICATION', 'exit_code': exit_code,
                    'stdout_ref': proof['stdout_ref'], 'stderr_ref': proof['stderr_ref']}
        protection_after = assert_protection_current(run)
        if protection_before != protection_after:
            raise WorkflowError('PROTECTION_CHANGED_DURING_VERIFICATION', 'Protected verification context changed during execution; renew its proof contract.')
        from .tool_execution import proof_context
        proof.update(proof_context(run))
        proof['protection_receipts'] = protection_after
        integrity = {**parse_test_evidence(stdout, stderr, report_format,
            governing_receipt=state['data'].get('governing_input_receipt')), 'phase': phase,
            'contract': integrity_contract, 'semantic_status': 'pending-review', 'source_identity': observation['source_identity'],
            'passed': True, 'exit_code': exit_code, 'stdout_ref': proof['stdout_ref'], 'stderr_ref': proof['stderr_ref']}
        if phase == 'RED':
            if (not all(t in integrity['outcomes'] and integrity['outcomes'][t] in {'failed', 'passed'} for t in target_ids)
                    or not any(integrity['outcomes'].get(t) == 'failed' and integrity['classification'].get(t) == 'assertion' for t in target_ids)):
                raise WorkflowError('TEST_INTEGRITY_BLOCKED', 'Target assertion phase is not substantiated by this report.', {'item_id': item_id})
            from .test_challenges import uncovered_at_red  # task 27i (ruling IA2): every behavior needs its own RED
            uncovered = uncovered_at_red(run, item_id, token, integrity, runner)
            if uncovered:
                ids = [str(b.get('id')) for b in uncovered]
                targets = sorted({t for b in uncovered for t in b.get('target_ids') or [] if isinstance(t, str)})
                raise WorkflowError('TEST_INTEGRITY_BLOCKED', 'No target of behavior ' + ', '.join(ids) + ' failed by assertion in '
                                    'this RED or in a retained RED whose test files and runner are unchanged; nothing was '
                                    'recorded. Fix the placeholder so each behavior fails before the fix, then record RED again '
                                    'before any GREEN.',
                                    {'reason': 'BEHAVIOR_RED_MISSING', 'item_id': item_id, 'behaviors': ids,
                                     'targets': targets, 'attempt_id': token,
                                     'blocker_ids': ['test-integrity:behavior-red-missing', 'item:' + item_id,
                                                     *('behavior:' + b for b in ids)]})
        else:
            sources = [p for p in run.get('verification_proofs', {}).values() if p.get('phase') == 'RED'
                       and p.get('token') == token and p.get('integrity', {}).get('contract') == integrity_contract]
            if red_source is not None:
                source_run = state['data']['runs'][red_source['run_id']]
                sources = [source_run['verification_proofs'][red_source['proof_id']]]
                from copy import deepcopy
                proof['red_baseline'] = deepcopy(sources[0])
            if not sources:
                from .test_integrity import LINKED_RED_MISSING_BLOCKER  # AL4: no RED for the current contract
                raise WorkflowError('TEST_INTEGRITY_BLOCKED', 'Linked versioned RED proof required.',
                                    {'item_id': item_id, 'blocker_ids': [LINKED_RED_MISSING_BLOCKER, 'item:' + item_id],
                                     **({'lineage_refused': lineage_refused} if lineage_refused else {})})
            baseline = sources[-1].get('integrity')
            if not isinstance(baseline, dict):
                from .test_integrity import LEGACY_RED_BLOCKER  # AM4
                raise WorkflowError('TEST_INTEGRITY_BLOCKED', 'Versioned RED evidence required; legacy execution cannot be relabeled.',
                                    {'item_id': item_id, 'blocker_ids': [LEGACY_RED_BLOCKER, 'item:' + item_id]})
            integrity['baseline_source'] = baseline['source_identity']
            if (red_source or {}).get('lineage'):
                from .requested_lineage import check_lineage_pair  # AP1: the prior attempt's RED, plus requested targets
                check_lineage_pair(baseline, integrity, red_source)
            else:
                try:
                    validate_test_pair(baseline, integrity, integrity_contract, require_review=False)
                except WorkflowError as exc:
                    if (exc.details or {}).get('integrity') == 'contract-mismatch':
                        # Round 1 M3: name the retained REDs of this item proved under the current contract, if any, so the
                        # recovery is the reuse path when one qualifies and a fresh genuine RED when none does.
                        exc.details = {**exc.details, 'item_id': item_id, 'attempt_id': token, 'reusable_red_ids': sorted(
                            pid for pid, row in run.get('verification_proofs', {}).items()
                            if row.get('phase') == 'RED' and row.get('passed') is True and row.get('item_id') == item_id
                            and (row.get('integrity') or {}).get('contract') == integrity_contract)}
                    raise
        proof['integrity'] = integrity
        proof['source_identity'] = observation['source_identity']
        proof['source_observation'] = observation
    proof.update(verification_contract=contract, contract_hash=digest(contract))
    if red_source is not None: proof['red_source'] = red_source
    for retry in range(4):
        if enforcement_version(run) is not None:
            from .tool_execution import proof_context
            state = read_current(root, run_id=run_id)
            proof_context(state['data']['runs'][run_id])
        try:
            transact(root, state["version"], f"verification:{proof['id']}",
                     {"kind": "verification.recorded", "payload": {"run_id": run_id, "proof": proof}})
            return proof
        except WorkflowError as exc:
            if exc.code != 'STALE_STATE' or enforcement_version(run) is None or retry == 3:
                raise
    raise AssertionError('unreachable')
