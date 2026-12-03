"""Task 27c F3: a RED proved under a test extension is reusable after reverification.

Walkthrough3: RED and GREEN under an extension, commit (GREEN goes stale), `run reverify`, the extension renewed for the
new attempt with the same content, then GREEN with `--red-proof-id`. The integrity contract bound the extension's
per-attempt hash, so the renewed extension never matched the RED and the printed recovery led to a RED of committed code.
The contract now binds the extension's content (targets, input paths, reason, requested_by_finding)."""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/workflow/scripts'))
sys.path.insert(0, str(ROOT / 'tests'))
from workflow_lib.store import WorkflowError, read_state, transact  # noqa: E402
import test_reviewer_requested_lineage as lineage  # noqa: E402

PATHS = ('test_target.py', 'test_digits.py')
TARGETS = ('test_target', 'test_digits')


class RedReuseAfterReverify(unittest.TestCase):
    def setUp(self):
        self.h = lineage.RequestedLineage('test_the_t1_shape_end_to_end')
        self.h.setUp()
        self.addCleanup(self.h.doCleanups)

    def extend(self, reason='The digit case the item must keep.', paths=('test_digits.py',), targets=('test_digits',)):
        from workflow_lib.test_extensions import admit_extension
        h = self.h
        h.ops += 1
        h.review_policy(True)
        try:
            return admit_extension(h.root, {'run_id': 'run-1', 'item_id': 'W1', 'input_paths': list(paths),
                                            'target_ids': list(targets), 'reason': reason},
                                   'extend-%d' % h.ops, actor_id='fixture-author')
        finally:
            h.review_policy(False)

    def green(self, token, red_proof_id=None):
        from workflow_lib.evidence import capture_evidence
        return capture_evidence(self.h.root, 'run-1', token, 'GREEN', self.h.argv + list(PATHS), list(PATHS), list(TARGETS), 20,
                                red_proof_id=red_proof_id)

    def reverify(self):
        from workflow_lib.reverification import begin_reverification
        state = read_state(self.h.root)
        updated = begin_reverification(state['data']['runs']['run-1'], 'W1')
        transact(self.h.root, state['version'], 'reverify', {'kind': 'fixture', 'payload': {'runs': {'run-1': updated}}})
        return updated['active_attempt']['token']

    def walkthrough3(self):
        """RED and GREEN under an extension on attempt-1, commit, reverify: the token of the new attempt."""
        h = self.h
        h.add_digit_test(expected='30')          # committed test, fails on the 60-day value
        self.extend()
        red = h.capture('attempt-1', 'RED', PATHS, TARGETS)
        self.assertTrue(red['passed'], red)
        (h.repo / 'value.txt').write_text('30')
        first = self.green('attempt-1')
        self.assertTrue(first['passed'], first)
        h.result('attempt-1', first['id'])
        h.git('commit', '-qam', 'fix retention\n\nWork-Item: W1')
        token = self.reverify()
        h.observe()
        return red, token

    def test_the_walkthrough3_shape_reuses_the_red_with_no_new_red(self):
        red, token = self.walkthrough3()
        self.extend()                            # renewed for the new attempt, same content
        green = self.green(token, red_proof_id=red['id'])
        self.assertTrue(green['passed'], green)
        self.assertEqual(green['red_source']['proof_id'], red['id'])
        reds = [p for p in self.h.run_state()['verification_proofs'].values() if p.get('phase') == 'RED']
        self.assertEqual([p['id'] for p in reds], [red['id']], 'no new RED')
        contract = green['integrity']['contract']
        from workflow_lib.test_extensions import extension_content_hash
        self.assertEqual(contract['test_extension_hash'], extension_content_hash(self.h.run_state()['test_extensions']['W1']))

    def test_a_changed_extension_still_needs_a_red(self):
        red, token = self.walkthrough3()
        self.extend(reason='A different regression purpose.')
        with self.assertRaises(WorkflowError) as raised:
            self.green(token, red_proof_id=red['id'])
        self.assertEqual(raised.exception.code, 'TEST_INTEGRITY_BLOCKED')
        # Round 1 M3: no RED was proved under the changed contract, so the recovery is a fresh genuine RED, never a restore.
        exc = raised.exception
        self.assertEqual(exc.details.get('reusable_red_ids'), [])
        from workflow_lib.recovery import attach
        steps = attach(exc.code, exc.details, {'root': '/c', 'run_id': 'run-1', 'argv': ['build', 'verify']})['recovery']
        self.assertEqual([s['argv'][s['argv'].index('--phase') + 1] for s in steps], ['red'])
        self.assertIn('Never restore', steps[0]['note'])

    def test_changed_targets_or_input_paths_still_need_a_red(self):
        # Round 1 M4: renewing with an added target and input path refuses the old RED, and the recovery asks for a
        # fresh genuine RED (no RED proved under the new contract), never a restore of older code.
        red, token = self.walkthrough3()
        h = self.h
        (h.repo / 'test_more.py').write_text(lineage.DIGITS.replace('test_digits', 'test_more') % '30')
        h.git('add', 'test_more.py')
        h.git('commit', '-qm', 'test: one more case')
        h.observe()
        self.extend(paths=('test_digits.py', 'test_more.py'), targets=('test_digits', 'test_more'))
        from workflow_lib.evidence import capture_evidence
        paths = PATHS + ('test_more.py',)
        with self.assertRaises(WorkflowError) as raised:
            capture_evidence(h.root, 'run-1', token, 'GREEN', h.argv + list(paths), list(paths),
                             list(TARGETS) + ['test_more'], 20, red_proof_id=red['id'])
        exc = raised.exception
        self.assertIn(exc.code, {'RED_REUSE_MISMATCH', 'TEST_INTEGRITY_BLOCKED'})  # the old RED no longer qualifies
        from workflow_lib.recovery import attach
        steps = attach(exc.code, exc.details, {'root': '/c', 'run_id': 'run-1', 'argv': ['build', 'verify']})['recovery']
        if exc.details.get('integrity') == 'contract-mismatch':
            self.assertEqual(exc.details.get('reusable_red_ids'), [])
            self.assertEqual(len(steps), 1)
            argv = steps[0]['argv']
            self.assertEqual(argv[argv.index('--phase') + 1], 'red')
            self.assertIn('Never restore', steps[0]['note'])
        self.assertNotIn('checkout', str(steps))

    def test_a_qualifying_red_is_named_in_the_reuse_recovery(self):
        from workflow_lib.recovery import attach
        details = {'integrity': 'contract-mismatch', 'item_id': 'W1', 'reusable_red_ids': ['red-9']}
        steps = attach('TEST_INTEGRITY_BLOCKED', details, {'root': '/c', 'run_id': 'run-1', 'argv': ['build', 'verify']})['recovery']
        argv = steps[-1]['argv']
        self.assertEqual(argv[argv.index('--red-proof-id') + 1], 'red-9')

    def test_a_stale_extension_names_its_renewal(self):
        red, token = self.walkthrough3()
        with self.assertRaises(WorkflowError) as raised:
            self.green(token, red_proof_id=red['id'])
        exc = raised.exception
        self.assertEqual(exc.code, 'TEST_EXTENSION_BLOCKED')
        self.assertEqual(exc.details.get('reason'), 'EXTENSION_STALE')
        self.assertEqual(exc.details.get('item_id'), 'W1')
        from workflow_lib.recovery import attach
        argv = ['build', 'verify', '--root', '/c', '--run-id', 'run-1', '--attempt-id', token, '--phase', 'green',
                '--red-proof-id', red['id'], '--operation-id', 'g']
        steps = attach(exc.code, exc.details, {'root': '/c', 'run_id': 'run-1', 'argv': argv})['recovery']
        self.assertEqual(steps[0]['argv'][:2], ['build', 'extend-tests'])
        self.assertEqual(steps[0]['then'], argv)
        self.assertNotIn('--phase red', ' '.join(' '.join(s.get('argv', [])) for s in steps))

    def test_contract_mismatch_recovery_never_prints_a_red(self):
        from workflow_lib.recovery import attach
        from workflow_lib.test_integrity import CONTRACT_MISMATCH_BLOCKER
        details = {'integrity': 'contract-mismatch', 'blocker_ids': [CONTRACT_MISMATCH_BLOCKER], 'item_id': 'W1'}
        argv = ['build', 'verify', '--root', '/c', '--run-id', 'run-1', '--attempt-id', 'a2', '--phase', 'green',
                '--red-proof-id', 'p1', '--operation-id', 'g']
        steps = attach('TEST_INTEGRITY_BLOCKED', details, {'root': '/c', 'run_id': 'run-1', 'argv': argv})['recovery']
        for step in steps:
            words = step.get('argv', [])
            self.assertFalse('--phase' in words and words[words.index('--phase') + 1] == 'red', step)
        self.assertEqual(steps[-1]['argv'][:2], ['build', 'verify'])
        self.assertIn('--red-proof-id', steps[-1]['argv'])

    def test_a_proof_recorded_with_the_old_field_replays(self):
        from workflow_lib.test_integrity import verification_integrity_contract
        h = self.h
        h.add_digit_test(expected='30')
        self.extend()
        red = h.capture('attempt-1', 'RED', PATHS, TARGETS)
        run = h.run_state()
        item = run['plan']['work_items'][0]
        contract = red['integrity']['contract']
        extension = run['test_extensions']['W1']
        legacy = {**contract, 'test_extension_hash': extension['extension_hash']}
        replayed = verification_integrity_contract(run, item, contract['input_hashes'], contract['targets'], contract['tool'],
                                                   contract['report_format'], contract['input_bindings'],
                                                   red.get('protection_receipts'), recorded=legacy)
        self.assertEqual(replayed.get('test_extension_hash'), extension['extension_hash'])
        fresh = verification_integrity_contract(run, item, contract['input_hashes'], contract['targets'], contract['tool'],
                                                contract['report_format'], contract['input_bindings'],
                                                red.get('protection_receipts'), recorded=contract)
        self.assertEqual(fresh['test_extension_hash'], contract['test_extension_hash'])


if __name__ == '__main__':
    unittest.main()
