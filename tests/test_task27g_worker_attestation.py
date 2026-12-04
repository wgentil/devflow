"""Task 27g item 11(a): a reconciliation the person authorized by attesting the worker stopped is a human decision.

codex2's reconcile-W1-code-5, reconcile-branch-test-1 and reconcile-W3-test-7 each recorded `host model-reconcile` with a
person's `worker_stop_confirmation`; the receipt (`status: block`, NATIVE_ORPHAN_RECONCILED) was classed opaque-error. It
is the person's worker-stop attestation: declared as a decision and classed human-approval. It is not one of the ten
AUT-10 decisions, so it is listed outside the spec list and never passes silently."""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/workflow/scripts'))

RUN = 'run-1'
RECONCILE = ['host', 'model-reconcile', '--root', '/control', '--operation-id', 'reconcile-W1-code-5', '--file', 'r.json']


class WorkerAttestation(unittest.TestCase):
    def test_the_decision_is_declared(self):
        from workflow_lib.recovery import DECISIONS
        from workflow_lib.stop_taxonomy import OUTSIDE_SPEC_LIST
        self.assertIn('worker-stop-attestation', DECISIONS)
        self.assertIn('worker-stop-attestation', OUTSIDE_SPEC_LIST)

    def test_a_recorded_reconciliation_is_the_persons_attestation(self):
        from workflow_lib.stop_taxonomy import classify_stop
        stop = {'source': 'cli', 'operation_id': 'reconcile-W1-code-5', 'run_id': RUN, 'argv': RECONCILE,
                'reason_code': 'NATIVE_ORPHAN_RECONCILED', 'recovery': [], 'result': 'ok'}
        self.assertEqual(classify_stop(stop, []), {'class': 'human-approval', 'decision': 'worker-stop-attestation',
                                                   'reason_code': 'NATIVE_ORPHAN_RECONCILED', 'outside_spec_list': True})

    def test_a_refused_reconciliation_is_not(self):
        from workflow_lib.stop_taxonomy import classify_stop
        stop = {'source': 'cli', 'operation_id': 'reconcile-x', 'run_id': RUN, 'argv': RECONCILE,
                'reason_code': 'NATIVE_ORPHAN_RECONCILED', 'recovery': [], 'result': 'error'}
        self.assertNotEqual(classify_stop(stop, []).get('decision'), 'worker-stop-attestation')


if __name__ == '__main__':
    unittest.main()
