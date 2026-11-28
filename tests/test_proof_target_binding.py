"""AUT-5: a proof binds to its approved contract through the declared targets only."""
import json
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/workflow/scripts'))
import test_evidence
from workflow_lib.store import read_state, transact, WorkflowError

TARGETS = [f'suite.target_{n:02d}' for n in range(27)]
UNRELATED = [f'other.unrelated_{n}' for n in range(5)]
RUNNER = '''import json
from pathlib import Path
ok = Path('value.txt').read_text() == '30'
rows = [{'id': t, 'outcome': 'passed' if ok or n else 'failed', 'failure_phase': None if ok or n else 'test-assertion'}
        for n, t in enumerate(TARGETS)]
rows += [{'id': u, 'outcome': 'passed'} for u in UNRELATED]
print(json.dumps({'schema': 'devflow-test-report-v2', 'tests': rows}))
raise SystemExit(0 if ok else 1)
'''.replace('TARGETS', repr(TARGETS)).replace('UNRELATED', repr(UNRELATED))
JUNIT = '''from pathlib import Path
ok = Path('value.txt').read_text() == '30'
cases = []
for n, t in enumerate(TARGETS + UNRELATED):
    cls, name = t.rsplit('.', 1)
    body = '' if ok or n or t in UNRELATED else '<failure type="AssertionError">AssertionError</failure>'
    cases.append('<testcase classname="%s" name="%s">%s</testcase>' % (cls, name, body))
print('<testsuite>' + ''.join(cases) + '</testsuite>')
raise SystemExit(0 if ok else 1)
'''.replace('TARGETS', repr(TARGETS)).replace('UNRELATED', repr(UNRELATED))


