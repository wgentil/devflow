"""Task 27g item 12: codex2's configure-effects:text-helpers:1 refused INVALID_EVENT, and its recovery said "Correct the
host event: supported kind, known host and role, and the current binding revision", which is about host events, not an
enforcement input. The refusal now says an enforcement request is {run_id, record}, and the recovery is the person's own
decision command again with that shape. The stop belongs to that decision (effect-limits-approval), which the committed
configure-effects then records."""
import contextlib
import io
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/workflow/scripts'))
sys.path.insert(0, str(ROOT / 'tests'))
import test_evidence  # noqa: E402
import run as devflow_run  # noqa: E402

LIMITS = {'max_attempts': 40, 'max_estimated_cost': 80, 'max_elapsed_ms': 28800000,
          'authorization': {'approved': True, 'actor_id': 'human-approver', 'reason': 'acceptance run'}}


class EnforcementInput(unittest.TestCase):
    def setUp(self):
        self.f = test_evidence.EvidenceTests()
        self.f.setUp()
        self.addCleanup(self.f.tearDown)
        self.root = self.f.root

    def call(self, request, op='configure-effects:run-1:1'):
        path = self.root.parent / (op.replace(':', '-') + '.json')
        path.write_text(json.dumps(request))
        argv = ['enforcement', 'configure-effects', '--root', str(self.root), '--input', str(path), '--operation-id', op]
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = devflow_run.main(argv)
        return code, json.loads(out.getvalue()), argv

    def test_a_flat_request_is_named_and_recovered_by_the_decision_command(self):
        code, result, argv = self.call({'run_id': 'run-1', **LIMITS})
        self.assertNotEqual(code, 0)
        self.assertEqual(result['error'], 'INVALID_EVENT')
        self.assertIn('under record', result['message'])
        entry = result['recovery'][0]
        self.assertEqual((entry['kind'], entry.get('decision')), ('human-decision', 'effect-limits-approval'))
        self.assertEqual(entry['argv'][:2], ['enforcement', 'configure-effects'])
        self.assertIn('record', json.dumps(entry['inputs']))
        self.assertNotIn('host event', json.dumps(result['recovery']))
        devflow_run.build_parser().parse_args(entry['argv'])
        from workflow_lib.stop_taxonomy import classify_stop
        stop = {'source': 'cli', 'operation_id': 'op-7', 'run_id': 'run-1', 'argv': argv, 'reason_code': 'INVALID_EVENT',
                'recovery': result['recovery'], 'blocker_ids': result.get('blocker_ids'), 'result': 'error'}
        self.assertEqual(classify_stop(stop, [])['decision'], 'effect-limits-approval')
        code, result, _ = self.call({'run_id': 'run-1', 'record': LIMITS}, op='configure-effects:run-1:2')
        self.assertNotEqual(result.get('error'), 'INVALID_EVENT', 'the {run_id, record} shape passes the shape check')


if __name__ == '__main__':
    unittest.main()
