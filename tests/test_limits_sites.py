"""AUT-1: every remaining size, time and count limit site reads the registry, and each limit refusal names the limit."""
import ast
import contextlib
import copy
import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/workflow/scripts'))
from workflow_lib.limits import LIMITS  # noqa: E402
from workflow_lib.store import WorkflowError  # noqa: E402

SETTINGS = 'docs/devflow-settings.json'
LIB = 'skills/workflow/scripts/workflow_lib/'
FIELDS = ('limit', 'measured', 'effective', 'source', 'setting')

BRIEF_LITERALS = {20000, 65536, 8192, 768, 'timeout=8'}

# Modules that held a registered limit as a literal, with the literals each must no longer hold as a limit.
# A (value) is a bare integer; ``timeout=8`` is a keyword argument; ``busy_timeout=1000`` sits in a string.
SCANNED = {
    LIB + 'bounded_io.py': {1048576},
    LIB + 'repo_specs.py': {1048576},
    LIB + 'document_units.py': {1048576},
    LIB + 'governing_docs.py': {1048576},
    LIB + 'ingestion.py': {1048576},
    LIB + 'review_policy.py': {262144},
    LIB + 'context_artifacts.py': {33554432},
    LIB + 'session_models.py': {20000, 300, 3600},
    LIB + 'native_runtime.py': {262144, 300, 3600},
    LIB + 'native_models.py': {300},
    LIB + 'hardening.py': {900},
    LIB + 'journal_domains.py': {1200},
    LIB + 'sqlite_store.py': {'busy_timeout=1000'},
    'skills/workflow/scripts/commands/build.py': {900},
    'adapters/claude-code/hook.py': {65536, 8192, 768, 'timeout=8'},
    # The brief paths named in AUT-1's sources (Task 11 moved them; they must not regress).
    LIB + 'context_budget.py': BRIEF_LITERALS,
    LIB + 'lifecycle_hooks.py': BRIEF_LITERALS | {262144},
    LIB + 'context_preparation.py': BRIEF_LITERALS,
    LIB + 'task_views.py': BRIEF_LITERALS,
    LIB + 'host_hook.py': BRIEF_LITERALS,
    LIB + 'runs.py': BRIEF_LITERALS,
    'skills/workflow/scripts/run.py': BRIEF_LITERALS,
}

# Chunk sizes passed to .read(, os.read( or os.write(, and slice bounds: each is a buffer size, not a limit.
ALLOWED = {
    (LIB + 'bounded_io.py', 11): 'CHUNK_BYTES, the streaming digest chunk size passed to handle.read(CHUNK_BYTES)',
    (LIB + 'context_preparation.py', 26): 'stream.read(65536), the hashing chunk size',
    (LIB + 'lifecycle_hooks.py', 74): 'max(262144, ...): the lifecycle worker output buffer, a different cap than any registered limit',
}


def _folded(node):
    """The integer a constant expression such as ``32 * 1024 * 1024`` folds to, else None."""
    if isinstance(node, ast.Constant) and type(node.value) is int:
        return node.value
    if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Mult, ast.Add, ast.Sub, ast.LShift, ast.Pow)):
        left, right = _folded(node.left), _folded(node.right)
        if left is not None and right is not None:
            return {ast.Mult: lambda: left * right, ast.Add: lambda: left + right, ast.Sub: lambda: left - right,
                    ast.LShift: lambda: left << right, ast.Pow: lambda: left ** right}[type(node.op)]()
    return None


def literal_hits(path, values):
    return source_hits((ROOT / path).read_text(encoding='utf-8'), values)


def source_hits(source, values):
    tree = ast.parse(source)
    hits = []
    for node in ast.walk(tree):
        folded = _folded(node)
        if folded in values and not isinstance(node, ast.Constant) or (isinstance(node, ast.Constant) and folded in values):
            hits.append((node.lineno, folded))
        if isinstance(node, ast.keyword) and node.arg == 'timeout' and 'timeout=8' in values and _folded(node.value) == 8:
            hits.append((node.value.lineno, 'timeout=8'))
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            hits.extend((node.lineno, text) for text in values if isinstance(text, str) and text in node.value and '=' in text)
    return sorted(set(hits))


