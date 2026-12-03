"""Task 27c round 1, I2 (ruling AT1) and M2: an acceptance finding closes only through a later acceptance review on the
current source that returns `resolved` for it, or a recorded human decision. Branch and item reviews never close it.
A reused finding ID for a different finding is refused naming the ID and telling the reviewer to use a new one.

Recorded through `record_review` and the `review.recorded` reducer (the library path of `review record`)."""
import copy
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'skills/workflow/scripts'))
import test_acceptance_released_receipt_hardening as released_fixture  # noqa: E402
from workflow_lib.document_units import digest  # noqa: E402
from workflow_lib.store import WorkflowError, _apply_event, _empty  # noqa: E402

ACC = {'id': 'ACC-1', 'severity': 'important', 'path': 'test.py', 'line': 1, 'evidence_refs': ['package:x'],
       'failure_scenario': 'Root discovery was never run.', 'impact': 'R1 is unproven.',
       'requested_correction': 'Prove discovery from the root.'}


class AcceptanceFindingClosure(unittest.TestCase):
    def setUp(self):
        fixture = released_fixture.HardeningTests()
        self.subject, self.package, self.report, self.reviewer = fixture.released()
        self.state = _empty()
        self.state['data']['runs'] = {self.subject['id']: self.subject}

    @property
    def current(self):
        return self.state['data']['runs'][self.subject['id']]

    def record(self, verdict, findings, invocation, extra=None):
        """A new acceptance package (with closure_required as prepare_review lists it), a receipt and the record."""
        from workflow_lib.reviews import record_review, closure_pending
        from workflow_lib.adversarial_reviews import adversarial_bindings, expected_review_input_validation
        run = self.current
        package = copy.deepcopy(self.package)
        package.pop('package_hash')
        package['adversarial_bindings'] = adversarial_bindings(run, {'role': 'acceptance'})
        pending = closure_pending(run, 'acceptance')
        if pending:
            package['closure_required'] = pending
        package['nonce'] = invocation
        package['package_hash'] = digest(package)
        run['review_packages'][package['package_hash']] = package
        receipt = copy.deepcopy(run['model_receipts']['released-acceptance-call'])
        receipt.update(invocation_id=invocation, invocation_ref='fixture:' + invocation)
        receipt['scope']['package_hash'] = package['package_hash']
        receipt['review_input_validation'] = {key: expected_review_input_validation(package) for key in ('before', 'after')}
        report = {**copy.deepcopy(self.report), 'package_hash': package['package_hash'], 'verdict': verdict,
                  'findings': copy.deepcopy(findings), 'adversarial_bindings': copy.deepcopy(package['adversarial_bindings']),
                  **(extra(package) if extra else {})}
        from workflow_lib.adversarial_reviews import semantic_report_hash
        receipt['review_report_hash'] = semantic_report_hash(report)  # the sealed actual output
        run['model_receipts'][invocation] = receipt
        run['native_invocations'][invocation] = {
            'status': 'completed', 'scope': copy.deepcopy(receipt['scope']), 'decision': copy.deepcopy(receipt),
            'result': {key: copy.deepcopy(receipt.get(key)) for key in
                       ('observed', 'observation_source', 'invocation_ref', 'output_ref', 'review_input_validation', 'review_report_hash')}}
        reviewer = {**self.reviewer, 'invocation_ref': receipt['invocation_ref'], 'model_invocation_id': invocation}
        review = record_review(run, package['package_hash'], reviewer, report)
        _apply_event(self.state, {'kind': 'review.recorded', 'payload': {'run_id': run['id'], 'review': review}})
        return review, package

    def correct(self):
        from workflow_lib.finding_closure import propose_correction
        run = self.current
        updated = propose_correction(run, {'finding_id': 'ACC-1', 'source_identity': run['source_identity'], 'proof_ids': [],
                                           'rationale': 'Discovery now runs from the root.'})
        self.state['data']['runs'][run['id']] = updated

    def close(self, review_id):
        from workflow_lib.enforcement_events import apply_enforcement
        run = self.current
        updated = apply_enforcement(run, 'close-finding', {'finding_id': 'ACC-1', 'review_id': review_id})
        self.state['data']['runs'][run['id']] = updated

    def acc_status(self):
        return next(f for f in self.current['unresolved_findings'] if f['id'] == 'ACC-1')['status']

    def test_an_acceptance_re_review_closes_its_finding(self):
        self.record('request-changes', [ACC], 'acc-1')
        self.assertEqual(self.acc_status(), 'open')
        from workflow_lib.gates import gate_status
        self.assertIn('ACC-1', gate_status(self.current, live=False)['blocking_findings'])
        self.correct()
        from workflow_lib.finding_closure import finding_hash
        finding = next(f for f in self.current['unresolved_findings'] if f['id'] == 'ACC-1')
        review, package = self.record('pass', [], 'acc-2', lambda package: {'closure_dispositions': [{
            'finding_id': 'ACC-1', 'disposition': 'resolved', 'source_identity': self.current['source_identity'],
            'finding_hash': finding_hash(finding), 'obligations': ['ACC-1'], 'proof_ids': [],
            'execution_inapplicable': {'reason': 'The correction is a discovery setting, checked in the package.',
                                       'evidence_refs': ['package:' + package['package_hash']]}}]})
        self.assertEqual([row['finding_id'] for row in package['closure_required']], ['ACC-1'])
        self.close(review['review_id'])
        self.assertEqual(self.acc_status(), 'resolved')
        self.assertEqual(gate_status(self.current, live=False)['blocking_findings'], [])

    def test_a_branch_review_cannot_close_it(self):
        from workflow_lib.reviews import closure_pending
        self.record('request-changes', [ACC], 'acc-1')
        self.correct()
        self.assertEqual(closure_pending(self.current, 'branch'), [], 'a branch package never lists an acceptance finding')
        self.assertEqual(closure_pending(self.current, 'item', 'W1'), [])
        from workflow_lib.finding_closure import finding_hash
        finding = next(f for f in self.current['unresolved_findings'] if f['id'] == 'ACC-1')
        branch = {'review_id': 'branch-sec', 'role': 'branch', 'perspective': 'security', 'actor_id': 'b', 'invocation_ref': 'x',
                  'verdict': 'pass', 'package_hash': self.package['package_hash'],
                  'closure_dispositions': [{'finding_id': 'ACC-1', 'disposition': 'resolved', 'source_identity': self.current['source_identity'],
                                            'finding_hash': finding_hash(finding), 'obligations': ['ACC-1'], 'proof_ids': []}]}
        self.current['reviews'].setdefault('branch', []).append(branch)
        with self.assertRaises(WorkflowError) as raised:
            self.close('branch-sec')
        self.assertIn('acceptance', str(raised.exception))
        self.assertEqual(self.acc_status(), 'open')

    def test_a_reused_id_for_another_finding_is_refused_naming_it(self):
        self.record('request-changes', [ACC], 'acc-1')
        other = {**ACC, 'failure_scenario': 'A different gap.'}
        with self.assertRaises(WorkflowError) as raised:
            self.record('request-changes', [other], 'acc-2')
        exc = raised.exception
        self.assertEqual(exc.details.get('finding_id'), 'ACC-1')
        from workflow_lib.recovery import attach
        steps = attach(exc.code, exc.details, {'root': '/c', 'run_id': self.current['id'],
                                               'argv': ['review', 'record', '--root', '/c']})['recovery']
        self.assertEqual(steps[0]['argv'][:2], ['review', 'dispatch'])
        self.assertIn('new', str(steps[0]['inputs']).lower())
        self.assertIn('ACC-1', str(steps[0]))

    def test_an_acceptance_finding_with_a_missing_field_is_named(self):
        broken = {k: v for k, v in ACC.items() if k != 'failure_scenario'}
        with self.assertRaises(WorkflowError) as raised:
            self.record('request-changes', [broken], 'acc-1')
        self.assertEqual(raised.exception.details.get('field'), 'findings[0].failure_scenario')
        self.assertTrue(raised.exception.details.get('rule'))


if __name__ == '__main__':
    unittest.main()
