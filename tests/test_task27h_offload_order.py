"""Task 27h item 5 (M4-F3): a delivered run is never reported undelivered because stdout broke.

multi-item4's `delivery record` committed delivery.recorded (store seq 398), then wrote its JSON to a closed stdout; the
BrokenPipeError propagated before the offload row was appended, so the report found no delivery row and failed the run
RUN_UNDELIVERED. The report now falls back to the journal's delivery record (evidence `derived-from-journal`, with a
note). Ruling HC5: the row is still written only after a successful stdout write. A run with neither is still
RUN_UNDELIVERED."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/workflow/scripts'))
sys.path.insert(0, str(ROOT / 'tests'))
from workflow_lib.stop_taxonomy import acceptance_report  # noqa: E402
from workflow_lib.store import read_state, transact  # noqa: E402

ENTRY = ROOT / 'skills/workflow/scripts/run.py'
RUN = 'run-m4f3'


class FailedOutputIsNotARow(unittest.TestCase):
    """Ruling HC5 (round 3): failed output is not counted as emitted, so a closed stdout leaves no offload row; the
    report's journal fallback (below) is what keeps a delivered run delivered."""

    def test_a_closed_stdout_leaves_no_offload_row(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name) / 'control'
        transact(root, 0, 'fixture', {'kind': 'fixture', 'payload': {'runs': {}}})
        read, write = os.pipe()
        os.close(read)  # nobody will read: the write fails with a broken pipe
        try:
            done = subprocess.run([sys.executable, '-B', str(ENTRY), 'state', 'verify', '--root', str(root)],
                                  stdout=write, stderr=subprocess.PIPE, timeout=120)
        finally:
            os.close(write)
        self.assertNotEqual(done.returncode, 0)
        path = root / 'offload.jsonl'
        rows = [json.loads(line) for line in path.read_text(encoding='utf-8').splitlines() if line] if path.exists() else []
        self.assertFalse(any(row.get('argv', [])[:2] == ['state', 'verify'] for row in rows), rows)


class JournalFallback(unittest.TestCase):
    def root(self, delivered):
        from test_stop_taxonomy import seed_state
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = seed_state(Path(temp.name) / 'control', RUN)
        if delivered:
            state = read_state(root)
            run = state['data']['runs'][RUN]
            run['delivery'] = {'manifest_hash': 'm' * 64, 'actor_id': 'person', 'outcome': 'local-merge'}
            transact(root, state['version'], 'deliver-W', {'kind': 'fixture', 'payload': {'runs': {RUN: run}}})
        rows = [{'argv': ['run', 'start', '--root', str(root), '--run-id', RUN], 'operation_id': 'start', 'result': 'ok',
                 'run_id': RUN, 'ts': '2026-12-02T10:00:00.000000Z'}]
        (root / 'offload.jsonl').write_text(''.join(json.dumps(row) + '\n' for row in rows), encoding='utf-8')
        return root

    def test_the_journal_delivery_counts_when_the_row_is_missing(self):
        report = acceptance_report(self.root(True), RUN, approval_limits={'*': 9})
        self.assertNotIn('RUN_UNDELIVERED', [d.get('reason_code') for d in report['defects']])
        derived = [s for s in report['stops'] if s.get('decision') == 'delivery-approval']
        self.assertEqual([s['evidence'] for s in derived], ['derived-from-journal'])
        self.assertIn('offload', derived[0]['note'])
        self.assertTrue(report['passed'], report)

    def test_no_journal_delivery_and_no_row_is_still_undelivered(self):
        report = acceptance_report(self.root(False), RUN, approval_limits={'*': 9})
        self.assertIn('RUN_UNDELIVERED', [d.get('reason_code') for d in report['defects']])


if __name__ == '__main__':
    unittest.main()
