"""PERF-1: gitignore lookups are batched, memoized and equal to per-path git checks."""
import os
from pathlib import Path
import subprocess
import sys
import json
import tempfile
import time
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/workflow/scripts'))
from workflow_lib import git_ignore, document_units, governing_docs, repo_specs
from workflow_lib.store import WorkflowError


def git(repo, *args):
    subprocess.run(['git', '-C', str(repo), *args], check=True, capture_output=True)


def per_path_ignored(repo, relative):
    return subprocess.run(['git', '-C', str(repo), 'check-ignore', '--no-index', '--', relative],
                          capture_output=True).returncode == 0


class IgnoreBatchTests(unittest.TestCase):
    def setUp(self):
        git_ignore._MEMO.clear()
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.repo = Path(self.tmp.name).resolve() / 'repo'
        self.repo.mkdir()
        git(self.repo, 'init', '-q')

    def write(self, relative, text='x\n'):
        path = self.repo / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, newline='\n')

    def counting(self):
        return mock.patch('workflow_lib.git_ignore.subprocess.run', wraps=subprocess.run)

    def check_ignore_calls(self, run):
        return [c for c in run.call_args_list if 'check-ignore' in c.args[0]]

    def test_one_check_ignore_call_per_root(self):
        names = [f'docs/f{i}.md' for i in range(30)]
        with self.counting() as run:
            git_ignore.ignored_paths(self.repo, names)
        self.assertEqual(run.call_count, 1)
        self.assertIn('--stdin', run.call_args.args[0])
        self.assertIn('-z', run.call_args.args[0])

    def test_results_match_per_path_checks(self):
        self.write('.gitignore', '*.log\nbuild/\n!keep.log\nsecret/**\n!secret/open.md\n')
        self.write('docs/.gitignore', '*.tmp\n!pin.tmp\n/anchored.md\n')
        self.write('docs/deep/.gitignore', '!debug.log\nonly-here.md\n')
        names = ['a.log', 'keep.log', 'build/x.md', 'docs/n.tmp', 'docs/pin.tmp', 'docs/anchored.md',
                 'docs/deep/anchored.md', 'docs/deep/debug.log', 'docs/debug.log', 'docs/deep/only-here.md',
                 'docs/only-here.md', 'secret/a.md', 'secret/open.md', 'plain.md', 'docs/deep/plain.md']
        for name in names:
            self.write(name)
        expected = {name for name in names if per_path_ignored(self.repo, name)}
        self.assertTrue({'a.log', 'build/x.md', 'docs/n.tmp', 'docs/anchored.md', 'docs/deep/only-here.md'} <= expected)
        self.assertFalse({'keep.log', 'docs/pin.tmp', 'plain.md'} & expected)
        self.assertEqual(git_ignore.ignored_paths(self.repo, names), expected)

    def test_memo_reused_within_process(self):
        names = ['a.md', 'b.md']
        with self.counting() as run:
            first = git_ignore.ignored_paths(self.repo, names)
            second = git_ignore.ignored_paths(self.repo, names)
        self.assertEqual((run.call_count, first, second), (1, set(), set()))

    def test_gitignore_change_invalidates_memo(self):
        self.write('docs/a.md')
        self.assertEqual(git_ignore.ignored_paths(self.repo, ['docs/a.md']), set())
        for relative in ('.gitignore', 'docs/.gitignore', '.git/info/exclude'):
            with self.subTest(relative=relative):
                path = self.repo / relative
                path.write_text('a.md\n', newline='\n')
                os.utime(path, ns=(time.time_ns() + 10**9, time.time_ns() + 10**9))
                self.assertEqual(git_ignore.ignored_paths(self.repo, ['docs/a.md']), {'docs/a.md'})
                path.write_text('', newline='\n')
                os.utime(path, ns=(time.time_ns() + 3 * 10**9, time.time_ns() + 3 * 10**9))
                self.assertEqual(git_ignore.ignored_paths(self.repo, ['docs/a.md']), set())

    def test_non_git_root_clear_error(self):
        plain = Path(self.tmp.name) / 'plain'
        plain.mkdir()
        with self.assertRaises(WorkflowError) as ctx:
            git_ignore.ignored_paths(plain, ['a.md'])
        self.assertEqual(ctx.exception.code, 'INGEST_IGNORE_CHECK_FAILED')

    def test_minimal_environment(self):
        with mock.patch.dict(os.environ, {'DEVFLOW_SECRET_PROBE': 'x'}), self.counting() as run:
            git_ignore.ignored_paths(self.repo, ['a.md'])
        self.assertNotIn('DEVFLOW_SECRET_PROBE', run.call_args.kwargs['env'])

    def test_document_path_uses_one_batched_call(self):
        self.write('.gitignore', 'hidden.md\n')
        self.write('ok.md'); self.write('hidden.md')
        with self.counting() as run:
            document_units.document_path({'root': str(self.repo), 'path': 'ok.md'})
        self.assertEqual(run.call_count, 1)
        with self.assertRaises(WorkflowError) as ctx:
            document_units.document_path({'root': str(self.repo), 'path': 'hidden.md'})
        self.assertEqual(ctx.exception.code, 'CONTEXT_SOURCE_INVALID')

    def test_governing_docs_path_uses_batched_helper(self):
        self.write('.gitignore', 'hidden.md\n')
        self.write('ok.md'); self.write('hidden.md')
        with self.counting() as run:
            governing_docs._path(self.repo, 'ok.md')
        self.assertEqual(run.call_count, 1)
        with self.assertRaises(WorkflowError) as ctx:
            governing_docs._path(self.repo, 'hidden.md')
        self.assertEqual(ctx.exception.code, 'INVALID_GOVERNING_DOCS')

    def test_repo_specs_checks_pair_in_one_call(self):
        (self.repo / 'docs/specs').mkdir(parents=True)
        with self.counting() as run:
            repo_specs._paths(self.repo, 'docs/specs/a.json')
        self.assertEqual(run.call_count, 1)
        self.write('.gitignore', 'docs/specs/*.md\n')
        git_ignore._MEMO.clear()
        with self.assertRaises(WorkflowError) as ctx:
            repo_specs._paths(self.repo, 'docs/specs/a.json')
        self.assertEqual(ctx.exception.code, 'SPEC_PATH_IGNORED')
        plain = Path(self.tmp.name) / 'plain'
        plain.mkdir()
        with self.assertRaises(WorkflowError) as ctx:
            repo_specs._paths(plain, 'a.json')
        self.assertEqual(ctx.exception.code, 'SPEC_REPO_INVALID')

    def test_n_sources_through_document_unit_selection_cost_one_call(self):
        sources = {}
        for i in range(5):
            self.write(f'docs/s{i}.md', f'# S{i}\n')
            sources[f's{i}'] = {'root': str(self.repo), 'path': f'docs/s{i}.md'}
        selections = [{'source_id': sid, 'selector': {'kind': 'whole'}} for sid in sources]
        with self.counting() as run:
            result = document_units.select_document_units(sources, selections, {})
        self.assertEqual(len(result['units']), 5)
        self.assertEqual(len(self.check_ignore_calls(run)), 1)

    def test_governing_manifest_entries_cost_one_call(self):
        git(self.repo, 'config', 'user.email', 't@example.com'); git(self.repo, 'config', 'user.name', 't')
        entries = []
        for i in range(4):
            self.write(f'docs/r{i}.md', f'## R{i}: Rule\nbody\n')
            entries.append({'category': 'coding-standards', 'path': f'docs/r{i}.md', 'rule_ids': [f'R{i}']})
        git(self.repo, 'add', '.'); git(self.repo, 'commit', '-qm', 'x')
        git_ignore._MEMO.clear()
        with self.counting() as run:
            rules = governing_docs._rules(self.repo, {'documents': entries}, 'org')
        self.assertEqual(len(rules), 4)
        self.assertEqual(len(self.check_ignore_calls(run)), 1)

    def test_several_specs_in_one_pass_cost_one_call(self):
        names = [f'docs/specs/s{i}.json' for i in range(3)]
        with self.counting() as run:
            repo_specs.prefetch_spec_pairs(self.repo, names)
            for name in names:
                repo_specs._paths(self.repo, name)
        self.assertEqual(len(self.check_ignore_calls(run)), 1)

    def test_superset_fetches_only_new_paths(self):
        with self.counting() as run:
            git_ignore.ignored_paths(self.repo, ['a.md', 'b.md'])
            git_ignore.ignored_paths(self.repo, ['a.md', 'b.md', 'c.md', 'd.md'])
        first, second = self.check_ignore_calls(run)
        self.assertEqual(first.kwargs['input'], b'a.md\0b.md\0')
        self.assertEqual(second.kwargs['input'], b'c.md\0d.md\0')

    def test_escaping_entry_in_non_git_repo_is_escape_error(self):
        plain = Path(self.tmp.name) / 'plain'
        plain.mkdir()
        with self.assertRaises(WorkflowError) as ctx:
            repo_specs._paths(plain, '.git/a.json')
        self.assertEqual(ctx.exception.code, 'SPEC_PATH_ESCAPE')


if __name__ == '__main__':
    unittest.main()