class LiteralScanTests(unittest.TestCase):
    def test_no_module_hard_codes_a_registered_limit(self):
        found = []
        for path, values in SCANNED.items():
            for line, value in literal_hits(path, values):
                if (path, line) not in ALLOWED:
                    found.append(f'{path}:{line} holds {value!r}')
        self.assertEqual(found, [], 'a registered limit is hard-coded; read it from workflow_lib.limits')

    def test_scan_fails_when_a_registered_literal_is_reintroduced(self):
        path = LIB + 'lifecycle_hooks.py'
        source = (ROOT / path).read_text(encoding='utf-8')
        self.assertEqual(source_hits(source, {20000}), [])
        regressed = source + '\nRELAPSE = 20000\nx = max(1, 8192)\n'
        lines = regressed.splitlines()
        hits = source_hits(regressed, BRIEF_LITERALS)
        self.assertEqual([(lines[line - 1].strip(), value) for line, value in hits],
                         [('RELAPSE = 20000', 20000), ('x = max(1, 8192)', 8192)])
        self.assertTrue(all((path, line) not in ALLOWED for line, _ in hits))

    def test_allow_list_names_only_buffer_sizes(self):
        for (path, line), reason in ALLOWED.items():
            source = (ROOT / path).read_text(encoding='utf-8').splitlines()[line - 1]
            self.assertTrue(any(mark in source for mark in ('.read(', 'CHUNK', 'os.write(', 'max(262144')), f'{path}:{line} {source}')
            self.assertTrue(reason)


def git(repo, *args):
    subprocess.run(['git', '-c', 'user.name=t', '-c', 'user.email=t@example.invalid', '-c', 'commit.gpgsign=false',
                    *args], cwd=repo, check=True, capture_output=True)


def make_repo(settings=None):
    temp = tempfile.TemporaryDirectory()
    repo = Path(temp.name).resolve() / 'project'
    repo.mkdir()
    git(repo, 'init', '-q')
    (repo / 'README.md').write_text('x\n', encoding='utf-8')
    git(repo, 'add', '.')
    git(repo, 'commit', '-q', '-m', 'init')
    if settings:
        commit_settings(repo, settings)
    return temp, repo


def commit_settings(repo, limits):
    path = Path(repo) / SETTINGS
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps({'schema_version': 1, 'limits': limits}), encoding='utf-8')
    git(repo, 'add', SETTINGS)
    git(repo, 'commit', '-q', '-m', 'settings')


class SiteCase(unittest.TestCase):
    def repo(self, settings=None):
        temp, repo = make_repo(settings)
        self.addCleanup(temp.cleanup)
        return repo

    def assertLimit(self, error, code, name, measured, effective, source):
        self.assertEqual(error.code, code, error.message)
        details = error.details
        self.assertEqual([details[field] for field in FIELDS], [name, measured, effective, source, name], details)


