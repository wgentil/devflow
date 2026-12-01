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

    def test_red_then_a_material_answer_then_green_refuses_as_before(self):
        self.capture('RED')
        self.ask_and_answer(True)
        self.implement()
        with self.assertRaises(WorkflowError) as caught:
            self.capture('GREEN')
        self.assertEqual((caught.exception.code, caught.exception.message),
                         ('TEST_INTEGRITY_BLOCKED', 'Linked versioned RED proof required.'))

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


class NonMaterialAnswerUnprotectedTest(NonMaterialAnswer):
    """The same, with the locked test outside the protected inventory: the contract's own input hash refuses it."""
    PROTECTED = ['scanner.conf']
    BYTE_CHANGE_REFUSAL = ('not-passed', 'LOCKED_TESTS_CHANGED')


if __name__ == '__main__':
    unittest.main()
