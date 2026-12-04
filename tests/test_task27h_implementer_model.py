"""Task 27h item 12 (CX2-F2, ruling HB5): a reviewer proposal on a binding whose implementer model was never observed
needs the model declared at host attach (the AU4 `declared_model` route) or an explicit "unknown" opt-out, which the
proposal the person approves then states. Before, `review model-proposal` silently recorded "implementer model
unknown" (codex3, whose Codex implementer work produces no model receipt)."""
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
from workflow_lib.store import transact  # noqa: E402

ENTRY = ROOT / 'skills/workflow/scripts/run.py'


class Requirement(unittest.TestCase):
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

    def propose(self, root, *extra):
        path = self.base / 'selection.json'
        path.write_text(json.dumps(selection()))
        done = subprocess.run([sys.executable, '-B', str(ENTRY), 'review', 'model-proposal', '--root', str(root),
                               '--run-id', 'run-fixture', '--input', str(path), *extra],
                              capture_output=True, text=True, timeout=120)
        return done.returncode, json.loads(done.stdout)

    def test_an_unobserved_undeclared_model_is_refused_naming_the_route(self):
        code, error = self.propose(self.seed())
        self.assertNotEqual(code, 0, error)
        self.assertEqual(error['error'], 'IMPLEMENTER_MODEL_UNDECLARED', error)
        argvs = [entry['argv'] for entry in error['recovery']]
        self.assertEqual(argvs[0][:2], ['host', 'attach'])
        self.assertIn('declared_model', json.dumps(error['recovery'][0]['inputs']))
        self.assertIn('--implementer-model-unknown', argvs[1])
        for entry in error['recovery']:
            assert_entry_parses(self, entry)
            devflow_run.build_parser().parse_args(entry['argv'])

    def test_the_explicit_opt_out_appears_in_the_proposal(self):
        code, proposal = self.propose(self.seed(), '--implementer-model-unknown')
        self.assertEqual(code, 0, proposal)
        self.assertIn('declared its implementer model unknown', proposal['rationale'])

    def test_a_declared_model_proposes_as_before(self):
        code, proposal = self.propose(self.seed(declared_model='gpt-6.2-sol'))
        self.assertEqual(code, 0, proposal)
        self.assertIn('gpt-6.2-sol', proposal['rationale'])

    def test_a_cross_harness_reviewer_needs_no_declaration(self):
        code, proposal = self.propose(self.seed(host='claude'))
        self.assertEqual(code, 0, proposal)


if __name__ == '__main__':
    unittest.main()
