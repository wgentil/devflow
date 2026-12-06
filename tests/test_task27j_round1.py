"""Task 27j fix round 1.

C1: `require_gate_fields` runs only when a review is first recorded. The store re-runs `record_pr_review` when it applies
or replays a PR `review.recorded` event, so a pre-27j PR code review without risk_confirmation must still apply and
replay, and the control root must stay readable.

I1: the exemption end to end through the real record path: a recorded accept-without-red decision, the package DevFlow
prepares listing it, a test review recorded through `record_review` and the store reducer, and the report disclosing the
behavior as accepted without RED.

I2: a PR code report refused for risk_confirmation recovers through the correction_of redispatch, which DevFlow can
revalidate for a PR binding.

I3: the git and repository failures `run accept` can reach through `prepare_review` and `git_paths` are named."""
import copy
import json
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/workflow/scripts'))
sys.path.insert(1, str(ROOT / 'tests'))  # the scripts directory stays at sys.path[0]
from test_refusal_recovery import assert_entry_parses  # noqa: E402
from workflow_lib.recovery import attach  # noqa: E402
from workflow_lib.store import WorkflowError, read_state, transact  # noqa: E402


def old_pr_code_review():
    """A PR package as pr_reviews prepares it (with review_requirements), and a passing code review recorded before 27j:
    no risk_confirmation."""
    from test_adversarial_reviews import AdversarialReviewTests
    from workflow_lib import adversarial_reviews as api
    from workflow_lib.pr_reviews import record_pr_review
    subject, package, reports = AdversarialReviewTests().fixture('pr', envelope=True)
    code = next(r for r in reports if r['perspective'] == 'code')
    # The package as pr_reviews prepares it carries review_requirements; the receipt and report bind that package.
    package = subject['review_packages'][package['package_hash']]
    package['review_requirements'] = api.assessment(subject, api.logical_scope('pr', None))
    code['review_input_ref'] = api.review_input_id(package)
    receipt = subject['model_receipts'][code['model_invocation_id']]
    fact = api.expected_review_input_validation(package)
    receipt['review_input_validation'] = {'before': fact, 'after': fact}
    refused = {k: v for k, v in code.items() if k != 'risk_confirmation'}  # what the reviewer returned before 27j
    receipt['review_report_hash'] = api.semantic_report_hash(refused)
    pristine = copy.deepcopy(subject)
    old = record_pr_review(subject, package['package_hash'], {  # recorded as pre-27j `review record` did: no gate check
        'role': 'pr', 'actor_id': code['actor_id'], 'invocation_ref': code['invocation_ref'],
        'model_invocation_id': code['model_invocation_id'], 'tool_available': True}, refused)
    pristine['id'] = 'r'
    return pristine, package, code, old


class PrReplay(unittest.TestCase):
    def test_a_pre_27j_pr_code_review_applies_and_replays(self):
        from workflow_lib.store import _apply_event, _empty
        run, _, _, old = old_pr_code_review()
        for replay in (False, True):
            with self.subTest(replay=replay):
                state = _empty()
                state['data']['runs'] = {'r': copy.deepcopy(run)}
                _apply_event(state, {'kind': 'review.recorded', 'payload': {'run_id': 'r', 'review': old}}, replay=replay)
                self.assertEqual(state['data']['runs']['r']['reviews']['pr'][-1]['review_id'], old['review_id'])

    def test_the_control_root_stays_readable(self):
        import tempfile
        run, _, _, old = old_pr_code_review()
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / 'control'
            transact(root, 0, 'fixture', {'kind': 'fixture', 'payload': {'runs': {'r': run}}})
            transact(root, 1, 'old-pr-review', {'kind': 'review.recorded', 'payload': {'run_id': 'r', 'review': old}})
            self.assertEqual(read_state(root)['data']['runs']['r']['reviews']['pr'][-1]['review_id'], old['review_id'])

    def test_a_fresh_pr_record_still_refuses_it(self):
        from workflow_lib.pr_reviews import record_pr_review
        run, package, code, _ = old_pr_code_review()
        report = {k: v for k, v in code.items() if k != 'risk_confirmation'}
        with self.assertRaises(WorkflowError) as caught:
            record_pr_review(run, package['package_hash'], {'role': 'pr', 'actor_id': code['actor_id'],
                             'invocation_ref': code['invocation_ref'], 'model_invocation_id': code['model_invocation_id'],
                             'tool_available': True}, report, fresh=True)
        self.assertEqual((caught.exception.code, caught.exception.details.get('reason')),
                         ('REVIEW_REPORT_INVALID', 'RISK_CONFIRMATION_REQUIRED'))


