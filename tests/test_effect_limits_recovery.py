"""AUT-4 / AUT-9 (task 27a round 1): missing effect limits are a per-run human approval, reported up front."""
import contextlib
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/workflow/scripts'))
sys.path.insert(0, str(ROOT / 'tests'))
import run as devflow_run
from control_store_fixtures import legacy_root
from encoding_fixtures import legacy_path_defaults
from workflow_lib.effect_claims import claim_effect
from workflow_lib.recovery import attach
from workflow_lib.run_preflight import effect_limits_pending
from workflow_lib.store import WorkflowError, transact
from test_refusal_recovery import assert_entry_parses

ENFORCED = {'protocol': 'devflow.python-enforcement/v1', 'policy_version': 1}
CTX = {'root': '/control', 'run_id': 'run', 'argv': ['run', 'status', '--root', '/control', '--run-id', 'run']}


class EffectLimitsRecovery(unittest.TestCase):
    def refusal(self, subject):
        request = {'effect_id': 'e1', 'scope': 'item:W1', 'estimated_cost': 0, 'now_ms': 1, 'source_identity': 's'}
        with self.assertRaises(WorkflowError) as caught:
            claim_effect(subject, request)
        return caught.exception

    def test_missing_limits_refusal_names_the_human_configure_effects_approval(self):
        # The decision step passes (no policy engine here), so the limit check is what refuses.
        from unittest import mock
        with mock.patch('workflow_lib.effect_claims.require_action'), mock.patch('workflow_lib.effect_claims.subject_decision', return_value={}):
            exc = self.refusal({'id': 'run', 'enforcement': ENFORCED})
        self.assertEqual((exc.code, exc.details['reason']), ('EFFECT_BLOCKED', 'EFFECT_LIMITS_MISSING'))
        self.assertIn('Explicit finite effect limits required.', exc.message)
        entries = attach(exc.code, exc.details, CTX)['recovery']
        self.assertEqual([(e['kind'], e.get('decision')) for e in entries], [('human-decision', 'effect-limits-approval')])
        self.assertEqual(entries[0]['argv'][:2], ['enforcement', 'configure-effects'])
        self.assertNotIn('effect-transition', json.dumps(entries))
        assert_entry_parses(self, entries[0])

    def test_other_effect_blocks_keep_the_effect_transition_recovery(self):
        entries = attach('EFFECT_BLOCKED', {}, CTX)['recovery']
        self.assertEqual([(e['kind'], e['argv'][:2]) for e in entries], [('command', ['enforcement', 'effect-transition'])])

    def test_pending_effect_limits_are_reported_with_the_human_command(self):
        run = {'id': 'run', 'enforcement': ENFORCED}
        pending = effect_limits_pending(Path('/control'), run)
        self.assertEqual(pending['code'], 'EFFECT_LIMITS_MISSING')
        self.assertEqual([(e['kind'], e['decision']) for e in pending['recovery']], [('human-decision', 'effect-limits-approval')])
        self.assertIn('human approval', pending['detail'])
        for policy in ({'max_attempts': 3, 'max_estimated_cost': float('inf'), 'max_elapsed_ms': 10},
                       {'max_attempts': 0, 'max_estimated_cost': 1, 'max_elapsed_ms': 10}):
            self.assertTrue(effect_limits_pending(Path('/control'), {**run, 'effect_policy': policy}), policy)
        self.assertIsNone(effect_limits_pending(Path('/control'), {**run, 'effect_policy': {
            'max_attempts': 3, 'max_estimated_cost': 1, 'max_elapsed_ms': 10}}))
        self.assertIsNone(effect_limits_pending(Path('/control'), {'id': 'run'}), 'a run that is not enforced needs none')

    def test_run_preflight_reports_pending_limits_beside_an_ok_report(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = legacy_root(Path(temporary))
            transact(root, 0, 'seed', {'kind': 'fixture', 'payload': {'runs': {'run': {
                'id': 'run', 'status': 'active', 'enforcement': ENFORCED, 'plan': {'work_items': []}}}}})
            output = io.StringIO()
            with contextlib.redirect_stdout(output), legacy_path_defaults():
                status = devflow_run.main(['run', 'preflight', '--root', str(root), '--run-id', 'run'])
            result = json.loads(output.getvalue())
            self.assertEqual(status, 0, result)
            self.assertEqual((result['status'], result['problems']), ('ok', []))
            self.assertEqual(result['effect_limits_pending']['recovery'][0]['decision'], 'effect-limits-approval')
            self.assertEqual(result['effect_limits_pending']['recovery'][0]['argv'][:2], ['enforcement', 'configure-effects'])

    def test_run_start_reports_pending_limits_beside_an_ok_preflight(self):
        import test_run_preflight as fixtures
        case = fixtures.PreflightTests('test_run_start_without_declared_commands_is_ok')
        case.setUp()
        self.addCleanup(case.doCleanups)
        self.addCleanup(case.temp.cleanup)
        case.seed([fixtures.declared('W1', 'R1', 'tests/test_a.py'), fixtures.declared('W2', 'R2', 'tests/test_b.py'),
                   fixtures.declared('W3', 'R3', 'tests/test_c.py')])
        started = case.cli('run', 'start', '--root', case.control, '--run-id', 'r1')
        self.assertEqual(started['preflight'], {'status': 'ok', 'problems': []})
        pending = started['effect_limits_pending']
        self.assertEqual(pending['code'], 'EFFECT_LIMITS_MISSING')
        self.assertEqual(pending['recovery'][0]['decision'], 'effect-limits-approval')
        self.assertEqual(pending['recovery'][0]['argv'][:2], ['enforcement', 'configure-effects'])


if __name__ == '__main__':
    unittest.main()
