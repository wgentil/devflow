"""Task 27i item 4 (W8-F2 / M5, ruling IA2, coordinator rulings of round 0b).

(a) Coverage is the union: a behavior of the item's implementation contract is RED-covered when one of its targets
failed by assertion in the RED being recorded, or in a valid retained RED (task 27f G2, option A: a passed, fresh RED of an
earlier attempt whose bound test files and runner are byte-identical). A RED where some behavior is covered by neither (a
placeholder that made it pass) is refused with BEHAVIOR_RED_MISSING before any GREEN; the recovery fixes the placeholder
and records RED again. The review package runs the same check as a guard.

(b) `run approve` kind red-evidence-decision records the person's decision for a named behavior. Only choice
accept-without-red lets the test-quality validator accept that behavior (red_exemption), never while a RED qualifies;
the evidence and the report disclose it as "accepted without RED", and it stays a failing stop outside the AUT-10 list.
The contract-merge route (folding an uncovered behavior into another) needs the same recorded decision."""
import copy
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/workflow/scripts'))
sys.path.insert(1, str(ROOT / 'tests'))  # M5: the scripts directory stays at sys.path[0]
from workflow_lib.store import WorkflowError, read_state, transact  # noqa: E402
import test_reviewer_requested_lineage as lineage  # noqa: E402
import test_task27f_retained_red as retained  # noqa: E402

DIGITS31 = lineage.DIGITS % '31'


def contract(behaviors):
    return {'scope': {'role': 'item', 'item_id': 'W1'}, 'schema_version': 1,
            'behaviors': [{'id': b, 'text': 'Behavior ' + b + '.', 'target_ids': list(t), 'authority_refs': ['spec:fixture-approved-spec#R1']}
                          for b, t in behaviors]}


class RedTimeCoverage(unittest.TestCase):
    def setUp(self):
        self.h = lineage.RequestedLineage('test_the_t1_shape_end_to_end')
        self.h.setUp()
        self.addCleanup(self.h.doCleanups)

    def set_contract(self, behaviors, targets=None):
        h = self.h
        state = read_state(h.root)
        run = state['data']['runs']['run-1']
        run.setdefault('implementation_contracts', {})['item:W1'] = contract(behaviors)
        if targets is not None:
            run['plan']['work_items'][0]['verification_target_ids'] = list(targets)
        h.ops += 1
        transact(h.root, state['version'], 'contract-%d' % h.ops, {'kind': 'fixture', 'payload': {'runs': {'run-1': run}}})

    def red(self, token='attempt-1', paths=('test_target.py',), targets=('test_target',)):
        return self.h.capture(token, 'RED', paths, targets)

    def test_a_first_red_where_a_behavior_already_passes_is_refused(self):
        self.set_contract([('B1', ['test_target']), ('B2', ['test_neighbour'])], ['test_target', 'test_neighbour'])
        with self.assertRaises(WorkflowError) as caught:
            self.red(targets=('test_target', 'test_neighbour'))
        error = caught.exception
        self.assertEqual((error.code, error.details.get('reason'), error.details.get('behaviors')),
                         ('TEST_INTEGRITY_BLOCKED', 'BEHAVIOR_RED_MISSING', ['B2']))
        self.assertFalse([p for p in self.h.run_state()['verification_proofs'].values() if p.get('phase') == 'RED'])
        from workflow_lib.recovery import attach
        entries = attach(error.code, error.details, {'root': str(self.h.root), 'run_id': 'run-1', 'item_id': 'W1',
                                                     'attempt_id': 'attempt-1'})['recovery']
        self.assertTrue(entries)
        self.assertIn('placeholder', entries[0]['note'])
        self.assertEqual(entries[0]['argv'][:2], ['build', 'verify'])
        self.assertIn('red', entries[0]['argv'])
        import run as devflow_run
        for entry in entries:
            devflow_run.build_parser().parse_args(entry['argv'])

    def test_a_first_red_covering_every_behavior_is_recorded(self):
        self.set_contract([('B1', ['test_target'])])
        self.assertTrue(self.red()['passed'])

    def retry_with_new_failing_target(self, change_runner=False):
        h = self.h
        self.set_contract([('B1', ['test_target'])])
        h.first_attempt()
        h.raise_finding()
        token = h.retry()
        (h.repo / 'test_digits.py').write_text(DIGITS31)
        h.git('add', 'test_digits.py')
        if change_runner:
            (h.repo / 'run_tests.py').write_text(lineage.RUNNER + '# changed\n')
            h.git('add', 'run_tests.py')
        h.git('commit', '-qm', 'test: a failing digits case')
        h.observe()
        h.extend(finding=None)
        self.set_contract([('B1', ['test_target']), ('B3', ['test_digits'])])
        return token

    def test_a_retry_red_failing_only_the_new_target_is_accepted_with_a_retained_red(self):
        token = self.retry_with_new_failing_target()
        result = self.red(token, ('test_target.py', 'test_digits.py'), ('test_target', 'test_digits'))
        self.assertTrue(result['passed'], result)

    def test_a_retained_red_whose_runner_changed_does_not_count(self):
        token = self.retry_with_new_failing_target(change_runner=True)
        with self.assertRaises(WorkflowError) as caught:
            self.red(token, ('test_target.py', 'test_digits.py'), ('test_target', 'test_digits'))
        self.assertEqual((caught.exception.details.get('reason'), caught.exception.details.get('behaviors')),
                         ('BEHAVIOR_RED_MISSING', ['B1']))


