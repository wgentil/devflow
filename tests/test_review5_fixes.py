"""Round-5 review fixes, rulings AM1-AM5: perspective and phase in the agent-recovery subject, the AL5 marker at every
site that stales a RED, three more always-defect integrity refusals, authority for non-material answers, and the
minor report-contract and taxonomy gaps."""
import ast
import json
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/workflow/scripts'))
sys.path.insert(0, str(ROOT / 'tests'))
from workflow_lib import recovery, stop_taxonomy
from workflow_lib.recovery import attach
from workflow_lib.stop_taxonomy import classify_stop
from workflow_lib.store import WorkflowError
from test_stop_taxonomy_al1 import GREEN, RED, RECORD, ROOT_ARG, RUN, call, stop_row

LIBRARY = ROOT / 'skills/workflow/scripts/workflow_lib'


def as_perspective(row, perspective):
    return {**row, 'perspective': perspective} if perspective else row


class PerspectiveAM1(unittest.TestCase):
    def quality(self, perspective='test', invocation='inv-test'):
        argv = RECORD[:-2] + ['--model-invocation-id', invocation, '--operation-id', 'rr1']
        return as_perspective(stop_row('TEST_QUALITY_BLOCKED', {}, argv), perspective)

    def record(self, actor, invocation, perspective, op):
        argv = ['review', 'record', *ROOT_ARG, '--package-hash', 'p' * 64, '--actor-id', actor, '--invocation-ref', 'ref-' + invocation,
                '--report-json', 'report.json', '--tool-available', '--model-invocation-id', invocation, '--operation-id', op]
        return as_perspective(call(argv, operation_id=op), perspective)

    def test_the_code_reviewers_record_never_clears_a_test_quality_stop(self):
        # The review-5 probe: the test reviewer is refused; the code reviewer then records on the same package.
        stop = self.quality()
        self.assertEqual(classify_stop(stop, [self.record('code-reviewer', 'inv-code', 'code', 'c1')])['class'], 'defect')
        cleared = classify_stop(stop, [self.record('code-reviewer', 'inv-code', 'code', 'c1'),
                                       self.record('reviewer-test', 'inv-test-2', 'test', 't2')])
        self.assertEqual((cleared['class'], cleared['resolved_by']['operation_id']), ('agent-recovered', 't2'))

    def test_without_a_known_perspective_only_the_same_invocation_clears(self):
        stop = self.quality(perspective=None, invocation='inv-x')
        self.assertEqual(classify_stop(stop, [self.record('code-reviewer', 'inv-code', 'code', 'c1')])['class'], 'defect')
        self.assertEqual(classify_stop(stop, [self.record('reviewer-test', 'inv-other', None, 'o1')])['class'], 'defect')
        self.assertEqual(classify_stop(stop, [self.record('reviewer-test', 'inv-x', None, 's1')])['class'], 'agent-recovered')

    def test_the_perspective_is_derived_from_details_blockers_receipt_or_actor(self):
        state = {'runs': {RUN: {'model_receipts': {'inv-t': {'scope': {'perspective': 'test'}, 'invocation_ref': 'ref-t'}},
                                'actors': {'item_security_reviewer': 'sec-1'}}}}
        derive = stop_taxonomy.review_perspective
        base = ['review', 'record', '--root', '/c', '--run-id', RUN, '--package-hash', 'h']
        self.assertEqual(derive(state, base, {'error': 'X', 'perspective': 'code'}), 'code')
        self.assertEqual(derive(state, base, {'error': 'X', 'blocker_ids': ['perspective:architecture']}), 'architecture')
        self.assertEqual(derive(state, base + ['--model-invocation-id', 'inv-t'], {'error': 'X'}), 'test')
        self.assertEqual(derive(state, base + ['--invocation-ref', 'ref-t'], {'error': 'X'}), 'test')
        self.assertEqual(derive(state, base + ['--actor-id', 'sec-1'], {'error': 'X'}), 'security')
        self.assertIsNone(derive(state, base + ['--actor-id', 'nobody'], {'error': 'X'}))
        self.assertIsNone(derive(state, ['run', 'next', '--run-id', RUN], {'error': 'X', 'perspective': 'code'}))

    def test_the_cli_row_carries_the_perspective(self):
        import run as devflow_run
        from test_stop_taxonomy import seed_state
        from workflow_lib.store import read_state, transact
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = seed_state(Path(temp.name) / 'control', RUN)
        state = read_state(root)
        transact(root, state['version'], 'receipt', {'kind': 'fixture', 'payload': {'runs': {RUN: {
            'status': 'active', 'model_receipts': {'inv-t': {'scope': {'perspective': 'test'}}}}}}})
        argv = ['review', 'record', '--root', str(root), '--run-id', RUN, '--package-hash', 'h', '--actor-id', 'a',
                '--invocation-ref', 'r', '--report-json', '{}', '--tool-available', '--model-invocation-id', 'inv-t']
        parsed = devflow_run.build_parser().parse_args(argv)
        parsed.measured_argv = list(argv)
        devflow_run._measure_cli(parsed, {'error': 'TEST_QUALITY_BLOCKED', 'recovery': [recovery.command(['run', 'status'])]},
                                 'error', 0.0, 10, 0)
        row = json.loads((root / 'offload.jsonl').read_text(encoding='utf-8').splitlines()[-1])
        self.assertEqual(row['perspective'], 'test')


