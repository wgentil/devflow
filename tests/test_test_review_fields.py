"""Task 27c F6: every test-perspective report rule names its field and rule, and the report contract states the rules.

Walkthrough3 lost three test-perspective records: an incorrect behavior cited a target its behavior did not assert, a branch
report carried item_id, and test_quality.contract_binding was missing. Each refusal described another clause or nothing."""
import ast
import copy
import json
import unittest
from pathlib import Path

import test_adversarial_reviews as adversarial_fixtures
from workflow_lib import adversarial_reviews as api
from workflow_lib.store import WorkflowError

LIBRARY = Path(__file__).resolve().parents[1] / 'skills/workflow/scripts/workflow_lib'


class TestReviewFields(unittest.TestCase):
    def fixture(self, role='item'):
        return adversarial_fixtures.AdversarialReviewTests().fixture(role)

    def refused(self, subject, package, report):
        with self.assertRaises(WorkflowError) as raised:
            api.validate_adversarial_review(subject, package, report)
        return raised.exception

    def test_every_test_quality_rule_names_its_field_and_rule(self):
        tree = ast.parse((LIBRARY / 'test_challenges.py').read_text(encoding='utf-8'))
        function = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == 'validate_test_quality')
        calls = [n for n in ast.walk(function) if isinstance(n, ast.Call) and getattr(n.func, 'id', None) == 'need']
        self.assertTrue(calls)
        for call in calls:
            named = {k.arg for k in call.keywords}
            with self.subTest(line=call.lineno):
                self.assertTrue({'field', 'rule'} <= named, 'need() at line %d names no field and rule' % call.lineno)

    def test_a_target_the_behavior_does_not_assert_names_the_incorrect_behavior(self):
        subject, package, reports = self.fixture()
        report = next(r for r in reports if r['perspective'] == 'test')
        behavior = report['test_quality']['behaviors'][0]
        behavior['incorrect_behaviors'][0]['target_ids'] = ['not-asserted']
        subject['model_receipts'][report['model_invocation_id']]['review_report_hash'] = api.semantic_report_hash(report)
        exc = self.refused(subject, package, report)
        self.assertEqual(exc.code, 'TEST_QUALITY_BLOCKED')
        self.assertEqual(exc.details['field'], 'test_quality.behaviors[%s].incorrect_behaviors[0].target_ids' % behavior['id'])
        self.assertIn('assertions', exc.details['rule'])
        self.assertNotIn('setup/import', str(exc))

    def test_a_missing_contract_binding_is_named(self):
        subject, package, reports = self.fixture()
        report = next(r for r in reports if r['perspective'] == 'test')
        report['test_quality'].pop('contract_binding')
        subject['model_receipts'][report['model_invocation_id']]['review_report_hash'] = api.semantic_report_hash(report)
        exc = self.refused(subject, package, report)
        self.assertEqual((exc.code, exc.details['field']), ('TEST_QUALITY_BLOCKED', 'test_quality.contract_binding'))
        self.assertIn('required', exc.details['rule'])

    def test_an_item_id_outside_an_item_package_is_named(self):
        subject, package, reports = self.fixture('branch')
        report = copy.deepcopy(reports[0])
        report['item_id'] = 'W1'
        exc = self.refused(subject, package, report)
        self.assertEqual((exc.code, exc.details['field']), ('ADVERSARIAL_REVIEW_BLOCKED', 'item_id'))
        self.assertIn('omit', exc.details['rule'])

    def test_the_recovery_redispatches_naming_the_field(self):
        from workflow_lib.recovery import attach
        argv = ['review', 'record', '--root', '/c', '--run-id', 'run', '--package-hash', 'p', '--operation-id', 'op']
        for code in ('TEST_QUALITY_BLOCKED', 'ADVERSARIAL_REVIEW_BLOCKED'):
            with self.subTest(code=code):
                details = {'field': 'test_quality.contract_binding', 'rule': 'required', 'perspective': 'test', 'package_hash': 'p'}
                steps = attach(code, details, {'root': '/c', 'run_id': 'run', 'argv': argv})['recovery']
                self.assertEqual(steps[0]['argv'][:2], ['review', 'dispatch'])
                self.assertIn('test_quality.contract_binding', json.dumps(steps[0]))

    def test_the_report_contract_states_the_rules(self):
        for role in (None, 'pr'):
            contract = api.report_contract(role)
            text = json.dumps(contract)
            with self.subTest(role=role):
                self.assertIn('omit', contract['item_id'].lower())
                quality = contract['test_perspective']['test_quality']
                self.assertIn('required', quality['contract_binding'].lower())
                self.assertIn('target_ids', quality['behaviors'])
                self.assertIn('assert', quality['behaviors'].split('target_ids', 1)[1])
                self.assertLess(len(text.encode('utf-8')), 6000)


if __name__ == '__main__':
    unittest.main()
