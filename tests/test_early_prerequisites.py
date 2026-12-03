"""Task 27c F1a/F1c (AUT-4): prerequisites reported at run start instead of at extend-tests.

F1a: the preflight recovery told the agent to put `item_id` in the `build extend-tests` input file, which the CLI refuses
without naming the field. F1c: nothing reported the missing protection inventory before extend-tests, RED and GREEN refused
PROTECTION_INVENTORY_REQUIRED, and that refusal's recovery was a plain command the acceptance report could never class as
the person's decision. Also: an enforced code item with no verification_command gets a run-start warning."""
import json
import unittest

import test_run_preflight as fixtures
from workflow_lib.recovery import attach, recovery_for

ACCEPTED = {'input_paths', 'target_ids', 'reason', 'requested_by_finding'}
DESCRIPTORS = {'schema', 'needs', 'fix', 'from', 'note', 'text', 'new', 'omit'}


class EarlyPrerequisites(unittest.TestCase):
    def case(self):
        case = fixtures.PreflightTests('test_run_start_without_declared_commands_is_ok')
        case.setUp()
        self.addCleanup(case.doCleanups)
        self.addCleanup(case.temp.cleanup)
        return case

    def test_the_extend_tests_hint_lists_only_accepted_keys(self):
        entries = recovery_for('VERIFICATION_DECLARATION_MISSING', {'item_id': 'W1', 'missing': ['verification_inputs']},
                               {'root': '/c', 'run_id': 'run'})
        extend = [e for e in entries if e.get('argv', [])[:2] == ['build', 'extend-tests']]
        self.assertTrue(extend)
        hint = extend[0]['inputs']['--input']
        self.assertEqual(set(hint) - DESCRIPTORS - ACCEPTED, set(), hint)
        self.assertIn('W1', extend[0]['argv'])

    def test_extend_tests_refusal_names_the_unexpected_fields(self):
        case = self.case()
        case.seed([fixtures.declared('W1', 'R1', 'tests/test_a.py')], requirements=1)
        case.cli('run', 'start', '--root', case.control, '--run-id', 'r1')
        error = case.cli('build', 'extend-tests', '--root', case.control, '--run-id', 'r1', '--item', 'W1',
                         '--operation-id', 'x', '--actor-id', 'agent', ok=False,
                         request={'item_id': 'W1', 'run_id': 'r1', 'input_paths': ['tests/test_a.py'], 'target_ids': ['t'],
                                  'reason': 'r'})
        self.assertEqual(error['error'], 'TEST_EXTENSION_BLOCKED', error)
        self.assertEqual(error['unexpected_fields'], ['item_id', 'run_id'])
        text = json.dumps(error['recovery'])
        self.assertIn('item_id', text)
        self.assertIn('run_id', text)

    def test_run_start_reports_the_missing_inventory_as_a_pending_human_step(self):
        case = self.case()
        case.seed([fixtures.declared('W1', 'R1', 'tests/test_a.py')], requirements=1)
        started = case.cli('run', 'start', '--root', case.control, '--run-id', 'r1')
        pending = started.get('protection_inventory_pending')
        self.assertTrue(pending, started)
        self.assertEqual([p['repo_id'] for p in pending], ['app'])
        entry = pending[0]['recovery'][0]
        self.assertEqual(pending[0]['severity'], 'pending-human')
        self.assertEqual(entry['kind'], 'human-decision')
        self.assertEqual(entry['decision'], 'protection-inventory-approval')
        self.assertEqual(entry['argv'][:2], ['enforcement', 'protect-inventory'])
        needs = json.dumps(entry['inputs'])
        self.assertIn('inventory_hash', needs)
        self.assertIn('governing_digest', needs)
        again = case.cli('run', 'preflight', '--root', case.control, '--run-id', 'r1')
        self.assertEqual([p['repo_id'] for p in again['protection_inventory_pending']], ['app'])

    def test_the_inventory_required_refusal_is_a_human_decision(self):
        steps = attach('PROTECTION_INVENTORY_REQUIRED', {'repo_ids': ['app']},
                       {'root': '/c', 'run_id': 'r1', 'argv': ['build', 'extend-tests', '--root', '/c']})
        self.assertEqual(steps['recovery'][0]['kind'], 'human-decision')
        self.assertEqual(steps['recovery'][0]['decision'], 'protection-inventory-approval')
        from workflow_lib.stop_taxonomy import EXTRA_APPROVALS, classify_stop
        self.assertIn('PROTECTION_INVENTORY_REQUIRED', EXTRA_APPROVALS['protection-inventory-approval'])
        stop = {'run_id': 'r1', 'reason_code': 'PROTECTION_INVENTORY_REQUIRED', 'result': 'error', 'recovery': steps['recovery']}
        self.assertEqual(classify_stop(stop, []).get('class'), 'human-approval')

    def test_the_raise_site_names_the_repositories(self):
        from workflow_lib.enforcement_live import protection_observations
        from workflow_lib.store import WorkflowError
        run = {'enforcement': {'protocol': 'devflow.python-enforcement/v1', 'policy_version': 1},
               'repositories': {'app': {'location': '/x'}, 'lib': {'location': '/y'}}, 'protected_inventories': {'app': {}}}
        with self.assertRaises(WorkflowError) as raised:
            protection_observations(run)
        self.assertEqual(raised.exception.details.get('repo_ids'), ['lib'])

    def test_an_item_with_no_verification_command_gets_a_run_start_warning(self):
        case = self.case()
        case.seed([fixtures.declared('W1', 'R1', 'tests/test_a.py')], requirements=1)
        started = case.cli('run', 'start', '--root', case.control, '--run-id', 'r1')
        warnings = started.get('advisories') or []
        self.assertEqual([(w['code'], w['item_id']) for w in warnings], [('VERIFICATION_COMMAND_UNDECLARED', 'W1')])
        self.assertEqual(warnings[0]['severity'], 'warn')
        self.assertTrue(warnings[0]['recovery'])
        self.assertEqual(started['preflight'], {'status': 'ok', 'problems': []})


if __name__ == '__main__':
    unittest.main()
