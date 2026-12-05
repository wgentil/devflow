"""Task 27i item 3 (M4-F2 / HB2, ruling IA1): a validated material:false answer, by itself, stales nothing.

Asking a question stales every proof, the gate proof and the reviews in its scope (and must). Before 27i a validated
`material: false` answer restored only RED (AL5), and contracts and review packages bound the full question binding, so
GREEN, the gate, the contracts and every review stayed stale: walkthrough8 and multi-item5 reverified and re-reviewed
every item after a non-material answer.

The restore is binding-based, not a material:false flag check. Contracts and review packages bind the question
projection RED/GREEN contracts already use (a settled authorized material:false answer is left out), and a stale GREEN,
gate proof or review is made current again only when its own bindings equal the current ones: the GREEN's integrity
contract projection and source identity, the gate proof's GREEN, and the review's package bindings. A pending question,
a material answer, and any content change (test bytes observed, a contract re-recorded with new content) still stale."""
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/workflow/scripts'))
sys.path.insert(1, str(ROOT / 'tests'))  # M5: the scripts directory stays at sys.path[0]
from workflow_lib.store import read_state, transact  # noqa: E402
import test_reviewer_requested_lineage as lineage  # noqa: E402


class AnswerRestores(unittest.TestCase):
    def setUp(self):
        self.h = lineage.RequestedLineage('test_the_t1_shape_end_to_end')
        self.h.setUp()
        self.addCleanup(self.h.doCleanups)
        self.h.first_attempt()  # RED, the fix, GREEN, a passing result, a recorded review
        self.ops = 0

    def ask(self, qid='q'):
        h = self.h
        current = read_state(h.root)
        self.ops += 1
        transact(h.root, current['version'], 'question-%d' % self.ops, {'kind': 'domain.enforcement.question', 'payload': {'request': {
            'run_id': 'run-1', 'record': {'id': qid, 'text': 'Confirm the log wording?', 'scope': ['W1'],
                                          'source_identity': current['data']['runs']['run-1'].get('source_identity'),
                                          'spec_hash': 'fixture-approved-spec'}}}})

    def answer(self, material, qid='q', actor='fixture-user'):
        h = self.h
        current = read_state(h.root)
        self.ops += 1
        transact(h.root, current['version'], 'answer-%d' % self.ops, {'kind': 'domain.enforcement.answer', 'payload': {'request': {
            'run_id': 'run-1', 'record': {'id': qid, 'question_version': 1, 'answer': 'Keep it as is', 'actor_id': actor,
                                          'spec_hash': 'fixture-approved-spec', 'material': material,
                                          'provenance': {'kind': 'user-message', 'ref': 'fixture-answer'}}}}})

    def state(self):
        run = self.h.run_state()
        green = run['verification_proofs'][self.h.green['id']]
        verifier = run['verifier_proofs'][self.h.green['id']]
        review = next(r for r in run['reviews']['item'] if r['review_id'] == self.h.review['review_id'])
        return run, green, verifier, review

    def gate(self):
        from workflow_lib.gates import gate_status
        status = gate_status(self.h.run_state(), live=False)
        return {k: status.get(k) for k in ('status', 'blocking_findings', 'stale', 'missing', 'items', 'gates') if k in status}

    def assert_current(self, before_gate):
        run, green, verifier, review = self.state()
        self.assertIsNot(green.get('fresh'), False, green)
        self.assertNotIn('question_stale', green)
        self.assertIs(verifier.get('passed'), True, verifier)
        self.assertIsNot(verifier.get('fresh'), False, verifier)
        self.assertNotIn('question_stale', verifier)
        self.assertIsNot(review.get('fresh'), False, review)
        self.assertNotIn('question_stale', review)
        self.assertEqual(self.gate(), before_gate)
        read_state(self.h.root)  # the journal replays the restore

    def assert_stale(self):
        _, green, verifier, review = self.state()
        self.assertIs(green.get('fresh'), False)
        self.assertIsNot(verifier.get('passed'), True)
        self.assertIs(review.get('fresh'), False)

    def test_a_validated_non_material_answer_restores_green_the_gate_proof_and_the_review(self):
        before = self.gate()
        self.ask()
        self.assert_stale()
        self.answer(False)
        self.assert_current(before)

    def test_two_questions_restore_only_when_both_are_settled(self):
        before = self.gate()
        self.ask('q1')
        self.ask('q2')
        self.answer(False, 'q1')
        self.assert_stale()
        self.answer(False, 'q2')
        self.assert_current(before)

    # -- guards ---------------------------------------------------------------------------------------------------------
    def test_a_pending_question_stales_everything(self):
        self.ask()
        self.assert_stale()

    def test_a_material_answer_stales_everything(self):
        self.ask()
        self.answer(True)
        self.assert_stale()

    def test_a_non_material_answer_without_independent_authority_stales_everything(self):
        self.ask()
        self.answer(False, actor='fixture-author')  # the run's implementer cannot answer for the user (AM5)
        self.assert_stale()

    def test_a_non_material_answer_after_an_observed_assertion_change_still_stales_green(self):
        h = self.h
        self.ask()
        (h.repo / 'test_target.py').write_text(lineage.LOCKED.replace("'30'", "'30' and True"))
        h.git('commit', '-qam', 'change the behavior assertion')
        h.observe()
        self.answer(False)
        _, green, verifier, review = self.state()
        self.assertIs(green.get('fresh'), False, 'the GREEN no longer binds the current source')
        self.assertIsNot(verifier.get('passed'), True)
        self.assertIs(review.get('fresh'), False)

    def test_another_invalidation_while_the_question_is_pending_is_never_undone(self):
        h = self.h
        self.ask()
        state = read_state(h.root)
        run = state['data']['runs']['run-1']
        from workflow_lib.reverification import invalidate_item_reviews
        invalidate_item_reviews(run, 'W1')  # a reverification's review invalidation, recorded while the question is pending
        transact(h.root, state['version'], 'other-invalidation', {'kind': 'fixture', 'payload': {'runs': {'run-1': run}}})
        self.answer(False)
        _, _, _, review = self.state()
        self.assertIs(review.get('fresh'), False)


