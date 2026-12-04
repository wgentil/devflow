"""Task 27h round 2, R1-m2: the REVIEW_PROPOSAL_NOT_ISSUED recovery says --binding-id names the run's active
implementer binding, the one re-derivation compares against."""
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/workflow/scripts'))
from workflow_lib.recovery import attach  # noqa: E402


class BindingNote(unittest.TestCase):
    def test_the_recovery_names_the_active_implementer_binding(self):
        argv = ['review', 'authorize-model', '--root', '/c', '--run-id', 'r', '--input', 'a.json', '--operation-id', 'a-1']
        recovery = attach('REVIEW_PROPOSAL_NOT_ISSUED', {'run_id': 'r', 'proposal_hash': 'h'},
                          {'root': '/c', 'run_id': 'r', 'argv': argv})['recovery']
        self.assertIn("--binding-id naming the run's active implementer binding", str(recovery[0]['inputs']))


if __name__ == '__main__':
    unittest.main()
