"""Task 27h item 1 (CX3-F1, rulings HA1 and HA2): every file a verify argv names is bound by its bytes.

codex3 ran every proof as ``python3 <control>/inputs/unittest-report.py <test>``. The integrity contract held the argv
strings and the interpreter's hash only, so the self-reporting runner script could change between RED and GREEN (and
lived outside the repository, where reviewers never see it). Now:

- every existing in-repository file named in argv after argv[0] (other than a declared test input) is hashed into the
  integrity contract as ``argv_file_hashes``, so a GREEN pairs only with a RED that ran the same runner bytes, and
  option A's ``contract_additions`` compares it;
- a file named in argv that resolves outside the repository is refused at capture and in run preflight with
  VERIFY_ARGV_OUTSIDE_REPOSITORY, and the recovery says to commit the runner into the project;
- a proof recorded without the field still replays.
"""
import copy
import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/workflow/scripts'))
sys.path.insert(0, str(ROOT / 'tests'))
import run as devflow_run  # noqa: E402
import test_evidence  # noqa: E402
from test_refusal_recovery import assert_entry_parses  # noqa: E402
from workflow_lib.recovery import attach  # noqa: E402
from workflow_lib.store import WorkflowError, read_state, transact  # noqa: E402

RUNNER = """import json
from pathlib import Path
outcome = 'passed'; phase = None
try:
    assert Path('value.txt').read_text() == '30'
except AssertionError:
    outcome = 'failed'; phase = 'test-assertion'
print(json.dumps({'schema': 'devflow-test-report-v2',
                  'tests': [{'id': 'test_target', 'outcome': outcome, 'failure_phase': phase}]}))
raise SystemExit(0 if outcome == 'passed' else 1)
"""


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class Enforced(unittest.TestCase):
    """An enforced run whose item declares test_target.py; the runner tools/run.py is committed, undeclared and
    unprotected."""

    def setUp(self):
        case = test_evidence.EvidenceTests('test_build_command_records_proof_and_rejects_stale_tokens')
        case.setUp()
        self.addCleanup(case.tearDown)
        self.root, self.repo, self.temp = case.root, case.repo, Path(case.temp.name)
        (self.repo / 'tools').mkdir()
        (self.repo / 'tools' / 'run.py').write_text(RUNNER)
        (self.repo / 'test_target.py').write_text('# the declared test\n')
        (self.repo / 'value.txt').write_text('60')
        self.commit('fixture runner')
        state = read_state(self.root)
        run = state['data']['runs']['run-1']
        run['enforcement'] = {'protocol': 'devflow.python-enforcement/v1', 'policy_version': 1}
        run['actors'] = {'implementer': 'fixture-author'}
        run['status'] = 'active'
        run['repositories'] = state['data']['repositories']
        from workflow_lib.protected_changes import snapshot_protected
        inventory = {'paths': ['test_target.py'], 'governing_digest': 'fixture-governing'}
        run['governing_digest'] = 'fixture-governing'
        run['protected_inventories'] = {'repo-1': {'inventory': inventory,
                                                   'baseline': snapshot_protected(self.repo, inventory)}}
        run['items']['W1']['attempts'] = [dict(run['active_attempt'])]
        run['plan']['spec_hash'] = 'fixture-approved-spec'
        run['plan']['work_items'][0].update(verification_inputs=['test_target.py'],
                                            verification_target_ids=['test_target'], requirement_ids=['R1'])
        transact(self.root, state['version'], 'enforce', {'kind': 'fixture', 'payload': {'runs': {'run-1': run}}})

    def commit(self, message):
        subprocess.run(['git', 'add', '.'], cwd=self.repo, check=True)
        subprocess.run(['git', 'commit', '-qm', message], cwd=self.repo, check=True)

    def capture(self, phase, argv):
        from workflow_lib.evidence import capture_evidence
        return capture_evidence(self.root, 'run-1', 'attempt-1', phase, argv, ['test_target.py'], ['test_target'], 30)

    def argv(self, runner='tools/run.py'):
        return [sys.executable, '-B', runner, 'test_target.py']

    def fix(self, runner_change=None):
        (self.repo / 'value.txt').write_text('30')
        if runner_change is not None:
            (self.repo / 'tools' / 'run.py').write_text(RUNNER + runner_change)
        subprocess.run(['git', 'commit', '-qam', 'fix\n\nWork-Item: W1'], cwd=self.repo, check=True)


