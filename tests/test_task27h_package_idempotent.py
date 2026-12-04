"""Task 27h item 6 (M4-F4): `review package` is idempotent for an identical package.

multi-item4's acceptance-package-v3 rebuilt exactly the content of v2 under a new operation id; the reducer refused the
duplicate as INVALID_EVENT and the host-event recovery reran a command that could never succeed. An identical package
now returns the stored package with `existing: true` and records nothing; a package whose content differs is new."""
import json
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/workflow/scripts'))
sys.path.insert(0, str(ROOT / 'tests'))
from test_task27h_acceptance_package import Fixture  # noqa: E402
from workflow_lib.store import read_state, transact  # noqa: E402

ENTRY = ROOT / 'skills/workflow/scripts/run.py'


class Idempotent(Fixture):
    def setUp(self):
        super().setUp()
        self.root = self.repo.parent / 'control'
        transact(self.root, 0, 'fixture', {'kind': 'fixture', 'payload': {
            'repositories': {'repo-1': {'location': str(self.repo)}}, 'runs': {'r1': self.run}}})

    def package(self, operation):
        result = subprocess.run([sys.executable, '-B', str(ENTRY), 'review', 'package', '--root', str(self.root),
                                 '--run-id', 'r1', '--role', 'acceptance', '--repositories-json',
                                 json.dumps(self.repositories()), '--operation-id', operation],
                                capture_output=True, text=True, timeout=120)
        return result.returncode, json.loads(result.stdout)

    def test_an_identical_package_returns_the_stored_one(self):
        code, first = self.package('package-v2')
        self.assertEqual(code, 0, first)
        version = read_state(self.root)['version']
        code, again = self.package('package-v3')
        self.assertEqual(code, 0, again)
        self.assertEqual(again['package']['package_hash'], first['package']['package_hash'])
        self.assertIs(again.get('existing'), True)
        self.assertEqual(read_state(self.root)['version'], version)

    def test_a_different_package_is_new(self):
        code, first = self.package('package-v2')
        self.assertEqual(code, 0, first)
        (self.repo / 'src/app.py').write_text('VALUE = 3\n')
        subprocess.run(['git', 'commit', '-qam', 'more'], cwd=self.repo, check=True)
        self.head = self.rev('HEAD')
        code, second = self.package('package-v3')
        self.assertEqual(code, 0, second)
        self.assertNotEqual(second['package']['package_hash'], first['package']['package_hash'])
        self.assertNotIn('existing', second)


if __name__ == '__main__':
    unittest.main()
