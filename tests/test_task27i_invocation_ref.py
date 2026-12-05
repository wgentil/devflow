"""Task 27i-2 item 5(b) (CX4, ruling IB6). codex4 recorded a review with `--invocation-ref text-helpers-W1-code-2`, the
invocation id, where the receipt's reference is `codex://...`. DevFlow refused NATIVE_MESSAGE_EVIDENCE_INVALID with the
corrupt-evidence recovery (two reads). The code is kept (protected tests pin it) and the check is unchanged, but the
refusal now names the mismatch (`input:--invocation-ref`, the receipt's reference) and its recovery is the exact rerun
of the same `review record` with that reference, which AL1 scores agent-recovered. A missing or ambiguous receipt keeps
the corrupt-evidence recovery."""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/workflow/scripts'))
sys.path.insert(1, str(ROOT / 'tests'))
import run as devflow_run  # noqa: E402
from test_refusal_recovery import assert_entry_parses  # noqa: E402
from workflow_lib.recovery import attach  # noqa: E402
from workflow_lib.store import WorkflowError  # noqa: E402

REF = 'codex://thread/019a-turn/2'
ARGV = ['review', 'record', '--root', '/control', '--run-id', 'text-helpers', '--package-hash', 'p' * 64,
        '--actor-id', 'codex-reviewer-code', '--invocation-ref', 'text-helpers-W1-code-2', '--model-invocation-id',
        'text-helpers-W1-code-2', '--report-from-receipt', '--tool-available', '--operation-id',
        'text-helpers-W1-code-record-2']
SUBJECT = {'model_receipts': {'text-helpers-W1-code-2': {'invocation_id': 'text-helpers-W1-code-2', 'invocation_ref': REF}}}


def refused(subject, review):
    from workflow_lib.review_evidence import resolve_review_receipt
    try:
        resolve_review_receipt(subject, review)
    except WorkflowError as exc:
        return exc
    raise AssertionError('not refused')


class Mismatch(unittest.TestCase):
    def error(self):
        return refused(SUBJECT, {'model_invocation_id': 'text-helpers-W1-code-2', 'invocation_ref': 'text-helpers-W1-code-2'})

    def test_the_mismatch_is_named(self):
        error = self.error()
        self.assertEqual(error.code, 'NATIVE_MESSAGE_EVIDENCE_INVALID')
        self.assertEqual(error.details['reason'], 'invocation-ref-mismatch')
        self.assertEqual(error.details['expected_invocation_ref'], REF)
        self.assertEqual(error.details['blocker_ids'], ['input:--invocation-ref'])

    def test_the_recovery_is_the_exact_rerun(self):
        error = self.error()
        attached = attach(error.code, error.details, {'root': '/control', 'run_id': 'text-helpers', 'argv': ARGV})
        self.assertEqual(attached['blocker_ids'], ['input:--invocation-ref'])
        first = attached['recovery'][0]
        expected = list(ARGV)
        expected[expected.index('--invocation-ref') + 1] = REF
        self.assertEqual(first['argv'], expected)
        assert_entry_parses(self, first)
        devflow_run.build_parser().parse_args(first['argv'])
        from workflow_lib.stop_taxonomy import classify_stop
        stop = {'source': 'cli', 'run_id': 'text-helpers', 'argv': ARGV, 'reason_code': error.code, 'perspective': 'code',
                'recovery': attached['recovery'], 'blocker_ids': attached['blocker_ids'], 'result': 'error',
                'operation_id': 'text-helpers-W1-code-record-2'}
        later = [{'source': 'cli', 'run_id': 'text-helpers', 'argv': expected, 'result': 'ok', 'perspective': 'code',
                  'operation_id': 'text-helpers-W1-code-record-2'}]
        self.assertEqual(classify_stop(stop, later)['class'], 'agent-recovered')

    def test_a_missing_receipt_keeps_the_corrupt_recovery(self):
        error = refused(SUBJECT, {'model_invocation_id': 'no-such-invocation', 'invocation_ref': REF})
        self.assertEqual(error.code, 'NATIVE_MESSAGE_EVIDENCE_INVALID')
        self.assertNotEqual(error.details and error.details.get('reason'), 'invocation-ref-mismatch')
        attached = attach(error.code, error.details, {'root': '/control', 'run_id': 'text-helpers', 'argv': ARGV})
        self.assertEqual(attached['recovery'][0]['argv'][:2], ['state', 'verify'])

    def test_an_ambiguous_reference_keeps_the_corrupt_recovery(self):
        subject = {'model_receipts': {'a': {'invocation_ref': REF}, 'b': {'invocation_ref': REF}}}
        error = refused(subject, {'invocation_ref': REF})
        attached = attach(error.code, error.details, {'root': '/control', 'run_id': 'text-helpers', 'argv': ARGV})
        self.assertEqual(attached['recovery'][0]['argv'][:2], ['state', 'verify'])

    def test_outside_review_record_the_mismatch_keeps_the_corrupt_recovery(self):
        error = self.error()
        argv = ['run', 'accept', '--root', '/control', '--run-id', 'text-helpers']
        attached = attach(error.code, error.details, {'root': '/control', 'run_id': 'text-helpers', 'argv': argv})
        self.assertEqual(attached['recovery'][0]['argv'][:2], ['state', 'verify'])


if __name__ == '__main__':
    unittest.main()
