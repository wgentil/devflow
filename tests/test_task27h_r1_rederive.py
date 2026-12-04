"""Task 27h round 1, I2 (ruling HC1, the re-derive alternative of HB6): `review authorize-model` re-derives the reviewer
independence and rationale from the proposal's selection and the run's implementer evidence, and refuses
REVIEW_PROPOSAL_NOT_ISSUED when the proposal claims anything else (a host-edited, re-digested rationale, or an
independence DevFlow did not issue). Nothing is written at proposal time. The HB5 opt-out is an explicit
`implementer_model_unknown: true` field, so it is re-derivable; stripping it is refused."""
import copy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/workflow/scripts'))
sys.path.insert(0, str(ROOT / 'tests'))
import run as devflow_run  # noqa: E402
from test_refusal_recovery import assert_entry_parses  # noqa: E402
from test_review_authorizations import selection, subject  # noqa: E402
from workflow_lib.document_units import digest  # noqa: E402
from workflow_lib.store import read_state, transact  # noqa: E402

ENTRY = ROOT / 'skills/workflow/scripts/run.py'


def redigest(proposal):
    proposal['proposal_hash'] = digest({k: v for k, v in proposal.items() if k != 'proposal_hash'})
    return proposal


class Rederive(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)

    def seed(self, **binding):
        root = self.base / 'control'
        impl = {'binding_id': 'impl', 'run_id': 'run-fixture', 'role': 'implementer', 'host': 'codex', 'status': 'active',
                'revision': 1, 'actor_id': 'implementer', 'session_id': 's', **binding}
        transact(root, 0, 'seed', {'kind': 'fixture', 'payload': {'runs': {'run-fixture': subject()},
                                                                   'host_bindings': {'impl': impl}}})
        return root

    def cli(self, root, command, value, *extra):
        path = self.base / (command + '.json')
        path.write_text(json.dumps(value))
        done = subprocess.run([sys.executable, '-B', str(ENTRY), 'review', command, '--root', str(root), '--run-id',
                               'run-fixture', '--input', str(path), *extra], capture_output=True, text=True, timeout=120)
        return done.returncode, json.loads(done.stdout)

    def authorize(self, root, proposal, op='authorize-1'):
        return self.cli(root, 'authorize-model', {'proposal': proposal, 'confirmed_hash': proposal['proposal_hash'],
                                                  'actor_id': 'fixture-human',
                                                  'provenance': {'kind': 'user-message', 'ref': 'm'}},
                        '--operation-id', op)

    def test_the_issued_proposal_is_authorized_and_proposing_writes_nothing(self):
        root = self.seed(declared_model='gpt-6.2-sol')
        before = read_state(root)
        code, proposal = self.cli(root, 'model-proposal', selection())
        self.assertEqual(code, 0, proposal)
        self.assertEqual(read_state(root), before)
        code, result = self.authorize(root, proposal)
        self.assertEqual(code, 0, result)

    def test_an_edited_rationale_is_refused_with_a_rerun_of_the_proposal(self):
        root = self.seed(declared_model='gpt-6.2-sol')
        _, proposal = self.cli(root, 'model-proposal', selection())
        forged = redigest({**copy.deepcopy(proposal), 'rationale': 'A person named fixture-model after review.'})
        code, error = self.authorize(root, forged)
        self.assertNotEqual(code, 0, error)
        self.assertEqual(error['error'], 'REVIEW_PROPOSAL_NOT_ISSUED', error)
        self.assertEqual(error['recovery'][0]['argv'][:2], ['review', 'model-proposal'])
        for entry in error['recovery']:
            assert_entry_parses(self, entry)
            devflow_run.build_parser().parse_args(entry['argv'])

    def test_a_claimed_independence_is_refused(self):
        root = self.seed(declared_model='fixture-model')
        _, proposal = self.cli(root, 'model-proposal', selection())
        self.assertEqual(proposal['reviewer_independence'], 'same-model')
        forged = redigest({**copy.deepcopy(proposal), 'reviewer_independence': 'different-model'})
        code, error = self.authorize(root, forged)
        self.assertEqual(error.get('error'), 'REVIEW_PROPOSAL_NOT_ISSUED', error)

    def test_the_opt_out_is_explicit_and_cannot_be_stripped(self):
        root = self.seed()
        code, proposal = self.cli(root, 'model-proposal', selection(), '--implementer-model-unknown')
        self.assertEqual(code, 0, proposal)
        self.assertIs(proposal.get('implementer_model_unknown'), True)
        stripped = copy.deepcopy(proposal)
        stripped.pop('implementer_model_unknown')
        stripped['rationale'] = stripped['rationale'].split(' The host declared')[0]
        code, error = self.authorize(root, redigest(stripped))
        self.assertNotEqual(code, 0, error)
        self.assertIn(error['error'], ('REVIEW_PROPOSAL_NOT_ISSUED', 'IMPLEMENTER_MODEL_UNDECLARED'), error)
        code, result = self.authorize(root, proposal, 'authorize-2')
        self.assertEqual(code, 0, result)


class Shipped(unittest.TestCase):
    def test_a_shipped_proposal_rederives_without_discovery(self):
        from workflow_lib.review_authorizations import propose_authorization
        from workflow_lib.review_proposals import require_issued_claims
        from workflow_lib.reviewer_selection import select_reviewer, shipped_mappings
        run = {**subject(), 'id': 'run-fixture'}
        data = {'host_bindings': {'impl': {'binding_id': 'impl', 'run_id': 'run-fixture', 'role': 'implementer',
                                           'host': 'codex', 'status': 'active', 'declared_model': 'gpt-x'}}}
        models = shipped_mappings()['hosts']['codex']['models']
        reviewer = select_reviewer(run, 'codex', 'gpt-x', models, require_different=False, implementer_host='codex')
        reviewer['rationale'] += ' Implementer model gpt-x declared at host attach, not observed.'
        proposal = propose_authorization(run, {'mapping': 'shipped', 'roles': ['item'], 'perspectives': ['code']},
                                         reviewer=reviewer)
        require_issued_claims(None, data, run, proposal)
        forged = redigest({**copy.deepcopy(proposal), 'rationale': 'Chosen by the person.'})
        from workflow_lib.store import WorkflowError
        with self.assertRaises(WorkflowError) as caught:
            require_issued_claims(None, data, run, forged)
        self.assertEqual(caught.exception.code, 'REVIEW_PROPOSAL_NOT_ISSUED')


if __name__ == '__main__':
    unittest.main()
