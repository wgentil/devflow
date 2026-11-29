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
import unittest.mock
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
    LIB + 'native_runtime.py': {262144, 300, 3600, 65536},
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
    # Task 12b: the limits the first list missed.
    LIB + 'interactive_routing.py': {65536},
    LIB + 'standalone_reviews.py': {33554432},
    'skills/workflow/scripts/context_hooks.py': {262144},
    LIB + 'review_driver.py': {300},
    'skills/workflow/scripts/commands/enforcement.py': {300},
    LIB + 'session_evidence.py': {300},
    LIB + 'context_transport.py': {33554432},
    LIB + 'context_parent_inputs.py': {33554432},
    LIB + 'storage_gc.py': {33554432},
}

NEW_MODULE_LITERALS = {
    LIB + 'native_runtime.py': 65536,
    LIB + 'interactive_routing.py': 65536,
    LIB + 'standalone_reviews.py': 33554432,
    'skills/workflow/scripts/context_hooks.py': 262144,
    LIB + 'review_driver.py': 300,
    'skills/workflow/scripts/commands/enforcement.py': 300,
    LIB + 'session_evidence.py': 300,
    LIB + 'context_transport.py': 33554432,
    LIB + 'context_parent_inputs.py': 33554432,
    LIB + 'storage_gc.py': 33554432,
}