class PackageGuard(unittest.TestCase):
    """The package runs the same check: a contract recorded after GREEN names a behavior no RED covers."""

    def setUp(self):
        self.h = lineage.RequestedLineage('test_the_t1_shape_end_to_end')
        self.h.setUp()
        self.addCleanup(self.h.doCleanups)
        h = self.h
        state = read_state(h.root)
        run = state['data']['runs']['run-1']
        run['plan']['work_items'][0]['verification_target_ids'] = ['test_target', 'test_neighbour']
        transact(h.root, state['version'], 'targets', {'kind': 'fixture', 'payload': {'runs': {'run-1': run}}})
        self.red = h.capture('attempt-1', 'RED', ('test_target.py',), ('test_target', 'test_neighbour'))
        (h.repo / 'value.txt').write_text('30')
        h.git('commit', '-qam', 'fix')
        self.green = h.capture('attempt-1', 'GREEN', ('test_target.py',), ('test_target', 'test_neighbour'))
        h.result('attempt-1', self.green['id'])
        h.red = self.red
        RedTimeCoverage.set_contract(self, [('B1', ['test_target']), ('B2', ['test_neighbour'])])

    def test_the_package_refuses_an_uncovered_behavior(self):
        with self.assertRaises(WorkflowError) as caught:
            self.h.package(self.green['id'])
        error = caught.exception
        self.assertEqual((error.code, error.details.get('reason'), error.details.get('behavior_id')),
                         ('TEST_QUALITY_BLOCKED', 'RED_EVIDENCE_UNAVAILABLE', 'B2'))

    def test_a_recorded_accept_without_red_decision_lets_the_package_through(self):
        approve(self.h, 'B2', 'accept-without-red', ['test_neighbour'])
        self.assertTrue(self.h.package(self.green['id'])['package_hash'])

    def test_another_choice_does_not(self):
        approve(self.h, 'B2', 'stop', ['test_neighbour'])
        with self.assertRaises(WorkflowError):
            self.h.package(self.green['id'])


def approve(h, behavior, choice, targets, item='W1'):
    import contextlib
    import io
    import json
    import tempfile
    import run as devflow_run
    record = {'kind': 'red-evidence-decision', 'actor_id': 'fixture-user',
              'provenance': {'kind': 'user-message', 'ref': 'fixture-decision'},
              'subject': {'run_id': 'run-1', 'item_id': item, 'behavior_id': behavior, 'target_ids': list(targets),
                          'choice': choice}}
    with tempfile.NamedTemporaryFile('w', suffix='.json', delete=False) as handle:
        json.dump(record, handle)
    out = io.StringIO()
    h.ops += 1
    with contextlib.redirect_stdout(out):
        code = devflow_run.main(['run', 'approve', '--root', str(h.root), '--run-id', 'run-1', '--input', handle.name,
                                 '--operation-id', 'approve-%d' % h.ops])
    Path(handle.name).unlink()
    result = json.loads(out.getvalue())
    return code, result


