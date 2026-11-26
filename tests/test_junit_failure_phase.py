"""GATE-9 gap tests: exact per-case failure_phase values and guide contract."""
import json
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/workflow/scripts'))
from workflow_lib.test_integrity import parse_test_evidence


def phases(xml):
    return parse_test_evidence(xml, '', 'junit')['failure_phases']


class FailurePhaseTests(unittest.TestCase):
    def test_error_case_is_setup_or_runtime(self):
        self.assertEqual(phases('<testsuite><testcase name="t"><error>boom</error></testcase></testsuite>'),
                         {'t': 'setup-or-runtime'})

    def test_unclassified_failure_is_unknown(self):
        self.assertEqual(phases('<testsuite><testcase name="t"><failure>mismatch</failure></testcase></testsuite>'),
                         {'t': 'unknown'})

    def test_markers_are_case_sensitive(self):
        self.assertEqual(phases('<testsuite><testcase name="t"><failure>assertionerror</failure></testcase></testsuite>'),
                         {'t': 'unknown'})

    def test_assertion_failure_is_test_assertion(self):
        self.assertEqual(phases('<testsuite><testcase name="t"><failure type="AssertionError"/></testcase></testsuite>'),
                         {'t': 'test-assertion'})

    def test_shipped_definition_lists_the_spec_markers(self):
        data = json.loads((ROOT / 'definitions/junit-assertion-markers.json').read_text(encoding='utf-8'))
        self.assertEqual(data['assertion_markers'], ['AssertionError', 'AssertionFailedError', 'assert ',
                                                      'expect(', 'Expected', 'toBe', 'toEqual'])

    def test_build_work_guide_documents_markers_and_v2_contract(self):
        guide = (ROOT / 'skills/build-work/GUIDE.md').read_text(encoding='utf-8')
        for text in ('devflow-test-report-v2', 'junit_assertion_markers', 'junit-assertion-markers.json',
                     'AssertionError', 'AssertionFailedError', '`assert `', '`expect(`', '`Expected`',
                     '`toBe`', '`toEqual`', 'setup-or-runtime', 'unknown'):
            self.assertIn(text, guide)


if __name__ == '__main__':
    unittest.main()
