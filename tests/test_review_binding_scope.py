"""Task 27c F5: what a recorded adversarial review stays bound to.

(a) A review binds only the pre-review gates that apply to its own scope: the item's gates for an item review, the run's
for branch and acceptance. A gate outside that scope, or one that is not pre-review, can change (configured, rerun) without
sending the run back to item review. (b) A dispatch that can never be recorded (refused, or under an actor the role does
not allow) does not supersede a recorded review."""
import copy
import unittest

import test_adversarial_reviews as adversarial_fixtures
from workflow_lib import adversarial_reviews as api
from workflow_lib.document_units import digest

GATE = {'repo_id': 'repo', 'command': ['check'], 'kind': 'lint'}


class ReviewBindingScope(unittest.TestCase):
    def complete(self, role='item', hardening=None, proofs=None):
        """The fixture's complete review set, with its package and reports bound under `hardening` (and `proofs`)."""
        case = adversarial_fixtures.AdversarialReviewTests()
        subject, package, reports = case.fixture(role)
        if hardening is not None:
            subject['hardening_config'] = copy.deepcopy(hardening)
            subject['hardening_proofs'] = copy.deepcopy(proofs or {})
            subject['hardening_config_hash'] = 'h1'
            scope = {'role': role, **({'item_id': 'W1'} if role == 'item' else {})}
            bindings = api.adversarial_bindings(subject, scope)
            package['adversarial_bindings'] = bindings
            package['package_hash'] = digest({k: v for k, v in package.items() if k != 'package_hash'})
            subject['review_packages'] = {package['package_hash']: package}
            for report in reports:
                report['adversarial_bindings'] = copy.deepcopy(bindings)
                report['package_hash'] = package['package_hash']
                receipt = subject['model_receipts'][report['model_invocation_id']]
                receipt['scope']['package_hash'] = package['package_hash']
                fact = api.expected_review_input_validation(package)
                receipt['review_input_validation'] = {'before': fact, 'after': fact}
                report['review_input_ref'] = api.review_input_id(package)
                if report['perspective'] == 'test':
                    from workflow_lib.oracle_acceptance import validate_oracle_acceptance
                    report['semantic_approvals'] = validate_oracle_acceptance(subject, package, report)
                receipt['review_report_hash'] = api.semantic_report_hash(report)
        subject['reviews'] = {role: reports}
        return subject, package, reports

    def passed(self, gate_id, config):
        return {'passed': True, 'config_hash': 'h1', 'gate_config_hash': digest(config), 'repo_id': 'repo',
                'source_identity': 'after'}

    def test_baseline_fixture_is_complete(self):
        subject, _, _ = self.complete(hardening={})
        self.assertTrue(api.review_coverage(subject, 'item', 'W1')['complete'], api.review_coverage(subject, 'item', 'W1'))

    def test_a_gate_that_is_not_pre_review_leaves_reviews_current(self):
        subject, _, _ = self.complete(hardening={})
        subject['hardening_config'] = {'e2e': dict(GATE)}
        subject['hardening_config_hash'] = 'h2'
        self.assertTrue(api.review_coverage(subject, 'item', 'W1')['complete'])
        subject['hardening_proofs'] = {'e2e': self.passed('e2e', GATE)}
        self.assertTrue(api.review_coverage(subject, 'item', 'W1')['complete'])

    def test_a_pre_review_gate_of_another_item_leaves_the_item_review_current(self):
        subject, _, _ = self.complete(hardening={})
        other = {**GATE, 'pre_review': True, 'item_ids': ['W2']}
        subject['hardening_config'] = {'w2-lint': other}
        subject['hardening_proofs'] = {'w2-lint': self.passed('w2-lint', other)}
        self.assertTrue(api.review_coverage(subject, 'item', 'W1')['complete'])

    def test_an_in_scope_pre_review_gate_change_still_invalidates(self):
        gate = {**GATE, 'pre_review': True, 'item_ids': ['W1']}
        subject, _, _ = self.complete(hardening={'lint': gate}, proofs={'lint': self.passed('lint', gate)})
        self.assertTrue(api.review_coverage(subject, 'item', 'W1')['complete'])
        changed = {**gate, 'command': ['check', '--strict']}
        subject['hardening_config'] = {'lint': changed}
        self.assertFalse(api.review_coverage(subject, 'item', 'W1')['complete'])
        # Adding a pre-review gate for the item does too.
        subject, _, _ = self.complete(hardening={'lint': gate}, proofs={'lint': self.passed('lint', gate)})
        subject['hardening_config']['types'] = {**GATE, 'kind': 'type', 'pre_review': True}
        self.assertFalse(api.review_coverage(subject, 'item', 'W1')['complete'])
        # A rerun proof of an in-scope pre-review gate does too.
        subject, _, _ = self.complete(hardening={'lint': gate}, proofs={'lint': self.passed('lint', gate)})
        subject['hardening_proofs']['lint'] = {**subject['hardening_proofs']['lint'], 'execution_id': 'rerun'}
        self.assertFalse(api.review_coverage(subject, 'item', 'W1')['complete'])

    def test_a_reconfigure_that_only_restamps_the_run_hash_keeps_reviews_current(self):
        gate = {**GATE, 'pre_review': True}
        subject, _, _ = self.complete(hardening={'lint': gate}, proofs={'lint': self.passed('lint', gate)})
        subject['hardening_config_hash'] = 'h2'  # AUT-11: an unchanged gate keeps its proof, restamped
        subject['hardening_proofs']['lint']['config_hash'] = 'h2'
        self.assertTrue(api.review_coverage(subject, 'item', 'W1')['complete'])

    def test_branch_binds_every_pre_review_gate_of_the_run(self):
        subject, _, _ = self.complete('branch', hardening={})
        self.assertTrue(api.review_coverage(subject, 'branch')['complete'])
        subject['hardening_config'] = {'e2e': dict(GATE)}
        self.assertTrue(api.review_coverage(subject, 'branch')['complete'])
        other = {**GATE, 'pre_review': True, 'item_ids': ['W2']}
        subject['hardening_config'] = {'w2-lint': other}
        self.assertFalse(api.review_coverage(subject, 'branch')['complete'])

    def test_unrecordable_redispatches_leave_recorded_reviews_current(self):
        # Walkthrough3: four r2 dispatches under actors the role does not allow, never recorded.
        subject, _, reports = self.complete(hardening={})
        subject['actors'].update({'item_' + r['perspective'] + '_reviewer': r['actor_id'] for r in reports})
        subject['enforcement'] = {'protocol': 'devflow.python-enforcement/v1', 'policy_version': 1}
        for ordinal, report in enumerate(reports, 10):
            old = subject['model_receipts'][report['model_invocation_id']]
            new = copy.deepcopy(old)
            new.update(invocation_id='r2-' + report['perspective'], invocation_ref='fixture:r2-' + report['perspective'],
                       review_sequence=ordinal, review_report_hash=None)
            new['scope']['actor_id'] = 'devflow-reviewer-item-' + report['perspective'] + '-new'
            subject['model_receipts'][new['invocation_id']] = new
        coverage = api.review_coverage(subject, 'item', 'W1')
        self.assertTrue(coverage['complete'], coverage)

    def test_a_refused_dispatch_does_not_supersede(self):
        subject, _, reports = self.complete(hardening={})
        old = subject['model_receipts']['item-security']
        subject['model_receipts']['refused'] = {**copy.deepcopy(old), 'invocation_id': 'refused', 'invocation_ref': None,
                                                 'status': 'block', 'dispatch': False, 'review_sequence': 99}
        self.assertTrue(api.review_coverage(subject, 'item', 'W1')['complete'])

    def test_a_recordable_newer_dispatch_still_supersedes(self):
        # The pending output of a valid newer call may still be recorded (test_adversarial_reviews keeps this).
        subject, _, reports = self.complete(hardening={})
        old = subject['model_receipts']['item-security']
        subject['model_receipts']['new'] = {**copy.deepcopy(old), 'invocation_id': 'new', 'invocation_ref': 'fixture:new',
                                             'review_sequence': 99, 'review_report_hash': None}
        self.assertFalse(api.review_coverage(subject, 'item', 'W1')['complete'])

    def test_a_package_bound_before_this_release_is_compared_in_its_own_form(self):
        # Replay: a package recorded with the run-wide checks_hash keeps validating while that value is current.
        gate = {**GATE, 'pre_review': True}
        subject, package, reports = self.complete(hardening={'lint': gate, 'e2e': dict(GATE)},
                                                  proofs={'lint': self.passed('lint', gate)})
        scope = {'role': 'item', 'item_id': 'W1'}
        run_wide = digest({'config': subject['hardening_config'], 'proofs': subject['hardening_proofs']})
        legacy = {**package['adversarial_bindings'], 'checks_hash': run_wide}
        self.assertNotEqual(legacy, package['adversarial_bindings'])
        self.assertEqual(api.adversarial_bindings(subject, scope, like=legacy), legacy)
        self.assertEqual(api.adversarial_bindings(subject, scope)['checks_hash'],
                         digest(api.pre_review_checks(subject, scope)))
        subject['hardening_config']['e2e'] = {**GATE, 'command': ['other']}
        self.assertNotEqual(api.adversarial_bindings(subject, scope, like=legacy), legacy, 'a stale legacy binding stays stale')

    def test_an_unconfigured_run_keeps_its_original_binding(self):
        subject, package, _ = self.complete(hardening={})
        self.assertEqual(package['adversarial_bindings']['checks_hash'], digest({'config': {}, 'proofs': {}}))


if __name__ == '__main__':
    unittest.main()
