"""GATE-9: retained failed-GREEN reports keep approved marker context."""
import json
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/workflow/scripts'))
sys.path.insert(0, str(ROOT / 'tests'))
import test_evidence as fixtures
import test_junit_assertion_phase as original
import test_junit_review_regressions as corrections
from workflow_lib.store import read_state, transact
from workflow_lib.protected_changes import snapshot_protected
from workflow_lib.enforcement_live import source_observation
from workflow_lib.evidence import capture_evidence
from workflow_lib.review_driver import Subject, _verification_failure


class OrchestrationRegressionTests(unittest.TestCase):
    def test_retained_failure_uses_approved_governing_markers(self):
        fixture = fixtures.EvidenceTests(); fixture.setUp(); self.addCleanup(fixture.tearDown)
        script = """import sys
from xml.etree.ElementTree import Element, SubElement, tostring
suite=Element('testsuite');case=SubElement(suite,'testcase',{'name':'test_target'})
try:
    assert 1 == 2
except AssertionError:
    SubElement(case,'failure').text='ProjectPredicate'
print(tostring(suite,encoding='unicode'))
sys.exit(1)
"""
        (fixture.repo / 'test_target.py').write_text(script, encoding='utf-8')
        state = read_state(fixture.root); run = state['data']['runs']['run-1']
        run.update(enforcement={'protocol': 'devflow.python-enforcement/v1', 'policy_version': 1},
                   status='active', repositories=state['data']['repositories'])
        run['items']['W1']['attempts'] = [dict(run['active_attempt'])]
        run['plan']['spec_hash'] = 'fixture-approved-spec'
        run['plan']['work_items'][0].update(verification_inputs=['test_target.py'],
            verification_target_ids=['test_target'], requirement_ids=['R1'])
        inventory = {'paths': ['test_target.py'], 'governing_digest': 'fixture-governing'}
        run['governing_digest'] = 'fixture-governing'
        run['protected_inventories'] = {'repo-1': {'inventory': inventory, 'baseline': snapshot_protected(fixture.repo, inventory)}}
        observation = source_observation(run)
        run.update(source_identity=observation['source_identity'], source_observation=observation)
        transact(fixture.root, state['version'], 'enforce', {'kind': 'fixture', 'payload': {
            'runs': {'run-1': run}, 'governing_input_receipt': corrections.receipt('policy.json')}})
        result = capture_evidence(fixture.root, 'run-1', 'attempt-1', 'GREEN',
            [sys.executable, '-B', 'test_target.py'], ['test_target.py'], ['test_target'], 10,
            report_format='junit', operation_id='failed-green')
        self.assertFalse(result['passed'])
        failures = read_state(fixture.root)['data']['runs']['run-1']['verification_failures']
        identifier = next(iter(failures))
        retained = _verification_failure(Subject(fixture.root, {'run_id': 'run-1'}), identifier)
        self.assertIsNotNone(retained, 'A genuine retained assertion failure must remain available to orchestration.')
        self.assertEqual(retained['integrity']['classification']['test_target'], 'assertion')


if __name__ == '__main__':
    class RecordedResult(unittest.TextTestResult):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs); self.records = []
        def addSuccess(self, test):
            super().addSuccess(test)
            self.records.append({'id': test.id().replace('__main__.', 'test_junit_orchestration_phase.'), 'outcome': 'passed'})
        def addFailure(self, test, err):
            super().addFailure(test, err)
            self.records.append({'id': test.id().replace('__main__.', 'test_junit_orchestration_phase.'), 'outcome': 'failed', 'failure_phase': 'test-assertion'})
        def addError(self, test, err):
            super().addError(test, err)
            self.records.append({'id': test.id().replace('__main__.', 'test_junit_orchestration_phase.'), 'outcome': 'error'})
    suite = unittest.TestSuite([unittest.defaultTestLoader.loadTestsFromName('test_junit_assertion_substantiates_red', original.HardeningTests),
        unittest.defaultTestLoader.loadTestsFromTestCase(corrections.ReviewRegressionTests),
        unittest.defaultTestLoader.loadTestsFromTestCase(OrchestrationRegressionTests)])
    result = unittest.TextTestRunner(stream=sys.stderr, resultclass=RecordedResult).run(suite)
    print(json.dumps({'schema': 'devflow-test-report-v2', 'tests': result.records}))
    sys.exit(0 if result.wasSuccessful() else 1)
