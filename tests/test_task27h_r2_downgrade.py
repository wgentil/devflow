"""Task 27h round 2, R1-I1 and R1-m1: a schema-1 named proposal (a downgrade of an issued schema-2 one, or hand-built)
carries no independence claim and no opt-out, so it cannot slip past re-derivation: authorize-model refuses a new one
with REVIEW_PROPOSAL_NOT_ISSUED when the run has an active implementer binding on the selection's host. A proposal
claiming `implementer_model_unknown: true` while the implementer model is declared or observed is refused too."""
import copy
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tests'))
from test_task27h_r1_rederive import Rederive, redigest  # noqa: E402


class Downgrade(Rederive):
    def test_a_schema_one_downgrade_is_refused(self):
        root = self.seed()
        code, proposal = self.cli(root, 'model-proposal', __import__('test_review_authorizations').selection(),
                                  '--implementer-model-unknown')
        self.assertEqual(code, 0, proposal)
        downgraded = copy.deepcopy(proposal)
        for key in ('rationale', 'reviewer_independence', 'implementer_model_unknown'):
            downgraded.pop(key)
        downgraded['schema_version'] = 1
        code, error = self.authorize(root, redigest(downgraded))
        self.assertNotEqual(code, 0, error)
        self.assertEqual(error['error'], 'REVIEW_PROPOSAL_NOT_ISSUED', error)

    def test_a_false_opt_out_is_refused(self):
        root = self.seed(declared_model='gpt-6.2-sol')
        code, proposal = self.cli(root, 'model-proposal', __import__('test_review_authorizations').selection())
        self.assertEqual(code, 0, proposal)
        claimed = redigest({**copy.deepcopy(proposal), 'implementer_model_unknown': True})
        code, error = self.authorize(root, claimed)
        self.assertNotEqual(code, 0, error)
        self.assertEqual(error['error'], 'REVIEW_PROPOSAL_NOT_ISSUED', error)


for name in [n for n in vars(Rederive) if n.startswith('test_')]:  # this module runs only its own cases
    setattr(Downgrade, name, None)

if __name__ == '__main__':
    unittest.main()