# Chunk sizes passed to .read(, os.read( or os.write(, and slice bounds: each is a buffer size, not a limit.
ALLOWED = {
    (LIB + 'bounded_io.py', 11): 'CHUNK_BYTES, the streaming digest chunk size passed to handle.read(CHUNK_BYTES)',
    (LIB + 'context_preparation.py', 26): 'stream.read(65536), the hashing chunk size',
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

    def test_scan_catches_a_reintroduced_literal_in_each_new_module(self):
        for path, literal in NEW_MODULE_LITERALS.items():
            with self.subTest(path=path):
                source = (ROOT / path).read_text(encoding='utf-8')
                self.assertEqual(source_hits(source, {literal}), [], f'{path} already holds {literal}')
                regressed = source + f'\nRELAPSE = {literal}\n'
                hits = source_hits(regressed, {literal})
                self.assertEqual([value for _, value in hits], [literal])
                self.assertIn(path, SCANNED)
                self.assertIn(literal, SCANNED[path])

    def test_allow_list_names_only_buffer_sizes(self):
        for (path, line), reason in ALLOWED.items():
            source = (ROOT / path).read_text(encoding='utf-8').splitlines()[line - 1]
            self.assertTrue(any(mark in source for mark in ('.read(', 'CHUNK', 'os.write(')), f'{path}:{line} {source}')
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
        (repo / 'big.md').write_bytes(b'# Big\n' + b'x' * 5000)   # 5006 bytes on every platform (no CRLF)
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


class NativePromptLimitTests(SiteCase):
    NAME = 'native.invoke_prompt_max_bytes'

    def native_state(self, repo=None, override=None):
        from test_hosts import attachment, host_state
        from workflow_lib.hosts import apply_host_event
        state = host_state()
        apply_host_event(state, 'attach', attachment())
        apply_host_event(state, 'model-override', {'binding_id': 'b1', 'revision': 1, 'pin': 'candidate', 'allow_unvalidated': True})
        if repo is not None:
            state['spec_pair'] = {'repo_id': 'repo'}
            state['repositories'] = {'repo': {'location': str(repo)}}
        if override is not None:
            state['runs']['run']['limit_overrides'] = {self.NAME: override}
        return state

    def invoke(self, state, prompt, root=None):
        from workflow_lib.native_runtime import invoke
        from workflow_lib.store import transact
        backend = unittest.mock.Mock()
        backend.identity.return_value = {'account_key': 'account', 'cacheable': True}
        backend.discover.return_value = {'capabilities': {'configure': True, 'observe': True, 'models': ['candidate'], 'efforts': ['medium'],
                                                           'model_efforts': {'candidate': ['medium']}}, 'discovery': {'models': {'candidate': 'available'}}}
        backend.configure.return_value = {'observed': {'provider': 'openai', 'model': 'candidate', 'effort': 'medium'},
                                          'observation_source': 'host-effective-configuration', 'invocation_ref': 'codex://actual'}
        backend.invoke.return_value = {'status': 'completed', 'observed': {'provider': 'openai', 'model': 'candidate', 'effort': 'medium'},
                                       'observation_source': 'host-effective-configuration', 'invocation_ref': 'codex://actual', 'output': 'ok'}
        with tempfile.TemporaryDirectory() as temp:
            if root is None:
                root = Path(temp)
                transact(root, 0, 'seed', {'kind': 'fixture', 'payload': state})
            request = {'binding_id': 'b1', 'revision': 1, 'invocation_id': 'work', 'stage': 'implementation', 'prompt': prompt}
            with patch('workflow_lib.native_runtime.CodexBackend', return_value=backend):
                return invoke(root, request, 'native')

    def prompt_refusal(self, state, prompt):
        """The prompt-limit refusal of an invocation, or None when the prompt passed that check (a later check may still refuse)."""
        try:
            self.invoke(state, prompt)
        except WorkflowError as error:
            if error.code == 'NATIVE_PROMPT_OVER_LIMIT':
                return error
        except KeyError:
            pass
        return None

    def test_native_invoke_prompt_refusal_carries_the_five_fields(self):
        from host_isolation import isolate_hosts
        isolate_hosts(self)
        self.assertIsNone(self.prompt_refusal(self.native_state(), 'x' * 65536))
        error = self.prompt_refusal(self.native_state(), 'x' * 65537)
        self.assertLimit(error, 'NATIVE_PROMPT_OVER_LIMIT', self.NAME, 65537, 65536, 'default')
        self.assertIn(self.NAME, error.message)
        for blank in ('', '   '):
            with self.assertRaises(WorkflowError) as caught:
                self.invoke(self.native_state(), blank)
            self.assertEqual(caught.exception.code, 'NATIVE_INPUT_REQUIRED')

    def test_native_invoke_prompt_cap_follows_the_committed_setting_and_the_run_override(self):
        from host_isolation import isolate_hosts
        isolate_hosts(self)
        repo = self.repo({self.NAME: 100000})
        self.assertIsNone(self.prompt_refusal(self.native_state(repo), 'x' * 90000))
        error = self.prompt_refusal(self.native_state(repo), 'x' * 100001)
        self.assertLimit(error, 'NATIVE_PROMPT_OVER_LIMIT', self.NAME, 100001, 100000, 'project')
        small = self.repo({self.NAME: 1000})
        error = self.prompt_refusal(self.native_state(small), 'x' * 1001)
        self.assertEqual((error.details['effective'], error.details['source']), (1000, 'project'))
        self.assertIsNone(self.prompt_refusal(self.native_state(small, override=70000), 'x' * 69000))
        error = self.prompt_refusal(self.native_state(small, override=70000), 'x' * 70001)
        self.assertEqual((error.details['effective'], error.details['source']), (70000, 'run-override'))

    def test_same_id_replay_survives_a_lowered_prompt_limit(self):
        from host_isolation import isolate_hosts
        from workflow_lib.native_runtime import invoke
        from workflow_lib.store import read_state, transact
        isolate_hosts(self)
        root = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__('shutil').rmtree(root, ignore_errors=True))
        transact(root, 0, 'seed', {'kind': 'fixture', 'payload': self.native_state(override=100000)})
        prompt = 'x' * 500
        self.assertEqual(self.invoke(None, prompt, root=root)['status'], 'allow')
        state = read_state(root)
        runs = copy.deepcopy(state['data']['runs'])
        runs['run']['limit_overrides'] = {self.NAME: 100}
        transact(root, state['version'], 'lower', {'kind': 'fixture', 'payload': {'runs': runs}})
        self.assertTrue(self.invoke(None, prompt, root=root)['replayed'])
        # A new request under the lowered limit is refused, naming the limit.
        with self.assertRaises(WorkflowError) as caught:
            invoke(root, {'binding_id': 'b1', 'revision': 1, 'invocation_id': 'other', 'stage': 'implementation', 'prompt': prompt}, 'other-op')
        self.assertLimit(caught.exception, 'NATIVE_PROMPT_OVER_LIMIT', self.NAME, 500, 100, 'run-override')

    def test_interactive_delegation_prompt_refusal_and_setting(self):
        from test_interactive_routing import InteractiveRoutingTests
        from workflow_lib.interactive_routing import prepare_delegation
        from workflow_lib.store import read_state, transact
        case = InteractiveRoutingTests()
        case.setUp()
        self.addCleanup(case.doCleanups)
        with self.assertRaises(WorkflowError) as caught:
            prepare_delegation(case.root, {**case.request, 'prompt': 'x' * 65537})
        self.assertLimit(caught.exception, 'NATIVE_PROMPT_OVER_LIMIT', self.NAME, 65537, 65536, 'default')
        self.assertIn(self.NAME, caught.exception.message)
        with self.assertRaises(WorkflowError) as caught:
            prepare_delegation(case.root, {**case.request, 'prompt': ' '})
        self.assertEqual(caught.exception.code, 'NATIVE_INPUT_REQUIRED')
        repo = self.repo({self.NAME: 2000})
        state = read_state(case.root)
        data = state['data']
        data['spec_pair'] = {'repo_id': 'prompt-repo'}
        data.setdefault('repositories', {})['prompt-repo'] = {'location': str(repo)}
        transact(case.root, state['version'], 'prompt-setting', {'kind': 'fixture', 'payload': data})
        with self.assertRaises(WorkflowError) as caught:
            prepare_delegation(case.root, {**case.request, 'prompt': 'x' * 2001})
        self.assertLimit(caught.exception, 'NATIVE_PROMPT_OVER_LIMIT', self.NAME, 2001, 2000, 'project')


