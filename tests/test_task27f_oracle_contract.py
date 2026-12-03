"""Task 27f G3 (ruling AX9, #25). Oracle acceptance refused late three times: a reviewer scoped target_ids to the one
failing target (multi-item2 W3-test-3), one mis-copied the 64-hex clarification_binding (codex1 W2-test-1), and the
acceptance reviewer sent test_oracles because the acceptance package's report contract invited them (codex1). Now:
report_contract is role-aware, item and branch packages carry `oracle_expectations` (the exact values admission
compares, derived, never trusted), and each oracle refusal names its field, rule and expected value, so its recovery
is a redispatch naming the field."""
import copy
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/workflow/scripts'))
sys.path.insert(0, str(ROOT / 'tests'))
from test_refusal_recovery import assert_entry_parses  # noqa: E402
from test_task27f_retained_red import fixture  # noqa: E402
from workflow_lib.adversarial_reviews import report_contract  # noqa: E402
from workflow_lib.oracle_acceptance import oracle_expectations, validate_oracle_acceptance  # noqa: E402
from workflow_lib.recovery import attach  # noqa: E402
from workflow_lib.store import WorkflowError  # noqa: E402

CTX = {'root': '/control', 'run_id': 'run', 'item_id': 'W3', 'state_version': 5,
       'argv': ['review', 'record', '--root', '/control', '--run-id', 'run', '--package-hash', 'pkg',
                '--actor-id', 'rev', '--invocation-ref', 'ref', '--model-invocation-id', 'inv', '--report-from-receipt']}


def review_with(expectation, **changes):
    subject, package, report = fixture()
    oracle = {**copy.deepcopy(expectation), 'failure_relevance': 'Exact slug equality.', 'rationale': 'From the spec.',
              **changes}
    report.update(review_id='review', actor_id='reviewer', invocation_ref='inv', package_hash='pkg', test_oracles=[oracle])
    return subject, package, report


class OracleContract(unittest.TestCase):
    def test_acceptance_contract_has_no_test_perspective(self):
        contract = report_contract('acceptance')
        self.assertNotIn('test_perspective', contract)
        self.assertIn('absent', contract['test_oracles'])
        self.assertIn('test_perspective', report_contract('item'))
        meaning = report_contract('item')['test_perspective']['test_oracles']['meaning']
        self.assertIn('oracle_expectations', meaning)

    def test_expectations_carry_the_full_target_set_and_a_copied_report_passes(self):
        subject, _, _ = fixture()
        expected = oracle_expectations(subject, {'role': 'item', 'item_id': 'W3'})
        self.assertEqual(len(expected), 1)
        row = expected[0]
        self.assertEqual((row['item_id'], row['green_proof_id'], row['red_proof_id']), ('W3', 'g2', 'r2'))
        self.assertEqual(row['target_ids'], ['t_basic', 't_empty', 't_kelvin'])
        self.assertEqual(row['authority_refs'], ['spec:spec#R1'])
        subject, package, review = review_with(row)
        self.assertIn('g2', validate_oracle_acceptance(subject, package, review))

    def test_a_partial_target_set_names_the_field_and_the_expected_value(self):
        subject, _, _ = fixture()
        row = oracle_expectations(subject, {'role': 'item', 'item_id': 'W3'})[0]
        subject, package, review = review_with(row, target_ids=['t_kelvin'])
        with self.assertRaises(WorkflowError) as caught:
            validate_oracle_acceptance(subject, package, review)
        error = caught.exception
        self.assertEqual(error.code, 'ORACLE_REVIEW_REQUIRED')
        self.assertEqual(error.details['field'], 'test_oracles[0].target_ids')
        self.assertEqual(error.details['expected'], ['t_basic', 't_empty', 't_kelvin'])

    def test_a_miscopied_binding_recovers_by_a_redispatch_naming_the_field(self):
        subject, _, _ = fixture()
        row = oracle_expectations(subject, {'role': 'item', 'item_id': 'W3'})[0]
        subject, package, review = review_with(row, clarification_binding=row['clarification_binding'][:-6] + '000000')
        with self.assertRaises(WorkflowError) as caught:
            validate_oracle_acceptance(subject, package, review)
        error = caught.exception
        self.assertEqual(error.details['field'], 'test_oracles[0].clarification_binding')
        self.assertEqual(error.details['expected'], row['clarification_binding'])
        recovery = attach(error.code, {**error.details, 'package_hash': 'pkg'}, CTX)['recovery']
        self.assertEqual(recovery[0]['argv'][:2], ['review', 'dispatch'])
        self.assertIn('test_oracles[0].clarification_binding', recovery[0]['inputs']['--input']['fix'])
        for entry in recovery:
            assert_entry_parses(self, entry)

    def test_an_acceptance_review_sending_oracles_names_the_field(self):
        subject, package, review = review_with({'item_id': 'W3'})
        review.update(role='acceptance')
        review.pop('item_id')
        with self.assertRaises(WorkflowError) as caught:
            validate_oracle_acceptance(subject, package, review)
        self.assertEqual(caught.exception.details['field'], 'test_oracles')


    def test_a_session_contract_keeps_test_quality_but_no_oracles(self):
        """Review F5: standalone sessions take no test_oracles (validate_oracle_acceptance supports item and branch)."""
        contract = report_contract('session')
        self.assertNotIn('test_oracles', contract['test_perspective'])
        self.assertIn('test_quality', contract['test_perspective'])
        self.assertIn('absent', contract['test_oracles'])
        from pathlib import Path as _Path
        source = (_Path(__file__).resolve().parents[1] / 'skills/workflow/scripts/workflow_lib/session_evidence.py').read_text()
        self.assertIn("report_contract('session')", source)


if __name__ == '__main__':
    unittest.main()