class RecordedDecision(unittest.TestCase):
    def test_the_approve_kind_records_a_named_behavior_and_refuses_an_unknown_choice(self):
        h = lineage.RequestedLineage('test_the_t1_shape_end_to_end')
        h.setUp()
        self.addCleanup(h.doCleanups)
        code, result = approve(h, 'B2', 'accept-without-red', ['test_neighbour'])
        self.assertEqual(code, 0, result)
        self.assertEqual(result['approval']['kind'], 'red-evidence-decision')
        code, result = approve(h, 'B2', 'pretend-it-was-red', ['test_neighbour'])
        self.assertEqual((code, result.get('error')), (2, 'HUMAN_APPROVAL_INVALID'), result)

    def decision(self, subject, behavior='basic', choice='accept-without-red', item='W3'):
        from workflow_lib.human_approvals import record_human_approval, approval_key
        sub = {'run_id': subject.get('id'), 'item_id': item, 'behavior_id': behavior, 'target_ids': ['t_' + behavior],
               'choice': choice}
        updated = record_human_approval(subject, {'kind': 'red-evidence-decision', 'subject': sub, 'actor_id': 'person',
                                                  'provenance': {'kind': 'user-message', 'ref': 'm'}})
        return updated, approval_key('red-evidence-decision', sub)

    def test_the_validator_accepts_an_exempted_behavior_only_with_the_decision(self):
        from workflow_lib.test_challenges import validate_test_quality
        subject, package, report = retained.fixture(in_place=True)
        subject['id'] = 'run'
        for row in report['test_quality']['behaviors']:
            if row['id'] in ('basic', 'empty'):
                row['incorrect_behaviors'] = []
        subject, basic = self.decision(subject, 'basic')
        subject, empty = self.decision(subject, 'empty')
        report['test_quality']['behaviors'][0]['red_exemption'] = basic
        report['test_quality']['behaviors'][1]['red_exemption'] = empty
        result = validate_test_quality(subject, package, report)
        self.assertEqual(result['behaviors']['W3:basic'].get('evidence'), 'accepted without RED')
        self.assertEqual(result.get('red_exemptions'), {'W3:basic': basic, 'W3:empty': empty})
        bare = copy.deepcopy(report)
        bare['test_quality']['behaviors'][0].pop('red_exemption')
        with self.assertRaises(WorkflowError) as caught:
            validate_test_quality(subject, package, bare)
        self.assertEqual(caught.exception.details.get('reason'), 'RED_EVIDENCE_UNAVAILABLE')
        forged = copy.deepcopy(report)
        forged['test_quality']['behaviors'][0]['red_exemption'] = '0' * 64
        with self.assertRaises(WorkflowError):
            validate_test_quality(subject, package, forged)

    def test_an_exemption_never_stands_in_for_a_red_that_exists(self):
        from workflow_lib.test_challenges import validate_test_quality
        subject, package, report = retained.fixture()  # r1 qualifies for basic
        subject['id'] = 'run'
        subject, basic = self.decision(subject, 'basic')
        report['test_quality']['behaviors'][0]['incorrect_behaviors'] = []
        report['test_quality']['behaviors'][0]['red_exemption'] = basic
        with self.assertRaises(WorkflowError) as caught:
            validate_test_quality(subject, package, report)
        self.assertNotEqual(caught.exception.details.get('reason'), 'RED_EVIDENCE_UNAVAILABLE')

    def test_the_recoveries_name_the_approve_kind_and_it_stays_outside_the_aut10_list(self):
        import run as devflow_run
        from workflow_lib.recovery import attach
        from workflow_lib.stop_taxonomy import classify_stop
        details = {'reason': 'RED_EVIDENCE_UNAVAILABLE', 'item_id': 'W3', 'behavior_id': 'basic', 'target_ids': ['t_basic'],
                   'field': 'x', 'perspective': 'test'}
        recovery = attach('TEST_QUALITY_BLOCKED', details, retained.CTX)['recovery']
        self.assertEqual((recovery[0]['kind'], recovery[0]['decision']), ('human-decision', 'red-evidence-decision'))
        self.assertEqual(recovery[0]['argv'][:2], ['run', 'approve'])
        given = recovery[0]['inputs']['--input']
        self.assertEqual((given['kind'], given['subject']['behavior_id'], given['subject']['item_id']),
                         ('red-evidence-decision', 'basic', 'W3'))
        devflow_run.build_parser().parse_args(recovery[0]['argv'])
        stop = {'run_id': 'run', 'reason_code': 'TEST_QUALITY_BLOCKED', 'result': 'error', 'recovery': recovery,
                'argv': retained.CTX['argv']}
        self.assertEqual(classify_stop(stop, []), {'class': 'human-approval', 'decision': 'red-evidence-decision',
                                                   'reason_code': 'TEST_QUALITY_BLOCKED', 'outside_spec_list': True})

    def test_the_report_discloses_accepted_without_red(self):
        from workflow_lib.stop_taxonomy import journal_records
        h = lineage.RequestedLineage('test_the_t1_shape_end_to_end')
        h.setUp()
        self.addCleanup(h.doCleanups)
        approve(h, 'B2', 'accept-without-red', ['test_neighbour'])
        rows = [r for r in journal_records(h.root, 'run-1') if r['kind'] == 'red-evidence-decision']
        self.assertEqual(len(rows), 1, rows)
        self.assertEqual((rows[0]['item'], rows[0]['subject']), ('W1', 'B2'))
        # Task 27j item 6 (M6-R1): no test review applied it, so it is disclosed as recorded, not applied.
        self.assertIn('red-evidence decision recorded, not applied', rows[0].get('disclosure', ''))


