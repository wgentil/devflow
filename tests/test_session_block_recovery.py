"""AUT-9 (task 27a round 2, M6): standalone-session blocks name their reason, blockers and recovery."""
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/workflow/scripts'))
sys.path.insert(0, str(ROOT / 'tests'))
from test_refusal_recovery import assert_entry_parses
from workflow_lib.review_dispatch import session_route_block
from workflow_lib.session_models import blocked_report
from workflow_lib.store import WorkflowError


class SessionBlocks(unittest.TestCase):
    def check(self, block):
        self.assertEqual(block['status'], 'block')
        self.assertTrue(block['reason_code'])
        self.assertTrue(block['blocker_ids'])
        self.assertTrue(block['recovery'])
        for entry in block['recovery']:
            assert_entry_parses(self, entry)

    def test_a_session_without_a_route_names_the_host_and_the_session_read(self):
        block = session_route_block('/s/session.json', {'host': 'codex'})
        self.check(block)
        self.assertEqual(block['blocker_ids'], ['review-route:codex:review'])
        self.assertEqual(block['recovery'][0]['argv'], ['review', 'status', '--session', '/s/session.json'])

    def test_an_unrecordable_session_report_names_its_check(self):
        exc = WorkflowError('ADVERSARIAL_REVIEW_BLOCKED', 'Recorded report differs from the actual independent reviewer output.')
        block = blocked_report({'replayed': False}, {'status': 'allow', 'invocation_id': 'inv-1'}, exc, '/s/session.json')
        self.check(block)
        self.assertEqual(block['reason_code'], 'ADVERSARIAL_REVIEW_BLOCKED')
        self.assertIn('invocation:inv-1', block['blocker_ids'])
        self.assertIn('differs', block['report_message'])


if __name__ == '__main__':
    unittest.main()
