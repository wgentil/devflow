"""CODE-1-TEST-001: the CI undefined-name checker rejects undefined names and undefined locals and accepts clean input.

The checker runs as a real subprocess with the pinned development tool (pyflakes==3.4.0), exactly as CI invokes it.
"""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
CHECKER = ROOT / 'scripts' / 'check_undefined_names.py'


class UndefinedNameCheckerTests(unittest.TestCase):
    def check(self, source):
        with tempfile.TemporaryDirectory() as temporary:
            fixture = Path(temporary) / 'fixture.py'
            fixture.write_text(source, encoding='utf-8')
            result = subprocess.run([sys.executable, '-B', str(CHECKER), str(fixture)],
                                    capture_output=True, text=True, encoding='utf-8', check=False)
        return result, str(fixture)

    def test_rejects_undefined_name(self):
        result, fixture = self.check('def run():\n    return missing_name\n')
        self.assertEqual(result.returncode, 1, (result.stdout, result.stderr))
        self.assertIn(fixture, result.stdout)
        self.assertIn("undefined name 'missing_name'", result.stdout)

    def test_rejects_undefined_local(self):
        result, fixture = self.check('value = 1\n\n\ndef run():\n    print(value)\n    value = 2\n    return value\n')
        self.assertEqual(result.returncode, 1, (result.stdout, result.stderr))
        self.assertIn(fixture, result.stdout)
        self.assertIn("local variable 'value'", result.stdout)
        self.assertIn('referenced before assignment', result.stdout)

    def test_clean_input_passes(self):
        result, _ = self.check('import os\n\n\ndef run():\n    value = os.sep\n    return value\n')
        self.assertEqual(result.returncode, 0, (result.stdout, result.stderr))
        self.assertEqual(result.stdout, '')
        self.assertEqual(result.stderr, '')

    def test_ci_installs_pinned_pyflakes_before_checker(self):
        # Every CI job that runs the checker, or the complete suite that executes these
        # tests, must install the pinned tool in an earlier step of the same job.
        pin = 'pip install pyflakes==3.4.0'
        checked = []
        for workflow in sorted((ROOT / '.github' / 'workflows').glob('*.yml')):
            job = None
            installed = False
            block = None  # indentation of an open `run: |` step key
            for line in workflow.read_text(encoding='utf-8').splitlines():
                indent = len(line) - len(line.lstrip(' '))
                text = line.strip()
                if block is not None and text and indent <= block:
                    block = None
                if indent == 2 and text.endswith(':') and not text.startswith('#'):
                    job, installed, block = text[:-1], False, None
                    continue
                if text.startswith('- '):
                    text, indent = text[2:], indent + 2
                if block is not None:
                    command = text  # a line of a multi-line run script
                elif text.startswith('run:'):
                    command = text[4:].strip()
                    if command in ('|', '>'):
                        block, command = indent, ''
                else:
                    continue  # names, comments and other keys never count
                command = command.split(' #', 1)[0] if not command.startswith('#') else ''
                if pin in command:
                    installed = True
                needs_tool = ('check_undefined_names.py' in command
                              or ('run_platform_tests.py' in command and '--pattern' not in command))
                if job is not None and needs_tool:
                    checked.append((workflow.name, job))
                    self.assertTrue(installed, workflow.name + ' job ' + job + ' runs without ' + pin)
        self.assertIn(('platform-tests.yml', 'undefined-names'), checked)
        self.assertIn(('platform-tests.yml', 'python'), checked)


if __name__ == '__main__':
    class RecordedResult(unittest.TextTestResult):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self.records = []

        def addSuccess(self, test):
            super().addSuccess(test)
            self.records.append({'id': test.id().replace('__main__.', 'test_undefined_name_checker.'), 'outcome': 'passed'})

        def addFailure(self, test, err):
            super().addFailure(test, err)
            self.records.append({'id': test.id().replace('__main__.', 'test_undefined_name_checker.'), 'outcome': 'failed', 'failure_phase': 'test-assertion'})

        def addError(self, test, err):
            super().addError(test, err)
            self.records.append({'id': test.id().replace('__main__.', 'test_undefined_name_checker.'), 'outcome': 'error'})

    result = unittest.TextTestRunner(stream=sys.stderr, resultclass=RecordedResult).run(
        unittest.defaultTestLoader.loadTestsFromTestCase(UndefinedNameCheckerTests))
    print(json.dumps({'schema': 'devflow-test-report-v2', 'tests': result.records}))
    sys.exit(0 if result.wasSuccessful() else 1)
