"""Task 27g round 1 (review finding 2): an action blocked by a native-dispatch reservation recovers with `host
model-reconcile` under the person's worker-stop attestation, not `enforcement effect-transition`.

codex2 row 145: `run accept` refused ACTION_BLOCKED on `effect:text-helpers-branch-test-1`, the reservation of a review
dispatch that timed out; it was cleared only by `host model-reconcile` with the person's attestation. A native-dispatch
reservation moves only through host native events. The blocker id is unchanged; other effects keep effect-transition."""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/workflow/scripts'))
import run as devflow_run  # noqa: E402

RUN = 'text-helpers'
NATIVE = 'text-helpers-branch-test-1'
OWNER = {'binding_id': 'bind-review-1', 'revision': 3, 'actor_id': 'codex-reviewer', 'role': 'reviewer', 'run_id': RUN}


def subject(effects, invocations=None):
    return {'id': RUN, 'status': 'active', 'state_version': 9,
            'enforcement': {'protocol': 'devflow.python-enforcement/v1', 'policy_version': 1},
            'plan': {'work_items': [{'id': 'W1'}]}, 'effects': effects, 'native_invocations': invocations or {}}


class NativeReservation(unittest.TestCase):
    def decide(self, effects, invocations=None):
        from workflow_lib.action_policy import subject_decision
        return subject_decision(subject(effects, invocations), 'delivery', {})

    def test_the_codex2_accept_shape_recovers_with_model_reconcile(self):
        decision = self.decide({NATIVE: {'effect_id': NATIVE, 'status': 'launching', 'owner_binding': OWNER,
                                         'action_scope': {}}},
                               {NATIVE: {'status': 'running', 'scope': {'binding_id': 'bind-review-1'}}})
        self.assertEqual(decision['status'], 'block')
        self.assertEqual(decision['blocker_ids'], ['effect:' + NATIVE])
        entry = decision['recovery'][0]
        self.assertEqual((entry['kind'], entry.get('decision')), ('human-decision', 'worker-stop-attestation'))
        self.assertEqual(entry['argv'][:2], ['host', 'model-reconcile'])
        given = entry['inputs']['--file']
        self.assertEqual((given['schema'], given['binding_id'], given['revision'], given['invocation_id']),
                         ('model-reconciliation', 'bind-review-1', 3, NATIVE))
        self.assertTrue(entry.get('then'))
        self.assertNotIn(['enforcement', 'effect-transition'], [e['argv'][:2] for e in decision['recovery']])
        for e in decision['recovery']:
            argv = [w if not w.startswith('<') or w != '<root>' else '/control' for w in e['argv']]
            argv = ['/control' if w == '<root>' else 'op-1' if w == '<operation-id>' else w for w in argv]
            devflow_run.build_parser().parse_args(argv)

    def test_a_reservation_named_only_by_native_invocations_is_recognised(self):
        decision = self.decide({NATIVE: {'effect_id': NATIVE, 'status': 'uncertain', 'action_scope': {}}},
                               {NATIVE: {'status': 'running', 'scope': {'binding_id': 'bind-review-1'}}})
        self.assertEqual(decision['recovery'][0]['argv'][:2], ['host', 'model-reconcile'])

    def test_another_effect_keeps_effect_transition(self):
        decision = self.decide({'other': {'effect_id': 'other', 'status': 'claimed', 'action_scope': {}}})
        self.assertEqual(decision['recovery'][0]['argv'][:2], ['enforcement', 'effect-transition'])

    # -- round 2 (review R1-A): only a launched native invocation's reservation is reconciled --------------------------
    def test_a_claimed_owner_bound_effect_without_an_invocation_keeps_effect_transition(self):
        decision = self.decide({NATIVE: {'effect_id': NATIVE, 'status': 'claimed', 'owner_binding': OWNER, 'action_scope': {}}})
        self.assertEqual(decision['recovery'][0]['argv'][:2], ['enforcement', 'effect-transition'])

    def test_a_probe_effect_keeps_effect_transition(self):
        decision = self.decide({NATIVE: {'effect_id': NATIVE, 'status': 'launching', 'effect_kind': 'probe',
                                         'owner_binding': OWNER, 'action_scope': {}}},
                               {NATIVE: {'status': 'running', 'scope': {'binding_id': 'bind-review-1'}}})
        self.assertEqual(decision['recovery'][0]['argv'][:2], ['enforcement', 'effect-transition'])

    def test_an_invocation_row_with_a_claimed_effect_keeps_effect_transition(self):
        decision = self.decide({NATIVE: {'effect_id': NATIVE, 'status': 'claimed', 'owner_binding': OWNER, 'action_scope': {}}},
                               {NATIVE: {'status': 'running', 'scope': {'binding_id': 'bind-review-1'}}})
        self.assertEqual(decision['recovery'][0]['argv'][:2], ['enforcement', 'effect-transition'])


if __name__ == '__main__':
    unittest.main()
