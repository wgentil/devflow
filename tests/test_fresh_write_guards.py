"""Legacy authority rules are for replay only: fresh appends must carry the current markers.

A PR package without `untrusted_envelope: 1` and a protected-change proposal without
`proposal_version: 2` are accepted when already-committed events replay (see
test_legacy_replay_compatibility), but never newly written through the shared append guard.
"""
import copy
import hashlib
import json
import sys
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/workflow/scripts'))
from workflow_lib import store
from workflow_lib.store import WorkflowError
from workflow_lib.document_units import digest
from control_store_fixtures import owned_control, legacy_root


def sealed(package):
    unsigned = {k: v for k, v in package.items() if k != 'package_hash'}
    return {**unsigned, 'package_hash': hashlib.sha256(json.dumps(
        unsigned, sort_keys=True, ensure_ascii=False, separators=(',', ':')).encode()).hexdigest()}


@contextmanager
def control(layout):
    with owned_control() as root:
        if layout == 'journal':
            legacy_root(root)
        yield root


LAYOUTS = ('v2', 'journal')


class FreshPrPackageTests(unittest.TestCase):
    def pr_package(self, envelope):
        return sealed({'run_id': 'run', 'role': 'pr', 'changed_files': ['a.py'], 'pr_id': '1', 'head_sha': 'a' * 40,
                       'snapshot': {'checks': [{'name': 'u', 'status': 'completed', 'conclusion': 'success'}],
                                    'mergeable': True},
                       **({'untrusted_envelope': 1} if envelope else {})})

    def run_record(self, packages=()):
        return {'id': 'run', 'pending_pr': {'pr_id': '1', 'head_sha': 'a' * 40}, 'actors': {'implementer': 'dev'},
                'review_packages': {p['package_hash']: p for p in packages}, 'reviews': {}}

    def seed(self, root, packages=()):
        store.transact(root, 0, 'seed', {'kind': 'fixture', 'payload': {'runs': {'run': self.run_record(packages)}}})

    def test_fresh_markerless_pr_package_is_refused(self):
        for layout in LAYOUTS:
            with self.subTest(layout=layout), control(layout) as root:
                self.seed(root)
                package = self.pr_package(envelope=False)
                with self.assertRaises(WorkflowError) as caught:
                    store.transact(root, 1, 'package', {'kind': 'review.package.prepared',
                                                        'payload': {'run_id': 'run', 'package': package}})
                self.assertEqual(caught.exception.code, 'PR_PACKAGE_ENVELOPE_REQUIRED')
                self.assertEqual(store.read_state(root)['data']['runs']['run']['review_packages'], {})
                enveloped = self.pr_package(envelope=True)
                store.transact(root, 1, 'package', {'kind': 'review.package.prepared',
                                                    'payload': {'run_id': 'run', 'package': enveloped}})
                self.assertIn(enveloped['package_hash'], store.read_state(root)['data']['runs']['run']['review_packages'])

    def report(self, package, verdict, tags):
        from workflow_lib.pr_reviews import record_pr_review
        run = self.run_record([package])
        finding = {'id': 'f1', 'severity': 'minor', 'path': 'a.py', 'line': 1, 'reason': 'r',
                   'acceptance_condition': 'c', **({} if tags is None else {'source_tags': tags})}
        return record_pr_review(run, package['package_hash'],
                                {'role': 'pr', 'actor_id': 'fresh', 'invocation_ref': 'i', 'tool_available': True},
                                {'package_hash': package['package_hash'], 'verdict': verdict,
                                 'reviewed_files': ['a.py'], 'findings': [finding]})

    def test_fresh_report_on_markerless_package_is_refused(self):
        """Codex reproduction: an externally tagged pass on a pre-envelope package was accepted fresh."""
        from workflow_lib import review_evidence
        for layout in LAYOUTS:
            with self.subTest(layout=layout), control(layout) as root:
                legacy = self.pr_package(envelope=False)
                self.seed(root, [legacy])
                review = self.report(legacy, 'pass', ['external'])
                # Isolate the envelope rule from live receipt inspection.
                with patch.object(review_evidence, 'verify_event_evidence'):
                    with self.assertRaises(WorkflowError) as caught:
                        store.transact(root, 1, 'report', {'kind': 'review.recorded',
                                                           'payload': {'run_id': 'run', 'review': review}})
                self.assertEqual(caught.exception.code, 'PR_PACKAGE_ENVELOPE_REQUIRED')
                self.assertIn('re-prepare', caught.exception.message)
                self.assertEqual(store.read_state(root)['data']['runs']['run']['reviews'], {})

    def test_fresh_report_on_enveloped_package_still_records(self):
        from workflow_lib import review_evidence
        for layout in LAYOUTS:
            with self.subTest(layout=layout), control(layout) as root:
                package = self.pr_package(envelope=True)
                self.seed(root, [package])
                review = self.report(package, 'changes-requested', None)
                with patch.object(review_evidence, 'verify_event_evidence'):
                    store.transact(root, 1, 'report', {'kind': 'review.recorded',
                                                       'payload': {'run_id': 'run', 'review': review}})
                self.assertEqual(store.read_state(root)['data']['runs']['run']['reviews']['pr'], [review])

    def test_live_record_refuses_markerless_package_before_evidence(self):
        from workflow_lib.pr_reviews import record_pr_review
        legacy = self.pr_package(envelope=False)
        run = self.run_record([legacy])
        with tempfile.TemporaryDirectory() as tmp, self.assertRaises(WorkflowError) as caught:
            record_pr_review(run, legacy['package_hash'],
                             {'role': 'pr', 'actor_id': 'fresh', 'invocation_ref': 'i', 'tool_available': True},
                             {'package_hash': legacy['package_hash'], 'verdict': 'pass',
                              'reviewed_files': ['a.py'], 'findings': []}, control_root=Path(tmp))
        self.assertEqual(caught.exception.code, 'PR_PACKAGE_ENVELOPE_REQUIRED')

    def test_cli_record_refuses_markerless_package_before_evidence_or_snapshot(self):
        """`review record` names the actionable refusal before evidence inspection or any GitHub call."""
        import argparse
        from commands import review as review_commands
        from workflow_lib import review_evidence
        legacy = self.pr_package(envelope=False)
        report = {'package_hash': legacy['package_hash'], 'verdict': 'pass', 'reviewed_files': ['a.py'], 'findings': []}
        with control('v2') as root:
            self.seed(root, [legacy])
            with patch.object(review_commands, 'read_pr_snapshot') as snapshot, \
                    patch.object(review_commands, 'GithubClient') as client, \
                    patch.object(review_evidence, 'verify_review_evidence') as evidence, \
                    self.assertRaises(WorkflowError) as caught:
                review_commands.dispatch(argparse.Namespace(
                    root=str(root), run_id='run', review_command='record',
                    package_hash=legacy['package_hash'], actor_id='fresh', invocation_ref='i',
                    tool_available=True, report_json=json.dumps(report),
                    operation_id='review-1', operation_id_explicit=True))
            self.assertEqual(caught.exception.code, 'PR_PACKAGE_ENVELOPE_REQUIRED')
            snapshot.assert_not_called(); client.assert_not_called(); evidence.assert_not_called()
            self.assertEqual(store.read_state(root)['version'], 1)

    def test_committed_markerless_stream_still_replays(self):
        """Replay reads committed events without the fresh guard (legacy behaviour kept)."""
        from workflow_lib.storage_maintenance import verify_store
        with control('v2') as root:
            legacy = self.pr_package(envelope=False)
            self.seed(root)
            review = self.report(legacy, 'pass', ['external'])
            with patch.object(store, '_guard_enforcement_transaction'):
                store.transact(root, 1, 'package', {'kind': 'review.package.prepared',
                                                    'payload': {'run_id': 'run', 'package': legacy}})
                store.transact(root, 2, 'report', {'kind': 'review.recorded',
                                                   'payload': {'run_id': 'run', 'review': review}})
            run = store.read_state(root)['data']['runs']['run']
            self.assertEqual(run['reviews']['pr'], [review])
            result = verify_store(root, full=True)
            self.assertTrue(result['valid'], result)


