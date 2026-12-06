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


if __name__ == '__main__':
    unittest.main()