class ProjectedBindings(unittest.TestCase):
    """Contracts and review packages bind the question projection (pure, at the binding level)."""

    def subject(self):
        return {'id': 'run-1', 'status': 'active', 'source_identity': 'src', 'actors': {'implementer': 'impl'},
                'plan': {'spec_hash': 's', 'work_items': [{'id': 'W1', 'kind': 'code', 'dependencies': []}]},
                'review_policy': {}, 'clarifications': {}, 'verification_proofs': {}}

    def ask(self, subject, qid='q'):
        from workflow_lib.clarifications import record_question
        return record_question(subject, {'id': qid, 'text': 'Why?', 'scope': ['W1'], 'source_identity': 'src', 'spec_hash': 's'})

    def answer(self, subject, material, qid='q', actor='user'):
        from workflow_lib.clarifications import record_answer
        return record_answer(subject, {'id': qid, 'question_version': 1, 'answer': 'So.', 'actor_id': actor,
                                       'material': material, 'provenance': {'kind': 'user-message', 'ref': 'm'}, 'spec_hash': 's'})

    def questions_hash(self, subject):
        from workflow_lib.review_policy import review_bindings
        return review_bindings(subject, {'role': 'item', 'item_id': 'W1'})['questions_hash']

    def test_review_policy_bindings_leave_out_a_settled_non_material_answer(self):
        subject = self.subject()
        before = self.questions_hash(subject)
        asked = self.ask(subject)
        self.assertNotEqual(self.questions_hash(asked), before, 'a pending question changes the binding')
        self.assertEqual(self.questions_hash(self.answer(asked, False)), before)
        self.assertNotEqual(self.questions_hash(self.answer(asked, True)), before)
        self.assertNotEqual(self.questions_hash(self.answer(asked, False, actor='impl')), before)

    def test_a_contract_recorded_before_the_question_is_current_after_a_non_material_answer_only(self):
        from workflow_lib.document_units import digest
        from workflow_lib.implementation_contracts import bindings, contract_current
        subject = self.subject()
        scope = {'role': 'item', 'item_id': 'W1'}
        contract = {'scope': scope, 'behaviors': [{'id': 'B1', 'text': 'x'}], 'bindings': bindings(subject, scope)}
        contract['contract_hash'] = digest(contract)
        subject['implementation_contracts'] = {'item:W1': contract}
        asked = self.ask(subject)
        self.assertFalse(contract_current(asked, contract))
        self.assertTrue(contract_current(self.answer(asked, False), contract))
        self.assertFalse(contract_current(self.answer(asked, True), contract))
        # A content-changing re-record is a new contract: its own bindings, its own hash; the gate's contract binding moves.
        from workflow_lib.implementation_contracts import contract_binding
        answered = self.answer(asked, False)
        before = contract_binding(answered, {'role': 'branch'})
        changed = {**contract, 'behaviors': [{'id': 'B1', 'text': 'y'}]}
        changed['contract_hash'] = digest({k: v for k, v in changed.items() if k != 'contract_hash'})
        answered['implementation_contracts'] = {'item:W1': changed}
        self.assertNotEqual(contract_binding(answered, {'role': 'branch'}), before)

    def test_a_review_package_prepared_before_the_question_is_current_after_a_non_material_answer_only(self):
        from workflow_lib.review_enforcement import review_bindings, review_bindings_current
        subject = self.subject()
        subject['enforcement'] = {'protocol': 'devflow.python-enforcement/v1', 'policy_version': 1}
        package = {'role': 'item', 'item_id': 'W1', 'enforcement_bindings': review_bindings(subject, 'item', 'W1')}
        asked = self.ask(subject)
        self.assertFalse(review_bindings_current(asked, package, live=False))
        self.assertTrue(review_bindings_current(self.answer(asked, False), package, live=False))
        self.assertFalse(review_bindings_current(self.answer(asked, True), package, live=False))
        # A package prepared while the question was pending stays stale after the answer.
        pending = {'role': 'item', 'item_id': 'W1', 'enforcement_bindings': review_bindings(asked, 'item', 'W1')}
        self.assertFalse(review_bindings_current(self.answer(asked, False), pending, live=False))
        # The reviewer still sees the answer in the package (question_answers carries it).
        answered = self.answer(asked, False)
        self.assertEqual(review_bindings(answered, 'item', 'W1')['logical']['question_answers'][0]['answer']['answer'], 'So.')

    def test_a_package_bound_with_the_full_binding_before_27i_still_compares(self):
        """Replay: a package prepared before 27i with a settled answer in its full question binding is still current."""
        from workflow_lib.clarifications import clarification_binding
        from workflow_lib.review_enforcement import review_bindings, review_bindings_current
        subject = self.subject()
        subject['enforcement'] = {'protocol': 'devflow.python-enforcement/v1', 'policy_version': 1}
        answered = self.answer(self.ask(subject), False)
        legacy = review_bindings(answered, 'item', 'W1')
        legacy['logical']['clarifications'] = clarification_binding(answered, {'item_id': 'W1'})
        self.assertTrue(review_bindings_current(answered, {'role': 'item', 'item_id': 'W1', 'enforcement_bindings': legacy},
                                                live=False))
        from workflow_lib.implementation_contracts import bindings, contract_current
        from workflow_lib.document_units import digest
        scope = {'role': 'item', 'item_id': 'W1'}
        full = {**bindings(answered, scope), 'questions_hash': clarification_binding(answered, {'item_id': 'W1'})}
        contract = {'scope': scope, 'behaviors': [{'id': 'B1', 'text': 'x'}], 'bindings': full}
        contract['contract_hash'] = digest(contract)
        self.assertTrue(contract_current(answered, contract))



