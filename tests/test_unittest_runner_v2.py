"""Task 27c F2 (ruling AR2, option b): unittest IDs on every Python version and a v2 unittest runner example.

From Python 3.11 the verbose line holds the full test id in the parenthesis (`test_x (pkg.m.A.test_x) ... FAIL`), so the
verbose adapter doubled it. The shipped example runner emitted generic JSON with no failure_phase, so it could never prove
RED under enforcement. The v2 example marks a failure `test-assertion` only when the failing frame is the test method."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/workflow/scripts'))
from workflow_lib.evidence import _report  # noqa: E402
from workflow_lib.run_preflight import classify_report  # noqa: E402

RUNNER = ROOT / 'docs/examples/test_runner_v2.py'
TESTS = '''import unittest


def helper_check(value):
    assert value == 2


class InBody(unittest.TestCase):
    def test_passes(self):
        self.assertEqual(1, 1)

    def test_fails_in_body(self):
        self.assertEqual(1, 2)

    def test_errors(self):
        raise RuntimeError('boom')


class InSetUp(unittest.TestCase):
    def setUp(self):
        self.assertEqual('setup', 'broken')

    def test_never_runs(self):
        pass
'''


class VerboseIds(unittest.TestCase):
    def test_python_3_9_format(self):
        self.assertEqual(_report('test_x (pkg.m.A) ... FAIL', report_format='unittest'), {'pkg.m.A.test_x': 'failed'})
        self.assertEqual(_report('test_y (m.B) ... ok', report_format='unittest'), {'m.B.test_y': 'passed'})

    def test_python_3_11_format(self):
        self.assertEqual(_report('test_x (pkg.m.A.test_x) ... FAIL', report_format='unittest'), {'pkg.m.A.test_x': 'failed'})
        self.assertEqual(_report('test_y (m.B.test_y) ... ok\ntest_z (m.B.test_z) ... ERROR', report_format='unittest'),
                         {'m.B.test_y': 'passed', 'm.B.test_z': 'error'})

    def test_this_interpreter_matches_the_runner_ids(self):
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            (base / 'tests').mkdir()
            (base / 'tests' / 'test_sample.py').write_text('import unittest\nclass A(unittest.TestCase):\n'
                                                           '    def test_x(self):\n        self.assertTrue(False)\n')
            done = subprocess.run([sys.executable, '-B', '-m', 'unittest', '-v', 'tests.test_sample'], cwd=base,
                                  capture_output=True, text=True)
            self.assertEqual(_report(done.stdout, done.stderr, 'unittest'), {'tests.test_sample.A.test_x': 'failed'})


class RunnerV2(unittest.TestCase):
    def run_runner(self, *paths):
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            (base / 'tests').mkdir()
            (base / 'tests' / 'test_phases.py').write_text(TESTS)
            done = subprocess.run([sys.executable, '-B', str(RUNNER), *paths], cwd=base, capture_output=True, text=True)
        return done

    def test_runner_output_is_v2_with_phases(self):
        done = self.run_runner('tests/test_phases.py')
        self.assertEqual(done.returncode, 1, done.stderr)
        self.assertEqual(classify_report(done.stdout), 'v2')
        report = json.loads(done.stdout)
        rows = {row['id']: row for row in report['tests']}
        self.assertEqual(rows['tests.test_phases.InBody.test_passes']['outcome'], 'passed')
        body = rows['tests.test_phases.InBody.test_fails_in_body']
        self.assertEqual((body['outcome'], body['failure_phase']), ('failed', 'test-assertion'))
        setup = rows['tests.test_phases.InSetUp.test_never_runs']
        self.assertEqual(setup['outcome'], 'failed')
        self.assertNotEqual(setup['failure_phase'], 'test-assertion')
        error = rows['tests.test_phases.InBody.test_errors']
        self.assertEqual((error['outcome'], error['failure_phase']), ('error', 'setup-or-runtime'))

    def test_the_failing_phase_classifies_as_assertion_only_in_the_test_body(self):
        from workflow_lib.test_integrity import parse_test_evidence
        done = self.run_runner('tests/test_phases.py')
        parsed = parse_test_evidence(done.stdout, done.stderr, 'json')
        self.assertEqual(parsed['classification']['tests.test_phases.InBody.test_fails_in_body'], 'assertion')
        self.assertNotEqual(parsed['classification']['tests.test_phases.InSetUp.test_never_runs'], 'assertion')

    def test_runner_ids_equal_the_verbose_adapter_ids(self):
        # Round 1 M6: a plan's verification_target_ids hold under either runner.
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            (base / 'tests').mkdir()
            (base / 'tests' / 'test_phases.py').write_text(TESTS)
            v2 = subprocess.run([sys.executable, '-B', str(RUNNER), 'tests/test_phases.py'], cwd=base, capture_output=True, text=True)
            verbose = subprocess.run([sys.executable, '-B', '-m', 'unittest', '-v', 'tests.test_phases'], cwd=base,
                                     capture_output=True, text=True)
        ids = {row['id'] for row in json.loads(v2.stdout)['tests']}
        self.assertEqual(ids, set(_report(verbose.stdout, verbose.stderr, 'unittest')))
        self.assertIn('tests.test_phases.InBody.test_passes', ids)

    def test_the_build_guide_documents_the_v2_runner(self):
        guide = (ROOT / 'skills/build-work/GUIDE.md').read_text(encoding='utf-8')
        self.assertIn('test_runner_v2.py', guide)


if __name__ == '__main__':
    unittest.main()
