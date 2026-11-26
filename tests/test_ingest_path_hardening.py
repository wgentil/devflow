import sys, tempfile, unittest, subprocess
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'skills/workflow/scripts'))
from workflow_lib.ingestion import ingest_sources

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
        _, paths = self.paths()
        self.assertEqual(paths, ['docs/ok.md'])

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

if __name__ == '__main__': unittest.main()