class LegacyAdversarialReplay(unittest.TestCase):
    """Replay: adversarial bindings computed before 27i (the full question binding) with a settled non-material answer
    and no stored risk assessment still equal their recomputation with like=, assessment_hash included."""

    def test_legacy_adversarial_bindings_compare_in_their_recorded_form(self):
        from unittest import mock
        from workflow_lib import review_policy
        from workflow_lib.adversarial_reviews import adversarial_bindings
        from workflow_lib.clarifications import clarification_binding
        from workflow_lib.review_policy import new_review_policy
        case = ProjectedBindings()
        subject = case.subject()
        subject['review_policy'] = new_review_policy()
        subject['enforcement'] = {'protocol': 'devflow.python-enforcement/v1', 'policy_version': 1}
        answered = case.answer(case.ask(subject), False)
        scope = {'role': 'item', 'item_id': 'W1'}
        with mock.patch('workflow_lib.clarifications.verification_clarification_binding', clarification_binding):
            legacy = adversarial_bindings(answered, scope)
        current = adversarial_bindings(answered, scope)
        self.assertNotEqual(current['inputs']['questions_hash'], legacy['inputs']['questions_hash'])
        self.assertEqual(adversarial_bindings(answered, scope, like=legacy), legacy)
        self.assertIsNotNone(review_policy)


class EveryOtherInvalidationClearsTheMarker(unittest.TestCase):
    """Structural: a function that makes a review stale or a gate proof not passed, other than
    invalidate_question_evidence, also clears the question-staleness marker, so no later answer undoes it."""

    def test_every_review_or_gate_invalidation_clears_the_marker(self):
        import ast
        library = ROOT / 'skills/workflow/scripts/workflow_lib'
        missing = []
        for path in sorted(library.glob('*.py')):
            tree = ast.parse(path.read_text(encoding='utf-8'))
            for fn in [n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]:
                if fn.name == 'invalidate_question_evidence':
                    continue
                writes = False
                for node in ast.walk(fn):
                    if isinstance(node, ast.Assign) and isinstance(node.value, ast.Constant) and node.value.value is False:
                        for target in node.targets:
                            if (isinstance(target, ast.Subscript) and isinstance(target.slice, ast.Constant)
                                    and target.slice.value in ('fresh', 'passed')):
                                owner = ast.unparse(target.value)
                                if target.slice.value == 'passed' or any(n in owner for n in ('review', 'row')):
                                    writes = True
                    if (isinstance(node, ast.Call) and getattr(node.func, 'attr', None) == 'update'
                            and any(k.arg == 'passed' and isinstance(k.value, ast.Constant) and k.value.value is False
                                    for k in node.keywords)):
                        writes = True
                text = ast.unparse(fn)
                if writes and not any(name in text for name in ('clear_question_staleness', 'invalidate_proof', 'question_stale')):
                    missing.append((path.name, fn.name))
        self.assertEqual(missing, [])


if __name__ == '__main__':
    unittest.main()