class ReadLimitRefusalTests(SiteCase):
    def test_spec_pair_over_limit_names_limit(self):
        repo = self.repo()
        (repo / 'docs/specs').mkdir(parents=True)
        (repo / 'docs/specs/a.json').write_text('{' + ' ' * 1048575 + '}')
        (repo / 'docs/specs/a.md').write_text('# a\n')
        from workflow_lib.repo_specs import read_spec_pair
        self.assertEqual((repo / 'docs/specs/a.json').stat().st_size, 1048577)
        with self.assertRaises(WorkflowError) as caught:
            read_spec_pair(repo, 'docs/specs/a.json')
        self.assertLimit(caught.exception, 'SPEC_PAIR_OVER_LIMIT', 'repository.read_max_bytes', 1048577, 1048576, 'default')
        self.assertEqual(caught.exception.details['omission']['reason'], 'READ_LIMIT_EXCEEDED')

    def test_spec_pair_read_cap_follows_the_committed_setting(self):
        repo = self.repo({'repository.read_max_bytes': 2000000})
        (repo / 'docs/specs').mkdir(parents=True)
        (repo / 'docs/specs/a.json').write_text('{' + ' ' * 1048575 + '}')
        (repo / 'docs/specs/a.md').write_text('# a\n')
        from workflow_lib.repo_specs import read_spec_pair
        with self.assertRaises(WorkflowError) as caught:
            read_spec_pair(repo, 'docs/specs/a.json')
        self.assertNotEqual(caught.exception.code, 'SPEC_PAIR_OVER_LIMIT')
        commit_settings(repo, {'repository.read_max_bytes': 1048577})
        (repo / 'docs/specs/a.json').write_text('{' + ' ' * 1048576 + '}')
        with self.assertRaises(WorkflowError) as caught:
            read_spec_pair(repo, 'docs/specs/a.json')
        self.assertLimit(caught.exception, 'SPEC_PAIR_OVER_LIMIT', 'repository.read_max_bytes', 1048578, 1048577, 'project')

    def test_context_source_over_limit_names_limit(self):
        repo = self.repo({'repository.read_max_bytes': 5000})
        (repo / 'big.md').write_text('# Big\n' + 'x' * 5000)
        git(repo, 'add', 'big.md')
        git(repo, 'commit', '-q', '-m', 'big')
        from workflow_lib.document_units import select_document_units
        with self.assertRaises(WorkflowError) as caught:
            select_document_units({'big': {'root': str(repo), 'path': 'big.md'}}, [{'source_id': 'big'}], {})
        self.assertLimit(caught.exception, 'CONTEXT_SOURCE_OVER_LIMIT', 'repository.read_max_bytes', 5006, 5000, 'project')

    def test_malformed_settings_never_block_a_context_source_read(self):
        repo = self.repo()
        (repo / SETTINGS).parent.mkdir(exist_ok=True)
        (repo / SETTINGS).write_text('{not json')
        git(repo, 'add', SETTINGS)
        git(repo, 'commit', '-q', '-m', 'bad settings')
        (repo / 'g.md').write_text('# G\ntext\n')
        git(repo, 'add', 'g.md')
        git(repo, 'commit', '-q', '-m', 'g')
        from workflow_lib.document_units import select_document_units
        select_document_units({'g': {'root': str(repo), 'path': 'g.md'}}, [{'source_id': 'g'}], {})

    def test_ingest_file_too_large_names_limit(self):
        from workflow_lib.ingestion import ingest_sources
        repo = self.repo({'ingest.file_max_bytes': 30})
        (repo / 'docs/big.md').write_text('x' * 50)
        (repo / 'docs/ok.md').write_text('ok\n')
        git(repo, 'add', '.')
        git(repo, 'commit', '-q', '-m', 'docs')
        out = ingest_sources({'location': str(repo)}, ['docs'], {}, {})
        omitted = [o for o in out['omissions'] if o['reason'] == 'INGEST_FILE_TOO_LARGE' and o['path'] == 'docs/big.md']
        self.assertEqual(omitted, [{'path': 'docs/big.md', 'reason': 'INGEST_FILE_TOO_LARGE', 'bytes': 50, 'limit': 'ingest.file_max_bytes',
                                    'measured': 50, 'effective': 30, 'source': 'project', 'setting': 'ingest.file_max_bytes'}])
        out = ingest_sources({'location': str(repo)}, ['docs'], {'max_file_bytes': 10}, {})
        self.assertEqual([(o['effective'], o['source']) for o in out['omissions'] if o['path'] == 'docs/big.md'], [(10, 'argument')])
        default = self.repo()
        (default / 'big.md').write_text('x' * 1048577)
        out = ingest_sources({'location': str(default)}, ['.'], {}, {})
        self.assertEqual([(o['measured'], o['effective'], o['source']) for o in out['omissions']], [(1048577, 1048576, 'default')])

    def test_governing_docs_over_limit_names_limit(self):
        from workflow_lib import governing_docs
        project = self.repo()
        org = self.repo()
        (org / 'rules.md').write_text('## A: First\n' + 'x' * 1048577)
        (org / 'docs').mkdir()
        (org / 'docs/devflow-org.json').write_text(json.dumps({'schema_version': 1, 'id': 'o', 'documents': [
            {'category': 'coding-standards', 'path': 'rules.md', 'rule_ids': ['A']}]}))
        (project / 'docs').mkdir(exist_ok=True)
        (project / 'docs/devflow-context.json').write_text(json.dumps({
            'schema_version': 1, 'org': {'id': 'o', 'url': str(org)}, 'documents': [], 'overrides': {}}))
        for repo in (org, project):
            git(repo, 'add', '.')
            git(repo, 'commit', '-q', '-m', 'docs')
        with self.assertRaises(WorkflowError) as caught:
            governing_docs.resolve_governing_docs(project, org)
        error = caught.exception
        self.assertEqual(error.code, 'INVALID_GOVERNING_DOCS')
        self.assertEqual([error.details[field] for field in FIELDS[:1] + FIELDS[2:]],
                         ['repository.read_max_bytes', 1048576, 'default', 'repository.read_max_bytes'])
        self.assertGreater(error.details['measured'], 1048576)


