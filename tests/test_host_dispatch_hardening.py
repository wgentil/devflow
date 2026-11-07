"""CODE-1: malformed delegation must fail through the public JSON protocol."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class HardeningTests(unittest.TestCase):
    def test_invalid_delegation_returns_structured_error(self):
        with tempfile.TemporaryDirectory() as temporary:
            request = Path(temporary) / 'request.json'
            request.write_text('[]', encoding='utf-8')
            result = subprocess.run(
                [sys.executable, '-B', str(ROOT / 'skills/workflow/scripts/run.py'),
                 'host', 'delegation-prepare', '--root', temporary, '--file', str(request)],
                capture_output=True, text=True, encoding='utf-8', check=False)
            self.assertEqual(result.returncode, 2, result.stderr)
            self.assertTrue(result.stdout.strip(), 'Missing structured error; stderr: ' + result.stderr)
            self.assertEqual(json.loads(result.stdout)['error'], 'NATIVE_INPUT_REQUIRED')
            self.assertNotIn('Traceback', result.stderr)

    def test_ci_rejects_undefined_names(self):
        workflow = (ROOT / '.github/workflows/platform-tests.yml').read_text(encoding='utf-8')
        self.assertIn('check_undefined_names.py', workflow)


if __name__ == '__main__':
    class RecordedResult(unittest.TextTestResult):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self.records = []

        def addSuccess(self, test):
            super().addSuccess(test)
            self.records.append({'id': test.id().replace('__main__.', 'test_host_dispatch_hardening.'), 'outcome': 'passed'})

        def addFailure(self, test, err):
            super().addFailure(test, err)
            self.records.append({'id': test.id().replace('__main__.', 'test_host_dispatch_hardening.'), 'outcome': 'failed', 'failure_phase': 'test-assertion'})

        def addError(self, test, err):
            super().addError(test, err)
            self.records.append({'id': test.id().replace('__main__.', 'test_host_dispatch_hardening.'), 'outcome': 'error'})

    result = unittest.TextTestRunner(stream=sys.stderr, resultclass=RecordedResult).run(unittest.defaultTestLoader.loadTestsFromName('test_invalid_delegation_returns_structured_error', HardeningTests))
    print(json.dumps({'schema': 'devflow-test-report-v2', 'tests': result.records}))
    sys.exit(0 if result.wasSuccessful() else 1)
