"""Task 27f G2 (user decision: option A). After an in-review code fix, a behaviour the fix did not touch may draw its
RED discrimination from a retained RED of an earlier attempt of the same item, when the RED's bound test files and
runner are byte-identical in the current GREEN (``contract_additions``), the RED is a passed, fresh RED of this item, a
cited target failed by assertion in it, its source differs from the GREEN's, and the current attempt's own RED/GREEN
pair still validates. Regression tests for the fix go in a new test file (``build extend-tests``).

multi-item2's W3 edited tests/test_slug.py in place, so no RED qualifies for its unchanged behaviours: that shape is
still refused, now with reason RED_EVIDENCE_UNAVAILABLE and a recovery that never redispatches the reviewer.
"""
import copy
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/workflow/scripts'))
sys.path.insert(0, str(ROOT / 'tests'))
from test_oracle_acceptance import EMPTY  # noqa: E402
from test_refusal_recovery import assert_entry_parses  # noqa: E402
from workflow_lib.document_units import digest  # noqa: E402
from workflow_lib.implementation_contracts import contract_binding, record_implementation_contract  # noqa: E402
from workflow_lib.recovery import attach  # noqa: E402
from workflow_lib.review_policy import new_review_policy  # noqa: E402
from workflow_lib.store import WorkflowError  # noqa: E402
from workflow_lib.test_challenges import validate_test_quality  # noqa: E402

OLD = 'tests/test_slug.py'
NEW = 'tests/test_slug_regression.py'
TOOL = ['python', 'tools/test_runner_v2.py', OLD]
A, B, C = 'a' * 64, 'b' * 64, 'c' * 64


def proof(pid, token, phase, contract, source, outcomes, *, baseline=None, classification=None):
    integrity = {'phase': phase, 'contract': contract, 'source_identity': source, 'passed': True,
                 'exit_code': 1 if phase == 'RED' else 0, 'outcomes': outcomes,
                 'classification': classification or {t: ('assertion' if o == 'failed' else 'unknown') for t, o in outcomes.items()},
                 'stdout_ref': 'out-' + pid, 'stderr_ref': 'err-' + pid}
    if baseline:
        integrity['baseline_source'] = baseline
    row = {'id': pid, 'item_id': 'W3', 'token': token, 'phase': phase, 'passed': True, 'fresh': True,
           'integrity': integrity}
    if phase == 'GREEN':
        row['source_identity'] = source
    return row


