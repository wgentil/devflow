"""Task 27d round 2, ruling AW2: a `.py` path binds its ancestor package `__init__.py` under an importing runner.

Two runners import a path as its module: `python* [flags] -m unittest <path.py>`, and the shipped
docs/examples/test_runner_v2.py (matched by content hash, never by file name). Under those, a path token counts as its
dotted module for the AW1 ancestor rule. Any other runner keeps the dotted-only rule, so a bare script still refuses."""
import hashlib
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/workflow/scripts'))
sys.path.insert(0, str(ROOT / 'tests'))
from workflow_lib.evidence import bind_argv_inputs  # noqa: E402
from workflow_lib.store import WorkflowError  # noqa: E402
from test_task27d_argv_binding import walkthrough4_run  # noqa: E402

SHIPPED = ROOT / 'docs/examples/test_runner_v2.py'
WALKTHROUGH4 = ['python3', '-B', 'tools/test_runner_v2.py', 'tests/test_slug.py']
PATHS = ['tests/test_slug.py', 'tests/__init__.py']
SLUG_TEST = ('import unittest\n\n\nclass SlugTests(unittest.TestCase):\n'
             '    def test_x(self):\n        self.assertEqual(1, 2)\n')


def project(base, runner_bytes=None):
    repo = Path(base)
    (repo / 'tests').mkdir(parents=True, exist_ok=True)
    (repo / 'tools').mkdir(exist_ok=True)
    (repo / 'tests' / 'test_slug.py').write_text(SLUG_TEST)
    (repo / 'tests' / '__init__.py').write_text('')
    (repo / 'tools' / 'test_runner_v2.py').write_bytes(SHIPPED.read_bytes() if runner_bytes is None else runner_bytes)
    return repo


def unbound(argv, paths, repo=None):
    try:
        bind_argv_inputs(argv, paths, {name: b'' for name in paths}, repo=repo)
    except WorkflowError as exc:
        return exc.details['unbound_test_paths']
    return []


class ImportingRunners(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='devflow 27d aw2 ')
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)

    def test_unittest_module_binds_the_package_init_of_a_path(self):
        repo = project(self.base)
        for argv in (['python3', '-m', 'unittest', 'tests/test_slug.py'],
                     ['python3', '-B', '-m', 'unittest', 'tests/test_slug.py'],
                     [sys.executable, '-B', '-m', 'unittest', '-v', 'tests/test_slug.py']):
            with self.subTest(argv=argv):
                self.assertEqual(unbound(argv, PATHS, repo=repo), [])

    def test_a_bare_script_does_not(self):
        self.assertEqual(unbound(['python3', 'tests/test_slug.py'], PATHS, repo=project(self.base)), ['tests/__init__.py'])
        self.assertEqual(unbound(['python3', '-B', 'tests/test_slug.py'], PATHS, repo=project(self.base)), ['tests/__init__.py'])

    def test_the_shipped_runner_by_content_binds_it(self):
        repo = project(self.base)
        self.assertEqual(unbound(WALKTHROUGH4, PATHS, repo=repo), [])
        renamed = repo / 'tools' / 'run_tests.py'
        shutil.copy(repo / 'tools' / 'test_runner_v2.py', renamed)
        self.assertEqual(unbound(['python3', '-B', 'tools/run_tests.py', 'tests/test_slug.py'], PATHS, repo=repo), [])

    def test_a_modified_runner_is_still_refused(self):
        repo = project(self.base, SHIPPED.read_bytes() + b'\n# local change\n')
        self.assertEqual(unbound(WALKTHROUGH4, PATHS, repo=repo), ['tests/__init__.py'])
        self.assertEqual(unbound(WALKTHROUGH4, PATHS), ['tests/__init__.py'])  # no source to compare: dotted-only

    def test_only_ancestor_inits_bind(self):
        self.assertEqual(unbound(['python3', '-m', 'unittest', 'tests/test_slug.py'], PATHS + ['other/__init__.py', 'tests/conftest.py'],
                                 repo=project(self.base)),
                         ['other/__init__.py', 'tests/conftest.py'])


class TheLiteralWalkthrough4ArgvAtEverySite(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='devflow 27d aw2 sites ')
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)

    def preflight_codes(self, repo):
        from workflow_lib import run_preflight
        extension = {'input_bindings': {'tests/__init__.py': {'sha256': '0' * 64}}, 'target_ids': []}
        with mock.patch.object(run_preflight, '_extension', return_value=extension), \
                mock.patch.object(run_preflight, 'dry_runner_report', return_value='v2'):
            return [p['code'] for p in run_preflight.item_problems({}, walkthrough4_run(repo, WALKTHROUGH4),
                                                                     {'root': '/c', 'run_id': 'r1'})]

    def test_preflight_and_extend_tests(self):
        from workflow_lib.test_extensions import declared_argv_binding
        good = project(self.base / 'good')
        self.assertNotIn('VERIFY_ARGV_UNBOUND', self.preflight_codes(good))
        self.assertIsNone(declared_argv_binding(good, walkthrough4_run(good, WALKTHROUGH4)['plan']['work_items'][0],
                                                ['tests/__init__.py']))
        changed = project(self.base / 'changed', SHIPPED.read_bytes() + b'\n# local change\n')
        self.assertIn('VERIFY_ARGV_UNBOUND', self.preflight_codes(changed))
        with self.assertRaises(WorkflowError):
            declared_argv_binding(changed, walkthrough4_run(changed, WALKTHROUGH4)['plan']['work_items'][0], ['tests/__init__.py'])

    def test_red(self):
        from test_verify_argv_hardening import VerifyArgvTests
        from workflow_lib.evidence import capture_evidence
        case = VerifyArgvTests('test_declared_test_path_must_appear_in_argv')
        case.setUp()
        self.addCleanup(case.doCleanups)
        project(case.repo)
        case.commit('walkthrough4 project')
        argv = [sys.executable, '-B', 'tools/test_runner_v2.py', 'tests/test_slug.py']
        red = capture_evidence(case.root, 'run-1', 'attempt-1', 'RED', argv, list(PATHS),
                               ['tests.test_slug.SlugTests.test_x'], 60)
        self.assertTrue(red['passed'], case.describe(red))
        (case.repo / 'tools' / 'test_runner_v2.py').write_bytes(SHIPPED.read_bytes() + b'\n# local change\n')
        case.commit('modified runner')
        with self.assertRaises(WorkflowError) as caught:
            capture_evidence(case.root, 'run-1', 'attempt-1', 'RED', argv, list(PATHS),
                             ['tests.test_slug.SlugTests.test_x'], 60)
        self.assertEqual(caught.exception.code, 'VERIFY_ARGV_UNBOUND')


if __name__ == '__main__':
    unittest.main()
