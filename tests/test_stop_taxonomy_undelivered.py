"""Round 3, ruling AP7 (review M4): the acceptance report passes only for a delivered run. An AUT-10 pass means the run
reached delivery autonomously, so an undelivered run fails with a run-undelivered defect."""
import json
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/workflow/scripts'))
sys.path.insert(0, str(ROOT / 'tests'))
from workflow_lib.stop_taxonomy import acceptance_report

RUN = 'run-ap7'


class Undelivered(unittest.TestCase):
    def root(self, delivered):
        from test_stop_taxonomy import seed_state
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = seed_state(Path(temp.name) / 'control', RUN)
        rows = [{'argv': ['run', 'start', '--root', str(root), '--run-id', RUN], 'operation_id': 'start', 'result': 'ok',
                 'run_id': RUN, 'ts': '2026-12-02T10:00:00.000000Z'}]
        if delivered:
            rows.append({'argv': ['delivery', 'record', '--root', str(root), '--run-id', RUN, '--manifest-file', 'm.json'],
                         'operation_id': 'deliver', 'result': 'ok', 'run_id': RUN, 'ts': '2026-12-02T11:00:00.000000Z'})
        with (root / 'offload.jsonl').open('w', encoding='utf-8') as handle:
            for row in rows:
                handle.write(json.dumps(row) + '\n')
        return root

    def test_an_undelivered_run_with_no_other_defect_fails(self):
        report = acceptance_report(self.root(False), RUN, approval_limits={'*': 9})
        self.assertEqual([(d['defect_kind'], d['reason_code']) for d in report['defects']], [('run-undelivered', 'RUN_UNDELIVERED')])
        self.assertFalse(report['passed'])

    def test_a_delivered_run_passes(self):
        report = acceptance_report(self.root(True), RUN, approval_limits={'*': 9})
        self.assertEqual(report['defects'], [])
        self.assertTrue(report['passed'])


if __name__ == '__main__':
    unittest.main()
