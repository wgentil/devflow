"""Task 27i round 0b (concern 5, ruling on IA1): a test extension binds the narrower question projection RED/GREEN
contracts use, so a validated material:false answer does not make it EXTENSION_STALE. A material answer and a pending
question still do, and an extension row bound with the full question binding before 27i still reads as current."""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/workflow/scripts'))
sys.path.insert(1, str(ROOT / 'tests'))  # M5: the scripts directory stays at sys.path[0]
from workflow_lib.store import WorkflowError, read_state, transact  # noqa: E402
import test_reviewer_requested_lineage as lineage  # noqa: E402
import test_task27i_nonmaterial_restore as restore  # noqa: E402


class ExtensionProjection(unittest.TestCase):
    def setUp(self):
        self.case = restore.AnswerRestores('test_a_pending_question_stales_everything')
        self.case.setUp()
        self.addCleanup(self.case.h.doCleanups)
        h = self.case.h
        h.raise_finding()
        h.retry()
        h.add_digit_test()
        h.extend()

    def current(self):
        from workflow_lib.test_extensions import current_extension
        run = self.case.h.run_state()
        return current_extension(run, run['plan']['work_items'][0])

    def test_a_non_material_answer_keeps_the_extension_current(self):
        self.case.ask()
        self.case.answer(False)
        self.assertEqual(self.current()['requested_by_finding'], lineage.FINDING)

    def test_a_material_answer_or_a_pending_question_stales_it(self):
        self.case.ask()
        with self.assertRaises(WorkflowError) as caught:
            self.current()
        self.assertEqual(caught.exception.details.get('reason'), 'EXTENSION_STALE')
        self.case.answer(True)
        with self.assertRaises(WorkflowError) as caught:
            self.current()
        self.assertEqual(caught.exception.details.get('reason'), 'EXTENSION_STALE')

    def test_a_row_bound_with_the_full_binding_before_27i_is_still_current(self):
        from workflow_lib.clarifications import clarification_binding
        from workflow_lib.document_units import digest
        self.case.ask()
        self.case.answer(False)
        h = self.case.h
        state = read_state(h.root)
        run = state['data']['runs']['run-1']
        row = run['test_extensions']['W1']
        row['clarification_binding'] = clarification_binding(run, {'item_id': 'W1'})
        row['extension_hash'] = digest({k: v for k, v in row.items() if k != 'extension_hash'})
        transact(h.root, state['version'], 'legacy-row', {'kind': 'fixture', 'payload': {'runs': {'run-1': run}}})
        self.assertEqual(self.current()['requested_by_finding'], lineage.FINDING)


if __name__ == '__main__':
    unittest.main()