class ContractMerge(unittest.TestCase):
    def merged(self, in_place=True):
        from workflow_lib.implementation_contracts import contract_admission
        subject, _, _ = retained.fixture(in_place=in_place)
        subject['id'] = 'run'
        old = subject['implementation_contracts']['item:W3']
        record = {k: copy.deepcopy(v) for k, v in old.items() if k not in ('bindings', 'intent_hash', 'contract_hash', 'schema_version')}
        record['behaviors'] = [b for b in record['behaviors'] if b['id'] != 'empty']
        record['behaviors'][0] = {**record['behaviors'][0], 'target_ids': ['t_basic', 't_empty']}
        record['previous_contract_hash'] = old['contract_hash']
        return subject, record, contract_admission

    def test_folding_an_uncovered_behavior_needs_the_recorded_decision(self):
        subject, record, admission = self.merged()
        for proof in subject['verification_proofs'].values():  # no RED ever failed t_empty
            outcomes = proof['integrity']['outcomes']
            if 't_empty' in outcomes:
                outcomes['t_empty'] = 'passed'
        with self.assertRaises(WorkflowError) as caught:
            admission(subject, record)
        error = caught.exception
        self.assertEqual((error.code, error.details.get('reason'), error.details.get('behavior_ids')),
                         ('IMPLEMENTATION_CONTRACT_BLOCKED', 'RED_EVIDENCE_DECISION_REQUIRED', ['empty']))
        from workflow_lib.recovery import attach
        entry = attach(error.code, error.details, retained.CTX)['recovery'][0]
        self.assertEqual((entry['kind'], entry['decision'], entry['argv'][:2]), ('human-decision', 'red-evidence-decision', ['run', 'approve']))
        subject, _ = RecordedDecision.decision(self, subject, 'empty', 'restructure')
        admission(subject, record)

    def test_folding_a_covered_behavior_needs_no_decision(self):
        subject, record, admission = self.merged(in_place=False)
        admission(subject, record)  # r1, a valid retained RED (bound files and runner unchanged), failed t_empty


if __name__ == '__main__':
    unittest.main()
