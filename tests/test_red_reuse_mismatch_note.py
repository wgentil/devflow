"""Task 27c round 2 R2: the RED_REUSE_MISMATCH recovery carries the never-restore note of the contract-mismatch recovery."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'skills/workflow/scripts'))
from workflow_lib.recovery import attach  # noqa: E402


class RedReuseMismatchNote(unittest.TestCase):
    def test_the_note_asks_for_a_genuine_red_and_never_a_restore(self):
        argv = ['build', 'verify', '--root', '/c', '--run-id', 'r', '--attempt-id', 'a2', '--phase', 'green',
                '--red-proof-id', 'p1', '--operation-id', 'g']
        steps = attach('RED_REUSE_MISMATCH', {}, {'root': '/c', 'run_id': 'r', 'argv': argv})['recovery']
        red = next(s for s in steps if '--phase' in s.get('argv', []) and s['argv'][s['argv'].index('--phase') + 1] == 'red')
        self.assertIn('genuinely fails', red['note'])
        self.assertIn('Never restore', red['note'])


if __name__ == '__main__':
    unittest.main()
