"""Round 2, ruling AP1 (task 27b F5): a reviewer-requested test in a retried, test-only attempt needs no RED of its own.

walkthrough2's T-1: the test review found that no test uses a digit. The code already handles digits, so a new digit test
passes at once and can never fail first. In the retried attempt a GREEN may pair with the RED of the prior passed attempt
only under the lineage rule (requested_lineage); every other GREEN keeps RED-before-GREEN."""
import json
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/workflow/scripts'))
sys.path.insert(0, str(ROOT / 'tests'))
from workflow_lib.store import WorkflowError, read_state, transact
import test_evidence

LOCKED = """import json
from pathlib import Path
outcome='passed';phase=None
try: assert Path('value.txt').read_text() == '30'
except AssertionError: outcome='failed';phase='test-assertion'
print(json.dumps({'schema':'devflow-test-report-v2','tests':[{'id':'test_target','outcome':outcome,'failure_phase':phase},
    {'id':'test_neighbour','outcome':'passed','failure_phase':None}]}))
raise SystemExit(0 if outcome=='passed' else 1)
"""
RUNNER = """import json, subprocess, sys
from pathlib import Path
tests = []
for path in sys.argv[1:]:
    done = subprocess.run([sys.executable, str(path)], capture_output=True, text=True)
    tests += json.loads(done.stdout)['tests']
print(json.dumps({'schema': 'devflow-test-report-v2', 'tests': tests}))
raise SystemExit(1 if any(t['outcome'] != 'passed' for t in tests) else 0)
"""
DIGITS = """import json
from pathlib import Path
ok = Path('value.txt').read_text() == '%s'
print(json.dumps({'schema':'devflow-test-report-v2','tests':[{'id':'test_digits','outcome':'passed' if ok else 'failed',
    'failure_phase':None if ok else 'test-assertion'}]}))
raise SystemExit(0 if ok else 1)
"""
FINDING = 'T-1'


