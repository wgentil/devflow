"""AUT-8 (task 27a round 1, E1): a reviewer report wrapped in exactly one code fence is the same report."""
import copy
import json
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/workflow/scripts'))
sys.path.insert(0, str(ROOT / 'tests'))
from workflow_lib.adversarial_reviews import seal_actual_report, semantic_report_hash
from workflow_lib.recovery import attach
from workflow_lib.review_authorizations import seal_acceptance_output
from workflow_lib.review_report_text import report_text
from workflow_lib.store import WorkflowError
import test_adversarial_reviews as base

REPORT = {'verdict': 'pass', 'findings': []}


class FenceExtraction(unittest.TestCase):
    def test_exactly_one_outer_fence_is_removed(self):
        raw = json.dumps(REPORT)
        self.assertEqual(report_text('```json\n' + raw + '\n```'), raw)
        self.assertEqual(report_text('```\n' + raw + '\n```\n'), raw)
        self.assertEqual(report_text(raw), raw)

    def test_a_fenced_report_seals_to_the_same_hash_as_the_raw_one(self):
        raw = json.dumps(REPORT)
        sealed = seal_actual_report(raw)
        self.assertEqual(sealed, semantic_report_hash(REPORT))
        self.assertEqual(seal_actual_report('```json\n' + raw + '\n```'), sealed)
        self.assertEqual(seal_actual_report('```json\n' + json.dumps({'review': REPORT}) + '\n```'), sealed)

    def test_a_fence_with_trailing_or_leading_prose_is_not_a_report(self):
        raw = json.dumps(REPORT)
        for text in ('```json\n' + raw + '\n```\nLet me know if you need more.', 'Here is the review:\n```json\n' + raw + '\n```',
                     '```json\n```json\n' + raw + '\n```\n```', raw + '\n```'):
            with self.subTest(text=text[:30]):
                self.assertIsNone(seal_actual_report(text))
                self.assertIsNone(seal_acceptance_output(text))

    def test_a_genuinely_different_report_has_a_different_hash(self):
        other = {'verdict': 'request-changes', 'findings': []}
        self.assertNotEqual(seal_actual_report('```json\n' + json.dumps(other) + '\n```'), seal_actual_report(json.dumps(REPORT)))


class RecordedReportRefusal(unittest.TestCase):
    def refuse(self, mutate):
        from workflow_lib.pr_reviews import record_pr_review
        fixture = base.AdversarialReviewTests('test_enveloped_sealed_pr_report_refuses_reviewer_human_decision_by_name')
        subject, package, reports = fixture.fixture('pr', envelope=True)
        code = next(r for r in reports if r['perspective'] == 'code')
        code.update(verdict='changes-requested', findings=[{'id': 'f1', 'severity': 'minor', 'path': 'test.py', 'line': 1,
            'reason': 'r', 'acceptance_condition': 'c', 'evidence_refs': ['e'], 'failure_scenario': 's', 'impact': 'i',
            'requested_correction': 'fix'}])
        subject['model_receipts'][code['model_invocation_id']]['review_report_hash'] = semantic_report_hash(code)
        mutate(code)
        with self.assertRaises(WorkflowError) as caught:
            record_pr_review(copy.deepcopy(subject), package['package_hash'], {'role': 'pr', 'actor_id': code['actor_id'],
                'invocation_ref': code['invocation_ref'], 'model_invocation_id': code['model_invocation_id'], 'tool_available': True}, code)
        return caught.exception

    def test_a_report_that_differs_names_the_redispatch_not_a_generic_retry(self):
        exc = self.refuse(lambda code: code['findings'][0].update(severity='info'))
        self.assertEqual(exc.code, 'ADVERSARIAL_REVIEW_BLOCKED')
        self.assertEqual((exc.details['reason'], exc.details['perspective']), ('REPORT_DIFFERS_FROM_OUTPUT', 'code'))
        attached = attach(exc.code, exc.details, {'root': '/c', 'run_id': 'r', 'argv': ['run', 'status', '--root', '/c', '--run-id', 'r']})
        self.assertTrue(attached['blocker_ids'])
        first = attached['recovery'][0]
        self.assertEqual(first['argv'][:2], ['review', 'dispatch'])
        self.assertEqual(first['inputs']['--input']['perspective'], 'code')
        self.assertIn('code perspective again', first['note'])


if __name__ == '__main__':
    unittest.main()