class PhaseAM2(unittest.TestCase):
    def test_a_red_success_never_clears_a_stop_whose_final_step_is_green(self):
        # The review-5 probe: GREEN refused with VERIFY_RUNNER_CHANGED; its recovery is RED, then the GREEN rerun.
        printed = stop_row('VERIFY_RUNNER_CHANGED', {}, GREEN)
        self.assertEqual(classify_stop(printed, [call(RED)])['class'], 'defect')
        stand_in = {**printed, 'reason_code': 'STAND_IN_GATE'}  # the same recovery on a code outside the always-defect set
        self.assertEqual(stop_taxonomy._final_step(stand_in['recovery'])[stand_in['recovery'][-1]['argv'].index('--phase') + 1], 'green')
        self.assertEqual(classify_stop(stand_in, [call(RED, operation_id='r2')])['class'], 'defect')
        green = classify_stop(stand_in, [call(RED, operation_id='r2'), call(GREEN[:-1] + ['g2'], operation_id='g2')])
        self.assertEqual((green['class'], green['resolved_by']['operation_id']), ('agent-recovered', 'g2'))

    def test_item_id_is_part_of_the_subject(self):
        argv = ['run', 'adjudicate', *ROOT_ARG, '--item-id', 'W1']
        stop = {**stop_row('STAND_IN_GATE', {}, argv), 'recovery': [recovery.command(argv)]}
        self.assertEqual(classify_stop(stop, [call(argv[:-1] + ['W2'])])['class'], 'defect')
        self.assertEqual(classify_stop(stop, [call(argv)])['class'], 'agent-recovered')


class AlwaysDefectAM4(unittest.TestCase):
    def test_the_three_re_proof_refusals_are_always_defects(self):
        from workflow_lib.test_integrity import BINDING_FIELD_BLOCKER, LEGACY_RED_BLOCKER
        for code, details in (('TEST_INTEGRITY_BLOCKED', {'field': 'argv', 'item_id': 'W1',
                                                          'blocker_ids': [BINDING_FIELD_BLOCKER, 'proof-field:argv', 'item:W1']}),
                              ('TEST_INTEGRITY_BLOCKED', {'item_id': 'W1', 'blocker_ids': [LEGACY_RED_BLOCKER, 'item:W1']}),
                              ('VERIFY_RUNNER_CHANGED', {'runner': {'sha256': 'x'}})):
            with self.subTest(code=code, blockers=details.get('blocker_ids')):
                stop = stop_row(code, details, GREEN)
                later = [call(step) for entry in stop['recovery'] for step in stop_taxonomy._chain(entry)]
                self.assertTrue(later)
                self.assertEqual(classify_stop(stop, later)['class'], 'defect')

    def test_the_raise_sites_name_their_blockers(self):
        store = (LIBRARY / 'store.py').read_text(encoding='utf-8')
        evidence = (LIBRARY / 'evidence.py').read_text(encoding='utf-8')
        self.assertTrue('BINDING_FIELD_BLOCKER' in store, 'store.py proof-binding refusal names its blocker')
        self.assertTrue('LEGACY_RED_BLOCKER' in evidence, 'evidence.py legacy-RED refusal names its blocker')
        self.assertIn('VERIFY_RUNNER_CHANGED', stop_taxonomy.ALWAYS_DEFECT_CODES)

    def test_the_binding_field_refusal_keeps_its_field_blockers(self):
        from workflow_lib.test_integrity import BINDING_FIELD_BLOCKER
        details = {'field': 'argv', 'item_id': 'W1', 'blocker_ids': [BINDING_FIELD_BLOCKER, 'proof-field:argv', 'item:W1']}
        attached = attach('TEST_INTEGRITY_BLOCKED', details, {'root': '/c', 'run_id': RUN, 'item_id': 'W1', 'argv': GREEN})
        self.assertEqual(attached['blocker_ids'], [BINDING_FIELD_BLOCKER, 'proof-field:argv', 'item:W1'])
        self.assertEqual(attached['recovery'][0]['argv'][:2], ['build', 'verify'], 'the printed recovery is unchanged')


