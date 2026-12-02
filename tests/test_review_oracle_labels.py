"""Task 27b F6: the test perspective reads the oracle labels its validator accepts.

In the walkthrough the first test review was refused TEST_QUALITY_BLOCKED ("Do not copy expected values from
implementation output.") for an oracle_kind outside the accepted set: neither the package nor the instructions listed
the allowed values."""
import json
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/workflow/scripts'))
from workflow_lib.adversarial_reviews import report_contract
from workflow_lib import test_challenges


class OracleLabels(unittest.TestCase):
    def test_the_report_contract_lists_the_allowed_oracle_kinds(self):
        for role in ('item', 'branch', 'pr'):
            with self.subTest(role=role):
                quality = report_contract(role)['test_perspective']['test_quality']
                self.assertEqual(quality['oracle_kind']['allowed'], list(test_challenges.ORACLE_KINDS))

    def test_the_validator_accepts_exactly_the_listed_kinds(self):
        self.assertEqual(set(test_challenges.ORACLE_KINDS),
                         {'approved-rule', 'actual-user-decision', 'independent-example', 'published-contract'})
        source = (ROOT / 'skills/workflow/scripts/workflow_lib/test_challenges.py').read_text(encoding='utf-8')
        self.assertIn("row.get('oracle_kind') in ORACLE_KINDS", source, 'the check reads the same constant the contract lists')

    def test_the_report_contract_stays_within_its_size(self):
        size = len(json.dumps(report_contract('pr')).encode('utf-8'))
        self.assertLess(size, 6000)


if __name__ == '__main__':
    unittest.main()
