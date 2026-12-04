"""Task 27h item 13 (CX2-F1, ruling HB6, wording part): DevFlow's named-path rationale never claims a person named the
model. The proposal input names it, whoever wrote that input; attribution to a person comes only from the
authorization's recorded provenance."""
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/workflow/scripts'))
from workflow_lib.reviewer_selection import named_independence  # noqa: E402


class NeutralWording(unittest.TestCase):
    def test_no_named_rationale_claims_a_person(self):
        cases = [named_independence('m2', 'codex', 'm1', require_different=False),
                 named_independence('m1', 'codex', 'm1', require_different=False),
                 named_independence('m1', 'codex', None, require_different=False),
                 named_independence('m1', 'claude', 'm1', require_different=False, implementer_host='codex')]
        for result in cases:
            self.assertNotIn('human', result['rationale'].lower(), result)
            self.assertIn('named in the proposal input', result['rationale'], result)


if __name__ == '__main__':
    unittest.main()
