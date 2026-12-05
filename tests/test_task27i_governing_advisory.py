"""Task 27i-2 item 3 (CX4-O1, ruling IB4): governing inputs stay optional. A run started with none (a null governing digest,
project-only) gets a run-start advisory and a note in the acceptance report; nothing refuses and no stop is added."""
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/workflow/scripts'))
sys.path.insert(1, str(ROOT / 'tests'))
import test_run_preflight as fixtures  # noqa: E402
from workflow_lib.store import transact  # noqa: E402


class RunStart(unittest.TestCase):
    def test_a_run_without_governing_inputs_gets_an_advisory(self):
        case = fixtures.PreflightTests('test_run_start_without_declared_commands_is_ok')
        case.setUp()
        self.addCleanup(case.doCleanups)
        self.addCleanup(case.temp.cleanup)
        case.seed([fixtures.declared('W1', 'R1', 'tests/test_a.py')], requirements=1)
        started = case.cli('run', 'start', '--root', case.control, '--run-id', 'r1')
        advisory = started.get('governing_inputs_advisory')
        self.assertIsInstance(advisory, dict, started)
        self.assertEqual(advisory['code'], 'GOVERNING_INPUTS_ABSENT')
        self.assertEqual(advisory['severity'], 'info')
        self.assertIn('project-only', advisory['detail'])
        self.assertEqual(started['preflight'], {'status': 'ok', 'problems': []})

    def test_a_governed_run_has_no_advisory(self):
        from workflow_lib.run_preflight import governing_inputs_advisory
        self.assertIsNone(governing_inputs_advisory({'id': 'r1', 'governing_digest': 'a' * 64}))
        self.assertEqual(governing_inputs_advisory({'id': 'r1', 'governing_digest': None})['code'],
                         'GOVERNING_INPUTS_ABSENT')


class Report(unittest.TestCase):
    def report(self, digest):
        from workflow_lib.stop_taxonomy import acceptance_report
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name) / 'control'
        transact(root, 0, 'seed', {'kind': 'fixture', 'payload': {'runs': {'run': {'id': 'run', 'governing_digest': digest}}}})
        return acceptance_report(root, 'run', approval_limits={})

    def test_the_report_notes_a_project_only_run(self):
        report = self.report(None)
        self.assertTrue(any('no governing inputs (project-only)' in note for note in report['notes']), report['notes'])
        self.assertEqual(report['stops'], [])

    def test_a_governed_run_has_no_such_note(self):
        report = self.report('a' * 64)
        self.assertFalse(any('governing' in note for note in report['notes']), report['notes'])


if __name__ == '__main__':
    unittest.main()
