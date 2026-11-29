"""AUT-4: a plan fix during an enforced run does not need a new run."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/workflow/scripts'))
sys.path.insert(0, str(ROOT / 'tests'))
from workflow_lib import store  # noqa: E402
from workflow_lib.reviews import _canonical  # noqa: E402
import test_review_driver as driver_fixtures  # noqa: E402
import run as devflow_run  # noqa: E402

ENTRY = ROOT / 'skills/workflow/scripts/run.py'
USER = {'kind': 'user-message', 'ref': 'message-1'}


class InRunAmendmentTests(unittest.TestCase):
    def cli(self, *args):
        result = subprocess.run([sys.executable, '-B', str(ENTRY), *map(str, args)], capture_output=True, text=True,
                                encoding='utf-8', timeout=120)
        self.assertTrue(result.stdout.strip(), result.stderr)
        return result.returncode, json.loads(result.stdout)

    def fixture(self, undeclared=False, attempt_open=True):
        helper = driver_fixtures.ReviewDriverTests('test_workflow_format2_executes_owned_red')
        self.addCleanup(helper.doCleanups)
        real = store.transact

        def shaped(root, version, operation_id, event):
            if event.get('kind') == 'fixture':
                event['payload']['enforcement_guard'] = {'protocol': 'devflow.python-enforcement/v1', 'schema_version': 1}
                run = event['payload']['runs']['run']
                if undeclared:
                    for key in ('verification_inputs', 'verification_target_ids'):
                        run['plan']['work_items'][0].pop(key, None)
                if not attempt_open:
                    run['active_attempt'] = None
            return real(root, version, operation_id, event)

        from unittest import mock
        with mock.patch.object(store, 'transact', shaped):
            base, repo, root, _request = helper.owned_workflow(2)
        self.base, self.repo, self.root = base, repo, root
        return root

    def run_state(self):
        return store.read_state(self.root)['data']['runs']['run']

    def assert_parses(self, entry):
        parser = devflow_run.build_parser()
        for argv in [a for a in (entry.get('argv'), entry.get('then')) if isinstance(a, list)]:
            try:
                parser.parse_args(argv)
            except SystemExit:
                self.fail('argv does not parse: ' + repr(argv))

    def extend_request(self, name='request.json'):
        path = self.base / name
        path.write_text(json.dumps({'input_paths': ['AGENTS.md'], 'target_ids': ['agents-guidance'],
                                    'reason': 'Retain the repository guidance as a regression input.'}))
        return path

    def extend(self, *extra, operation='ext-1'):
        return self.cli('build', 'extend-tests', '--root', self.root, '--run-id', 'run', '--item', 'W1',
                        '--input', self.extend_request(), '--operation-id', operation, *extra)

    # -- build extend-tests --------------------------------------------------------------------------------------

    def test_extend_tests_journals_actor(self):
        self.fixture()
        code, value = self.extend('--actor-id', 'user-1')
        self.assertEqual(code, 0, value)
        row = self.run_state()['test_extensions']['W1']
        self.assertEqual(row['actor_id'], 'user-1')
        self.assertTrue(row['extension_hash'])

    def test_extend_tests_without_actor_refuses_naming_flag(self):
        self.fixture()
        parsed = devflow_run.build_parser().parse_args(
            ['build', 'extend-tests', '--root', 'r', '--run-id', 'run', '--item', 'W1', '--input', 'x',
             '--operation-id', 'o'])
        self.assertIsNone(parsed.actor_id)
        before = store.read_state(self.root)['version']
        code, error = self.extend()
        self.assertNotEqual(code, 0)
        self.assertEqual(error['error'], 'TEST_EXTENSION_BLOCKED')
        self.assertIn('--actor-id', json.dumps(error['recovery']))
        for entry in error['recovery']:
            self.assert_parses(entry)
        self.assertIn('--actor-id', error['recovery'][0]['argv'])
        self.assertEqual(error['recovery'][0]['argv'][:2], ['build', 'extend-tests'])
        self.assertEqual(store.read_state(self.root)['version'], before)

    def test_extend_tests_accepts_items_own_missing_files_and_targets(self):
        self.fixture(undeclared=True)
        item = self.run_state()['plan']['work_items'][0]
        self.assertNotIn('verification_inputs', item)
        code, value = self.extend('--actor-id', 'user-1')
        self.assertEqual(code, 0, value)
        row = self.run_state()['test_extensions']['W1']
        self.assertEqual(row['target_ids'], ['agents-guidance'])

    def test_extend_tests_still_refuses_replacing_locked_inputs(self):
        self.fixture()
        path = self.base / 'locked.json'
        path.write_text(json.dumps({'input_paths': ['test.py'], 'target_ids': ['more'], 'reason': 'replace'}))
        code, error = self.cli('build', 'extend-tests', '--root', self.root, '--run-id', 'run', '--item', 'W1',
                               '--input', path, '--operation-id', 'locked', '--actor-id', 'user-1')
        self.assertNotEqual(code, 0)
        self.assertEqual(error['error'], 'TEST_EXTENSION_BLOCKED')

    def test_extend_tests_succeeds_with_attempt_open(self):
        self.fixture(attempt_open=True)
        self.assertIsNotNone(self.run_state()['active_attempt'])
        code, value = self.extend('--actor-id', 'user-1')
        self.assertEqual(code, 0, value)
        self.assertIsNotNone(self.run_state()['active_attempt'])

    def test_extend_tests_retry_with_a_different_actor_is_an_operation_conflict(self):
        self.fixture()
        code, first = self.extend('--actor-id', 'user-1')
        self.assertEqual(code, 0, first)
        code, again = self.extend('--actor-id', 'user-1')
        self.assertEqual((code, again['replayed']), (0, True))
        for extra in (('--actor-id', 'user-2'), ()):
            code, error = self.extend(*extra)
            self.assertNotEqual(code, 0)
            self.assertEqual(error['error'], 'OPERATION_CONFLICT', error)
        self.assertEqual(self.run_state()['test_extensions']['W1']['actor_id'], 'user-1')

    # -- run amend-item ------------------------------------------------------------------------------------------

    def amend_inputs(self):
        run = self.run_state()
        old = run['plan']['work_items'][0]
        replacement = {**old, 'acceptance_criteria': [{'kind': 'code-test', 'text': 'Return exactly thirty days.'}]}
        ruling = {'actor_id': 'user-1', 'decision': 'approve', 'why': 'plan fix', 'cost_if_wrong': 'rework',
                  'plan_hash': hashlib.sha256(_canonical(run['plan']).encode()).hexdigest(),
                  'spec_hash': run['plan']['spec_hash']}
        (self.base / 'replacement.json').write_text(json.dumps(replacement))
        (self.base / 'ruling.json').write_text(json.dumps(ruling))
        return replacement, ruling

    def amend(self, operation='amend-1'):
        return self.cli('run', 'amend-item', '--root', self.root, '--run-id', 'run', '--item-id', 'W1',
                        '--replacement-json', (self.base / 'replacement.json').read_text(),
                        '--ruling-json', (self.base / 'ruling.json').read_text(),
                        '--operation-id', operation)

    def approve(self, replacement, ruling):
        from workflow_lib.gates import amend_approval_subject
        subject = amend_approval_subject(self.run_state(), 'W1', replacement)
        path = self.base / 'approval.json'
        path.write_text(json.dumps({'kind': 'amend-item', 'subject': subject, 'actor_id': 'user-1', 'provenance': USER}))
        return self.cli('run', 'approve', '--root', self.root, '--run-id', 'run', '--input', path,
                        '--operation-id', 'approve-1')

    def test_enforced_amend_item_refuses_without_approval_naming_it(self):
        self.fixture(attempt_open=False)
        self.amend_inputs()
        before = store.read_state(self.root)['version']
        code, error = self.amend()
        self.assertNotEqual(code, 0)
        self.assertEqual(error['error'], 'HUMAN_APPROVAL_REQUIRED', error)
        self.assertEqual(error['approval_kind'], 'amend-item')
        entry = error['recovery'][0]
        self.assertEqual(entry['argv'][:2], ['run', 'approve'])
        self.assertEqual(entry['decision'], 'amend-item-approval')
        self.assertEqual(entry['inputs']['--input']['subject']['item_id'], 'W1')
        self.assertEqual(entry['then'][:2], ['run', 'amend-item'])
        parser = devflow_run.build_parser()
        parser.parse_args(entry['argv'])
        parser.parse_args(entry['then'])
        self.assertEqual(store.read_state(self.root)['version'], before)

    def test_enforced_amend_item_succeeds_with_approval_without_discarding_run(self):
        self.fixture(attempt_open=False)
        replacement, ruling = self.amend_inputs()
        code, value = self.approve(replacement, ruling)
        self.assertEqual(code, 0, value)
        code, value = self.amend()
        self.assertEqual(code, 0, value)
        run = self.run_state()
        self.assertEqual(run['status'], 'active')
        self.assertEqual(run['plan']['work_items'][0]['acceptance_criteria'][0]['text'], 'Return exactly thirty days.')
        self.assertEqual(len(run['amendments']), 1)
        self.assertEqual(run['amendments'][0]['approval_hash'], value['amendment']['approval_hash'])

    def test_malformed_replacement_is_refused_before_any_approval_is_asked_for(self):
        self.fixture(attempt_open=False)
        replacement, ruling = self.amend_inputs()
        bad = {**replacement, 'acceptance_criteria': [{'kind': 'nonsense', 'text': 'x'}]}
        (self.base / 'replacement.json').write_text(json.dumps(bad))
        code, error = self.amend()
        self.assertNotEqual(code, 0)
        self.assertNotEqual(error['error'], 'HUMAN_APPROVAL_REQUIRED', error)
        self.assertIn('acceptance criteria', error['message'])

    def test_approval_for_a_different_replacement_does_not_amend(self):
        self.fixture(attempt_open=False)
        replacement, ruling = self.amend_inputs()
        other = {**replacement, 'acceptance_criteria': [{'kind': 'code-test', 'text': 'Something else.'}]}
        self.assertEqual(self.approve(other, ruling)[0], 0)
        code, error = self.amend()
        self.assertEqual(error['error'], 'HUMAN_APPROVAL_REQUIRED')

    def test_unenforced_amend_item_unchanged(self):
        import test_gates
        case = test_gates.GateTests('test_amendment_is_atomic_preserves_history_invalidates_reviews_and_discard_is_terminal')
        result = unittest.TestResult()
        case.run(result)
        self.assertTrue(result.wasSuccessful(), result.errors + result.failures)

    def test_earlier_amendments_replay_unchanged(self):
        import test_gates
        case = test_gates.GateTests('test_amendment_and_discard_events_replay_atomically')
        result = unittest.TestResult()
        case.run(result)
        self.assertTrue(result.wasSuccessful(), result.errors + result.failures)

    def test_journal_guard_refuses_enforced_amendment_event_lacking_an_approval_hash_key(self):
        # Guard-level only: the journal checks the key's presence, not that it names a recorded approval (the CLI does).
        self.fixture(attempt_open=False)
        replacement, ruling = self.amend_inputs()
        from workflow_lib.gates import amend_item
        run = self.run_state()
        # Unenforced copy of the run produces the amendment record and plan.
        plain = {k: v for k, v in run.items() if k != 'enforcement'}
        updated = amend_item(plain, 'W1', replacement, ruling)
        state = store.read_state(self.root)
        with self.assertRaises(store.WorkflowError) as caught:
            store.transact(self.root, state['version'], 'forged', {'kind': 'run.item.amended', 'payload': {
                'run_id': 'run', 'plan': updated['plan'], 'amendment': updated['amendments'][-1]}})
        self.assertEqual(caught.exception.code, 'ENFORCEMENT_TRANSITION_REQUIRED')

    def preflight_codes(self):
        code, report = self.cli('run', 'preflight', '--root', self.root, '--run-id', 'run')
        self.assertEqual(code, 0, report)
        return report, [p['code'] for p in report['problems']]

    def test_preflight_declaration_gap_extend_tests_recovery_clears_the_refusal(self):
        self.fixture(undeclared=True)
        report, codes = self.preflight_codes()
        self.assertIn('VERIFICATION_DECLARATION_MISSING', codes)
        problem = next(p for p in report['problems'] if p['code'] == 'VERIFICATION_DECLARATION_MISSING')
        entries = problem['recovery']
        self.assertEqual(entries[0]['argv'][:2], ['build', 'extend-tests'])
        self.assertEqual(entries[-1]['argv'][:2], ['run', 'amend-item'])
        for entry in entries:
            self.assert_parses(entry)
        argv = list(entries[0]['argv'])
        argv[argv.index('--input') + 1] = str(self.extend_request())
        argv[argv.index('--actor-id') + 1] = 'user-1'
        code, value = self.cli(*argv)
        self.assertEqual(code, 0, value)
        report, codes = self.preflight_codes()
        self.assertNotIn('VERIFICATION_DECLARATION_MISSING', codes, report)

    def test_preflight_declaration_gap_amend_item_fallback_works_after_approval(self):
        self.fixture(undeclared=True, attempt_open=False)
        replacement, ruling = self.amend_inputs()
        replacement['verification_inputs'] = ['test.py']
        replacement['verification_target_ids'] = ['retention']
        (self.base / 'replacement.json').write_text(json.dumps(replacement))
        self.assertEqual(self.approve(replacement, ruling)[0], 0)
        code, value = self.amend()
        self.assertEqual(code, 0, value)
        self.assertEqual(self.run_state()['plan']['work_items'][0]['verification_inputs'], ['test.py'])
        self.assertNotIn('VERIFICATION_DECLARATION_MISSING', self.preflight_codes()[1])


if __name__ == '__main__':
    unittest.main()
