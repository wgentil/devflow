import sys, tempfile, unittest, subprocess
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'skills/workflow/scripts'))
from workflow_lib.ingestion import ingest_sources
from workflow_lib.store import WorkflowError

class IngestPathHardeningTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.repo = Path(self.tmp.name).resolve()
        subprocess.run(['git', 'init', '-q'], cwd=self.repo, check=True)
        (self.repo / 'docs').mkdir(); (self.repo / 'docs/ok.md').write_text('ok\n')
        self.args = ({'location': str(self.repo)},)
    def tearDown(self): self.tmp.cleanup()
    def paths(self, scope=('.',), profile=None):
        out = ingest_sources(self.args[0], list(scope), profile or {}, {})
        return out, [s['path'] for s in out['sources']]

    def test_symlink_to_git_config_rejected(self):
        (self.repo / 'docs/leak.md').symlink_to('../.git/config')
        out, paths = self.paths()
        self.assertEqual(paths, ['docs/ok.md'])
        self.assertIn({'path': 'docs/leak.md', 'reason': 'INGEST_SYMLINK_REFUSED'}, out['omissions'])

    def test_in_tree_symlink_to_regular_file_omitted(self):
        (self.repo / 'docs/alias.md').symlink_to('ok.md')
        (self.repo / 'docs/dirlink').symlink_to('.')
        out, paths = self.paths()
        self.assertEqual(paths, ['docs/ok.md'])
        self.assertEqual({o['path'] for o in out['omissions']}, {'docs/alias.md', 'docs/dirlink'})

    def test_symlinked_parent_rejected(self):
        (self.repo / 'real').mkdir(); (self.repo / 'real/a.md').write_text('a\n')
        (self.repo / 'link').symlink_to('real')
        with self.assertRaises(ValueError): self.paths(['link'])
        with self.assertRaises(ValueError): self.paths(['link/a.md'])

    def test_gitignored_file_skipped(self):
        (self.repo / '.gitignore').write_text('secret.md\n'); (self.repo / 'secret.md').write_text('s\n')
        _, paths = self.paths()
        self.assertNotIn('secret.md', paths); self.assertIn('docs/ok.md', paths)

    def test_oversized_file_omitted_with_record(self):
        (self.repo / 'big.md').write_text('x' * 50)
        out, paths = self.paths(profile={'max_file_bytes': 10})
        self.assertNotIn('big.md', paths)
        self.assertIn({'path': 'big.md', 'reason': 'INGEST_FILE_TOO_LARGE', 'bytes': 50}, out['omissions'])

    def test_gitignored_required_path_is_indexed(self):
        (self.repo / '.gitignore').write_text('secret.md\n'); (self.repo / 'secret.md').write_text('s\n')
        out = ingest_sources(self.args[0], ['docs'], {}, {}, selection_policy={'required_paths': ['secret.md'], 'history': []})
        self.assertIn('secret.md', [s['path'] for s in out['sources']])

    def test_oversized_required_path_still_omitted(self):
        (self.repo / '.gitignore').write_text('secret.md\n'); (self.repo / 'secret.md').write_text('x' * 50)
        out = ingest_sources(self.args[0], ['docs'], {'max_file_bytes': 10}, {}, selection_policy={'required_paths': ['secret.md'], 'history': []})
        self.assertIn({'path': 'secret.md', 'reason': 'INGEST_FILE_TOO_LARGE', 'bytes': 50}, out['omissions'])

    def test_file_at_exact_cap_allowed(self):
        (self.repo / 'edge.md').write_text('x' * 10)
        out, paths = self.paths(profile={'max_file_bytes': 10})
        self.assertIn('edge.md', paths); self.assertNotIn('omissions', out)

    def test_invalid_cap_rejected(self):
        for bad in (0, -1, '5', True, 1.5):
            with self.assertRaises(WorkflowError): self.paths(profile={'max_file_bytes': bad})

    def test_non_git_root_skips_ignore_check(self):
        import shutil; shutil.rmtree(self.repo / '.git')
        _, paths = self.paths()
        self.assertEqual(paths, ['docs/ok.md'])

    def test_git_root_ignore_failure_fails_closed(self):
        from unittest import mock
        with mock.patch('workflow_lib.git_ignore.subprocess.run', return_value=subprocess.CompletedProcess([], 128, b'', b'fatal: boom')):
            with self.assertRaises(WorkflowError) as ctx: self.paths()
        self.assertEqual(ctx.exception.code, 'INGEST_IGNORE_CHECK_FAILED')

    def _as_undetected_links(self):
        """Simulate a Windows junction: a real link that neither is_symlink nor _is_link reports."""
        from unittest import mock
        stack = __import__('contextlib').ExitStack()
        stack.enter_context(mock.patch.object(Path, 'is_symlink', lambda self: False))
        stack.enter_context(mock.patch('workflow_lib.ingestion._is_link', lambda info: False, create=True))
        return stack

    def test_undetected_link_resolving_outside_repository_omitted(self):
        outside = tempfile.TemporaryDirectory(); self.addCleanup(outside.cleanup)
        secret = Path(outside.name).resolve() / 'secret.md'; secret.write_text('secret\n')
        (self.repo / 'docs/escape.md').symlink_to(secret)
        with self._as_undetected_links():
            out, paths = self.paths()
        self.assertEqual(paths, ['docs/ok.md'])
        self.assertIn('docs/escape.md', {o['path'] for o in out.get('omissions', [])})

    def test_undetected_link_resolving_into_git_directory_omitted(self):
        (self.repo / 'docs/leak.md').symlink_to(self.repo / '.git/config')
        with self._as_undetected_links():
            out, paths = self.paths()
        self.assertEqual(paths, ['docs/ok.md'])
        self.assertIn('docs/leak.md', {o['path'] for o in out.get('omissions', [])})

    def test_subdirectory_registration_applies_ancestor_gitignore(self):
        (self.repo / '.gitignore').write_text('docs/secret.md\n'); (self.repo / 'docs/secret.md').write_text('s\n')
        out = ingest_sources({'location': str(self.repo / 'docs')}, ['.'], {}, {})
        self.assertEqual([s['path'] for s in out['sources']], ['ok.md'])

    def test_files_are_read_with_the_bounded_reader(self):
        from unittest import mock
        from workflow_lib import bounded_io
        with mock.patch('workflow_lib.ingestion.read_capped', wraps=bounded_io.read_capped, create=True) as reader:
            _, paths = self.paths()
        self.assertEqual(paths, ['docs/ok.md'])
        self.assertEqual(reader.call_count, 1)

if __name__ == '__main__': unittest.main()