class PrCorrection(unittest.TestCase):
    def test_a_pr_risk_confirmation_refusal_gets_devflows_correction_note_and_the_corrected_report_records(self):
        from workflow_lib.pr_reviews import record_pr_review
        from workflow_lib.reviewer_briefs import correction_note
        run, package, code, _ = old_pr_code_review()
        refused = {k: v for k, v in code.items() if k != 'risk_confirmation'}
        binding = {'role': 'pr-reviewer', 'perspective': 'code', 'package_hash': package['package_hash']}
        with patch('workflow_lib.review_report_text.receipt_report', return_value=refused):
            result = correction_note(Path('/control'), run, binding, code['model_invocation_id'])
        self.assertEqual((result['record']['field'], result['record']['reason_code']),
                         ('risk_confirmation', 'REVIEW_REPORT_INVALID'))
        self.assertIn(run['review_packages'][package['package_hash']]['review_requirements']['assessment_hash'],
                      result['note'])
        # The redispatch's receipt seals the corrected report (the fixture reuses the invocation's identity).
        from workflow_lib.adversarial_reviews import semantic_report_hash
        run['model_receipts'][code['model_invocation_id']]['review_report_hash'] = semantic_report_hash(code)
        recorded = record_pr_review(run, package['package_hash'], {
            'role': 'pr', 'actor_id': code['actor_id'], 'invocation_ref': code['invocation_ref'],
            'model_invocation_id': code['model_invocation_id'], 'tool_available': True}, code, fresh=True)
        self.assertEqual(recorded['risk_confirmation'], code['risk_confirmation'])


