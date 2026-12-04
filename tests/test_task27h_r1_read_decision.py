"""Task 27h round 1, I1: `host-environment-decision` names `run status` as its argv (the person repairs the host outside
DevFlow). A read-only command never counts as a human decision, so a `run status` between a protocol refusal and its
successful rerun keeps the stop agent-recovered. A real `run approve` still breaks an unrelated chain."""
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/workflow/scripts'))
from workflow_lib.recovery import attach  # noqa: E402
from workflow_lib.stop_taxonomy import classify_stop  # noqa: E402

DISPATCH = ['review', 'dispatch', '--root', '/c', '--run-id', 'run', '--input', 'd.json', '--operation-id', 'd-1']


def stop():
    recovery = attach('NATIVE_UNAVAILABLE', {'phase': 'protocol', 'server_error': 'workspace routing discovery failed'},
                      {'root': '/c', 'run_id': 'run', 'state_version': 4, 'argv': DISPATCH})['recovery']
    return {'run_id': 'run', 'argv': DISPATCH, 'reason_code': 'NATIVE_UNAVAILABLE', 'result': 'error',
            'operation_id': 'd-1', 'recovery': recovery}


def rerun(op='rerun:run:4:d-1'):
    return {'run_id': 'run', 'result': 'ok', 'operation_id': op, 'argv': DISPATCH[:-1] + [op]}


class ReadIsNotADecision(unittest.TestCase):
    def test_a_status_read_keeps_the_rerun_resolution(self):
        status = {'run_id': 'run', 'result': 'ok', 'argv': ['run', 'status', '--root', '/c', '--run-id', 'run']}
        self.assertEqual(classify_stop(stop(), [rerun()])['class'], 'agent-recovered')
        self.assertEqual(classify_stop(stop(), [status, rerun()])['class'], 'agent-recovered')

    def test_a_real_approval_still_breaks_the_chain(self):
        approve = {'run_id': 'run', 'result': 'ok', 'argv': ['run', 'approve', '--root', '/c', '--run-id', 'run',
                                                             '--input', 'a.json']}
        self.assertNotEqual(classify_stop(stop(), [approve, rerun()])['class'], 'agent-recovered')


if __name__ == '__main__':
    unittest.main()