class OtherLimitRefusalTests(SiteCase):
    def test_review_record_limit_names_limit(self):
        from workflow_lib.review_policy import bounded
        bounded({'text': 'x' * 100})
        with self.assertRaises(WorkflowError) as caught:
            bounded({'text': 'x' * 262144})
        error = caught.exception
        self.assertLimit(error, 'REVIEW_RECORD_LIMIT', 'review.record_max_bytes', error.details['measured'], 262144, 'default')
        self.assertGreater(error.details['measured'], 262144)
        settings = {'limits': {'review.record_max_bytes': 300000}}
        bounded({'text': 'x' * 262144}, settings=settings)
        with self.assertRaises(WorkflowError) as caught:
            bounded({'text': 'x' * 300000}, settings=settings)
        self.assertEqual((caught.exception.details['effective'], caught.exception.details['source']), (300000, 'project'))

    def test_native_context_overflow_names_limit(self):
        from workflow_lib.native_runtime import invocation_context
        binding = {'host': 'claude', 'actor_id': 'a'}
        with self.assertRaises(WorkflowError) as caught:
            invocation_context(binding, 'implementation', {'k': 'v'}, 'x' * 300000, 2000000)
        error = caught.exception
        self.assertLimit(error, 'NATIVE_CONTEXT_OVERFLOW', 'review.reviewer_prompt_max_bytes', error.details['measured'], 262144, 'default')
        self.assertGreater(error.details['measured'], 262144)
        self.assertIn('known_text_bytes', error.details)
        with self.assertRaises(WorkflowError) as caught:
            invocation_context(binding, 'implementation', {'k': 'v'}, 'x' * 5000, 3000)
        error = caught.exception
        self.assertLimit(error, 'NATIVE_CONTEXT_OVERFLOW', 'context.brief_max_bytes', error.details['measured'], 3000, 'argument')
        run = {'limit_overrides': {'review.reviewer_prompt_max_bytes': 400000}}
        invocation_context(binding, 'implementation', {'k': 'v'}, 'x' * 300000, 2000000, run=run)

    def test_native_timeout_invalid_names_limit(self):
        from workflow_lib.limits import invoke_timeout
        self.assertEqual(invoke_timeout({}), 300)
        self.assertEqual(invoke_timeout({'timeout_seconds': 3600}), 3600)
        for value in (3601, 0, True, '5', None):
            with self.subTest(value=value), self.assertRaises(WorkflowError) as caught:
                invoke_timeout({'timeout_seconds': value})
            self.assertLimit(caught.exception, 'NATIVE_TIMEOUT_INVALID', 'review.invoke_timeout_seconds', value, 300, 'default')
            self.assertEqual(caught.exception.details['hard_max'], 3600)
        run = {'limit_overrides': {'review.invoke_timeout_seconds': 600}}
        self.assertEqual(invoke_timeout({}, run=run), 600)
        with self.assertRaises(WorkflowError) as caught:
            invoke_timeout({'timeout_seconds': 4000}, run=run)
        self.assertEqual((caught.exception.details['effective'], caught.exception.details['source']), (600, 'run-override'))

    def test_specialist_prompt_cap_refusal_names_limit(self):
        from workflow_lib.limits import specialist_prompt_check
        specialist_prompt_check(20000)
        with self.assertRaises(WorkflowError) as caught:
            specialist_prompt_check(20001, code='SESSION_MODEL_BLOCKED')
        self.assertLimit(caught.exception, 'SESSION_MODEL_BLOCKED', 'review.specialist_prompt_max_bytes', 20001, 20000, 'default')
        run = {'limit_overrides': {'review.specialist_prompt_max_bytes': 30000}}
        specialist_prompt_check(25000, run=run)
        with self.assertRaises(WorkflowError) as caught:
            specialist_prompt_check(30001, run=run)
        self.assertEqual((caught.exception.details['effective'], caught.exception.details['source']), (30000, 'run-override'))

    def test_context_artifact_cap_refusal_names_limit(self):
        from workflow_lib.context_artifacts import store_context_artifact
        with tempfile.TemporaryDirectory() as root:
            with self.assertRaises(WorkflowError) as caught:
                store_context_artifact(Path(root), {'text': 'x' * (33554432 + 10)}, {'kind': 't'})
            error = caught.exception
            self.assertLimit(error, 'CONTEXT_ARTIFACT_OVERFLOW', 'context.artifact_max_bytes', error.details['measured'], 33554432, 'default')
            self.assertGreater(error.details['measured'], 33554432)
            small = {'limits': {'context.artifact_max_bytes': 1000}}
            with self.assertRaises(WorkflowError) as caught:
                store_context_artifact(Path(root), {'text': 'x' * 2000}, {'kind': 't'}, settings=small)
            self.assertEqual((caught.exception.details['effective'], caught.exception.details['source']), (1000, 'project'))
            self.assertIn('artifact_id', store_context_artifact(Path(root), {'text': 'ok'}, {'kind': 't'}, settings=small))

    def test_build_verify_timeout_refusal_names_limit(self):
        from commands import build
        def resolve(timeout):
            parsed = SimpleNamespace(build_command='verify', root=tempfile.gettempdir(), run_id='r', timeout=timeout)
            with patch.object(build, 'read_command', return_value={'data': {}}):
                build._resolve_timeout(parsed)
            return parsed.timeout
        self.assertEqual(resolve(None), 900)
        self.assertEqual(resolve(900), 900)
        self.assertEqual(resolve(0), 0)
        with self.assertRaises(WorkflowError) as caught:
            resolve(1000)
        self.assertLimit(caught.exception, 'LIMIT_ABOVE_EFFECTIVE', 'build.verify_timeout_seconds', 1000, 900, 'default')
        self.assertIn('set-limit', caught.exception.details['recovery'])
        with self.assertRaises(WorkflowError) as caught:
            resolve(3601)
        self.assertEqual(caught.exception.code, 'LIMIT_ABOVE_HARD_BOUND')

    def test_build_verify_timeout_follows_committed_settings(self):
        from commands import build
        repo = self.repo({'build.verify_timeout_seconds': 1500})
        data = {'spec_pair': {'repo_id': 'r'}, 'repositories': {'r': {'location': str(repo)}}}
        for given, expected in ((None, 1500), (1500, 1500)):
            parsed = SimpleNamespace(build_command='verify', root=str(repo), run_id='r', timeout=given)
            with patch.object(build, 'read_command', return_value={'data': data}):
                build._resolve_timeout(parsed)
            self.assertEqual(parsed.timeout, expected)

    def test_adapter_io_cap_refusal_names_limit(self):
        from test_limits_brief_paths import AdapterTests
        case = AdapterTests('test_adapter_refuses_input_over_effective_cap_with_limit_fields')
        repo = self.repo({'claude_adapter.io_max_bytes': 32768})
        raw = case.payload(repo)
        raw = case.payload(repo, padding=40000 - len(raw))
        result = case.run_adapter(raw)
        self.assertEqual(result.returncode, 2, result.stderr)
        fields = case.diagnostic_fields(result)
        self.assertEqual([fields[name] for name in FIELDS],
                         ['claude_adapter.io_max_bytes', 40000, 32768, 'project', 'claude_adapter.io_max_bytes'])