class StandaloneSnapshotLimitTests(SiteCase):
    NAME = 'review.standalone_snapshot_max_bytes'

    def project(self, settings=None, files=None):
        repo = self.repo(settings)
        for name, size in (files or {}).items():
            (repo / name).write_text('y' * size, encoding='utf-8')
        return repo

    def refusal(self, repo, request=None):
        from workflow_lib.standalone_reviews import select_source
        with self.assertRaises(WorkflowError) as caught:
            select_source(repo, request or {'mode': 'working-tree'})
        return caught.exception

    def test_total_snapshot_over_the_cap_carries_the_five_fields(self):
        repo = self.project({self.NAME: 1000}, {'a.txt': 600, 'b.txt': 600})
        error = self.refusal(repo)
        self.assertEqual(error.code, 'STANDALONE_REVIEW_BLOCKED')
        self.assertGreater(error.details['measured'], 1000)
        self.assertLimit(error, 'STANDALONE_REVIEW_BLOCKED', self.NAME, error.details['measured'], 1000, 'project')
        self.assertIn(self.NAME, error.message)

    def test_one_file_over_the_cap_carries_the_five_fields(self):
        repo = self.project({self.NAME: 1000}, {'big.txt': 1500})
        error = self.refusal(repo)
        self.assertLimit(error, 'STANDALONE_REVIEW_BLOCKED', self.NAME, 1500, 1000, 'project')
        self.assertIn(self.NAME, error.message)

    def test_git_material_over_the_cap_carries_the_five_fields(self):
        repo = self.project({self.NAME: 1000})
        base = subprocess.run(['git', 'rev-parse', 'HEAD'], cwd=repo, capture_output=True, text=True, check=True).stdout.strip()
        (repo / 'big.txt').write_text('z' * 5000, encoding='utf-8')
        git(repo, 'add', 'big.txt')
        git(repo, 'commit', '-q', '-m', 'big')
        error = self.refusal(repo, {'mode': 'committed-range', 'base': base, 'head': 'HEAD'})
        self.assertEqual(error.code, 'STANDALONE_REVIEW_BLOCKED')
        self.assertEqual((error.details['limit'], error.details['effective'], error.details['source'], error.details['setting']),
                         (self.NAME, 1000, 'project', self.NAME))
        self.assertGreater(error.details['measured'], 1000)

    def test_a_committed_setting_changes_the_outcome_and_the_default_applies_otherwise(self):
        from workflow_lib.standalone_reviews import select_source
        repo = self.project(None, {'a.txt': 600, 'b.txt': 600})
        self.assertIn('a.txt', select_source(repo, {'mode': 'working-tree'})[0]['files'])
        repo = self.project({self.NAME: 1000}, {'a.txt': 600, 'b.txt': 600})
        self.refusal(repo)
        repo = self.project({self.NAME: 5000}, {'a.txt': 600, 'b.txt': 600})
        self.assertIn('b.txt', select_source(repo, {'mode': 'working-tree'})[0]['files'])

    def test_default_cap_refusal_names_the_default(self):
        import dataclasses
        shrunk = dataclasses.replace(LIMITS[self.NAME], default=1000)
        repo = self.project(None, {'a.txt': 600, 'b.txt': 600})
        with patch.dict(LIMITS, {self.NAME: shrunk}):
            error = self.refusal(repo)
        self.assertEqual((error.details['effective'], error.details['source']), (1000, 'default'))

    def test_malformed_committed_settings_refuse_the_command_and_never_a_selection_check(self):
        from workflow_lib.standalone_reviews import selection_current, select_source, start_standalone
        repo = self.project(None, {'a.txt': 10})
        (repo / SETTINGS).parent.mkdir(exist_ok=True)
        (repo / SETTINGS).write_text('{not json', encoding='utf-8')
        git(repo, 'add', SETTINGS)
        git(repo, 'commit', '-q', '-m', 'bad settings')
        with tempfile.TemporaryDirectory() as out, self.assertRaises(WorkflowError) as caught:
            start_standalone(repo, {'mode': 'working-tree'}, Path(out) / 'session.db')
        self.assertEqual(caught.exception.code, 'SETTINGS_INVALID')
        # The selection check a hook-reachable path runs never blocks on settings: the defaults apply and the scope is current.
        subject = {'standalone_scope': select_source(repo, {'mode': 'working-tree'})[0]}
        self.assertIs(selection_current(subject), True)
        (repo / 'a.txt').write_text('changed', encoding='utf-8')
        self.assertIs(selection_current(subject), False)

    def test_selection_check_over_the_cap_propagates_the_limit_refusal(self):
        from workflow_lib.standalone_reviews import assert_selection_current, selection_current, select_source
        repo = self.project(None, {'a.txt': 1500})
        subject = {'standalone_scope': select_source(repo, {'mode': 'working-tree'})[0]}
        self.assertIs(selection_current(subject), True)
        commit_settings(repo, {self.NAME: 1000})
        for check in (selection_current, assert_selection_current):
            with self.assertRaises(WorkflowError) as caught:
                check(subject)
            self.assertEqual(caught.exception.details['limit'], self.NAME)
            self.assertEqual((caught.exception.details['effective'], caught.exception.details['source']), (1000, 'project'))