class ProofTargetBindingTests(unittest.TestCase):
    setUp = test_evidence.EvidenceTests.setUp
    tearDown = test_evidence.EvidenceTests.tearDown
    capture = test_evidence.EvidenceTests.capture

    def prepare(self, script):
        (self.repo / 'test_target.py').write_text(script)
        (self.repo / 'value.txt').write_text('60')
        subprocess.run(['git', 'add', '.'], cwd=self.repo, check=True)
        subprocess.run(['git', 'commit', '-qm', 'fixture runner'], cwd=self.repo, check=True)
        from workflow_lib.protected_changes import snapshot_protected
        state = read_state(self.root); run = state['data']['runs']['run-1']
        run.update(enforcement={'protocol': 'devflow.python-enforcement/v1', 'policy_version': 1}, status='active',
                   repositories=state['data']['repositories'])
        inventory = {'paths': ['test_target.py'], 'governing_digest': 'fixture-governing'}
        run['governing_digest'] = 'fixture-governing'
        run['protected_inventories'] = {'repo-1': {'inventory': inventory, 'baseline': snapshot_protected(self.repo, inventory)}}
        run['items']['W1']['attempts'] = [dict(run['active_attempt'])]
        run['plan']['spec_hash'] = 'fixture-approved-spec'
        run['plan']['work_items'][0].update(verification_inputs=['test_target.py'], verification_target_ids=TARGETS, requirement_ids=['R1'])
        transact(self.root, state['version'], 'enforce', {'kind': 'fixture', 'payload': {'runs': {'run-1': run}}})

    def record(self, phase, report_format, **extra):
        return self.capture(self.root, 'run-1', 'attempt-1', phase, [sys.executable, 'test_target.py'],
                            ['test_target.py'], TARGETS, 30, report_format, **extra)

    def red_green(self, script, report_format):
        self.prepare(script)
        red = self.record('RED', report_format)
        (self.repo / 'value.txt').write_text('30')
        subprocess.run(['git', 'commit', '-qam', 'fix\n\nWork-Item: W1'], cwd=self.repo, check=True)
        return red, self.record('GREEN', report_format)

    def check_recorded(self, red, green):
        proofs = read_state(self.root)['data']['runs']['run-1']['verification_proofs']
        self.assertEqual({red['id'], green['id']}, set(proofs))
        for proof in (red, green):
            self.assertEqual(set(proof['target_outcomes']), set(TARGETS))
            self.assertEqual(len(proof['integrity']['outcomes']), 32)

    def test_27_targets_plus_unrelated_rows_record_red_and_green(self):
        self.check_recorded(*self.red_green(RUNNER, 'json'))

    def test_junit_27_targets_plus_unrelated_rows_record(self):
        self.check_recorded(*self.red_green(JUNIT, 'junit'))

    def test_changed_declared_outcome_still_refuses_naming_field(self):
        self.prepare(RUNNER)
        from workflow_lib import evidence
        real = evidence.transact

        def tamper(root, version, operation, event):
            proof = event['payload']['proof']
            proof['target_outcomes'] = {**proof['target_outcomes'], TARGETS[1]: 'failed'}
            return real(root, version, operation, event)
        with patch.object(evidence, 'transact', tamper):
            with self.assertRaises(WorkflowError) as caught:
                self.record('RED', 'json')
        self.assertEqual(caught.exception.code, 'TEST_INTEGRITY_BLOCKED')
        self.assertEqual(caught.exception.details['field'], 'target_outcomes')
        self.assertEqual(caught.exception.details['item_id'], 'W1')
        self.assertNotIn('integrity', caught.exception.details)
        self.assertIn('target_outcomes', str(caught.exception))

    def test_every_other_binding_still_compares_exactly(self):
        from workflow_lib.store import proof_binding_difference
        contract = {'targets': ['a']}
        observation = {'snapshots': {'s': 1}}
        from workflow_lib.document_units import digest
        observation['source_identity'] = digest(observation['snapshots'])
        proof = {'source_identity': observation['source_identity'], 'stdout_ref': 'o', 'stderr_ref': 'e',
                 'target_outcomes': {'a': 'passed'}, 'exit_code': 0}
        integrity = {'source_identity': observation['source_identity'], 'stdout_ref': 'o', 'stderr_ref': 'e',
                     'outcomes': {'a': 'passed', 'z': 'failed'}, 'exit_code': 0}
        check = lambda **kw: proof_binding_difference({**proof, **kw.get('p', {})}, kw.get('c', contract), kw.get('e', contract),
                                                      kw.get('o', observation), {**integrity, **kw.get('i', {})})
        self.assertIsNone(check())
        self.assertEqual(check(e={'targets': ['b']}), 'contract')
        self.assertEqual(check(o={'snapshots': {}, 'source_identity': 'x'}), 'snapshots')
        self.assertEqual(check(o={**observation, 'source_identity': 'x'}), 'snapshots')
        self.assertEqual(check(p={'source_identity': 'x'}), 'source_identity')
        self.assertEqual(check(i={'source_identity': 'x'}), 'integrity.source_identity')
        self.assertEqual(check(i={'stdout_ref': 'x'}), 'stdout_ref')
        self.assertEqual(check(i={'stderr_ref': 'x'}), 'stderr_ref')
        self.assertEqual(check(i={'outcomes': {'a': 'failed'}}), 'target_outcomes')
        self.assertEqual(check(i={'outcomes': {'z': 'passed'}}), 'target_outcomes')
        self.assertEqual(check(i={'exit_code': 1}), 'exit_code')

    def test_unrelated_rows_retained_for_audit(self):
        red, green = self.red_green(RUNNER, 'json')
        for proof in (red, green):
            report = json.loads((self.root / proof['stdout_ref']).read_text())
            self.assertEqual([row['id'] for row in report['tests']], TARGETS + UNRELATED)
            self.assertEqual(set(UNRELATED) - set(proof['integrity']['outcomes']), set())
            self.assertEqual(set(UNRELATED) & set(proof['target_outcomes']), set())

    def test_older_proofs_replay_unchanged(self):
        # A proof recorded before this change had integrity outcomes equal to its target outcomes (no extra rows).
        red, green = self.red_green(RUNNER.replace('rows += [', 'rows += [] and ['), 'json')
        for proof in (red, green):
            self.assertEqual(proof['integrity']['outcomes'], proof['target_outcomes'])
        first = read_state(self.root)['data']['runs']['run-1']
        second = read_state(self.root)['data']['runs']['run-1']
        self.assertEqual(first['verification_proofs'], {red['id']: red, green['id']: green})
        self.assertEqual(first, second)
        self.assertEqual(first['source_identity'], green['source_identity'])


if __name__ == '__main__':
    unittest.main()
