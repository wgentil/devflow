"""Round 2, AP3: a `review dispatch` STALE_STATE stop is cleared only by a later dispatch of the same perspective, read
from each call's --input (in walkthrough2 every stop showed resolved_by the test perspective's dispatch)."""
import json
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/workflow/scripts'))
sys.path.insert(0, str(ROOT / 'tests'))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_stop_taxonomy import defects_of, passes_once_delivered  # noqa: E402
from workflow_lib.stop_taxonomy import acceptance_report

RUN = 'slugify-run'


class DispatchStops(unittest.TestCase):
    def setUp(self):
        from test_stop_taxonomy import seed_state
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = seed_state(Path(temp.name) / 'control', RUN)
        (self.root / 'inputs').mkdir()
        self.rows = [{'argv': ['run', 'start', '--root', str(self.root), '--run-id', RUN], 'result': 'ok', 'run_id': RUN,
                      'operation_id': 'run-start-1', 'ts': '2026-12-02T17:30:00.000000Z'}]
        self.second = 0

    def ts(self):
        self.second += 1
        return '2026-12-02T17:32:%02d.000000Z' % self.second

    def argv(self, perspective, op):
        path = self.root / 'inputs' / ('dispatch-item-%s.json' % perspective)
        path.write_text(json.dumps({'run_id': RUN, 'binding_id': 'item-%s-reviewer-binding' % perspective, 'revision': 1,
                                    'perspective': perspective, 'invocation_id': 'item-W1-%s-1' % perspective,
                                    'prompt': 'Review.', 'estimated_cost': 1}), encoding='utf-8')
        return ['review', 'dispatch', '--root', str(self.root), '--run-id', RUN, '--input', str(path), '--operation-id', op]

    def stale(self, perspective):
        op = 'dispatch-item-W1-%s-1' % perspective
        argv = self.argv(perspective, op)
        recovery = [{'kind': 'command', 'cli': 'devflow', 'argv': ['run', 'status', '--root', str(self.root), '--run-id', RUN], 'inputs': {}},
                    {'kind': 'command', 'cli': 'devflow', 'argv': argv, 'inputs': {}}]
        self.rows.append({'argv': argv, 'blocker_ids': ['state:STALE_STATE'], 'operation_id': op, 'reason_code': 'STALE_STATE',
                          'recovery': recovery, 'result': 'error', 'run_id': RUN, 'ts': self.ts()})

    def ok(self, perspective):
        op = 'dispatch-item-W1-%s-1' % perspective
        self.rows.append({'argv': self.argv(perspective, op), 'operation_id': op, 'result': 'ok', 'run_id': RUN, 'ts': self.ts()})

    def report(self):
        with (self.root / 'offload.jsonl').open('w', encoding='utf-8') as handle:
            for row in self.rows:
                handle.write(json.dumps(row) + '\n')
        return acceptance_report(self.root, RUN, approval_limits={'*': 9})

    def test_each_stale_dispatch_is_cleared_by_its_own_perspective(self):
        self.ok('code'); self.stale('security'); self.stale('architecture')
        self.ok('test'); self.ok('architecture'); self.ok('security')
        stops = {s['operation_id']: s for s in self.report()['stops'] if s.get('reason_code') == 'STALE_STATE'}
        for perspective in ('security', 'architecture'):
            with self.subTest(perspective=perspective):
                self.assertEqual(stops['dispatch-item-W1-%s-1' % perspective]['resolved_by']['operation_id'],
                                 'dispatch-item-W1-%s-1' % perspective)

    def test_a_perspective_never_dispatched_again_stays_a_defect(self):
        self.stale('security'); self.ok('test')
        report = self.report()
        self.assertEqual([d['operation_id'] for d in defects_of(report)], ['dispatch-item-W1-security-1'])
        self.assertFalse(passes_once_delivered(report))


if __name__ == '__main__':
    unittest.main()