class HookWorkerInputLimitTests(SiteCase):
    NAME = 'hook.worker_input_max_bytes'

    def worker(self, message):
        import context_hooks
        raw = (json.dumps(message) + '\n').encode()
        stdout = io.BytesIO()
        fake_in = SimpleNamespace(buffer=io.BytesIO(raw))
        fake_out = SimpleNamespace(buffer=stdout)
        with patch.object(sys, 'stdin', fake_in), patch.object(sys, 'stdout', fake_out):
            context_hooks.main()
        return json.loads(stdout.getvalue()), len(raw)

    def test_worker_refusal_keeps_the_block_outcome_and_carries_the_five_fields(self):
        result, size = self.worker({'name': 'nope', 'request': {'root': '/x', 'pad': 'p' * 300000}, 'max_bytes': 8192, 'deadline_seconds': 5})
        self.assertEqual((result['status'], result['reason_code']), ('block', 'HOOK_INPUT_UNAVAILABLE'))
        details = result['details']
        self.assertEqual([details[field] for field in FIELDS], [self.NAME, size, 262144, 'default', self.NAME], details)

    def test_worker_honours_the_cap_the_parent_resolved(self):
        message = {'name': 'nope', 'request': {'root': '/x', 'pad': 'p' * 300000}, 'max_bytes': 8192, 'deadline_seconds': 5,
                   'input_max_bytes': 400000, 'input_source': 'project'}
        result, _ = self.worker(message)
        self.assertNotIn('limit', result.get('details', {}))
        message['input_max_bytes'] = 100000
        result, size = self.worker(message)
        details = result['details']
        self.assertEqual([details[field] for field in FIELDS], [self.NAME, size, 100000, 'project', self.NAME], details)
        # A value above the hard bound is never honoured.
        message['input_max_bytes'] = 5000000
        result, _ = self.worker({**message, 'request': {'root': '/x', 'pad': 'p' * 1100000}})
        self.assertEqual(result['details']['limit'], self.NAME)

    def test_parent_follows_the_committed_setting_and_the_default(self):
        from test_limits_brief_paths import LargeProject
        from workflow_lib.lifecycle_hooks import _hook_limits, run_lifecycle_hook
        project = LargeProject()
        project.addCleanup = self.addCleanup
        f = project.large_project(1000)
        request = {'root': str(f['root']), 'run_id': 'current', 'observed_sources': {}, 'policy_hash': 'x', 'pad': 'p' * 300000}
        self.assertEqual((_hook_limits(request)['input'], _hook_limits(request)['input_source']), (262144, 'default'))
        result = run_lifecycle_hook('invalidate-context', request, required=True)
        self.assertEqual(result['reason_code'], 'HOOK_INPUT_UNAVAILABLE')
        self.assertEqual(result['status'], 'block')
        self.assertEqual([result['details'][field] for field in ('limit', 'effective', 'source', 'setting')],
                         [self.NAME, 262144, 'default', self.NAME])
        self.assertGreater(result['details']['measured'], 262144)
        commit_settings(f['repo'], {self.NAME: 400000})
        limits = _hook_limits(request)
        self.assertEqual((limits['input'], limits['input_source']), (400000, 'project'))
        worker = Path(f['root']).parent / 'ok.py'
        output = json.dumps({'status': 'block', 'reason_code': 'WORKER_REFUSED', 'details': {}})
        worker.write_text('import sys\nsys.stdin.readline()\nprint(' + repr(output) + ')\n')
        with patch('workflow_lib.lifecycle_hooks.WORKER_PATH', worker):
            result = run_lifecycle_hook('invalidate-context', request, required=True)
        self.assertEqual(result['reason_code'], 'WORKER_REFUSED')

    def test_malformed_settings_leave_the_default_input_cap(self):
        from test_limits_brief_paths import LargeProject, malformed_settings
        from workflow_lib.lifecycle_hooks import _hook_limits
        project = LargeProject()
        project.addCleanup = self.addCleanup
        f = project.large_project(1000)
        malformed_settings(f['repo'])
        self.assertEqual(_hook_limits({'root': str(f['root']), 'run_id': 'current'})['input'], 262144)


