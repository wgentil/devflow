"""Task 27d round 1, ruling AW1: a package `__init__.py` is bound by a dotted module or target named in argv.

Importing `tests.test_slug` (or the target `tests.test_slug.SlugifyTests.test_x`) runs tests/__init__.py, so that
declared path is executed by the argv. Only `__init__.py` files on the ancestor package chain of a dotted argv token
bind this way; every other unbound path is still refused. The rule is the same at preflight, extend-tests and RED."""
import subprocess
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
from test_task27d_argv_binding import RUNNER, walkthrough4_run  # noqa: E402

SLUG = RUNNER + ['tests/test_slug.py', 'tests.test_slug.SlugifyTests.test_x']


def unbound(argv, paths):
    try:
        bind_argv_inputs(argv, paths, {name: b'' for name in paths})
    except WorkflowError as exc:
        return exc.details['unbound_test_paths']
    return []


class AncestorInitBinding(unittest.TestCase):
    def test_a_dotted_module_or_target_binds_its_ancestor_package_inits(self):
        for token in ('tests.test_slug', 'tests.test_slug.SlugifyTests.test_x', '--target=tests.test_slug'):
            with self.subTest(token=token):
                self.assertEqual(unbound(RUNNER + [token], ['tests/__init__.py']), [])
        self.assertEqual(unbound(RUNNER + ['a.b.c'], ['a/__init__.py', 'a/b/__init__.py']), [])

    def test_an_init_of_an_unrelated_package_is_still_refused(self):
        self.assertEqual(unbound(SLUG, ['tests/test_slug.py', 'other/__init__.py']), ['other/__init__.py'])
        self.assertEqual(unbound(RUNNER + ['a.b'], ['a/b/c/__init__.py']), ['a/b/c/__init__.py'])  # not an ancestor
        self.assertEqual(unbound(RUNNER + ['tests/test_slug.py'], ['tests/__init__.py']), ['tests/__init__.py'])

    def test_a_file_that_is_not_an_init_is_still_refused(self):
        self.assertEqual(unbound(SLUG, ['tests/test_slug.py', 'tests/conftest.py']), ['tests/conftest.py'])
        self.assertEqual(unbound(RUNNER + ['tests.test_slug'], ['tests/test_slug.py']), ['tests/test_slug.py'])


class TheWalkthrough4ShapeAtEverySite(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='devflow 27d aw1 ')
        self.addCleanup(temp.cleanup)
        self.repo = Path(temp.name) / 'app'
        (self.repo / 'tests').mkdir(parents=True)
        (self.repo / 'tests' / 'test_slug.py').write_text('x = 1\n')
        (self.repo / 'tests' / '__init__.py').write_text('import sys\nsys.path.insert(0, "src")\n')

    def test_preflight(self):
        from workflow_lib import run_preflight
        extension = {'input_bindings': {'tests/__init__.py': {'sha256': '0' * 64}}, 'target_ids': []}
        with mock.patch.object(run_preflight, '_extension', return_value=extension), \
                mock.patch.object(run_preflight, 'dry_runner_report', return_value='v2'):
            problems = run_preflight.item_problems({}, walkthrough4_run(self.repo, SLUG), {'root': '/c', 'run_id': 'r1'})
        self.assertNotIn('VERIFY_ARGV_UNBOUND', [p['code'] for p in problems], problems)

    def test_extend_tests(self):
        from workflow_lib.test_extensions import declared_argv_binding
        item = walkthrough4_run(self.repo, SLUG)['plan']['work_items'][0]
        self.assertIsNone(declared_argv_binding(self.repo, item, ['tests/__init__.py']))
        with self.assertRaises(WorkflowError) as caught:
            declared_argv_binding(self.repo, item, ['tests/__init__.py', 'other/__init__.py'])
        self.assertEqual(caught.exception.details['unbound_test_paths'], ['other/__init__.py'])

    def test_red(self):
        from test_verify_argv_hardening import VerifyArgvTests
        case = VerifyArgvTests('test_declared_test_path_must_appear_in_argv')
        case.setUp()
        self.addCleanup(case.doCleanups)
        (case.repo / 'tests').mkdir()
        (case.repo / 'tests' / '__init__.py').write_text('')
        (case.repo / 'other').mkdir()
        (case.repo / 'other' / '__init__.py').write_text('')
        case.commit('packages')
        paths = ('test_target.py', 'tests/__init__.py')
        red = case.capture('RED', case.runner('failed', 'test_target.py', 'tests.test_target'), paths)
        self.assertTrue(red['passed'], case.describe(red))
        case.refused('VERIFY_ARGV_UNBOUND', 'RED', case.runner('failed', 'test_target.py', 'tests.test_target'),
                     ('test_target.py', 'other/__init__.py'))


if __name__ == '__main__':
    unittest.main()
