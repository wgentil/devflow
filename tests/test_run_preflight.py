"""AUT-4: every verification prerequisite is checked once, before item work starts, each problem with an exact recovery."""
import base64
import json
import os
from unittest import mock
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
from workflow_lib.run_preflight import PROBLEM_CODES, classify_report, dry_runner_report, protected_problem, uncommitted_paths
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
        self.assertEqual(read_state(self.control)['data']['runs']['r1']['status'], 'active')  # a warning never blocks the run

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


class PreflightFixRoundTests(PreflightCase):
    def start(self, items):
        self.seed(items)
        return self.cli('run', 'start', '--root', self.control, '--run-id', 'r1')

    def test_venv_linked_shell_is_forbidden_and_never_run(self):
        windows = os.name == 'nt'
        shell = Path(os.environ.get('SystemRoot', 'C:\\Windows'), 'System32', 'cmd.exe') if windows else Path('/bin/sh')
        marker = self.base / 'ran'
        script = self.repo / 'tests' / 'test_a.py'
        script.write_text(f'touch {marker}\n')
        git(self.repo, 'commit', '-qam', 'script')
        bin_dir = self.repo / 'venv' / ('Scripts' if windows else 'bin')
        bin_dir.mkdir(parents=True)
        (self.repo / 'venv' / 'pyvenv.cfg').write_text('home = x\n')
        link = bin_dir / ('runner.exe' if windows else 'runner')
        try:
            link.symlink_to(shell)
        except OSError as exc:
            self.skipTest(f'symlinks unavailable: {exc}')
        argv = ['./venv/' + bin_dir.name + '/' + link.name, 'tests/test_a.py']
        started = self.start([declared('W1', 'R1', 'tests/test_a.py', argv=argv, env_allow=[], report_format='json'),
                              declared('W2', 'R2', 'tests/test_b.py'), declared('W3', 'R3', 'tests/test_c.py')])
        self.assertEqual([(p['code'], p['item_id']) for p in started['preflight']['problems']],
                         [('VERIFY_INTERPRETER_FORBIDDEN', 'W1')])
        self.assertFalse(marker.exists())
        plans = self.repo / 'docs' / 'plans'
        plans.mkdir(parents=True)
        (plans / 'p.json').write_text(json.dumps({'work_items': [declared(
            'W1', 'R1', 'tests/test_a.py', argv=argv, env_allow=[], report_format='json')]}))
        result = self.cli('setup', 'ground-check', '--project-dir', self.repo)
        self.assertNotIn('warnings', result)
        self.assertFalse(marker.exists())

    def test_the_format_is_classified_not_the_outcome(self):
        green_v2 = json.dumps({'schema': 'devflow-test-report-v2', 'tests': [{'id': 'a', 'outcome': 'passed'}]})
        self.assertEqual(classify_report(green_v2), 'v2')
        self.assertEqual(classify_report(V2), 'v2')
        no_phase = json.dumps({'schema': 'devflow-test-report-v2', 'tests': [{'id': 'a', 'outcome': 'failed'}]})
        self.assertEqual(classify_report(no_phase), 'unstructured')
        self.assertEqual(classify_report(json.dumps({'schema': 'other', 'tests': []})), 'unstructured')
        green_junit = '<testsuite><testcase classname="m" name="a"/></testsuite>'
        self.assertEqual(classify_report(green_junit), 'junit-markers')
        self.assertEqual(classify_report(JUNIT), 'junit-markers')
        self.assertEqual(classify_report('<testsuite></testsuite>'), 'unstructured')
        self.assertEqual(classify_report('<html/>'), 'unstructured')

    def test_governing_markers_extend_the_junit_check(self):
        custom = '<testsuite><testcase classname="m" name="a"><failure type="ProjectPredicate" message="x"/></testcase></testsuite>'
        self.assertEqual(classify_report(custom), 'unstructured')
        receipt = {'files': {'g': {'path': 'docs/markers.json', 'content_base64': base64.b64encode(
            json.dumps({'junit_assertion_markers': ['ProjectPredicate']}).encode()).decode()}}}
        self.assertEqual(classify_report(custom, receipt), 'junit-markers')
        tool = self.runner('custom', stdout=custom)
        self.assertEqual(dry_runner_report([str(tool)], self.repo, []), 'unstructured')
        self.assertEqual(dry_runner_report([str(tool)], self.repo, [], governing_receipt=receipt), 'junit-markers')

    def test_green_structured_runners_do_not_warn_at_run_start(self):
        green_v2 = self.runner('v2', stdout=json.dumps({'schema': 'devflow-test-report-v2', 'tests': [{'id': 'a', 'outcome': 'passed'}]}))
        green_junit = self.runner('junit', stdout='<testsuite><testcase classname="m" name="a"/></testsuite>')
        started = self.start([
            declared('W1', 'R1', 'tests/test_a.py', argv=['./tools/' + green_v2.name, 'tests/test_a.py'], env_allow=[], report_format='json'),
            declared('W2', 'R2', 'tests/test_b.py', argv=['./tools/' + green_junit.name, 'tests/test_b.py'], env_allow=[], report_format='junit'),
            declared('W3', 'R3', 'tests/test_c.py')])
        self.assertEqual(started['preflight'], {'status': 'ok', 'problems': []})

    def test_missing_env_allow_is_reported_as_missing(self):
        tool = self.runner(stdout=V2)
        started = self.start([declared('W1', 'R1', 'tests/test_a.py', argv=['./tools/' + tool.name, 'tests/test_a.py'],
                                       report_format='json'),
                              declared('W2', 'R2', 'tests/test_b.py'), declared('W3', 'R3', 'tests/test_c.py')])
        problems = started['preflight']['problems']
        self.assertEqual([(p['code'], p['item_id'], p.get('reason')) for p in problems], [('ENV_ALLOW_INVALID', 'W1', 'missing')])
        self.assert_recovery(problems[0])
        self.assertEqual(problems[0]['recovery'][0]['argv'][:2], ['run', 'amend-item'])
        self.assertIn('env_allow', problems[0]['recovery'][0]['note'])

    def test_each_distinct_command_is_dry_run_once(self):
        tool = self.runner(stdout=V2)
        argv = ['./tools/' + tool.name, 'tests/test_a.py']
        self.seed([declared('W1', 'R1', 'tests/test_a.py', argv=argv, env_allow=[], report_format='json'),
                   declared('W2', 'R2', 'tests/test_a.py', argv=argv, env_allow=[], report_format='json'),
                   declared('W3', 'R3', 'tests/test_a.py', argv=argv, env_allow=['HOME'], report_format='json')])
        data = read_state(self.control)['data']
        from workflow_lib.runs import start_run
        from workflow_lib.run_preflight import preflight
        run = start_run(data, 'r1', data['plan'])
        with mock.patch('workflow_lib.run_preflight.dry_runner_report', return_value='v2') as dry:
            preflight(self.control, data, run, parts=('items',))
        self.assertEqual(dry.call_count, 2)  # (argv, []) once and (argv, ['HOME']) once

    def test_unobservable_protected_paths_fail_closed(self):
        outside = self.base / 'not-a-repo'
        outside.mkdir()
        with self.assertRaises(WorkflowError) as caught:
            uncommitted_paths(outside, ['a.py'])
        self.assertEqual(caught.exception.code, 'PROTECTION_OBSERVATION_FAILED')
        problem = protected_problem('app', outside, ['a.py'], {'root': str(self.control), 'run_id': 'r1'}, stage='before-protection')
        self.assertEqual((problem['code'], problem['severity'], problem['reason'], problem['paths']),
                         ('PROTECTED_PATHS_UNCOMMITTED', 'block', 'unobservable', ['a.py']))

    def test_configure_without_an_operation_id_reports_every_gate_problem(self):
        self.seed([declared('W1', 'R1', 'tests/test_a.py'), declared('W2', 'R2', 'tests/test_b.py'),
                   declared('W3', 'R3', 'tests/test_c.py')])
        self.cli('run', 'start', '--root', self.control, '--run-id', 'r1')
        good = self.runner('good', stdout='ok\n')
        request = {'run_id': 'r1', 'actor_id': 'human', 'gates': {
            'a': {'repo_id': 'app', 'command': ['./tools/missing']},
            'b': {'repo_id': 'app', 'command': ['./tools/good'], 'runner': {'which': str(good), 'sha256': '0' * 64}}}}
        path = self.base / 'gates.json'
        path.write_text(json.dumps(request))
        before = read_state(self.control)['version']
        result = subprocess.run([sys.executable, str(ENTRY), 'harden', 'configure', '--root', str(self.control),
                                 '--input', str(path)], cwd=tempfile.gettempdir(), env=self.env, text=True, capture_output=True)
        self.assertNotEqual(result.returncode, 0)
        refused = json.loads(result.stdout)
        self.assertEqual({p['code'] for p in refused['problems']}, {'GATE_RUNNER_UNRESOLVED', 'GATE_RUNNER_HASH_DIFFERS'})
        self.assertEqual(read_state(self.control)['version'], before)

    def test_protected_recovery_depends_on_where_the_refusal_comes_from_and_clears_it(self):
        self.seed([declared('W1', 'R1', 'tests/test_a.py'), declared('W2', 'R2', 'tests/test_b.py'),
                   declared('W3', 'R3', 'tests/test_c.py')])
        self.cli('run', 'start', '--root', self.control, '--run-id', 'r1')
        request = {'run_id': 'r1', 'record': {'repo_id': 'app', 'inventory': {'paths': ['tests/test_a.py'], 'governing_digest': None},
                                              'authorization': {}}}
        from workflow_lib.document_units import digest
        request['record']['authorization'] = {'approved': True, 'actor_id': 'fixture-user', 'reason': 'declared contract',
                                              'governing_digest': None, 'inventory_hash': digest(request['record']['inventory'])}
        target = self.repo / 'tests' / 'test_a.py'
        target.write_text('x = 2\n')
        refused = self.cli('enforcement', 'protect-inventory', '--root', self.control, '--operation-id', 'inventory',
                           request=request, ok=False)
        entry = refused['recovery'][0]
        self.assertEqual(entry['argv'][:2], ['enforcement', 'protect-inventory'])
        self.assertIn('Commit', entry['note'])
        git(self.repo, 'commit', '-qam', 'declare')  # the recovery: commit, then run the same command
        self.cli('enforcement', 'protect-inventory', '--root', self.control, '--operation-id', 'inventory', request=request)
        target.write_text('x = 3\n')
        after = self.cli('run', 'next', '--root', self.control, '--run-id', 'r1', ok=False)
        self.assertEqual(after['error'], 'PROTECTED_PATHS_UNCOMMITTED')
        self.assertEqual([e['argv'][:2] for e in after['recovery']][:2], [['run', 'preflight'], ['enforcement', 'propose-protected-change']])
        self.assertIn('Restore', after['recovery'][0]['note'])
        git(self.repo, 'checkout', '--', 'tests/test_a.py')  # the recovery: restore
        self.assertEqual(self.cli('run', 'preflight', '--root', self.control, '--run-id', 'r1')['status'], 'ok')
        # The intended change: the recovery names the whole sequence, in PROTECTED_CHANGE_BLOCKED's order, commit last.
        entries = after['recovery']
        self.assertEqual([(e['argv'][0], e['argv'][1]) for e in entries[1:]], [
            ('enforcement', 'propose-protected-change'), ('review', 'package'), ('review', 'record'),
            ('enforcement', 'approve-protected-change')])
        self.assertEqual(entries[-1]['kind'], 'human-decision')
        for entry, following in zip(entries[1:], [e['argv'] for e in entries[2:]] + [entries[0]['argv']]):
            self.assertEqual(entry['then'], following)
            self.assert_recovery({'recovery': [entry]})
        self.assertIn('commit', entries[-1]['note'].lower())

    def test_following_the_full_sequence_clears_preflight_and_the_verify_time_receipt(self):
        from workflow_lib.enforcement_live import protection_observations
        from workflow_lib.protected_changes import protected_content_hash, stamp_protected_dispositions
        from workflow_lib.protection_receipts import make_receipts
        from workflow_lib.reviews import prepare_review
        from workflow_lib.document_units import digest
        self.seed([declared('W1', 'R1', 'tests/test_a.py'), declared('W2', 'R2', 'tests/test_b.py'),
                   declared('W3', 'R3', 'tests/test_c.py')])
        self.cli('run', 'start', '--root', self.control, '--run-id', 'r1')
        inventory = {'paths': ['tests/test_a.py'], 'governing_digest': None}
        self.cli('enforcement', 'protect-inventory', '--root', self.control, '--operation-id', 'inventory', request={
            'run_id': 'r1', 'record': {'repo_id': 'app', 'inventory': inventory, 'authorization': {
                'approved': True, 'actor_id': 'fixture-user', 'reason': 'declared contract', 'governing_digest': None,
                'inventory_hash': digest(inventory)}}})

        def subject():
            return {**read_state(self.control)['data']['runs']['r1'], 'actors': {'implementer': 'implementer'}}

        def receipts():
            return make_receipts(subject(), protection_observations(subject()), live=False)
        # LF on every platform: Windows' default core.autocrlf would commit a CRLF file as LF.
        (self.repo / 'tests' / 'test_a.py').write_text('x = 4\n', newline='\n')
        self.cli('enforcement', 'propose-protected-change', '--root', self.control, '--operation-id', 'proposal',
                 request={'run_id': 'r1', 'record': {'repo_id': 'app'}})
        observation_hash = next(iter(subject()['protected_change_proposals']))
        self.cli('enforcement', 'approve-protected-change', '--root', self.control, '--operation-id', 'approval', request={
            'run_id': 'r1', 'record': {'repo_id': 'app', 'observation_hash': observation_hash, 'approved': True,
                                       'actor_id': 'fixture-user', 'reason': 'intended change',
                                       'provenance': {'kind': 'user-message', 'ref': 'fixture-message'}}})
        # The independent review of the proposed change (its record needs a native reviewer; recorded here as the reviewed state).
        head = subprocess.run(['git', 'rev-parse', 'HEAD'], cwd=self.repo, capture_output=True, text=True, check=True).stdout.strip()
        current = subject()
        package = prepare_review(current, 'item', {'app': {'location': str(self.repo), 'base': head, 'head': head}})
        package['package_hash'] = 'package-1'
        dispositions = [{'observation_hash': observation_hash, 'verdict': 'pass'}]
        reviewed = {**current, 'review_packages': {'package-1': package}, 'reviews': {'item': [{
            'actor_id': 'reviewer', 'invocation_ref': 'invocation-1', 'verdict': 'pass', 'package_hash': 'package-1',
            'protected_dispositions': dispositions,
            'protected_content_hashes': stamp_protected_dispositions(current, dispositions)}]}}
        git(self.repo, 'add', '-A')
        git(self.repo, 'commit', '-qm', 'commit the approved change last')
        self.assertEqual(self.cli('run', 'preflight', '--root', self.control, '--run-id', 'r1')['status'], 'ok')
        self.assertEqual(set(make_receipts(reviewed, protection_observations(reviewed), live=False)), {'app'})
        self.assertIn('protected_content_hash', make_receipts(reviewed, protection_observations(reviewed), live=False)['app'])
        with self.assertRaises(WorkflowError) as caught:  # a commit alone, without the review, is not enough at verify time
            receipts()
        self.assertEqual(caught.exception.code, 'PROTECTED_CHANGE_BLOCKED')
        self.assertEqual(protected_content_hash(protection_observations(reviewed)['app']),
                         protected_content_hash(protection_observations(reviewed)['app']))

    def test_configure_refuses_when_the_state_cannot_be_read(self):
        self.seed([declared('W1', 'R1', 'tests/test_a.py'), declared('W2', 'R2', 'tests/test_b.py'),
                   declared('W3', 'R3', 'tests/test_c.py')])
        self.cli('run', 'start', '--root', self.control, '--run-id', 'r1')
        tool = self.runner('good', stdout='ok\n')
        path = self.base / 'gates.json'
        path.write_text(json.dumps({'run_id': 'r1', 'actor_id': 'human', 'gates': {
            'a': {'repo_id': 'app', 'command': ['./tools/' + tool.name]}}}))
        (self.control / 'format.json').write_text('not json')  # the control state can no longer be read
        missing = self.control
        result = subprocess.run([sys.executable, str(ENTRY), 'harden', 'configure', '--root', str(missing), '--input', str(path)],
                                cwd=tempfile.gettempdir(), env=self.env, text=True, capture_output=True)
        self.assertNotEqual(result.returncode, 0)
        refused = json.loads(result.stdout)
        self.assertNotEqual(refused['error'], 'GATE_RUNNER_UNRESOLVED', refused)
        self.assertNotIn('problems', refused)


if __name__ == '__main__':
    unittest.main()
