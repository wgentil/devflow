"""Task 27h item 9 (W7-F4): `unavailable_gates` is derived when read, so a configured (and passed) hardening gate is not
listed at delivery. The stored list is unchanged (no reducer change); a run with no hardening configuration still lists
it."""
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/workflow/scripts'))


def run(**extra):
    return {'id': 'r1', 'status': 'active', 'state_version': 3, 'items': {'W1': {'status': 'complete', 'attempts': []}},
            'active_attempt': None, 'unavailable_gates': ['hardening'], 'plan': {'work_items': []}, **extra}


class Derived(unittest.TestCase):
    def test_a_configured_hardening_gate_is_not_unavailable(self):
        from workflow_lib.runs import unavailable_gates
        configured = run(hardening_config={'lint': {'kind': 'lint'}}, hardening_proofs={'lint': {'passed': True}})
        self.assertEqual(unavailable_gates(configured), [])
        self.assertEqual(configured['unavailable_gates'], ['hardening'])  # the stored list is not rewritten

    def test_without_configuration_it_is_listed(self):
        from workflow_lib.runs import unavailable_gates
        self.assertEqual(unavailable_gates(run()), ['hardening'])
        self.assertEqual(unavailable_gates(run(unavailable_gates=['hardening', 'delivery'])), ['hardening', 'delivery'])

    def test_status_and_brief_use_it(self):
        from workflow_lib import runs
        with unittest.mock.patch('workflow_lib.gates.gate_status', return_value={}):
            summary = runs._summary(run(hardening_config={'lint': {}}), live=False)
        self.assertEqual(summary['unavailable_gates'], [])
        source = (ROOT / 'skills/workflow/scripts/workflow_lib/briefs.py').read_text(encoding='utf-8')
        self.assertIn('"unavailable_gates": unavailable_gates(run)', source)


import unittest.mock  # noqa: E402

if __name__ == '__main__':
    unittest.main()
