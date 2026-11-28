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
}

# Chunk sizes passed to .read(, os.read( or os.write(, and slice bounds: each is a buffer size, not a limit.
ALLOWED = {
    (LIB + 'bounded_io.py', 11): 'CHUNK_BYTES, the streaming digest chunk size passed to handle.read(CHUNK_BYTES)',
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
    tree = ast.parse((ROOT / path).read_text(encoding='utf-8'))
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


if __name__ == '__main__':
    unittest.main()