def fixture(*, in_place=False):
    """W3: attempt a1 (RED r1 on a placeholder fails basic and empty; GREEN g1), reopened by a review; retry a2 adds the
    Kelvin regression test (in a new file, or by editing tests/test_slug.py in place), RED r2 on the pre-fix source fails
    only kelvin, GREEN g2 on the fixed source passes all."""
    item = {'id': 'W3', 'kind': 'code', 'requirement_ids': ['R1'], 'dependencies': []}
    base = {'schema_version': 2, 'report_format': 'json', 'oracle_authority': [{'spec_hash': 'spec', 'requirement_id': 'R1'}],
            'spec_hash': 'spec', 'item_id': 'W3', 'clarification_binding': EMPTY, 'item_contract_hash': digest(item)}
    c1 = {**base, 'targets': ['t_basic', 't_empty'], 'input_hashes': {OLD: A}, 'tool': list(TOOL)}
    if in_place:
        c2 = {**base, 'targets': ['t_basic', 't_empty', 't_kelvin'], 'input_hashes': {OLD: C}, 'tool': list(TOOL)}
    else:
        c2 = {**base, 'targets': ['t_basic', 't_empty', 't_kelvin'], 'input_hashes': {OLD: A, NEW: B},
              'tool': TOOL + [NEW]}
    r1 = proof('r1', 'a1', 'RED', c1, 'placeholder', {'t_basic': 'failed', 't_empty': 'failed'})
    g1 = proof('g1', 'a1', 'GREEN', c1, 'v1', {'t_basic': 'passed', 't_empty': 'passed'}, baseline='placeholder')
    r2 = proof('r2', 'a2', 'RED', c2, 'v1', {'t_basic': 'passed', 't_empty': 'passed', 't_kelvin': 'failed'})
    g2 = proof('g2', 'a2', 'GREEN', c2, 'v2', {'t_basic': 'passed', 't_empty': 'passed', 't_kelvin': 'passed'},
               baseline='v1')
    subject = {'enforcement': {'protocol': 'devflow.python-enforcement/v1', 'policy_version': 1},
               'actors': {'implementer': 'author'}, 'source_identity': 'v2', 'status': 'active',
               'review_policy': new_review_policy(),
               'plan': {'spec_hash': 'spec', 'work_items': [item]},
               'items': {'W3': {'status': 'complete', 'attempts': [{'token': 'a1'}, {'token': 'a2'}]}},
               'verification_proofs': {'r1': r1, 'g1': g1, 'r2': r2, 'g2': g2}}
    behaviors = [('basic', 't_basic'), ('empty', 't_empty'), ('kelvin', 't_kelvin')]
    subject = record_implementation_contract(subject, {
        'scope': {'role': 'item', 'item_id': 'W3'}, 'source_identity': 'v2',
        'behaviors': [{'id': b, 'text': 'Slug rule ' + b + '.', 'target_ids': [t], 'authority_refs': ['spec:spec#R1']}
                      for b, t in behaviors],
        'invariants': [], 'interfaces': [], 'non_goals': [],
        'neighboring_disposition': {'applicability': 'not-applicable', 'reason': 'Isolated fixture.',
                                    'evidence_refs': ['fixture:scope']}})
    rows = []
    for behavior, target in behaviors:
        red = 'r2' if behavior == 'kelvin' else 'r1'
        path = OLD if in_place or behavior != 'kelvin' else NEW
        rows.append({'id': behavior, 'authority_refs': ['spec:spec#R1'], 'oracle_kind': 'approved-rule',
                     'oracle_rationale': 'Stated in the approved specification.',
                     'assertions': [{'target_id': target, 'input_path': path, 'assertion_ref': path + ':10'}],
                     'incorrect_behaviors': [{'text': 'A wrong ' + behavior + ' result.', 'failure_relevance': 'Exact equality.',
                                              'red_proof_id': red, 'green_proof_id': 'g2', 'target_ids': [target]}]})
    report = {'role': 'item', 'item_id': 'W3', 'perspective': 'test', 'verdict': 'pass',
              'test_quality': {'contract_binding': contract_binding(subject, {'role': 'item', 'item_id': 'W3'}),
                               'limitations': [], 'behaviors': rows}}
    package = {'source_identity': 'v2', 'package_hash': 'pkg'}
    return subject, package, report


CTX = {'root': '/control', 'run_id': 'run', 'item_id': 'W3', 'state_version': 7,
       'argv': ['review', 'record', '--root', '/control', '--run-id', 'run', '--package-hash', 'pkg',
                '--actor-id', 'rev', '--invocation-ref', 'ref', '--model-invocation-id', 'inv', '--report-from-receipt']}


