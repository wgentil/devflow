"""Task 27f G7 (ruling AX8). multi-item2 and codex1 attached the implementer without `declared_model` (the attach example
and CLI reference left it out), and once attached it could not be added, so reviewer proposals read the implementer
model as unknown. `declared_model` may now be added once, on a refresh or resume, while the binding has none; it is
never changed. The declared-vs-observed check is unchanged."""
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/workflow/scripts'))
sys.path.insert(0, str(ROOT / 'tests'))
from test_hosts import attachment, host_state  # noqa: E402
from workflow_lib.hosts import apply_host_event  # noqa: E402
from workflow_lib.store import WorkflowError  # noqa: E402


class AddOnce(unittest.TestCase):
    def test_a_refresh_adds_a_missing_declaration_once_and_never_changes_it(self):
        state = host_state()
        record = apply_host_event(state, 'attach', attachment())
        self.assertNotIn('declared_model', record)
        added = apply_host_event(state, 'attach', attachment(declared_model='gpt-6.2-sol', refresh=True,
                                                             revision=record['revision']))
        self.assertEqual(added['declared_model'], 'gpt-6.2-sol')
        with self.assertRaises(WorkflowError):
            apply_host_event(state, 'attach', attachment(declared_model='gpt-6.1-sol', refresh=True, revision=added['revision']))
        kept = apply_host_event(state, 'attach', attachment(refresh=True, revision=added['revision']))
        self.assertEqual(kept['declared_model'], 'gpt-6.2-sol')

    def test_a_resume_may_add_it_too(self):
        state = host_state()
        record = apply_host_event(state, 'attach', attachment())
        detached = apply_host_event(state, 'detach', {'binding_id': 'b1', 'revision': record['revision']})
        resumed = apply_host_event(state, 'attach', attachment(declared_model='gpt-6.2-sol', resume=True,
                                                               revision=detached['revision']))
        self.assertEqual(resumed['declared_model'], 'gpt-6.2-sol')

    def test_the_attach_example_and_cli_reference_name_it(self):
        example = json.loads((ROOT / 'docs/examples/host-attach.json').read_text(encoding='utf-8'))
        self.assertIn('declared_model', example)
        self.assertIn('declared_model', (ROOT / 'docs/developer-cli.md').read_text(encoding='utf-8'))


if __name__ == '__main__':
    unittest.main()
