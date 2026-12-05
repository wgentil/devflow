"""Task 27i item 1 (M5-F2, ruling IA4): the reviewer-requested test route on an item with a declared verification argv.

multi-item5 W1 declared verification_command.argv. A test review asked for a new test file; `build extend-tests` with
requested_by_finding refused VERIFY_ARGV_UNBOUND because the declared argv did not name the new file, and its recovery
(`run amend-item`) changes the item hash every RED binds, so the lineage could never pair. GREEN already accepts the
added files as trailing argv tokens (requested_lineage.contract_additions). extend-tests now binds a reviewer-requested
extension's added files the same way: as trailing tokens of the declared argv. No plan amendment, and the item hash is
unchanged. `run amend-item` with an active attempt names ATTEMPT_ACTIVE and a `run abandon` recovery."""
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/workflow/scripts'))
sys.path.insert(1, str(ROOT / 'tests'))  # M5: the scripts directory stays at sys.path[0]
from workflow_lib.store import WorkflowError, read_state, transact  # noqa: E402
import test_reviewer_requested_lineage as lineage  # noqa: E402

FINDING = lineage.FINDING


class DeclaredArgvLineage(unittest.TestCase):
    def setUp(self):
        self.h = lineage.RequestedLineage('test_the_t1_shape_end_to_end')
        self.h.setUp()
        self.addCleanup(self.h.doCleanups)
        h = self.h
        state = read_state(h.root)
        run = state['data']['runs']['run-1']
        self.declared = [sys.executable, 'run_tests.py', 'test_target.py']
        run['plan']['work_items'][0]['verification_command'] = {'argv': list(self.declared), 'env_allow': [],
                                                                'report_format': 'json'}
        transact(h.root, state['version'], 'declared-argv', {'kind': 'fixture', 'payload': {'runs': {'run-1': run}}})
        h.observe()

    def refused(self, call):
        with self.assertRaises(WorkflowError) as caught:
            call()
        return caught.exception

    def retried(self):
        h = self.h
        h.first_attempt()
        h.raise_finding()
        token = h.retry()
        h.add_digit_test()
        return token

    # -- the M5 shape end to end ----------------------------------------------------------------------------------------
    def test_a_requested_test_on_a_declared_argv_item_reaches_a_lineage_green_with_the_original_red(self):
        h = self.h
        item_hash = self.item_hash()
        token = self.retried()
        h.extend()  # refused VERIFY_ARGV_UNBOUND before 27i
        green = h.retried_green(token)
        self.assertTrue(green['passed'], green)
        source = green['red_source']
        self.assertEqual((source['lineage'], source['proof_id'], source['prior_attempt'], source['finding_id']),
                         ('reviewer-requested-lineage', h.red['id'], 'attempt-1', FINDING))
        self.assertEqual((source['requested_targets'], source['requested_files']), (['test_digits'], ['test_digits.py']))
        self.assertEqual(self.item_hash(), item_hash, 'no plan amendment: the item hash is unchanged')
        self.assertEqual(green['integrity']['contract']['item_contract_hash'], h.red['integrity']['contract']['item_contract_hash'])
        reds = [p['id'] for p in h.run_state()['verification_proofs'].values() if p.get('phase') == 'RED']
        self.assertEqual(reds, [h.red['id']], 'no new RED')
        read_state(h.root)  # the journal replays it
        # A rerun preflight does not report the admitted requested file as unbound.
        from workflow_lib.run_preflight import preflight
        state = read_state(h.root)
        problems = preflight(h.root, state['data'], state['data']['runs']['run-1']).get('problems') or []
        self.assertNotIn('VERIFY_ARGV_UNBOUND', [p.get('code') for p in problems], problems)

    def item_hash(self):
        from workflow_lib.document_units import digest
        return digest(self.h.run_state()['plan']['work_items'][0])

    # -- guards ---------------------------------------------------------------------------------------------------------
    def test_a_plain_extension_of_an_undeclared_file_still_refuses_verify_argv_unbound(self):
        h = self.h
        self.retried()
        exc = self.refused(lambda: h.extend(finding=None))
        self.assertEqual(exc.code, 'VERIFY_ARGV_UNBOUND')
        self.assertEqual(exc.details.get('unbound_test_paths'), ['test_digits.py'])

    def test_a_reordered_runner_prefix_still_refuses_the_lineage(self):
        h = self.h
        token = self.retried()
        h.extend()
        details = h.assert_needs_red(token, paths=('test_digits.py', 'test_target.py'))
        self.assertIn('trailing', details['lineage_refused'])

    def test_a_changed_existing_test_still_refuses(self):
        h = self.h
        token = self.retried()
        h.extend()
        (h.repo / 'test_target.py').write_text(lineage.LOCKED + '# weakened\n')
        h.git('commit', '-qam', 'change the locked test')
        h.observe()
        self.assert_no_green(token)

    def test_a_removed_existing_test_still_refuses(self):
        h = self.h
        token = self.retried()
        h.extend()
        h.git('rm', '-q', 'test_target.py')
        h.git('commit', '-qm', 'remove the locked test')
        h.observe()
        self.assert_no_green(token)

    def assert_no_green(self, token):
        h = self.h
        try:
            result = h.retried_green(token)
        except WorkflowError:
            result = None
        self.assertFalse((result or {}).get('passed'), result)
        self.assertFalse([p for p in h.run_state()['verification_proofs'].values()
                          if p.get('token') == token and p.get('phase') == 'GREEN'])

    def test_an_unbound_requested_extension_never_recovers_by_amending_the_item(self):
        from workflow_lib.recovery import attach
        argv = ['build', 'extend-tests', '--root', '/control', '--run-id', 'run-1', '--item', 'W1', '--input', 'ext.json',
                '--operation-id', 'ext-1', '--actor-id', 'fixture-author']
        details = {'unbound_test_paths': ['tests/conftest.py'], 'item_id': 'W1', 'source': 'extend-tests',
                   'requested_by_finding': FINDING}
        entries = attach('VERIFY_ARGV_UNBOUND', details, {'root': '/control', 'run_id': 'run-1', 'argv': argv})['recovery']
        self.assertTrue(entries)
        self.assertNotIn('amend-item', [a for e in entries for a in e.get('argv') or []], entries)
        self.assertIn('lineage', ' '.join(e.get('note') or '' for e in entries))
        import run as devflow_run
        for entry in entries:
            devflow_run.build_parser().parse_args(entry['argv'])

    # -- the prior-attempt refusal names its cause and a recovery ---------------------------------------------------------
    def test_a_requested_extension_without_a_passed_prior_attempt_names_the_cause(self):
        h = self.h
        h.first_attempt()
        h.raise_finding()
        h.add_digit_test()
        exc = self.refused(h.extend)  # no retry was issued: there is no active retry of a passed attempt
        self.assertEqual(exc.code, 'TEST_EXTENSION_BLOCKED')
        self.assertEqual(exc.details.get('reason'), 'PRIOR_ATTEMPT_NOT_PASSED', exc.details)
        from workflow_lib.recovery import attach
        argv = ['build', 'extend-tests', '--root', str(h.root), '--run-id', 'run-1', '--item', 'W1', '--input', 'ext.json',
                '--operation-id', 'ext-1', '--actor-id', 'fixture-author']
        entries = attach(exc.code, exc.details, {'root': str(h.root), 'run_id': 'run-1', 'item_id': 'W1', 'argv': argv})['recovery']
        self.assertTrue(entries)
        self.assertNotIn('correct the request', ' '.join(e.get('note') or '' for e in entries))
        self.assertIn(['run', 'retry'], [e['argv'][:2] for e in entries])
        import run as devflow_run
        for entry in entries:
            devflow_run.build_parser().parse_args([a for a in entry['argv']])


