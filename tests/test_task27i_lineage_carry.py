"""Task 27i item 2 (W8-F3, ruling IA3): a reviewer-requested lineage survives a later reverification.

walkthrough8 W1 reached a lineage GREEN (the reviewer-requested test paired with the original RED). A later commit (any
other item's, or the commit after a contract change) staled that GREEN, and `run reverify` opened a new attempt. The new
GREEN could pair with nothing: RED reuse needs the RED's own contract (the lineage GREEN's has the requested additions),
and the lineage needs additions since the prior GREEN, of which a reverify has none. Every lineage item in a multi-item
run was then stuck.

The carry: a GREEN on a new attempt whose prior passed attempt is a lineage GREEN pairs through that GREEN when the new
integrity contract is byte-identical to it (tests, runner, argv, targets, extension content, plan item and questions), the
original RED is still a passed, fresh RED of this item and run, and every requested target passes again. Any byte change
in a bound test or the runner refuses; a new addition still goes through the chained-lineage refusal."""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/workflow/scripts'))
sys.path.insert(1, str(ROOT / 'tests'))  # M5: the scripts directory stays at sys.path[0]
from workflow_lib.store import WorkflowError, read_state, transact  # noqa: E402
import test_reviewer_requested_lineage as lineage  # noqa: E402

FINDING = lineage.FINDING
PATHS = ('test_target.py', 'test_digits.py')
TARGETS = ('test_target', 'test_digits')