class GateTimeoutTests(SiteCase):
    def configure(self, repo, timeout, state_repo=True):
        from commands import harden
        gate = {'repo_id': 'repo', 'command': [sys.executable]}
        if timeout is not None:
            gate['timeout_seconds'] = timeout
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'gates.json'
            path.write_text(json.dumps({'run_id': 'r', 'actor_id': 'human', 'gates': {'g': gate}}))
            parsed = SimpleNamespace(operation='configure', input=str(path), root=str(repo), operation_id='op',
                                     operation_id_explicit=False, expected_version=None)
            state = {'version': 0, 'operations': {}, 'data': {'repositories': {'repo': {'location': str(repo)}}}}
            recorded = []
            with patch.object(harden, 'read_command', return_value=state), \
                 patch.object(harden, 'commit', side_effect=lambda p, kind, request: recorded.append(request) or {}):
                harden._dispatch(parsed)
        return recorded[0]

    def test_gate_timeout_hard_bound_unchanged(self):
        repo = self.repo()
        self.assertEqual(self.configure(repo, 1200)['gates']['g']['timeout_seconds'], 1200)
        for value in (1201, 0, -1, True, 1.5, '1200'):
            with self.subTest(value=value), self.assertRaises(WorkflowError) as caught:
                self.configure(repo, value)
            self.assertLimit(caught.exception, 'INVALID_GATE_TIMEOUT', 'gate.timeout_seconds', value, 900, 'default')
            self.assertEqual(caught.exception.details['hard_max'], 1200)

    def test_configure_records_the_effective_timeout_when_a_project_sets_it(self):
        repo = self.repo({'gate.timeout_seconds': 600})
        self.assertEqual(self.configure(repo, None)['gates']['g']['timeout_seconds'], 600)
        self.assertEqual(self.configure(repo, 1000)['gates']['g']['timeout_seconds'], 1000)
        self.assertNotIn('timeout_seconds', self.configure(self.repo(), None)['gates']['g'])

    def test_gate_timeout_replay_ignores_current_settings(self):
        from workflow_lib import limits
        from workflow_lib.journal_domains import reduce_event
        repo = self.repo({'gate.timeout_seconds': 600})
        request = self.configure(repo, None)
        def replay():
            state = {'runs': {'r': {'status': 'active', 'plan': {'work_items': [{'repo_id': 'repo'}]}}},
                     'repositories': {'repo': {'location': str(repo)}}}
            with patch.object(limits, 'load_project_settings', side_effect=AssertionError('a reducer read settings')):
                receipt = reduce_event(state, 'domain.harden.configure', {'request': copy.deepcopy(request)}, 0)
            return state, receipt
        before = replay()
        commit_settings(repo, {'gate.timeout_seconds': 300})
        after = replay()
        self.assertEqual(before, after)
        self.assertEqual(after[0]['runs']['r']['hardening_config']['g']['timeout_seconds'], 600)


