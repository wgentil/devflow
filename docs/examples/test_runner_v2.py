"""Run unittest cases and emit a devflow-test-report-v2 report on stdout, so RED can prove an assertion failure.

Usage from the application root: `python3 -B test_runner_v2.py tests/test_feature.py [...]` (each named test file is
loaded as its module path from the root, so ids match `python -m unittest -v`; with none, `tests/` is discovered). A failed row carries `failure_phase`:

- `test-assertion` only when the assertion failed in the test method itself (the innermost frame outside unittest is the
  test method). An assertion in `setUp`, `tearDown` or a helper the method calls is `setup-or-runtime`, so it can never
  pass for a RED of the behaviour under test.
- `setup-or-runtime` for every error (an exception that is not an assertion failure), import or loader failure.
"""
import json
import sys
import unittest
from pathlib import Path


def _failing_frame_is_test_method(test, err):
    method = getattr(test, getattr(test, '_testMethodName', ''), None)
    code = getattr(getattr(method, '__func__', method), '__code__', None)
    tb, last = err[2], None
    while tb is not None:
        if not tb.tb_frame.f_globals.get('__unittest'):  # unittest marks its own modules
            last = tb.tb_frame.f_code
        tb = tb.tb_next
    return code is not None and last is code


class RecordedResult(unittest.TextTestResult):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.records = []

    def addSuccess(self, test):
        super().addSuccess(test)
        self.records.append({'id': test.id(), 'outcome': 'passed'})

    def addFailure(self, test, err):
        super().addFailure(test, err)
        phase = 'test-assertion' if _failing_frame_is_test_method(test, err) else 'setup-or-runtime'
        self.records.append({'id': test.id(), 'outcome': 'failed', 'failure_phase': phase})

    def addError(self, test, err):
        super().addError(test, err)
        self.records.append({'id': test.id(), 'outcome': 'error', 'failure_phase': 'setup-or-runtime'})

    def addSkip(self, test, reason):
        super().addSkip(test, reason)
        self.records.append({'id': test.id(), 'outcome': 'skipped'})


def load(paths):
    """Each named test file is loaded as a module path relative to the application root (tests/test_x.py is
    tests.test_x), so the test ids are the ones `python -m unittest -v tests.test_x` prints on Python 3.11+."""
    loader = unittest.defaultTestLoader
    if not paths:
        try:
            return loader.discover('tests', top_level_dir='.')
        except ImportError:  # tests/ is not importable from the root
            return loader.discover('tests')
    suite = unittest.TestSuite()
    for name in paths:
        module = '.'.join(Path(name).with_suffix('').parts)
        suite.addTests(loader.loadTestsFromName(module))
    return suite


if __name__ == '__main__':
    sys.path.insert(0, str(Path.cwd()))
    suite = load(sys.argv[1:])
    result = unittest.TextTestRunner(stream=sys.stderr, resultclass=RecordedResult).run(suite)
    print(json.dumps({'schema': 'devflow-test-report-v2', 'tests': result.records}))
    sys.exit(0 if result.wasSuccessful() else 1)
