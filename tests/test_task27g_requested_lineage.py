"""Task 27g F5 (ruling BX1): the reviewer-requested lineage (AP1) is reachable for an item whose original tests came in by
extension, and after a reverification that reused its RED.

walkthrough6 W1 and multi-item3 W3 were planned without verification_inputs, so their tests came in through `build
extend-tests` (E0). A test review then asked for more tests. Two checks made AP1 unreachable:
- AP4's "every input is new since the prior GREEN" refused the carried E0 inputs a cumulative extension must keep, while
  the carry-forward rule refused a new-only extension;
- `_prior_red` refused a prior GREEN that reused its RED with --red-proof-id after `run reverify`, even with an identical
  integrity contract.
Both refusals are named now (LOCKED_INPUTS_OMITTED with the merged input, INPUT_NOT_NEW naming only the pre-existing
paths). A chained lineage (the prior GREEN is itself a lineage GREEN) stays refused: a known limit of 0.3.21."""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/workflow/scripts'))
sys.path.insert(0, str(ROOT / 'tests'))
from workflow_lib.store import WorkflowError, read_state, transact  # noqa: E402
import test_reviewer_requested_lineage as lineage  # noqa: E402

FINDING = lineage.FINDING
CUMULATIVE = ('test_target.py', 'test_digits.py')
CUMULATIVE_TARGETS = ('test_target', 'test_digits')


