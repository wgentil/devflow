"""D12, ruling AL3: a question answered material=false that changes no test path, target, test bytes, runner, argv or
verification input does not change the RED/GREEN verification contract, so the existing RED stays the baseline. A
material answer, or any change to those inputs, still changes the contract and still needs a new RED."""
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'skills/workflow/scripts'))
from workflow_lib.store import WorkflowError, read_state, transact
import test_evidence

SCRIPT = """import json
from pathlib import Path
outcome='passed';phase=None
try: assert Path('value.txt').read_text() == '30'
except AssertionError: outcome='failed';phase='test-assertion'
print(json.dumps({'schema':'devflow-test-report-v2','tests':[{'id':'test_target','outcome':outcome,'failure_phase':phase}]}))
raise SystemExit(0 if outcome=='passed' else 1)
"""


class NonMaterialAnswer(unittest.TestCase):
    PROTECTED = ['test_target.py']  # the locked test is protected: a byte change is refused before the contract compares

    def setUp(self):
        self.f = test_evidence.EvidenceTests()
        self.f.setUp()
        self.addCleanup(self.f.tearDown)
        self.root, self.repo = self.f.root, self.f.repo
        (self.repo / 'test_target.py').write_text(SCRIPT)
        (self.repo / 'value.txt').write_text('60')
        (self.repo / 'scanner.conf').write_text('strict scanner')
        subprocess.run(['git', 'add', '.'], cwd=self.repo, check=True)
        subprocess.run(['git', 'commit', '-qm', 'approved fixture oracle'], cwd=self.repo, check=True)
        state = read_state(self.root)
        run = state['data']['runs']['run-1']
        run['enforcement'] = {'protocol': 'devflow.python-enforcement/v1', 'policy_version': 1}
        run['actors'] = {'implementer': 'fixture-author'}
        run['status'] = 'active'
        run['repositories'] = state['data']['repositories']
        from workflow_lib.protected_changes import snapshot_protected
        inventory = {'paths': list(self.PROTECTED), 'governing_digest': 'fixture-governing'}
        run['governing_digest'] = 'fixture-governing'
        run['protected_inventories'] = {'repo-1': {'inventory': inventory, 'baseline': snapshot_protected(self.repo, inventory)}}
        run['items']['W1']['attempts'] = [dict(run['active_attempt'])]
        run['plan']['spec_hash'] = 'fixture-approved-spec'
        run['spec_approval'] = {'content_hash': 'fixture-approved-spec'}
        run['plan']['work_items'][0].update(verification_inputs=['test_target.py'], verification_target_ids=['test_target'],
                                            requirement_ids=['R1'])
        transact(self.root, state['version'], 'enforce', {'kind': 'fixture', 'payload': {'runs': {'run-1': run}}})
        self.argv = [sys.executable, 'test_target.py']

    def capture(self, phase):
        return self.f.capture(self.root, 'run-1', 'attempt-1', phase, self.argv, ['test_target.py'], ['test_target'], 10)

    def ask_and_answer(self, material):
        current = read_state(self.root)
        subject = current['data']['runs']['run-1']
        transact(self.root, current['version'], 'question', {'kind': 'domain.enforcement.question', 'payload': {'request': {
            'run_id': 'run-1', 'record': {'id': 'q', 'text': 'Confirm the log wording?', 'scope': ['W1'],
                                          'source_identity': subject.get('source_identity', 'fixture-source'),
                                          'spec_hash': 'fixture-approved-spec'}}}})
        current = read_state(self.root)
        transact(self.root, current['version'], 'answer', {'kind': 'domain.enforcement.answer', 'payload': {'request': {
            'run_id': 'run-1', 'record': {'id': 'q', 'question_version': 1, 'answer': 'Keep it as is', 'actor_id': 'fixture-user',
                                          'spec_hash': 'fixture-approved-spec', 'material': material,
                                          'provenance': {'kind': 'user-message', 'ref': 'fixture-answer'}}}}})

    def implement(self):
        (self.repo / 'value.txt').write_text('30')
        subprocess.run(['git', 'commit', '-qam', 'fix retention\n\nWork-Item: W1'], cwd=self.repo, check=True)

    def test_red_then_a_non_material_answer_then_green_needs_no_new_red(self):
        red = self.capture('RED')
        self.ask_and_answer(False)
        self.implement()
        green = self.capture('GREEN')
        self.assertEqual(green['integrity']['baseline_source'], red['source_identity'])
        self.assertEqual(green['integrity']['contract'], red['integrity']['contract'])
        self.assertEqual(red['integrity']['contract']['clarification_binding_kind'], 'verification')
        read_state(self.root)  # the journal replays both proofs

    def test_red_then_a_material_answer_then_green_refuses_as_before(self):
        self.capture('RED')
        self.ask_and_answer(True)
        self.implement()
        with self.assertRaises(WorkflowError) as caught:
            self.capture('GREEN')
        self.assertEqual((caught.exception.code, caught.exception.message),
                         ('TEST_INTEGRITY_BLOCKED', 'Linked versioned RED proof required.'))
        from workflow_lib.test_integrity import LINKED_RED_MISSING_BLOCKER
        self.assertIn(LINKED_RED_MISSING_BLOCKER, caught.exception.details['blocker_ids'])  # AL4

    def test_red_then_a_non_material_answer_and_a_test_byte_change_then_green_refuses(self):
        self.capture('RED')
        self.ask_and_answer(False)
        (self.repo / 'test_target.py').write_text(SCRIPT + '# changed after RED\n')
        self.implement()
        try:
            result = self.capture('GREEN')
        except WorkflowError as exc:
            refused = (exc.code, exc.message)
        else:  # a GREEN over changed locked tests is recorded as not passed, never as a GREEN proof
            self.assertFalse(result.get('passed'))
            refused = ('not-passed', result.get('failure'))
        self.assertEqual(refused, self.BYTE_CHANGE_REFUSAL)

    BYTE_CHANGE_REFUSAL = ('PROTECTED_CHANGE_BLOCKED', 'Exact protected-change approval and independent review required.')