class AmendItemActiveAttempt(unittest.TestCase):
    def setUp(self):
        self.h = lineage.RequestedLineage('test_the_t1_shape_end_to_end')
        self.h.setUp()
        self.addCleanup(self.h.doCleanups)

    def test_amend_item_with_an_active_attempt_names_attempt_active_and_run_abandon(self):
        import contextlib
        import io
        import run as devflow_run
        from workflow_lib.gates import amend_approval_subject  # noqa: F401  (the approval route is unchanged)
        h = self.h
        run = h.run_state()
        replacement = dict(run['plan']['work_items'][0])
        replacement['verification_target_ids'] = ['test_target', 'test_more']
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = devflow_run.main(['run', 'amend-item', '--root', str(h.root), '--run-id', 'run-1', '--item-id', 'W1',
                                     '--replacement-json', json.dumps(replacement), '--ruling-json', json.dumps({}),
                                     '--operation-id', 'amend-W1-1'])
        result = json.loads(out.getvalue())
        self.assertEqual(code, 2, result)
        self.assertEqual(result.get('error'), 'ATTEMPT_ACTIVE', result)
        self.assertNotEqual(result.get('error'), 'REQUEST_REJECTED')
        entries = result.get('recovery') or []
        self.assertTrue(entries, result)
        self.assertEqual(entries[0]['argv'][:2], ['run', 'abandon'])
        self.assertIn('attempt-1', entries[0]['argv'])
        self.assertIn('lineage', entries[0]['note'])
        for entry in entries:
            devflow_run.build_parser().parse_args(entry['argv'])


if __name__ == '__main__':
    unittest.main()