class MarkerSitesAM3(unittest.TestCase):
    """AL5's marker must not outlive any other invalidation of a RED."""

    def marked(self):
        from test_nonmaterial_answer_contract import Settling
        settling = Settling()
        subject = settling.ask(settling.subject(), 'q1')
        self.assertIn('question_stale', subject['verification_proofs']['r'])
        return settling, subject

    def test_a_pr_rework_through_its_reducer_keeps_the_red_stale(self):
        from workflow_lib.journal_domains import _reduce
        settling, subject = self.marked()
        subject.update(id=RUN, status='active', pending_pr={'head_sha': 'a', 'base_sha': 'b'}, items={}, reviews={}, acceptances=[])
        data = {'runs': {RUN: subject}}
        _reduce(data, 'domain.pr.rework', {'run_id': RUN, 'reason': 'external-update', 'observed_head': 'c', 'observed_base': 'b'}, 1)
        self.assertNotIn('question_stale', data['runs'][RUN]['verification_proofs']['r'])
        answered = settling.answer(data['runs'][RUN], 'q1')
        self.assertIs(answered['verification_proofs']['r']['fresh'], False)

    def test_a_contract_replacement_through_its_reducer_keeps_the_red_stale(self):
        from workflow_lib.document_units import digest
        from workflow_lib.enforcement_events import apply_enforcement
        settling, subject = self.marked()
        contract = {'scope': {'kind': 'standalone'}, 'request': {'goal': 'old'}}
        replacement_hash = digest({'scope': contract['scope'], 'request': {'goal': 'new'}})
        subject.update(enforcement={'protocol': 'devflow.python-enforcement/v1', 'policy_version': 1},
                       review_contract=contract, review_contract_hash=digest(contract))
        updated = apply_enforcement(subject, 'amend-review-contract', {
            'review_contract': {'goal': 'new'}, 'previous_contract_hash': subject['review_contract_hash'],
            'authorization': {'approved': True, 'actor_id': 'user', 'contract_hash': replacement_hash, 'reason': 'scope',
                              'provenance': {'kind': 'user-message', 'ref': 'm'}}})
        self.assertNotIn('question_stale', updated['verification_proofs']['r'])
        from workflow_lib.clarifications import record_answer
        answered = record_answer(updated, {'id': 'q1', 'question_version': 1, 'answer': 'So.', 'actor_id': 'u', 'material': False,
                                           'provenance': {'kind': 'user-message', 'ref': 'm'}, 'contract_hash': replacement_hash})
        self.assertIs(answered['verification_proofs']['r']['fresh'], False)

    def test_every_fresh_false_write_goes_through_the_helper_or_is_a_listed_non_red_write(self):
        """AN1: the only write of fresh=False to a verification proof is clarifications.invalidate_proof, which also
        clears the AL5 marker. Any other fresh=False write anywhere in workflow_lib (a subscript or attribute-free
        assignment, .update(fresh=False), .update({'fresh': False}) or a dict literal with 'fresh': False) fails here
        unless FRESH_WRITE_ALLOWLIST names it, with its count and the non-RED record it stales."""
        found = fresh_false_writes(LIBRARY)
        self.assertIn(('clarifications.py', 'invalidate_proof', "proof['fresh'] = False"), found)
        unexpected = {}
        for key, count in found.items():
            if key == ('clarifications.py', 'invalidate_proof', "proof['fresh'] = False"):
                continue
            allowed = FRESH_WRITE_ALLOWLIST.get(key)
            if allowed is None or count > allowed[0]:
                unexpected[key] = count
        self.assertEqual(unexpected, {}, 'fresh=False written outside invalidate_proof and the non-RED allowlist')
        stale = set(FRESH_WRITE_ALLOWLIST) - set(found)
        self.assertEqual(stale, set(), 'allowlist entries that no longer exist')