class ReplayOfEarlierProofs(unittest.TestCase):
    """A proof recorded before AL3 carries the full question binding and no binding kind: its journal still replays."""

    def test_a_red_recorded_with_the_full_binding_after_a_non_material_answer_still_replays(self):
        from unittest import mock
        import test_evidence
        from workflow_lib import clarifications
        original = test_evidence.EvidenceTests.setUp
        with mock.patch.object(test_evidence.EvidenceTests, 'setUp', lambda owned: original(owned, legacy=True)):
            case = NonMaterialAnswer('test_red_then_a_non_material_answer_then_green_needs_no_new_red')
            case.setUp()
        self.addCleanup(case.doCleanups)
        case.ask_and_answer(False)
        from workflow_lib import test_integrity
        with mock.patch.object(test_integrity, 'CLARIFICATION_BINDING_KIND', None):  # the contract as recorded before AL3
            red = case.capture('RED')
        contract = red['integrity']['contract']
        self.assertNotIn('clarification_binding_kind', contract)
        run = read_state(case.root)['data']['runs']['run-1']  # replays every event, the RED among them
        self.assertEqual(contract['clarification_binding'], clarifications.clarification_binding(run, {'item_id': 'W1'}))
        # A new contract binds the projection, so the earlier RED is not this GREEN's baseline: one new RED is needed.
        case.implement()
        with self.assertRaises(WorkflowError) as caught:
            case.capture('GREEN')
        self.assertEqual(caught.exception.message, 'Linked versioned RED proof required.')


class NonMaterialAnswerUnprotectedTest(NonMaterialAnswer):
    """The same, with the locked test outside the protected inventory: the contract's own input hash refuses it."""
    PROTECTED = ['scanner.conf']
    BYTE_CHANGE_REFUSAL = ('not-passed', 'LOCKED_TESTS_CHANGED')


if __name__ == '__main__':
    unittest.main()


