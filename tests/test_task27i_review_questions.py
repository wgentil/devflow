"""Task 27i-2 item 2 (M5-F1, ruling IB3).

(a) A passing review whose deferred minor/info finding carries a `question` contradicts the report contract (a deferred
finding does not block, a question says business intent is missing). `review record` refuses it with a named reason and a
redispatch recovery, before anything is recorded; a blocking finding with a question still records the clarification.

(b) `run next` with every item complete names what is pending: each blocking question with the person's answer, and the
next review phase as a `review package` command, never only `run status`."""
import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/workflow/scripts'))
sys.path.insert(1, str(ROOT / 'tests'))
import run as devflow_run  # noqa: E402
from test_refusal_recovery import assert_entry_parses  # noqa: E402
from workflow_lib.recovery import attach  # noqa: E402
from workflow_lib.store import WorkflowError, transact  # noqa: E402

PLAN = {'spec_hash': 'spec', 'work_items': [{'id': 'W1', 'kind': 'code', 'requirement_ids': ['R1'], 'dependencies': []},
                                             {'id': 'W2', 'kind': 'code', 'requirement_ids': ['R1'], 'dependencies': ['W1']}]}


def _plan_hash(plan):
    return hashlib.sha256(json.dumps(plan, sort_keys=True, ensure_ascii=False, separators=(',', ':')).encode()).hexdigest()


def finding(**overrides):
    return {'id': 'W1-CODE-2', 'severity': 'info', 'path': 'tools/runner.py', 'line': 3, 'evidence_refs': ['package:p'],
            'failure_scenario': 'The runner may differ from the shipped one.', 'impact': 'Tooling drift.',
            'requested_correction': 'Compare the runner hash.',
            'disposition': {'status': 'deferred', 'reason': 'No behavior impact.'}, **overrides}


class DeferredQuestion(unittest.TestCase):
    def record(self, report):
        from workflow_lib.reviews import record_review
        package = {'package_hash': 'p', 'role': 'branch', 'plan_hash': _plan_hash(PLAN), 'spec_hash': 'spec'}
        run = {'id': 'run', 'actors': {'implementer': 'impl'}, 'plan': PLAN, 'review_packages': {'p': package},
               'reviews': {}, 'review_ids': []}
        reviewer = {'role': 'branch', 'actor_id': 'reviewer', 'invocation_ref': 'ref', 'tool_available': True}
        return record_review(run, 'p', reviewer, {'package_hash': 'p', 'perspective': 'code', **report})

    def refusal(self, report):
        with self.assertRaises(WorkflowError) as caught:
            self.record(report)
        return caught.exception

    def test_a_question_on_a_deferred_finding_of_a_passing_review_is_refused(self):
        error = self.refusal({'verdict': 'pass', 'findings': [finding(question='Has the runner hash been compared?')]})
        self.assertEqual(error.code, 'ADVERSARIAL_REVIEW_BLOCKED')
        self.assertEqual(error.details['reason'], 'REVIEW_FINDING_QUESTION_DEFERRED')
        self.assertEqual(error.details['field'], 'findings[0].question')
        self.assertEqual(error.details['finding_id'], 'W1-CODE-2')
        context = {'root': '/control', 'run_id': 'run', 'argv': ['review', 'record', '--root', '/control', '--run-id', 'run']}
        recovery = attach(error.code, error.details, context)['recovery']
        self.assertEqual(recovery[0]['argv'][:2], ['review', 'dispatch'])
        self.assertIn('question', json.dumps(recovery[0]['inputs']))
        for entry in recovery:
            assert_entry_parses(self, entry)
            devflow_run.build_parser().parse_args(entry['argv'])

    def test_the_redispatch_then_record_is_agent_recovered(self):
        error = self.refusal({'verdict': 'pass', 'findings': [finding(question='Which runner?')]})
        argv = ['review', 'record', '--root', '/control', '--run-id', 'run', '--package-hash', 'p']
        recovery = attach(error.code, error.details, {'root': '/control', 'run_id': 'run', 'argv': argv})['recovery']
        from workflow_lib.stop_taxonomy import classify_stop
        stop = {'source': 'cli', 'run_id': 'run', 'argv': argv, 'reason_code': error.code, 'recovery': recovery,
                'result': 'error', 'operation_id': 'rec-1', 'perspective': 'code'}
        record = [token if token != '<package-hash>' else 'p' for token in recovery[0]['then']]
        later = [{'source': 'cli', 'run_id': 'run', 'argv': recovery[0]['argv'], 'result': 'ok', 'operation_id': 'd-2'},
                 {'source': 'cli', 'run_id': 'run', 'argv': record, 'result': 'ok', 'operation_id': 'rec-2',
                  'perspective': 'code'}]
        self.assertEqual(classify_stop(stop, later)['class'], 'agent-recovered')

    def test_a_deferred_finding_without_a_question_is_not_this_refusal(self):
        try:
            self.record({'verdict': 'pass', 'findings': [finding()]})
        except (WorkflowError, ValueError) as exc:
            self.assertNotEqual(getattr(exc, 'details', {}).get('reason') if isinstance(exc, WorkflowError) else None,
                                'REVIEW_FINDING_QUESTION_DEFERRED')

    def test_a_blocking_finding_may_carry_a_question(self):
        blocking = finding(severity='important', question='Which retention rule applies?')
        blocking.pop('disposition')
        try:
            self.record({'verdict': 'request-changes', 'findings': [blocking]})
        except (WorkflowError, ValueError) as exc:
            self.assertNotEqual(getattr(exc, 'details', {}).get('reason') if isinstance(exc, WorkflowError) else None,
                                'REVIEW_FINDING_QUESTION_DEFERRED')

    def test_ingest_still_turns_a_blocking_question_into_a_clarification(self):
        from workflow_lib.adversarial_reviews import ingest_report_findings
        subject = {'id': 'run', 'plan': PLAN, 'source_identity': 'src', 'unresolved_findings': [], 'clarifications': {},
                   'spec_approval': {'content_hash': 'h'}}
        blocking = finding(severity='important', question='Which retention rule applies?', item_id='W1')
        blocking.pop('disposition')
        review = {'review_id': 'r1', 'role': 'item', 'item_id': 'W1', 'perspective': 'code', 'package_hash': 'p',
                  'verdict': 'request-changes', 'findings': [blocking]}
        updated = ingest_report_findings(subject, review)
        self.assertEqual(updated['clarifications']['finding:W1-CODE-2']['status'], 'pending')


