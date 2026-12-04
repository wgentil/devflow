"""Task 27g F4 (ruling BX4): a reviewer question keeps blocking (only a person answers it); the stop it causes is that
human decision, and the review that opened it says so.

walkthrough6: the code review recorded a deferred minor finding with a `question`. The question invalidated the item's
GREEN and reviews, and the next `review dispatch` refused REVIEW_PREREQUISITES_REQUIRED with a reviewer-question-answer
entry and a `question:` blocker. The taxonomy did not map that code to the decision, so the stop counted as a defect; and
the review record said nothing about the question it opened."""
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/workflow/scripts'))
sys.path.insert(0, str(ROOT / 'tests'))
import test_stop_taxonomy as taxonomy  # noqa: E402
from test_stop_taxonomy import RUN, rec, defects_of  # noqa: E402

QUESTION = 'finding:W1-CODE-1'


def dispatch_stop(questions=True, op='dispatch-item-W1-test-1'):
    from workflow_lib.prerequisite_recovery import decorate
    named = decorate({'status': 'block', 'reason_codes': ['BUSINESS_CLARIFICATION_REQUIRED'],
                      'questions': [{'id': QUESTION, 'version': 1}] if questions else [], 'missing_checks': []},
                     '/control', RUN)
    return {'source': 'cli', 'operation_id': op, 'run_id': RUN, 'work_item': 'W1', 'reason_code': 'REVIEW_PREREQUISITES_REQUIRED',
            'argv': ['review', 'dispatch', '--root', '/control', '--run-id', RUN, '--input', 'd.json', '--operation-id', op],
            'recovery': named['recovery'], 'blocker_ids': named['blocker_ids'], 'result': 'error'}


class Classification(unittest.TestCase):
    def test_a_dispatch_refused_for_a_pending_question_is_the_reviewer_question_answer(self):
        from workflow_lib.stop_taxonomy import classify_stop
        self.assertEqual(classify_stop(dispatch_stop(), []),
                         {'class': 'human-approval', 'decision': 'reviewer-question-answer',
                          'reason_code': 'REVIEW_PREREQUISITES_REQUIRED'})

    def test_without_a_question_blocker_it_is_not_that_decision(self):
        from workflow_lib.stop_taxonomy import classify_stop
        stop = dispatch_stop()
        stop['blocker_ids'] = [b for b in stop['blocker_ids'] if not b.startswith('question:')]
        self.assertNotEqual(classify_stop(stop, []).get('decision'), 'reviewer-question-answer')


class Report(unittest.TestCase):
    make, row, report = taxonomy.ApprovalMatching.make, taxonomy.ApprovalMatching.row, taxonomy.ApprovalMatching.report

    def test_the_w6_dispatch_stop_is_resolved_by_the_answer_record(self):
        root = self.make()
        stop = dispatch_stop()
        self.row(root, stop['argv'], 'error', reason_code=stop['reason_code'], recovery=stop['recovery'],
                 blocker_ids=stop['blocker_ids'], work_item='W1')
        answer = self.row(root, ['enforcement', 'answer', '--root', '/control', '--input', 'answer.json',
                                 '--operation-id', 'answer-finding-W1-CODE-1-v1'], run_id=None)
        report = self.report(root, [rec('reviewer-question-answer', QUESTION, answer, item='W1')], {'W1': 1})
        self.assertEqual((defects_of(report), report['human_approvals_per_item']), ([], {'W1': 1}))
        stop_rows = [s for s in report['stops'] if s.get('source') == 'cli']
        self.assertEqual([(s['class'], s.get('decision'), s.get('resolved_by')) for s in stop_rows],
                         [('human-approval', 'reviewer-question-answer', answer)])


def subject():
    return {'id': RUN, 'source_identity': 'src-1', 'plan': {'spec_hash': 'spec-1', 'work_items': [{'id': 'W1', 'dependencies': []}, {'id': 'W2', 'dependencies': []}]},
            'verification_proofs': {'red-1': {'id': 'red-1', 'phase': 'RED', 'item_id': 'W1', 'passed': True},
                                    'green-1': {'id': 'green-1', 'phase': 'GREEN', 'item_id': 'W1', 'passed': True},
                                    'green-2': {'id': 'green-2', 'phase': 'GREEN', 'item_id': 'W2', 'passed': True}},
            'verifier_proofs': {'green-1': {'item_id': 'W1', 'passed': True}},
            'reviews': {'item': [{'review_id': 'rev-code', 'item_id': 'W1', 'fresh': True},
                                 {'review_id': 'rev-w2', 'item_id': 'W2', 'fresh': True}]}}


def asked(before):
    from workflow_lib.clarifications import record_question
    return record_question(before, {'id': QUESTION, 'text': 'Should trailing hyphens be kept?', 'scope': ['W1'],
                                    'source_identity': 'src-1', 'spec_hash': 'spec-1'})


class Announcement(unittest.TestCase):
    def test_a_newly_opened_question_is_announced_with_its_decision_and_what_it_invalidated(self):
        from workflow_lib.prerequisite_recovery import questions_opened
        before = subject()
        opened = questions_opened(before, asked(before), '/control', RUN)
        self.assertEqual([row['id'] for row in opened], [QUESTION])
        row = opened[0]
        self.assertEqual((row['version'], row['item_ids']), (1, ['W1']))
        self.assertEqual(row['invalidated'], {'proofs': ['green-1', 'red-1'], 'reviews': ['rev-code']})
        self.assertEqual([(e['kind'], e['decision']) for e in row['recovery']], [('human-decision', 'reviewer-question-answer')])
        self.assertEqual(row['recovery'][0]['inputs']['--input']['id'], QUESTION)
        import run as devflow_run
        devflow_run.build_parser().parse_args(row['recovery'][0]['argv'])
        self.assertEqual(questions_opened(before, before, '/control', RUN), [])

    def test_review_dispatch_output_carries_questions_opened(self):
        from commands import review
        before = subject()
        after = asked(before)
        states = iter([{'data': {'runs': {RUN: before}}}, {'data': {'runs': {RUN: after}}}])
        parsed = SimpleNamespace(command='review', review_command='dispatch', root='/control', run_id=RUN, input='d.json',
                                 operation_id='dispatch-item-W1-code-1')
        with mock.patch.object(review, 'cli_json_file', return_value={'run_id': RUN}), \
                mock.patch.object(review, 'read_current', side_effect=lambda *a, **k: next(states)), \
                mock.patch('workflow_lib.review_dispatch.dispatch_workflow_review',
                           return_value={'status': 'allow', 'review_report_hash': 'h'}):
            result = review.dispatch(parsed)
        self.assertEqual([row['id'] for row in result['questions_opened']], [QUESTION])


if __name__ == '__main__':
    unittest.main()
