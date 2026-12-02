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
    def root(self, delivered, via='record', questions=None):
        from test_stop_taxonomy import seed_state
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = seed_state(Path(temp.name) / 'control', RUN)
        if questions:
            from workflow_lib.store import read_state, transact
            state = read_state(root)
            transact(root, state['version'], 'questions', {'kind': 'fixture', 'payload': {'runs': {
                RUN: {'status': 'active', 'clarifications': questions}}}})
        rows = [{'argv': ['run', 'start', '--root', str(root), '--run-id', RUN], 'operation_id': 'start', 'result': 'ok',
                 'run_id': RUN, 'ts': '2026-12-02T10:00:00.000000Z'}]
        if delivered:
            argv = (['delivery', 'record', '--root', str(root), '--run-id', RUN, '--manifest-file', 'm.json'] if via == 'record'
                    else ['pr', 'complete', '--root', str(root), '--run-id', RUN])
            rows.append({'argv': argv, 'operation_id': 'deliver', 'result': 'ok', 'run_id': RUN, 'ts': '2026-12-02T11:00:00.000000Z'})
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

    # -- round 4: review N3 -------------------------------------------------------------------------------------------
    def test_a_run_delivered_through_pr_complete_passes(self):
        report = acceptance_report(self.root(True, via='pr'), RUN, approval_limits={'*': 9})
        self.assertEqual(report['defects'], [])
        self.assertEqual([(s['decision'], s['evidence']) for s in report['stops']],
                         [('delivery-approval', 'derived-from-delivery-record')])
        self.assertTrue(report['passed'])

    def test_a_delivered_run_with_another_defect_still_fails_naming_it(self):
        questions = {'Q-1': {'status': 'pending', 'question': 'Which retention period applies?'}}
        for via in ('record', 'pr'):
            with self.subTest(via):
                report = acceptance_report(self.root(True, via=via, questions=questions), RUN, approval_limits={'*': 9})
                self.assertEqual([(d['defect_kind'], d['reason_code'], d.get('question_id')) for d in report['defects']],
                                 [('late-prerequisite', 'BUSINESS_CLARIFICATION_REQUIRED', 'Q-1')])
                self.assertFalse(report['passed'])


if __name__ == '__main__':
    unittest.main()
