"""AUT-9 (A3): the instructions every reviewer perspective reads state the exact report schema its validator enforces:
the package hash to bind, the allowed verdicts, the required fields and the record shapes."""
import ast
import json
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/workflow/scripts'))
sys.path.insert(0, str(ROOT / 'tests'))
from workflow_lib.adversarial_reviews import report_contract, specialist_prompt
from workflow_lib.oracle_acceptance import TEST_ORACLE_FIELDS
from workflow_lib.reviews import (FINDING_SEVERITIES, LINEAGE_RECORD_FIELDS, PERSPECTIVES, PR_VERDICTS, RECORD_FIELDS,
                                  REVIEW_VERDICTS)
from test_review_report_invalid import report_sites


def refusable_fields():
    """Every report field a validator in the `review record` path can refuse, read from its report_invalid calls."""
    fields = set()
    for _, _, callee, _, field in report_sites():
        if callee != 'report_invalid' or not field:
            continue
        if field in ('field', 'failed'):  # a loop over RECORD_FIELDS, or the package_hash/verdict pair
            continue
        fields.add(field)
    return fields | {'package_hash', 'verdict'} | set(RECORD_FIELDS) | set(LINEAGE_RECORD_FIELDS)


class ReportContract(unittest.TestCase):
    def rendered(self, role, perspective):
        """What a reviewer of this perspective reads: the specialist prompt and the package's report_contract."""
        prompt = specialist_prompt('Review the %s perspective.' % perspective)
        self.assertIn('report_contract', prompt)
        return report_contract(role)

    def test_every_perspective_reads_the_fields_its_validator_requires(self):
        for role in ('item', 'branch', 'pr'):
            for perspective in PERSPECTIVES:
                with self.subTest(role=role, perspective=perspective):
                    contract = self.rendered(role, perspective)
                    text = json.dumps(contract)
                    self.assertIn('package_hash', contract['common_required'])
                    self.assertIn('package_hash', contract['package_hash'])
                    self.assertEqual(contract['verdicts'], list(PR_VERDICTS if role == 'pr' else REVIEW_VERDICTS))
                    self.assertIn(perspective, contract['perspective']['allowed'])
                    for severity in FINDING_SEVERITIES:
                        self.assertIn(severity, contract['finding_shape']['severity'])
                    for field in RECORD_FIELDS + LINEAGE_RECORD_FIELDS:
                        self.assertIn('array of objects', contract['record_arrays'][field])
                    for field in sorted(refusable_fields()):
                        self.assertIn(field, text, f'{field} can be refused but the reviewer is never told about it')
                    if perspective == 'test':
                        oracles = contract['test_perspective']['test_oracles']
                        self.assertEqual(oracles['record_fields'], list(TEST_ORACLE_FIELDS))
                        self.assertIn('array of objects', oracles['shape'])

    def test_the_oracle_fields_are_the_ones_the_validator_reads(self):
        source = (ROOT / 'skills/workflow/scripts/workflow_lib/oracle_acceptance.py').read_text(encoding='utf-8')
        read = set()
        for node in ast.walk(ast.parse(source)):
            if (isinstance(node, ast.Call) and getattr(node.func, 'attr', None) == 'get' and isinstance(node.func.value, ast.Name)
                    and node.func.value.id == 'oracle' and node.args and isinstance(node.args[0], ast.Constant)):
                read.add(node.args[0].value)
        self.assertEqual(read, set(TEST_ORACLE_FIELDS))

    def test_a_prepared_package_carries_the_contract(self):
        import test_review_report_fields as fields_fixture
        owned = fields_fixture.ReviewReportFieldsTests()
        self.addCleanup(owned.doCleanups)
        _, _, _, package, _, _ = owned.fixture()
        # Task 27j (W9-F1): a branch package's contract states its own assessment_hash for risk_confirmation.
        self.assertEqual(package['report_contract'], report_contract(package['role'], assessment=package['review_requirements']))


if __name__ == '__main__':
    unittest.main()
