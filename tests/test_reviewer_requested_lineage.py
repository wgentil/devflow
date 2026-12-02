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
for path in [p for p in sys.argv[1:] if Path(p).name.startswith('test_')]:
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

    def record(self, package, report, perspective='test'):
        from workflow_lib.reviews import record_review
        state = read_state(self.root)
        self.ops += 1
        report = {**report, 'perspective': perspective}
        reviewer = {'role': 'item', 'actor_id': 'fixture-%s-reviewer' % perspective, 'invocation_ref': 'fixture-call-%d' % self.ops,
                    'tool_available': True}
        review = record_review(state['data']['runs']['run-1'], package['package_hash'], reviewer, report)
        transact(self.root, state['version'], 'review-%d' % self.ops, {'kind': 'review.recorded', 'payload': {'run_id': 'run-1', 'review': review}})
        return review

    def raise_finding(self, **overrides):
        """The test review's T-1, as recorded from that review (provenance names it), and the item reopened."""
        state = read_state(self.root)
        run = state['data']['runs']['run-1']
        finding = {'id': FINDING, 'item_id': 'W1', 'status': 'open', 'mandatory': True, 'severity': 'important',
                   'obligations': ['digits-kept'], 'required_perspectives': ['test'],
                   'provenance': {'review_id': self.review['review_id'], 'perspective': 'test', 'role': 'item'}, **overrides}
        run['unresolved_findings'] = [finding]
        run['items']['W1']['status'] = 'pending'
        self.ops += 1
        transact(self.root, state['version'], 'finding-%d' % self.ops, {'kind': 'fixture', 'payload': {'runs': {'run-1': run}}})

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
    def assert_needs_red(self, token, targets=('test_target', 'test_digits'), paths=None):
        """The ordinary RED-before-GREEN refusal: no GREEN is recorded without a RED of this attempt."""
        try:
            result = (self.capture(token, 'GREEN', paths, targets) if paths else self.retried_green(token, targets))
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
        self.assertEqual((caught.exception.code, caught.exception.message),
                         ('TEST_EXTENSION_BLOCKED', 'requested_by_finding must name a review finding recorded in this run.'))
        expected = {'closed': 'The requested finding is no longer open.',
                    'other item': 'The requested finding belongs to another item.',
                    'invented': 'The requested finding must come from a review recorded in this run.',
                    'no perspective': 'The requested finding must name the perspective that raised it, among its required perspectives.',
                    'perspective not required': 'The requested finding must name the perspective that raised it, among its required perspectives.'}
        for name, overrides in (('closed', {'status': 'resolved'}), ('other item', {'item_id': 'W2'}),
                                ('invented', {'provenance': {'review_id': 'self-asserted', 'perspective': 'test'}}),
                                ('no perspective', {'provenance': {'review_id': self.review['review_id'], 'role': 'item'}}),
                                ('perspective not required', {'required_perspectives': ['architecture']})):
            with self.subTest(name):
                state = read_state(self.root)
                run = state['data']['runs']['run-1']
                run['unresolved_findings'] = [{**run['unresolved_findings'][0], **overrides}]
                transact(self.root, state['version'], 'finding-' + name, {'kind': 'fixture', 'payload': {'runs': {'run-1': run}}})
                with self.assertRaises(WorkflowError) as caught:
                    self.extend()
                self.assertEqual((caught.exception.code, caught.exception.message), ('TEST_EXTENSION_BLOCKED', expected[name]))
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

    def test_a_requested_target_that_did_not_pass_with_exit_zero_recovers_by_green_not_red(self):
        """The runner exits 0 but the requested target did not pass (skipped or deselected): the recovery makes the target
        pass on the current source and runs GREEN again for the same item and attempt; it never records a RED."""
        from copy import deepcopy
        from workflow_lib.requested_lineage import check_lineage_pair
        token = self.prepared_retry()
        green = self.retried_green(token)
        self.assertTrue(green['passed'], green)
        proof = self.run_state()['verification_proofs'][green['id']]
        integrity = deepcopy(proof['integrity'])
        integrity['outcomes']['test_digits'] = 'skipped'  # the runner exited 0, yet the requested target did not pass
        with self.assertRaises(WorkflowError) as caught:
            check_lineage_pair(proof['red_baseline']['integrity'], integrity, proof['red_source'])
        exc = caught.exception
        self.assertEqual((exc.code, exc.message), ('TEST_INTEGRITY_BLOCKED', 'A reviewer-requested target must pass on the current source.'))
        self.assertEqual(exc.details.get('targets'), ['test_digits'])
        from workflow_lib.recovery import attach
        argv = ['build', 'verify', '--root', str(self.root), '--run-id', 'run-1', '--attempt-id', token, '--phase', 'green',
                '--argv-json', 'argv.json', '--test-path', 'test_target.py', '--test-path', 'test_digits.py',
                '--target-id', 'test_target', '--target-id', 'test_digits']
        for context_argv in (argv, None):
            stop = attach(exc.code, exc.details, {'root': str(self.root), 'run_id': 'run-1', 'item_id': 'W1', 'attempt_id': token,
                                                  **({'argv': context_argv} if context_argv else {})})
            self.assertEqual(len(stop['recovery']), 1, stop['recovery'])
            entry = stop['recovery'][0]
            self.assertEqual(entry['argv'][:2], ['build', 'verify'])
            self.assertEqual(entry['argv'][entry['argv'].index('--phase') + 1], 'green')
            self.assertEqual(entry['argv'][entry['argv'].index('--attempt-id') + 1], token)
            self.assertNotIn('red', [word.lower() for word in entry['argv']])
            self.assertIn('skipped', entry['note'])
            self.assertIn('GREEN', entry['note'])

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

    # -- round 3: review C1 (AP4), I2 (AP6), M1, M2 ----------------------------------------------------------------
    def test_a_modified_implementation_file_cannot_be_declared_as_a_requested_input(self):
        """Review C1, probe_lineage2: an existing impl.py changed in the retry and named as an extension input."""
        (self.repo / 'impl.py').write_text('VALUE = 30\n')
        self.git('add', 'impl.py')
        self.git('commit', '-qm', 'implementation module')
        self.first_attempt()
        self.raise_finding()
        self.retry()
        (self.repo / 'impl.py').write_text('VALUE = 999\n')
        self.git('commit', '-qam', 'change the implementation in the retry')
        self.add_digit_test()
        with self.assertRaises(WorkflowError) as caught:
            self.extend(paths=('test_digits.py', 'impl.py'))
        self.assertEqual(caught.exception.code, 'TEST_EXTENSION_BLOCKED')
        self.assertIn('existed at the prior passed GREEN', caught.exception.message)
        self.assertEqual(caught.exception.details.get('paths'), ['impl.py'])

    def test_a_modified_file_falls_back_even_when_not_declared(self):
        token = self.prepared_retry()
        (self.repo / 'value.txt').write_text('30 ')  # an existing, tracked file modified (status M)
        (self.repo / 'value.txt').write_text('30')
        (self.repo / 'run_tests.py').write_text(RUNNER + '# touched\n')
        self.git('commit', '-qam', 'modify the runner')
        self.observe()
        details = self.assert_needs_red(token)
        self.assertIn('only add files', details['lineage_refused'])

    def test_a_new_file_outside_the_test_directories_falls_back(self):
        """Review C1, probe_lineage: a new non-test module declared as a requested input."""
        self.first_attempt()
        self.raise_finding()
        token = self.retry()
        (self.repo / 'src').mkdir()
        (self.repo / 'src' / 'helper.py').write_text('HELP = 1\n')
        self.git('add', 'src/helper.py')
        self.git('commit', '-qm', 'helper')
        self.add_digit_test()
        self.extend(paths=('test_digits.py', 'src/helper.py'))
        details = self.assert_needs_red(token, ('test_target', 'test_digits'), ('test_target.py', 'test_digits.py', 'src/helper.py'))
        self.assertIn('directory', details['lineage_refused'])

    def test_the_lineage_records_add_only_statuses(self):
        token = self.prepared_retry()
        green = self.retried_green(token)
        self.assertEqual(green['red_source']['implementation']['statuses'], {'test_digits.py': 'A'})

    def test_added_files_must_trail_the_runner_command(self):
        token = self.prepared_retry()
        from workflow_lib.evidence import capture_evidence
        argv = [sys.executable, 'run_tests.py', 'test_digits.py', 'test_target.py']  # the added file before the RED-bound one
        try:
            result = capture_evidence(self.root, 'run-1', token, 'GREEN', argv, ['test_target.py', 'test_digits.py'],
                                      ['test_target', 'test_digits'], 20)
        except WorkflowError as exc:
            details = exc.details
        else:
            self.assertEqual((result['passed'], result['failure']), (False, 'RED_PROOF_REQUIRED'), result)
            details = result
        self.assertIn('trailing', details['lineage_refused'])

    def test_an_added_file_named_like_an_option_is_refused(self):
        from workflow_lib.requested_lineage import contract_additions
        red = {'targets': ['t'], 'input_hashes': {'test_a.py': 'h'}, 'input_bindings': {}, 'tool': ['python', 'run.py', 'test_a.py']}
        green = {**red, 'targets': ['t', 'u'], 'input_hashes': {'test_a.py': 'h', '-test_b.py': 'g'},
                 'tool': ['python', 'run.py', 'test_a.py', '-test_b.py']}
        with self.assertRaises(WorkflowError) as caught:
            contract_additions(red, green)
        self.assertIn("starts with '-'", caught.exception.message)

    def test_a_resolving_review_from_another_perspective_leaves_the_finding_open(self):
        """Review I2 (AP6): only a re-review of the finding's own perspective closes it."""
        token = self.prepared_retry()
        green = self.retried_green(token)
        self.result(token, green['id'])
        from workflow_lib.finding_closure import finding_hash
        self.enforcement('propose-fix', {'finding_id': FINDING, 'source_identity': self.run_state()['source_identity'],
                                         'proof_ids': [green['id']], 'rationale': 'A digit test now covers R1.',
                                         'finding_hash': finding_hash(self.run_state()['unresolved_findings'][0])})
        package = self.package(green['id'])
        pending = package['closure_required'][0]
        entry = {'finding_id': FINDING, 'disposition': 'resolved', 'source_identity': package['source_identity'],
                 'finding_hash': pending['finding_hash'], 'obligations': pending['obligations'], 'proof_ids': pending['proof_ids'],
                 'proof_applicability': {proof: pending['obligations'] for proof in pending['proof_ids']}}
        review = self.record(package, self.report(package, self.red['id'], green['id'], ['test_target', 'test_digits'], [entry]),
                             perspective='architecture')
        code, result = self.enforcement('close-finding', {'finding_id': FINDING, 'review_id': review['review_id']}, ok=False)
        self.assertNotEqual(code, 0)
        self.assertIn('required perspective', result['message'])
        self.assertEqual(self.run_state()['unresolved_findings'][0]['status'], 'open')
        self.assertIn(FINDING, self.blocking())

    def test_the_review_package_rechecks_the_recorded_changes(self):
        """Review M1: a lineage GREEN whose recorded changed paths miss a change is refused when the package is prepared."""
        token = self.prepared_retry()
        from unittest import mock
        from workflow_lib import requested_lineage
        real = requested_lineage.changed_since
        (self.repo / 'test_more.py').write_text('# an untracked addition the capture leaves out\n')
        self.observe()
        with mock.patch.object(requested_lineage, 'changed_since',
                               side_effect=lambda repo, head: {k: v for k, v in real(repo, head).items() if k != 'test_more.py'}):
            green = self.retried_green(token)
        self.result(token, green['id'])
        with self.assertRaises(WorkflowError) as caught:
            self.package(green['id'])
        self.assertIn('changed since the lineage GREEN was recorded', caught.exception.message)
        # Review N1: the recovery verifies GREEN again for the same item and attempt, never a RED.
        exc = caught.exception
        self.assertEqual((exc.details.get('integrity'), exc.details.get('paths'), exc.details.get('attempt_id')),
                         ('lineage-changed', ['test_more.py'], token))
        from workflow_lib.recovery import attach
        package_argv = ['review', 'package', '--root', str(self.root), '--run-id', 'run-1', '--role', 'item', '--item', 'W1']
        stop = attach(exc.code, exc.details, {'root': str(self.root), 'run_id': 'run-1', 'item_id': 'W1', 'argv': package_argv})
        argvs = [entry['argv'] for entry in stop['recovery']]
        self.assertEqual(len(argvs), 1, argvs)
        argv = argvs[0]
        self.assertEqual(argv[:2], ['build', 'verify'])
        self.assertEqual(argv[argv.index('--phase') + 1], 'green')
        self.assertEqual(argv[argv.index('--attempt-id') + 1], token)
        self.assertEqual(argv[argv.index('--run-id') + 1], 'run-1')
        self.assertNotIn('red', [token.lower() for token in argv])
        self.assertNotIn('--red-proof-id', argv)  # a lineage GREEN is derived only without an explicit RED source
        self.assertIn('test_more.py', stop['recovery'][0]['note'])
        self.assertEqual(stop['recovery'][0]['then'], package_argv)

    # -- round 4: review N4 (ruling AP8) ----------------------------------------------------------------------------
    def test_an_undeclared_untracked_file_refuses_the_lineage_naming_it(self):
        """AP8: an untracked file that is not an extension input still refuses the lineage, but by name, with a recovery
        that removes or commits it and runs GREEN again, never a silent fall back to RED."""
        token = self.prepared_retry()
        (self.repo / 'host-input.json').write_text('{}\n')  # e.g. a host input file written into the project
        self.observe()
        with self.assertRaises(WorkflowError) as caught:
            self.retried_green(token)
        exc = caught.exception
        self.assertEqual((exc.code, exc.details.get('integrity'), exc.details.get('paths')),
                         ('TEST_INTEGRITY_BLOCKED', 'lineage-untracked', ['host-input.json']))
        self.assertIn('host-input.json', exc.message)
        from workflow_lib.recovery import attach
        argv = ['build', 'verify', '--root', str(self.root), '--run-id', 'run-1', '--attempt-id', token, '--phase', 'green',
                '--argv-json', 'argv.json', '--test-path', 'test_target.py', '--test-path', 'test_digits.py',
                '--target-id', 'test_target', '--target-id', 'test_digits']
        stop = attach(exc.code, exc.details, {'root': str(self.root), 'run_id': 'run-1', 'item_id': 'W1', 'attempt_id': token,
                                              'argv': argv})
        self.assertEqual([entry['argv'] for entry in stop['recovery']], [argv])
        self.assertIn('host-input.json', stop['recovery'][0]['note'])
        self.assertIn('commit', stop['recovery'][0]['note'])
        self.assertIn('test-integrity:lineage-untracked', stop['blocker_ids'])
        self.assertFalse([p for p in self.run_state()['verification_proofs'].values() if p.get('token') == token])
        (self.repo / 'host-input.json').unlink()
        self.observe()
        self.assertTrue(self.retried_green(token)['passed'])

    def test_a_lineage_no_longer_applying_names_the_ordinary_path(self):
        """Review N1: when a rerun GREEN finds the lineage no longer applies, its recovery names RED-before-GREEN."""
        token = self.prepared_retry()
        (self.repo / 'helper.py').write_text('VALUE = 30\n')
        self.git('add', 'helper.py')
        self.git('commit', '-qm', 'refactor')
        self.observe()
        result = self.assert_needs_red(token)
        entries = result['recovery']
        self.assertEqual(len(entries), 1, entries)
        argv = entries[0]['argv']
        self.assertEqual(argv[argv.index('--phase') + 1], 'red')
        self.assertEqual(argv[argv.index('--attempt-id') + 1], token)
        self.assertIn('ordinary', entries[0]['note'])
        self.assertIn('implementation changed', entries[0]['note'])

    def enforcement(self, action, record, ok=True):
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
        if not ok:
            return code, result
        self.assertEqual(code, 0, result)
        return result


if __name__ == '__main__':
    unittest.main()