class ExemptionThroughRecord(unittest.TestCase):
    """The real record path: RED, fix, GREEN and result of W1 in a git repository; a current implementation contract (B1
    proven by the RED, B2 not); the person's `run approve` accept-without-red for B2; `prepare_review`; a test reviewer
    receipt; `record_review`; the store's review.recorded reducer; and the journal disclosure."""

    def setUp(self):
        import test_reviewer_requested_lineage as lineage
        from test_task27i_red_coverage import approve
        from workflow_lib.implementation_contracts import record_implementation_contract
        from workflow_lib.review_policy import new_review_policy
        h = self.h = lineage.RequestedLineage('test_the_t1_shape_end_to_end')
        h.setUp()
        self.addCleanup(h.doCleanups)
        state = read_state(h.root)
        run = state['data']['runs']['run-1']
        run['plan']['work_items'][0]['verification_target_ids'] = ['test_target', 'test_neighbour']
        transact(h.root, state['version'], 'targets', {'kind': 'fixture', 'payload': {'runs': {'run-1': run}}})
        self.red = h.red = h.capture('attempt-1', 'RED', ('test_target.py',), ('test_target', 'test_neighbour'))
        (h.repo / 'value.txt').write_text('30')
        h.git('commit', '-qam', 'fix')
        self.green = h.capture('attempt-1', 'GREEN', ('test_target.py',), ('test_target', 'test_neighbour'))
        h.result('attempt-1', self.green['id'])
        state = read_state(h.root)
        run = state['data']['runs']['run-1']
        run['review_policy'] = new_review_policy()
        run = record_implementation_contract(run, {
            'scope': {'role': 'item', 'item_id': 'W1'}, 'source_identity': run['source_identity'],
            'behaviors': [{'id': b, 'text': 'Behavior ' + b + '.', 'target_ids': [t],
                           'authority_refs': ['spec:fixture-approved-spec#R1']}
                          for b, t in (('B1', 'test_target'), ('B2', 'test_neighbour'))],
            'invariants': [], 'interfaces': [], 'non_goals': [],
            'neighboring_disposition': {'applicability': 'not-applicable', 'reason': 'Isolated fixture.',
                                        'evidence_refs': ['fixture:scope']}})
        transact(h.root, state['version'], 'contract', {'kind': 'fixture', 'payload': {'runs': {'run-1': run}}})
        code, result = approve(h, 'B2', 'accept-without-red', ['test_neighbour'])
        self.assertEqual(code, 0, result)
        self.package = h.package(self.green['id'])

    def report(self, exempt=True):
        """What a test reviewer following the package writes: B1 with its RED, B2 citing the listed approval key."""
        from workflow_lib.adversarial_reviews import review_input_id
        package = self.package
        listed = package['red_exemptions']['W1']['B2']
        b2 = {'id': 'B2', 'authority_refs': ['spec:fixture-approved-spec#R1'], 'oracle_kind': 'approved-rule',
              'oracle_rationale': 'Stated in the approved specification.',
              'assertions': [{'target_id': t, 'input_path': 'test_target.py', 'assertion_ref': 'test_target.py:2'}
                             for t in listed['target_ids']], 'incorrect_behaviors': []}
        if exempt:
            b2['red_exemption'] = listed['approval_key']
        return {'package_hash': package['package_hash'], 'item_id': 'W1', 'perspective': 'test', 'verdict': 'pass',
                'findings': [], 'review_input_ref': review_input_id(package),
                'reviewed_inputs': copy.deepcopy(package['review_inputs']),
                'test_oracles': [{**row, 'failure_relevance': 'The thirty-day assertion fails at sixty.',
                                  'rationale': 'The approved rule supplies the value.'} for row in package['oracle_expectations']],
                'test_quality': {'contract_binding': package['adversarial_bindings']['inputs']['contract_hash'],
                                 'limitations': [], 'behaviors': [
                                     {'id': 'B1', 'authority_refs': ['spec:fixture-approved-spec#R1'],
                                      'oracle_kind': 'approved-rule', 'oracle_rationale': 'Stated in the approved specification.',
                                      'assertions': [{'target_id': 'test_target', 'input_path': 'test_target.py',
                                                      'assertion_ref': 'test_target.py:1'}],
                                      'incorrect_behaviors': [{'text': 'Sixty days.', 'failure_relevance': 'Exact equality.',
                                                               'red_proof_id': self.red['id'], 'green_proof_id': self.green['id'],
                                                               'target_ids': ['test_target']}]}, b2]}}

    def record(self, report, invocation):
        """A test reviewer receipt sealing ``report`` (as a dispatch writes one), then `record_review` and the reducer."""
        from workflow_lib.adversarial_reviews import semantic_report_hash, expected_review_input_validation
        from workflow_lib.review_dispatch import specialist_scope
        from workflow_lib.reviews import record_review
        state = read_state(self.h.root)
        run = state['data']['runs']['run-1']
        run.setdefault('model_receipts', {})
        binding = {'role': 'item-reviewer', 'perspective': 'test', 'item_id': 'W1'}
        selected = {'provider': 'openai', 'model': 'fixture-eligible', 'effort': 'high'}
        fact = expected_review_input_validation(self.package)
        run.setdefault('model_receipts', {})[invocation] = {
            'invocation_id': invocation, 'invocation_ref': 'fixture:' + invocation, 'policy_revision': 0,
            'review_sequence': len(run['model_receipts']) + 1, 'status': 'allow', 'dispatch': True, 'diagnostic': False,
            'scope': {**binding, 'actor_id': 'fixture-test-reviewer', 'package_hash': self.package['package_hash'],
                      'review_scope': specialist_scope(run, binding)},
            'profile': 'deep-reasoning', 'capability_validated': True, 'validation_ref': 'fixture:validation',
            'resolved': selected, 'observed': dict(selected), 'observation_source': 'host-invocation-metadata',
            'review_input_validation': {'before': fact, 'after': fact}, 'review_report_hash': semantic_report_hash(report)}
        transact(self.h.root, state['version'], 'receipt-' + invocation, {'kind': 'fixture', 'payload': {'runs': {'run-1': run}}})
        state = read_state(self.h.root)
        review = record_review(state['data']['runs']['run-1'], self.package['package_hash'], {
            'role': 'item', 'actor_id': 'fixture-test-reviewer', 'invocation_ref': 'fixture:' + invocation,
            'tool_available': True, 'model_invocation_id': invocation, 'perspective': 'test'}, report)
        transact(self.h.root, state['version'], 'review-' + invocation,
                 {'kind': 'review.recorded', 'payload': {'run_id': 'run-1', 'review': review}})
        return review

    def disclosures(self):
        from workflow_lib.stop_taxonomy import journal_records
        return [r.get('disclosure') for r in journal_records(self.h.root, 'run-1') if r['kind'] == 'red-evidence-decision']

    def test_the_package_lists_the_exemption_and_the_recorded_review_discloses_accepted_without_red(self):
        self.assertEqual(self.package['red_exemptions']['W1']['B2']['target_ids'], ['test_neighbour'])
        self.assertIn('red-evidence decision recorded, not applied', self.disclosures()[0])
        review = self.record(self.report(), 'test-1')
        self.assertEqual(review['test_quality']['behaviors'][1]['red_exemption'],
                         self.package['red_exemptions']['W1']['B2']['approval_key'])
        self.assertEqual(self.disclosures(), ['accepted without RED: behavior B2 of W1 (targets test_neighbour)'])

    def test_a_report_leaving_the_exemption_out_is_refused_at_record(self):
        with self.assertRaises(WorkflowError) as caught:
            self.record(self.report(exempt=False), 'test-1')
        self.assertEqual((caught.exception.code, caught.exception.details.get('reason'),
                          caught.exception.details.get('field')),
                         ('REVIEW_REPORT_INVALID', 'RED_EXEMPTION_REQUIRED', 'test_quality.behaviors[B2].red_exemption'))
        self.assertIn('not applied', self.disclosures()[0])


