"""AUT-4: every verification prerequisite is checked once, before item work starts, each problem with an exact recovery."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ENTRY = ROOT / 'skills/workflow/scripts/run.py'
sys.path.insert(0, str(ROOT / 'skills/workflow/scripts'))
sys.path.insert(0, str(ROOT / 'tests'))
from workflow_lib.plans import validate_plan
from workflow_lib.run_preflight import PROBLEM_CODES, dry_runner_report
from workflow_lib.recovery import RECOVERY
from workflow_lib.specs import approval_record, content_hash
from workflow_lib.store import WorkflowError, read_state, transact
from platform_runners import make_runner
import run as devflow_run

V2 = json.dumps({'schema': 'devflow-test-report-v2', 'tests': [
    {'id': 'a', 'outcome': 'failed', 'failure_phase': 'test-assertion'}]})
JUNIT = ('<testsuite><testcase classname="m" name="a"><failure type="AssertionError" message="x"/></testcase></testsuite>')
EIGHT = {'VERIFICATION_DECLARATION_MISSING', 'VERIFY_ARGV_UNBOUND', 'VERIFY_INTERPRETER_FORBIDDEN', 'ENV_ALLOW_INVALID',
         'GATE_RUNNER_UNRESOLVED', 'GATE_RUNNER_HASH_DIFFERS', 'PROTECTED_PATHS_UNCOMMITTED', 'RUNNER_REPORT_UNSTRUCTURED'}


def git(repo, *args):
    subprocess.run(['git', '-c', 'user.name=fixture', '-c', 'user.email=fixture@test', *args], cwd=repo, check=True,
                   capture_output=True)


def item(item_id, requirement, **fields):
    return {'id': item_id, 'kind': 'code', 'repo_id': 'app', 'requirement_ids': [requirement], 'dependencies': [],
            'acceptance_criteria': [{'kind': 'code-test', 'text': 'test ' + item_id}], **fields}


def declared(item_id, requirement, name, **command):
    return item(item_id, requirement, verification_inputs=[name], verification_target_ids=[name + '::t'],
                **({'verification_command': command} if command else {}))


class PreflightCase(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='devflow preflight ')
        self.base = Path(self.temp.name)
        self.control = self.base / 'control'
        self.control.mkdir()
        self.repo = self.base / 'app'
        (self.repo / 'tests').mkdir(parents=True)
        for name in ('a', 'b', 'c'):
            (self.repo / 'tests' / f'test_{name}.py').write_text('x = 1\n')
        subprocess.run(['git', 'init', '-q', str(self.repo)], check=True)
        git(self.repo, 'add', '.')
        git(self.repo, 'commit', '-qm', 'base')
        self.env = {**os.environ, 'PYTHONDONTWRITEBYTECODE': '1'}

    def tearDown(self):
        self.temp.cleanup()

    def runner(self, name='check', **options):
        return make_runner(self.repo / 'tools', name, **options)

    def seed(self, items, requirements=3):
        reqs = [{'id': f'R{n}', 'text': f'Req {n}', 'acceptance_criteria': ['ok'], 'provenance': {'kind': 'authored'}}
                for n in range(1, requirements + 1)]
        spec = {'mode': 'new', 'requirements': reqs}
        digest = content_hash(spec)
        approval = {**approval_record(spec, digest), 'actor_id': 'owner'}
        plan = {'spec_hash': digest, 'work_items': items}
        validation = validate_plan({**spec, 'approval': approval}, plan, require_verification=False)
        transact(self.control, 0, 'seed', {'kind': 'fixture', 'payload': {
            'spec': spec, 'approval': approval, 'plan': plan, 'plan_validation': validation,
            'repositories': {'app': {'location': str(self.repo)}}}})
        return spec, approval, plan

    def cli(self, *args, ok=True, request=None):
        arguments = [str(a) for a in args]
        if request is not None:
            path = self.base / 'request.json'
            path.write_text(json.dumps(request))
            arguments += ['--input', str(path)]
        result = subprocess.run([sys.executable, str(ENTRY), *arguments], cwd=tempfile.gettempdir(), env=self.env,
                                text=True, capture_output=True)
        if ok:
            self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        else:
            self.assertNotEqual(result.returncode, 0, result.stdout)
        return json.loads(result.stdout)

    def assert_recovery(self, problem):
        self.assertTrue(problem['recovery'], problem)
        parser = devflow_run.build_parser()
        for entry in problem['recovery']:
            for argv in [entry['argv']] + ([entry['then']] if isinstance(entry.get('then'), list) else []):
                try:
                    parser.parse_args(argv)
                except SystemExit:
                    self.fail('recovery argv does not parse: ' + repr(argv))
                self.assertNotIn('<root>', argv)


class PreflightTests(PreflightCase):
    def test_builders_exist_for_the_eight_codes(self):
        self.assertEqual(PROBLEM_CODES, EIGHT)
        self.assertEqual(EIGHT - set(RECOVERY), set())

    def test_plan_validation_reports_every_missing_declaration(self):
        spec, approval, plan = self.seed([item('W1', 'R1'), item('W2', 'R2', verification_inputs=['tests/test_b.py']),
                                          item('W3', 'R3', verification_target_ids=['t'])])
        with self.assertRaises(WorkflowError) as caught:
            validate_plan({**spec, 'approval': approval}, plan, require_verification=True)
        self.assertEqual(caught.exception.code, 'VERIFICATION_DECLARATION_MISSING')
        self.assertEqual([(e['item_id'], e['missing']) for e in caught.exception.details['items']], [
            ('W1', ['verification_inputs', 'verification_target_ids']), ('W2', ['verification_target_ids']),
            ('W3', ['verification_inputs'])])

    def test_run_start_reports_every_missing_declaration_under_enforcement(self):
        self.seed([item('W1', 'R1'), item('W2', 'R2', verification_inputs=['tests/test_b.py']),
                   item('W3', 'R3', verification_target_ids=['t'])])
        report = self.cli('run', 'start', '--root', self.control, '--run-id', 'r1')['preflight']
        self.assertEqual(report['status'], 'block')
        self.assertEqual([(p['item_id'], p['missing']) for p in report['problems']], [
            ('W1', ['verification_inputs', 'verification_target_ids']), ('W2', ['verification_target_ids']),
            ('W3', ['verification_inputs'])])
        for problem in report['problems']:
            self.assertEqual(problem['code'], 'VERIFICATION_DECLARATION_MISSING')
            self.assert_recovery(problem)

    def test_plan_without_declarations_validates_when_the_policy_does_not_require_them(self):
        spec, approval, plan = self.seed([item('W1', 'R1'), item('W2', 'R2'), item('W3', 'R3')])
        self.assertTrue(validate_plan({**spec, 'approval': approval}, plan)['valid'])

    def test_a_plan_without_the_command_field_validates_as_before(self):
        spec, approval, plan = self.seed([declared('W1', 'R1', 'tests/test_a.py'), declared('W2', 'R2', 'tests/test_b.py'),
                                          declared('W3', 'R3', 'tests/test_c.py')])
        self.assertTrue(validate_plan({**spec, 'approval': approval}, plan)['valid'])
        non_code = {**plan, 'work_items': [{**item('W1', 'R1'), 'kind': 'iac', 'acceptance_criteria': [
            {'kind': 'iac-plan-policy', 'text': 'p'}, {'kind': 'iac-apply-policy', 'text': 'a'}]}, *plan['work_items'][1:]]}
        self.assertTrue(validate_plan({**spec, 'approval': approval}, non_code)['valid'])
        bad = {**plan, 'work_items': [{**plan['work_items'][0], 'verification_command': {'argv': 'no'}}, *plan['work_items'][1:]]}
        with self.assertRaises(WorkflowError) as caught:
            validate_plan({**spec, 'approval': approval}, bad)
        self.assertEqual(caught.exception.code, 'INVALID_WORK_ITEM')

    def test_run_start_dry_checks_all_items_at_once(self):
        tool = self.runner(stdout=V2)
        self.seed([
            declared('W1', 'R1', 'tests/test_a.py', argv=['./tools/' + tool.name], env_allow=[], report_format='json'),
            declared('W2', 'R2', 'tests/test_b.py', argv=['python3', '-c', 'pass', 'tests/test_b.py'], env_allow=[],
                     report_format='json'),
            declared('W3', 'R3', 'tests/test_c.py', argv=['./tools/' + tool.name, 'tests/test_c.py'],
                     env_allow=['bad name'], report_format='json')])
        started = self.cli('run', 'start', '--root', self.control, '--run-id', 'r1')
        report = started['preflight']
        self.assertEqual(report['status'], 'block')
        found = {(p['code'], p['item_id']) for p in report['problems']}
        self.assertEqual(found, {('VERIFY_ARGV_UNBOUND', 'W1'), ('VERIFY_INTERPRETER_FORBIDDEN', 'W2'),
                                 ('ENV_ALLOW_INVALID', 'W3')})
        for problem in report['problems']:
            self.assert_recovery(problem)
            entry = problem['recovery'][0]
            self.assertEqual(entry['argv'][:2], ['run', 'amend-item'])
            self.assertEqual(entry['argv'][entry['argv'].index('--item-id') + 1], problem['item_id'])
            self.assertEqual(entry['argv'][entry['argv'].index('--run-id') + 1], 'r1')
        self.assertEqual(self.cli('run', 'preflight', '--root', self.control, '--run-id', 'r1')['problems'], report['problems'])

    def test_run_start_without_declared_commands_is_ok(self):
        self.seed([declared('W1', 'R1', 'tests/test_a.py'), declared('W2', 'R2', 'tests/test_b.py'),
                   declared('W3', 'R3', 'tests/test_c.py')])
        started = self.cli('run', 'start', '--root', self.control, '--run-id', 'r1')
        self.assertEqual(started['preflight'], {'status': 'ok', 'problems': []})

    def test_clean_project_preflight_is_ok(self):
        tool = self.runner(stdout=V2)
        self.seed([declared('W1', 'R1', 'tests/test_a.py', argv=['./tools/' + tool.name, 'tests/test_a.py'], env_allow=[],
                            report_format='json'),
                   declared('W2', 'R2', 'tests/test_b.py'), declared('W3', 'R3', 'tests/test_c.py')])
        started = self.cli('run', 'start', '--root', self.control, '--run-id', 'r1')
        self.assertEqual(started['preflight'], {'status': 'ok', 'problems': []})
        self.assertEqual(self.cli('run', 'preflight', '--root', self.control, '--run-id', 'r1')['status'], 'ok')

    def test_run_start_warns_on_unstructured_runner_report(self):
        tool = self.runner(stdout='plain text\n')
        self.seed([declared('W1', 'R1', 'tests/test_a.py', argv=['./tools/' + tool.name, 'tests/test_a.py'], env_allow=[],
                            report_format='json'),
                   declared('W2', 'R2', 'tests/test_b.py'), declared('W3', 'R3', 'tests/test_c.py')])
        started = self.cli('run', 'start', '--root', self.control, '--run-id', 'r1')
        report = started['preflight']
        self.assertEqual(report['status'], 'warn')
        self.assertEqual([(p['code'], p['item_id'], p['severity']) for p in report['problems']],
                         [('RUNNER_REPORT_UNSTRUCTURED', 'W1', 'warn')])
        self.assertIn('skills/build-work/REFERENCE.md#runner-reports-and-executable-failures', report['problems'][0]['detail'])
        self.assert_recovery(report['problems'][0])
        self.assertEqual(started['run_id'] if 'run_id' in started else 'r1', 'r1')  # a warning never blocks the run
        self.assertIn('r1', read_state(self.control)['data']['runs'])

    def test_dry_runner_report_classifies_the_output(self):
        self.assertEqual(dry_runner_report([str(self.runner('v2', stdout=V2))], self.repo, []), 'v2')
        self.assertEqual(dry_runner_report([str(self.runner('junit', stdout=JUNIT))], self.repo, []), 'junit-markers')
        self.assertEqual(dry_runner_report([str(self.runner('plain', stdout='ok\n'))], self.repo, []), 'unstructured')
        self.assertEqual(dry_runner_report([str(self.repo / 'tools' / 'absent')], self.repo, []), 'unstructured')

    def test_ground_check_warns_on_unstructured_runner_report(self):
        tool = self.runner(stdout='plain text\n')
        plans = self.repo / 'docs' / 'plans'
        plans.mkdir(parents=True)
        (plans / 'p.json').write_text(json.dumps({'work_items': [declared(
            'W1', 'R1', 'tests/test_a.py', argv=['./tools/' + tool.name, 'tests/test_a.py'], env_allow=[],
            report_format='json')]}))
        result = self.cli('setup', 'ground-check', '--project-dir', self.repo)
        self.assertEqual([(w['code'], w['item_id'], w['plan']) for w in result['warnings']],
                         [('RUNNER_REPORT_UNSTRUCTURED', 'W1', 'docs/plans/p.json')])
        self.assertIn('skills/build-work/REFERENCE.md#runner-reports-and-executable-failures', result['warnings'][0]['detail'])
        structured = make_runner(self.repo / 'tools', 'check', stdout=V2)
        self.assertTrue(structured.exists())
        self.assertNotIn('warnings', self.cli('setup', 'ground-check', '--project-dir', self.repo))

    def start_gated_run(self):
        self.seed([declared('W1', 'R1', 'tests/test_a.py'), declared('W2', 'R2', 'tests/test_b.py'),
                   declared('W3', 'R3', 'tests/test_c.py')])
        self.cli('run', 'start', '--root', self.control, '--run-id', 'r1')

    def configure(self, gates, op, ok=True):
        return self.cli('harden', 'configure', '--root', self.control, '--operation-id', op,
                        request={'run_id': 'r1', 'actor_id': 'human', 'gates': gates}, ok=ok)

    def test_gate_dry_check_at_configure_and_first_run_next(self):
        self.start_gated_run()
        good = self.runner('good', stdout='ok\n')
        pinned = {'which': str(good), 'sha256': '0' * 64}
        before = read_state(self.control)['version']
        refused = self.configure({'a': {'repo_id': 'app', 'command': ['./tools/missing']},
                                  'b': {'repo_id': 'app', 'command': ['./tools/good'], 'runner': pinned}}, 'config-bad', ok=False)
        self.assertEqual(read_state(self.control)['version'], before)  # refused before any journal write
        self.assertEqual({(p['code'], p['gate_id']) for p in refused['problems']},
                         {('GATE_RUNNER_UNRESOLVED', 'a'), ('GATE_RUNNER_HASH_DIFFERS', 'b')})
        for problem in refused['problems']:
            self.assert_recovery(problem)
            self.assertEqual(problem['recovery'][0]['argv'][:2], ['harden', 'configure'])
        self.assertTrue(refused['recovery'])
        self.runner('first', stdout='one\n')
        self.configure({'a': {'repo_id': 'app', 'command': ['./tools/first']},
                        'b': {'repo_id': 'app', 'command': ['./tools/good']}}, 'config-ok')
        os.remove(self.repo / 'tools' / 'first.exe' if os.name == 'nt' else self.repo / 'tools' / 'first')
        self.runner('good', stdout='swapped\n')
        next_refused = self.cli('run', 'next', '--root', self.control, '--run-id', 'r1', ok=False)
        self.assertEqual({(p['code'], p['gate_id']) for p in next_refused['problems']},
                         {('GATE_RUNNER_UNRESOLVED', 'a'), ('GATE_RUNNER_HASH_DIFFERS', 'b')})
        for problem in next_refused['problems']:
            self.assert_recovery(problem)
        self.assertIsNone(read_state(self.control)['data']['runs']['r1'].get('active_attempt'))

    def protection_request(self, paths):
        inventory = {'paths': paths, 'governing_digest': None}
        from workflow_lib.document_units import digest
        return {'run_id': 'r1', 'record': {'repo_id': 'app', 'inventory': inventory, 'authorization': {
            'approved': True, 'actor_id': 'fixture-user', 'reason': 'declared contract', 'governing_digest': None,
            'inventory_hash': digest(inventory)}}}

    def test_uncommitted_protected_paths_refuse_naming_paths(self):
        self.start_gated_run()
        request = self.protection_request(['tests/test_a.py', 'tests/test_b.py'])
        (self.repo / 'tests' / 'test_a.py').write_text('x = 2\n')
        (self.repo / 'tests' / 'test_b.py').write_text('x = 3\n')
        before = read_state(self.control)['version']
        refused = self.cli('enforcement', 'protect-inventory', '--root', self.control, '--operation-id', 'inventory',
                           request=request, ok=False)
        self.assertEqual(refused['error'], 'PROTECTED_PATHS_UNCOMMITTED')
        self.assertEqual(refused['paths'], ['tests/test_a.py', 'tests/test_b.py'])
        self.assertIn('tests/test_a.py', refused['message'])
        self.assertEqual(read_state(self.control)['version'], before)
        self.assert_recovery(refused['problems'][0])
        git(self.repo, 'commit', '-qam', 'declare tests')
        self.cli('enforcement', 'protect-inventory', '--root', self.control, '--operation-id', 'inventory', request=request)
        (self.repo / 'tests' / 'test_b.py').write_text('x = 4\n')
        refused = self.cli('run', 'next', '--root', self.control, '--run-id', 'r1', ok=False)
        self.assertEqual(refused['error'], 'PROTECTED_PATHS_UNCOMMITTED')
        self.assertEqual(refused['paths'], ['tests/test_b.py'])
        self.assertIsNone(read_state(self.control)['data']['runs']['r1'].get('active_attempt'))
        self.assertEqual(self.cli('run', 'preflight', '--root', self.control, '--run-id', 'r1')['status'], 'block')


if __name__ == '__main__':
    unittest.main()
