"""Task 27h round 1, C1: the route the limit recoveries list first (the person's run-scoped limit-override approval,
`run set-limit`, then the rerun) scores as that human approval, not as a fixed-limit defect. The committed-setting route
(rerun only) stays agent-recovered, and a stop nobody recovered stays fixed-limit. An approval for another limit does not
count."""
import json
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/workflow/scripts'))
from workflow_lib.limits import brief_limit_fields  # noqa: E402
from workflow_lib.recovery import attach  # noqa: E402
from workflow_lib.stop_taxonomy import classify_stop  # noqa: E402

DISPATCH = ['review', 'dispatch', '--root', '/c', '--run-id', 'run', '--input', 'd.json', '--operation-id', 'dispatch-3']


class Scoring(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)

    def stop(self, code):
        details = {**brief_limit_fields(65536, 70263, data=None, run={}), 'known_text_bytes': 1, 'max_bytes': 65536}
        recovery = attach(code, details, {'root': '/c', 'run_id': 'run', 'argv': DISPATCH})['recovery']
        return {'run_id': 'run', 'argv': DISPATCH, 'reason_code': code, 'result': 'error', 'operation_id': 'dispatch-3',
                'recovery': recovery}

    def approve(self, limit):
        path = self.base / ('approval-' + limit + '.json')
        path.write_text(json.dumps({'kind': 'limit-override', 'subject': {'run_id': 'run', 'limit': limit, 'value': 70263},
                                    'actor_id': 'person', 'provenance': {'kind': 'user-message', 'ref': 'm'}}))
        return {'run_id': 'run', 'result': 'ok', 'operation_id': 'approve-' + limit,
                'argv': ['run', 'approve', '--root', '/c', '--run-id', 'run', '--input', str(path)]}

    def set_limit(self, limit):
        return {'run_id': 'run', 'result': 'ok', 'operation_id': 'set-' + limit,
                'argv': ['run', 'set-limit', '--root', '/c', '--run-id', 'run', '--limit', limit, '--value', '70263',
                         '--operation-id', 'set-' + limit]}

    def rerun(self):
        return {'run_id': 'run', 'result': 'ok', 'operation_id': 'dispatch-4', 'argv': DISPATCH[:-1] + ['dispatch-4']}

    def test_the_three_routes_for_both_codes(self):
        for code in ('CONTEXT_BUDGET_EXCEEDED', 'NATIVE_CONTEXT_OVERFLOW'):
            with self.subTest(code=code):
                human = classify_stop(self.stop(code), [self.approve('context.brief_max_bytes'),
                                                        self.set_limit('context.brief_max_bytes'), self.rerun()])
                self.assertEqual((human['class'], human.get('decision')), ('human-approval', 'limit-override-approval'))
                self.assertEqual(classify_stop(self.stop(code), [self.rerun()])['class'], 'agent-recovered')
                self.assertEqual(classify_stop(self.stop(code), [])['defect_kind'], 'fixed-limit')

    def test_an_approval_for_another_limit_does_not_count(self):
        for code in ('CONTEXT_BUDGET_EXCEEDED', 'NATIVE_CONTEXT_OVERFLOW'):
            with self.subTest(code=code):
                other = classify_stop(self.stop(code), [self.approve('review.reviewer_prompt_max_bytes'),
                                                        self.set_limit('review.reviewer_prompt_max_bytes'), self.rerun()])
                self.assertNotEqual(other['class'], 'human-approval')

    def test_a_set_limit_alone_is_the_human_route(self):
        verdict = classify_stop(self.stop('CONTEXT_BUDGET_EXCEEDED'), [self.set_limit('context.brief_max_bytes'), self.rerun()])
        self.assertEqual(verdict.get('decision'), 'limit-override-approval')


if __name__ == '__main__':
    unittest.main()
