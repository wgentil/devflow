"""REPAIR-4B correction 2: replay of an imported finding never touches the source.

Protection test for R4B-TEST-003. The guard is armed before the source is moved
away and matches the source under its literal binding path and its resolved path
(for example /var/... and /private/var/... on macOS). Any open, os.open, io.open
or sqlite3.connect under either spelling is recorded and fails by assertion.
"""
import copy
import io
import os
from pathlib import Path
import sqlite3
import sys
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/workflow/scripts'))
sys.path.insert(0, str(ROOT / 'tests'))
from workflow_lib import store  # noqa: E402
import test_finding_import_repair4 as locked  # noqa: E402
import test_finding_import_repair4_c1 as correction  # noqa: E402


class ReplaySourceIsolationTests(unittest.TestCase):
    cli = locked.FindingImportTests.cli
    run_state = locked.FindingImportTests.run_state
    seeded = locked.FindingImportTests.seeded
    dispatch = locked.FindingImportTests.dispatch
    destination = locked.FindingImportTests.destination
    binding = locked.FindingImportTests.binding
    import_finding = locked.FindingImportTests.import_finding
    unchanged = locked.FindingImportTests.unchanged
    imported = locked.FindingImportTests.imported
    source = correction.FindingImportCorrectionTests.source

    def test_replay_never_touches_source_under_any_spelling(self):
        source = self.source((correction.FINDING_Q,))
        destination, *_ = self.destination()
        binding = self.binding(source, 'F-QUESTION')
        before = store.read_state(destination)
        self.imported(source, destination, binding, 'c2-import')
        after = store.read_state(destination)
        event = after['operations']['c2-import']
        self.assertEqual(event['payload']['request']['record']['binding']['source_root'], binding['source_root'])
        spellings = {binding['source_root'], str(source), os.path.realpath(source)}
        prefixes = tuple(sorted(spellings | {'file:' + p for p in spellings}))
        forbidden = []

        def touched(target):
            if isinstance(target, int) or not isinstance(target, (str, bytes, os.PathLike)):
                return False
            text = os.fsdecode(target)
            return text.startswith(prefixes) or os.path.realpath(text.removeprefix('file:').split('?', 1)[0]).startswith(prefixes)

        def guard(original):
            def wrapped(target, *args, **kwargs):
                if touched(target):
                    forbidden.append((original.__name__, os.fsdecode(target)))
                    raise AssertionError('Replay touched the source root: ' + os.fsdecode(target))
                return original(target, *args, **kwargs)
            return wrapped
        state = copy.deepcopy(before)
        with mock.patch('builtins.open', guard(open)), mock.patch.object(io, 'open', guard(io.open)), \
             mock.patch.object(os, 'open', guard(os.open)), mock.patch.object(sqlite3, 'connect', guard(sqlite3.connect)):
            Path(source).rename(Path(source).with_name('source-moved-after-guard'))
            failure = None
            try:
                store._apply_event(state, event)
            except AssertionError as exc:
                failure = exc
        self.assertEqual(forbidden, [], 'Replay must not open, connect to or read the source under any spelling.')
        self.assertIsNone(failure)
        replayed, live = state['data']['runs']['run'], after['data']['runs']['run']
        self.assertEqual(replayed['unresolved_findings'], live['unresolved_findings'])
        self.assertEqual(replayed['finding_index'], live['finding_index'])
        self.assertEqual(replayed.get('clarifications'), live.get('clarifications'))


if __name__ == '__main__':
    unittest.main()
