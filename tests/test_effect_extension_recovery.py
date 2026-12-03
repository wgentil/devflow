"""Task 27c round 1, I1: an exhausted effect limit and EFFECT_POLICY_BLOCKED name the person's `enforcement
extend-effects` decision with the current policy hash, never `effect-transition`."""
import json
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/workflow/scripts'))
from workflow_lib import effect_claims  # noqa: E402
from workflow_lib.document_units import digest  # noqa: E402
from workflow_lib.recovery import attach, DECISIONS  # noqa: E402
from workflow_lib.stop_taxonomy import EXTRA_APPROVALS, RUN_LEVEL, DECISION_COMMANDS, classify_stop  # noqa: E402
from workflow_lib.store import WorkflowError  # noqa: E402
import test_effect_blocked_kinds as kinds  # noqa: E402

CTX = {'root': '/c', 'run_id': 'run', 'argv': kinds.DISPATCH}
DECISION = 'effect-limits-extension-approval'


class EffectExtensionRecovery(unittest.TestCase):
    def exhausted(self):
        state = effect_claims.claim_effect(kinds.subject(max_attempts=1), kinds.request())
        try:
            effect_claims.claim_effect(state, kinds.request('two', 'other-scope'))
        except WorkflowError as exc:
            return exc, state
        raise AssertionError('not refused')

    def assert_extension(self, entries, policy_hash):
        entry = entries[0]
        self.assertEqual((entry['kind'], entry['decision']), ('human-decision', DECISION))
        self.assertEqual(entry['argv'][:2], ['enforcement', 'extend-effects'])
        self.assertEqual(entry['inputs']['--input']['previous_policy_hash'], policy_hash)
        self.assertNotIn('effect-transition', json.dumps(entries))

    def test_an_exhausted_limit_asks_for_the_extension(self):
        exc, state = self.exhausted()
        self.assertEqual(exc.details['policy_hash'], digest(state['effect_policy']))
        self.assert_extension(attach(exc.code, exc.details, CTX)['recovery'], digest(state['effect_policy']))

    def test_a_refused_extension_asks_again(self):
        from workflow_lib.enforcement_events import apply_enforcement
        subject = kinds.subject()
        with self.assertRaises(WorkflowError) as raised:
            apply_enforcement(subject, 'extend-effects', {'policy': subject['effect_policy'], 'previous_policy_hash': 'x',
                                                                 'authorization': {}})
        exc = raised.exception
        self.assertEqual(exc.code, 'EFFECT_POLICY_BLOCKED')
        self.assertEqual(exc.details['policy_hash'], digest(subject['effect_policy']))
        self.assert_extension(attach(exc.code, exc.details, CTX)['recovery'], digest(subject['effect_policy']))

    def test_the_decision_is_registered(self):
        self.assertIn(DECISION, DECISIONS)
        self.assertEqual(EXTRA_APPROVALS[DECISION], frozenset({'EFFECT_BLOCKED', 'EFFECT_POLICY_BLOCKED'}))
        self.assertIn(DECISION, RUN_LEVEL)
        self.assertEqual(DECISION_COMMANDS[DECISION], (('enforcement', 'extend-effects'),))
        text = (ROOT / 'docs/reference/autonomy-acceptance.md').read_text(encoding='utf-8')
        self.assertIn(DECISION, text)

    def test_the_stop_classifies_as_the_human_decision(self):
        exc, _ = self.exhausted()
        recovery = attach(exc.code, exc.details, CTX)['recovery']
        stop = {'run_id': 'run', 'reason_code': exc.code, 'argv': kinds.DISPATCH, 'blocker_ids': exc.details['blocker_ids'],
                'result': 'error', 'recovery': recovery}
        self.assertEqual(classify_stop(stop, []), {'class': 'human-approval', 'decision': DECISION, 'reason_code': 'EFFECT_BLOCKED'})

    def test_the_report_counts_a_recorded_extension(self):
        from workflow_lib import stop_taxonomy
        record = {'policy': {}, 'previous_policy_hash': 'h', 'authorization': {
            'approved': True, 'actor_id': 'wayne', 'reason': 'more attempts', 'provenance': {'kind': 'user-message', 'ref': 'm'}}}
        state = {'data': {'runs': {'run': {}}}, 'operations': {'op': {
            'kind': 'domain.enforcement.extend-effects', 'sequence': 3, 'operation_id': 'op',
            'payload': {'request': {'run_id': 'run', 'record': record}}}}}
        with mock.patch('workflow_lib.store.read_state', return_value=state):
            records = stop_taxonomy.journal_records(Path('/nowhere'), 'run')
        self.assertEqual([(r['kind'], r['item']) for r in records], [(DECISION, '(run)')])


if __name__ == '__main__':
    unittest.main()
