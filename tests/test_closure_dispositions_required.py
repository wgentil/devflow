"""GitHub #19 (AUT-9, AUT-10): a re-review is told which corrected findings await closure and the exact
closure_dispositions entry, and a passing review that omits one is refused instead of silently leaving it open."""
import json
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/workflow/scripts'))
sys.path.insert(0, str(ROOT / 'tests'))
from workflow_lib.store import WorkflowError, read_state, transact
import test_nonmaterial_answer_contract as flows

FINDING = {'id': 'retention-defect', 'item_id': 'W1', 'mandatory': True, 'status': 'open', 'obligations': ['retention-rule']}


class ClosureFlow(flows.LiveSequence):
    """The enforced RED/GREEN flow with one open item finding the GREEN corrects. Inherits LiveSequence's helpers only."""

    for _name in [n for n in dir(flows.LiveSequence) if n.startswith('test_')]:
        locals()[_name] = None
    del _name

    def setUp(self):
        super().setUp()
        state = read_state(self.root)
        run = state['data']['runs']['run-1']
        run['unresolved_findings'] = [dict(FINDING)]
        transact(self.root, state['version'], 'finding', {'kind': 'fixture', 'payload': {'runs': {'run-1': run}}})

    def propose_fix(self, green_id):
        from workflow_lib.finding_closure import finding_hash
        run = read_state(self.root)['data']['runs']['run-1']
        self.enforcement('propose-fix', {'finding_id': FINDING['id'], 'source_identity': run['source_identity'],
                                         'proof_ids': [green_id], 'rationale': 'The retention value now meets the rule.',
                                         'finding_hash': finding_hash(run['unresolved_findings'][0])})

    def prepared(self, green_id):
        from workflow_lib.runs import record_result
        from workflow_lib.reviews import prepare_review
        state = read_state(self.root)
        run = state['data']['runs']['run-1']
        result = {'outcome': 'passed', 'verifier_proof_id': green_id}
        record_result(run, 'attempt-1', result)
        transact(self.root, state['version'], 'result', {'kind': 'run.result.recorded', 'payload': {
            'run_id': 'run-1', 'token': 'attempt-1', 'result': result, 'verified': True, 'verifier_proof_id': green_id}})
        state = read_state(self.root)
        run = state['data']['runs']['run-1']
        package = prepare_review(run, 'item', {'repo-1': {'location': str(self.repo), 'base': self.red['repository_head'],
                                                          'head': run['verification_proofs'][green_id]['repository_head']}},
                                 item_id='W1')
        transact(self.root, state['version'], 'package', {'kind': 'review.package.prepared', 'payload': {'run_id': 'run-1', 'package': package}})
        return package

    def report(self, package, green_id, closure=None):
        run = read_state(self.root)['data']['runs']['run-1']
        contract = run['verification_proofs'][green_id]['integrity']['contract']
        report = {'package_hash': package['package_hash'], 'verdict': 'pass', 'item_id': 'W1', 'findings': [],
                  'test_oracles': [{'item_id': 'W1', 'red_proof_id': self.red['id'], 'green_proof_id': green_id,
                                    'input_hashes': contract['input_hashes'], 'target_ids': ['test_target'],
                                    'authority_refs': ['spec:fixture-approved-spec#R1'],
                                    'clarification_binding': contract['clarification_binding'],
                                    'failure_relevance': 'The sixty-day value fails the independently specified thirty-day assertion.',
                                    'rationale': 'The reviewer inspects the unchanged assertion and the retained RED/GREEN reports.'}]}
        if closure is not None:
            report['closure_dispositions'] = closure
        return report

    def record(self, package, report):
        from workflow_lib.reviews import record_review
        state = read_state(self.root)
        run = state['data']['runs']['run-1']
        reviewer = {'role': 'item', 'actor_id': 'fixture-independent-reviewer', 'invocation_ref': 'fixture-review-call', 'tool_available': True}
        review = record_review(run, package['package_hash'], reviewer, report)
        transact(self.root, state['version'], 'review', {'kind': 'review.recorded', 'payload': {'run_id': 'run-1', 'review': review}})
        return review

    def resolved_entry(self, package, green_id):
        pending = package['closure_required'][0]
        return {'finding_id': pending['finding_id'], 'disposition': 'resolved', 'source_identity': package['source_identity'],
                'finding_hash': pending['finding_hash'], 'obligations': pending['obligations'], 'proof_ids': pending['proof_ids'],
                'proof_applicability': {proof: pending['obligations'] for proof in pending['proof_ids']}}

    def corrected(self):
        self.red_then_green()
        self.propose_fix(self.green['id'])
        return self.prepared(self.green['id'])

    def test_the_re_review_lists_the_pending_finding_and_the_entry_shape(self):
        package = self.corrected()
        from workflow_lib.finding_closure import finding_hash
        run = read_state(self.root)['data']['runs']['run-1']
        self.assertEqual(package['closure_required'], [{
            'finding_id': FINDING['id'], 'finding_hash': finding_hash(run['unresolved_findings'][0]),
            'obligations': ['retention-rule'], 'proof_ids': [self.green['id']], 'required_perspectives': []}])
        shape = package['closure_dispositions']  # the instruction travels with the package itself
        from workflow_lib.adversarial_reviews import report_contract
        self.assertEqual(report_contract()['closure_dispositions'], shape, 'and every perspective reads it in report_contract')
        for key in ('finding_id', 'disposition', 'source_identity', 'finding_hash', 'obligations', 'proof_ids', 'proof_applicability'):
            self.assertIn(key, json.dumps(shape['entry']))
        self.assertEqual(shape['dispositions'], ['resolved', 'unresolved'])
        self.assertIn('closure_required', shape['required_for'])

    def test_a_resolved_entry_in_the_re_review_closes_the_finding_through_the_real_paths(self):
        package = self.corrected()
        review = self.record(package, self.report(package, self.green['id'], [self.resolved_entry(package, self.green['id'])]))
        self.enforcement('close-finding', {'finding_id': FINDING['id'], 'review_id': review['review_id']})
        finding = read_state(self.root)['data']['runs']['run-1']['unresolved_findings'][0]
        self.assertEqual((finding['status'], finding['resolution']['review_id']), ('resolved', review['review_id']))

    def test_a_passing_re_review_that_omits_a_listed_finding_is_refused(self):
        package = self.corrected()
        from workflow_lib.reviews import ReviewReportInvalid
        with self.assertRaises(ReviewReportInvalid) as caught:
            self.record(package, self.report(package, self.green['id']))
        self.assertEqual(caught.exception.code, 'REVIEW_REPORT_INVALID')
        self.assertEqual(caught.exception.details['field'], 'closure_dispositions')
        self.assertEqual(caught.exception.details['expected']['finding_ids'], [FINDING['id']])
        from workflow_lib.recovery import attach
        argv = ['review', 'record', '--root', str(self.root), '--run-id', 'run-1', '--package-hash', package['package_hash'],
                '--actor-id', 'a', '--invocation-ref', 'r', '--report-json', '{}', '--tool-available']
        entry = attach('REVIEW_REPORT_INVALID', caught.exception.details, {'root': str(self.root), 'run_id': 'run-1', 'argv': argv})['recovery'][-1]
        self.assertEqual(entry['argv'][-2:], ['--report-json', '<report.json>'])
        self.assertIn(FINDING['id'], json.dumps(entry['inputs']))
        # An explicit unresolved entry is an answer too: the review records and the finding stays open.
        unresolved = {'finding_id': FINDING['id'], 'disposition': 'unresolved', 'reason': 'The rule is still violated.'}
        self.record(package, self.report(package, self.green['id'], [unresolved]))
        self.assertEqual(read_state(self.root)['data']['runs']['run-1']['unresolved_findings'][0]['status'], 'open')

    def test_a_finding_closed_since_the_package_was_prepared_is_no_longer_required(self):
        package = self.corrected()
        review = self.record(package, self.report(package, self.green['id'], [self.resolved_entry(package, self.green['id'])]))
        self.enforcement('close-finding', {'finding_id': FINDING['id'], 'review_id': review['review_id']})
        from workflow_lib.reviews import record_review
        run = read_state(self.root)['data']['runs']['run-1']
        renewed = record_review(run, package['package_hash'], {'role': 'item', 'actor_id': 'fixture-independent-reviewer',
                                'invocation_ref': 'fixture-renewed-call', 'tool_available': True},
                                self.report(package, self.green['id']))
        self.assertEqual(renewed['verdict'], 'pass')

    def test_a_first_review_with_no_pending_finding_is_unaffected(self):
        self.red_then_green()
        package = self.prepared(self.green['id'])
        self.assertNotIn('closure_required', package)
        self.record(package, self.report(package, self.green['id']))


if __name__ == '__main__':
    unittest.main()
