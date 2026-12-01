"""Re-review-6 fixes: R2 (closure entries need a valid disposition), R3 (the dispatched perspective when the report
names none), R4 (reviewers cannot authorize an answer), R6 / ruling AN2 (two reducer RED-baseline refusals are
always defects)."""
import json
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/workflow/scripts'))
sys.path.insert(0, str(ROOT / 'tests'))
from workflow_lib import stop_taxonomy
from workflow_lib.recovery import attach
from workflow_lib.store import read_state
import test_closure_dispositions_required as closure
from test_stop_taxonomy_al1 import GREEN, RUN, call, stop_row


class ClosureEntries(closure.ClosureFlow):
    """R2 and R3 on the real record path. Inherits the #19 flow's helpers only."""

    for _name in [n for n in dir(closure.ClosureFlow) if n.startswith('test_')]:
        locals()[_name] = None
    del _name

    def test_an_entry_without_a_valid_disposition_is_refused_by_name(self):
        from workflow_lib.reviews import ReviewReportInvalid
        package = self.corrected()
        for bad in ({'finding_id': closure.FINDING['id']}, {'finding_id': closure.FINDING['id'], 'disposition': 'waived'}):
            with self.subTest(entry=bad), self.assertRaises(ReviewReportInvalid) as caught:
                self.record(package, self.report(package, self.green['id'], [bad]))
            self.assertEqual(caught.exception.details['field'], 'closure_dispositions')
            self.assertEqual(caught.exception.details['expected']['finding_ids'], [closure.FINDING['id']])
            self.assertIn(closure.FINDING['id'], str(caught.exception))

    def test_a_report_without_perspective_uses_the_dispatched_one(self):
        from workflow_lib.reviews import ReviewReportInvalid, record_review
        package = self.corrected()
        state = read_state(self.root)
        run = state['data']['runs']['run-1']
        run['review_packages'][package['package_hash']]['closure_required'][0]['required_perspectives'] = ['test']
        reviewer = {'role': 'item', 'actor_id': 'fixture-independent-reviewer', 'invocation_ref': 'fixture-review-call',
                    'tool_available': True, 'perspective': 'test'}
        report = self.report(package, self.green['id'])
        self.assertNotIn('perspective', report)
        with self.assertRaises(ReviewReportInvalid):
            record_review(run, package['package_hash'], reviewer, report)
        other = {**reviewer, 'perspective': 'security'}
        self.assertEqual(record_review(run, package['package_hash'], other, report)['verdict'], 'pass')


class ReviewerAnswer(unittest.TestCase):
    def test_an_actor_who_reviewed_the_run_cannot_authorize_an_answer(self):
        from workflow_lib.clarifications import answer_authorized
        answer = {'actor_id': 'rev-1', 'provenance': {'kind': 'user-message', 'ref': 'm'}}
        self.assertTrue(answer_authorized({'reviews': {}}, answer))
        self.assertFalse(answer_authorized({'reviews': {'item': [{'actor_id': 'rev-1'}]}}, answer))


class BaselineRefusalsAN2(unittest.TestCase):
    def test_the_reducer_baseline_refusals_name_their_blockers_and_are_always_defects(self):
        from workflow_lib.test_integrity import BASELINE_MISSING_BLOCKER, RETAINED_BASELINE_BLOCKER
        store = (ROOT / 'skills/workflow/scripts/workflow_lib/store.py').read_text(encoding='utf-8')
        self.assertTrue('BASELINE_MISSING_BLOCKER' in store and 'RETAINED_BASELINE_BLOCKER' in store)
        for details in ({'item_id': 'W1', 'blocker_ids': [BASELINE_MISSING_BLOCKER, 'item:W1']},
                        {'field': 'red_baseline', 'item_id': 'W1',
                         'blocker_ids': [RETAINED_BASELINE_BLOCKER, 'proof-field:red_baseline', 'item:W1']}):
            with self.subTest(blockers=details['blocker_ids']):
                stop = stop_row('TEST_INTEGRITY_BLOCKED', details, GREEN)
                self.assertEqual(stop['blocker_ids'], details['blocker_ids'])
                later = [call(step) for entry in stop['recovery'] for step in stop_taxonomy._chain(entry)]
                self.assertTrue(later)
                self.assertEqual(stop_taxonomy.classify_stop(stop, later)['class'], 'defect')
        untagged = stop_row('TEST_INTEGRITY_BLOCKED', {'field': 'red_baseline', 'item_id': 'W1'}, GREEN)
        later = [call(step) for entry in untagged['recovery'] for step in stop_taxonomy._chain(entry)]
        self.assertEqual(stop_taxonomy.classify_stop(untagged, later)['class'], 'agent-recovered', 'only the tag makes it a defect')


if __name__ == '__main__':
    unittest.main()
