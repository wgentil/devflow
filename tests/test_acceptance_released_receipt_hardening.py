"""GATE-2 correction: a released-validated native acceptance on a review-policy-v1 run with no
authorization history is recorded through record_review and the review.recorded reducer."""
import copy
import sys
import unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'skills/workflow/scripts'))
from workflow_lib.document_units import digest
from workflow_lib.store import WorkflowError


class HardeningTests(unittest.TestCase):
    def released(self):
        from test_adversarial_reviews import AdversarialReviewTests
        from workflow_lib.adversarial_reviews import adversarial_bindings, expected_review_input_validation
        from workflow_lib.reviews import _canonical
        from workflow_lib.review_policy import review_version
        from workflow_lib.review_enforcement import review_bindings
        import hashlib
        subject, _, _ = AdversarialReviewTests().fixture()
        self.assertEqual(review_version(subject), 1)
        self.assertFalse(subject.get('review_model_authorizations'))
        subject.setdefault('native_invocations', {})
        scope = {'role': 'acceptance'}
        package = {**scope, 'source_identity': subject['source_identity'], 'repositories': {}, 'review_inputs': [],
                   'plan_hash': hashlib.sha256(_canonical(subject.get('plan', {})).encode()).hexdigest(),
                   'spec_hash': subject.get('plan', {}).get('spec_hash'),
                   'enforcement_bindings': review_bindings(subject, 'acceptance', None, live=True),
                   'adversarial_bindings': adversarial_bindings(subject, scope)}
        package['package_hash'] = digest(package)
        subject['review_packages'][package['package_hash']] = package
        report = {**scope, 'package_hash': package['package_hash'], 'verdict': 'block', 'findings': [],
                  'adversarial_bindings': copy.deepcopy(package['adversarial_bindings'])}
        selected = {'provider': 'openai', 'model': 'released-acceptance', 'effort': 'high'}
        receipt = {'invocation_id': 'released-acceptance-call', 'invocation_ref': 'fixture:released-acceptance',
                   'status': 'allow', 'dispatch': True, 'transport_completed': True, 'diagnostic': False,
                   'policy_revision': len(subject.get('model_overrides', [])), 'mode': 'strict',
                   'profile': 'deep-reasoning', 'capability_validated': True, 'validation_ref': 'fixture:released-mapping',
                   'resolved': dict(selected), 'observed': dict(selected), 'observation_source': 'host-invocation-metadata',
                   'output_ref': 'fixture:released-output',
                   'scope': {'role': 'acceptance-reviewer', 'actor_id': 'released-acceptance-reviewer',
                             'package_hash': package['package_hash']},
                   'review_input_validation': {key: expected_review_input_validation(package) for key in ('before', 'after')}}
        subject['model_receipts'][receipt['invocation_id']] = receipt
        subject['native_invocations'][receipt['invocation_id']] = {
            'status': 'completed', 'scope': copy.deepcopy(receipt['scope']), 'decision': copy.deepcopy(receipt),
            'result': {key: copy.deepcopy(receipt.get(key)) for key in
                       ('observed', 'observation_source', 'invocation_ref', 'output_ref', 'review_input_validation', 'review_report_hash')}}
        reviewer = {'role': 'acceptance', 'actor_id': 'released-acceptance-reviewer', 'invocation_ref': receipt['invocation_ref'],
                    'model_invocation_id': receipt['invocation_id'], 'tool_available': True}
        return subject, package, report, reviewer

    def test_v1_released_acceptance_without_authorization_records(self):
        from workflow_lib.reviews import record_review
        from workflow_lib.store import _apply_event, _empty
        subject, package, report, reviewer = self.released()
        try:
            review = record_review(subject, package['package_hash'], reviewer, report)
        except (WorkflowError, ValueError) as exc:
            self.fail('A released-validated v1 acceptance without authorization history was refused by record_review: '
                      + str(getattr(exc, 'code', type(exc).__name__)) + ': ' + str(exc))
        self.assertEqual(review['model_invocation_id'], 'released-acceptance-call')
        state = _empty()
        state['data']['runs'] = {subject['id']: subject}
        try:
            _apply_event(state, {'kind': 'review.recorded', 'payload': {'run_id': subject['id'], 'review': review}})
        except (WorkflowError, ValueError) as exc:
            self.fail('The review.recorded reducer refused the admitted released acceptance: '
                      + str(getattr(exc, 'code', type(exc).__name__)) + ': ' + str(exc))
        recorded = state['data']['runs'][subject['id']]['reviews']['acceptance']
        self.assertEqual([row['review_id'] for row in recorded], [review['review_id']])
        # The receipt must still bind this review: another actor or invocation is refused.
        for field, value in (('actor_id', 'someone-else'), ('invocation_ref', 'fixture:other-invocation')):
            with self.subTest(mismatch=field):
                other_subject, other_package, other_report, other_reviewer = self.released()
                other_reviewer[field] = value
                with self.assertRaises((WorkflowError, ValueError)):
                    record_review(other_subject, other_package['package_hash'], other_reviewer, other_report)


if __name__ == '__main__':
    unittest.main()