class InRepositoryRunnerIsBound(Enforced):
    def test_the_red_contract_binds_the_runner_bytes(self):
        red = self.capture('RED', self.argv())
        self.assertTrue(red['passed'], red)
        contract = red['integrity']['contract']
        self.assertEqual(contract.get('argv_file_hashes'),
                         {'tools/run.py': sha((self.repo / 'tools' / 'run.py').read_bytes())})
        self.assertNotIn('test_target.py', contract.get('argv_file_hashes', {}))  # a declared input is bound already

    def test_a_runner_changed_between_red_and_green_is_refused_before_launch(self):
        red = self.capture('RED', self.argv())
        self.assertTrue(red['passed'], red)
        self.fix(runner_change='# one more line\n')
        before = sorted(read_state(self.root)['data']['runs']['run-1']['verification_proofs'])
        launched = []
        real = subprocess.run

        def spy(argv, *args, **kwargs):
            if argv and argv[0] != 'git':
                launched.append(argv)
            return real(argv, *args, **kwargs)
        with mock.patch('workflow_lib.evidence.subprocess.run', side_effect=spy), \
                self.assertRaises(WorkflowError) as caught:
            self.capture('GREEN', self.argv())
        self.assertEqual(caught.exception.code, 'VERIFY_RUNNER_CHANGED')
        self.assertEqual(caught.exception.details.get('argv_files_changed'), ['tools/run.py'])
        self.assertEqual(launched, [])
        self.assertEqual(sorted(read_state(self.root)['data']['runs']['run-1']['verification_proofs']), before)
        recovery = attach(caught.exception.code, caught.exception.details, {
            'root': str(self.root), 'run_id': 'run-1', 'item_id': 'W1',
            'argv': ['build', 'verify', '--root', str(self.root), '--run-id', 'run-1', '--attempt-id', 'attempt-1',
                     '--phase', 'green', '--argv-json', json.dumps(self.argv()), '--test-path', 'test_target.py',
                     '--target-id', 'test_target', '--operation-id', 'green-1']})['recovery']
        self.assertTrue(recovery)
        for entry in recovery:
            assert_entry_parses(self, entry)

    def test_an_identical_runner_pairs(self):
        red = self.capture('RED', self.argv())
        self.fix()
        green = self.capture('GREEN', self.argv())
        self.assertTrue(green['passed'], green)
        self.assertEqual(green['integrity']['contract'], red['integrity']['contract'])

    def test_a_runner_rewritten_during_the_run_fails_the_capture(self):
        self.capture('RED', self.argv())
        self.fix()
        real = subprocess.run

        def rewrite(argv, *args, **kwargs):
            result = real(argv, *args, **kwargs)
            if argv and argv[0] != 'git':
                (self.repo / 'tools' / 'run.py').write_text(RUNNER + '# rewritten\n')
            return result
        with mock.patch('workflow_lib.evidence.subprocess.run', side_effect=rewrite), \
                mock.patch('workflow_lib.evidence.repository_fingerprint', return_value={'head': 'h', 'worktree_digest': 'w'}):
            result = self.capture('GREEN', self.argv())
        self.assertFalse(result['passed'])
        self.assertEqual(result['failure'], 'TEST_INPUTS_CHANGED_DURING_VERIFICATION')

    def test_a_module_argv_without_file_tokens_has_no_field(self):
        argv = [sys.executable, '-B', '-m', 'json.tool', '--help', 'test_target.py']
        from workflow_lib.evidence import argv_file_hashes
        self.assertEqual(argv_file_hashes(argv, self.repo, ['test_target.py']), {})


class OptionA(unittest.TestCase):
    def test_retained_red_with_a_different_runner_is_refused(self):
        from test_task27f_retained_red import fixture
        from workflow_lib.test_challenges import retained_red_refusal
        subject, _package, _report = fixture()
        proofs = subject['verification_proofs']
        for pid in proofs:
            proofs[pid]['integrity']['contract']['argv_file_hashes'] = {'tools/test_runner_v2.py': 'a' * 64}
        self.assertIsNone(retained_red_refusal(subject, proofs['r1'], proofs['g2']))
        proofs['g2']['integrity']['contract']['argv_file_hashes'] = {'tools/test_runner_v2.py': 'b' * 64}
        reason = retained_red_refusal(subject, proofs['r1'], proofs['g2'])
        self.assertIsNotNone(reason)
        self.assertIn('runner or contract changed', reason)