class ReverificationTimeoutTests(SiteCase):
    NAME = 'build.verify_timeout_seconds'

    def fake_adapter(self, session, data=None):
        subject = {'source_identity': 's', 'active_attempt': {'item_id': 'W1', 'token': 'tok'}}
        state = {'data': {**(data or {}), 'runs': {'r': subject}}}
        return SimpleNamespace(session=session, location=Path('.'), run_id='r', read=lambda: (state, subject), live=lambda s: None), subject

    def execute(self, session, request, data=None, recorded=None, suite_seconds=400):
        from workflow_lib import review_driver
        adapter, _ = self.fake_adapter(session, data)
        action = {'kind': 'verify', 'phase': 'RED', 'scope': {'item_id': 'W1', 'finding_ids': []}}
        seen = {}

        def slow_suite(*args, **kwargs):
            """A suite that takes 400 s: it times out unless it was given at least 400 s."""
            timeout = args[7] if len(args) > 7 else kwargs.get('timeout')
            seen['timeout'] = timeout
            if timeout is None or timeout < suite_seconds:
                raise TimeoutError('the suite needs 400 seconds')
            return {'passed': True, 'id': 'proof'}

        def session_capture(path, phase, operation, timeout=None, **kwargs):
            seen['timeout'] = timeout
            return {'passed': True, 'id': 'proof'}

        with patch('workflow_lib.evidence.capture_evidence', slow_suite), patch('workflow_lib.session_evidence.capture', session_capture), \
                patch('workflow_lib.tool_execution.recorded_timeout', return_value=recorded):
            review_driver._execute(adapter, request, action, 'op')
        return seen['timeout']

    def test_run_reverification_defaults_to_the_effective_verify_timeout_not_300(self):
        request = {'verification': {'argv': ['x'], 'input_paths': ['p'], 'target_ids': ['t']}}
        self.assertEqual(self.execute(False, request), 900)

    def test_run_reverification_follows_the_committed_setting(self):
        repo = self.repo({self.NAME: 1500})
        data = {'spec_pair': {'repo_id': 'r'}, 'repositories': {'r': {'location': str(repo)}}}
        request = {'verification': {'argv': ['x'], 'input_paths': ['p'], 'target_ids': ['t']}}
        self.assertEqual(self.execute(False, request, data=data), 1500)
        explicit = {'verification': {**request['verification'], 'timeout_seconds': 1400}}
        self.assertEqual(self.execute(False, explicit, data=data), 1400)
        over = {'verification': {**request['verification'], 'timeout_seconds': 1600}}
        with self.assertRaises(WorkflowError) as caught:
            self.execute(False, over, data=data)
        self.assertLimit(caught.exception, 'LIMIT_ABOVE_EFFECTIVE', self.NAME, 1600, 1500, 'project')

    def test_run_reverification_retry_reuses_the_recorded_timeout(self):
        request = {'verification': {'argv': ['x'], 'input_paths': ['p'], 'target_ids': ['t']}}
        # An operation first recorded with the old 300 s default, and one recorded under an earlier setting of 1500.
        self.assertEqual(self.execute(False, request, recorded=300, suite_seconds=0), 300)
        self.assertEqual(self.execute(False, request, recorded=1500, suite_seconds=0), 1500)
        # An explicit timeout is the request; the record is not consulted.
        explicit = {'verification': {**request['verification'], 'timeout_seconds': 500}}
        self.assertEqual(self.execute(False, explicit, recorded=300, suite_seconds=0), 500)

    def test_session_retry_reuses_the_recorded_timeout_whatever_the_setting(self):
        from workflow_lib.session_evidence import retry_timeout
        repo = self.repo({self.NAME: 1500})
        subject = {'repositories': {'repo-1': {'location': str(repo)}}}
        self.assertEqual(retry_timeout(None, None, subject), 1500)
        self.assertEqual(retry_timeout(None, {'timeout': 450}, subject), 450)
        self.assertEqual(retry_timeout(450, {'timeout': 450}, subject), 450)
        # An execution recorded before the field existed ran with the old default.
        self.assertEqual(retry_timeout(None, {'status': 'completed'}, subject), 300)
        # ... and one that recorded an explicit value above today's limit is compared as given, not validated.
        self.assertEqual(retry_timeout(1200, {'status': 'completed'}, subject), 1200)
        # A different explicit value is a new request and is validated.
        with self.assertRaises(WorkflowError) as caught:
            retry_timeout(1600, {'timeout': 450}, subject)
        self.assertEqual(caught.exception.code, 'LIMIT_ABOVE_EFFECTIVE')

    def test_non_integer_timeouts_cannot_bypass_the_effective_limit(self):
        from workflow_lib.limits import reverification_timeout
        self.assertEqual(reverification_timeout(500.5), 500.5)
        with self.assertRaises(WorkflowError) as caught:
            reverification_timeout(1200.0)
        self.assertLimit(caught.exception, 'LIMIT_ABOVE_EFFECTIVE', self.NAME, 1200.0, 900, 'default')
        with self.assertRaises(WorkflowError) as caught:
            reverification_timeout(4000.0)
        self.assertEqual(caught.exception.code, 'LIMIT_ABOVE_HARD_BOUND')
        for value in (0.5, -1, 0, True, 'x'):
            self.assertEqual(reverification_timeout(value), value)

    def test_run_reverification_explicit_timeout_is_validated_like_build_verify(self):
        base = {'argv': ['x'], 'input_paths': ['p'], 'target_ids': ['t']}
        self.assertEqual(self.execute(False, {'verification': {**base, 'timeout_seconds': 500}}), 500)
        with self.assertRaises(WorkflowError) as caught:
            self.execute(False, {'verification': {**base, 'timeout_seconds': 1000}})
        self.assertLimit(caught.exception, 'LIMIT_ABOVE_EFFECTIVE', self.NAME, 1000, 900, 'default')
        with self.assertRaises(WorkflowError) as caught:
            self.execute(False, {'verification': {**base, 'timeout_seconds': 3601}})
        self.assertEqual(caught.exception.code, 'LIMIT_ABOVE_HARD_BOUND')

    def test_session_reverification_passes_no_hidden_300(self):
        self.assertIsNone(self.execute(True, {}))
        self.assertEqual(self.execute(True, {'verification_timeout': 450}), 450)

    def test_session_capture_resolves_the_effective_timeout(self):
        from workflow_lib.session_evidence import verification_timeout
        repo = self.repo({self.NAME: 1500})
        subject = {'repositories': {'repo-1': {'location': str(repo)}}}
        self.assertEqual(verification_timeout(None, subject), 1500)
        self.assertEqual(verification_timeout(1500, subject), 1500)
        self.assertEqual(verification_timeout(10, subject), 10)
        self.assertEqual(verification_timeout(None, {}), 900)
        with self.assertRaises(WorkflowError) as caught:
            verification_timeout(1501, subject)
        self.assertLimit(caught.exception, 'LIMIT_ABOVE_EFFECTIVE', self.NAME, 1501, 1500, 'project')
        subject['limit_overrides'] = {self.NAME: 2000}
        self.assertEqual(verification_timeout(None, subject), 2000)
        self.assertEqual(verification_timeout(0, subject), 0)

    def test_the_session_command_passes_no_default_to_capture(self):
        import inspect
        from commands import enforcement
        self.assertNotIn('300', inspect.getsource(enforcement.dispatch))


