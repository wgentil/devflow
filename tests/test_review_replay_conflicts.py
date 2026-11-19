"""Review-specific replay integrity through the command and public CLI paths."""
import argparse
import contextlib
import copy
import importlib.util
import io
import json
from pathlib import Path
import unittest

import test_review_phase_evidence_liveness as live
from commands import review
from workflow_lib import sqlite_store, store


class ReviewReplayConflictTests(unittest.TestCase):
    layouts = (live.legacy_root, sqlite_store.initialize_store)

    def fixture(self, initialize, admitted=False):
        helper = live.PhaseEvidenceLivenessTests()
        self.addCleanup(helper.doCleanups)
        fixture = helper.fixture(initialize)
        if admitted:
            self.assertEqual(helper.admit(fixture, 'owned-review')[0], 0)
        root = fixture[0]
        state = store.read_state(root)
        data = copy.deepcopy(state['data'])
        data['runs']['run'].update(state_version=0, unavailable_gates=[])
        store.transact(root, state['version'], 'owned-summary-fields',
                       {'kind': 'fixture', 'payload': data})
        return helper, fixture

    def call(self, endpoint, arguments):
        if endpoint == 'command':
            parser = argparse.ArgumentParser()
            review.register_commands(parser.add_subparsers(dest='command'))
            parsed = parser.parse_args(arguments)
            parsed.operation_id_explicit = True
            try:
                return 0, review.dispatch(parsed)
            except store.WorkflowError as error:
                return 2, {'error': error.code}
        entry = Path(live.native_runtime.__file__).resolve().parents[1] / 'run.py'
        spec = importlib.util.spec_from_file_location('owned_replay_conflict_cli', entry)
        cli = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cli)
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            code = cli.main(arguments)
        return code, json.loads(output.getvalue())

    def assert_conflict(self, endpoint, arguments, root):
        before = store.read_state(root)
        code, response = self.call(endpoint, arguments)
        self.assertNotEqual(code, 0, 'A conflicting review retry must not return stored success.')
        self.assertEqual(response['error'], 'OPERATION_CONFLICT')
        self.assertEqual(store.read_state(root), before)

    def test_record_replay_rejects_changed_report_and_reviewer(self):
        for initialize in self.layouts:
            helper, fixture = self.fixture(initialize, admitted=True)
            root, package, report, receipt = fixture
            arguments = ['review', 'record', '--root', str(root), '--run-id', 'run',
                         '--package-hash', package['package_hash'], '--actor-id', 'independent',
                         '--invocation-ref', receipt['invocation_ref'], '--tool-available',
                         '--model-invocation-id', receipt['invocation_id'],
                         '--report-json', json.dumps(report), '--operation-id', 'owned-review']
            helper.damage(fixture, 'missing')
            for endpoint in ('command', 'cli'):
                with self.subTest(layout=initialize.__name__, endpoint=endpoint, case='exact'):
                    before = store.read_state(root)
                    code, response = self.call(endpoint, arguments)
                    self.assertEqual(code, 0, response)
                    self.assertTrue(response['replayed'])
                    self.assertEqual(store.read_state(root), before)
                for case in ('verdict', 'findings', 'actor', 'invocation'):
                    with self.subTest(layout=initialize.__name__, endpoint=endpoint, case=case):
                        changed = list(arguments)
                        if case in ('verdict', 'findings'):
                            altered = copy.deepcopy(report)
                            if case == 'verdict':
                                altered['verdict'] = 'block'
                            else:
                                altered['findings'] = [{'id': 'retry-finding', 'severity': 'important',
                                    'path': 'a.py', 'line': 1, 'reason': 'A different report.',
                                    'acceptance_condition': 'Require the exact committed report.'}]
                            changed[changed.index('--report-json') + 1] = json.dumps(altered)
                        else:
                            flag = '--actor-id' if case == 'actor' else '--invocation-ref'
                            changed[changed.index(flag) + 1] = 'different-reviewer'
                        self.assert_conflict(endpoint, changed, root)

    def test_package_replay_rejects_changed_package(self):
        for initialize in self.layouts:
            helper, fixture = self.fixture(initialize)
            root, old_package, _, _ = fixture
            repositories = {key: {field: value[field] for field in ('location', 'base', 'head')}
                            for key, value in old_package['repositories'].items()}
            arguments = ['review', 'package', '--root', str(root), '--run-id', 'run',
                         '--role', 'branch', '--repositories-json', json.dumps(repositories),
                         '--prior-findings-json', '[{"id":"original-review-input"}]', '--operation-id', 'owned-package']
            code, saved = self.call('command', arguments)
            self.assertEqual(code, 0, saved)
            helper.damage(fixture, 'missing')
            for endpoint in ('command', 'cli'):
                with self.subTest(layout=initialize.__name__, endpoint=endpoint, case='exact'):
                    before = store.read_state(root)
                    code, response = self.call(endpoint, arguments)
                    self.assertEqual(code, 0, response)
                    self.assertTrue(response['replayed'])
                    self.assertEqual(store.read_state(root), before)
                for case in ('role', 'prior-findings'):
                    with self.subTest(layout=initialize.__name__, endpoint=endpoint, case=case):
                        changed = list(arguments)
                        flag, value = (('--role', 'acceptance') if case == 'role' else
                                       ('--prior-findings-json', '[{"id":"other-review-input"}]'))
                        changed[changed.index(flag) + 1] = value
                        self.assert_conflict(endpoint, changed, root)