class W6Lineage(unittest.TestCase):
    def setUp(self):
        self.h = lineage.RequestedLineage('test_the_t1_shape_end_to_end')
        self.h.setUp()
        self.addCleanup(self.h.doCleanups)
        h = self.h
        # The W6 shape: the plan item declares no verification inputs; its tests come in by extension (E0).
        state = read_state(h.root)
        run = state['data']['runs']['run-1']
        item = run['plan']['work_items'][0]
        item.pop('verification_inputs', None)
        item.pop('verification_target_ids', None)
        transact(h.root, state['version'], 'undeclared', {'kind': 'fixture', 'payload': {'runs': {'run-1': run}}})
        h.observe()
        self.e0()

    def e0(self):
        self.h.extend(finding=None, paths=('test_target.py',), targets=('test_target',))

    def reverify(self):
        from workflow_lib.reverification import begin_reverification
        h = self.h
        state = read_state(h.root)
        updated = begin_reverification(state['data']['runs']['run-1'], 'W1')
        transact(h.root, state['version'], 'reverify', {'kind': 'fixture', 'payload': {'runs': {'run-1': updated}}})
        return updated['active_attempt']['token']

    def reverified_green(self):
        """`run reverify`, E0 renewed for the new attempt, GREEN reusing the attempt-1 RED, a passing result and a recorded
        test review of that GREEN (W6's c02f / 4d48)."""
        from workflow_lib.evidence import capture_evidence
        h = self.h
        token = self.reverify()
        h.observe()
        self.e0()
        green = capture_evidence(h.root, 'run-1', token, 'GREEN', h.argv + ['test_target.py'], ['test_target.py'],
                                 ['test_target'], 20, red_proof_id=h.red['id'])
        self.assertTrue(green['passed'], green)
        self.assertEqual(green['red_source']['proof_id'], h.red['id'])
        self.assertEqual(green['integrity']['contract'], h.red['integrity']['contract'], 'identical integrity contract')
        h.result(token, green['id'])
        package = h.package(green['id'])
        h.review = h.record(package, h.report(package, h.red['id'], green['id'], ['test_target']))
        return green

    def retried_with_digit_test(self):
        h = self.h
        h.raise_finding()
        token = h.retry()
        h.add_digit_test()
        return token

    def cumulative(self):
        return self.h.extend(paths=CUMULATIVE, targets=CUMULATIVE_TARGETS)

    def refused(self, call):
        with self.assertRaises(WorkflowError) as caught:
            call()
        return caught.exception

    # -- test 1 ---------------------------------------------------------------------------------------------------------
    def test_a_cumulative_requested_extension_is_accepted_and_the_green_records_the_lineage(self):
        h = self.h
        h.first_attempt()
        token = self.retried_with_digit_test()
        self.cumulative()
        green = h.retried_green(token)
        self.assertTrue(green['passed'], green)
        source = green['red_source']
        self.assertEqual((source['lineage'], source['proof_id'], source['prior_attempt'], source['finding_id']),
                         ('reviewer-requested-lineage', h.red['id'], 'attempt-1', FINDING))
        self.assertEqual((source['requested_targets'], source['requested_files']), (['test_digits'], ['test_digits.py']))
        read_state(h.root)  # the journal replays it

    # -- test 2 ---------------------------------------------------------------------------------------------------------
    def test_a_new_only_requested_extension_names_the_merged_input(self):
        h = self.h
        h.first_attempt()
        self.retried_with_digit_test()
        exc = self.refused(lambda: h.extend())  # only test_digits.py: E0's test_target.py is omitted
        self.assertEqual((exc.code, exc.details.get('reason')), ('TEST_EXTENSION_BLOCKED', 'LOCKED_INPUTS_OMITTED'))
        merged = exc.details['extension']
        self.assertEqual((merged['input_paths'], merged['target_ids'], merged['requested_by_finding']),
                         (sorted(CUMULATIVE), sorted(CUMULATIVE_TARGETS), FINDING))
        self.assertEqual(exc.details.get('omitted'), {'input_paths': ['test_target.py'], 'target_ids': ['test_target']})
        from workflow_lib.recovery import attach
        argv = ['build', 'extend-tests', '--root', str(h.root), '--run-id', 'run-1', '--item', 'W1', '--input', 'ext.json',
                '--operation-id', 'ext-1', '--actor-id', 'fixture-author']
        stop = attach(exc.code, exc.details, {'root': str(h.root), 'run_id': 'run-1', 'item_id': 'W1', 'argv': argv})
        self.assertEqual(len(stop['recovery']), 1, stop['recovery'])
        entry = stop['recovery'][0]
        self.assertEqual(entry['argv'][:2], ['build', 'extend-tests'])
        given = entry['inputs']['--input']
        self.assertEqual((sorted(given['input_paths']), sorted(given['target_ids']), given['requested_by_finding']),
                         (sorted(CUMULATIVE), sorted(CUMULATIVE_TARGETS), FINDING))
        self.assertIn('test_target.py', entry['note'])
        import run as devflow_run
        devflow_run.build_parser().parse_args(entry['argv'])
        # The merged input it prints is accepted.
        h.extend(paths=tuple(given['input_paths']), targets=tuple(given['target_ids']))

    # -- test 3: the W6 shape end to end ----------------------------------------------------------------------------
    def test_the_w6_shape_reaches_a_lineage_green_and_a_same_perspective_re_review(self):
        h = self.h
        h.first_attempt()
        prior = self.reverified_green()
        token = self.retried_with_digit_test()
        self.cumulative()
        green = h.retried_green(token)
        self.assertTrue(green['passed'], green)
        source = green['red_source']
        self.assertEqual((source['lineage'], source['proof_id'], source['prior_green_id'], source['finding_id']),
                         ('reviewer-requested-lineage', h.red['id'], prior['id'], FINDING))
        reds = [p['id'] for p in h.run_state()['verification_proofs'].values() if p.get('phase') == 'RED']
        self.assertEqual(reds, [h.red['id']], 'no new RED')
        h.result(token, green['id'])
        self.assertIn(FINDING, h.blocking(), 'the finding stays open until a re-review resolves it')
        from workflow_lib.finding_closure import finding_hash
        h.enforcement('propose-fix', {'finding_id': FINDING, 'source_identity': h.run_state()['source_identity'],
                                      'proof_ids': [green['id']], 'rationale': 'A digit test now covers R1.',
                                      'finding_hash': finding_hash(h.run_state()['unresolved_findings'][0])})
        package = h.package(green['id'])
        pending = package['closure_required'][0]
        entry = {'finding_id': FINDING, 'disposition': 'resolved', 'source_identity': package['source_identity'],
                 'finding_hash': pending['finding_hash'], 'obligations': pending['obligations'], 'proof_ids': pending['proof_ids'],
                 'proof_applicability': {proof: pending['obligations'] for proof in pending['proof_ids']}}
        review = h.record(package, h.report(package, h.red['id'], green['id'], list(CUMULATIVE_TARGETS), [entry]))
        h.enforcement('close-finding', {'finding_id': FINDING, 'review_id': review['review_id']})
        self.assertEqual(h.run_state()['unresolved_findings'][0]['status'], 'resolved')
        self.assertEqual(h.blocking(), [])
        read_state(h.root)  # the journal replays the lineage GREEN

    # -- test 4: guards (pass before and after) ---------------------------------------------------------------------
    def test_a_pre_existing_file_named_as_a_new_input_is_refused_by_name(self):
        h = self.h
        h.first_attempt()
        self.retried_with_digit_test()
        exc = self.refused(lambda: h.extend(paths=CUMULATIVE + ('value.txt',), targets=CUMULATIVE_TARGETS))
        self.assertEqual(exc.code, 'TEST_EXTENSION_BLOCKED')
        self.assertIn('existed at the prior passed GREEN', exc.message)
        self.assertEqual(exc.details.get('paths'), ['value.txt'], 'only the truly pre-existing new path is named')
        self.assertEqual(exc.details.get('reason'), 'INPUT_NOT_NEW')
        from workflow_lib.recovery import attach
        stop = attach(exc.code, exc.details, {'root': str(h.root), 'run_id': 'run-1', 'item_id': 'W1'})
        self.assertIn('value.txt', stop['recovery'][0]['note'])

    def test_a_carried_input_whose_bytes_changed_is_refused(self):
        h = self.h
        # Protect the runner instead of test_target.py, so the extension lock (not protection) is what refuses the change.
        from workflow_lib.protected_changes import snapshot_protected
        state = read_state(h.root)
        run = state['data']['runs']['run-1']
        inventory = {'paths': ['run_tests.py'], 'governing_digest': 'fixture-governing'}
        run['protected_inventories'] = {'repo-1': {'inventory': inventory, 'baseline': snapshot_protected(h.repo, inventory)}}
        transact(h.root, state['version'], 'protect-runner', {'kind': 'fixture', 'payload': {'runs': {'run-1': run}}})
        h.observe()
        h.first_attempt()
        self.retried_with_digit_test()
        (h.repo / 'test_target.py').write_text(lineage.LOCKED + '# weakened\n')
        h.git('commit', '-qam', 'change the locked test')
        h.observe()
        exc = self.refused(self.cumulative)
        self.assertEqual(exc.code, 'TEST_EXTENSION_BLOCKED')
        self.assertIn('cannot be dropped or weakened', exc.message)
        self.assertNotEqual(exc.details.get('reason'), 'LOCKED_INPUTS_OMITTED')

    def _prior_red_case(self, green_source=None, **red_changes):
        from workflow_lib.requested_lineage import _prior_red
        contract = {'targets': ['t'], 'input_hashes': {'test_a.py': 'h'}}
        red = {'id': 'red-1', 'phase': 'RED', 'passed': True, 'run_id': 'run-1', 'item_id': 'W1', 'token': 'attempt-1',
               'integrity': {'contract': dict(contract)}}
        for key, value in red_changes.items():
            red[key] = value
        green = {'id': 'green-2', 'phase': 'GREEN', 'passed': True, 'run_id': 'run-1', 'item_id': 'W1', 'token': 'attempt-2',
                 'integrity': {'contract': dict(contract)},
                 'red_source': green_source or {'run_id': 'run-1', 'proof_id': 'red-1', 'token': 'attempt-1', 'contract_hash': 'x'}}
        subject = {'id': 'run-1', 'verification_proofs': {'red-1': red, 'green-2': green}}
        return _prior_red(subject, green)

    def test_a_plain_reuse_of_a_fresh_identical_contract_red_is_the_pairing_red(self):
        self.assertEqual(self._prior_red_case()['id'], 'red-1')

    def test_a_chained_lineage_prior_green_is_still_refused(self):
        exc = self.refused(lambda: self._prior_red_case({'lineage': 'reviewer-requested-lineage', 'run_id': 'run-1',
                                                         'proof_id': 'red-1', 'token': 'attempt-1'}))
        self.assertEqual(exc.code, 'TEST_EXTENSION_BLOCKED')

    def test_a_reused_red_that_differs_is_refused(self):
        cases = {'other contract': {'integrity': {'contract': {'targets': ['t', 'u'], 'input_hashes': {'test_a.py': 'h'}}}},
                 'stale': {'fresh': False}, 'not passed': {'passed': False}, 'other item': {'item_id': 'W2'},
                 'other run': {'run_id': 'run-2'}, 'not a RED': {'phase': 'GREEN'}}
        for name, changes in cases.items():
            with self.subTest(name):
                exc = self.refused(lambda: self._prior_red_case(**changes))
                self.assertEqual(exc.code, 'TEST_EXTENSION_BLOCKED')

    # -- item 2 (ruling BX2): a lineage refused at GREEN with the requested targets already passing ----------------------
    def chained_retry(self, expected='30'):
        """A lineage GREEN with a passing result and a recorded review, then a second test-review finding, a retry and a
        third test file: the prior GREEN is now itself a lineage GREEN (a chained lineage, refused in 0.3.21)."""
        h = self.h
        h.first_attempt()
        token = self.retried_with_digit_test()
        self.cumulative()
        green = h.retried_green(token)
        self.assertTrue(green['passed'], green)
        h.result(token, green['id'])
        package = h.package(green['id'])
        h.review = h.record(package, h.report(package, h.red['id'], green['id'], list(CUMULATIVE_TARGETS)))
        h.raise_finding()
        token = self.second_retry()
        (h.repo / 'test_more.py').write_text(lineage.DIGITS.replace('test_digits', 'test_more') % expected)
        h.git('add', 'test_more.py')
        h.git('commit', '-qm', 'test: more digits')
        h.observe()
        h.extend(paths=CUMULATIVE + ('test_more.py',), targets=CUMULATIVE_TARGETS + ('test_more',))
        return token

    def second_retry(self):
        from workflow_lib.runs import issue_attempt
        h = self.h
        state = read_state(h.root)
        updated = issue_attempt(state['data']['runs']['run-1'], 'W1')
        transact(h.root, state['version'], 'retry-2', {'kind': 'run.attempt.issued',
                                                      'payload': {'run_id': 'run-1', 'attempt': updated['active_attempt']}})
        return updated['active_attempt']['token']

    def chained_green(self, token):
        return self.h.capture(token, 'GREEN', CUMULATIVE + ('test_more.py',), CUMULATIVE_TARGETS + ('test_more',))

    def test_a_refused_lineage_with_targets_already_passing_is_the_persons_decision(self):
        token = self.chained_retry()
        result = self.chained_green(token)
        self.assertEqual((result['passed'], result['failure']), (False, 'RED_PROOF_REQUIRED'), result)
        self.assertIn('another RED lineage', result['lineage_refused'])
        entries = result['recovery']
        self.assertEqual([(e['kind'], e.get('decision')) for e in entries], [('human-decision', 'red-evidence-decision')], entries)
        self.assertNotIn('--phase', entries[0]['argv'])
        self.assertIn('another RED lineage', entries[0]['note'])
        self.assertIn('manufacture', entries[0]['note'])
        import run as devflow_run
        devflow_run.build_parser().parse_args(entries[0]['argv'])

    def test_a_refused_lineage_with_a_failing_target_keeps_the_ordinary_path(self):
        token = self.chained_retry(expected='31')
        result = self.chained_green(token)
        self.assertEqual(result['failure'], 'RED_PROOF_REQUIRED', result)
        argv = result['recovery'][0]['argv']
        self.assertEqual(argv[argv.index('--phase') + 1], 'red')

    # -- round 1, review finding 1: a plain extension cannot launder a pre-existing file into the lineage ------------
    def pre_existing_digit_test(self):
        h = self.h
        (h.repo / 'test_digits.py').write_text(lineage.DIGITS % '30')
        h.git('add', 'test_digits.py')
        h.git('commit', '-qm', 'a test that predates the item')
        h.observe()

    def test_a_plain_extension_does_not_launder_a_pre_existing_file(self):
        h = self.h
        self.pre_existing_digit_test()
        h.first_attempt()
        h.raise_finding()
        h.retry()
        h.observe()
        h.extend(finding=None, paths=CUMULATIVE, targets=CUMULATIVE_TARGETS)  # plain: no AP4 check
        exc = self.refused(self.cumulative)
        self.assertEqual((exc.code, exc.details.get('reason'), exc.details.get('paths')),
                         ('TEST_EXTENSION_BLOCKED', 'INPUT_NOT_NEW', ['test_digits.py']))

    def test_an_added_file_must_show_as_added_at_green(self):
        """Defence in depth: even if an extension names a pre-existing file, the lineage refuses it at GREEN."""
        from unittest import mock
        from workflow_lib import requested_lineage
        h = self.h
        self.pre_existing_digit_test()
        h.first_attempt()
        h.raise_finding()
        token = h.retry()
        h.observe()
        with mock.patch.object(requested_lineage, 'check_added_inputs', return_value=None):
            self.cumulative()
        result = h.retried_green(token)
        self.assertFalse(result['passed'], result)
        self.assertIn('added since the prior passed GREEN', result.get('lineage_refused', ''))
        self.assertFalse([p for p in h.run_state()['verification_proofs'].values()
                          if p.get('token') == token and p.get('phase') == 'GREEN'])
        entries = result.get('recovery') or []
        self.assertTrue(entries)
        self.assertNotIn('red-evidence-decision', [e.get('decision') for e in entries],
                         'a pre-existing file is not "targets already passing on an unchanged implementation"')


class W2Laundering(unittest.TestCase):
    """The walkthrough2 shape (plan verification_inputs, no E0): the same plain-extension route is refused."""
    def setUp(self):
        self.h = lineage.RequestedLineage('test_the_t1_shape_end_to_end')
        self.h.setUp()
        self.addCleanup(self.h.doCleanups)

    def test_w2_shape_plain_extension_does_not_launder(self):
        h = self.h
        (h.repo / 'test_digits.py').write_text(lineage.DIGITS % '30')
        h.git('add', 'test_digits.py')
        h.git('commit', '-qm', 'a test that predates the item')
        h.observe()
        h.first_attempt()
        h.raise_finding()
        h.retry()
        h.observe()
        h.extend(finding=None)
        with self.assertRaises(WorkflowError) as caught:
            h.extend()
        exc = caught.exception
        self.assertEqual((exc.code, exc.details.get('reason'), exc.details.get('paths')),
                         ('TEST_EXTENSION_BLOCKED', 'INPUT_NOT_NEW', ['test_digits.py']))

if __name__ == '__main__':
    unittest.main()
