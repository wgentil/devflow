"""Task 27f round 1, review F1 (Critical). d4a2218 inserted helpers between `@reservation('native-dispatch')` and
`def invoke`, so the decorator wrapped `nested_codex_sandbox` instead: invoke lost its storage pin (maintenance could run
during a native worker) and `nested_codex_sandbox('claude')` resolved `./claude` as a control root, refusing
CONTROL_ROOT_TRACKED in any project that tracks a claude/ or codex/ directory."""
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'skills/workflow/scripts'))
from workflow_lib import native_runtime
from workflow_lib.store import WorkflowError


class DispatchPin(unittest.TestCase):
    def test_every_native_entry_point_carries_the_dispatch_pin(self):
        for name in ('probe', 'invoke', 'reconcile', 'backend_repin'):
            self.assertTrue(hasattr(getattr(native_runtime, name), '__wrapped__'), name)

    def test_the_detection_helpers_take_no_pin(self):
        for name in ('nested_codex_sandbox', 'inline_budget', 'inline_review_input'):
            self.assertFalse(hasattr(getattr(native_runtime, name), '__wrapped__'), name)

    def test_a_tracked_claude_or_codex_directory_is_not_a_control_root(self):
        with tempfile.TemporaryDirectory() as temporary:
            project = Path(temporary)
            subprocess.run(['git', 'init', '-q', str(project)], check=True)
            for host in ('claude', 'codex'):
                (project / host).mkdir()
                (project / host / 'notes.md').write_text('tracked\n')
            subprocess.run(['git', '-C', str(project), 'add', '.'], check=True)
            before = os.getcwd()
            os.chdir(project)
            try:
                for host in ('claude', 'codex'):
                    try:
                        self.assertIn(native_runtime.nested_codex_sandbox(host), (True, False))
                    except WorkflowError as exc:
                        self.fail(host + ': ' + exc.code)
            finally:
                os.chdir(before)

    def test_invoke_holds_the_pin_while_it_runs(self):
        from unittest.mock import patch
        taken = []
        from workflow_lib import storage_pins

        class Recorder:
            def __init__(self, root, kind):
                taken.append(kind)

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False
        with patch.object(storage_pins, 'reserve', Recorder):
            with tempfile.TemporaryDirectory() as temporary, self.assertRaises(WorkflowError):
                native_runtime.invoke(Path(temporary) / 'control', {}, 'op')
        self.assertEqual(taken, ['native-dispatch'])


if __name__ == '__main__':
    unittest.main()