class FreshProposalVersionTests(unittest.TestCase):
    def seed(self, root):
        baseline = {'inventory_hash': 'h', 'files': {}}
        run = {'id': 'r', 'status': 'active', 'active_attempt': None,
               'enforcement': {'protocol': 'devflow.python-enforcement/v1', 'policy_version': 1},
               'repositories': {'A': {'location': '/owned/a'}, 'B': {'location': '/owned/b'}},
               'protected_inventories': {'A': {'baseline': baseline}, 'B': {'baseline': baseline}}}
        observation = {'before': baseline, 'baseline_hash': digest(baseline), 'changed_paths': ['x']}
        observation['observation_hash'] = digest(observation)
        store.transact(root, 0, 'seed', {'kind': 'fixture', 'payload': {'runs': {'r': run}}})
        return observation

    def propose(self, root, version, repo, observation, operation, **marker):
        record = {'repo_id': repo, 'observation': observation, **marker}
        return store.transact(root, version, operation, {'kind': 'domain.enforcement.propose-protected-change',
                                                          'payload': {'request': {'run_id': 'r', 'record': record}}})

    def test_fresh_unversioned_proposal_cannot_erase_membership(self):
        """Codex reproduction: after v2 proposals from A and B, a fresh unversioned proposal
        from A replaced the proposal and deleted B's membership."""
        for layout in LAYOUTS:
            with self.subTest(layout=layout), control(layout) as root:
                observation = self.seed(root)
                self.propose(root, 1, 'A', observation, 'propose-A', proposal_version=2)
                self.propose(root, 2, 'B', observation, 'propose-B', proposal_version=2)
                key = observation['observation_hash']
                before = copy.deepcopy(store.read_state(root)['data']['runs']['r']['protected_change_proposals'])
                self.assertEqual(before[key]['repo_ids'], ['A', 'B'])
                with self.assertRaises(WorkflowError) as caught:
                    self.propose(root, 3, 'A', observation, 'propose-A-again')
                self.assertEqual(caught.exception.code, 'PROPOSAL_VERSION_REQUIRED')
                state = store.read_state(root)
                self.assertEqual(state['version'], 3)
                self.assertEqual(state['data']['runs']['r']['protected_change_proposals'], before)

    def test_fresh_unversioned_first_proposal_is_refused(self):
        for layout in LAYOUTS:
            with self.subTest(layout=layout), control(layout) as root:
                observation = self.seed(root)
                with self.assertRaises(WorkflowError) as caught:
                    self.propose(root, 1, 'A', observation, 'propose-A')
                self.assertEqual(caught.exception.code, 'PROPOSAL_VERSION_REQUIRED')
                self.assertNotIn('protected_change_proposals', store.read_state(root)['data']['runs']['r'])