class RetainedRed(unittest.TestCase):
    def test_new_file_regression_uses_the_retained_attempt_one_red(self):
        subject, package, report = fixture()
        result = validate_test_quality(subject, package, report)
        self.assertTrue(result['passed'])
        self.assertEqual(set(result['behaviors']), {'W3:basic', 'W3:empty', 'W3:kelvin'})

    def test_in_place_edit_is_refused_red_evidence_unavailable_with_no_redispatch(self):
        subject, package, report = fixture(in_place=True)
        with self.assertRaises(WorkflowError) as caught:
            validate_test_quality(subject, package, report)
        error = caught.exception
        self.assertEqual(error.code, 'TEST_QUALITY_BLOCKED')
        self.assertEqual(error.details['reason'], 'RED_EVIDENCE_UNAVAILABLE')
        self.assertEqual(error.details['behavior_id'], 'basic')
        self.assertEqual(error.details['target_ids'], ['t_basic'])
        self.assertIn('r1', error.details['refused_reds'])
        recovery = attach(error.code, error.details, CTX)['recovery']
        self.assertTrue(recovery)
        for entry in recovery:
            assert_entry_parses(self, entry)
            self.assertNotEqual(entry['argv'][:2], ['review', 'dispatch'])
            self.assertNotEqual((entry.get('then') or [])[:2], ['review', 'dispatch'])
        # Review F2 (27f round 1): the fix is already in the source and the earlier RED's bound file changed, so no RED
        # can show the behaviour. The recovery says so and goes to the person; it never prescribes a RED.
        self.assertEqual((recovery[0]['kind'], recovery[0]['decision']), ('human-decision', 'red-evidence-decision'))
        self.assertIn('no RED', recovery[0]['note'])
        words = [entry['argv'][:2] for entry in recovery] + [(entry.get('then') or [])[:2] for entry in recovery]
        self.assertNotIn(['build', 'verify'], words)
        from workflow_lib.stop_taxonomy import classify_stop
        stop = {'run_id': 'run', 'reason_code': error.code, 'result': 'error', 'recovery': recovery,
                'argv': CTX['argv']}
        self.assertEqual(classify_stop(stop, []), {'class': 'human-approval', 'decision': 'red-evidence-decision',
                                                   'reason_code': 'TEST_QUALITY_BLOCKED', 'outside_spec_list': True})

    def test_current_pair_red_without_the_target_failing_is_also_evidence_unavailable(self):
        """multi-item2's literal report cited the current attempt's RED for basic, where t_basic passed."""
        subject, package, report = fixture(in_place=True)
        report['test_quality']['behaviors'][0]['incorrect_behaviors'][0]['red_proof_id'] = 'r2'
        with self.assertRaises(WorkflowError) as caught:
            validate_test_quality(subject, package, report)
        self.assertEqual(caught.exception.details['reason'], 'RED_EVIDENCE_UNAVAILABLE')

    def test_citing_the_current_red_when_a_retained_one_qualifies_names_it(self):
        """A reviewer-fixable miss: the refusal is a field refusal (redispatch) naming the qualifying RED."""
        subject, package, report = fixture()
        report['test_quality']['behaviors'][0]['incorrect_behaviors'][0]['red_proof_id'] = 'r2'
        with self.assertRaises(WorkflowError) as caught:
            validate_test_quality(subject, package, report)
        self.assertNotEqual(caught.exception.details.get('reason'), 'RED_EVIDENCE_UNAVAILABLE')
        self.assertIn('r1', caught.exception.details['rule'])

    def test_retained_red_whose_bound_file_or_runner_changed_is_refused(self):
        cases = {
            'bound-file': lambda s: s['verification_proofs']['g2']['integrity']['contract']['input_hashes'].__setitem__(OLD, C),
            'runner-argv': lambda s: s['verification_proofs']['g2']['integrity']['contract'].__setitem__(
                'tool', ['python', '-X', 'dev'] + TOOL[1:] + [NEW]),
            'runner-binary': lambda s: (s['verification_proofs']['r1'].__setitem__('runner', {'path': '/py', 'sha256': A}),
                                        s['verification_proofs']['g2'].__setitem__('runner', {'path': '/py', 'sha256': B})),
        }
        for name, change in cases.items():
            subject, package, report = fixture()
            change(subject)
            if name != 'runner-binary':  # keep the current pair's own contract consistent: only the retained RED differs
                subject['verification_proofs']['r2']['integrity']['contract'] = copy.deepcopy(
                    subject['verification_proofs']['g2']['integrity']['contract'])
            with self.subTest(case=name), self.assertRaises(WorkflowError) as caught:
                validate_test_quality(subject, package, report)
            self.assertEqual(caught.exception.details.get('reason'), 'RED_EVIDENCE_UNAVAILABLE', name)

    def test_retained_red_of_another_item_or_not_fresh_is_refused(self):
        for name in ('other-item', 'not-fresh', 'same-source'):
            subject, package, report = fixture()
            r1 = subject['verification_proofs']['r1']
            if name == 'other-item':
                r1['item_id'] = 'W2'
            if name == 'not-fresh':
                r1['fresh'] = False
            if name == 'same-source':
                r1['integrity']['source_identity'] = 'v2'
            with self.subTest(case=name), self.assertRaises(WorkflowError):
                validate_test_quality(subject, package, report)

    def test_the_retained_path_names_why_each_red_does_not_qualify(self):
        """Review F9 (27f round 1): retained_red_refusal's own branches, and a token that is no earlier attempt."""
        from workflow_lib.test_challenges import retained_red_refusal
        cases = {'other-item': ('item_id', 'W2', 'another item'), 'not-fresh': ('fresh', False, 'fresh'),
                 'unknown-token': ('token', 'zz', 'earlier attempt'), 'not-red': ('phase', 'GREEN', 'fresh RED')}
        for name, (field, value, reason) in cases.items():
            subject, _, _ = fixture()
            subject['verification_proofs']['r1'][field] = value
            problem = retained_red_refusal(subject, subject['verification_proofs']['r1'], subject['verification_proofs']['g2'])
            with self.subTest(case=name):
                self.assertIn(reason, problem or '')
        subject, package, report = fixture()
        subject['verification_proofs']['r1']['token'] = 'zz'
        with self.assertRaises(WorkflowError) as caught:
            validate_test_quality(subject, package, report)
        self.assertEqual(caught.exception.details['reason'], 'RED_EVIDENCE_UNAVAILABLE')
        self.assertIn('earlier attempt', caught.exception.details['refused_reds']['r1'])
        for name in ('other-item', 'not-fresh'):
            subject, package, report = fixture()
            subject['verification_proofs']['r1'].update({'item_id': 'W2'} if name == 'other-item' else {'fresh': False})
            with self.subTest(case=name), self.assertRaises(WorkflowError) as caught:
                validate_test_quality(subject, package, report)
            self.assertEqual(caught.exception.code, 'TEST_QUALITY_BLOCKED')

    def test_current_pair_must_still_validate(self):
        subject, package, report = fixture()
        subject['verification_proofs']['r2']['integrity']['source_identity'] = 'elsewhere'  # breaks g2's own pairing
        with self.assertRaises(WorkflowError):
            validate_test_quality(subject, package, report)

    def test_package_lists_qualifying_reds_per_behaviour(self):
        from workflow_lib.adversarial_reviews import review_material, report_contract
        subject, _, _ = fixture()
        material = review_material(subject, {'role': 'item', 'item_id': 'W3'})
        rows = material['red_evidence']['W3']
        self.assertEqual(rows['basic']['qualifying_red_ids'], ['r1'])
        self.assertEqual(rows['kelvin']['qualifying_red_ids'], ['r2'])
        self.assertIn('r1', material['verification_proofs'])
        self.assertIn('red_evidence', report_contract()['test_perspective']['test_quality']['behaviors'])
        subject, _, _ = fixture(in_place=True)
        rows = review_material(subject, {'role': 'item', 'item_id': 'W3'})['red_evidence']['W3']
        self.assertEqual(rows['basic']['qualifying_red_ids'], [])
        self.assertIn('r1', rows['basic']['refused'])

