"""Synthetic sealed reports; fixtures never claim live provider observations."""
import copy
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'skills/workflow/scripts'))
from workflow_lib import adversarial_reviews, reviews, store
from workflow_lib.store import WorkflowError
import test_adversarial_reviews as adversarial_fixtures
import test_review_dispatch as dispatch_fixtures
import test_hook_body_refs as body_refs


BLOCKERS = [
    {'reason': 'Required source could not be inspected — 保留.',
     'next_action': 'Restore access and inspect the original source.',
     'evidence': {'paths': ['zeta.py', 'alpha.py'], 'read': False}},
    {'reason': 'An independent oracle is still unavailable.',
     'next_action': 'Obtain the actual independent assessment.'},
]
REVIEWED_FILES = ['tests/zeta.py', 'code.py', 'tests/alpha.py']


class ReviewReportFieldsTests(unittest.TestCase):
    def fixture(self, **fields):
        fixture = dispatch_fixtures.ReviewDispatchTests()
        self.addCleanup(fixture.doCleanups)
        root, repo, request, backend = fixture.native_fixture()
        state = store.read_state(root)
        package = next(iter(state['data']['runs']['run']['review_packages'].values()))
        report = {'package_hash': package['package_hash'], 'perspective': 'security',
                  'diagnostic': True, 'verdict': 'block', 'findings': [], **copy.deepcopy(fields)}
        raw_output = json.dumps(report, ensure_ascii=False)
        backend.invoke.return_value['output'] = raw_output
        receipt = fixture.native_call(root, request, backend)
        self.assertEqual(receipt['status'], 'allow', receipt)
        state = store.read_state(root)
        subject = state['data']['runs']['run']
        # The owned historical fixture omits this normally initialized array.
        subject.setdefault('review_ids', [])
        reviewer = {'role': 'branch', 'actor_id': 'independent', 'tool_available': True,
                    'invocation_ref': receipt['invocation_ref'],
                    'model_invocation_id': receipt['invocation_id']}
        self.assertEqual(receipt['review_report_hash'],
                         adversarial_reviews.seal_actual_report(raw_output))
        return root, state, subject, package, reviewer, report

    def admitted(self, subject, package, reviewer, report):
        # A production refusal is the observed outcome, not an uncaught test error.
        # Fixture/setup/import errors are deliberately not caught here.
        try:
            return 'admitted', reviews.record_review(subject, package['package_hash'], reviewer, report)
        except WorkflowError as exc:
            return exc.code, None

    def replay_both_formats(self, state, subject, report):
        from control_store_fixtures import legacy_root
        from workflow_lib import sqlite_store
        for initialize in (legacy_root, sqlite_store.initialize_store):
            with self.subTest(storage=initialize.__name__), tempfile.TemporaryDirectory() as directory:
                root = Path(directory) / 'control'
                initialize(root)
                data = copy.deepcopy(state['data'])
                data['runs']['run'] = copy.deepcopy(subject)
                store.transact(root, 0, 'synthetic-source', {'kind': 'fixture', 'payload': data})
                event = {'kind': 'review.recorded', 'payload': {'run_id': 'run', 'review': report}}
                first = store.transact(root, 1, 'synthetic-review', event)
                retry = store.transact(root, 1, 'synthetic-review', event)
                self.assertTrue(retry['replayed'])
                rebuilt = store.read_state(root)['data']['runs']['run']
                stored = rebuilt['reviews']['branch'][-1]
                self.assertEqual(stored, first['state']['data']['runs']['run']['reviews']['branch'][-1])
                for field in ('blockers', 'reviewed_files'):
                    if field in report:
                        self.assertEqual(stored[field], report[field])
                self.assertEqual(adversarial_reviews.semantic_report_hash(stored),
                                 subject['model_receipts'][report['model_invocation_id']]['review_report_hash'])
                self.assertFalse(adversarial_reviews.review_coverage(rebuilt, 'branch')['complete'])

    def test_sealed_nonempty_blockers_admitted(self):
        _, state, subject, package, reviewer, report = self.fixture(blockers=BLOCKERS)
        before = copy.deepcopy(report)
        outcome, recorded = self.admitted(subject, package, reviewer, report)
        self.assertEqual(outcome, 'admitted', 'An honest sealed blockers array must survive admission.')
        self.assertEqual(recorded['blockers'], BLOCKERS)
        self.assertEqual(recorded['verdict'], 'block')
        self.assertEqual(report, before)
        recorded['blockers'][0]['evidence']['paths'].append('local-only')
        self.assertEqual(report, before, 'Recorded arrays must not alias the raw report.')
        recorded['blockers'] = copy.deepcopy(BLOCKERS)
        self.replay_both_formats(state, subject, recorded)

    def test_sealed_reviewed_files_preserved(self):
        _, state, subject, package, reviewer, report = self.fixture(reviewed_files=REVIEWED_FILES)
        outcome, recorded = self.admitted(subject, package, reviewer, report)
        self.assertEqual(outcome, 'admitted', 'Nonempty reviewed_files is sealed even without blockers.')
        self.assertEqual(recorded['reviewed_files'], REVIEWED_FILES)
        self.assertNotEqual(recorded['reviewed_files'], sorted(REVIEWED_FILES))
        self.assertEqual(report['reviewed_files'], REVIEWED_FILES)
        self.replay_both_formats(state, subject, recorded)

    def test_changed_blockers_refused(self):
        _, _, subject, package, reviewer, report = self.fixture(blockers=BLOCKERS, reviewed_files=REVIEWED_FILES)
        def changed(case):
            value = copy.deepcopy(report)
            if case == 'reason': value['blockers'][0]['reason'] += ' altered'
            if case == 'next_action': value['blockers'][0]['next_action'] += ' altered'
            if case == 'extra': value['blockers'][0]['evidence']['read'] = True
            if case == 'order': value['blockers'].reverse()
            if case == 'remove': value['blockers'].pop()
            if case == 'files': value['reviewed_files'].reverse()
            return value
        for case in ('reason', 'next_action', 'extra', 'order', 'remove', 'files'):
            with self.subTest(case=case):
                candidate = changed(case)
                self.assertNotEqual(adversarial_reviews.semantic_report_hash(candidate),
                                    subject['model_receipts'][reviewer['model_invocation_id']]['review_report_hash'])
                with self.assertRaises(WorkflowError) as caught:
                    reviews.record_review(subject, package['package_hash'], reviewer, candidate)
                self.assertEqual(caught.exception.code, 'ADVERSARIAL_REVIEW_BLOCKED')

    def test_malformed_report_fields_refused(self):
        _, _, subject, package, reviewer, report = self.fixture()
        cases = [('blockers', value) for value in (None, {}, 'block', [None],
                 [{'reason': 'why'}], [{'next_action': 'retry'}],
                 [{'reason': ' ', 'next_action': 'retry'}], [{'reason': 'why', 'next_action': ''}])]
        cases += [('reviewed_files', value) for value in (None, {}, 'code.py', [None], [''], ['  '], [3])]
        for field, value in cases:
            with self.subTest(field=field, value=value):
                candidate = {**copy.deepcopy(report), field: copy.deepcopy(value)}
                # A synthetic provider can seal malformed JSON fields; admission
                # must validate the schema independently of matching the seal.
                subject['model_receipts'][reviewer['model_invocation_id']]['review_report_hash'] = (
                    adversarial_reviews.seal_actual_report(json.dumps(candidate)))
                with self.assertRaises((WorkflowError, ValueError)):
                    reviews.record_review(subject, package['package_hash'], reviewer, candidate)
        for fields in ({}, {'blockers': [], 'reviewed_files': []}):
            candidate = {**copy.deepcopy(report), **fields}
            subject['model_receipts'][reviewer['model_invocation_id']]['review_report_hash'] = (
                adversarial_reviews.seal_actual_report(json.dumps(candidate)))
            recorded = reviews.record_review(subject, package['package_hash'], reviewer, candidate)
            for field in ('blockers', 'reviewed_files'):
                if field in fields:
                    self.assertEqual(recorded.get(field), fields[field])
                else:
                    self.assertNotIn(field, recorded)

    def test_other_hash_consumers_bind_complete_report(self):
        from workflow_lib.finding_index import _recorded_review
        from workflow_lib.review_authorizations import acceptance_report_hash
        subject, package, reports = adversarial_fixtures.AdversarialReviewTests().fixture()
        report = reports[-1]
        report.update(verdict='block', blockers=copy.deepcopy(BLOCKERS), reviewed_files=REVIEWED_FILES[:])
        subject['reviews'] = {'item': [report]}
        receipt = subject['model_receipts'][report['model_invocation_id']]
        receipt['review_report_hash'] = adversarial_reviews.semantic_report_hash(report)
        self.assertEqual(_recorded_review(subject, report['review_id'])[0], report)
        seal = acceptance_report_hash(report)
        for field in ('blockers', 'reviewed_files'):
            altered = copy.deepcopy(report)
            if field == 'blockers': altered[field][0]['reason'] += ' changed after recording'
            else: altered[field].reverse()
            self.assertNotEqual(acceptance_report_hash(altered), seal)
            stored = copy.deepcopy(subject)
            stored['reviews']['item'][0] = altered
            with self.subTest(field=field), self.assertRaises(WorkflowError) as caught:
                _recorded_review(stored, altered['review_id'])
            self.assertEqual(caught.exception.code, 'FINDING_INDEX_BLOCKED')


class Report(body_refs._Report):
    def key(self, test):
        return test.id().replace('__main__.', 'test_review_report_fields.')


if __name__ == '__main__':
    result = unittest.TextTestRunner(stream=sys.stderr, resultclass=Report, verbosity=2).run(
        unittest.defaultTestLoader.loadTestsFromTestCase(ReviewReportFieldsTests))
    print(json.dumps({'schema': 'devflow-test-report-v2', 'tests': list(result.rows.values())}))
    raise SystemExit(0 if result.wasSuccessful() else 1)
