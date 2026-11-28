"""8b correction regressions: real transaction boundaries, owned SQLite/JSON roots."""
import contextlib
import copy
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'skills/workflow/scripts'))
from workflow_lib import review_sessions, session_evidence, sqlite_store, store
from workflow_lib.document_units import digest
from workflow_lib.enforcement_live import source_observation
from workflow_lib.protected_changes import snapshot_protected
from control_store_fixtures import legacy_root


class AppendCorrectionTests(unittest.TestCase):
    def captured(self, call):
        try:
            return None, call()
        except Exception as exc:
            return exc, None

    def structured(self, call, code):
        error, result = self.captured(call)
        self.assertIsInstance(error, store.WorkflowError,
                              f'Expected structured {code}; got {error!r}, result={result!r}')
        self.assertEqual(error.code, code)

    def session(self):
        base = Path(self.enterContext(tempfile.TemporaryDirectory()))
        repo = base / 'repo'
        repo.mkdir()
        for argv in (['init', '-q'], ['config', 'user.email', 'fixture@example.invalid'],
                     ['config', 'user.name', 'Owned fixture']):
            subprocess.run(['git', *argv], cwd=repo, check=True, capture_output=True)
        (repo / 'README').write_text('owned review scope\n')
        subprocess.run(['git', 'add', '.'], cwd=repo, check=True, capture_output=True)
        subprocess.run(['git', 'commit', '-qm', 'owned baseline'], cwd=repo, check=True, capture_output=True)
        path = base / 'session.db'
        state = review_sessions.initialize_session(path, {
            'id': 'owned-session', 'repositories': [str(repo)], 'source_identity': 'declared'})
        subject = state['subject']
        inventory = {'paths': [], 'governing_digest': subject['governing_digest']}
        review_sessions.transact_session(path, 0, 'inventory', {'action': 'protect-inventory', 'record': {
            'repo_id': 'repo-1', 'inventory': inventory, 'baseline': snapshot_protected(repo, inventory),
            'authorization': {'approved': True, 'actor_id': 'fixture-user', 'reason': 'owned protection scope',
                'inventory_hash': digest(inventory), 'governing_digest': subject['governing_digest']}}})
        state = review_sessions.read_session(path)
        review_sessions.transact_session(path, state['version'], 'source', {
            'action': 'observe-source', 'record': source_observation(state['subject'])})
        package = session_evidence.prepare(path, 'package')
        # Seed an owned retained native receipt whose artifact is unavailable.
        # This changes no production function or real run/seal; the guard and
        # inspector must resolve this journal-held identity without a mock.
        # The sqlite3 context manager commits but never closes; Windows cannot delete an open session.db.
        with contextlib.closing(sqlite3.connect(path)) as conn, conn:
            value = json.loads(conn.execute('SELECT body FROM manifest WHERE id=1').fetchone()[0])
            value['subject']['model_receipts'] = {'owned-native': {
                'invocation_id': 'owned-native', 'invocation_ref': 'fixture://native',
                'agent_messages_ref': 'native/absent.json', 'agent_messages_hash': '0' * 64,
                'report_selection': {'mode': 'single-final-answer'}}}
            conn.execute('UPDATE manifest SET body=? WHERE id=1', (json.dumps(value),))
        report = {'actor_id': 'fixture-reviewer', 'invocation_ref': 'fixture://native',
                  'model_invocation_id': 'owned-native', 'package_hash': package['package_hash'],
                  'verdict': 'pass', 'findings': []}
        return path, {'action': 'session-review', 'record': {'review': report}}

    def test_fixture_closes_its_seeding_connection(self):
        opened, real = [], sqlite3.connect

        def spy(*args, **kwargs):
            opened.append(real(*args, **kwargs))
            return opened[-1]
        with patch.object(sqlite3, 'connect', spy):
            self.session()
        self.assertTrue(opened)
        for conn in opened:
            with self.assertRaises(sqlite3.ProgrammingError):
                conn.execute('SELECT 1')

    def test_stale_session_version_precedes_unavailable_phase_evidence(self):
        path, event = self.session()
        before = review_sessions.read_session(path)
        self.structured(lambda: review_sessions.transact_session(
            path, before['version'] - 1, 'stale-review', event), 'STATE_VERSION_CONFLICT')
        self.assertEqual(review_sessions.read_session(path), before)
        self.assertIsNone(review_sessions.lookup_operation(path, 'stale-review'))

    def test_malformed_transaction_requests_keep_structured_errors(self):
        for initialize in (legacy_root, sqlite_store.initialize_store):
            base = Path(self.enterContext(tempfile.TemporaryDirectory()))
            root = base / 'control'
            initialize(root)
            state = store.read_state(root)
            events = [None, [], {}, {'payload': {}}, {'kind': 'domain.pr.rework'},
                      {'kind': None, 'payload': {}}, {'kind': 'domain.pr.rework', 'payload': []},
                      {'kind': 'domain.pr.rework', 'payload': None},
                      *({'kind': 'domain.pr.rework', 'payload': {'request': v}} for v in ([], None, 'invalid'))]
            for index, event in enumerate(events):
                with self.subTest(storage=initialize.__name__, case=index):
                    self.structured(lambda: store._guard_enforcement_transaction(
                        copy.deepcopy(state), event, root), 'INVALID_EVENT')
                    self.assertEqual(store.read_state(root), state)

    def test_direct_standalone_append_refuses_unavailable_phase_evidence(self):
        path, event = self.session()
        before = review_sessions.read_session(path)
        self.structured(lambda: review_sessions.transact_session(
            path, before['version'], 'fresh-review', event), 'NATIVE_MESSAGE_EVIDENCE_INVALID')
        self.assertEqual(review_sessions.read_session(path), before)
        self.assertIsNone(review_sessions.lookup_operation(path, 'fresh-review'))


if __name__ == '__main__':
    unittest.main()
