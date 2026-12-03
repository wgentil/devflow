"""Task 27d rulings AW1 and AW3: a package `__init__.py` is bound by a module its runner imports.

Importing `tests.test_slug` (or the target `tests.test_slug.SlugifyTests.test_x`) runs tests/__init__.py. AW3 narrows
AW1 to the importing runners of AW2 (`-m unittest`, or the shipped v2 runner by content) and to their positional
module, target or path arguments: an `--opt=value` value, an option's argument or a token given to any other runner
binds nothing. Only `__init__.py` files on the ancestor package chain bind this way; every other unbound path is still
refused. The rule is the same at preflight, extend-tests and RED."""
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

UNITTEST = ['python3', '-B', '-m', 'unittest']
SLUG = UNITTEST + ['tests/test_slug.py', 'tests.test_slug.SlugifyTests.test_x']


def unbound(argv, paths, repo):
    try:
        bind_argv_inputs(argv, paths, {name: b'' for name in paths}, repo=repo)
    except WorkflowError as exc:
        return exc.details['unbound_test_paths']
    return []


class Repo(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='devflow 27d aw3 ')
        self.addCleanup(temp.cleanup)
        self.repo = Path(temp.name) / 'app'
        (self.repo / 'tests').mkdir(parents=True)
        (self.repo / 'tests' / 'test_slug.py').write_text('x = 1\n')
        (self.repo / 'tests' / '__init__.py').write_text('import sys\nsys.path.insert(0, "src")\n')


class AncestorInitBinding(Repo):
    def test_a_dotted_module_or_target_binds_its_ancestor_package_inits(self):
        for token in ('tests.test_slug', 'tests.test_slug.SlugifyTests.test_x'):
            with self.subTest(token=token):
                self.assertEqual(unbound(UNITTEST + [token], ['tests/__init__.py'], self.repo), [])
        self.assertEqual(unbound(UNITTEST + ['a.b.c'], ['a/__init__.py', 'a/b/__init__.py'], self.repo), [])

    def test_an_init_of_an_unrelated_package_is_still_refused(self):
        self.assertEqual(unbound(SLUG, ['tests/test_slug.py', 'other/__init__.py'], self.repo), ['other/__init__.py'])
        self.assertEqual(unbound(UNITTEST + ['a.b'], ['a/b/c/__init__.py'], self.repo), ['a/b/c/__init__.py'])

    def test_a_file_that_is_not_an_init_is_still_refused(self):
        self.assertEqual(unbound(SLUG, ['tests/test_slug.py', 'tests/conftest.py'], self.repo), ['tests/conftest.py'])
        self.assertEqual(unbound(UNITTEST + ['tests.test_slug'], ['tests/test_slug.py'], self.repo), ['tests/test_slug.py'])


class Aw3ReviewerReproductions(Repo):
    def test_a_non_importing_runner_binds_nothing_by_a_dotted_token(self):
        cases = ((['python3', '-m', 'pytest', 'tests/test_slug.py', '--junitxml=report.xml'], 'report/__init__.py'),
                 (['python3', '-m', 'pytest', '-c', 'pytest.ini', 'tests/test_slug.py'], 'pytest/__init__.py'),
                 (['node', 'run.js', 'tests.test_slug'], 'tests/__init__.py'),
                 (['python3', 'tools/run.py', 'tests.test_slug'], 'tests/__init__.py'))
        for argv, init in cases:
            with self.subTest(argv=argv):
                declared = (['tests/test_slug.py'] if 'tests/test_slug.py' in argv else []) + [init]
                self.assertEqual(unbound(argv, declared, self.repo), [init])

    def test_option_values_and_option_arguments_bind_nothing_under_an_importing_runner(self):
        for argv, init in ((UNITTEST + ['--target=tests.test_slug'], 'tests/__init__.py'),
                           (UNITTEST + ['-k', 'pkg.test_x', 'tests/test_slug.py'], 'pkg/__init__.py'),
                           (UNITTEST + ['discover', '-s', 'tests', '-p', 'pkg.py'], 'pkg/__init__.py')):
            with self.subTest(argv=argv):
                declared = (['tests/test_slug.py'] if 'tests/test_slug.py' in argv else []) + [init]
                self.assertEqual(unbound(argv, declared, self.repo), [init])


class TheWalkthrough4ShapeAtEverySite(Repo):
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
        argv = [sys.executable, '-B', '-m', 'unittest', 'test_target.py', 'tests.test_target']
        try:
            case.capture('RED', argv, ('test_target.py', 'tests/__init__.py'))
        except WorkflowError as exc:  # the binding passed; the unittest output is not a supported report
            self.assertNotEqual(exc.code, 'VERIFY_ARGV_UNBOUND', exc.details)
        case.refused('VERIFY_ARGV_UNBOUND', 'RED', argv, ('test_target.py', 'other/__init__.py'))


if __name__ == '__main__':
    unittest.main()