class RequestedLineage(unittest.TestCase):
    def setUp(self):
        self.f = test_evidence.EvidenceTests()
        self.f.setUp()
        self.addCleanup(self.f.tearDown)
        self.root, self.repo = self.f.root, self.f.repo
        for name, text in (('test_target.py', LOCKED), ('run_tests.py', RUNNER), ('value.txt', '60')):
            (self.repo / name).write_text(text)
        self.git('add', '.')
        self.git('commit', '-qm', 'approved fixture oracle')
        state = read_state(self.root)
        run = state['data']['runs']['run-1']
        run['enforcement'] = {'protocol': 'devflow.python-enforcement/v1', 'policy_version': 1}
        run['actors'] = {'implementer': 'fixture-author'}
        run['status'] = 'active'
        run['repositories'] = state['data']['repositories']
        from workflow_lib.protected_changes import snapshot_protected
        inventory = {'paths': ['test_target.py'], 'governing_digest': 'fixture-governing'}
        run['governing_digest'] = 'fixture-governing'
        run['protected_inventories'] = {'repo-1': {'inventory': inventory, 'baseline': snapshot_protected(self.repo, inventory)}}
        run['items']['W1'].update(status='pending', attempts=[dict(run['active_attempt'])])
        run['plan']['spec_hash'] = 'fixture-approved-spec'
        run['spec_approval'] = {'content_hash': 'fixture-approved-spec'}
        run['plan']['work_items'][0].update(verification_inputs=['test_target.py'], verification_target_ids=['test_target'],
                                            requirement_ids=['R1'])
        transact(self.root, state['version'], 'enforce', {'kind': 'fixture', 'payload': {'runs': {'run-1': run}}})
        self.argv = [sys.executable, 'run_tests.py']
        self.ops = 0

    # -- helpers --------------------------------------------------------------------------------------------------
    def git(self, *args):
        subprocess.run(['git', *args], cwd=self.repo, check=True)

    def run_state(self):
        return read_state(self.root)['data']['runs']['run-1']

    def capture(self, token, phase, paths=('test_target.py',), targets=('test_target',)):
        from workflow_lib.evidence import capture_evidence
        return capture_evidence(self.root, 'run-1', token, phase, self.argv + list(paths), list(paths), list(targets), 20)

    def first_attempt(self):
        """attempt-1: RED, the fix, GREEN and a passing result; then a recorded review."""
        self.red = self.capture('attempt-1', 'RED')
        (self.repo / 'value.txt').write_text('30')
        self.git('commit', '-qam', 'fix retention\n\nWork-Item: W1')
        self.green = self.capture('attempt-1', 'GREEN')
        self.result('attempt-1', self.green['id'])
        package = self.package(self.green['id'])
        self.review = self.record(package, self.report(package, self.red['id'], self.green['id'], ['test_target']))

    def result(self, token, green_id):
        from workflow_lib.runs import record_result
        state = read_state(self.root)
        outcome = {'outcome': 'passed', 'verifier_proof_id': green_id}
        record_result(state['data']['runs']['run-1'], token, outcome)
        transact(self.root, state['version'], 'result-' + token, {'kind': 'run.result.recorded', 'payload': {
            'run_id': 'run-1', 'token': token, 'result': outcome, 'verified': True, 'verifier_proof_id': green_id}})

    def package(self, green_id):
        from workflow_lib.reviews import prepare_review
        state = read_state(self.root)
        run = state['data']['runs']['run-1']
        package = prepare_review(run, 'item', {'repo-1': {'location': str(self.repo), 'base': self.red['repository_head'],
                                                          'head': run['verification_proofs'][green_id]['repository_head']}},
                                 item_id='W1')
        self.ops += 1
        transact(self.root, state['version'], 'package-%d' % self.ops, {'kind': 'review.package.prepared',
                                                                        'payload': {'run_id': 'run-1', 'package': package}})
        return package

    def report(self, package, red_id, green_id, targets, closure=None):
        contract = self.run_state()['verification_proofs'][green_id]['integrity']['contract']
        report = {'package_hash': package['package_hash'], 'verdict': 'pass', 'item_id': 'W1', 'findings': [],
                  'test_oracles': [{'item_id': 'W1', 'red_proof_id': red_id, 'green_proof_id': green_id,
                                    'input_hashes': contract['input_hashes'], 'target_ids': targets,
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
        self.ops += 1
        reviewer = {'role': 'item', 'actor_id': 'fixture-independent-reviewer', 'invocation_ref': 'fixture-call-%d' % self.ops,
                    'tool_available': True}
        review = record_review(state['data']['runs']['run-1'], package['package_hash'], reviewer, report)
        transact(self.root, state['version'], 'review-%d' % self.ops, {'kind': 'review.recorded', 'payload': {'run_id': 'run-1', 'review': review}})
        return review

    def raise_finding(self, **overrides):
        """The test review's T-1, as recorded from that review (provenance names it), and the item reopened."""
        state = read_state(self.root)
        run = state['data']['runs']['run-1']
        finding = {'id': FINDING, 'item_id': 'W1', 'status': 'open', 'mandatory': True, 'severity': 'important',
                   'obligations': ['digits-kept'],
                   'provenance': {'review_id': self.review['review_id'], 'perspective': 'test', 'role': 'item'}, **overrides}
        run['unresolved_findings'] = [finding]
        run['items']['W1']['status'] = 'pending'
        transact(self.root, state['version'], 'finding-' + str(finding['id']), {'kind': 'fixture', 'payload': {'runs': {'run-1': run}}})

    def retry(self):
        from workflow_lib.runs import issue_attempt
        state = read_state(self.root)
        updated = issue_attempt(state['data']['runs']['run-1'], 'W1')
        transact(self.root, state['version'], 'retry', {'kind': 'run.attempt.issued',
                                                        'payload': {'run_id': 'run-1', 'attempt': updated['active_attempt']}})
        return updated['active_attempt']['token']

    def observe(self):
        from workflow_lib.review_driver import Subject
        self.ops += 1
        Subject(self.root, {'run_id': 'run-1'}).observe('observe-%d' % self.ops)

    def add_digit_test(self, expected='30', commit=True):
        (self.repo / 'test_digits.py').write_text(DIGITS % expected)
        if commit:
            self.git('add', 'test_digits.py')
            self.git('commit', '-qm', 'test: digits are kept (T-1)')
        self.observe()

    def extend(self, finding=FINDING, targets=('test_digits',), paths=('test_digits.py',)):
        from workflow_lib.test_extensions import admit_extension
        request = {'run_id': 'run-1', 'item_id': 'W1', 'input_paths': list(paths), 'target_ids': list(targets),
                   'reason': 'The test review asked for a digit case.'}
        if finding is not None:
            request['requested_by_finding'] = finding
        self.ops += 1
        # `build extend-tests` belongs to adversarial-review/v1 runs. The fixture selects that contract for the extension
        # only, so the rest of the flow keeps the reviewed legacy review and closure path (#19) this fixture records.
        self.review_policy(True)
        try:
            return admit_extension(self.root, request, 'extend-%d' % self.ops, actor_id='fixture-author')
        finally:
            self.review_policy(False)

    def review_policy(self, on):
        from workflow_lib.review_policy import new_review_policy
        state = read_state(self.root)
        run = state['data']['runs']['run-1']
        if on:
            run['review_policy'] = new_review_policy()
        else:
            run.pop('review_policy', None)
        self.ops += 1
        transact(self.root, state['version'], 'policy-%d' % self.ops, {'kind': 'fixture', 'payload': {'runs': {'run-1': run}}})

    def retried_green(self, token, targets=('test_target', 'test_digits')):
        return self.capture(token, 'GREEN', ('test_target.py', 'test_digits.py'), targets)

    def blocking(self):
        from workflow_lib.gates import gate_status
        return gate_status(self.run_state(), live=False)['blocking_findings']

    def prepared_retry(self):
        self.first_attempt()
        self.raise_finding()
        token = self.retry()
        self.add_digit_test()
        self.extend()
        return token

    # -- the T-1 shape ----------------------------------------------------------------------------------------------
    def test_the_t1_shape_end_to_end(self):
        token = self.prepared_retry()
        green = self.retried_green(token)
        self.assertTrue(green['passed'], green)
        source = green['red_source']
        self.assertEqual((source['lineage'], source['proof_id'], source['prior_attempt'], source['finding_id'], source['perspective']),
                         ('reviewer-requested-lineage', self.red['id'], 'attempt-1', FINDING, 'test'))
        self.assertEqual(source['requested_targets'], ['test_digits'])
        self.assertEqual(green['integrity']['outcomes']['test_digits'], 'passed')
        self.result(token, green['id'])
        self.assertIn(FINDING, self.blocking(), 'the finding stays open until a re-review resolves it')
        # The fix proposal and the same-perspective re-review close it through the #19 closure path.
        from workflow_lib.finding_closure import finding_hash
        self.enforcement('propose-fix', {'finding_id': FINDING, 'source_identity': self.run_state()['source_identity'],
                                         'proof_ids': [green['id']], 'rationale': 'A digit test now covers R1.',
                                         'finding_hash': finding_hash(self.run_state()['unresolved_findings'][0])})
        package = self.package(green['id'])
        self.assertEqual([row['finding_id'] for row in package['closure_required']], [FINDING])
        pending = package['closure_required'][0]
        entry = {'finding_id': FINDING, 'disposition': 'resolved', 'source_identity': package['source_identity'],
                 'finding_hash': pending['finding_hash'], 'obligations': pending['obligations'], 'proof_ids': pending['proof_ids'],
                 'proof_applicability': {proof: pending['obligations'] for proof in pending['proof_ids']}}
        review = self.record(package, self.report(package, self.red['id'], green['id'], ['test_target', 'test_digits'], [entry]))
        self.enforcement('close-finding', {'finding_id': FINDING, 'review_id': review['review_id']})
        self.assertEqual(self.run_state()['unresolved_findings'][0]['status'], 'resolved')
        self.assertEqual(self.blocking(), [])
        read_state(self.root)  # the journal replays the lineage GREEN

    def test_a_re_review_that_does_not_resolve_it_leaves_no_pass(self):
        token = self.prepared_retry()
        green = self.retried_green(token)
        self.result(token, green['id'])
        from workflow_lib.finding_closure import finding_hash
        self.enforcement('propose-fix', {'finding_id': FINDING, 'source_identity': self.run_state()['source_identity'],
                                         'proof_ids': [green['id']], 'rationale': 'A digit test now covers R1.',
                                         'finding_hash': finding_hash(self.run_state()['unresolved_findings'][0])})
        package = self.package(green['id'])
        self.record(package, self.report(package, self.red['id'], green['id'], ['test_target', 'test_digits'],
                                         [{'finding_id': FINDING, 'disposition': 'unresolved', 'reason': 'Still no digit case.'}]))
        self.assertEqual(self.run_state()['unresolved_findings'][0]['status'], 'open')
        self.assertIn(FINDING, self.blocking())

    # -- the rule's limits ------------------------------------------------------------------------------------------
    def assert_needs_red(self, token, targets=('test_target', 'test_digits')):
        """The ordinary RED-before-GREEN refusal: no GREEN is recorded without a RED of this attempt."""
        try:
            result = self.retried_green(token, targets)
        except WorkflowError as exc:
            self.assertEqual((exc.code, exc.message), ('TEST_INTEGRITY_BLOCKED', 'Linked versioned RED proof required.'))
            return exc.details
        self.assertEqual((result['passed'], result['failure']), (False, 'RED_PROOF_REQUIRED'), result)
        return result

    def test_a_code_change_in_the_retry_falls_back_to_the_ordinary_rules(self):
        token = self.prepared_retry()
        (self.repo / 'helper.py').write_text('VALUE = 30\n')
        self.git('add', 'helper.py')
        self.git('commit', '-qm', 'refactor')
        self.observe()
        details = self.assert_needs_red(token)
        self.assertIn('implementation changed', details['lineage_refused'])

    def test_a_requested_target_in_an_existing_red_bound_file_is_refused(self):
        self.first_attempt()
        self.raise_finding()
        token = self.retry()
        self.add_digit_test()
        self.extend(targets=('test_digits', 'test_neighbour'))
        details = self.assert_needs_red(token, ('test_target', 'test_digits', 'test_neighbour'))
        self.assertIn('existing RED-bound file', details['lineage_refused'])

    def test_missing_closed_other_item_and_invented_findings_are_refused(self):
        self.first_attempt()
        self.raise_finding()
        token = self.retry()
        self.add_digit_test()
        with self.assertRaises(WorkflowError) as caught:
            self.extend(finding='T-404')
        self.assertEqual(caught.exception.code, 'TEST_EXTENSION_BLOCKED')
        for name, overrides in (('closed', {'status': 'resolved'}), ('other item', {'item_id': 'W2'}),
                                ('invented', {'provenance': {'review_id': 'self-asserted', 'perspective': 'test'}})):
            with self.subTest(name):
                state = read_state(self.root)
                run = state['data']['runs']['run-1']
                run['unresolved_findings'] = [{**run['unresolved_findings'][0], **overrides}]
                transact(self.root, state['version'], 'finding-' + name, {'kind': 'fixture', 'payload': {'runs': {'run-1': run}}})
                with self.assertRaises(WorkflowError) as caught:
                    self.extend()
                self.assertEqual(caught.exception.code, 'TEST_EXTENSION_BLOCKED')
                self.raise_finding()
        self.assertIsNotNone(token)

    def test_a_requested_target_failing_on_the_current_source_is_refused(self):
        self.first_attempt()
        self.raise_finding()
        token = self.retry()
        self.add_digit_test(expected='31')
        self.extend()
        result = self.retried_green(token)
        self.assertFalse(result['passed'])
        self.assertFalse([p for p in self.run_state()['verification_proofs'].values() if p.get('token') == token and p.get('phase') == 'GREEN'])

    def test_an_ordinary_added_target_still_needs_red(self):
        self.first_attempt()
        self.raise_finding()
        token = self.retry()
        self.add_digit_test()
        self.extend(finding=None)
        details = self.assert_needs_red(token)
        self.assertNotIn('lineage_refused', details)

    def test_a_recorded_lineage_that_differs_from_the_state_is_refused_by_the_reducer(self):
        token = self.prepared_retry()
        from unittest import mock
        from workflow_lib import requested_lineage
        real = requested_lineage.lineage_source
        calls = []

        def forged_at_capture(*args, **kwargs):
            calls.append(1)
            found = real(*args, **kwargs)
            return {**found, 'finding_id': 'T-forged'} if len(calls) == 1 else found
        with mock.patch.object(requested_lineage, 'lineage_source', side_effect=forged_at_capture):
            with self.assertRaises(WorkflowError) as caught:
                self.retried_green(token)
        self.assertEqual(caught.exception.code, 'INVALID_EVENT')

    def enforcement(self, action, record):
        import contextlib, io
        import run as devflow_run
        self.ops += 1
        path = self.root.parent / ('%s-%d.json' % (action, self.ops))
        path.write_text(json.dumps({'run_id': 'run-1', 'record': record}), encoding='utf-8')
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = devflow_run.main(['enforcement', action, '--root', str(self.root), '--input', str(path),
                                     '--operation-id', '%s-%d' % (action, self.ops)])
        result = json.loads(out.getvalue())
        self.assertEqual(code, 0, result)
        return result


if __name__ == '__main__':
    unittest.main()