class TransportCapTests(SiteCase):
    NAME = 'context.artifact_max_bytes'

    def project(self):
        from large_context_fixtures import make_context_project
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        return make_context_project(Path(temp.name) / 'project')

    def prepared(self, f, override=None):
        from workflow_lib.context_preparation import prepare_context
        from workflow_lib.store import read_state, transact
        if override is not None:
            state = read_state(f['root'])
            runs = copy.deepcopy(state['data']['runs'])
            runs['current']['limit_overrides'] = {self.NAME: override}
            transact(f['root'], state['version'], 'artifact-override', {'kind': 'fixture', 'payload': {'runs': runs}})
        run = read_state(f['root'])['data']['runs']['current']
        return prepare_context(f['root'], run, {'run_id': 'current'}, ['W1'], stage='implementation')

    def with_override(self, prepared, value):
        """The prepared input as the parent holds it when the run carries an override of the artifact limit."""
        prepared._state['data']['runs']['current']['limit_overrides'] = {self.NAME: value}
        return prepared

    def test_preparation_cap_follows_the_effective_artifact_limit(self):
        from workflow_lib import context_transport
        f = self.project()
        prepared = self.prepared(f)
        reference = context_transport.store_preparation(f['root'], prepared)
        self.assertEqual(context_transport.load_preparation(f['root'], reference, prepared.binding_hash)['scope']['run_id'], 'current')
        context_transport.remove_preparation(f['root'], reference)
        with patch.object(context_transport, 'MAX_PREPARATION_BYTES', 512):
            with self.assertRaises(WorkflowError):
                context_transport.store_preparation(f['root'], prepared)
            # A raised limit is not met by the default wall.
            self.with_override(prepared, 40000000)
            reference = context_transport.store_preparation(f['root'], prepared)
        self.assertEqual(context_transport.load_preparation(f['root'], reference, prepared.binding_hash)['scope']['run_id'], 'current')
        context_transport.remove_preparation(f['root'], reference)
        self.with_override(prepared, 2000)
        with self.assertRaises(WorkflowError) as caught:
            context_transport.store_preparation(f['root'], prepared)
        self.assertLimit(caught.exception, 'CONTEXT_PREPARATION_OVERFLOW', self.NAME, caught.exception.details['measured'], 2000, 'run-override')
        self.assertGreater(caught.exception.details['measured'], 2000)
        self.assertIn(self.NAME, caught.exception.message)
        prepared.release()

    def test_parent_input_cap_follows_the_effective_artifact_limit(self):
        f = self.project()
        ordinary = self.prepared(f)
        ordinary.release()
        with self.assertRaises(WorkflowError) as caught:
            self.prepared(f, override=2000)
        error = caught.exception
        self.assertLimit(error, 'CONTEXT_PARENT_INPUT_OVERFLOW', self.NAME, error.details['measured'], 2000, 'run-override')
        self.assertGreater(error.details['measured'], 2000)
        self.assertIn(self.NAME, error.message)

    def test_read_backs_are_bounded_only_by_the_hard_bound(self):
        import dataclasses
        from workflow_lib import context_parent_inputs, context_transport
        f = self.project()
        prepared = self.prepared(f)
        reference = context_transport.store_preparation(f['root'], prepared)
        size = (f['root'] / 'context-preparations' / (reference['id'] + '.json')).stat().st_size
        records = [p for p in (f['root'] / 'context-verification-inputs').rglob('*.json')]
        self.assertTrue(records)
        record_size = max(p.stat().st_size for p in records)
        # The default cap is below both files; the hard bound is above them: they still read back.
        shrunk = dataclasses.replace(LIMITS[self.NAME], default=min(size, record_size) // 2, hard_max=10 * (size + record_size))
        with patch.dict(LIMITS, {self.NAME: shrunk}):
            self.assertEqual(context_transport.load_preparation(f['root'], reference, prepared.binding_hash)['scope']['run_id'], 'current')
            self.assertTrue(context_parent_inputs.read_record(records[0]))
        tight = dataclasses.replace(LIMITS[self.NAME], default=10, hard_max=min(size, record_size) // 2)
        with patch.dict(LIMITS, {self.NAME: tight}):
            with self.assertRaises(WorkflowError):
                context_transport.load_preparation(f['root'], reference, prepared.binding_hash)
            with self.assertRaises(WorkflowError):
                context_parent_inputs.read_record(records[0])
        prepared.release()

    def test_store_wide_parent_input_total_does_not_follow_one_runs_override(self):
        import dataclasses
        from workflow_lib.context_preparation import prepare_context
        from workflow_lib.store import read_state, transact
        f = self.project()
        state = read_state(f['root'])
        runs = copy.deepcopy(state['data']['runs'])
        runs['other'] = {**copy.deepcopy(runs['current']), 'id': 'other'}
        transact(f['root'], state['version'], 'second-run', {'kind': 'fixture', 'payload': {'runs': runs}})
        # One run raises its own limit and retains its input.
        first = self.prepared(f, override=40000000)
        record = max(p.stat().st_size for p in (f['root'] / 'context-verification-inputs').rglob('*.json'))
        # A default-cap run fits one record but not two; the store holds two records in total, under the hard bound.
        tight = dataclasses.replace(LIMITS[self.NAME], default=record + record // 2, hard_max=100 * record)
        with patch.dict(LIMITS, {self.NAME: tight}):
            current = read_state(f['root'])['data']
            second = prepare_context(f['root'], current['runs']['other'], {'run_id': 'other'}, ['W1'], stage='implementation')
        self.assertEqual(len(list((f['root'] / 'context-verification-inputs').rglob('*.json'))), 2)
        second.release()
        first.release()

    def test_hard_bound_total_refusal_says_to_release_inputs_not_to_raise_the_setting(self):
        from workflow_lib import context_parent_inputs
        with self.assertRaises(WorkflowError) as caught:
            context_parent_inputs.over_cap('The retained verification inputs together', 999, {'value': 100, 'source': 'hard-bound', 'setting': self.NAME})
        message = caught.exception.message
        self.assertIn('hard bound', message)
        self.assertIn('Release', message)
        self.assertNotIn('Raise', message)
        with self.assertRaises(WorkflowError) as caught:
            context_parent_inputs.over_cap('One input', 999, {'value': 100, 'source': 'default', 'setting': self.NAME})
        self.assertIn('Raise ' + self.NAME, caught.exception.message)


class SessionCaptureRetryTests(SiteCase):
    NAME = 'build.verify_timeout_seconds'

    def session(self):
        from workflow_lib.protected_changes import snapshot_protected
        from workflow_lib.document_units import digest
        from workflow_lib.review_sessions import initialize_session, transact_session
        repo = self.repo()
        script = ("import json\nfrom pathlib import Path\nok=Path('value').read_text()=='30'\n"
                  "print(json.dumps({'schema':'devflow-test-report-v2','tests':[{'id':'retention','outcome':'passed' if ok else 'failed','failure_phase':None if ok else 'test-assertion'}]}))\n"
                  "raise SystemExit(0 if ok else 1)\n")
        (repo / 'test.py').write_text(script)
        (repo / 'value').write_text('60')
        git(repo, 'add', '.')
        git(repo, 'commit', '-q', '-m', 'fixture')
        path = repo.parent / 'session.db'
        subject = initialize_session(path, {'id': 's', 'repositories': [str(repo)], 'source_identity': 'declared',
            'review_contract': {'verification': {'repo_id': 'repo-1', 'input_paths': ['test.py'], 'target_ids': ['retention'],
                'argv': [sys.executable, 'test.py'], 'report_format': 'json', 'authority_refs': ['fixture-user-rule:30-days']}}})['subject']
        inventory = {'paths': ['test.py'], 'governing_digest': subject['governing_digest']}
        transact_session(path, 0, 'inventory', {'action': 'protect-inventory', 'record': {'repo_id': 'repo-1', 'inventory': inventory,
            'baseline': snapshot_protected(repo, inventory), 'authorization': {'approved': True, 'actor_id': 'fixture-user',
                'reason': 'explicit fixture scope', 'inventory_hash': digest(inventory), 'governing_digest': subject['governing_digest']}}})
        return repo, path

    def executions(self, path):
        from workflow_lib.review_sessions import read_session
        return read_session(path)['subject']['executions']

    def test_same_id_retry_replays_with_the_recorded_timeout_after_the_setting_changes(self):
        from workflow_lib.session_evidence import capture
        repo, path = self.session()
        first = capture(path, 'RED', 'r')
        self.assertTrue(first['passed'])
        self.assertEqual(self.executions(path)['r']['timeout'], 900)
        commit_settings(repo, {self.NAME: 1500})
        retry = capture(path, 'RED', 'r')
        self.assertTrue(retry['replayed'])
        self.assertEqual(list(self.executions(path)), ['r'])
        self.assertEqual(self.executions(path)['r']['timeout'], 900)

    def test_legacy_execution_retries_with_an_explicit_value_above_the_limit_and_conflicts_with_advice(self):
        from workflow_lib import review_sessions
        from workflow_lib.session_evidence import capture
        repo, path = self.session()
        commit_settings(repo, {self.NAME: 1500})
        self.assertTrue(capture(path, 'RED', 'r', 1200)['passed'])
        commit_settings(repo, {self.NAME: 900})
        real = review_sessions.read_session

        def legacy(*args, **kwargs):
            state = real(*args, **kwargs)
            for row in state['subject'].get('executions', {}).values():
                row.pop('timeout', None)
            return state
        with patch('workflow_lib.review_sessions.read_session', legacy):
            self.assertTrue(capture(path, 'RED', 'r', 1200)['replayed'])
            with self.assertRaises(WorkflowError) as caught:
                capture(path, 'RED', 'r')
        self.assertIn('Operation belongs to another execution request', caught.exception.message)
        self.assertIn('resupply the original timeout_seconds', caught.exception.message)
        # A current execution that recorded its timeout does not get the legacy advice.
        with self.assertRaises(WorkflowError) as caught:
            capture(path, 'RED', 'r', 700)
        self.assertNotIn('resupply', caught.exception.message)


class StorageGcReadTests(SiteCase):
    def test_gc_reads_retained_context_up_to_the_hard_bound(self):
        import dataclasses
        from workflow_lib import sqlite_store, storage_gc
        name = 'context.artifact_max_bytes'
        with tempfile.TemporaryDirectory() as temp:
            root = (Path(temp) / 'control').resolve()
            sqlite_store.initialize_store(root)
            directory = root / 'context-preparations'
            directory.mkdir()
            (directory / 'big.json').write_text(json.dumps({'pad': 'x' * 3000}), encoding='utf-8')
            above_default = dataclasses.replace(LIMITS[name], default=1000, hard_max=6000)
            with patch.dict(LIMITS, {name: above_default}):
                storage_gc.gc_plan(root)
            above_hard = dataclasses.replace(LIMITS[name], default=1000, hard_max=2000)
            with patch.dict(LIMITS, {name: above_hard}), self.assertRaises(WorkflowError) as caught:
                storage_gc.gc_plan(root)
            self.assertEqual(caught.exception.code, 'GC_GRAPH_INVALID')


class CarriedReviewTests(SiteCase):
    def pad(self, report, size=300000):
        report['reviewed_files'] = ['f' * size]
        return report

    def test_a_padded_report_validates_with_the_run_override_and_refuses_without_it(self):
        from test_adversarial_reviews import AdversarialReviewTests
        from workflow_lib import adversarial_reviews as api
        case = AdversarialReviewTests()
        subject, package, reports = case.fixture('pr')
        report = next(row for row in reports if row['perspective'] == 'code')
        self.pad(report)
        subject['reviews'] = {'pr': reports}
        receipt = subject['model_receipts'][report['model_invocation_id']]
        with self.assertRaises(WorkflowError) as caught:
            api.semantic_report_hash(report, run=subject)
        self.assertEqual(caught.exception.code, 'REVIEW_RECORD_LIMIT')
        subject['limit_overrides'] = {'review.record_max_bytes': 524288}
        receipt['review_report_hash'] = api.semantic_report_hash(report, run=subject)
        self.assertEqual(api.validate_adversarial_review(subject, package, report)['status'], 'allow')
        del subject['limit_overrides']
        with self.assertRaises(WorkflowError) as caught:
            api.validate_adversarial_review(subject, package, report)
        self.assertEqual(caught.exception.code, 'REVIEW_RECORD_LIMIT')

    def test_findings_group_through_the_finding_index_with_the_override(self):
        from test_adversarial_reviews import AdversarialReviewTests
        from test_finding_index import FindingIndexTests
        from workflow_lib import adversarial_reviews as api, finding_index
        from workflow_lib.finding_closure import finding_hash
        subject, _, reports = AdversarialReviewTests().fixture('branch')
        fixture = FindingIndexTests().subject()
        findings = [dict(row, item_id='W1') for row in fixture['unresolved_findings']]
        subject['unresolved_findings'] = findings
        equivalence = copy.deepcopy(fixture['reviews']['branch'][0]['finding_equivalences'][0])
        equivalence.update(source_identity=subject['source_identity'], finding_hashes={row['id']: finding_hash(row) for row in findings})
        report = next(row for row in reports if row['perspective'] == 'code')
        report.update(finding_equivalences=[equivalence], verdict='request-changes', reviewed_files=['f' * 300000])
        subject['reviews'] = {'branch': reports}
        request = {'review_id': report['review_id'], 'equivalence_id': 'same-default', 'member_ids': ['f1', 'f2']}
        subject['limit_overrides'] = {'review.record_max_bytes': 524288}
        subject['model_receipts'][report['model_invocation_id']]['review_report_hash'] = api.semantic_report_hash(report, run=subject)
        grouped = finding_index.consolidate_findings(finding_index.index_findings(copy.deepcopy(subject), []), request)
        aliases = grouped['finding_index']['aliases']
        self.assertEqual(aliases['f1']['canonical_id'], aliases['f2']['canonical_id'])
        del subject['limit_overrides']
        with self.assertRaises(WorkflowError) as caught:
            finding_index.consolidate_findings(finding_index.index_findings(copy.deepcopy(subject), []), request)
        self.assertEqual(caught.exception.code, 'REVIEW_RECORD_LIMIT')


class StatusAppliesTests(SiteCase):
    def test_record_cap_status_reports_the_value_effective_at_replay(self):
        from workflow_lib.limits import effective_limits
        settings = {'limits': {'review.record_max_bytes': 400000}}
        entry = effective_limits(settings, {})['review.record_max_bytes']
        self.assertEqual((entry['value'], entry['source']), (262144, 'default'))
        self.assertEqual((entry['project_value'], entry['project_value_applies']), (400000, 'execute_challenge and session dispatch'))
        overridden = effective_limits(settings, {'limit_overrides': {'review.record_max_bytes': 300000}})['review.record_max_bytes']
        self.assertEqual((overridden['value'], overridden['source']), (300000, 'run-override'))
        self.assertEqual(overridden['project_value'], 400000)
        plain = effective_limits({}, {})['review.record_max_bytes']
        self.assertNotIn('project_value', plain)

    def test_every_applies_string_the_code_emits_is_documented(self):
        from workflow_lib.limits import effective_limits
        documented = (ROOT / 'docs/reference/limits.md').read_text(encoding='utf-8')
        for name, entry in effective_limits({}, {}).items():
            with self.subTest(name=name):
                self.assertTrue(f"`{entry['applies']}`" in documented, f"{name}: the applies text {entry['applies']!r} is not documented")


if __name__ == '__main__':
    unittest.main()
