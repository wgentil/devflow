"""Task 27b F4(b), a user-approved rule change: a stop that names no run is attributed to the run only when the control
root holds exactly one run and the stop precedes that run's start. It is then classified by the normal rules; every other
unattributed stop still fails the report."""
import json
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tests'))
sys.path.insert(0, str(ROOT / 'skills/workflow/scripts'))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_stop_taxonomy import defects_of, passes_once_delivered  # noqa: E402
from workflow_lib.stop_taxonomy import acceptance_report, record_stop

RUN = 'slugify-run'


class PreRunStops(unittest.TestCase):
    def root(self, *runs):
        from test_stop_taxonomy import seed_state
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = seed_state(Path(temp.name) / 'control', *runs)
        (root / 'inputs').mkdir()
        # The attach file names no run, so F9 cannot attribute the stop from it.
        (root / 'inputs/host-attach.json').write_text(json.dumps({'binding_id': 'b1', 'host': 'claude', 'session_id': 's1',
            'actor_id': 'claude-implementer', 'role': 'implementer', 'project_dir': '/p'}), encoding='utf-8')
        return root

    def attach(self, root, op):
        return ['host', 'attach', '--root', str(root), '--file', str(root / 'inputs/host-attach.json'),
                '--loaded-release', str(root / 'inputs/release.json'), '--operation-id', op]

    def write(self, root, rows):
        with (root / 'offload.jsonl').open('w', encoding='utf-8') as handle:
            for row in rows:
                handle.write(json.dumps(row) + '\n')

    def walkthrough_rows(self, root):
        """walkthrough2's host-attach-1 shape: the hash passed as --loaded-release, refused with the descriptor recovery,
        then the same attach with the saved file. Here the refusal comes before the run starts."""
        refused = self.attach(root, 'host-attach-1')
        refused[refused.index('--loaded-release') + 1] = '91f3' * 16
        recovery = [{'kind': 'command', 'cli': 'devflow', 'argv': ['version'], 'inputs': {}, 'then': self.attach(root, 'host-attach-1')},
                    {'kind': 'command', 'cli': 'devflow', 'argv': self.attach(root, 'host-attach-1'),
                     'inputs': {'--loaded-release': {'from': 'the descriptor file captured at session start'}}}]
        return [{'argv': refused, 'blocker_ids': ['input:--loaded-release'], 'operation_id': 'host-attach-1',
                 'reason_code': 'INVALID_INPUT', 'recovery': recovery, 'result': 'error', 'ts': '2026-12-02T04:58:20.000000Z'},
                {'argv': self.attach(root, 'host-attach-1'), 'operation_id': 'host-attach-1', 'result': 'ok',
                 'journal_operation_ids': ['host-attach-1'], 'run_id': RUN, 'ts': '2026-12-02T04:58:25.000000Z'},
                {'argv': ['run', 'start', '--root', str(root), '--run-id', RUN], 'operation_id': 'run-start-1', 'result': 'ok',
                 'run_id': RUN, 'ts': '2026-12-02T04:58:30.000000Z'}]

    def test_a_pre_run_stop_in_a_single_run_root_is_classified_by_the_normal_rules(self):
        root = self.root(RUN)
        self.write(root, self.walkthrough_rows(root))
        report = acceptance_report(root, RUN, approval_limits={'*': 9})
        self.assertEqual(report['unattributed'], [])
        listed = [s for s in report['stops'] if s.get('reason_code') == 'INVALID_INPUT']
        self.assertEqual([(s['class'], s.get('resolved_by')) for s in listed],
                         [('agent-recovered', {'operation_id': 'host-attach-1', 'command': 'host attach'})])
        self.assertEqual(defects_of(report), [])
        self.assertTrue(passes_once_delivered(report))

    def test_the_same_stop_in_a_root_with_two_runs_stays_unattributed(self):
        root = self.root(RUN, 'other-run')
        self.write(root, self.walkthrough_rows(root))
        report = acceptance_report(root, RUN, approval_limits={'*': 9})
        self.assertEqual([s['operation_id'] for s in report['unattributed']], ['host-attach-1'])
        self.assertIn('host-attach-1', [d.get('operation_id') for d in defects_of(report) if d.get('unattributed')])
        self.assertFalse(passes_once_delivered(report))

    def test_a_pre_run_stop_with_no_recovery_is_a_defect(self):
        root = self.root(RUN)
        rows = self.walkthrough_rows(root)
        bare = {'argv': ['host', 'init', '--root', str(root), '--project-dir', '/p'], 'operation_id': 'init-1',
                'reason_code': 'PROJECT_INVALID', 'result': 'error', 'ts': '2026-12-02T04:58:10.000000Z'}
        self.write(root, [bare] + rows[1:])
        report = acceptance_report(root, RUN, approval_limits={'*': 9})
        self.assertEqual(report['unattributed'], [])
        self.assertEqual([(d['reason_code'], d['defect_kind']) for d in defects_of(report)], [('PROJECT_INVALID', 'opaque-error')])
        # A hook block before the start is classified by the hook rules: with no recovery it is a hook deadlock.
        record_stop(root, {'source': 'hook', 'reason_code': 'BINDING_DETACHED', 'recovery': [], 'ts': '2026-12-02T04:58:11.000000Z'})
        report = acceptance_report(root, RUN, approval_limits={'*': 9})
        self.assertEqual(report['unattributed'], [])
        self.assertIn(('BINDING_DETACHED', 'hook-deadlock'), [(d['reason_code'], d['defect_kind']) for d in defects_of(report)])
        self.assertFalse(passes_once_delivered(report))

    def test_a_stop_after_the_run_start_that_names_no_run_still_fails(self):
        root = self.root(RUN)
        self.write(root, self.walkthrough_rows(root))
        record_stop(root, {'source': 'hook', 'reason_code': 'BINDING_DETACHED', 'recovery': [], 'ts': '2026-12-02T04:59:00.000000Z'})
        report = acceptance_report(root, RUN, approval_limits={'*': 9})
        self.assertEqual([s['reason_code'] for s in report['unattributed']], ['BINDING_DETACHED'])
        self.assertFalse(passes_once_delivered(report))


if __name__ == '__main__':
    unittest.main()
