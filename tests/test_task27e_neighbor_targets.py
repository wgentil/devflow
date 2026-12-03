"""Task 27e M1-F1 (ruling AV1) and the contract input envelope.

A contract's neighbouring target_ids must be targets the item's own verification runs: its plan verification_target_ids
plus its `build extend-tests` targets. multi-item1's W2 contract named W1's test targets as neighbours, so no test review
could pass (the coverage rule needs them asserted; the GREEN-membership rule needs every assertion in W2's own GREEN).
At `review record`, a coverage refusal caused by the contract's neighbouring list is a contract-side refusal whose
recovery renews the contract, never a reviewer redispatch. Neither rule is loosened.

The ruling's contract-time refusal at `review contract` is not made: the protected tests/test_review_contracts.py
records, through that command, a contract whose neighbouring target is outside its item's verifier (see the 27e report).
"""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/workflow/scripts'))
sys.path.insert(0, str(ROOT / 'tests'))
from test_hosts import host_state  # noqa: E402
from test_refusal_recovery import assert_entry_parses  # noqa: E402
from workflow_lib.implementation_contracts import contract_binding, record_implementation_contract  # noqa: E402
from workflow_lib.recovery import attach  # noqa: E402
from workflow_lib.review_policy import new_review_policy  # noqa: E402
from workflow_lib.store import WorkflowError, read_state, transact  # noqa: E402
from workflow_lib.test_challenges import validate_test_quality  # noqa: E402

RUN_PY = ROOT / 'skills/workflow/scripts/run.py'
W1_TARGETS = ['tests.test_whitespace.NormalizeWhitespaceTests.test_collapses_mixed_whitespace_and_strips',
              'tests.test_whitespace.NormalizeWhitespaceTests.test_no_break_space_becomes_single_space']
W2_TARGETS = ['tests.test_truncate.TruncateTests.test_short_text_unchanged',
              'tests.test_truncate.TruncateTests.test_long_text_gets_ellipsis']


def plan_items():
    return [{'id': 'W1', 'kind': 'code', 'requirement_ids': ['R1'], 'dependencies': [],
             'verification_target_ids': list(W1_TARGETS), 'verification_inputs': ['tests/test_whitespace.py']},
            {'id': 'W2', 'kind': 'code', 'requirement_ids': ['R1'], 'dependencies': ['W1'],
             'verification_target_ids': list(W2_TARGETS), 'verification_inputs': ['tests/test_truncate.py']}]


def contract(spec_hash, neighbors=W1_TARGETS):
    """contract-W2-review-1.json's shape: W2's own behaviour, and W1's tests named as a neighbouring case."""
    return {'scope': {'role': 'item', 'item_id': 'W2'}, 'source_identity': 'src-1',
            'behaviors': [{'id': 'truncate', 'text': 'Truncate long text with an ellipsis.',
                           'authority_refs': ['spec:' + spec_hash + '#R1'], 'target_ids': list(W2_TARGETS)}],
            'invariants': ['Inputs are never mutated.'], 'non_goals': ['Changing whitespace rules.'],
            'interfaces': ['truncate(text, limit)'],
            'neighboring': [{'behavior': 'normalize_whitespace (W1) behavior stays unchanged',
                             'reason': 'W2 depends on W1.', 'evidence_refs': ['tests/test_whitespace.py'],
                             'target_ids': list(neighbors)}]}


