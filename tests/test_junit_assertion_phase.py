"""GATE-9: assertion-bearing JUnit reports substantiate real RED evidence."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/workflow/scripts'))
from workflow_lib.store import transact
from workflow_lib.protected_changes import snapshot_protected
from workflow_lib.review_policy import new_review_policy
from workflow_lib.test_integrity import parse_test_evidence


class HardeningTests(unittest.TestCase):
    def verify_junit(self, child, body):
        with tempfile.TemporaryDirectory() as temporary:
            repo = Path(temporary) / 'repo'
            repo.mkdir()
            control = Path(temporary) / 'control'
            subprocess.run(['git', 'init', '-q', str(repo)], check=True)
            (repo / 'value.txt').write_text('incorrect', encoding='utf-8')
            script = '''from pathlib import Path
import sys, traceback
from xml.etree.ElementTree import Element, SubElement, tostring
suite=Element('testsuite'); case=SubElement(suite,'testcase',{'classname':'fixture','name':'target'})
try:
    assert Path('value.txt').read_text() == 'approved'
except AssertionError:
    failure=SubElement(case, CHILD)
    failure.text=BODY if BODY is not None else traceback.format_exc()
print(tostring(suite,encoding='unicode'))
sys.exit(1)
'''.replace('CHILD', repr(child)).replace('BODY', repr(body))
            (repo / 'runner.py').write_text(script, encoding='utf-8')
            subprocess.run(['git', 'add', '.'], cwd=repo, check=True)
            subprocess.run(['git', '-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.test',
                            'commit', '-qm', 'JUnit fixture'], cwd=repo, check=True)
            inventory = {'paths': [], 'governing_digest': None}
            attempt = {'token': 'attempt', 'item_id': 'W1', 'state_version': 1, 'status': 'active'}
            run = {'id': 'run', 'status': 'active', 'state_version': 1,
                'enforcement': {'protocol': 'devflow.python-enforcement/v1', 'policy_version': 1},
                'review_policy': new_review_policy(),
                'repositories': {'repo': {'location': str(repo)}},
                'plan': {'spec_hash': 'approved-fixture', 'work_items': [{'id': 'W1', 'kind': 'code',
                    'repo_id': 'repo', 'requirement_ids': ['R1'], 'verification_inputs': ['runner.py'],
                    'verification_target_ids': ['fixture.target']}]},
                'items': {'W1': {'status': 'pending', 'attempts': [attempt]}}, 'active_attempt': attempt,
                'protected_inventories': {'repo': {'inventory': inventory, 'baseline': snapshot_protected(repo, inventory)}}}
            transact(control, 0, 'fixture', {'kind': 'fixture', 'payload': {
                'repositories': run['repositories'], 'runs': {'run': run}}})
            result = subprocess.run([sys.executable, '-B', str(ROOT / 'skills/workflow/scripts/run.py'),
                'build', 'verify', '--root', str(control), '--run-id', 'run', '--attempt-id', 'attempt',
                '--phase', 'red', '--argv-json', json.dumps([sys.executable, '-B', 'runner.py']),
                '--test-path', 'runner.py', '--target-id', 'fixture.target', '--report-format', 'junit',
                '--operation-id', 'junit-red'], capture_output=True, text=True, encoding='utf-8', check=False)
            self.assertTrue(result.stdout.strip(), result.stderr)
            return result, json.loads(result.stdout)

    def test_junit_assertion_substantiates_red(self):
        result, proof = self.verify_junit('failure', None)
        self.assertTrue(proof.get('passed'), proof)
        self.assertEqual(result.returncode, 0)
        self.assertEqual(proof['phase'], 'RED')
        self.assertEqual(proof['integrity']['classification']['fixture.target'], 'assertion')

    def test_error_only_never_substantiates_red(self):
        result, proof = self.verify_junit('error', 'AssertionError in setup')
        self.assertIsNot(proof.get('passed'), True, proof)
        self.assertNotIn('id', proof)
        parsed = parse_test_evidence('<testsuite><testcase name="t"><error>AssertionError</error></testcase></testsuite>', '', 'junit')
        self.assertEqual(parsed['classification']['t'], 'setup-or-runtime')

    def test_unclassified_failure_never_substantiates_red(self):
        result, proof = self.verify_junit('failure', 'comparison mismatch')
        self.assertIsNot(proof.get('passed'), True, proof)
        self.assertEqual(proof.get('error'), 'TEST_INTEGRITY_BLOCKED')

    def test_shipped_markers_match_type_message_and_body(self):
        markers = ['AssertionError', 'AssertionFailedError', 'assert ', 'expect(', 'Expected', 'toBe', 'toEqual']
        from xml.etree.ElementTree import Element, SubElement, tostring
        for marker in markers:
            for location in ('type', 'message', 'body'):
                suite = Element('testsuite'); case = SubElement(suite, 'testcase', {'name': 't'})
                failure = SubElement(case, 'failure')
                if location == 'body': failure.text = marker
                else: failure.set(location, marker)
                parsed = parse_test_evidence(tostring(suite, encoding='unicode'), '', 'junit')
                self.assertEqual(parsed['classification']['t'], 'assertion', (marker, location))

    def test_governing_documents_extend_markers_without_replacing_defaults(self):
        import base64
        receipt = {'files': {'repo:policy.json': {'path': 'policy.json', 'content_base64':
            base64.b64encode(json.dumps({'junit_assertion_markers': ['ProjectPredicate']}).encode()).decode()}}}
        for marker in ('ProjectPredicate', 'AssertionError'):
            parsed = parse_test_evidence('<testsuite><testcase name="t"><failure>' + marker + '</failure></testcase></testsuite>',
                                         '', 'junit', governing_receipt=receipt)
            self.assertEqual(parsed['classification']['t'], 'assertion')
            self.assertEqual(parsed['failure_phases']['t'], 'test-assertion')

    def test_error_takes_precedence_over_assertion_failure(self):
        parsed = parse_test_evidence('<testsuite><testcase name="t"><failure>AssertionError</failure><error>runtime</error></testcase></testsuite>', '', 'junit')
        self.assertEqual(parsed['classification']['t'], 'setup-or-runtime')

    def test_v2_json_path_unchanged(self):
        text = json.dumps({'schema': 'devflow-test-report-v2', 'tests': [
            {'id': 'assertion', 'outcome': 'failed', 'failure_phase': 'test-assertion'},
            {'id': 'setup', 'outcome': 'error', 'failure_phase': 'setup'},
            {'id': 'generic', 'outcome': 'failed'}]})
        parsed = parse_test_evidence(text, '', 'json')
        self.assertEqual(parsed['classification'], {'assertion': 'assertion', 'setup': 'setup', 'generic': 'unknown'})


if __name__ == '__main__':
    class RecordedResult(unittest.TextTestResult):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs); self.records = []
        def addSuccess(self, test):
            super().addSuccess(test)
            self.records.append({'id': test.id().replace('__main__.', 'test_junit_assertion_phase.'), 'outcome': 'passed'})
        def addFailure(self, test, err):
            super().addFailure(test, err)
            self.records.append({'id': test.id().replace('__main__.', 'test_junit_assertion_phase.'), 'outcome': 'failed', 'failure_phase': 'test-assertion'})
        def addError(self, test, err):
            super().addError(test, err)
            self.records.append({'id': test.id().replace('__main__.', 'test_junit_assertion_phase.'), 'outcome': 'error'})
    suite = unittest.defaultTestLoader.loadTestsFromName('test_junit_assertion_substantiates_red', HardeningTests)
    result = unittest.TextTestRunner(stream=sys.stderr, resultclass=RecordedResult).run(suite)
    print(json.dumps({'schema': 'devflow-test-report-v2', 'tests': result.records}))
    sys.exit(0 if result.wasSuccessful() else 1)