class ArtifactReadBackTests(SiteCase):
    def test_artifact_above_the_default_cap_reads_back_through_every_consumer(self):
        import dataclasses
        from workflow_lib import context_artifacts, context_checkpoints, hook_envelopes
        from workflow_lib.document_units import digest
        name = 'context.artifact_max_bytes'
        shrunk = dataclasses.replace(LIMITS[name], default=1000, hard_max=6000)
        raised = {'limits': {name: 5000}}
        with patch.dict(LIMITS, {name: shrunk}), tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with self.assertRaises(WorkflowError):
                context_artifacts.store_context_artifact(root, {'text': 'x' * 3000}, {'kind': 't'})
            ref = context_artifacts.store_context_artifact(root, {'text': 'x' * 3000}, {'kind': 't'}, settings=raised)
            self.assertEqual(context_artifacts.inspect_context_artifact(root, ref['artifact_id']), {'text': 'x' * 3000})
            path = Path(ref['artifact_ref'])
            self.assertEqual(context_artifacts._read(path)['value'], {'text': 'x' * 3000})
            self.assertEqual(context_artifacts.store_context_artifact(root, {'text': 'x' * 3000}, {'kind': 't'}, settings=raised), ref)
            snapshot = {'schema_version': 1, 'scope': {}, 'view': {'text': 'y' * 3000}}
            identifier = digest(snapshot)
            checkpoints = root / 'context-checkpoints'
            checkpoints.mkdir()
            (checkpoints / (identifier + '.json')).write_bytes(context_artifacts.canonical(snapshot))
            self.assertEqual(hook_envelopes._read_checkpoint(root, identifier, 'f'), snapshot)
            self.assertEqual(context_checkpoints._read(checkpoints / (identifier + '.json')), snapshot)
            (checkpoints / 'big.json').write_bytes(b'"' + b'z' * 7000 + b'"')
            with self.assertRaises(ValueError):
                context_artifacts._read(checkpoints / 'big.json')


class StatefulSiteTests(SiteCase):
    def test_review_record_cap_follows_the_run_override_and_the_committed_setting(self):
        from workflow_lib.review_policy import bounded, review_bindings
        subject = {'source_identity': 's', 'plan': {}}
        big = {'text': 'x' * 300000}
        with self.assertRaises(WorkflowError) as caught:
            review_bindings(subject, big)
        self.assertEqual(caught.exception.code, 'REVIEW_RECORD_LIMIT')
        subject['limit_overrides'] = {'review.record_max_bytes': 400000}
        try:
            review_bindings(subject, big)
        except WorkflowError as error:
            self.assertNotEqual(error.code, 'REVIEW_RECORD_LIMIT')
        except (KeyError, TypeError):
            pass
        from workflow_lib.test_challenges import execute_challenge
        repo = self.repo()
        with self.assertRaises(WorkflowError) as caught:
            execute_challenge(repo, {'pad': 'x' * 300000}, repo.parent / 'out')
        self.assertEqual(caught.exception.code, 'REVIEW_RECORD_LIMIT')
        commit_settings(repo, {'review.record_max_bytes': 400000})
        with self.assertRaises(WorkflowError) as caught:
            execute_challenge(repo, {'pad': 'x' * 300000}, repo.parent / 'out')
        self.assertNotEqual(caught.exception.code, 'REVIEW_RECORD_LIMIT')

    def test_session_invoke_timeout_and_record_cap_follow_the_committed_setting(self):
        from workflow_lib.limits import invoke_timeout
        from workflow_lib.session_models import session_settings
        repo = self.repo({'review.invoke_timeout_seconds': 1500})
        subject = {'repositories': {'repo-1': {'location': str(repo)}}}
        self.assertEqual(invoke_timeout({}, settings=session_settings(subject), run=subject), 1500)
        subject['limit_overrides'] = {'review.invoke_timeout_seconds': 1800}
        self.assertEqual(invoke_timeout({}, settings=session_settings(subject), run=subject), 1800)
        self.assertEqual(session_settings({}), {})

    def test_sqlite_busy_timeout_comes_from_the_registry(self):
        from workflow_lib import sqlite_store
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            sqlite_store.initialize_store(root)
            with sqlite_store._connection(root) as conn:
                self.assertEqual(conn.execute('PRAGMA busy_timeout').fetchone()[0], LIMITS['sqlite.busy_timeout_ms'].default)
            with patch.object(sqlite_store, 'effective_limit', return_value={'value': 2500}), sqlite_store._connection(root) as conn:
                self.assertEqual(conn.execute('PRAGMA busy_timeout').fetchone()[0], 2500)


