"""Task 27e round 3 (re-review R2-1, R2-2).

R2-1: a contract-side stop's recovery is decided from DevFlow's own stored records (the contract the later successful
`review contract` recorded, stamped on its telemetry row when it succeeded; the extension a `build extend-tests`
recorded), never from the --input file on disk.
R2-2: the verifier guard is per item: a missing verification_target_ids list is empty when the item has an extension,
unknown only when it has neither, and one unknown item never switches the check off for a branch-scope contract."""
import json
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/workflow/scripts'))
sys.path.insert(0, str(ROOT / 'tests'))
import test_task27e_neighbor_targets as nt  # noqa: E402  (fixtures only)
import test_task27e_r2 as r2  # noqa: E402  (fixtures only)
from test_hosts import host_state  # noqa: E402
from workflow_lib import stop_taxonomy  # noqa: E402
from workflow_lib.implementation_contracts import unverified_targets  # noqa: E402
from workflow_lib.recovery import attach  # noqa: E402
from workflow_lib.review_policy import new_review_policy  # noqa: E402
from workflow_lib.stop_taxonomy import classify_stop  # noqa: E402

RUN_PY = ROOT / 'skills/workflow/scripts/run.py'


def fixed_w2():
    record = nt.contract('x')
    record.pop('neighboring')
    record['neighboring_disposition'] = {'applicability': 'not-applicable', 'reason': 'W2 does not touch whitespace.py',
                                         'evidence_refs': ['src/truncate.py']}
    return record


class StoredRenewal(unittest.TestCase):
    setUp = nt.ContractTime.setUp

    def stop(self):
        exc = nt.RecordTime().refusal(nt.W2_TARGETS)
        attached = attach(exc.code, exc.details, {'root': str(self.control), 'run_id': 'run', 'argv': r2.RECORD})
        return {'source': 'cli', 'operation_id': 'record-W2-test-1', 'run_id': 'run', 'reason_code': exc.code,
                'argv': r2.RECORD, 'recovery': attached['recovery'], 'blocker_ids': attached['blocker_ids'],
                'result': 'error', 'ts': '0'}

    def contract(self, record, op, relative=False):
        name = op + '.json'
        (self.temp / name).write_text(json.dumps(record), encoding='utf-8')
        given = name if relative else str(self.temp / name)
        result = subprocess.run([sys.executable, '-B', str(RUN_PY), 'review', 'contract', '--root', str(self.control),
                                 '--run-id', 'run', '--input', given, '--operation-id', op],
                                capture_output=True, text=True, encoding='utf-8', cwd=str(self.temp), check=False)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return self.temp / name

    def classify(self):
        rows = [row for row in stop_taxonomy._all_rows(self.control) if row.get('run_id') == 'run' and row.get('argv')]
        rows = stop_taxonomy._with_attach_scope([self.stop()] + rows, {})
        return classify_stop(rows[0], rows[1:])

    def test_an_input_file_edited_after_the_renewal_does_not_fake_a_fix(self):
        path = self.contract(nt.contract(self.spec_hash), 'contract-W2-review-2')  # recorded still naming W1's targets
        path.write_text(json.dumps(fixed_w2()), encoding='utf-8')  # then the file is edited to look fixed
        self.assertEqual(self.classify()['class'], 'defect')

    def test_a_relative_input_with_a_fixed_stored_contract_is_credited(self):
        record = fixed_w2()
        record['behaviors'][0]['authority_refs'] = ['spec:' + self.spec_hash + '#R1']
        self.contract(record, 'contract-W2-review-2', relative=True)
        result = self.classify()
        self.assertEqual(result['class'], 'agent-recovered', result)
        self.assertEqual(result['resolved_by']['operation_id'], 'contract-W2-review-2')

    def test_the_file_is_never_read_for_contracts_or_extensions(self):
        path = self.temp / 'c.json'
        path.write_text(json.dumps(fixed_w2()), encoding='utf-8')
        rows = stop_taxonomy._with_attach_scope([
            {'run_id': 'run', 'result': 'ok', 'argv': ['review', 'contract', '--root', 'r', '--run-id', 'run', '--input', str(path)]},
            {'run_id': 'run', 'result': 'ok', 'argv': ['build', 'extend-tests', '--root', 'r', '--run-id', 'run', '--item', 'W2',
                                                       '--input', str(path)]}], {})
        self.assertFalse(any('contract_scope' in r or 'extension_scope' in r for r in rows), rows)


class PerItemGuard(unittest.TestCase):
    def subject(self, items, extensions=None):
        state = host_state('/project')
        run = state['runs']['run']
        run.update(review_policy=new_review_policy(), source_identity='src-1')
        run['plan']['work_items'] = items
        if extensions:
            run['test_extensions'] = extensions
        return run

    def items(self):
        return [{'id': 'W1', 'kind': 'code', 'requirement_ids': ['R1']},  # no verification_target_ids list
                {'id': 'W2', 'kind': 'code', 'requirement_ids': ['R1'], 'verification_target_ids': ['t2']}]

    def test_one_item_without_the_list_does_not_switch_off_a_branch_contract(self):
        record = {'scope': {'role': 'branch'}, 'behaviors': [{'id': 'b', 'target_ids': ['t2', 'outside']}]}
        self.assertEqual(unverified_targets(self.subject(self.items()), record), (['outside'], ['behavior']))

    def test_an_item_with_an_extension_but_no_list_counts_its_list_as_empty(self):
        extensions = {'W1': {'item_id': 'W1', 'target_ids': ['e1']}}
        record = {'scope': {'role': 'item', 'item_id': 'W1'}, 'behaviors': [{'id': 'b', 'target_ids': ['e1', 'outside']}]}
        self.assertEqual(unverified_targets(self.subject(self.items(), extensions), record), (['outside'], ['behavior']))

    def test_an_item_with_neither_is_not_judged(self):
        record = {'scope': {'role': 'item', 'item_id': 'W1'}, 'behaviors': [{'id': 'b', 'target_ids': ['anything']}]}
        self.assertEqual(unverified_targets(self.subject(self.items()), record), ([], []))


if __name__ == '__main__':
    unittest.main()
