"""Task 27i-2 item 5(c) (M5, ruling IB6). M5's prompt hook blocked CONTEXT_PREPARATION_STALE because the host's own
background job committed a journal event while the hook was preparing the brief: a race DevFlow can absorb. The helper
(`host_hook.evaluate`, below the adapter) now re-prepares once from the current state before it blocks. A journal that
advances again still blocks (AUT-2 keeps preparation refusals blocking), and no other refusal is retried."""
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/workflow/scripts'))
sys.path.insert(1, str(ROOT / 'tests'))
from workflow_lib import host_hook, lifecycle_hooks, store  # noqa: E402


class StaleRetry(unittest.TestCase):
    def setUp(self):
        from test_claude_hooks import HookTests
        self.fixture = HookTests('test_inactive_no_files_or_shell_effect')
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.attach()
        self.project, self.root = self.fixture.project, self.fixture.root

    def evaluate(self, event, commits):
        """Evaluate with a background writer that commits one journal event while each of the first ``commits`` worker
        dispatches runs, as the host's own review dispatch did in M5."""
        real = lifecycle_hooks.JsonLineProcess
        spawns = []

        def racing(*args, **kwargs):
            spawns.append(args)
            if len(spawns) <= commits:
                version = store.read_state(self.root)['version']
                store.transact(self.root, version, 'background-' + str(len(spawns)),
                               {'kind': 'fixture', 'payload': {'background_write': len(spawns)}})
            return real(*args, **kwargs)
        with patch.object(lifecycle_hooks, 'JsonLineProcess', racing):
            decision = host_hook.evaluate(self.project, 's1', event)
        return decision, len(spawns)

    def test_one_concurrent_write_is_absorbed(self):
        decision, spawned = self.evaluate('UserPromptSubmit', commits=1)
        self.assertEqual(decision['status'], 'allow', decision)
        self.assertEqual(spawned, 2, 'the brief is prepared twice')
        stops = self.root / 'stops.jsonl'
        recorded = stops.read_text(encoding='utf-8') if stops.exists() else ''
        self.assertNotIn('CONTEXT_PREPARATION_STALE', recorded, 'an absorbed race records no stop')

    def test_a_journal_that_keeps_advancing_still_blocks(self):
        decision, spawned = self.evaluate('UserPromptSubmit', commits=5)
        self.assertEqual((decision['status'], decision['reason_code']), ('block', 'CONTEXT_PREPARATION_STALE'), decision)
        self.assertEqual(spawned, 2, 'only one re-preparation')
        self.assertIn('CONTEXT_PREPARATION_STALE', (self.root / 'stops.jsonl').read_text(encoding='utf-8'))

    def test_other_refusals_are_not_retried(self):
        calls = []

        def refused(*args):
            calls.append(args)
            return {'status': 'block', 'reason_code': 'CONTEXT_SCOPE_CHANGED'}
        with patch.object(host_hook, '_evaluate', refused):
            decision = host_hook.evaluate(self.project, 's1', 'UserPromptSubmit')
        self.assertEqual(decision['reason_code'], 'CONTEXT_SCOPE_CHANGED')
        self.assertEqual(len(calls), 1)

    def test_no_retry_once_the_time_budget_is_spent(self):
        calls = []

        def stale(*args):
            calls.append(args)
            return {'status': 'block', 'reason_code': 'CONTEXT_PREPARATION_STALE'}
        clock = iter([0.0, 100.0, 100.0, 100.0, 100.0])
        with patch.object(host_hook, '_evaluate', stale), patch.object(host_hook, '_clock', lambda: next(clock)):
            decision = host_hook.evaluate(self.project, 's1', 'UserPromptSubmit')
        self.assertEqual(decision['reason_code'], 'CONTEXT_PREPARATION_STALE')
        self.assertEqual(len(calls), 1)


if __name__ == '__main__':
    unittest.main()
