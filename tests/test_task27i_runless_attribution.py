"""Task 27i-2 item 5(a) (CX4-F2, ruling IB6). codex4's `harden gate ... --actor-id` was refused INVALID_ARGUMENTS after the
run started, before the input naming the run was read, so its row carries no run id. Its recovery named the exact fix
(the same argv without --actor-id) and the host reran it under the same operation id, which succeeded for the run. Under
AL1 that is agent-recovered: the stop is the run's and is listed once, not as an opaque defect and also as unattributed.
An unresolved run-less refusal, or one resolved only by another run's row or another operation, still fails."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/workflow/scripts'))
sys.path.insert(1, str(ROOT / 'tests'))
from test_stop_taxonomy import defects_of, seed_state  # noqa: E402
from workflow_lib.stop_taxonomy import acceptance_report  # noqa: E402

# test_stop_taxonomy puts tests/ at sys.path[0]; keep the scripts directory first (test_task27i_round1.TestPathOrder).
sys.path.remove(str(ROOT / 'skills/workflow/scripts'))
sys.path.insert(0, str(ROOT / 'skills/workflow/scripts'))

RUN = 'text-helpers'
OP = 'text-helpers-unit-suite-final'


class RunlessAfterStart(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.temp = Path(temp.name)

    def refusal(self, control):
        """The real refusal: its recovery is what the CLI prints."""
        document = self.temp / 'gate.json'
        document.write_text('{}', encoding='utf-8')
        argv = ['harden', 'gate', '--root', str(control), '--input', str(document), '--actor-id', 'codex-implementer',
                '--operation-id', OP]
        result = subprocess.run([sys.executable, '-B', str(ROOT / 'skills/workflow/scripts/run.py'), *argv],
                                capture_output=True, text=True, encoding='utf-8')
        error = json.loads(result.stdout)
        self.assertEqual(error['error'], 'INVALID_ARGUMENTS', error)
        return argv, error

    def rows(self, control, rerun_run=RUN, rerun_op=OP, rerun=True):
        argv, error = self.refusal(control)
        fixed = error['recovery'][0]['argv']
        rows = [{'argv': ['run', 'start', '--root', str(control), '--run-id', RUN], 'operation_id': 'start', 'result': 'ok',
                 'run_id': RUN, 'ts': '2026-12-05T10:00:00.000000Z'},
                {'argv': argv, 'operation_id': OP, 'reason_code': 'INVALID_ARGUMENTS', 'recovery': error['recovery'],
                 'blocker_ids': error['blocker_ids'], 'result': 'error', 'ts': '2026-12-05T10:05:00.000000Z'}]
        if rerun:
            rows.append({'argv': fixed, 'operation_id': rerun_op, 'result': 'ok', 'run_id': rerun_run,
                         'ts': '2026-12-05T10:05:06.000000Z'})
        return rows

    def report(self, runs, **row_options):
        control = seed_state(self.temp / 'control', *runs)
        with (control / 'offload.jsonl').open('w', encoding='utf-8') as handle:
            for row in self.rows(control, **row_options):
                handle.write(json.dumps(row) + '\n')
        return acceptance_report(control, RUN, approval_limits={'*': 9})

    def test_the_named_fix_rerun_is_agent_recovered_and_listed_once(self):
        report = self.report([RUN])
        listed = [s for s in report['stops'] if s.get('reason_code') == 'INVALID_ARGUMENTS']
        self.assertEqual([(s['class'], s['resolved_by']['command']) for s in listed], [('agent-recovered', 'harden gate')])
        self.assertEqual(report['unattributed'], [])
        self.assertEqual([d for d in defects_of(report) if d.get('reason_code') == 'INVALID_ARGUMENTS'], [])

    def test_the_same_in_a_root_with_two_runs(self):
        report = self.report([RUN, 'other-run'])
        self.assertEqual(report['unattributed'], [])
        self.assertEqual([s['class'] for s in report['stops'] if s.get('reason_code') == 'INVALID_ARGUMENTS'],
                         ['agent-recovered'])

    def test_an_unresolved_runless_refusal_stays_a_defect(self):
        report = self.report([RUN], rerun=False)
        self.assertIn('INVALID_ARGUMENTS', [d.get('reason_code') for d in defects_of(report)])

    def test_a_rerun_for_another_run_does_not_attribute_it(self):
        report = self.report([RUN, 'other-run'], rerun_run='other-run')
        self.assertEqual([s['reason_code'] for s in report['unattributed']], ['INVALID_ARGUMENTS'])
        self.assertIn('INVALID_ARGUMENTS', [d.get('reason_code') for d in defects_of(report)])

    def test_a_rerun_under_another_operation_does_not_attribute_it(self):
        report = self.report([RUN, 'other-run'], rerun_op='some-other-op')
        self.assertEqual([s['reason_code'] for s in report['unattributed']], ['INVALID_ARGUMENTS'])
        self.assertIn('INVALID_ARGUMENTS', [d.get('reason_code') for d in defects_of(report)])


if __name__ == '__main__':
    unittest.main()
