"""Task 27h item 11 (W7-F1, ruling HB1): effect limits are approved on their own, so recording them no longer changes the
hash of a reviewer proposal issued after them (walkthrough7's host re-proposed, got a new hash and asked the person
again). New proposals bind the model overrides only; a proposal recorded with the earlier restrictions_hash still
verifies (the check is a self-digest)."""
import copy
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/workflow/scripts'))
sys.path.insert(0, str(ROOT / 'tests'))
from test_review_authorizations import selection, subject  # noqa: E402
from workflow_lib.document_units import digest  # noqa: E402
from workflow_lib.review_authorizations import propose_authorization, record_authorization  # noqa: E402


def consent(proposal):
    return {'proposal': proposal, 'confirmed_hash': proposal['proposal_hash'], 'actor_id': 'fixture-human',
            'provenance': {'kind': 'user-message', 'ref': 'synthetic:consent'}}


class EffectLimitsDoNotChurn(unittest.TestCase):
    def test_recording_effect_limits_keeps_the_proposal_hash(self):
        before = propose_authorization(subject(), selection())
        limited = {**subject(), 'effect_policy': {'max_invocations': 20, 'max_elapsed_ms': 3600000}}
        self.assertEqual(propose_authorization(limited, selection())['proposal_hash'], before['proposal_hash'])

    def test_model_overrides_still_bind(self):
        before = propose_authorization(subject(), selection())
        overridden = {**subject(), 'model_overrides': [{'mode': 'strict', 'pin': 'other', 'policy_revision': 1}]}
        self.assertNotEqual(propose_authorization(overridden, selection())['proposal_hash'], before['proposal_hash'])

    def test_a_proposal_recorded_with_the_earlier_hash_still_verifies(self):
        proposal = copy.deepcopy(propose_authorization(subject(), selection()))
        proposal['restrictions_hash'] = digest({'model_overrides': [], 'effect_policy': subject()['effect_policy']})
        proposal['proposal_hash'] = digest({k: v for k, v in proposal.items() if k != 'proposal_hash'})
        limited = {**subject(), 'effect_policy': {'max_invocations': 20}}
        updated = record_authorization(limited, consent(proposal))
        self.assertIn(proposal['proposal_hash'], updated['review_model_authorizations'])


if __name__ == '__main__':
    unittest.main()
