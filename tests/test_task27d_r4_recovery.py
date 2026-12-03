"""Task 27d round 4, N1: a refusal caused by `review.require_different_model` never recovers by turning the setting off.

The M6 refusal (a new schema-1 named proposal at `review authorize-model`) recovers to `review model-proposal`, with the
run and the implementer binding filled from its details. Every other refusal that names the setting is a person's
decision (a second capable model, or the project's choice of same-model review), never an agent's settings change."""
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/workflow/scripts'))
sys.path.insert(0, str(ROOT / 'tests'))
from test_refusal_recovery import CTX, assert_entry_parses  # noqa: E402
from test_task27d_named_independence import named  # noqa: E402
import test_task27d_r3_admission as r3  # noqa: E402
from workflow_lib import review_authorizations as auth  # noqa: E402
from workflow_lib.recovery import attach  # noqa: E402
from workflow_lib.store import WorkflowError  # noqa: E402

SETTING = 'review.require_different_model'


def flag(argv, name):
    return argv[argv.index(name) + 1] if name in argv else None


class NoSettingWeakening(unittest.TestCase):
    def assert_no_setting_change(self, recovery):
        self.assertTrue(recovery)
        for entry in recovery:
            self.assertNotEqual(entry['kind'], 'settings-change', entry)
            self.assertNotIn('key', entry, entry)
        text = json.dumps(recovery)
        self.assertNotIn('require_different_model=false', text)
        self.assertNotIn('"value": false', text)


class M6Recovery(NoSettingWeakening):
    setUp = r3.Admission.setUp  # its fixture only: the round-3 tests are not collected again here
    authorize = r3.Admission.authorize

    def test_the_m6_refusal_recovers_to_a_current_model_proposal(self):
        proposal = auth.propose_authorization(self.run_state, named('claude-fixture-reviewer'))
        with self.assertRaises(WorkflowError) as caught:
            self.authorize(proposal, 'n1-refused', r3.REQUIRE)
        exc = caught.exception
        self.assertEqual(exc.details.get('run_id'), 'run')
        self.assertEqual(exc.details.get('binding_id'), 'writer')
        context = {'root': str(self.walk['root']), 'run_id': 'run',
                   'argv': ['review', 'authorize-model', '--root', str(self.walk['root']), '--run-id', 'run',
                            '--input', 'authorize.json', '--operation-id', 'n1-refused']}
        recovery = attach(exc.code, exc.details, context)['recovery']
        self.assert_no_setting_change(recovery)
        proposals = [e for e in recovery if e['kind'] == 'command' and e['argv'][:2] == ['review', 'model-proposal']]
        self.assertTrue(proposals, recovery)
        entry = proposals[0]
        self.assertEqual(flag(entry['argv'], '--run-id'), 'run')
        self.assertEqual(flag(entry['argv'], '--binding-id'), 'writer')
        self.assertEqual(flag(entry['argv'], '--root'), str(self.walk['root']))
        self.assertEqual(entry['inputs']['--input']['schema'], 'review-named-selection')
        assert_entry_parses(self, entry)


class OtherSettingRefusals(NoSettingWeakening):
    def test_a_refusal_naming_the_setting_is_a_human_decision(self):
        details = {'setting': SETTING, 'host': 'claude', 'blocker_ids': ['setting:' + SETTING]}
        recovery = attach('REVIEW_AUTHORIZATION_BLOCKED', details, CTX)['recovery']
        self.assert_no_setting_change(recovery)
        self.assertEqual([e['kind'] for e in recovery], ['human-decision'])
        self.assertEqual(recovery[0]['decision'], 'reviewer-authorization')
        assert_entry_parses(self, recovery[0])


if __name__ == '__main__':
    unittest.main()
