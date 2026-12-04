"""Task 27g ATTEMPT_TOKEN_INVALID (walkthrough6 op 601f2cd0, codex2 result-W1-final).

walkthrough6: a question invalidated a settled item's GREEN. `review prerequisites` printed `build verify --attempt-id
<attempt-id>` for `focused-test:W1`, though the item had no active attempt; the host used the settled token and the
ATTEMPT_TOKEN_INVALID recovery said to read `run status active_attempt`, which was null. The first step is `run reverify`.
codex2: after `run reverify` issued attempt f94d, a batch passed W1's earlier token to `run result`; the recovery now names
the active attempt of the same item."""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/workflow/scripts'))
from workflow_lib.store import WorkflowError  # noqa: E402
import run as devflow_run  # noqa: E402

RUN = 'run-1'
SETTLED, LATER, OTHER = 'tok-settled', 'tok-active', 'tok-w2'


def run_state(active=None):
    attempts = {'W1': [{'token': SETTLED, 'item_id': 'W1', 'status': 'verified', 'state_version': 1}],
                'W2': [{'token': OTHER, 'item_id': 'W2', 'status': 'active', 'state_version': 3}]}
    state = {'id': RUN, 'status': 'active', 'state_version': 3,
             'items': {'W1': {'status': 'complete', 'attempts': attempts['W1']}, 'W2': {'status': 'pending', 'attempts': []}},
             'active_attempt': None}
    if active == 'W1':
        row = {'token': LATER, 'item_id': 'W1', 'status': 'active', 'state_version': 3, 'mode': 'reverify'}
        state['items']['W1']['attempts'] = attempts['W1'] + [row]
        state['items']['W1']['status'] = 'pending'
        state['active_attempt'] = row
    elif active == 'W2':
        state['items']['W2']['attempts'] = attempts['W2']
        state['active_attempt'] = attempts['W2'][0]
    return state


def refusal(run, token):
    from workflow_lib.runs import _active
    try:
        _active(run, token)
    except WorkflowError as exc:
        return exc
    raise AssertionError('not refused')


def recovery(exc, argv):
    from workflow_lib.recovery import attach
    return attach(exc.code, exc.details, {'root': '/control', 'run_id': RUN, 'argv': argv})['recovery']


RESULT = ['run', 'result', '--root', '/control', '--run-id', RUN, '--attempt-id', SETTLED, '--result', 'r.json',
          '--operation-id', 'result-W1-final']


class Prerequisites(unittest.TestCase):
    def blocked(self, run):
        from workflow_lib.prerequisite_recovery import decorate
        return decorate({'status': 'block', 'reason_codes': ['PRE_REVIEW_CHECKS_REQUIRED'], 'missing_checks': ['focused-test:W1']},
                        '/control', RUN, run=run)['recovery']

    def test_a_settled_item_with_no_active_attempt_reverifies_first(self):
        entries = self.blocked(run_state())
        argv = entries[0]['argv']
        self.assertEqual(argv[:2], ['run', 'reverify'])
        self.assertEqual(argv[argv.index('--item') + 1], 'W1')
        devflow_run.build_parser().parse_args(argv)
        self.assertEqual(entries[0]['then'][:2], ['build', 'verify'])
        self.assertNotIn(SETTLED, entries[0]['then'])

    def test_an_active_attempt_of_the_item_is_named(self):
        argv = self.blocked(run_state('W1'))[0]['argv']
        self.assertEqual(argv[:2], ['build', 'verify'])
        self.assertEqual(argv[argv.index('--attempt-id') + 1], LATER)

    def test_a_pending_item_is_not_sent_to_reverify(self):
        state = run_state()
        state['items']['W1']['status'] = 'pending'
        argv = self.blocked(state)[0]['argv']
        self.assertEqual(argv[:2], ['build', 'verify'])

    def test_without_the_run_the_entry_is_unchanged(self):
        from workflow_lib.prerequisite_recovery import decorate
        argv = decorate({'status': 'block', 'reason_codes': ['PRE_REVIEW_CHECKS_REQUIRED'], 'missing_checks': ['focused-test:W1']},
                        '/control', RUN)['recovery'][0]['argv']
        self.assertEqual(argv[argv.index('--attempt-id') + 1], '<attempt-id>')


class TokenRefusal(unittest.TestCase):
    def test_a_settled_token_with_no_active_attempt_recovers_with_reverify(self):
        exc = refusal(run_state(), SETTLED)
        self.assertEqual((exc.code, exc.details.get('item_id'), exc.details.get('reverify_item')),
                         ('ATTEMPT_TOKEN_INVALID', 'W1', 'W1'))
        entries = recovery(exc, RESULT)
        argv = entries[0]['argv']
        self.assertEqual(argv[:2], ['run', 'reverify'])
        self.assertEqual(argv[argv.index('--item') + 1], 'W1')
        devflow_run.build_parser().parse_args(argv)

    def test_the_codex2_shape_names_the_active_attempt_of_the_same_item(self):
        exc = refusal(run_state('W1'), SETTLED)
        self.assertEqual((exc.details.get('active_attempt'), exc.details.get('active_item_id')), (LATER, 'W1'))
        entries = recovery(exc, RESULT)
        self.assertEqual(len(entries), 1, entries)
        argv = entries[0]['argv']
        self.assertEqual(argv[argv.index('--attempt-id') + 1], LATER)
        self.assertEqual(argv[:2], ['run', 'result'])
        devflow_run.build_parser().parse_args(argv)

    def test_an_active_attempt_of_another_item_is_not_substituted(self):
        exc = refusal(run_state('W2'), SETTLED)
        entries = recovery(exc, RESULT)
        self.assertNotIn(OTHER, [word for entry in entries for word in entry['argv']])
        self.assertEqual(entries[0]['argv'][:2], ['run', 'status'])

    def test_an_unknown_token_keeps_the_catalog_recovery(self):
        exc = refusal(run_state('W1'), 'tok-unknown')
        self.assertEqual(recovery(exc, RESULT)[0]['argv'][:2], ['run', 'status'])


if __name__ == '__main__':
    unittest.main()
