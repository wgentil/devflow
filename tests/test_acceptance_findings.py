"""Task 27c (diagnosis item 10.3): an acceptance review's request-changes findings become open findings.

Walkthrough3 recorded an acceptance request-changes with ACC-1 (important), yet the run showed no open finding and
gate-status named no blocking finding and no next step."""
import copy
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'skills/workflow/scripts'))

from workflow_lib import store
from workflow_lib.adversarial_reviews import ingest_report_findings
from workflow_lib.gates import gate_status

ACC = {'id': 'ACC-1', 'severity': 'important', 'path': 'tests/test_slug.py', 'line': 11,
       'evidence_refs': ['package:abc'], 'failure_scenario': 'Root discovery was never run.',
       'impact': 'R2 is unproven.', 'requested_correction': 'Prove python3 -m unittest discovery from the root.'}


def acceptance_review(**extra):
    return {'role': 'acceptance', 'review_id': 'acc-1', 'package_hash': 'abc', 'actor_id': 'acceptance-reviewer',
            'invocation_ref': 'call:acc-1', 'verdict': 'request-changes', 'findings': [copy.deepcopy(ACC)], **extra}


class AcceptanceFindings(unittest.TestCase):
    def subject(self):
        return {'id': 'run', 'status': 'active', 'source_identity': 's', 'plan': {'work_items': [{'id': 'W1', 'kind': 'code'}]},
                'items': {'W1': {'status': 'complete'}}, 'unresolved_findings': [], 'model_receipts': {}}

    def test_new_acceptance_records_index_their_findings_and_old_ones_replay_unchanged(self):
        self.assertTrue(store.indexes_findings(acceptance_review(index_findings=True)))
        self.assertFalse(store.indexes_findings(acceptance_review()), 'recorded before: replays with no findings indexed')
        self.assertTrue(store.indexes_findings({'role': 'item'}))

    def test_record_review_marks_acceptance_reviews(self):
        # Round 1 M2: behaviour, not source text. record_review marks the acceptance review, and the reducer indexes it.
        import test_acceptance_finding_closure as closure
        case = closure.AcceptanceFindingClosure('test_an_acceptance_re_review_closes_its_finding')
        case.setUp()
        review, _ = case.record('request-changes', [closure.ACC], 'acc-1')
        self.assertIs(review['index_findings'], True)
        self.assertEqual([f['id'] for f in case.current['unresolved_findings']], ['ACC-1'])

    def test_an_acceptance_finding_becomes_an_open_mandatory_finding(self):
        updated = ingest_report_findings(self.subject(), acceptance_review(index_findings=True))
        (finding,) = updated['unresolved_findings']
        self.assertEqual((finding['id'], finding['status'], finding['mandatory']), ('ACC-1', 'open', True))
        self.assertEqual(finding['provenance']['role'], 'acceptance')
        self.assertNotIn('perspective', finding['provenance'])

    def test_gate_status_names_the_finding_and_the_next_step(self):
        run = ingest_report_findings(self.subject(), acceptance_review(index_findings=True))
        status = gate_status(run, live=False)
        self.assertEqual(status['blocking_findings'], ['ACC-1'])
        action = status['next_action']
        self.assertIn('ACC-1', action['reason'])
        self.assertEqual(action['finding_sources'], ['acceptance'])
        self.assertTrue(any('run inspect' in step for step in action['steps']))


if __name__ == '__main__':
    unittest.main()