class FreshGateRunnerTests(unittest.TestCase):
    """Codex re-review 2 finding 1: a fresh gate configuration must carry a complete runner identity."""

    def seed(self, root):
        store.transact(root, 0, 'seed', {'kind': 'fixture', 'payload': {
            'repositories': {'r': {'location': '/owned/r'}},
            'runs': {'run': {'id': 'run', 'status': 'active', 'plan': {'work_items': [{'id': 'w', 'repo_id': 'r'}]}}}}})

    def configure(self, root, operation, **runner):
        config = {'repo_id': 'r', 'command': ['./tools/check'], 'contract': {'kind': 'exit-status'}, **runner}
        return store.transact(root, 1, operation, {'kind': 'domain.harden.configure', 'payload': {'request': {
            'run_id': 'run', 'actor_id': 'human', 'gates': {'security': config}}}})

    def test_fresh_configuration_without_a_complete_runner_is_refused(self):
        incomplete = {'omitted': {}, 'null': {'runner': {'which': None, 'sha256': None}},
                      'empty': {'runner': {'which': '', 'sha256': ''}},
                      'no-hash': {'runner': {'which': '/owned/r/tools/check', 'sha256': None}},
                      'not-an-object': {'runner': 'check'}}
        for layout in LAYOUTS:
            for name, runner in incomplete.items():
                with self.subTest(layout=layout, runner=name), control(layout) as root:
                    self.seed(root)
                    with self.assertRaises(WorkflowError) as caught:
                        self.configure(root, 'configure-' + name, **runner)
                    self.assertEqual(caught.exception.code, 'GATE_RUNNER_UNRESOLVED')
                    self.assertIn('harden configure', str(caught.exception))
                    state = store.read_state(root)
                    self.assertEqual(state['version'], 1)
                    self.assertNotIn('hardening_config', state['data']['runs']['run'])

    def test_malformed_gates_keep_the_reducer_error(self):
        # Review H Minor 1: the runner check leaves gates the reducer refuses to the reducer (INVALID_EVENT).
        for name, gate in {'string': 'a-string', 'list': ['list'],
                           'unhashable-repo': {'repo_id': ['x'], 'command': ['./tools/check']}}.items():
            with self.subTest(gate=name), control('v2') as root:
                self.seed(root)
                with self.assertRaises(Exception) as caught:
                    store.transact(root, 1, 'configure', {'kind': 'domain.harden.configure', 'payload': {'request': {
                        'run_id': 'run', 'actor_id': 'human', 'gates': {'security': gate}}}})
                self.assertEqual(getattr(caught.exception, 'code', type(caught.exception).__name__), 'INVALID_EVENT')

    def test_fresh_configuration_with_a_runner_is_accepted(self):
        for layout in LAYOUTS:
            with self.subTest(layout=layout), control(layout) as root:
                self.seed(root)
                runner = {'which': '/owned/r/tools/check', 'sha256': 'a' * 64}
                self.configure(root, 'configure', runner=runner)
                self.assertEqual(store.read_state(root)['data']['runs']['run']['hardening_config']['security']['runner'], runner)

    def test_committed_configuration_without_a_runner_still_replays(self):
        from workflow_lib.storage_maintenance import verify_store
        with control('v2') as root:
            self.seed(root)
            with patch.object(store, '_guard_fresh_markers'):
                self.configure(root, 'legacy')
            self.assertNotIn('runner', store.read_state(root)['data']['runs']['run']['hardening_config']['security'])
            result = verify_store(root, full=True)
            self.assertTrue(result['valid'], result)


if __name__ == '__main__':
    unittest.main()
