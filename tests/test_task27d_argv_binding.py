"""Task 27d W4-F1 (AUT-4, AUT-9): VERIFY_ARGV_UNBOUND is found where the argv and the declared test paths first coexist.

Walkthrough4: an item's test extension declared `tests/__init__.py`, which the RED argv did not name. Nothing checked the
binding before RED, and the RED-time recovery sent the agent to a human-approved `run amend-item`. The binding rule is
unchanged; it now also runs at `build extend-tests` and in run preflight (with the extension's inputs), and the RED-time
recovery names `build verify` again with an argv that names the unbound paths."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/workflow/scripts'))
sys.path.insert(0, str(ROOT / 'tests'))
from workflow_lib import store  # noqa: E402
from workflow_lib.recovery import attach  # noqa: E402
from workflow_lib.store import WorkflowError  # noqa: E402
from test_refusal_recovery import assert_entry_parses  # noqa: E402
import test_review_driver as driver_fixtures  # noqa: E402

ENTRY = ROOT / 'skills/workflow/scripts/run.py'
RUNNER = ['python3', '-B', 'tools/test_runner_v2.py']


def walkthrough4_run(repo, argv):
    """The walkthrough4 item: tests/test_slug.py declared, verification_command argv as given."""
    item = {'id': 'W1', 'kind': 'code', 'repo_id': 'app', 'requirement_ids': ['R1'], 'dependencies': [],
            'acceptance_criteria': [{'kind': 'code-test', 'text': 'slug'}],
            'verification_inputs': ['tests/test_slug.py'], 'verification_target_ids': ['tests.test_slug.t'],
            'verification_command': {'argv': argv, 'env_allow': [], 'report_format': 'json'}}
    return {'id': 'r1', 'plan': {'work_items': [item]}, 'repositories': {'app': {'location': str(repo)}},
            'test_extensions': {'W1': {'present': True}}}


class PreflightBindsExtensionInputs(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='devflow 27d ')
        self.addCleanup(temp.cleanup)
        self.repo = Path(temp.name) / 'app'
        (self.repo / 'tests').mkdir(parents=True)
        (self.repo / 'tests' / 'test_slug.py').write_text('x = 1\n')
        (self.repo / 'tests' / '__init__.py').write_text('import sys\nsys.path.insert(0, "src")\n')

    def problems(self, argv):
        from workflow_lib import run_preflight
        extension = {'input_bindings': {'tests/__init__.py': {'sha256': '0' * 64}}, 'target_ids': []}
        with mock.patch.object(run_preflight, '_extension', return_value=extension), \
                mock.patch.object(run_preflight, 'dry_runner_report', return_value='v2'):
            return run_preflight.item_problems({}, walkthrough4_run(self.repo, argv), {'root': '/c', 'run_id': 'r1'})

    def test_an_extension_input_the_declared_argv_does_not_name_is_reported_before_red(self):
        problems = [p for p in self.problems(RUNNER + ['tests/test_slug.py']) if p['code'] == 'VERIFY_ARGV_UNBOUND']
        self.assertEqual(len(problems), 1, problems)
        self.assertEqual(problems[0]['unbound_test_paths'], ['tests/__init__.py'])
        for entry in problems[0]['recovery']:
            assert_entry_parses(self, entry)

    def test_a_correctly_bound_argv_still_passes(self):
        problems = self.problems(RUNNER + ['tests/test_slug.py', 'tests/__init__.py'])
        self.assertNotIn('VERIFY_ARGV_UNBOUND', [p['code'] for p in problems], problems)


class ExtendTestsBindsTheDeclaredArgv(unittest.TestCase):
    def cli(self, *args):
        result = subprocess.run([sys.executable, '-B', str(ENTRY), *map(str, args)], capture_output=True, text=True,
                                encoding='utf-8', timeout=120)
        self.assertTrue(result.stdout.strip(), result.stderr)
        return result.returncode, json.loads(result.stdout)

    def fixture(self, argv=None):
        """The enforced in-run fixture (test.py declared, AGENTS.md a support file); ``argv`` is the declared command."""
        helper = driver_fixtures.ReviewDriverTests('test_workflow_format2_executes_owned_red')
        self.addCleanup(helper.doCleanups)
        real = store.transact

        def shaped(root, version, operation_id, event):
            if event.get('kind') == 'fixture':
                event['payload']['enforcement_guard'] = {'protocol': 'devflow.python-enforcement/v1', 'schema_version': 1}
                if argv is not None:
                    item = event['payload']['runs']['run']['plan']['work_items'][0]
                    item['verification_command'] = {'argv': argv, 'env_allow': [], 'report_format': 'json'}
            return real(root, version, operation_id, event)
        with mock.patch.object(store, 'transact', shaped):
            self.base, self.repo, self.root, _ = helper.owned_workflow(2)

    def extend(self, operation='ext-1'):
        path = self.base / 'request.json'
        path.write_text(json.dumps({'input_paths': ['AGENTS.md'], 'target_ids': ['agents-guidance'],
                                    'reason': 'The package support file the runner imports.'}))
        return self.cli('build', 'extend-tests', '--root', self.root, '--run-id', 'run', '--item', 'W1',
                        '--input', path, '--operation-id', operation, '--actor-id', 'agent-1')

    def test_an_added_input_the_declared_argv_does_not_name_is_refused_and_nothing_is_recorded(self):
        self.fixture(['python3', 'test.py'])
        before = store.read_state(self.root)['version']
        code, error = self.extend()
        self.assertNotEqual(code, 0, error)
        self.assertEqual(error['error'], 'VERIFY_ARGV_UNBOUND', error)
        self.assertEqual(error['unbound_test_paths'], ['AGENTS.md'])
        self.assertEqual(error['item_id'], 'W1')
        self.assertTrue(error['recovery'])
        self.assertIn('AGENTS.md', json.dumps(error['recovery']))
        for entry in error['recovery']:
            assert_entry_parses(self, entry)
        self.assertEqual(store.read_state(self.root)['version'], before)
        self.assertNotIn('W1', store.read_state(self.root)['data']['runs']['run'].get('test_extensions', {}))

    def test_a_declared_argv_that_names_the_added_input_is_recorded(self):
        self.fixture(['python3', 'test.py', 'AGENTS.md'])
        code, value = self.extend()
        self.assertEqual(code, 0, value)
        self.assertIn('W1', store.read_state(self.root)['data']['runs']['run']['test_extensions'])

    def test_with_no_declared_command_the_receipt_lists_every_path_the_red_argv_must_name(self):
        self.fixture()
        code, value = self.extend()
        self.assertEqual(code, 0, value)
        self.assertEqual(value['argv_binding']['required_paths'], ['AGENTS.md', 'test.py'])
        self.assertIn('--argv-json', value['argv_binding']['note'])


class RedTimeRecovery(unittest.TestCase):
    ARGV = ['build', 'verify', '--root', '/control', '--run-id', 'run', '--attempt-id', 't', '--phase', 'red',
            '--argv-json', json.dumps(RUNNER + ['tests/test_slug.py']), '--test-path', 'tests/test_slug.py',
            '--test-path', 'tests/__init__.py', '--target-id', 'tests.test_slug.t', '--operation-id', 'red-W1-1']

    def test_capture_evidence_names_its_source_and_item(self):
        from test_verify_argv_hardening import VerifyArgvTests
        case = VerifyArgvTests('test_declared_test_path_must_appear_in_argv')
        case.setUp()
        self.addCleanup(case.doCleanups)
        with self.assertRaises(WorkflowError) as caught:
            case.capture('RED', case.runner('failed'))
        self.assertEqual(caught.exception.code, 'VERIFY_ARGV_UNBOUND')
        self.assertEqual(caught.exception.details['unbound_test_paths'], ['test_target.py'])
        self.assertEqual(caught.exception.details['source'], 'argv-json')
        self.assertEqual(caught.exception.details['item_id'], 'W1')

    def test_the_recovery_reruns_build_verify_with_an_argv_naming_the_unbound_path(self):
        details = {'unbound_test_paths': ['tests/__init__.py'], 'source': 'argv-json', 'item_id': 'W1'}
        attached = attach('VERIFY_ARGV_UNBOUND', details, {'root': '/control', 'run_id': 'run', 'argv': self.ARGV})
        entries = attached['recovery']
        self.assertEqual([e['argv'][:2] for e in entries], [['build', 'verify']])
        argv = entries[0]['argv']
        self.assertEqual(json.loads(argv[argv.index('--argv-json') + 1]),
                         RUNNER + ['tests/test_slug.py', 'tests/__init__.py'])
        self.assertNotEqual(argv[argv.index('--operation-id') + 1], 'red-W1-1')  # the refused ID is journaled
        self.assertIn('tests/__init__.py', entries[0]['note'])
        self.assertNotIn('amend-item', json.dumps(entries))
        self.assertNotIn('<item-id>', json.dumps(entries))
        for entry in entries:
            assert_entry_parses(self, entry)

    def test_without_the_refused_command_the_recovery_is_a_build_verify_template(self):
        details = {'unbound_test_paths': ['tests/__init__.py'], 'source': 'argv-json', 'item_id': 'W1'}
        entries = attach('VERIFY_ARGV_UNBOUND', details, {'root': '/control', 'run_id': 'run'})['recovery']
        self.assertEqual([e['argv'][:2] for e in entries], [['build', 'verify']])
        self.assertNotIn('amend-item', json.dumps(entries))
        for entry in entries:
            assert_entry_parses(self, entry)

    def test_the_preflight_problem_still_amends_the_declared_command(self):
        entries = attach('VERIFY_ARGV_UNBOUND', {'unbound_test_paths': ['tests/__init__.py'], 'item_id': 'W1'},
                         {'root': '/control', 'run_id': 'run'})['recovery']
        self.assertIn(['run', 'amend-item'], [e['argv'][:2] for e in entries])


if __name__ == '__main__':
    unittest.main()
