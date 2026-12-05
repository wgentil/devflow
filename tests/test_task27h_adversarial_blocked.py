"""Task 27h item 7 (ADVERSARIAL_REVIEW_BLOCKED, W7 dispatch-acceptance-1 and M4 dispatch-rev-W2-test-final).

The block is intended (prose around the JSON is not a report, and stays refused). Its recovery redispatches under a new
invocation id, then `review record`; the hosts did exactly that, yet the stop was classed late-prerequisite because a
dispatch row carries its perspective in --input, never on the row. The dispatch input's package_hash and perspective
(from the input, else from the reviewer binding it names) now match the record. Acceptance prompts also get the "only
the raw JSON" rule."""
import json
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/workflow/scripts'))
from workflow_lib.recovery import attach  # noqa: E402
from workflow_lib.stop_taxonomy import _with_attach_scope, classify_stop  # noqa: E402

RUN = 'run'


class Classification(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)

    def dispatch(self, op, package, perspective=None, *, binding=None, reason=None):
        body = {'run_id': RUN, 'invocation_id': 'inv-' + op}
        if binding:
            body['binding_id'] = binding
        else:
            body.update(role='acceptance' if perspective is None else 'item', package_hash=package,
                        **({'perspective': perspective} if perspective else {}))
        path = self.base / (op + '.json')
        path.write_text(json.dumps(body))
        argv = ['review', 'dispatch', '--root', '/c', '--run-id', RUN, '--input', str(path), '--operation-id', op]
        row = {'source': 'cli', 'run_id': RUN, 'operation_id': op, 'argv': argv, 'result': 'ok' if reason is None else 'error'}
        if reason:
            details = {'package_hash': package, 'reason': reason, 'perspective': perspective, 'invocation_id': 'inv-' + op}
            row.update(reason_code='ADVERSARIAL_REVIEW_BLOCKED',
                       recovery=attach('ADVERSARIAL_REVIEW_BLOCKED', details, {'root': '/c', 'run_id': RUN, 'argv': argv})['recovery'])
        return row

    def record(self, op, package, perspective=None):
        row = {'source': 'cli', 'run_id': RUN, 'operation_id': op, 'result': 'ok',
               'argv': ['review', 'record', '--root', '/c', '--run-id', RUN, '--package-hash', package, '--actor-id', 'r',
                        '--invocation-ref', 'ref', '--model-invocation-id', 'inv-x', '--report-from-receipt',
                        '--tool-available', '--operation-id', op]}
        if perspective:
            row['perspective'] = perspective
        return row

    def classify(self, rows, bindings=None):
        rows = _with_attach_scope(rows, bindings or {})
        return classify_stop(rows[0], rows[1:], [])

    def test_acceptance_redispatch_then_record_is_agent_recovered(self):
        verdict = self.classify([self.dispatch('dispatch-acceptance-1', 'P', reason='OUTPUT_NOT_REPORT'),
                                 self.dispatch('dispatch-acceptance-2', 'P'), self.record('record-acceptance-2', 'P')])
        self.assertEqual(verdict['class'], 'agent-recovered', verdict)
        self.assertEqual(verdict['resolved_by']['operation_id'], 'record-acceptance-2')

    def test_item_perspective_resolves_only_by_its_own_package(self):
        rows = [self.dispatch('dispatch-rev-W2-test-final', 'P2', 'test', reason='OUTPUT_NOT_REPORT'),
                self.dispatch('dispatch-rev-W2-test-final2', 'P2', 'test'),
                self.record('record-rev-W3-test-final', 'P3', 'test'), self.record('record-rev-W2-test-final2', 'P2', 'test')]
        verdict = self.classify(rows)
        self.assertEqual(verdict['class'], 'agent-recovered', verdict)
        self.assertEqual(verdict['resolved_by']['operation_id'], 'record-rev-W2-test-final2')

    def test_a_record_of_another_package_does_not_resolve_it(self):
        rows = [self.dispatch('dispatch-rev-W2-test-final', 'P2', 'test', reason='OUTPUT_NOT_REPORT'),
                self.record('record-rev-W3-test-final', 'P3', 'test')]
        self.assertNotEqual(self.classify(rows)['class'], 'agent-recovered')

    def test_the_binding_named_by_the_input_supplies_the_scope(self):
        bindings = {'review-W2-test': {'binding_id': 'review-W2-test', 'run_id': RUN, 'package_hash': 'P2',
                                       'perspective': 'test', 'role': 'item-reviewer'}}
        rows = [self.dispatch('d1', 'P2', 'test', binding='review-W2-test', reason='OUTPUT_NOT_REPORT'),
                self.record('r1', 'P2', 'test')]
        self.assertEqual(self.classify(rows, bindings)['class'], 'agent-recovered')


class AcceptancePromptRule(unittest.TestCase):
    def test_the_acceptance_prompt_carries_the_raw_json_rule(self):
        from workflow_lib.adversarial_reviews import RAW_JSON_RULE
        # Task 27i-3: the acceptance rules moved into _reviewer_task, after DevFlow's fixed acceptance brief.
        from workflow_lib.native_runtime import _reviewer_task
        self.assertTrue(_reviewer_task('Fixed brief.', False, True).endswith(RAW_JSON_RULE))
        self.assertIn('Return only the raw JSON', RAW_JSON_RULE)


if __name__ == '__main__':
    unittest.main()
