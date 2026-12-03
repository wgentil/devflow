"""Task 27d round 3, M7: the build verify VERIFY_ARGV_UNBOUND recovery.

Its fresh operation ID carries the refused one, so consecutive refusals never offer the same (journaled) ID. A GREEN
refusal points at a new RED with the extended argv, since a GREEN must use its RED's argv."""
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/workflow/scripts'))
sys.path.insert(0, str(ROOT / 'tests'))
from workflow_lib.recovery import attach  # noqa: E402
from test_refusal_recovery import assert_entry_parses  # noqa: E402
from test_task27d_argv_binding import RUNNER  # noqa: E402

DETAILS = {'unbound_test_paths': ['tests/__init__.py'], 'source': 'argv-json', 'item_id': 'W1'}


def verify(phase, operation, *extra):
    return ['build', 'verify', '--root', '/control', '--run-id', 'run', '--attempt-id', 't', '--phase', phase,
            '--argv-json', json.dumps(RUNNER + ['tests/test_slug.py']), '--test-path', 'tests/test_slug.py',
            '--test-path', 'tests/__init__.py', '--target-id', 'tests.test_slug.t', '--operation-id', operation, *extra]


def recovery(argv):
    return attach('VERIFY_ARGV_UNBOUND', DETAILS, {'root': '/control', 'run_id': 'run', 'argv': argv})['recovery']


def option(argv, name):
    return argv[argv.index(name) + 1]


class FreshOperationIds(unittest.TestCase):
    def test_consecutive_refusals_offer_different_operation_ids(self):
        first = recovery(verify('red', 'red-W1-1'))[0]['argv']
        second = recovery(first)[0]['argv']  # the recovery itself was refused again
        ids = [option(first, '--operation-id'), option(second, '--operation-id')]
        self.assertNotIn('red-W1-1', ids)
        self.assertNotEqual(ids[0], ids[1])
        for argv in (first, second):
            assert_entry_parses(self, {'kind': 'command', 'argv': argv})


class GreenRecoversWithANewRed(unittest.TestCase):
    def test_a_green_refusal_points_at_a_new_red_with_the_extended_argv(self):
        entries = recovery(verify('green', 'green-W1-1', '--red-proof-id', 'red-proof-1'))
        self.assertEqual(len(entries), 1)
        argv = entries[0]['argv']
        self.assertEqual(option(argv, '--phase'), 'red')
        self.assertNotIn('--red-proof-id', argv)
        self.assertEqual(json.loads(option(argv, '--argv-json')), RUNNER + ['tests/test_slug.py', 'tests/__init__.py'])
        self.assertIn('RED', entries[0]['note'])
        self.assertIn('GREEN', entries[0]['note'])
        assert_entry_parses(self, entries[0])


if __name__ == '__main__':
    unittest.main()
