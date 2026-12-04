"""Task 27h round 1, Minor 8: the REVIEW_TOOL_UNCONFIRMED recovery never hands out the attestation: its rerun argv
leaves --tool-available out and names it only as an input the reviewer must confirm."""
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/workflow/scripts'))
sys.path.insert(0, str(ROOT / 'tests'))
import run as devflow_run  # noqa: E402
from test_refusal_recovery import assert_entry_parses  # noqa: E402
from workflow_lib.recovery import attach  # noqa: E402


class NoMechanicalAttestation(unittest.TestCase):
    def test_the_flag_is_an_input_not_an_argument(self):
        argv = ['review', 'record', '--root', '/c', '--run-id', 'r', '--package-hash', 'p', '--actor-id', 'rev',
                '--invocation-ref', 'ref', '--report-from-receipt', '--operation-id', 'rec-1']
        recovery = attach('REVIEW_TOOL_UNCONFIRMED', {'flag': '--tool-available'},
                          {'root': '/c', 'run_id': 'r', 'argv': argv})['recovery']
        self.assertNotIn('--tool-available', recovery[0]['argv'])
        self.assertIn('--tool-available', recovery[0]['inputs'])
        for entry in recovery:
            assert_entry_parses(self, entry)
            devflow_run.build_parser().parse_args(entry['argv'])


if __name__ == '__main__':
    unittest.main()