class ContractTime(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.temp = Path(temp.name)
        project = self.temp / 'project'
        project.mkdir()
        subprocess.run(['git', 'init', '-q', str(project)], check=True)
        self.control = self.temp / 'control'
        state = host_state(str(project))
        run = state['runs']['run']
        run.update(enforcement={'protocol': 'devflow.python-enforcement/v1', 'policy_version': 1},
                   review_policy=new_review_policy(), state_version=0, source_identity='src-1',
                   items={'W1': {'status': 'complete', 'attempts': [{'token': 't1'}]},
                          'W2': {'status': 'pending', 'attempts': [{'token': 't2'}]}},
                   active_attempt={'item_id': 'W2', 'token': 't2'})
        run['plan']['work_items'] = plan_items()
        self.spec_hash = run['plan']['spec_hash']
        transact(self.control, 0, 'fixture', {'kind': 'fixture', 'payload': state})

    def review_contract(self, record, op='contract-W2-review-1'):
        path = self.temp / (op + '.json')
        path.write_text(json.dumps(record), encoding='utf-8')
        result = subprocess.run([sys.executable, '-B', str(RUN_PY), 'review', 'contract', '--root', str(self.control),
                                 '--run-id', 'run', '--input', str(path), '--operation-id', op],
                                capture_output=True, text=True, encoding='utf-8', check=False)
        self.assertTrue(result.stdout.strip(), result.stderr)
        return result.returncode, json.loads(result.stdout)

    def recorded(self):
        return read_state(self.control)['data']['runs']['run'].get('implementation_contracts', {})

    def test_a_neighbour_inside_the_item_verifier_records(self):
        code, value = self.review_contract(contract(self.spec_hash, neighbors=W2_TARGETS[:1]))
        self.assertEqual(code, 0, value)
        self.assertIn('item:W2', self.recorded())

    def test_a_not_applicable_disposition_records(self):
        record = contract(self.spec_hash)
        record.pop('neighboring')
        record['neighboring_disposition'] = {'applicability': 'not-applicable', 'evidence_refs': ['plan:W1'],
                                             'reason': "W2 does not change W1's code; W1's own tests are W1's evidence."}
        code, value = self.review_contract(record)
        self.assertEqual(code, 0, value)

    def test_the_enveloped_record_is_refused_with_its_own_reason(self):
        code, value = self.review_contract({'run_id': 'run', 'record': contract(self.spec_hash, neighbors=W2_TARGETS)},
                                           op='contract-W1-v1')
        self.assertNotEqual(code, 0)
        self.assertEqual(value['error'], 'IMPLEMENTATION_CONTRACT_BLOCKED')
        self.assertEqual(value['reason'], 'ENVELOPE_NOT_EXPECTED')
        self.assertEqual(value['unexpected_fields'], ['record', 'run_id'])
        self.assertIn('bare', value['message'])
        for entry in value['recovery']:
            assert_entry_parses(self, entry)
        self.assertIn('bare', json.dumps(value['recovery']))

    def test_a_foreign_field_keeps_its_message(self):
        record = contract(self.spec_hash, neighbors=W2_TARGETS)
        record['commands'] = ['rm -rf /']
        code, value = self.review_contract(record, op='contract-foreign')
        self.assertEqual(value['error'], 'IMPLEMENTATION_CONTRACT_BLOCKED')
        self.assertEqual(value['message'], 'Contract fields cannot import approval/history or commands.')


class ExtendedVerifier(unittest.TestCase):
    def subject(self):
        state = host_state('/project')
        run = state['runs']['run']
        run.update(enforcement={'protocol': 'devflow.python-enforcement/v1', 'policy_version': 1},
                   review_policy=new_review_policy(), source_identity='src-1', state_version=1)
        run['plan']['work_items'] = plan_items()
        return run

    def test_extension_targets_count_as_the_item_verifier(self):
        from workflow_lib.implementation_contracts import unverified_neighbors
        subject = self.subject()
        record = contract(subject['plan']['spec_hash'])
        self.assertEqual(unverified_neighbors(subject, record), sorted(W1_TARGETS))
        self.assertEqual(unverified_neighbors(subject, contract(subject['plan']['spec_hash'], neighbors=W2_TARGETS)), [])
        subject['test_extensions'] = {'W2': {'item_id': 'W2', 'target_ids': list(W1_TARGETS),
                                             'input_bindings': {'tests/test_whitespace.py': {'sha256': 'a' * 64}}}}
        self.assertEqual(unverified_neighbors(subject, record), [])
        self.assertEqual(unverified_neighbors(subject, {**record, 'scope': {'role': 'branch'}}), [])


class RecordTime(unittest.TestCase):
    """A contract recorded before this check (stored directly): the record-time refusal names the contract, not the report."""

    def subject(self):
        state = host_state('/project')
        run = state['runs']['run']
        run.update(enforcement={'protocol': 'devflow.python-enforcement/v1', 'policy_version': 1},
                   review_policy=new_review_policy(), source_identity='src-1', state_version=1,
                   items={'W1': {'status': 'complete', 'attempts': [{'token': 't1'}]},
                          'W2': {'status': 'pending', 'attempts': [{'token': 't2'}]}})
        run['plan']['work_items'] = plan_items()
        return record_implementation_contract(run, contract(run['plan']['spec_hash']))

    def report(self, subject, targets):
        spec_hash = subject['plan']['spec_hash']
        return {'role': 'item', 'item_id': 'W2', 'test_quality': {
            'contract_binding': contract_binding(subject, {'role': 'item', 'item_id': 'W2'}), 'limitations': [],
            'behaviors': [{'id': 'truncate', 'oracle_kind': 'approved-rule', 'oracle_rationale': 'R1 says so.',
                           'authority_refs': ['spec:' + spec_hash + '#R1'],
                           'assertions': [{'target_id': t, 'input_path': 'tests/' + t.split('.')[1] + '.py',
                                           'assertion_ref': 'L1'} for t in targets],
                           'incorrect_behaviors': [{'text': 'No ellipsis.', 'failure_relevance': 'asserted',
                                                    'red_proof_id': 'red', 'green_proof_id': 'green',
                                                    'target_ids': W2_TARGETS[:1]}]}]}}

    def refusal(self, targets):
        subject = self.subject()
        with self.assertRaises(WorkflowError) as caught:
            validate_test_quality(subject, {'source_identity': 'src-1'}, self.report(subject, targets))
        return caught.exception

    def test_the_contract_side_refusal_is_the_same_with_or_without_the_dependency_targets(self):
        for targets in (W2_TARGETS, W2_TARGETS + W1_TARGETS):
            with self.subTest(asserted=len(targets)):
                exc = self.refusal(targets)
                self.assertEqual(exc.code, 'TEST_QUALITY_BLOCKED')
                self.assertEqual(exc.details['reason'], 'CONTRACT_TARGET_UNVERIFIED')
                self.assertEqual(exc.details['item_id'], 'W2')
                self.assertEqual(exc.details['target_ids'], sorted(W1_TARGETS))
                self.assertTrue(exc.details['field'])

    def test_its_recovery_renews_the_contract_and_never_redispatches(self):
        exc = self.refusal(W2_TARGETS)
        argv = ['review', 'record', '--root', '/control', '--run-id', 'run', '--package-hash', 'p' * 64,
                '--actor-id', 'reviewer-test', '--invocation-ref', 'inv-1', '--report-json', 'report.json',
                '--operation-id', 'record-W2-test-1']
        recovery = attach(exc.code, exc.details, {'root': '/control', 'run_id': 'run', 'argv': argv})['recovery']
        self.assertTrue(recovery)
        for entry in recovery:
            assert_entry_parses(self, entry)
            for step in (entry.get('argv') or [], entry.get('then') or []):
                self.assertNotEqual(step[:2], ['review', 'dispatch'], entry)
        self.assertIn(['review', 'contract'], [e['argv'][:2] for e in recovery] + [(e.get('then') or [])[:2] for e in recovery])
        text = json.dumps(recovery)
        self.assertIn('neighboring_disposition', text)
        self.assertIn('build', text)
        self.assertIn('extend-tests', text)

    def test_a_report_only_gap_still_redispatches(self):
        """A neighbour inside the verifier that the report leaves out is the reviewer's to fix (the rule is unchanged)."""
        state = host_state('/project')
        run = state['runs']['run']
        run.update(enforcement={'protocol': 'devflow.python-enforcement/v1', 'policy_version': 1},
                   review_policy=new_review_policy(), source_identity='src-1', state_version=1,
                   items={'W1': {'status': 'complete', 'attempts': [{'token': 't1'}]},
                          'W2': {'status': 'pending', 'attempts': [{'token': 't2'}]}})
        run['plan']['work_items'] = plan_items()
        subject = record_implementation_contract(run, contract(run['plan']['spec_hash'], neighbors=W2_TARGETS[1:]))
        with self.assertRaises(WorkflowError) as caught:
            validate_test_quality(subject, {'source_identity': 'src-1'}, self.report(subject, W2_TARGETS[:1]))
        self.assertNotIn('reason', caught.exception.details)
        self.assertEqual(caught.exception.details['field'], 'test_quality.behaviors[truncate].assertions')


if __name__ == '__main__':
    unittest.main()
