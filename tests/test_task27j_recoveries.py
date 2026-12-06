"""Task 27j items 5 and 7: test-review recoveries that point where a host can go.

Item 7 (multi-item6 dispatch-item-W2-test-5): a TEST_QUALITY_BLOCKED field refusal states no expected value, so
correction_note refuses it NOT_MECHANICAL. Its recovery used to send the host to a correction_of redispatch anyway, which
then refused REVIEW_CORRECTION_UNAVAILABLE. Only a refusal that states the expected value names correction_of now.

Item 5 (M6-F1): `_red_exemption` needs the red-evidence decision to name ALL of a behavior's targets, with no qualifying
RED on any of them. When a behavior mixes RED-proven and unproven targets, the RED_EVIDENCE_UNAVAILABLE recovery says to
split the unproven targets into their own behavior (the clarification route) instead of offering a decision that can
never apply; when no target is proven it names all of them."""
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/workflow/scripts'))
sys.path.insert(1, str(ROOT / 'tests'))  # the scripts directory stays at sys.path[0]
from test_refusal_recovery import assert_entry_parses  # noqa: E402
from workflow_lib.recovery import attach  # noqa: E402

CTX = {'root': '/control', 'run_id': 'run', 'item_id': 'W2', 'state_version': 7,
       'argv': ['review', 'record', '--root', '/control', '--run-id', 'run', '--package-hash', 'pkg', '--actor-id', 'rev',
                '--invocation-ref', 'ref', '--model-invocation-id', 'refused-inv', '--report-from-receipt']}


class NoCorrectionWithoutExpected(unittest.TestCase):
    def test_a_test_quality_field_refusal_never_sends_the_host_to_correction_of(self):
        details = {'field': 'test_quality.behaviors[B2].assertions', 'rule': 'a nonempty array of {target_id, input_path, '
                   'assertion_ref}', 'perspective': 'test'}
        recovery = attach('TEST_QUALITY_BLOCKED', details, CTX)['recovery']
        self.assertTrue(recovery)
        self.assertNotIn('correction_of', json.dumps(recovery))
        self.assertEqual(recovery[0]['argv'][:2], ['review', 'dispatch'])
        for entry in recovery:
            assert_entry_parses(self, entry)

    def test_an_adversarial_field_refusal_without_expected_value_names_no_correction_of(self):
        details = {'field': 'findings[0].line', 'rule': 'a cited path and a positive integer line', 'perspective': 'code',
                   'package_hash': 'pkg'}
        recovery = attach('ADVERSARIAL_REVIEW_BLOCKED', details, CTX)['recovery']
        self.assertNotIn('correction_of', json.dumps(recovery))
        for entry in recovery:
            assert_entry_parses(self, entry)

    def test_a_mechanical_refusal_still_names_the_refused_report(self):
        details = {'field': 'risk_confirmation', 'fields': ['risk_confirmation'], 'expected': {'assessment_hash': 'a' * 64},
                   'package_hash': 'pkg', 'perspective': 'code', 'reason': 'RISK_CONFIRMATION_REQUIRED'}
        recovery = attach('REVIEW_REPORT_INVALID', details, CTX)['recovery']
        self.assertEqual(recovery[0]['inputs']['--input']['correction_of'], 'refused-inv')
        self.assertNotIn('a' * 64, json.dumps(recovery), 'DevFlow states the value in its note; the host never relays it')


class SplitUnprovenTargets(unittest.TestCase):
    BASE = {'reason': 'RED_EVIDENCE_UNAVAILABLE', 'item_id': 'W2', 'behavior_id': 'B2', 'perspective': 'test',
            'field': 'test_quality.behaviors[B2].incorrect_behaviors[0].red_proof_id'}

    def test_a_mixed_behavior_is_told_to_split_its_unproven_targets(self):
        details = {**self.BASE, 'target_ids': ['t_new'], 'behavior_target_ids': ['t_old', 't_new'],
                   'proven_target_ids': ['t_old']}
        recovery = attach('TEST_QUALITY_BLOCKED', details, CTX)['recovery']
        text = json.dumps(recovery)
        self.assertNotIn('accept-without-red', json.dumps([e.get('inputs') for e in recovery]))
        self.assertIn('split', text)
        self.assertIn('t_new', text)
        self.assertEqual(recovery[0]['argv'][:2], ['review', 'contract'])
        self.assertIn('t_new', json.dumps(recovery[0]['inputs']))
        for entry in recovery:
            assert_entry_parses(self, entry)

    def test_with_no_proven_target_the_decision_names_every_target_of_the_behavior(self):
        details = {**self.BASE, 'target_ids': ['t_a'], 'behavior_target_ids': ['t_a', 't_b'], 'proven_target_ids': []}
        recovery = attach('TEST_QUALITY_BLOCKED', details, CTX)['recovery']
        decision = next(e for e in recovery if e.get('decision') == 'red-evidence-decision')
        self.assertEqual(decision['inputs']['--input']['subject']['target_ids'], ['t_a', 't_b'])
        for entry in recovery:
            assert_entry_parses(self, entry)

    def test_the_refusal_names_the_behavior_targets_and_the_proven_ones(self):
        import test_task27f_retained_red as retained
        from workflow_lib.store import WorkflowError
        from workflow_lib.test_challenges import validate_test_quality
        subject, package, report = retained.fixture(in_place=True)
        from workflow_lib.implementation_contracts import contract_binding, record_implementation_contract
        contract = {k: v for k, v in subject['implementation_contracts']['item:W3'].items()
                    if k in ('scope', 'source_identity', 'behaviors', 'invariants', 'interfaces', 'non_goals',
                             'neighboring_disposition')}
        contract['behaviors'][0]['target_ids'] = ['t_basic', 't_kelvin']  # t_kelvin fails in r2; t_basic in no valid RED
        subject = record_implementation_contract(subject, contract)
        report['test_quality']['contract_binding'] = contract_binding(subject, {'role': 'item', 'item_id': 'W3'})
        rows = report['test_quality']['behaviors']
        rows[0]['assertions'].append({'target_id': 't_kelvin', 'input_path': retained.OLD, 'assertion_ref': 'x:1'})
        rows[0]['incorrect_behaviors'][0].update(red_proof_id='r1', target_ids=['t_basic'])
        with self.assertRaises(WorkflowError) as caught:
            validate_test_quality(subject, package, report)
        details = caught.exception.details
        self.assertEqual(details.get('reason'), 'RED_EVIDENCE_UNAVAILABLE', details)
        self.assertEqual(sorted(details['behavior_target_ids']), ['t_basic', 't_kelvin'])
        self.assertEqual(details['proven_target_ids'], ['t_kelvin'])


if __name__ == '__main__':
    unittest.main()
