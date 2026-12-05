"""Task 27i-1 review round 1: I1 (the contract-merge route uses the G2 option A coverage rule), M1 (the decision bypasses
compare targets), M2 (a retained RED without a runner record does not cover when the argv names a runner file), M3 (the
marker-clearing guard covers every fresh/passed False write, in workflow_lib and commands) and M5 (test_task27i modules
leave the scripts directory at sys.path[0])."""
import ast
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/workflow/scripts'))
sys.path.insert(1, str(ROOT / 'tests'))
from workflow_lib.store import WorkflowError, read_state, transact  # noqa: E402
import test_task27f_retained_red as retained  # noqa: E402
import test_task27i_red_coverage as coverage  # noqa: E402


class MergeCoverage(unittest.TestCase):
    """I1: the reviewer's probe. The only RED that failed the folded target is not valid under G2 option A."""

    def refused(self, change):
        subject, record, admission = coverage.ContractMerge.merged(self, in_place=False)
        change(subject)
        with self.assertRaises(WorkflowError) as caught:
            admission(subject, record)
        self.assertEqual((caught.exception.code, caught.exception.details.get('reason')),
                         ('IMPLEMENTATION_CONTRACT_BLOCKED', 'RED_EVIDENCE_DECISION_REQUIRED'))

    def test_a_stale_red_does_not_cover_a_fold(self):
        self.refused(lambda s: s['verification_proofs']['r1'].__setitem__('fresh', False))

    def test_a_red_whose_runner_changed_does_not_cover_a_fold(self):
        def change(s):
            s['verification_proofs']['r1']['runner'] = {'path': '/py', 'sha256': retained.A}
            s['verification_proofs']['g2']['runner'] = {'path': '/py', 'sha256': retained.B}
        self.refused(change)

    def test_a_red_whose_bound_file_changed_does_not_cover_a_fold(self):
        subject, record, admission = coverage.ContractMerge.merged(self, in_place=True)
        with self.assertRaises(WorkflowError) as caught:
            admission(subject, record)  # r1 failed t_empty, but tests/test_slug.py changed since
        self.assertEqual(caught.exception.details.get('reason'), 'RED_EVIDENCE_DECISION_REQUIRED')

    def test_without_a_green_or_red_in_hand_a_fold_needs_the_decision(self):
        def change(s):
            for pid in ('g1', 'g2', 'r2'):
                s['verification_proofs'].pop(pid)
        self.refused(change)


class BypassTargets(unittest.TestCase):
    """M1: a recorded decision bypasses the RED-time and package-time checks only for the same targets."""

    def test_a_decision_for_other_targets_does_not_let_a_red_through(self):
        case = coverage.RedTimeCoverage('test_a_first_red_covering_every_behavior_is_recorded')
        case.setUp()
        self.addCleanup(case.h.doCleanups)
        case.set_contract([('B1', ['test_target']), ('B2', ['test_neighbour'])], ['test_target', 'test_neighbour'])
        coverage.approve(case.h, 'B2', 'accept-without-red', ['some_other_target'])
        with self.assertRaises(WorkflowError) as caught:
            case.red(targets=('test_target', 'test_neighbour'))
        self.assertEqual(caught.exception.details.get('reason'), 'BEHAVIOR_RED_MISSING')

    def test_a_decision_for_other_targets_does_not_let_a_package_through(self):
        case = coverage.PackageGuard('test_the_package_refuses_an_uncovered_behavior')
        case.setUp()
        self.addCleanup(case.h.doCleanups)
        coverage.approve(case.h, 'B2', 'accept-without-red', ['some_other_target'])
        with self.assertRaises(WorkflowError) as caught:
            case.h.package(case.green['id'])
        self.assertEqual(caught.exception.details.get('reason'), 'RED_EVIDENCE_UNAVAILABLE')


class RetainedWithoutRunner(unittest.TestCase):
    """M2: the argv names run_tests.py, so a retained RED with no runner record cannot vouch for the runner."""

    def test_a_retained_red_without_a_runner_record_does_not_cover(self):
        case = coverage.RedTimeCoverage('test_a_first_red_covering_every_behavior_is_recorded')
        case.setUp()
        self.addCleanup(case.h.doCleanups)
        token = case.retry_with_new_failing_target()
        h = case.h
        state = read_state(h.root)
        run = state['data']['runs']['run-1']
        run['verification_proofs'][h.red['id']].pop('runner', None)
        transact(h.root, state['version'], 'no-runner', {'kind': 'fixture', 'payload': {'runs': {'run-1': run}}})
        with self.assertRaises(WorkflowError) as caught:
            case.red(token, ('test_target.py', 'test_digits.py'), ('test_target', 'test_digits'))
        self.assertEqual((caught.exception.details.get('reason'), caught.exception.details.get('behaviors')),
                         ('BEHAVIOR_RED_MISSING', ['B1']))


