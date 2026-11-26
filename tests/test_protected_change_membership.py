"""REPAIR-5 correction: protected-change proposer membership is reducer-owned and exact."""
import copy
import json
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/workflow/scripts'))
from workflow_lib.store import WorkflowError


class MembershipTests(unittest.TestCase):
    def shared(self):
        from test_protected_change_repositories import SharedObservationTests
        from workflow_lib.enforcement_live import protection_observations
        fixture = SharedObservationTests()
        fixture.enterContext = self.enterContext
        subject = fixture.fixture()
        observations = protection_observations(subject)
        self.assertEqual(observations['repo-a']['observation_hash'], observations['repo-b']['observation_hash'])
        return subject, observations

    def approval(self, repo_id, observation_hash):
        return {'repo_id': repo_id, 'observation_hash': observation_hash, 'approved': True, 'actor_id': 'user',
                'reason': 'Approve the fixture edit.', 'provenance': {'kind': 'user-message', 'ref': 'fixture:approval'}}

    def test_supplied_repo_ids_cannot_enroll_a_repository(self):
        from workflow_lib.enforcement_events import apply_enforcement
        from workflow_lib.protection_receipts import make_receipts, validate_receipts
        subject, observations = self.shared()
        digest = observations['repo-a']['observation_hash']
        forged = {'repo_id': 'repo-a', 'observation': observations['repo-a'], 'repo_ids': ['repo-a', 'repo-b']}
        try:
            enrolled = apply_enforcement(copy.deepcopy(subject), 'propose-protected-change', forged)
        except WorkflowError as exc:
            self.assertEqual(exc.code, 'PROTECTED_CHANGE_BLOCKED')
            enrolled = None
        self.assertTrue(enrolled is None, 'A proposal carrying repo_ids must be refused; repo-b never proposed.')
        # Without its own proposal, repo-b can neither be approved nor receive a receipt.
        own = apply_enforcement(copy.deepcopy(subject), 'propose-protected-change',
                                {'repo_id': 'repo-a', 'observation': observations['repo-a']})
        with self.assertRaises(WorkflowError) as caught:
            apply_enforcement(copy.deepcopy(own), 'approve-protected-change', self.approval('repo-b', digest))
        self.assertEqual(caught.exception.code, 'PROTECTED_CHANGE_BLOCKED')
        approved = apply_enforcement(own, 'approve-protected-change', self.approval('repo-a', digest))
        review = [{'observation_hash': digest, 'verdict': 'pass', 'actor_id': 'reviewer',
                   'invocation_ref': 'fixture-invocation', 'implementer_actor': 'implementer'}]
        with patch('workflow_lib.protection_receipts.independent_dispositions', return_value=review):
            receipts = make_receipts(approved, observations, live=False)
            with self.assertRaises(WorkflowError) as caught:
                validate_receipts(approved, receipts)
        self.assertEqual(caught.exception.code, 'PROTECTION_RECEIPT_REQUIRED')

    def test_session_event_cannot_supply_repo_ids(self):
        from test_enforcement_review_corrections import ReviewCorrections
        from workflow_lib.review_sessions import read_session
        from workflow_lib.protected_changes import observe_protected_changes
        fixture = ReviewCorrections()
        fixture.enterContext = self.enterContext
        base, repo, path, event = fixture.fixture()
        subject = read_session(path)['subject']
        (repo / 'value').write_text('changed protected content')
        row = subject['protected_inventories']['repo-1']
        observation = observe_protected_changes(repo, row['inventory'], row['baseline'])
        def post(name, record):
            source = base / (name + '.json')
            source.write_text(json.dumps({'action': 'propose-protected-change', 'record': record}))
            return subprocess.run([sys.executable, str(ROOT / 'skills/workflow/scripts/run.py'), 'enforcement', 'session-event',
                                   '--session', str(path), '--input', str(source), '--operation-id', name,
                                   '--expected-version', str(read_session(path)['version'])],
                                  capture_output=True, text=True, timeout=60)
        forged = post('forged-proposal', {'repo_id': 'repo-1', 'observation': observation, 'repo_ids': ['repo-1', 'repo-2']})
        self.assertNotEqual(forged.returncode, 0, 'The public session-event path accepted caller-supplied repo_ids: ' + forged.stdout[-300:])
        self.assertIn('PROTECTED_CHANGE_BLOCKED', forged.stdout)
        self.assertEqual(read_session(path)['subject'].get('protected_change_proposals', {}), {})
        # Control: the same proposal without supplied membership is accepted through the same path.
        plain = post('plain-proposal', {'repo_id': 'repo-1', 'observation': observation})
        self.assertEqual(plain.returncode, 0, plain.stdout[-300:] + plain.stderr[-300:])
        proposal = read_session(path)['subject']['protected_change_proposals'][observation['observation_hash']]
        self.assertEqual(proposal, {'repo_id': 'repo-1', 'observation': observation})

    def test_membership_state_is_exact(self):
        from workflow_lib.enforcement_events import apply_enforcement
        subject, observations = self.shared()
        digest = observations['repo-a']['observation_hash']
        first = {'repo_id': 'repo-b', 'observation': observations['repo-b']}
        one = apply_enforcement(subject, 'propose-protected-change', first)
        self.assertEqual(one['protected_change_proposals'], {digest: first})
        self.assertNotIn('repo_ids', one['protected_change_proposals'][digest])
        two = apply_enforcement(one, 'propose-protected-change', {'repo_id': 'repo-a', 'observation': observations['repo-a']})
        retained = two['protected_change_proposals'][digest]
        self.assertEqual({k: v for k, v in retained.items() if k != 'repo_ids'}, first)
        self.assertEqual(retained['repo_ids'], ['repo-a', 'repo-b'])
        for repo_id in ('repo-a', 'repo-b'):
            with self.subTest(repeat=repo_id):
                again = apply_enforcement(two, 'propose-protected-change', {'repo_id': repo_id, 'observation': observations[repo_id]})
                self.assertEqual(again['protected_change_proposals'], two['protected_change_proposals'])


if __name__ == '__main__':
    unittest.main()
