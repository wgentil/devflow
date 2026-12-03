"""Task 27f G6 (ruling AX7). multi-item2's fix proposal for W3 cited the RED and the GREEN as fix proofs; closure then
refused with "Current applicable verifier proof required." and a recovery about renewing the code proof, and the stop
was unattributed because enforcement refusals named no run. `enforcement propose-fix` now refuses a RED proof as a fix
proof (FINDING_CLOSURE_BLOCKED, reason proof-not-eligible) with a recovery naming the GREEN, and every enforcement
refusal carries the run_id of its input."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/workflow/scripts'))
sys.path.insert(0, str(ROOT / 'tests'))
from test_hosts import host_state  # noqa: E402
from test_refusal_recovery import assert_entry_parses  # noqa: E402
from workflow_lib.store import read_state, transact  # noqa: E402

RUN_PY = ROOT / 'skills/workflow/scripts/run.py'


class ProposeFix(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.temp = Path(temporary.name)
        project = self.temp / 'project'
        project.mkdir()
        subprocess.run(['git', 'init', '-q', str(project)], check=True)
        self.control = self.temp / 'control'
        state = host_state(str(project))
        run = state['runs']['run']
        run.update(enforcement={'protocol': 'devflow.python-enforcement/v1', 'policy_version': 1}, source_identity='src-2',
                   items={'W1': {'status': 'complete', 'attempts': [{'token': 't2'}]}}, active_attempt=None,
                   verification_proofs={
                       'red-1': {'id': 'red-1', 'item_id': 'W1', 'token': 't2', 'phase': 'RED', 'kind': 'code', 'passed': True},
                       'green-1': {'id': 'green-1', 'item_id': 'W1', 'token': 't2', 'phase': 'GREEN', 'kind': 'code',
                                   'passed': True, 'source_identity': 'src-2'}},
                   verifier_proofs={'green-1': {'id': 'green-1', 'evidence_id': 'green-1', 'item_id': 'W1', 'token': 't2',
                                                'passed': True, 'source_identity': 'src-2'}},
                   unresolved_findings=[{'id': 'W3-code-kelvin', 'item_id': 'W1', 'status': 'open', 'severity': 'important'}])
        transact(self.control, 0, 'fixture', {'kind': 'fixture', 'payload': state})

    def propose(self, proof_ids, op):
        path = self.temp / (op + '.json')
        path.write_text(json.dumps({'run_id': 'run', 'record': {
            'finding_id': 'W3-code-kelvin', 'source_identity': 'src-2', 'proof_ids': proof_ids,
            'rationale': 'Casefold before the ASCII filter.'}}), encoding='utf-8')
        argv = ['enforcement', 'propose-fix', '--root', str(self.control), '--input', str(path), '--operation-id', op]
        result = subprocess.run([sys.executable, '-B', str(RUN_PY), *argv], capture_output=True, text=True)
        return result.returncode, json.loads(result.stdout), argv

    def test_a_red_proof_is_refused_naming_the_green(self):
        version = read_state(self.control)['version']
        code, result, _ = self.propose(['red-1', 'green-1'], 'propose-fix-W1')
        self.assertEqual(code, 2, result)
        self.assertEqual(result['error'], 'FINDING_CLOSURE_BLOCKED')
        self.assertEqual(result['reason'], 'proof-not-eligible')
        self.assertEqual(result['proof_ids'], ['red-1'])
        self.assertEqual(result['eligible_proof_ids'], ['green-1'])
        self.assertEqual(result['run_id'], 'run')
        self.assertEqual(read_state(self.control)['version'], version)
        self.assertTrue(result['recovery'])
        entry = result['recovery'][0]
        assert_entry_parses(self, entry)
        self.assertEqual(entry['argv'][:2], ['enforcement', 'propose-fix'])
        self.assertEqual(entry['inputs']['--input']['proof_ids'], ['green-1'])
        self.assertNotIn('renew', json.dumps(result['recovery']).lower())

    def test_the_green_alone_is_accepted(self):
        code, result, _ = self.propose(['green-1'], 'propose-fix-W1-green')
        self.assertEqual(code, 0, result)
        self.assertEqual(read_state(self.control)['data']['runs']['run']['corrections']['W3-code-kelvin']['proof_ids'],
                         ['green-1'])

    def test_enforcement_refusals_name_the_run(self):
        """A close-finding refusal raised inside validation (no review recorded) is attributed to the run."""
        path = self.temp / 'close.json'
        path.write_text(json.dumps({'run_id': 'run', 'record': {'finding_id': 'W3-code-kelvin', 'review_id': 'nope'}}),
                        encoding='utf-8')
        result = subprocess.run([sys.executable, '-B', str(RUN_PY), 'enforcement', 'close-finding', '--root',
                                 str(self.control), '--input', str(path), '--operation-id', 'close-W1'],
                                capture_output=True, text=True)
        refusal = json.loads(result.stdout)
        self.assertEqual(refusal['error'], 'FINDING_CLOSURE_BLOCKED', refusal)
        self.assertEqual(refusal['run_id'], 'run')
        from run import _resolve_run_id
        from types import SimpleNamespace
        self.assertEqual(_resolve_run_id(SimpleNamespace(command='enforcement', enforcement_command='close-finding'),
                                         refusal), 'run')


if __name__ == '__main__':
    unittest.main()