class IneligibleComplete(unittest.TestCase):
    """Side defect 2 (multi-item2 retry-W3-v2): `run retry` on a complete code item names the reverify route."""
    def test_complete_item_names_observe_source_contract_and_reverify(self):
        from workflow_lib.runs import validate_attempt_eligibility
        run = {'status': 'active', 'active_attempt': None,
               'plan': {'work_items': [{'id': 'W3', 'kind': 'code', 'dependencies': []}]},
               'items': {'W3': {'status': 'complete', 'attempts': [{'token': 'a2'}]}}}
        with self.assertRaises(WorkflowError) as caught:
            validate_attempt_eligibility(run, 'W3')
        error = caught.exception
        self.assertEqual(error.code, 'ITEM_INELIGIBLE')
        self.assertEqual(error.details, {'item_id': 'W3', 'status': 'complete'})
        context = {'root': '/control', 'run_id': 'run', 'state_version': 3,
                   'argv': ['run', 'retry', '--root', '/control', '--run-id', 'run', '--item', 'W3']}
        recovery = attach(error.code, error.details, context)['recovery']
        words = [entry['argv'][:2] for entry in recovery]
        self.assertEqual(words, [['enforcement', 'observe-source'], ['review', 'contract'], ['run', 'reverify']])
        self.assertEqual(recovery[-1]['argv'][recovery[-1]['argv'].index('--item') + 1], 'W3')
        for entry in recovery:
            assert_entry_parses(self, entry)

    def test_blocked_item_keeps_the_catalog_recovery(self):
        from workflow_lib.runs import validate_attempt_eligibility
        run = {'status': 'active', 'active_attempt': None,
               'plan': {'work_items': [{'id': 'W1', 'kind': 'code', 'dependencies': []},
                                       {'id': 'W2', 'kind': 'code', 'dependencies': ['W1']}]},
               'items': {'W1': {'status': 'pending', 'attempts': []}, 'W2': {'status': 'pending', 'attempts': []}}}
        with self.assertRaises(WorkflowError) as caught:
            validate_attempt_eligibility(run, 'W2')
        self.assertEqual(caught.exception.details['status'], 'pending')
        recovery = attach('ITEM_INELIGIBLE', caught.exception.details, {'root': '/c', 'run_id': 'run'})['recovery']
        self.assertNotIn(['run', 'reverify'], [entry['argv'][:2] for entry in recovery])


if __name__ == '__main__':
    unittest.main()
