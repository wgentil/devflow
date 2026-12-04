"""Task 27h item 10 (W7-F3, M4-F1; user decision: keep the spec).

CONTEXT_BUDGET_EXCEEDED and NATIVE_CONTEXT_OVERFLOW offered only a committed settings change. Like
NATIVE_PROMPT_OVER_LIMIT (_prompt_over_limit), they now offer the person's run-scoped limit-override approval and
`run set-limit` first, then the committed settings change, noting it is reviewed as an ordinary commit. The overflow
recovery also says the host's own task prompt can be shortened, and names the limit that was exceeded. Scoring and
settings enforcement are unchanged."""
import json
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/workflow/scripts'))
sys.path.insert(0, str(ROOT / 'tests'))
import run as devflow_run  # noqa: E402
from test_refusal_recovery import assert_entry_parses  # noqa: E402
from workflow_lib.limits import brief_limit_fields  # noqa: E402
from workflow_lib.recovery import attach  # noqa: E402

DISPATCH = ['review', 'dispatch', '--root', '/c', '--run-id', 'run', '--input', 'd.json', '--operation-id', 'dispatch-acceptance-3']
CTX = {'root': '/c', 'run_id': 'run', 'argv': DISPATCH}


def parses(case, entries):
    for entry in entries:
        assert_entry_parses(case, entry)
        for argv in (entry.get('argv'), entry.get('then')):
            if argv:
                devflow_run.build_parser().parse_args(argv)


class ApprovalFirst(unittest.TestCase):
    def check(self, code, details):
        recovery = attach(code, details, CTX)['recovery']
        kinds = [(entry['kind'], entry.get('decision')) for entry in recovery]
        self.assertEqual(kinds[0], ('human-decision', 'limit-override-approval'), kinds)
        self.assertEqual(recovery[1]['argv'][:2], ['run', 'set-limit'])
        self.assertIn('context.brief_max_bytes', recovery[1]['argv'])
        settings = [entry for entry in recovery if entry['kind'] == 'settings-change']
        self.assertEqual(len(settings), 1)
        self.assertIs(recovery[-1], settings[0])
        self.assertIn('ordinary commit', settings[0]['note'])
        parses(self, recovery)
        return recovery

    def test_context_budget_exceeded(self):
        self.check('CONTEXT_BUDGET_EXCEEDED', brief_limit_fields(65536, 70263, data=None, run={}))

    def test_native_context_overflow_also_says_shorten_the_prompt(self):
        details = {**brief_limit_fields(65536, 65659, data=None, run={}), 'known_text_bytes': 65000, 'max_bytes': 65536}
        recovery = self.check('NATIVE_CONTEXT_OVERFLOW', details)
        text = json.dumps(recovery)
        self.assertIn('shorten', text.lower())
        self.assertIn('123', text)  # 65659 - 65536 bytes over context.brief_max_bytes
        self.assertIn('context.brief_max_bytes', recovery[0]['note'])

    def test_scoring_is_unchanged(self):
        from workflow_lib.stop_taxonomy import classify_stop
        for code in ('CONTEXT_BUDGET_EXCEEDED', 'NATIVE_CONTEXT_OVERFLOW'):
            stop = {'run_id': 'run', 'argv': DISPATCH, 'reason_code': code, 'result': 'error',
                    'recovery': attach(code, brief_limit_fields(65536, 70263, data=None, run={}), CTX)['recovery']}
            rerun = {'run_id': 'run', 'argv': DISPATCH, 'result': 'ok', 'operation_id': 'x'}
            self.assertEqual(classify_stop(stop, [rerun])['class'], 'agent-recovered', code)
            self.assertEqual(classify_stop(stop, [])['defect_kind'], 'fixed-limit', code)

    def test_without_a_run_the_setting_only(self):
        recovery = attach('CONTEXT_BUDGET_EXCEEDED', brief_limit_fields(65536, 70263, data=None, run={}),
                          {'root': '/c'})['recovery']
        self.assertEqual([entry['kind'] for entry in recovery], ['settings-change'])


if __name__ == '__main__':
    unittest.main()