class LineageCarry(unittest.TestCase):
    def setUp(self):
        self.h = lineage.RequestedLineage('test_the_t1_shape_end_to_end')
        self.h.setUp()
        self.addCleanup(self.h.doCleanups)

    def lineage_green(self):
        """The T-1 shape: a lineage GREEN on the retried attempt, with a passing result."""
        h = self.h
        token = h.prepared_retry()
        green = h.retried_green(token)
        self.assertTrue(green['passed'], green)
        self.assertEqual(green['red_source']['lineage'], 'reviewer-requested-lineage')
        h.result(token, green['id'])
        self.lineage = green
        return green

    def close_finding(self, green):
        h = self.h
        from workflow_lib.finding_closure import finding_hash
        h.enforcement('propose-fix', {'finding_id': FINDING, 'source_identity': h.run_state()['source_identity'],
                                      'proof_ids': [green['id']], 'rationale': 'A digit test now covers R1.',
                                      'finding_hash': finding_hash(h.run_state()['unresolved_findings'][0])})
        package = h.package(green['id'])
        pending = package['closure_required'][0]
        entry = {'finding_id': FINDING, 'disposition': 'resolved', 'source_identity': package['source_identity'],
                 'finding_hash': pending['finding_hash'], 'obligations': pending['obligations'], 'proof_ids': pending['proof_ids'],
                 'proof_applicability': {proof: pending['obligations'] for proof in pending['proof_ids']}}
        review = h.record(package, h.report(package, h.red['id'], green['id'], list(TARGETS), [entry]))
        h.enforcement('close-finding', {'finding_id': FINDING, 'review_id': review['review_id']})
        self.assertEqual(h.run_state()['unresolved_findings'][0]['status'], 'resolved')

    def later_commit_and_reverify(self, name='notes.txt'):
        from workflow_lib.reverification import begin_reverification
        h = self.h
        (h.repo / name).write_text('another item\n')
        h.git('add', name)
        h.git('commit', '-qm', 'another item\'s commit')
        state = read_state(h.root)
        updated = begin_reverification(state['data']['runs']['run-1'], 'W1')
        transact(h.root, state['version'], 'reverify-' + name, {'kind': 'fixture', 'payload': {'runs': {'run-1': updated}}})
        h.observe()
        h.extend()  # renewed with the same content for the new attempt
        return updated['active_attempt']['token']

    def carried(self, token, **extra):
        from workflow_lib.evidence import capture_evidence
        h = self.h
        return capture_evidence(h.root, 'run-1', token, 'GREEN', h.argv + list(PATHS), list(PATHS), list(TARGETS), 20, **extra)

    def assert_carried(self, green, token):
        h = self.h
        self.assertTrue(green['passed'], green)
        source = green['red_source']
        self.assertEqual((source['lineage'], source['proof_id'], source['finding_id']),
                         ('reviewer-requested-lineage', h.red['id'], FINDING))
        self.assertEqual(source['carried_from'], {'prior_attempt': self.lineage['token'], 'prior_green_id': self.lineage['id']})
        self.assertNotIn('implementation', source)
        self.assertEqual(green['integrity']['contract'], self.lineage['integrity']['contract'])
        self.assertEqual(green['token'], token)
        reds = [p['id'] for p in h.run_state()['verification_proofs'].values() if p.get('phase') == 'RED']
        self.assertEqual(reds, [h.red['id']], 'no new RED')
        read_state(h.root)  # the journal replays the carried GREEN

    # -- end to end -----------------------------------------------------------------------------------------------------
    def test_a_reverify_green_after_a_later_commit_pairs_through_the_lineage_green(self):
        self.lineage_green()
        token = self.later_commit_and_reverify()
        self.assert_carried(self.carried(token), token)

    def test_the_red_proof_id_the_reverify_recovery_names_also_carries(self):
        self.lineage_green()
        token = self.later_commit_and_reverify()
        self.assert_carried(self.carried(token, red_proof_id=self.h.red['id']), token)

    def test_a_carry_survives_a_resolved_finding_and_a_second_reverify(self):
        green = self.lineage_green()
        self.close_finding(green)
        token = self.later_commit_and_reverify()
        carried = self.carried(token)
        self.assert_carried(carried, token)
        self.h.result(token, carried['id'])
        self.lineage = carried
        token = self.later_commit_and_reverify('more-notes.txt')
        again = self.carried(token)
        self.assertTrue(again['passed'], again)
        self.assertEqual(again['red_source']['proof_id'], self.h.red['id'])
        self.assertEqual(again['red_source']['carried_from']['prior_green_id'], carried['id'])
        read_state(self.h.root)

    def test_a_review_package_of_a_carried_green_does_not_recheck_the_original_additions(self):
        h = self.h
        self.lineage_green()
        token = self.later_commit_and_reverify()
        green = self.carried(token)
        h.result(token, green['id'])
        package = h.package(green['id'])  # recheck_lineage_greens skips a carried source
        self.assertTrue(package['package_hash'])

    # -- guards ---------------------------------------------------------------------------------------------------------
    def refused(self, token, **extra):
        h = self.h
        try:
            result = self.carried(token, **extra)
        except WorkflowError as exc:
            result = {'passed': False, 'error': exc.code}
        self.assertFalse(result.get('passed'), result)
        self.assertFalse([p for p in h.run_state()['verification_proofs'].values()
                          if p.get('token') == token and p.get('phase') == 'GREEN'])
        return result

    def test_a_byte_change_in_a_requested_test_refuses(self):
        h = self.h
        self.lineage_green()
        token = self.later_commit_and_reverify()
        (h.repo / 'test_digits.py').write_text(lineage.DIGITS % '30' + '# changed\n')
        h.git('commit', '-qam', 'change the requested test')
        h.observe()
        self.refused(token)
        self.refused(token, red_proof_id=h.red['id'])

    def test_a_byte_change_in_the_runner_refuses(self):
        h = self.h
        self.lineage_green()
        token = self.later_commit_and_reverify()
        (h.repo / 'run_tests.py').write_text(lineage.RUNNER + '# changed\n')
        h.git('commit', '-qam', 'change the runner')
        h.observe()
        self.refused(token)
        self.refused(token, red_proof_id=h.red['id'])

    def test_a_requested_target_failing_at_the_carried_green_refuses(self):
        h = self.h
        self.lineage_green()
        token = self.later_commit_and_reverify()
        (h.repo / 'value.txt').write_text('31')
        h.git('commit', '-qam', 'break it')
        h.observe()
        self.refused(token)

    def test_the_carry_needs_a_lineage_green_on_the_prior_passed_attempt(self):
        from workflow_lib.requested_lineage import carried_lineage_source
        h = self.h
        self.lineage_green()
        token = self.later_commit_and_reverify()
        run = h.run_state()
        item = run['plan']['work_items'][0]
        contract = dict(self.lineage['integrity']['contract'])
        self.assertEqual(carried_lineage_source(run, item, contract, 'run-1')['proof_id'], h.red['id'])
        for name, change in (('extra target', {'targets': sorted(contract['targets'] + ['test_more'])}),
                             ('other tool', {'tool': contract['tool'][:-1]}),
                             ('other inputs', {'input_hashes': {**contract['input_hashes'], 'test_digits.py': '0' * 64}})):
            with self.subTest(name):
                with self.assertRaises(WorkflowError) as caught:
                    carried_lineage_source(run, item, {**contract, **change}, 'run-1')
                self.assertEqual(caught.exception.code, 'TEST_EXTENSION_BLOCKED')
        proofs = run['verification_proofs']
        proofs[self.lineage['id']] = {**proofs[self.lineage['id']], 'red_source': {k: v for k, v in proofs[self.lineage['id']]['red_source'].items() if k != 'lineage'}}
        with self.assertRaises(WorkflowError):
            carried_lineage_source(run, item, contract, 'run-1')
        self.assertIsNotNone(token)


if __name__ == '__main__':
    unittest.main()
