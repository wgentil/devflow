"""Task 27d round 3, M6: a new schema-1 named proposal is refused at admission when the settings require a different
model. Such a proposal carries no independence claim, so `review authorize-model` cannot know the reviewer differs.
Authorizations already recorded still replay."""
import argparse
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/workflow/scripts'))
sys.path.insert(0, str(ROOT / 'tests'))
from test_task27d_named_independence import named  # noqa: E402
from workflow_lib import review_authorizations as auth  # noqa: E402
from workflow_lib.store import WorkflowError  # noqa: E402

HUMAN = {'actor_id': 'fixture-human', 'provenance': {'kind': 'user-message', 'ref': 'synthetic:m6-consent'}}
REQUIRE = {'review': {'require_different_model': True}}


class Admission(unittest.TestCase):
    def setUp(self):
        from test_declared_effort_reviewers import claude_walkthrough
        from workflow_lib.storage_access import read_current
        import shutil
        import tempfile
        shared = claude_walkthrough(2)  # cached across tests: authorize against a private copy of its control root
        temp = tempfile.TemporaryDirectory(prefix='devflow 27d m6 ')
        self.addCleanup(temp.cleanup)
        root = Path(temp.name) / 'control'
        shutil.copytree(shared['root'], root)
        self.walk = {'root': root, 'base': temp.name}
        self.run_state = read_current(root, run_id='run')['data']['runs']['run']

    def authorize(self, proposal, operation, settings):
        from commands import review as review_command
        path = Path(self.walk['base']) / ('authorize-' + operation + '.json')
        path.write_text(json.dumps({'proposal': proposal, 'confirmed_hash': proposal['proposal_hash'], **HUMAN}))
        parsed = argparse.Namespace(review_command='authorize-model', root=str(self.walk['root']), run_id='run',
                                    input=str(path), operation_id=operation, expected_version=None,
                                    operation_id_explicit=True)
        with patch('workflow_lib.limits.settings_for', return_value=settings):
            return review_command.dispatch(parsed)

    def test_a_new_schema_1_named_proposal_is_refused_when_a_different_model_is_required(self):
        proposal = auth.propose_authorization(self.run_state, named('claude-fixture-reviewer'))
        self.assertEqual(proposal['schema_version'], 1)
        with self.assertRaises(WorkflowError) as caught:
            self.authorize(proposal, 'm6-refused', REQUIRE)
        self.assertEqual(caught.exception.code, 'REVIEW_AUTHORIZATION_BLOCKED')
        self.assertEqual(caught.exception.details['setting'], 'review.require_different_model')

    def propose(self, selection):
        """Task 27h round 3: the proposal `review model-proposal` issues. A hand-built schema-1 named proposal is refused
        (REVIEW_PROPOSAL_NOT_ISSUED) once the run has an implementer binding on the reviewer's host."""
        from commands import review as review_command
        path = Path(self.walk['base']) / 'selection.json'
        path.write_text(json.dumps(selection))
        parsed = argparse.Namespace(review_command='model-proposal', root=str(self.walk['root']), run_id='run',
                                    input=str(path), binding_id=None, implementer_model_unknown=False)
        try:
            with patch('workflow_lib.limits.settings_for', return_value={}):
                return review_command.dispatch(parsed)
        except WorkflowError as exc:
            if exc.code != 'IMPLEMENTER_MODEL_UNDECLARED':
                raise
        parsed.implementer_model_unknown = True  # the fixture's implementer model is neither observed nor declared
        with patch('workflow_lib.limits.settings_for', return_value={}):
            return review_command.dispatch(parsed)

    def test_without_the_setting_it_is_admitted_and_a_recorded_one_still_replays(self):
        proposal = self.propose(named('claude-fixture-reviewer'))
        first = self.authorize(proposal, 'm6-admitted', {})
        again = self.authorize(proposal, 'm6-admitted', REQUIRE)  # the setting changed later: replay is untouched
        self.assertTrue(again.get('replayed'), again)
        self.assertEqual(first.get('state_version'), again.get('state_version'))


if __name__ == '__main__':
    unittest.main()