class EntryPointTests(SiteCase):
    def gate_dispatch(self, repo, recorded):
        from commands import harden
        gate_config = {'repo_id': 'repo', 'command': [sys.executable]}
        state = {'version': 0, 'operations': {}, 'data': {'runs': {'r': {
            'hardening_config': {'g': gate_config}, 'hardening_config_hash': 'h'}},
            'repositories': {'repo': {'location': str(repo)}}}}
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'gate.json'
            path.write_text(json.dumps({'run_id': 'r', 'gate_id': 'g'}))
            parsed = SimpleNamespace(operation='gate', input=str(path), root=directory, operation_id='fresh',
                                     operation_id_explicit=True, expected_version=None, gate_env=None)
            def commit(_parsed, kind, request):
                recorded.append(kind)
                return {'replayed': False, 'proof': {}}
            with patch.object(harden, 'read_command', return_value=state), \
                 patch.object(harden, 'repository_fingerprint', return_value={}), \
                 patch.object(harden, 'commit', side_effect=commit):
                return harden._dispatch(parsed)

    def test_malformed_settings_refuse_a_gate_before_any_started_event(self):
        repo = self.repo()
        (repo / SETTINGS).parent.mkdir(exist_ok=True)
        (repo / SETTINGS).write_text('{broken')
        git(repo, 'add', SETTINGS)
        git(repo, 'commit', '-q', '-m', 'broken settings')
        recorded = []
        with self.assertRaises(WorkflowError) as caught:
            self.gate_dispatch(repo, recorded)
        self.assertEqual(caught.exception.code, 'SETTINGS_INVALID')
        self.assertEqual(recorded, [])

    def test_gate_timeout_is_resolved_before_the_started_event(self):
        repo = self.repo({'gate.timeout_seconds': 600})
        recorded = []
        seen = []
        from workflow_lib import hardening
        def verify(*args, **kwargs):
            seen.append(kwargs['timeout_seconds'])
            return {'passed': True, 'timeout_seconds': kwargs['timeout_seconds']}
        with patch('commands.harden.verify_gate', side_effect=verify):
            try:
                self.gate_dispatch(repo, recorded)
            except Exception:
                pass
        self.assertEqual(recorded[:1], ['domain.harden.started'])
        self.assertEqual(seen, [600])

    def test_same_id_configure_retry_with_a_project_timeout_replays(self):
        from commands import harden
        repo = self.repo({'gate.timeout_seconds': 600})
        def configure(operations):
            with tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / 'gates.json'
                path.write_text(json.dumps({'run_id': 'r', 'actor_id': 'human', 'gates': {'g': {
                    'repo_id': 'repo', 'command': [sys.executable]}}}))
                parsed = SimpleNamespace(operation='configure', input=str(path), root=directory, operation_id='op',
                                         operation_id_explicit=True, expected_version=None)
                state = {'version': 1, 'operations': operations,
                         'data': {'repositories': {'repo': {'location': str(repo)}}}}
                recorded = []
                with patch.object(harden, 'read_command', return_value=state), \
                     patch.object(harden, 'commit', side_effect=lambda p, kind, request: recorded.append(request) or {}):
                    harden._dispatch(parsed)
                return recorded[0]
        first = configure({})
        self.assertEqual(first['gates']['g']['timeout_seconds'], 600)
        commit_settings(repo, {'gate.timeout_seconds': 300})
        retry = configure({'op': {'kind': 'domain.harden.configure', 'payload': {'request': first}}})
        self.assertEqual(retry, first)

    def test_build_verify_retry_reuses_the_recorded_timeout_without_reading_state(self):
        from commands import build
        parsed = SimpleNamespace(build_command='verify', root=tempfile.gettempdir(), run_id='r', timeout=None, operation_id='op')
        with patch('workflow_lib.tool_execution.recorded_timeout', return_value=700), \
             patch.object(build, 'read_command', side_effect=AssertionError('read the state again')):
            build._resolve_timeout(parsed)
        self.assertEqual(parsed.timeout, 700)

    def test_tool_claim_records_the_accepted_timeout(self):
        from workflow_lib import tool_execution
        with patch.object(tool_execution, 'operation_lookup', return_value={'payload': {'request': {'record': {'timeout_seconds': 640}}}}):
            self.assertEqual(tool_execution.recorded_timeout('root', 'op'), 640)
        with patch.object(tool_execution, 'operation_lookup', return_value=None):
            self.assertIsNone(tool_execution.recorded_timeout('root', 'op'))

    def test_spec_approval_guard_is_strict_and_the_hook_gate_stays_lenient(self):
        from workflow_lib import store
        from workflow_lib.repo_specs import assert_repo_spec_approval
        repo = self.repo()
        (repo / SETTINGS).parent.mkdir(exist_ok=True)
        (repo / SETTINGS).write_text('{broken')
        git(repo, 'add', SETTINGS)
        git(repo, 'commit', '-q', '-m', 'broken settings')
        record = {'json_path': 'docs/specs/a.json'}
        with self.assertRaises(WorkflowError) as caught:
            assert_repo_spec_approval(repo, record)
        self.assertEqual(caught.exception.code, 'SETTINGS_INVALID')
        with self.assertRaises(WorkflowError) as caught:
            assert_repo_spec_approval(repo, record, lenient=True)
        self.assertNotEqual(caught.exception.code, 'SETTINGS_INVALID')
        state = {'data': {'spec_pair': {'repo_id': 'r', **record}, 'repositories': {'r': {'location': str(repo)}}}}
        with self.assertRaises(WorkflowError) as caught:
            store._guard_spec_approval(state, {'kind': 'spec.approved'})
        self.assertEqual(caught.exception.code, 'SETTINGS_INVALID')


