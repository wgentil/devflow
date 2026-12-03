"""Task 27e M1-F3: a hook result the adapter delivers without blocking is recorded as an advisory, never as a stop.

multi-item1 stops.jsonl lines 1-2: a SessionStart and a UserPromptSubmit evaluation on a run with a plan but no current
implementation contract returned ACTION_BLOCKED / REQUIRED_EVIDENCE_MISSING. SessionStart always exits 0, and on a prompt
an evidence-only action refusal is an advisory (additionalContext, exit 0). Ruling AV2: a result the adapter delivers as
a block (TaskCompleted, or a prompt refusal that is not an advisory) is still a stop."""
import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/workflow/scripts'))
from workflow_lib import host_hook  # noqa: E402
from workflow_lib.stop_taxonomy import _is_stop  # noqa: E402

CONTRACT_MISSING = {'status': 'block', 'reason_code': 'ACTION_BLOCKED', 'reason_codes': ['REQUIRED_EVIDENCE_MISSING'],
                    'message': 'REQUIRED_EVIDENCE_MISSING: contract:IMPLEMENTATION_CONTRACT_MISSING_OR_STALE',
                    'blocker_ids': ['contract:IMPLEMENTATION_CONTRACT_MISSING_OR_STALE']}
AUTHORITY = {'status': 'block', 'reason_code': 'HUMAN_APPROVAL_REQUIRED', 'message': 'a person must approve'}


class HookRecording(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / 'control'
        self.root.mkdir()

    def evaluate(self, event, decision):
        def fake(project_dir, session_id, event_name, task_id, notes):
            notes['context'].update(root=str(self.root), run_id='multi-item1', binding_id='claude-implementer-913a9640')
            return dict(decision)
        with patch.object(host_hook, '_evaluate', fake):
            return host_hook.evaluate('/project', 's1', event, 'task' if event == 'TaskCompleted' else None)

    def rows(self):
        path = self.root / 'stops.jsonl'
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []

    def test_session_start_and_prompt_advisories_are_not_stops(self):
        for event in ('SessionStart', 'UserPromptSubmit'):
            with self.subTest(event=event):
                before = len(self.rows())
                result = self.evaluate(event, CONTRACT_MISSING)
                self.assertEqual(result['status'], 'block', 'the decision itself is unchanged')
                new = self.rows()[before:]
                self.assertEqual(len(new), 1, new)
                self.assertEqual(new[0]['kind'], 'advisory')
                self.assertEqual(new[0]['event'], event)
                self.assertEqual(new[0]['reason_code'], 'ACTION_BLOCKED')
                self.assertFalse(_is_stop(new[0]))

    def test_a_real_hook_block_is_still_a_stop(self):
        cases = [('TaskCompleted', CONTRACT_MISSING), ('UserPromptSubmit', AUTHORITY), ('TaskCompleted', AUTHORITY)]
        for event, decision in cases:
            with self.subTest(event=event, code=decision['reason_code']):
                before = len(self.rows())
                self.evaluate(event, decision)
                new = self.rows()[before:]
                self.assertEqual(len(new), 1, new)
                self.assertNotEqual(new[0].get('kind'), 'advisory')
                self.assertEqual(new[0]['event'], event)
                self.assertTrue(_is_stop(new[0]))

    def test_the_adapter_and_the_recording_share_one_advisory_rule(self):
        spec = importlib.util.spec_from_file_location('m1f3_adapter', ROOT / 'adapters/claude-code/hook.py')
        adapter = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(adapter)
        from workflow_lib import hook_delivery
        self.assertIs(adapter.prompt_advisory, hook_delivery.prompt_advisory)
        self.assertIs(adapter.PROMPT_STATE_ADVISORIES, hook_delivery.PROMPT_STATE_ADVISORIES)
        self.assertIs(adapter.ADVISORY_PROMPT_REASONS, hook_delivery.ADVISORY_PROMPT_REASONS)
        self.assertFalse(hook_delivery.delivered_as_block('SessionStart', CONTRACT_MISSING))
        self.assertFalse(hook_delivery.delivered_as_block('UserPromptSubmit', CONTRACT_MISSING))
        self.assertTrue(hook_delivery.delivered_as_block('UserPromptSubmit', AUTHORITY))
        self.assertTrue(hook_delivery.delivered_as_block('TaskCompleted', CONTRACT_MISSING))
        self.assertTrue(hook_delivery.delivered_as_block(None, CONTRACT_MISSING), 'an unknown event fails closed')


if __name__ == '__main__':
    unittest.main()
