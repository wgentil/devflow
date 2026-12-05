"""Task 27i item 5 (TEST_QUALITY_BLOCKED, ruling IA7).

(a) walkthrough8 W1's test reviewers honestly reported that behavior B2 has no RED: once with an empty
incorrect_behaviors list, once with a wrong behavior and no red_proof_id. DevFlow answered with field refusals whose
recovery redispatches the reviewer, which no report can cure. When no RED qualifies for the behavior's targets the
refusal is RED_EVIDENCE_UNAVAILABLE, with the person's red-evidence decision as its recovery; when one does, the field
refusal stays and names it.

(b) multi-item5 W3's item package carried W1's contract (a dependency) unmarked beside W3's own, and the reviewer mapped
both; the validator expected only W3's behaviors. The package now marks the carried contracts and names the exact
behaviors it expects, and the validator accepts rows for carried behaviors as carried (never as this item's evidence),
naming missing and unexpected rows when it refuses."""
import copy
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/workflow/scripts'))
sys.path.insert(1, str(ROOT / 'tests'))  # M5: the scripts directory stays at sys.path[0]
import test_task27f_retained_red as retained  # noqa: E402
from workflow_lib.store import WorkflowError  # noqa: E402
from workflow_lib.test_challenges import validate_test_quality  # noqa: E402


class HonestNoRed(unittest.TestCase):
    def refused(self, subject, package, report):
        with self.assertRaises(WorkflowError) as caught:
            validate_test_quality(subject, package, report)
        return caught.exception

    def test_an_empty_incorrect_behaviors_list_with_no_qualifying_red_is_red_evidence_unavailable(self):
        subject, package, report = retained.fixture(in_place=True)
        report['test_quality']['behaviors'][0]['incorrect_behaviors'] = []
        error = self.refused(subject, package, report)
        self.assertEqual((error.code, error.details.get('reason'), error.details.get('behavior_id')),
                         ('TEST_QUALITY_BLOCKED', 'RED_EVIDENCE_UNAVAILABLE', 'basic'))
        self.assert_no_redispatch(error)

    def test_a_wrong_behavior_without_a_red_proof_id_and_no_qualifying_red_is_red_evidence_unavailable(self):
        subject, package, report = retained.fixture(in_place=True)
        entry = report['test_quality']['behaviors'][0]['incorrect_behaviors'][0]
        entry.pop('red_proof_id')
        error = self.refused(subject, package, report)
        self.assertEqual((error.details.get('reason'), error.details.get('behavior_id')), ('RED_EVIDENCE_UNAVAILABLE', 'basic'))
        self.assert_no_redispatch(error)

    def test_when_a_red_qualifies_the_field_refusal_stays_and_names_it(self):
        subject, package, report = retained.fixture()
        report['test_quality']['behaviors'][0]['incorrect_behaviors'] = []
        error = self.refused(subject, package, report)
        self.assertNotEqual(error.details.get('reason'), 'RED_EVIDENCE_UNAVAILABLE')
        self.assertIn('r1', error.details.get('rule', ''))
        subject, package, report = retained.fixture()
        report['test_quality']['behaviors'][0]['incorrect_behaviors'][0].pop('red_proof_id')
        error = self.refused(subject, package, report)
        self.assertNotEqual(error.details.get('reason'), 'RED_EVIDENCE_UNAVAILABLE')
        self.assertIn('r1', error.details.get('rule', ''))

    def assert_no_redispatch(self, error):
        from workflow_lib.recovery import attach
        recovery = attach(error.code, error.details, retained.CTX)['recovery']
        self.assertTrue(recovery)
        for entry in recovery:
            retained.assert_entry_parses(self, entry)
            self.assertNotEqual(entry['argv'][:2], ['review', 'dispatch'])
            self.assertNotEqual((entry.get('then') or [])[:2], ['review', 'dispatch'])
        self.assertEqual(recovery[0].get('decision'), 'red-evidence-decision')


def with_dependency():
    """W3 depends on W1, and both have implementation contracts: the W3 item package carries W1's."""
    from workflow_lib.implementation_contracts import contract_binding, record_implementation_contract
    subject, package, report = retained.fixture()
    w1 = {'id': 'W1', 'kind': 'code', 'requirement_ids': ['R1'], 'dependencies': []}
    subject['plan']['work_items'].insert(0, w1)
    subject['plan']['work_items'][1]['dependencies'] = ['W1']
    subject['items']['W1'] = {'status': 'complete', 'attempts': [{'token': 'w1a'}]}
    subject = record_implementation_contract(subject, {
        'scope': {'role': 'item', 'item_id': 'W1'}, 'source_identity': 'v2',
        'behaviors': [{'id': 'trim', 'text': 'Trims.', 'target_ids': ['t_trim'], 'authority_refs': ['spec:spec#R1']}],
        'invariants': [], 'interfaces': [], 'non_goals': [],
        'neighboring_disposition': {'applicability': 'not-applicable', 'reason': 'Isolated fixture.',
                                    'evidence_refs': ['fixture:scope']}})
    w3 = subject['implementation_contracts']['item:W3']  # renewed under the amended plan (same content)
    subject = record_implementation_contract(subject, {**{k: copy.deepcopy(v) for k, v in w3.items()
                                                          if k not in ('bindings', 'intent_hash', 'contract_hash', 'schema_version')},
                                                       'previous_contract_hash': w3['contract_hash']})
    report['test_quality']['contract_binding'] = contract_binding(subject, {'role': 'item', 'item_id': 'W3'})
    return subject, package, report


class CarriedContracts(unittest.TestCase):
    def test_the_item_package_marks_the_carried_contracts_and_names_the_expected_behaviors(self):
        from workflow_lib.adversarial_reviews import review_material
        subject, _, _ = with_dependency()
        material = review_material(subject, {'role': 'item', 'item_id': 'W3'})
        self.assertIn('item:W1', material['implementation_contracts'])
        self.assertEqual(material.get('carried_contracts'), ['item:W1'])
        self.assertEqual(material.get('expected_behaviors'), [['W3', 'basic'], ['W3', 'empty'], ['W3', 'kelvin']])

    def test_a_report_that_also_maps_the_carried_behaviors_is_accepted_as_carried(self):
        subject, package, report = with_dependency()
        report['test_quality']['behaviors'].append({'id': 'trim', 'item_id': 'W1', 'authority_refs': ['spec:spec#R1'],
                                                    'oracle_kind': 'approved-rule', 'oracle_rationale': 'Stated.',
                                                    'assertions': [], 'incorrect_behaviors': []})
        result = validate_test_quality(subject, package, report)
        self.assertEqual(set(result['behaviors']), {'W3:basic', 'W3:empty', 'W3:kelvin'})
        self.assertEqual(result.get('carried_behaviors'), ['W1:trim'])

    def test_a_missing_or_unknown_row_is_refused_by_name(self):
        subject, package, report = with_dependency()
        rows = report['test_quality']['behaviors']
        report['test_quality']['behaviors'] = rows[1:] + [{**copy.deepcopy(rows[0]), 'id': 'invented'}]
        with self.assertRaises(WorkflowError) as caught:
            validate_test_quality(subject, package, report)
        details = caught.exception.details
        self.assertEqual(details.get('field'), 'test_quality.behaviors')
        self.assertEqual(details.get('missing_behaviors'), ['W3:basic'])
        self.assertEqual(details.get('unexpected_behaviors'), ['W3:invented'])
        self.assertIn('W3:basic', details.get('rule', ''))


if __name__ == '__main__':
    unittest.main()
