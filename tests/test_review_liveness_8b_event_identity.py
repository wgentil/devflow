"""Event identity at the real final append boundary, both owned store layouts."""
import copy
import unittest
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'skills/workflow/scripts'))
from workflow_lib import gates, sqlite_store, storage_access, store
import test_review_phase_evidence_liveness as live


class EventIdentityTests(unittest.TestCase):
    def fixture(self, initialize):
        helper = live.PhaseEvidenceLivenessTests()
        self.addCleanup(helper.doCleanups)
        phase = helper.fixture(initialize)
        root, package, report, receipt = phase
        run = {'id': 'run', 'status': 'active', 'actors': {'implementer': 'author'},
               'plan': {'work_items': []}, 'review_ids': ['acceptance'],
               'model_receipts': {receipt['invocation_id']: receipt},
               'reviews': {'acceptance': [{**report, 'role': 'acceptance',
                   'review_id': 'acceptance', 'fresh': True,
                   'model_invocation_id': receipt['invocation_id']}]}}
        state = store.read_state(root)
        store.transact(root, state['version'], 'owned-subjects', {'kind': 'fixture',
            'payload': {'runs': {'run': run, 'other': {'id': 'other', 'reviews': {}}}}})
        acceptance = {'run_id': 'run', 'package_hash': package['package_hash'],
                      'requirements': [], 'complete': True}
        acceptance['acceptance_hash'] = gates.acceptance_identity(acceptance)
        event = {'kind': 'acceptance.recorded', 'payload': {
            'run_id': 'run', 'acceptance': acceptance}}
        return helper, phase, event

    def structured(self, call, code):
        try:
            result, error = call(), None
        except Exception as exc:
            result, error = None, exc
        self.assertIsInstance(error, store.WorkflowError,
                              f'Expected structured {code}, got {error!r}, result={result!r}')
        self.assertEqual(error.code, code)

    def test_core_request_metadata_does_not_select_another_evidence_subject(self):
        for initialize in (live.legacy_root, sqlite_store.initialize_store):
            helper, phase, event = self.fixture(initialize)
            root = phase[0]
            helper.damage(phase, 'missing')
            for index, nested in enumerate(([], {'run_id': 'run'})):
                with self.subTest(storage=initialize.__name__, nested=nested):
                    current = copy.deepcopy(event)
                    current['payload']['request'] = nested
                    before = store.read_state(root)
                    self.structured(lambda: store.transact(root, before['version'],
                        'owned-core-metadata-' + str(index), current),
                        'NATIVE_MESSAGE_EVIDENCE_INVALID')
                    self.assertEqual(store.read_state(root), before)

    def test_conflicting_core_identity_refuses_before_a_different_run_can_bypass(self):
        for initialize in (live.legacy_root, sqlite_store.initialize_store):
            helper, phase, event = self.fixture(initialize)
            root = phase[0]
            helper.damage(phase, 'missing')
            event['payload']['request'] = {'run_id': 'other'}
            before = store.read_state(root)
            self.structured(lambda: store.transact(root, before['version'],
                'owned-ambiguous-core', event), 'INVALID_EVENT')
            self.assertEqual(store.read_state(root), before)
            self.assertIsNone(storage_access.operation_lookup(root, 'owned-ambiguous-core'))


if __name__ == '__main__':
    unittest.main()
