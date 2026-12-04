"""Task 27h round 1, Minor 9: an acceptance ADVERSARIAL_REVIEW_BLOCKED (no perspective) recovery says "Dispatch the
acceptance review again", never the literal {perspective} placeholder."""
import json
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/workflow/scripts'))
sys.path.insert(0, str(ROOT / 'tests'))
import run as devflow_run  # noqa: E402
from test_refusal_recovery import assert_entry_parses  # noqa: E402
from workflow_lib.recovery import attach  # noqa: E402


class AcceptanceWording(unittest.TestCase):
    def test_no_placeholder_for_acceptance(self):
        argv = ['review', 'dispatch', '--root', '/c', '--run-id', 'r', '--input', 'd.json', '--operation-id', 'a-1']
        for reason in ('OUTPUT_NOT_REPORT', 'REPORT_DIFFERS_FROM_OUTPUT'):
            recovery = attach('ADVERSARIAL_REVIEW_BLOCKED', {'package_hash': 'P', 'reason': reason, 'perspective': None,
                                                             'invocation_id': 'inv-1'},
                              {'root': '/c', 'run_id': 'r', 'argv': argv})['recovery']
            text = json.dumps(recovery)
            self.assertNotIn('{perspective}', text)
            self.assertIn('acceptance review again', text)
            for entry in recovery:
                assert_entry_parses(self, entry)
                devflow_run.build_parser().parse_args(entry['argv'])


if __name__ == '__main__':
    unittest.main()
