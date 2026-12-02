"""Task 27b F8/F9: a `host attach` stop is attributed from its input file's run_id, and is cleared only by a later
successful attach of the same binding (or role, perspective and package), as AM1 matches `review record` perspectives."""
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
PACKAGE = 'c' * 64
PERSPECTIVES = ('code', 'test', 'architecture', 'security')


def conflict_recovery(root, path, op):
    attach = ['host', 'attach', '--root', str(root), '--file', str(path), '--loaded-release', str(root / 'inputs/release.json'),
              '--operation-id', op]
    return [{'kind': 'command', 'cli': 'devflow', 'argv': ['host', 'status', '--root', str(root), '--host', 'claude',
                                                           '--session-id', '<session-id>'], 'inputs': {}},
            {'kind': 'command', 'cli': 'devflow', 'argv': attach, 'inputs': {'--file': {'fix': 'the host event'}}}]


class AttachStops(unittest.TestCase):
    def setUp(self):
        from test_stop_taxonomy import seed_state
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = seed_state(Path(temp.name) / 'control', RUN)
        (self.root / 'inputs').mkdir()
        self.rows = [{'argv': ['run', 'start', '--root', str(self.root), '--run-id', RUN], 'result': 'ok', 'run_id': RUN,
                      'operation_id': 'run-start-1', 'ts': '2026-12-02T04:58:30.000000Z'}]
        self.minute = 0

    def ts(self):
        self.minute += 1
        return '2026-12-02T05:%02d:00.000000Z' % self.minute

    def attach_file(self, perspective):
        path = self.root / 'inputs' / ('attach-item-%s.json' % perspective)
        path.write_text(json.dumps({'binding_id': 'item-%s-reviewer-binding' % perspective, 'host': 'claude',
                                    'session_id': 'slugify-run-item-%s-reviewer' % perspective,
                                    'actor_id': 'claude-item-%s-reviewer' % perspective, 'role': 'item-reviewer',
                                    'run_id': RUN, 'project_dir': '/p', 'package_hash': PACKAGE, 'item_id': 'W1',
                                    'perspective': perspective}), encoding='utf-8')
        return path

    def attach_argv(self, path, op):
        return ['host', 'attach', '--root', str(self.root), '--file', str(path), '--loaded-release',
                str(self.root / 'inputs/release.json'), '--operation-id', op]

    def conflict(self, perspective):
        """A HOST_CONFLICT refusal as the CLI measures it: no run_id on the row (the run is inside --file)."""
        path = self.attach_file(perspective)
        op = 'attach-item-%s-1' % perspective
        self.rows.append({'argv': self.attach_argv(path, op), 'blocker_ids': ['host:HOST_CONFLICT'], 'operation': 'host.attach',
                          'operation_id': op, 'reason_code': 'HOST_CONFLICT', 'recovery': conflict_recovery(self.root, path, op),
                          'result': 'error', 'ts': self.ts()})

    def retried(self, perspective):
        path = self.root / 'inputs' / ('attach-item-%s.json' % perspective)
        op = 'attach-item-%s-2' % perspective
        self.rows.append({'argv': self.attach_argv(path, op), 'operation': 'host.attach', 'operation_id': op,
                          'journal_operation_ids': [op], 'result': 'ok', 'run_id': RUN, 'ts': self.ts()})

    def report(self):
        with (self.root / 'offload.jsonl').open('w', encoding='utf-8') as handle:
            for row in self.rows:
                handle.write(json.dumps(row) + '\n')
        return acceptance_report(self.root, RUN, approval_limits={'*': 9})

    def attach_stops(self, report):
        return {s['operation_id']: s for s in report['stops'] + report['unattributed'] if s.get('reason_code') == 'HOST_CONFLICT'}

    def test_four_perspectives_are_each_cleared_by_their_own_retry(self):
        for perspective in PERSPECTIVES:
            self.conflict(perspective)
        for perspective in PERSPECTIVES:
            self.retried(perspective)
        report = self.report()
        stops = self.attach_stops(report)
        self.assertEqual(report['unattributed'], [])
        for perspective in PERSPECTIVES:
            with self.subTest(perspective=perspective):
                stop = stops['attach-item-%s-1' % perspective]
                self.assertEqual(stop['class'], 'agent-recovered')
                self.assertEqual(stop['resolved_by'], {'operation_id': 'attach-item-%s-2' % perspective, 'command': 'host attach'})
        self.assertEqual(defects_of(report), [])
        self.assertTrue(passes_once_delivered(report))

    def test_a_perspective_never_retried_stays_a_defect(self):
        for perspective in PERSPECTIVES:
            self.conflict(perspective)
        for perspective in ('code', 'test', 'architecture'):
            self.retried(perspective)
        report = self.report()
        stops = self.attach_stops(report)
        self.assertEqual(stops['attach-item-security-1']['class'], 'defect')
        self.assertNotIn('resolved_by', stops['attach-item-security-1'])
        self.assertEqual([d['operation_id'] for d in defects_of(report)], ['attach-item-security-1'])
        self.assertFalse(passes_once_delivered(report))

    def test_an_attach_stop_is_attributed_from_the_run_id_in_its_file(self):
        self.conflict('code')
        report = self.report()
        self.assertEqual(report['unattributed'], [])
        self.assertEqual([s['operation_id'] for s in report['stops'] if s.get('reason_code') == 'HOST_CONFLICT'], ['attach-item-code-1'])

    def test_an_attach_stop_whose_file_cannot_be_read_stays_unattributed(self):
        self.conflict('code')
        (self.root / 'inputs/attach-item-code.json').unlink()
        report = self.report()
        self.assertEqual([s['operation_id'] for s in report['unattributed']], ['attach-item-code-1'])
        self.assertFalse(passes_once_delivered(report))

    def test_an_attach_stop_naming_another_run_in_its_file_is_not_this_runs(self):
        self.conflict('code')
        path = self.root / 'inputs/attach-item-code.json'
        path.write_text(json.dumps({**json.loads(path.read_text(encoding='utf-8')), 'run_id': 'other-run'}), encoding='utf-8')
        report = self.report()
        self.assertEqual(self.attach_stops(report), {})


