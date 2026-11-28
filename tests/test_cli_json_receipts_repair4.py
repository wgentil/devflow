"""REPAIR-4A: SQLite CLI mutations return JSON receipts through the actual run.py CLI.

Both fixtures hold a review package, which a SQLite working state carries as a
StoredPackage handle. Before the fix, `review reuse` and `build extend-tests`
returned the raw transact() response and run.py failed to serialize it after
the event had committed.
"""
import json
from pathlib import Path
import subprocess
import sys
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/workflow/scripts'))
sys.path.insert(0, str(ROOT / 'tests'))
from workflow_lib import reviews, sqlite_store, store  # noqa: E402
from workflow_lib.storage_access import operation_lookup  # noqa: E402
import test_review_driver as driver_fixtures  # noqa: E402
import test_review_phase_evidence_liveness as liveness_fixtures  # noqa: E402

ENTRY = ROOT / 'skills/workflow/scripts/run.py'


class CliJsonReceiptTests(unittest.TestCase):
    def cli(self, *args):
        result = subprocess.run([sys.executable, '-B', str(ENTRY), *args],
                                capture_output=True, text=True, timeout=120)
        return result.returncode, result.stdout, result.stderr

    def receipt(self, code, stdout, stderr, operation_id, kind):
        self.assertEqual(code, 0, 'CLI must exit 0 with a JSON receipt; stderr tail: ' + stderr[-1500:])
        self.assertNotIn('StoredPackage', stderr)
        self.assertNotIn('Traceback', stderr)
        value = json.loads(stdout)
        self.assertEqual(set(value), {'operation_id', 'event_kind', 'event_sequence', 'state_version', 'replayed'})
        self.assertEqual(value['operation_id'], operation_id)
        self.assertEqual(value['event_kind'], kind)
        self.assertIs(type(value['event_sequence']), int)
        self.assertEqual(value['state_version'], value['event_sequence'])
        for leaked in ('review_packages', 'review_inputs', '"state"', 'content_base64'):
            self.assertNotIn(leaked, stdout)
        return value

    def committed(self, root, operation_id, kind, value):
        event = operation_lookup(root, operation_id)
        self.assertEqual(event['kind'], kind)
        self.assertEqual(event['sequence'], value['event_sequence'])
        self.assertEqual(store.read_state(root)['version'], value['state_version'])

    def reuse_fixture(self):
        helper = liveness_fixtures.PhaseEvidenceLivenessTests('test_intact_and_legacy_evidence_keep_original_behavior')
        self.addCleanup(helper.doCleanups)
        fixture = helper.fixture(sqlite_store.initialize_store)
        code, saved = helper.admit(fixture)
        self.assertEqual(code, 0, saved)
        root = fixture[0]
        self.assertTrue(store.read_state(root)['data']['runs']['run']['review_packages'])
        path = root.parent / 'reuse-request.json'
        path.write_text(json.dumps({'id': 'owned-reuse', 'review_id': saved['review_id']}))
        return root, ('review', 'reuse', '--root', str(root), '--run-id', 'run', '--input', str(path),
                      '--operation-id', 'owned-reuse')

    def extension_fixture(self):
        helper = driver_fixtures.ReviewDriverTests('test_workflow_format2_executes_owned_red')
        self.addCleanup(helper.doCleanups)
        real = store.transact

        def with_package(root, version, operation_id, event):
            if event.get('kind') == 'fixture':
                run = event['payload']['runs']['run']
                repo = run['repositories']['repo']['location']
                head = subprocess.run(['git', 'rev-parse', 'HEAD'], cwd=repo, capture_output=True,
                                      text=True, check=True).stdout.strip()
                package = reviews.prepare_review(run, 'branch', {'repo': {'location': repo, 'base': head, 'head': head}})
                run['review_packages'] = {package['package_hash']: package}
            return real(root, version, operation_id, event)

        with mock.patch.object(store, 'transact', with_package):
            base, _repo, root, _request = helper.owned_workflow(2)
        self.assertTrue(store.read_state(root)['data']['runs']['run']['review_packages'])
        path = base / 'extend-request.json'
        path.write_text(json.dumps({'input_paths': ['AGENTS.md'], 'target_ids': ['agents-guidance'],
                                    'reason': 'Retain the repository guidance as a supplemental regression input.'}))
        return root, ('build', 'extend-tests', '--root', str(root), '--run-id', 'run', '--item', 'W1',
                      '--input', str(path), '--operation-id', 'owned-extension', '--actor-id', 'fixture-user')

    def test_sqlite_review_reuse_returns_json_receipt(self):
        root, args = self.reuse_fixture()
        value = self.receipt(*self.cli(*args), 'owned-reuse', 'domain.enforcement.record-review-reuse')
        self.assertFalse(value['replayed'])
        self.committed(root, 'owned-reuse', 'domain.enforcement.record-review-reuse', value)
        self.assertEqual(len(store.read_state(root)['data']['runs']['run']['review_reuse_records']), 1)

    def test_sqlite_extend_tests_returns_json_receipt(self):
        root, args = self.extension_fixture()
        value = self.receipt(*self.cli(*args), 'owned-extension', 'domain.enforcement.test-extension')
        self.assertFalse(value['replayed'])
        self.committed(root, 'owned-extension', 'domain.enforcement.test-extension', value)
        extension = store.read_state(root)['data']['runs']['run']['test_extensions']['W1']
        self.assertEqual(extension['target_ids'], ['agents-guidance'])

    def test_replay_returns_identical_receipt_without_package_bodies(self):
        for fixture, operation_id, kind in ((self.reuse_fixture, 'owned-reuse', 'domain.enforcement.record-review-reuse'),
                                            (self.extension_fixture, 'owned-extension', 'domain.enforcement.test-extension')):
            with self.subTest(kind=kind):
                root, args = fixture()
                first = self.receipt(*self.cli(*args), operation_id, kind)
                version = store.read_state(root)['version']
                again = self.receipt(*self.cli(*args), operation_id, kind)
                self.assertEqual((first['replayed'], again['replayed']), (False, True))
                self.assertEqual({k: v for k, v in first.items() if k != 'replayed'},
                                 {k: v for k, v in again.items() if k != 'replayed'})
                self.assertEqual(store.read_state(root)['version'], version, 'Replay must not append an event.')


if __name__ == '__main__':
    unittest.main()
