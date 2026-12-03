"""Task 27c F7: EFFECT_BLOCKED says which effect gate fired.

Walkthrough3 dispatched three perspectives of one package in parallel; the second and third met the exclusive scope of
the first (`Scope has an active or uncertain worker`). The taxonomy classed every EFFECT_BLOCKED as a late prerequisite
and the recovery told the agent to effect-transition a live worker. Only missing or exhausted limits are prerequisites."""
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/workflow/scripts'))
from workflow_lib import effect_claims  # noqa: E402
from workflow_lib.recovery import attach  # noqa: E402
from workflow_lib.stop_taxonomy import classify_stop  # noqa: E402
from workflow_lib.store import WorkflowError  # noqa: E402

RUN = 'run'


def subject(**policy):
    return {'id': RUN, 'state_version': 1, 'source_identity': 'sha',
            'enforcement': {'protocol': 'devflow.python-enforcement/v1', 'policy_version': 1},
            'effect_policy': {'max_attempts': 2, 'max_estimated_cost': 3, 'max_elapsed_ms': 1000, **policy}, 'effects': {}}


def request(identifier='one', scope='review:item:pkg'):
    return {'effect_id': identifier, 'scope': scope, 'estimated_cost': 1, 'now_ms': 10, 'source_identity': 'sha'}


def refused(state, req):
    try:
        effect_claims.claim_effect(state, req)
    except WorkflowError as exc:
        return exc
    raise AssertionError('not refused')


DISPATCH = ['review', 'dispatch', '--root', '/c', '--run-id', RUN, '--input', '/c/inputs/dispatch-test.json',
            '--operation-id', 'dispatch-test-1']


class EffectBlockedKinds(unittest.TestCase):
    def test_an_active_scope_names_itself(self):
        state = effect_claims.claim_effect(subject(), request())
        exc = refused(state, request('two'))
        self.assertEqual(exc.code, 'EFFECT_BLOCKED')
        self.assertEqual(exc.details['reason'], 'SCOPE_ACTIVE')
        self.assertEqual(exc.details['blocker_ids'], [effect_claims.SCOPE_ACTIVE_BLOCKER])

    def test_missing_and_exhausted_limits_name_themselves(self):
        exc = refused({**subject(), 'effect_policy': {}}, request())
        self.assertEqual(exc.details['blocker_ids'], [effect_claims.LIMITS_MISSING_BLOCKER])
        state = effect_claims.claim_effect(subject(max_attempts=1), request())
        exc = refused(state, request('two', 'other-scope'))
        self.assertEqual((exc.details['reason'], exc.details['blocker_ids']),
                         ('EFFECT_LIMIT_EXHAUSTED', [effect_claims.LIMIT_EXHAUSTED_BLOCKER]))

    def test_the_active_scope_recovery_waits_and_redispatches(self):
        details = {'reason': 'SCOPE_ACTIVE', 'blocker_ids': [effect_claims.SCOPE_ACTIVE_BLOCKER]}
        result = attach('EFFECT_BLOCKED', details, {'root': '/c', 'run_id': RUN, 'argv': DISPATCH})
        steps = result['recovery']
        self.assertNotIn('effect-transition', json.dumps(steps))
        self.assertEqual(steps[-1]['argv'], DISPATCH)
        self.assertEqual(result['blocker_ids'], [effect_claims.SCOPE_ACTIVE_BLOCKER])

    def stop(self, blockers):
        details = {'blocker_ids': blockers, **({'reason': 'SCOPE_ACTIVE'} if effect_claims.SCOPE_ACTIVE_BLOCKER in blockers else {})}
        recovery = attach('EFFECT_BLOCKED', details, {'root': '/c', 'run_id': RUN, 'argv': DISPATCH})['recovery']
        return {'run_id': RUN, 'reason_code': 'EFFECT_BLOCKED', 'argv': DISPATCH, 'blocker_ids': blockers,
                'result': 'error', 'recovery': recovery, 'operation_id': 'dispatch-test-1'}

    def test_an_active_scope_redispatched_is_agent_recovered(self):
        later = [{'argv': DISPATCH, 'result': 'ok', 'run_id': RUN, 'operation_id': 'dispatch-test-1'}]
        self.assertEqual(classify_stop(self.stop([effect_claims.SCOPE_ACTIVE_BLOCKER]), later)['class'], 'agent-recovered')

    def test_limit_stops_stay_defects_or_human(self):
        later = [{'argv': DISPATCH, 'result': 'ok', 'run_id': RUN, 'operation_id': 'dispatch-test-1'}]
        exhausted = classify_stop(self.stop([effect_claims.LIMIT_EXHAUSTED_BLOCKER]), later)
        self.assertEqual((exhausted['class'], exhausted.get('defect_kind')), ('defect', 'late-prerequisite'))
        unnamed = classify_stop(self.stop([]), later)
        self.assertEqual(unnamed['class'], 'defect', 'a row that cannot say which gate fired fails closed')
        missing = self.stop([effect_claims.LIMITS_MISSING_BLOCKER])
        missing['recovery'] = attach('EFFECT_BLOCKED', {'reason': 'EFFECT_LIMITS_MISSING'},
                                     {'root': '/c', 'run_id': RUN, 'argv': DISPATCH})['recovery']
        self.assertEqual(classify_stop(missing, later)['class'], 'human-approval')


if __name__ == '__main__':
    unittest.main()