class RelativeInputFiles(AttachStops):
    """Round 3, review M3: a relative --file is resolved against the process that ran the command, which the row does not
    record. The report reads it only when the row names its cwd; otherwise the stop stays as it was."""
    for _name in [n for n in dir(AttachStops) if n.startswith('test_')]:
        locals()[_name] = None
    del _name

    def relative_conflict(self, **extra):
        import os
        self.attach_file('code')
        previous = os.getcwd()
        os.chdir(self.root)  # the relative path resolves here for this process: it must still not be read
        self.addCleanup(os.chdir, previous)
        argv = ['host', 'attach', '--root', str(self.root), '--file', 'inputs/attach-item-code.json', '--loaded-release', 'r.json',
                '--operation-id', 'attach-item-code-1']
        self.rows.append({'argv': argv, 'operation_id': 'attach-item-code-1', 'reason_code': 'HOST_CONFLICT',
                          'recovery': conflict_recovery(self.root, 'inputs/attach-item-code.json', 'attach-item-code-1'),
                          'result': 'error', 'ts': self.ts(), **extra})

    def test_a_relative_file_without_a_recorded_cwd_is_not_read(self):
        self.relative_conflict()
        self.assertEqual([s['operation_id'] for s in self.report()['unattributed']], ['attach-item-code-1'])

    def test_a_relative_file_with_a_recorded_cwd_is_read_there(self):
        self.relative_conflict(cwd=str(self.root))
        report = self.report()
        self.assertEqual(report['unattributed'], [])
        self.assertEqual([s['operation_id'] for s in report['stops'] if s.get('reason_code') == 'HOST_CONFLICT'], ['attach-item-code-1'])


if __name__ == '__main__':
    unittest.main()