# AN1: fresh=False writes that never touch a RED (verification) proof, each with its count and reason.
FRESH_WRITE_ALLOWLIST = {
    ('action_policy.py', 'adopt_enforcement', "review['fresh'] = False"): (1, 'reviews: adoption requires new reviews'),
    ('action_policy.py', 'adopt_enforcement', "acceptance['fresh'] = False"): (1, 'acceptances'),
    ('clarifications.py', 'invalidate_question_evidence', 'proof.update(fresh=False, passed=False)'): (1, 'verifier_proofs only'),
    ('clarifications.py', 'invalidate_question_evidence', "review['fresh'] = False"): (1, 'reviews'),
    ('clarifications.py', 'invalidate_question_evidence', "acceptance['fresh'] = False"): (1, 'acceptances'),
    ('enforcement_events.py', 'apply_enforcement', 'proof.update(fresh=False, passed=False)'): (1, 'verifier and hardening proofs only'),
    ('enforcement_events.py', 'apply_enforcement', "review['fresh'] = False"): (1, 'reviews'),
    ('enforcement_events.py', 'apply_enforcement', "acceptance['fresh'] = False"): (1, 'acceptances'),
    ('gates.py', 'amend_item', "review['fresh'] = False"): (1, 'reviews'),
    ('gates.py', 'amend_item', "acceptance['fresh'] = False"): (1, 'acceptances'),
    ('journal_domains.py', '_reduce', "row['fresh'] = False"): (1, 'reviews (PR rework)'),
    ('journal_domains.py', '_reduce', "acceptance['fresh'] = False"): (1, 'acceptances'),
    ('reverification.py', 'invalidate_item_reviews', "row['fresh'] = False"): (2, 'reviews and acceptances'),
    ('review_policy.py', 'adopt_review_policy', "review['fresh'] = False"): (1, 'reviews'),
    ('review_policy.py', 'adopt_review_policy', "acceptance['fresh'] = False"): (1, 'acceptances'),
    ('session_repair.py', 'reduce_repair', "row['fresh'] = False"): (1, 'reviews'),
    ('store.py', '_apply_event_body', "review['fresh'] = False"): (1, 'reviews'),
    ('store.py', '_apply_event_body', "acceptance['fresh'] = False"): (1, 'acceptances'),
}


def _is_false(node):
    return isinstance(node, ast.Constant) and node.value is False


def _fresh_dict(node):
    return isinstance(node, ast.Dict) and any(isinstance(k, ast.Constant) and k.value == 'fresh' and _is_false(v)
                                             for k, v in zip(node.keys, node.values))


def fresh_false_writes(library):
    """{(file, innermost function, statement): count} for every fresh=False write in ``library``."""
    found = {}
    for path in sorted(Path(library).glob('*.py')):
        tree = ast.parse(path.read_text(encoding='utf-8'))
        owner = {}
        for fn in [n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]:
            for node in ast.walk(fn):
                owner[id(node)] = fn.name  # inner functions are walked later, so the innermost name wins
        for node in ast.walk(tree):
            hit = False
            if isinstance(node, (ast.Assign, ast.AugAssign, ast.AnnAssign)):
                targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                hit = any(isinstance(t, ast.Subscript) and isinstance(t.slice, ast.Constant) and t.slice.value == 'fresh'
                          for t in targets) and _is_false(node.value)
                hit = hit or (_fresh_dict(node.value) if node.value is not None else False)
            elif isinstance(node, ast.Call) and getattr(node.func, 'attr', None) == 'update':
                hit = any(k.arg == 'fresh' and _is_false(k.value) for k in node.keywords) or any(_fresh_dict(a) for a in node.args)
            elif isinstance(node, ast.Dict) and _fresh_dict(node):
                hit = True  # a literal record written anywhere (comprehension, return, argument)
            if hit:
                key = (path.name, owner.get(id(node), '<module>'), ast.unparse(node).split('\n')[0])
                found[key] = found.get(key, 0) + 1
    return found  # a dict literal inside an assignment is reported twice (the assignment and the literal): both fail


