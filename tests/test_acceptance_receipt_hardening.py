"""GATE-2: a review-policy-v1 acceptance record needs its native model invocation receipt."""
import copy
import sys
import unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'skills/workflow/scripts'))
from workflow_lib.document_units import digest
from workflow_lib.store import WorkflowError


class HardeningTests(unittest.TestCase):
    def acceptance(self):
        from test_adversarial_reviews import AdversarialReviewTests
        from workflow_lib.adversarial_reviews import adversarial_bindings
        from workflow_lib.review_policy import review_version
        subject, _, _ = AdversarialReviewTests().fixture()
        self.assertEqual(review_version(subject), 1)
        self.assertFalse(subject.get('review_model_authorizations'))
        scope = {'role': 'acceptance'}
        package = {**scope, 'source_identity': subject['source_identity'],
                   'adversarial_bindings': adversarial_bindings(subject, scope)}
        package['package_hash'] = digest(package)
        subject['review_packages'][package['package_hash']] = package
        report = {**scope, 'package_hash': package['package_hash'], 'review_id': 'acceptance-review',
                  'actor_id': 'requirements-reviewer', 'invocation_ref': 'fixture:acceptance',
                  'verdict': 'block', 'findings': [], 'fresh': True,
                  'adversarial_bindings': copy.deepcopy(package['adversarial_bindings'])}
        return subject, package, report

    def test_v1_acceptance_requires_receipt(self):
        from workflow_lib.adversarial_reviews import validate_acceptance_review
        from workflow_lib.store import _apply_event, _empty
        cases = {'no model invocation id': None, 'unknown model invocation id': 'never-invoked'}
        for label, invocation in cases.items():
            subject, package, report = self.acceptance()
            if invocation is not None:
                report['model_invocation_id'] = invocation
            with self.subTest(case=label, path='validate_acceptance_review'):
                with self.assertRaises(WorkflowError) as caught:
                    validate_acceptance_review(subject, package, report)
                self.assertEqual(caught.exception.code, 'ADVERSARIAL_REVIEW_BLOCKED')
            with self.subTest(case=label, path='review.recorded reducer'):
                state = _empty()
                state['data']['runs'] = {subject['id']: subject}
                with self.assertRaises(WorkflowError) as caught:
                    _apply_event(state, {'kind': 'review.recorded',
                                         'payload': {'run_id': subject['id'], 'review': report}})
                self.assertEqual(caught.exception.code, 'ADVERSARIAL_REVIEW_BLOCKED')
                self.assertNotIn('acceptance', state['data']['runs'][subject['id']].get('reviews', {}))


if __name__ == '__main__':
    unittest.main()