def _complete_run(questions=None, reviews=None):
    run = {'id': 'run', 'status': 'active', 'host_protocol_version': 1, 'actors': {'implementer': 'impl'},
           'repositories': {'repo': {'location': '/tmp/project'}}, 'plan': PLAN,
           'items': {'W1': {'status': 'complete', 'attempts': [{'token': 't1', 'status': 'passed'}]},
                     'W2': {'status': 'complete', 'attempts': [{'token': 't2', 'status': 'passed'}]}},
           'clarifications': questions or {}, 'reviews': reviews or {}}
    return run


QUESTION = {'finding:W1-CODE-2': {'id': 'finding:W1-CODE-2', 'version': 1, 'status': 'pending',
                                  'text': 'Has the runner hash been compared?', 'scope': ['W1']}}


class NoEligibleWork(unittest.TestCase):
    def refusal(self, run):
        from workflow_lib.runs import no_eligible_work
        error = no_eligible_work(run)
        self.assertIsInstance(error, WorkflowError)
        self.assertEqual(error.code, 'NO_ELIGIBLE_WORK')
        argv = ['run', 'next', '--root', '/control', '--run-id', 'run']
        return error, attach(error.code, error.details, {'root': '/control', 'run_id': 'run', 'argv': argv})

    def test_a_pending_question_is_named_with_the_persons_answer(self):
        error, attached = self.refusal(_complete_run(QUESTION))
        self.assertIn('question:finding:W1-CODE-2', attached['blocker_ids'])
        first = attached['recovery'][0]
        self.assertEqual((first['kind'], first['decision']), ('human-decision', 'reviewer-question-answer'))
        self.assertEqual(first['argv'][:2], ['enforcement', 'answer'])
        self.assertEqual(first['inputs']['--input']['id'], 'finding:W1-CODE-2')
        self.assertIn('phase:item-review', attached['blocker_ids'])
        self.assertEqual(attached['recovery'][-1]['argv'][:2], ['review', 'package'])
        for entry in attached['recovery']:
            assert_entry_parses(self, entry)
        from workflow_lib.stop_taxonomy import classify_stop
        stop = {'source': 'cli', 'run_id': 'run', 'argv': ['run', 'next', '--root', '/control', '--run-id', 'run'],
                'reason_code': 'NO_ELIGIBLE_WORK', 'recovery': attached['recovery'],
                'blocker_ids': attached['blocker_ids'], 'result': 'error'}
        self.assertEqual(classify_stop(stop, [])['class'], 'human-approval')

    def test_with_no_question_the_recovery_is_the_next_review_package(self):
        error, attached = self.refusal(_complete_run())
        kinds = [entry['argv'][:2] for entry in attached['recovery']]
        self.assertEqual(kinds, [['review', 'package']])
        package = attached['recovery'][0]['argv']
        self.assertEqual(package[package.index('--role') + 1], 'item')
        self.assertEqual(package[package.index('--item') + 1], 'W1')
        self.assertNotIn(['run', 'status'], kinds)
        assert_entry_parses(self, attached['recovery'][0])

    def test_reviewed_items_point_to_the_branch_review(self):
        reviews = {'item': [{'item_id': 'W1', 'verdict': 'pass', 'fresh': True},
                            {'item_id': 'W2', 'verdict': 'pass', 'fresh': True}]}
        error, attached = self.refusal(_complete_run(reviews=reviews))
        package = attached['recovery'][-1]['argv']
        self.assertEqual(package[package.index('--role') + 1], 'branch')
        self.assertIn('phase:branch-review', attached['blocker_ids'])

    def test_incomplete_items_keep_the_dependency_recovery(self):
        from workflow_lib.runs import no_eligible_work
        run = _complete_run()
        run['items']['W2']['status'] = 'blocked'
        error = no_eligible_work(run)
        self.assertEqual(error.code, 'NO_ELIGIBLE_WORK')
        self.assertNotIn('questions', error.details or {})


class RunNextCommand(unittest.TestCase):
    def test_run_next_names_the_pending_question(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name) / 'control'
        transact(root, 0, 'seed', {'kind': 'fixture', 'payload': {'runs': {'run': _complete_run(QUESTION)}}})
        result = subprocess.run([sys.executable, '-B', str(ROOT / 'skills/workflow/scripts/run.py'), 'run', 'next',
                                 '--root', str(root), '--run-id', 'run', '--operation-id', 'probe-next-1'],
                                capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 0)
        body = json.loads(result.stdout or result.stderr)
        self.assertEqual(body.get('error'), 'NO_ELIGIBLE_WORK', body)
        self.assertNotEqual([entry['argv'][:2] for entry in body['recovery']], [['run', 'status']])
        text = json.dumps(body)
        self.assertIn('question:finding:W1-CODE-2', text)
        self.assertIn('reviewer-question-answer', text)


if __name__ == '__main__':
    unittest.main()