class AuthorityAM5(unittest.TestCase):
    def test_a_non_material_answer_without_independent_authority_counts_as_material(self):
        from test_nonmaterial_answer_contract import Settling
        from workflow_lib.clarifications import verification_clarification_binding
        settling = Settling()
        subject = settling.subject()
        subject['actors'] = {'implementer': 'impl-1'}
        before = verification_clarification_binding(subject, {'item_id': 'W1'})
        asked = settling.ask(subject, 'q1')
        from workflow_lib.clarifications import record_answer
        answered = record_answer(asked, {'id': 'q1', 'question_version': 1, 'answer': 'So.', 'actor_id': 'impl-1', 'material': False,
                                         'provenance': {'kind': 'user-message', 'ref': 'm'}, 'spec_hash': 's'})
        self.assertNotEqual(verification_clarification_binding(answered, {'item_id': 'W1'}), before, 'it stays in the binding')
        self.assertIs(answered['verification_proofs']['r']['fresh'], False, 'and the RED stays stale')
        authorized = settling.answer(settling.ask(settling.subject(), 'q1'), 'q1')
        self.assertNotIn('fresh', authorized['verification_proofs']['r'])

    def test_only_independently_authorized_answers_are_counted(self):
        from unittest import mock
        from workflow_lib import stop_taxonomy as taxonomy
        state = {'data': {'runs': {RUN: {'actors': {'implementer': 'impl-1'}, 'clarifications': {'q1': {'scope': ['W1']}}}}},
                 'operations': {
                     'a': {'sequence': 1, 'operation_id': 'a', 'kind': 'domain.enforcement.answer', 'payload': {'request': {
                         'run_id': RUN, 'record': {'id': 'q1', 'answer': 'x', 'actor_id': 'impl-1',
                                                   'provenance': {'kind': 'user-message', 'ref': 'm'}}}}},
                     'b': {'sequence': 2, 'operation_id': 'b', 'kind': 'domain.enforcement.answer', 'payload': {'request': {
                         'run_id': RUN, 'record': {'id': 'q1', 'answer': 'x', 'actor_id': 'user-1',
                                                   'provenance': {'kind': 'user-message', 'ref': 'm'}}}}}}}
        with mock.patch('workflow_lib.store.read_state', return_value=state):
            records = taxonomy.journal_records(Path('/unused'), RUN)
        self.assertEqual([r['op'] for r in records if r['kind'] == 'reviewer-question-answer'], ['b'])


class MinorFixes(unittest.TestCase):
    def test_every_failing_field_gets_its_expected_value_M2(self):
        from workflow_lib.reviews import report_invalid
        error = report_invalid('m', field=['package_hash', 'verdict'], expected={'package_hash': 'h', 'verdict': ['pass']}, package_hash='h')
        self.assertEqual(error.details['expected'], {'package_hash': 'h', 'verdict': ['pass']})
        source = (LIBRARY / 'reviews.py').read_text(encoding='utf-8') + (LIBRARY / 'pr_reviews.py').read_text(encoding='utf-8')
        self.assertNotIn("if failed[0] == 'package_hash'", source)

    def test_the_pr_contract_states_the_pr_only_rules_M3(self):
        from workflow_lib.adversarial_reviews import report_contract
        text = json.dumps(report_contract('pr'))
        for rule in ('source_tags', 'request-changes', 'reject', 'accept', "'PR'".strip("'")):
            self.assertIn(rule, text)
        pr_shape = report_contract('pr')['finding_shape']
        self.assertIn('PR', pr_shape['path'])
        self.assertIn('PR', pr_shape['line'])

    def test_a_hook_stop_names_the_operation_that_cleared_it_M5(self):
        argv = ['host', 'brief', '--root', '/control', '--binding-id', 'b1', '--revision', '1']
        stop = {'source': 'hook', 'run_id': RUN, 'reason_code': 'HOST_CHECK_FAILED', 'recovery': [recovery.command(argv)]}
        result = classify_stop(stop, [call(argv, operation_id='h9')])
        self.assertEqual(result['resolved_by'], {'operation_id': 'h9', 'command': 'host brief'})


if __name__ == '__main__':
    unittest.main()
