"""Task 27e M1-F4 and M1-F2 guidance: before `run reverify`, renew the item's implementation contract (any commit makes it
stale: it binds the observed source); then reverify items one at a time (reverify, GREEN, result, then the next item)."""
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/workflow/scripts'))
sys.path.insert(0, str(ROOT / 'tests'))
import test_reverification as rv  # noqa: E402  (its fixture only; its tests are not collected here)
from workflow_lib.store import read_state  # noqa: E402


class GateStatusActions(unittest.TestCase):
    setUp = rv.ReverificationTests.setUp

    def test_each_reverification_action_renews_the_contract_first_and_runs_one_item_at_a_time(self):
        subprocess.run(['git', 'add', '.'], cwd=self.repo, check=True)
        subprocess.run(['git', 'commit', '-qm', 'later item commit'], cwd=self.repo, check=True)
        from workflow_lib.gates import gate_status
        actions = gate_status(read_state(self.root)['data']['runs']['run-1'])['reverification_actions']
        self.assertTrue(actions)
        for action in actions:
            self.assertEqual(action['command'], 'run reverify')
            self.assertEqual(action['before'], ['enforcement observe-source', 'review contract'])
            self.assertEqual(action['sequence'], 'one-at-a-time')
            self.assertIn('contract', action['reason'])


class ReferenceSection(unittest.TestCase):
    def test_the_reverify_reference_says_contract_first_and_one_item_at_a_time(self):
        text = (ROOT / 'skills/build-work/REFERENCE.md').read_text(encoding='utf-8')
        section = text[text.index('## Reverify completed work'):]
        section = section[:section.index('\n## ', 4)]
        self.assertIn('review contract', section)
        self.assertIn('enforcement observe-source', section)
        self.assertIn('one item at a time', section)


if __name__ == '__main__':
    unittest.main()
