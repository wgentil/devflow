"""Task 27j item 2 (W9-F2): `run next` names the actual coverage blocker.

walkthrough9: the branch package existed and four branch reports were recorded, but `run next` answered NO_ELIGIBLE_WORK
(blocker phase:branch-review) with the recovery "review package --role branch", stale advice: the real blocker was branch
coverage (the code report had no risk_confirmation). Now, when the package and records for the next review scope exist,
NO_ELIGIBLE_WORK names the coverage reason codes and its recovery redispatches the perspectives that need a new report.

`review coverage` keeps answering ok (a protected test pins that); the new `--require-complete` path refuses an incomplete
scope as REVIEW_COVERAGE_INCOMPLETE, a named stop the AUT-10 scorer classifies, with the same recovery."""
import copy
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/workflow/scripts'))
sys.path.insert(1, str(ROOT / 'tests'))  # the scripts directory stays at sys.path[0]
from test_refusal_recovery import assert_entry_parses  # noqa: E402
from workflow_lib.recovery import attach  # noqa: E402

CTX = {'root': '/control', 'run_id': 'r', 'argv': ['run', 'next', '--root', '/control', '--run-id', 'r',
                                                   '--operation-id', 'next-1']}


def walkthrough9():
    """Every item complete and item-reviewed; the branch package and its four reports recorded; the code report lacks
    risk_confirmation (recorded before 27j)."""
    from test_adversarial_reviews import AdversarialReviewTests
    from workflow_lib.adversarial_reviews import semantic_report_hash
    subject, item_package, item_reports = AdversarialReviewTests().fixture('item')
    branch, package, reports = AdversarialReviewTests().fixture('branch')
    subject['review_packages'].update(branch['review_packages'])
    subject['model_receipts'].update(branch['model_receipts'])
    code = next(r for r in reports if r['perspective'] == 'code')
    code.pop('risk_confirmation')
    subject['model_receipts'][code['model_invocation_id']]['review_report_hash'] = semantic_report_hash(code)
    subject['reviews'] = {'item': item_reports, 'branch': reports}
    for row in subject['items'].values():
        row['status'] = 'complete'
    subject['active_attempt'] = None
    return subject, package


class RunNext(unittest.TestCase):
    def test_no_eligible_work_names_the_coverage_blocker_and_redispatches_code(self):
        from workflow_lib.adversarial_reviews import review_coverage
        from workflow_lib.runs import no_eligible_work
        subject, package = walkthrough9()
        self.assertTrue(review_coverage(subject, 'item', 'W1')['complete'])
        self.assertIn('INDEPENDENT_BRANCH_RISK_CONFIRMATION_REQUIRED', review_coverage(subject, 'branch')['reason_codes'])
        error = no_eligible_work(subject)
        self.assertEqual(error.details['next_phase'], 'branch-review')
        coverage = error.details['coverage']
        self.assertIn('INDEPENDENT_BRANCH_RISK_CONFIRMATION_REQUIRED', coverage['reason_codes'])
        self.assertEqual(coverage['package_hash'], package['package_hash'])
        self.assertIn('coverage:INDEPENDENT_BRANCH_RISK_CONFIRMATION_REQUIRED', error.details['blocker_ids'])
        recovery = attach(error.code, error.details, CTX)['recovery']
        self.assertNotIn(['review', 'package'], [e['argv'][:2] for e in recovery])
        dispatch = [e for e in recovery if e['argv'][:2] == ['review', 'dispatch']]
        self.assertEqual([e['inputs']['--input']['perspective'] for e in dispatch], ['code'])
        self.assertEqual(dispatch[0]['inputs']['--input']['package_hash'], package['package_hash'])
        for entry in recovery:
            assert_entry_parses(self, entry)

    def test_a_package_with_no_report_yet_is_not_described_as_recorded(self):
        from workflow_lib.runs import no_eligible_work
        subject, _ = walkthrough9()
        subject['reviews'].pop('branch')  # round 1 (M5): the package exists, no branch report is recorded yet
        error = no_eligible_work(subject)
        recovery = attach(error.code, error.details, CTX)['recovery']
        dispatch = [e for e in recovery if e['argv'][:2] == ['review', 'dispatch']]
        self.assertEqual(len(dispatch), 4)
        self.assertNotIn('reports are recorded', dispatch[0]['note'])

    def test_without_a_package_the_advice_is_still_to_prepare_one(self):
        from workflow_lib.runs import no_eligible_work
        subject, _ = walkthrough9()
        subject['reviews'].pop('branch')
        subject['review_packages'] = {k: v for k, v in subject['review_packages'].items() if v.get('role') != 'branch'}
        error = no_eligible_work(subject)
        self.assertNotIn('coverage', error.details)
        recovery = attach(error.code, error.details, CTX)['recovery']
        self.assertEqual(recovery[-1]['argv'][:2], ['review', 'package'])


class CoverageRequireComplete(unittest.TestCase):
    def test_the_new_path_refuses_an_incomplete_scope_by_name(self):
        from workflow_lib.adversarial_reviews import require_complete_coverage
        from workflow_lib.store import WorkflowError
        subject, package = walkthrough9()
        with self.assertRaises(WorkflowError) as caught:
            require_complete_coverage(subject, 'branch', None)
        error = caught.exception
        self.assertEqual(error.code, 'REVIEW_COVERAGE_INCOMPLETE')
        self.assertIn('INDEPENDENT_BRANCH_RISK_CONFIRMATION_REQUIRED', error.details['reason_codes'])
        recovery = attach(error.code, error.details, {'root': '/control', 'run_id': 'r', 'argv': [
            'review', 'coverage', '--root', '/control', '--run-id', 'r', '--input', 'scope.json', '--require-complete']})['recovery']
        self.assertEqual(recovery[0]['argv'][:2], ['review', 'dispatch'])
        for entry in recovery:
            assert_entry_parses(self, entry)
        from workflow_lib.stop_taxonomy import classify_stop
        stop = {'run_id': 'r', 'reason_code': error.code, 'result': 'error', 'recovery': recovery,
                'argv': ['review', 'coverage', '--root', '/control', '--run-id', 'r', '--input', 'scope.json',
                         '--require-complete']}
        # Round 1 (M4): with no later success it is an unresolved named stop, which the AUT-10 scorer counts as a defect.
        self.assertEqual(classify_stop(stop, [])['class'], 'defect')

    def test_a_complete_scope_passes_and_the_parser_accepts_the_flag(self):
        import run as devflow_run
        from workflow_lib.adversarial_reviews import require_complete_coverage
        subject, _ = walkthrough9()
        self.assertTrue(require_complete_coverage(subject, 'item', 'W1')['complete'])
        parsed = devflow_run.build_parser().parse_args(['review', 'coverage', '--root', 'c', '--run-id', 'r', '--input',
                                                        's.json', '--require-complete'])
        self.assertTrue(parsed.require_complete)


if __name__ == '__main__':
    unittest.main()
