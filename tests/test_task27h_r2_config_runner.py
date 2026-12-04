"""Task 27h round 2, R1-I2 (ruling HC4): a runner the verify argv reaches only through a configuration it names is
bound only when declared; the build-work GUIDE says to lock it with --test-path, and Known limits says so."""
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]


class ConfigRunner(unittest.TestCase):
    def test_the_guide_restores_the_lock_instruction(self):
        guide = (ROOT / 'skills/build-work/GUIDE.md').read_text(encoding='utf-8')
        line = next(l for l in guide.splitlines() if 'for argv binding' in l)
        self.assertIn('--test-path', line)
        self.assertIn('configuration', line)

    def test_known_limits_name_it(self):
        notes = (ROOT / 'docs/releases/v0.3.21.md').read_text(encoding='utf-8')
        limits = notes[notes.index('## Known limits'):]
        self.assertIn('configuration-referenced runner', limits.lower())


if __name__ == '__main__':
    unittest.main()