class OutsideRepositoryRunner(Enforced):
    def setUp(self):
        super().setUp()
        self.outside = self.temp / 'control-inputs' / 'unittest-report.py'
        self.outside.parent.mkdir()
        self.outside.write_text(RUNNER)

    def test_capture_refuses_before_launch(self):
        launched = []
        real = subprocess.run

        def spy(argv, *args, **kwargs):
            if argv and argv[0] != 'git':
                launched.append(argv)
            return real(argv, *args, **kwargs)
        with mock.patch('workflow_lib.evidence.subprocess.run', side_effect=spy), \
                self.assertRaises(WorkflowError) as caught:
            self.capture('RED', self.argv(str(self.outside)))
        self.assertEqual(caught.exception.code, 'VERIFY_ARGV_OUTSIDE_REPOSITORY')
        self.assertEqual(caught.exception.details['paths'], [str(self.outside)])
        self.assertEqual(launched, [])
        argv = ['build', 'verify', '--root', str(self.root), '--run-id', 'run-1', '--attempt-id', 'attempt-1',
                '--phase', 'red', '--argv-json', json.dumps(self.argv(str(self.outside))), '--test-path',
                'test_target.py', '--target-id', 'test_target', '--operation-id', 'red-1']
        recovery = attach(caught.exception.code, caught.exception.details,
                          {'root': str(self.root), 'run_id': 'run-1', 'item_id': 'W1', 'argv': argv})['recovery']
        self.assertTrue(recovery)
        self.assertIn('commit', json.dumps(recovery).lower())
        for entry in recovery:
            assert_entry_parses(self, entry)
            if entry['kind'] == 'command':
                devflow_run.build_parser().parse_args(entry['argv'])

    def test_a_relative_path_that_leaves_the_repository_is_refused(self):
        with self.assertRaises(WorkflowError) as caught:
            self.capture('RED', self.argv('../control-inputs/unittest-report.py'))
        self.assertEqual(caught.exception.code, 'VERIFY_ARGV_OUTSIDE_REPOSITORY')

    def test_run_preflight_reports_the_declared_command(self):
        from workflow_lib import run_preflight
        state = read_state(self.root)
        run = copy.deepcopy(state['data']['runs']['run-1'])
        run['plan']['work_items'][0]['verification_command'] = {
            'argv': self.argv(str(self.outside)), 'env_allow': [], 'report_format': 'json'}
        with mock.patch.object(run_preflight, 'dry_runner_report', return_value='v2'):
            problems = run_preflight.item_problems(state['data'], run, {'root': str(self.root), 'run_id': 'run-1'})
        found = [p for p in problems if p['code'] == 'VERIFY_ARGV_OUTSIDE_REPOSITORY']
        self.assertEqual(len(found), 1, problems)
        self.assertEqual(found[0]['paths'], [str(self.outside)])
        self.assertIn('commit', json.dumps(found[0]['recovery']).lower())
        for entry in found[0]['recovery']:
            assert_entry_parses(self, entry)
            if entry['kind'] == 'command':
                devflow_run.build_parser().parse_args(entry['argv'])


class LegacyProofReplays(Enforced):
    def test_a_contract_recorded_without_the_field_rebuilds_without_it(self):
        from workflow_lib.test_integrity import verification_integrity_contract
        red = self.capture('RED', self.argv())
        recorded = copy.deepcopy(red['integrity']['contract'])
        recorded.pop('argv_file_hashes')
        run = read_state(self.root)['data']['runs']['run-1']
        item = run['plan']['work_items'][0]
        expected = verification_integrity_contract(
            run, item, red['test_hashes'], recorded['targets'], red['argv'], recorded['report_format'],
            recorded['input_bindings'], red['protection_receipts'], recorded=recorded,
            argv_files=recorded.get('argv_file_hashes'))
        self.assertEqual(expected, recorded)


if __name__ == '__main__':
    unittest.main()