class LiveSequence(unittest.TestCase):
    """AL5, the walkthrough end to end through the CLI: RED, GREEN, a review question, its answer, then GREEN and the
    review. Asking marks the RED stale; a non-material answer that changes no verification input makes it fresh again."""

    def setUp(self):
        self.case = NonMaterialAnswer('test_red_then_a_non_material_answer_then_green_needs_no_new_red')
        self.case.setUp()
        self.addCleanup(self.case.doCleanups)
        self.root, self.repo = self.case.root, self.case.repo
        self.ops = 0

    def cli(self, *argv, ok=True):
        import contextlib, io, json as _json
        import run as devflow_run
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = devflow_run.main([str(a) for a in argv])
        result = _json.loads(out.getvalue())
        if ok:
            self.assertEqual(code, 0, result)
        return code, result

    def verify(self, phase, ok=True):
        import json as _json
        self.ops += 1
        return self.cli('build', 'verify', '--root', self.root, '--run-id', 'run-1', '--attempt-id', 'attempt-1', '--phase', phase,
                        '--argv-json', _json.dumps(self.case.argv), '--test-path', 'test_target.py', '--target-id', 'test_target',
                        '--operation-id', f'verify-{phase}-{self.ops}', ok=ok)

    def enforcement(self, action, record):
        import json as _json
        self.ops += 1
        path = Path(self.case.f.temp.name) / f'{action}-{self.ops}.json'
        path.write_text(_json.dumps({'run_id': 'run-1', 'record': record}), encoding='utf-8')
        return self.cli('enforcement', action, '--root', self.root, '--input', path, '--operation-id', f'{action}-{self.ops}')

    def ask_and_answer(self, material):
        subject = read_state(self.root)['data']['runs']['run-1']
        self.enforcement('question', {'id': 'q', 'text': 'Confirm the log wording?', 'scope': ['W1'],
                                      'source_identity': subject.get('source_identity', 'fixture-source'),
                                      'spec_hash': 'fixture-approved-spec'})
        red = read_state(self.root)['data']['runs']['run-1']['verification_proofs'][self.red['id']]
        self.assertIs(red.get('fresh'), False, 'asking the question marks the RED stale, as today')
        self.enforcement('answer', {'id': 'q', 'question_version': 1, 'answer': 'Keep it as is', 'actor_id': 'fixture-user',
                                    'spec_hash': 'fixture-approved-spec', 'material': material,
                                    'provenance': {'kind': 'user-message', 'ref': 'fixture-answer'}})
        return read_state(self.root)['data']['runs']['run-1']['verification_proofs'][self.red['id']]

    def red_then_green(self):
        _, self.red = self.verify('red')
        self.case.implement()
        _, self.green = self.verify('green')

    def review(self, green_id):
        from workflow_lib.runs import record_result
        from workflow_lib.reviews import prepare_review, record_review
        state = read_state(self.root)
        run = state['data']['runs']['run-1']
        result = {'outcome': 'passed', 'verifier_proof_id': green_id}
        record_result(run, 'attempt-1', result)
        transact(self.root, state['version'], 'result', {'kind': 'run.result.recorded', 'payload': {
            'run_id': 'run-1', 'token': 'attempt-1', 'result': result, 'verified': True, 'verifier_proof_id': green_id}})
        state = read_state(self.root)
        run = state['data']['runs']['run-1']
        package = prepare_review(run, 'item', {'repo-1': {'location': str(self.repo), 'base': self.red['repository_head'],
                                                          'head': run['verification_proofs'][green_id]['repository_head']}},
                                 item_id='W1')
        transact(self.root, state['version'], 'package', {'kind': 'review.package.prepared', 'payload': {'run_id': 'run-1', 'package': package}})
        state = read_state(self.root)
        run = state['data']['runs']['run-1']
        contract = run['verification_proofs'][green_id]['integrity']['contract']
        report = {'package_hash': package['package_hash'], 'verdict': 'pass', 'item_id': 'W1', 'findings': [],
                  'test_oracles': [{'item_id': 'W1', 'red_proof_id': self.red['id'], 'green_proof_id': green_id,
                                    'input_hashes': contract['input_hashes'], 'target_ids': ['test_target'],
                                    'authority_refs': ['spec:fixture-approved-spec#R1'],
                                    'clarification_binding': contract['clarification_binding'],
                                    'failure_relevance': 'The sixty-day value fails the independently specified thirty-day assertion.',
                                    'rationale': 'The reviewer inspects the unchanged assertion and the retained RED/GREEN reports.'}]}
        reviewer = {'role': 'item', 'actor_id': 'fixture-independent-reviewer', 'invocation_ref': 'fixture-review-call',
                    'tool_available': True}
        return record_review(run, package['package_hash'], reviewer, report)

    def test_a_non_material_answer_keeps_the_red_and_oracle_acceptance_passes(self):
        self.red_then_green()
        red = self.ask_and_answer(False)
        self.assertIsNot(red.get('fresh'), False, 'the non-material answer makes the RED fresh again')
        self.assertNotIn('question_stale', red)
        _, green = self.verify('green')  # a new GREEN over the same RED: no new RED
        reds = [p for p in read_state(self.root)['data']['runs']['run-1']['verification_proofs'].values() if p['phase'] == 'RED']
        self.assertEqual([p['id'] for p in reds], [self.red['id']])
        review = self.review(green['id'])
        self.assertIn(green['id'], review['semantic_approvals'])
        self.assertEqual(review['semantic_approvals'][green['id']]['red_proof_id'], self.red['id'])
        read_state(self.root)  # the journal replays the restored freshness

    def test_a_material_answer_keeps_the_red_stale_and_needs_a_new_red(self):
        self.red_then_green()
        red = self.ask_and_answer(True)
        self.assertIs(red.get('fresh'), False)
        code, refused = self.verify('green', ok=False)
        self.assertEqual((code, refused['error'], refused['message']), (2, 'TEST_INTEGRITY_BLOCKED', 'Linked versioned RED proof required.'))

    def test_a_non_material_answer_with_a_test_byte_change_still_needs_a_new_red(self):
        self.red_then_green()
        self.ask_and_answer(False)
        (self.repo / 'test_target.py').write_text(SCRIPT + '# changed after RED\n')
        subprocess.run(['git', 'commit', '-qam', 'change the locked test'], cwd=self.repo, check=True)
        code, refused = self.verify('green', ok=False)
        self.assertNotEqual(refused.get('passed'), True, refused)
        self.assertIn(refused.get('error') or refused.get('failure'), {'PROTECTED_CHANGE_BLOCKED', 'LOCKED_TESTS_CHANGED'}, refused)


