"""Task 27h round 1, Minor 7: on an unenforced run nothing at `run accept` checks open mandatory findings (an enforced
run refuses them through gate_status). The growth allowance for findings indexed after the acceptance package therefore
never admits an open mandatory finding the package did not hold."""
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/workflow/scripts'))
sys.path.insert(0, str(ROOT / 'tests'))
import test_task27h_acceptance_package as base  # noqa: E402
from workflow_lib.store import WorkflowError  # noqa: E402


class UnenforcedMandatory(base.OwnFindingIsAnOutput):
    def test_an_open_mandatory_finding_outside_the_package_refuses(self):
        package = self.stored()
        self.run['unresolved_findings'] = [{'id': 'X-F2', 'mandatory': True, 'status': 'open'}]
        with self.assertRaises(WorkflowError) as caught:
            self.accept(self.with_new_finding(package))
        self.assertEqual(caught.exception.code, 'ACCEPTANCE_PACKAGE_STALE')
        self.assertEqual(caught.exception.details.get('open_mandatory_findings'), ['X-F2'])

    def test_a_resolved_one_does_not(self):
        package = self.stored()
        self.run['unresolved_findings'] = [{'id': 'X-F2', 'mandatory': True, 'status': 'resolved'}]
        self.assertEqual(self.accept(self.with_new_finding(package))['requirements'][0]['verdict'], 'MET')


if __name__ == '__main__':
    unittest.main()
