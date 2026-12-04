"""Task 27h round 3: R1-I1 refuses a new hand-built schema-1 named proposal when the run's implementer is on the
reviewer's host, but an authorization recorded before (a legacy schema-1 one) still replays."""
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/workflow/scripts'))
sys.path.insert(0, str(ROOT / 'tests'))
import test_task27d_r3_admission as admission  # noqa: E402
from test_task27d_named_independence import named  # noqa: E402
from workflow_lib import review_authorizations as auth  # noqa: E402
from workflow_lib.store import WorkflowError  # noqa: E402


class LegacyReplay(admission.Admission):
    def test_a_new_hand_built_schema_1_proposal_is_refused(self):
        proposal = auth.propose_authorization(self.run_state, named('claude-fixture-reviewer'))
        with self.assertRaises(WorkflowError) as caught:
            self.authorize(proposal, 'legacy-new', {})
        self.assertEqual(caught.exception.code, 'REVIEW_PROPOSAL_NOT_ISSUED')

    def test_a_recorded_schema_1_authorization_still_replays(self):
        proposal = auth.propose_authorization(self.run_state, named('claude-fixture-reviewer'))
        with patch('commands.review._refuse_unissued'):  # recorded before the round 2 check existed
            first = self.authorize(proposal, 'legacy-recorded', {})
        again = self.authorize(proposal, 'legacy-recorded', {})
        self.assertTrue(again.get('replayed'), again)
        self.assertEqual(first.get('state_version'), again.get('state_version'))


for name in [n for n in vars(admission.Admission) if n.startswith('test_')]:
    setattr(LegacyReplay, name, None)  # this module runs only its own cases

if __name__ == '__main__':
    unittest.main()