class Settling(unittest.TestCase):
    """AL5 at the reducer level: only questions may have made the RED stale, and every one of them must be settled."""

    def subject(self):
        from workflow_lib.clarifications import verification_clarification_binding
        subject = {'plan': {'spec_hash': 's', 'work_items': [{'id': 'W1', 'dependencies': []}]}, 'clarifications': {},
                   'verification_proofs': {}}
        contract = {'clarification_binding_kind': 'verification',
                    'clarification_binding': verification_clarification_binding(subject, {'item_id': 'W1'})}
        subject['verification_proofs']['r'] = {'id': 'r', 'phase': 'RED', 'passed': True, 'item_id': 'W1',
                                              'integrity': {'contract': contract}}
        return subject

    def ask(self, subject, qid):
        from workflow_lib.clarifications import record_question
        return record_question(subject, {'id': qid, 'text': 'Why?', 'scope': ['W1'], 'source_identity': 'x', 'spec_hash': 's'})

    def answer(self, subject, qid, material=False):
        from workflow_lib.clarifications import record_answer
        return record_answer(subject, {'id': qid, 'question_version': 1, 'answer': 'So.', 'actor_id': 'u', 'material': material,
                                       'provenance': {'kind': 'user-message', 'ref': 'm'}, 'spec_hash': 's'})

    def test_two_questions_both_settled_non_material_restore_and_one_pending_does_not(self):
        subject = self.ask(self.ask(self.subject(), 'q1'), 'q2')
        once = self.answer(subject, 'q1')
        self.assertIs(once['verification_proofs']['r']['fresh'], False, 'q2 is still pending')
        twice = self.answer(once, 'q2')
        self.assertNotIn('fresh', twice['verification_proofs']['r'])
        self.assertNotIn('question_stale', twice['verification_proofs']['r'])

    def test_any_other_change_to_the_red_or_a_material_answer_keeps_it_stale(self):
        asked = self.ask(self.subject(), 'q1')
        asked['verification_proofs']['r']['passed'] = False  # another invalidation (adoption, a session repair)
        self.assertIs(self.answer(asked, 'q1')['verification_proofs']['r']['fresh'], False)
        from workflow_lib.clarifications import clear_question_staleness
        asked = self.ask(self.subject(), 'q1')
        clear_question_staleness(asked['verification_proofs']['r'])  # a contract replacement or PR rework
        self.assertIs(self.answer(asked, 'q1')['verification_proofs']['r']['fresh'], False)
        asked = self.ask(self.subject(), 'q1')
        self.assertIs(self.answer(asked, 'q1', material=True)['verification_proofs']['r']['fresh'], False)

    def test_a_red_recorded_before_al3_is_never_restored(self):
        subject = self.subject()
        del subject['verification_proofs']['r']['integrity']['contract']['clarification_binding_kind']
        asked = self.ask(subject, 'q1')
        self.assertNotIn('question_stale', asked['verification_proofs']['r'])
        self.assertIs(self.answer(asked, 'q1')['verification_proofs']['r']['fresh'], False)
