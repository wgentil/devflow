"""Task 27e round 1.

Ruling AV3: `review contract` records a contract whose neighbouring targets fall outside the item's own verifier (the
protected test_review_contracts fixture needs it), but its receipt carries an advisory naming those targets and the two
honest fixes. The record-time CONTRACT_TARGET_UNVERIFIED refusal, followed by its recovery, is agent-recovered.

Concern 3: `run retry` (and `run next`'s attempt issue) name the active attempt in an ATTEMPT_ACTIVE refusal, and the
recovery finishes that attempt instead of abandoning it."""
import json
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/workflow/scripts'))
sys.path.insert(0, str(ROOT / 'tests'))
import test_task27e_neighbor_targets as nt  # noqa: E402  (fixtures only; its tests are not collected here)
from test_refusal_recovery import assert_entry_parses  # noqa: E402
from workflow_lib.recovery import attach  # noqa: E402
from workflow_lib.runs import validate_attempt_eligibility  # noqa: E402
from workflow_lib.stop_taxonomy import classify_stop  # noqa: E402
from workflow_lib.store import WorkflowError, read_state, transact  # noqa: E402

RUN_PY = ROOT / 'skills/workflow/scripts/run.py'


class ContractAdvisory(unittest.TestCase):
    setUp = nt.ContractTime.setUp
    review_contract = nt.ContractTime.review_contract
    recorded = nt.ContractTime.recorded

    def test_the_multi_item1_shape_records_with_an_advisory(self):
        code, value = self.review_contract(nt.contract(self.spec_hash))
        self.assertEqual(code, 0, value)
        self.assertIn('item:W2', self.recorded(), 'the contract is recorded as before (ruling AV3)')
        advisories = value.get('advisories')
        self.assertIsInstance(advisories, list, value)
        self.assertEqual(len(advisories), 1)
        advisory = advisories[0]
        self.assertEqual(advisory['reason'], 'TARGET_NOT_VERIFIED')
        self.assertEqual(advisory['item_id'], 'W2')
        self.assertEqual(advisory['target_ids'], sorted(nt.W1_TARGETS))
        for target in nt.W1_TARGETS:
            self.assertIn(target, advisory['message'])
        for entry in advisory['recovery']:
            assert_entry_parses(self, entry)
        self.assertIn(['build', 'extend-tests'], [e['argv'][:2] for e in advisory['recovery']])
        self.assertIn('not-applicable', json.dumps(advisory['recovery']))

    def test_a_valid_contract_has_no_advisory(self):
        code, value = self.review_contract(nt.contract(self.spec_hash, neighbors=nt.W2_TARGETS[:1]))
        self.assertEqual(code, 0, value)
        self.assertNotIn('advisories', value)

    def test_a_replay_returns_the_same_advisory(self):
        first = self.review_contract(nt.contract(self.spec_hash))[1]
        again = self.review_contract(nt.contract(self.spec_hash))[1]
        self.assertTrue(again['replayed'])
        self.assertEqual(again['advisories'], first['advisories'])


class RecordTimeClassification(unittest.TestCase):
    """The multi-item1 path: record-W2-test refused contract-side, the host follows the recovery and renews the contract."""

    def stop(self):
        exc = nt.RecordTime().refusal(nt.W2_TARGETS)
        argv = ['review', 'record', '--root', '/control', '--run-id', 'run', '--package-hash', 'p' * 64,
                '--actor-id', 'reviewer-test', '--invocation-ref', 'inv-1', '--report-json', 'report.json',
                '--operation-id', 'record-W2-test-1']
        attached = attach(exc.code, exc.details, {'root': '/control', 'run_id': 'run', 'argv': argv})
        return {'source': 'cli', 'operation_id': 'record-W2-test-1', 'run_id': 'run', 'reason_code': exc.code,
                'argv': argv, 'recovery': attached['recovery'], 'blocker_ids': attached['blocker_ids'], 'result': 'error'}

    def test_renewing_the_contract_after_the_refusal_is_agent_recovered(self):
        """Round 2 (I1): the renewal is read from its --input, so it is a real file: W2's contract, fixed."""
        import tempfile
        from workflow_lib.stop_taxonomy import _with_attach_scope
        fixed = nt.contract('x')
        fixed.pop('neighboring')
        fixed['neighboring_disposition'] = {'applicability': 'not-applicable', 'reason': 'W2 does not touch W1.',
                                            'evidence_refs': ['src/truncate.py']}
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / 'contract-W2-review-2.json'
            path.write_text(json.dumps(fixed), encoding='utf-8')
            renew = ['review', 'contract', '--root', '/control', '--run-id', 'run', '--input', str(path),
                     '--operation-id', 'contract-W2-review-2']
            # Round 3 (R2-1): the stored contract is stamped on the row when the renewal succeeds (recorded_scope).
            rows = _with_attach_scope([self.stop(), {'operation_id': 'contract-W2-review-2', 'run_id': 'run',
                                                     'result': 'ok', 'argv': renew,
                                                     'contract_scope': {'item_id': 'W2', 'target_ids': nt.W2_TARGETS}}], {})
            result = classify_stop(rows[0], rows[1:])
        self.assertEqual(result['class'], 'agent-recovered', result)
        self.assertEqual(result['resolved_by'], {'operation_id': 'contract-W2-review-2', 'command': 'review contract'})

    def test_without_the_renewal_it_stays_a_defect(self):
        self.assertEqual(classify_stop(self.stop(), [])['class'], 'defect')