class ReportCapPairTests(SiteCase):
    """Every pair of checks over one reviewer report uses the same effective record cap."""

    def report(self):
        return {'verdict': 'pass', 'findings': [], 'blockers': [], 'reviewed_files': ['f' * 300000]}

    def test_raised_run_override_admits_the_report_at_every_check_and_the_seal(self):
        from workflow_lib.adversarial_reviews import seal_actual_report, semantic_report_hash
        from workflow_lib.review_authorizations import acceptance_report_hash, seal_acceptance_output
        from workflow_lib.review_policy import bounded
        report = self.report()
        output = json.dumps(report)
        self.assertGreater(len(output), 262144)
        run = {'limit_overrides': {'review.record_max_bytes': 524288}}
        bounded(report, run=run)
        expected = semantic_report_hash(report, run=run)
        self.assertEqual(seal_actual_report(output, run=run), expected)
        self.assertTrue(acceptance_report_hash(report, run=run))
        self.assertTrue(seal_acceptance_output(output, run=run))

    def test_without_the_override_the_same_report_refuses_everywhere(self):
        from workflow_lib.adversarial_reviews import seal_actual_report, semantic_report_hash
        from workflow_lib.review_policy import bounded
        report = self.report()
        for check in (lambda: bounded(report), lambda: semantic_report_hash(report)):
            with self.assertRaises(WorkflowError) as caught:
                check()
            self.assertEqual(caught.exception.code, 'REVIEW_RECORD_LIMIT')
        self.assertIsNone(seal_actual_report(json.dumps(report)))

    def test_validate_adversarial_review_hashes_with_the_subjects_cap(self):
        import inspect
        from workflow_lib import adversarial_reviews, finding_index
        for source in (inspect.getsource(adversarial_reviews.validate_adversarial_review),
                       inspect.getsource(finding_index._recorded_review)):
            self.assertNotIn('semantic_report_hash(sealed)', source)
            self.assertNotIn('semantic_report_hash(review)', source)


if __name__ == '__main__':
    unittest.main()