class AcceptRepository(unittest.TestCase):
    """`run accept` reaches git through prepare_review and git_paths; a failure there is named, not REQUEST_REJECTED."""

    def accept(self, failure):
        from test_task27j_accept import accept
        package = {'role': 'acceptance', 'package_hash': 'pkg', 'repositories': {'repo': {'location': '/repo',
                   'base': 'b', 'head': 'h'}}, 'prior_findings': []}
        run_reviews = {'acceptance': [{'package_hash': 'pkg', 'verdict': 'pass', 'fresh': True}]}
        with patch('workflow_lib.reviews.prepare_review', side_effect=failure), \
                patch('workflow_lib.review_evidence.verify_review_evidence'), \
                patch('workflow_lib.stored_records.require_package', return_value=package), \
                patch('test_task27j_accept.RUN', {**__import__('test_task27j_accept').RUN, 'reviews': run_reviews,
                                                  'unresolved_findings': []}):
            return accept({'stage': 'acceptance', 'blocking_findings': [], 'unverified_items': []})

    def test_each_reachable_failure_is_named_with_a_recovery(self):
        for name, failure in (
                ('git failed', ValueError('git rev-parse HEAD failed: not a git repository')),
                ('untracked escape', ValueError('untracked review input escapes the repository')),
                ('pathname', ValueError('Git pathname output lacks NUL terminator')),
                ('git exit', subprocess.CalledProcessError(128, ['git', 'diff'])),
                ('git timeout', subprocess.TimeoutExpired(['git', 'ls-files'], 10))):
            with self.subTest(name=name):
                with self.assertRaises(WorkflowError) as caught:
                    self.accept(failure)
                error = caught.exception
                self.assertEqual(error.code, 'ACCEPTANCE_REPOSITORY_UNREADABLE')
                self.assertIsInstance(error, ValueError)
                recovery = attach(error.code, error.details, {'root': '/control', 'run_id': 'run', 'argv': [
                    'run', 'accept', '--root', '/control', '--run-id', 'run', '--report-json', '<r>', '--repositories-json',
                    '<p>', '--operation-id', 'accept-1']})['recovery']
                self.assertTrue(recovery)
                for entry in recovery:
                    assert_entry_parses(self, entry)


if __name__ == '__main__':
    unittest.main()