class RetryAndNext(unittest.TestCase):
    def run_with_active(self, status='active'):
        active = {'token': 'tok-w1', 'item_id': 'W1', 'state_version': 3, 'status': status, 'result': None}
        return {'id': 'run', 'status': 'active', 'state_version': 3, 'active_attempt': active,
                'plan': {'work_items': [{'id': 'W1', 'kind': 'code', 'dependencies': []},
                                        {'id': 'W2', 'kind': 'code', 'dependencies': []}]},
                'items': {'W1': {'status': 'pending', 'attempts': [dict(active)]},
                          'W2': {'status': 'pending', 'attempts': []}}}

    def test_attempt_issue_names_the_active_attempt_and_finishes_it(self):
        with self.assertRaises(WorkflowError) as caught:
            validate_attempt_eligibility(self.run_with_active(), 'W2')
        exc = caught.exception
        self.assertEqual(exc.code, 'ATTEMPT_ACTIVE')
        self.assertEqual((exc.details.get('active_attempt'), exc.details.get('item_id')), ('tok-w1', 'W1'))
        argv = ['run', 'next', '--root', '/control', '--run-id', 'run', '--item', 'W2', '--operation-id', 'next-W2']
        recovery = attach(exc.code, exc.details, {'root': '/control', 'run_id': 'run', 'item_id': 'W2', 'argv': argv})['recovery']
        for entry in recovery:
            assert_entry_parses(self, entry)
            self.assertNotIn('abandon', entry['argv'])
        self.assertEqual(recovery[0]['argv'][:2], ['build', 'verify'])
        self.assertEqual(recovery[-1]['argv'][:2], ['run', 'result'])
        self.assertEqual(recovery[-1]['then'], argv)

    def cli_retry(self, temporary, last_status):
        project = Path(temporary) / 'project'
        project.mkdir()
        subprocess.run(['git', 'init', '-q', str(project)], check=True)
        control = Path(temporary) / 'control'
        from test_hosts import host_state
        state = host_state(str(project))
        run = state['runs']['run']
        run['state_version'] = 0
        run['active_attempt'] = {'item_id': 'W1', 'token': 't', 'state_version': 0, 'status': 'active'}
        run['items']['W1']['attempts'] = [{'token': 't', 'item_id': 'W1', 'state_version': 0, 'status': last_status}]
        transact(control, 0, 'fixture', {'kind': 'fixture', 'payload': state})
        result = subprocess.run([sys.executable, '-B', str(RUN_PY), 'run', 'retry', '--root', str(control), '--run-id', 'run',
                                 '--item', 'W1', '--operation-id', 'retry-W1'], capture_output=True, text=True, check=False)
        self.assertTrue(result.stdout.strip(), result.stderr)
        return json.loads(result.stdout)

    def test_retry_names_the_active_attempt_and_records_its_result_first(self):
        import tempfile
        for last_status in ('active', 'verified'):
            with self.subTest(last=last_status), tempfile.TemporaryDirectory() as temporary:
                value = self.cli_retry(temporary, last_status)
                self.assertEqual(value['error'], 'ATTEMPT_ACTIVE', value)
                self.assertEqual(value.get('active_attempt'), 't')
                self.assertEqual(value.get('item_id'), 'W1')
                recovery = value['recovery']
                for entry in recovery:
                    assert_entry_parses(self, entry)
                    self.assertNotIn('abandon', entry['argv'])
                self.assertEqual(recovery[0]['argv'][:2], ['run', 'result'])
                self.assertEqual(recovery[0]['argv'][recovery[0]['argv'].index('--attempt-id') + 1], 't')
                self.assertEqual(recovery[-1]['then'][:2], ['run', 'retry'])
                self.assertIn('failed', json.dumps(recovery[0]))


if __name__ == '__main__':
    unittest.main()
