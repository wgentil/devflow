"""Task 27j item 3 (CX5-F1): `run accept` refusals are named, each with a recovery.

codex5: `run accept` returned REQUEST_REJECTED twice through run.py's catch-all `except ValueError`, with no recovery.
Attempt 1 came after branch round 2 while the W1/W2 item reviews were stale; attempt 2 while a review finding was still
open. Every ValueError `accept_requirements` raised is now a named refusal (still a ValueError for any caller that catches
one): ACCEPTANCE_NOT_READY names the stage, the stale review scopes and the open findings, and its recovery renews those
reviews or closes the finding; ACCEPTANCE_REVIEW_REQUIRED and ACCEPTANCE_INPUT_INVALID name their own cure."""
import sys
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/workflow/scripts'))
sys.path.insert(1, str(ROOT / 'tests'))  # the scripts directory stays at sys.path[0]
from test_refusal_recovery import assert_entry_parses  # noqa: E402
from workflow_lib.recovery import attach  # noqa: E402
from workflow_lib.store import WorkflowError  # noqa: E402

ARGV = ['run', 'accept', '--root', '/control', '--run-id', 'run', '--report-json', '<r>', '--repositories-json', '<p>',
        '--operation-id', 'accept-1']
CTX = {'root': '/control', 'run_id': 'run', 'argv': ARGV}
RUN = {'id': 'run', 'enforcement': {'protocol': 'devflow.python-enforcement/v1', 'policy_version': 1},
       'plan': {'work_items': [{'id': 'W1'}, {'id': 'W2'}]},
       'unresolved_findings': [{'id': 'W2-test-raw-evidence', 'item_id': 'W2', 'mandatory': True, 'status': 'open',
                                'provenance': {'role': 'item', 'perspective': 'test'}}]}


def accept(gates, coverage=None):
    from workflow_lib.gates import accept_requirements
    with ExitStack() as stack:
        stack.enter_context(patch('workflow_lib.review_evidence.verify_current_evidence'))
        stack.enter_context(patch('workflow_lib.action_policy.require_action'))
        stack.enter_context(patch('workflow_lib.enforcement_live.assert_source_current'))
        stack.enter_context(patch('workflow_lib.enforcement_live.assert_protection_current', return_value={}))
        stack.enter_context(patch('workflow_lib.gates.gate_status', return_value=gates))
        if coverage is not None:
            stack.enter_context(patch('workflow_lib.adversarial_reviews.review_coverage', side_effect=coverage))
        stack.enter_context(patch('workflow_lib.review_policy.review_version', return_value=1))
        return accept_requirements(dict(RUN), {'package_hash': 'pkg'}, {}, control_root=Path('/control'))


class AcceptRefusals(unittest.TestCase):
    def recovery(self, error):
        recovery = attach(error.code, error.details, CTX)['recovery']
        self.assertTrue(recovery, error.details)
        for entry in recovery:
            assert_entry_parses(self, entry)
        return recovery

    def test_stale_item_reviews_after_branch_round_two_name_the_reviews_to_renew(self):
        coverage = lambda run, role, item_id=None, **kw: {'complete': role != 'item', 'reason_codes': (
            ['EFFECTIVE_REVIEW_NOT_PASSING'] if role == 'item' else [])}
        with self.assertRaises(WorkflowError) as caught:
            accept({'stage': 'item-review', 'blocking_findings': [], 'unverified_items': []}, coverage)
        error = caught.exception
        self.assertIsInstance(error, ValueError)
        self.assertEqual((error.code, error.details['stage'], error.details['stale_reviews']),
                         ('ACCEPTANCE_NOT_READY', 'item-review', [{'role': 'item', 'item_id': 'W1',
                                                                   'reason_codes': ['EFFECTIVE_REVIEW_NOT_PASSING']},
                                                                  {'role': 'item', 'item_id': 'W2',
                                                                   'reason_codes': ['EFFECTIVE_REVIEW_NOT_PASSING']}]))
        argvs = [e['argv'] for e in self.recovery(error)]
        self.assertIn(['review', 'package', '--root', '/control', '--run-id', 'run', '--role', 'item', '--item', 'W1'],
                      [a[:10] for a in argvs])
        self.assertIn('W2', str(argvs))

    def test_an_open_review_finding_names_the_finding_to_close(self):
        with self.assertRaises(WorkflowError) as caught:
            accept({'stage': 'acceptance', 'blocking_findings': ['W2-test-raw-evidence'], 'unverified_items': []})
        error = caught.exception
        self.assertEqual((error.code, error.details['blocking_findings']), ('ACCEPTANCE_NOT_READY', ['W2-test-raw-evidence']))
        recovery = self.recovery(error)
        self.assertIn('W2-test-raw-evidence', str(recovery))
        self.assertEqual(recovery[0]['argv'][:2], ['run', 'inspect'])

    def test_no_fresh_acceptance_review_is_named(self):
        with self.assertRaises(WorkflowError) as caught:
            accept({'stage': 'acceptance', 'blocking_findings': [], 'unverified_items': []})
        self.assertEqual(caught.exception.code, 'ACCEPTANCE_REVIEW_REQUIRED')
        recovery = self.recovery(caught.exception)
        self.assertEqual(recovery[0]['argv'][:2], ['review', 'package'])
        self.assertIn('acceptance', recovery[0]['argv'])

    def test_run_py_catches_the_refusal_as_a_named_workflow_error_before_its_value_error_catch_all(self):
        import inspect
        import run as devflow_run
        source = inspect.getsource(devflow_run.main)
        self.assertLess(source.index('except WorkflowError'), source.index('except ValueError'))


if __name__ == '__main__':
    unittest.main()