# M3: functions that write fresh/passed False only to build a new record, never to invalidate an existing review or proof.
CONSTRUCTIONS = {
    ('commands/build.py', '_dispatch'): 'a refused capture result',
    ('commands/harden.py', '_dispatch'): 'the gate result being returned (stale configuration)',
    ('commands/migrate.py', 'verify_pilot_command'): 'the pilot result being returned',
    ('workflow_lib/evidence.py', 'capture_evidence'): 'refused capture results',
    ('workflow_lib/gate_reports.py', 'parse_gate_report'): 'a parsed gate report',
    ('workflow_lib/hardening.py', 'failed_command'): 'a failed gate result',
    ('workflow_lib/hardening.py', 'verify_gate'): 'gate results',
    ('workflow_lib/parity_runner.py', 'verify_pilot'): 'a pilot result',
    ('workflow_lib/session_evidence.py', '_capture'): 'session capture results',
    ('workflow_lib/tool_execution.py', 'cached'): 'a replayed tool result',
    ('workflow_lib/verifiers.py', '_cases'): 'verifier results',
    ('workflow_lib/verifiers.py', '_policy'): 'verifier results',
    ('workflow_lib/verifiers.py', '_run'): 'verifier results',
    ('workflow_lib/verifiers.py', 'verify_eval_set'): 'verifier results',
    ('workflow_lib/verifiers.py', 'verify_iac_apply'): 'verifier results',
    ('workflow_lib/verifiers.py', 'verify_iac_plan'): 'verifier results',
}


def false_writes(path):
    """Functions of ``path`` that write fresh=False or passed=False in any form: a subscript assignment, an
    .update(...) keyword or dict, or a dict literal."""
    tree = ast.parse(path.read_text(encoding='utf-8'))
    found = set()
    for fn in [n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]:
        for node in ast.walk(fn):
            false = lambda v: isinstance(v, ast.Constant) and v.value is False  # noqa: E731
            hit = False
            if isinstance(node, ast.Assign) and false(node.value):
                hit = any(isinstance(t, ast.Subscript) and isinstance(t.slice, ast.Constant) and t.slice.value in ('fresh', 'passed')
                          for t in node.targets)
            elif isinstance(node, ast.Call) and getattr(node.func, 'attr', None) == 'update':
                hit = any(k.arg in ('fresh', 'passed') and false(k.value) for k in node.keywords) or any(
                    isinstance(a, ast.Dict) and any(isinstance(k, ast.Constant) and k.value in ('fresh', 'passed') and false(v)
                                                    for k, v in zip(a.keys, a.values)) for a in node.args)
            elif isinstance(node, ast.Dict):
                hit = any(isinstance(k, ast.Constant) and k.value in ('fresh', 'passed') and false(v) for k, v in zip(node.keys, node.values))
            if hit:
                found.add(fn.name)
    return found


class EveryFalseWriteClearsTheMarker(unittest.TestCase):
    def test_every_fresh_or_passed_false_write_clears_the_question_marker_or_is_a_listed_construction(self):
        scripts = ROOT / 'skills/workflow/scripts'
        missing = []
        for path in sorted(list((scripts / 'workflow_lib').glob('*.py')) + list((scripts / 'commands').glob('*.py'))):
            text = path.read_text(encoding='utf-8')
            tree = ast.parse(text)
            bodies = {n.name: ast.unparse(n) for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
            for name in sorted(false_writes(path)):
                key = (path.parent.name + '/' + path.name, name)
                if name == 'invalidate_question_evidence' or key in CONSTRUCTIONS:
                    continue
                if not any(marker in bodies[name] for marker in ('clear_question_staleness', 'invalidate_proof', 'question_stale')):
                    missing.append(key)
        self.assertEqual(missing, [])


class TestPathOrder(unittest.TestCase):
    """M5: importing a test_task27i module leaves skills/workflow/scripts at sys.path[0], so a protected test that hands
    sys.path[0] to its child processes (test_two_processes_cannot_double_claim) still finds workflow_lib."""

    def test_each_module_keeps_the_scripts_directory_first(self):
        scripts = str(ROOT / 'skills/workflow/scripts')
        for path in sorted((ROOT / 'tests').glob('test_task27i_*.py')):
            with self.subTest(path.name):
                code = ('import sys; sys.path.insert(0, %r); import %s; print(sys.path[0])' % (str(ROOT / 'tests'), path.stem))
                done = subprocess.run([sys.executable, '-B', '-c', code], capture_output=True, text=True, cwd=str(ROOT / 'tests'),
                                      timeout=120)
                self.assertEqual(done.stdout.strip().splitlines()[-1:], [scripts], done.stderr[-2000:])


if __name__ == '__main__':
    unittest.main()
