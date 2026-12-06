"""Task 27j item 6 (M6-R1): "accepted without RED" is disclosed only for an exemption a recorded test review applied.

multi-item6 disclosed W2-B2 as accepted without RED from the recorded decision alone, though no review applied it and
W2-B2 was RED-proven. The report now discloses "accepted without RED" only when a recorded passing test review cites the
decision's approval key on that behavior's row (the record-time validator applied it); a decision no review applied is
listed as "red-evidence decision recorded, not applied"."""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/workflow/scripts'))
sys.path.insert(1, str(ROOT / 'tests'))  # the scripts directory stays at sys.path[0]
import test_reviewer_requested_lineage as lineage  # noqa: E402
from test_task27i_red_coverage import approve  # noqa: E402
from workflow_lib.store import read_state, transact  # noqa: E402


class Disclosure(unittest.TestCase):
    def setUp(self):
        self.h = lineage.RequestedLineage('test_the_t1_shape_end_to_end')
        self.h.setUp()
        self.addCleanup(self.h.doCleanups)
        code, result = approve(self.h, 'B2', 'accept-without-red', ['test_neighbour'])
        self.assertEqual(code, 0, result)
        from workflow_lib.human_approvals import approval_key
        self.key = approval_key('red-evidence-decision', result['approval']['subject'])

    def rows(self):
        from workflow_lib.stop_taxonomy import journal_records
        return [r for r in journal_records(self.h.root, 'run-1') if r['kind'] == 'red-evidence-decision']

    def add_review(self, red_exemption, behavior='B2', verdict='pass', perspective='test'):
        """A recorded test review of W1 as review record stores it: its test_quality rows, one citing ``red_exemption``."""
        state = read_state(self.h.root)
        run = state['data']['runs']['run-1']
        row = {'id': behavior, 'assertions': [], 'incorrect_behaviors': []}
        if red_exemption:
            row['red_exemption'] = red_exemption
        run.setdefault('reviews', {}).setdefault('item', []).append({
            'role': 'item', 'item_id': 'W1', 'perspective': perspective, 'verdict': verdict, 'review_id': 'fixture-review',
            'test_quality': {'contract_binding': 'x', 'limitations': [], 'behaviors': [row]}})
        transact(self.h.root, state['version'], 'review-fixture', {'kind': 'fixture', 'payload': {'runs': {'run-1': run}}})

    def test_a_decision_no_review_applied_is_disclosed_as_recorded_not_applied(self):
        rows = self.rows()
        self.assertEqual(len(rows), 1, rows)
        self.assertNotIn('accepted without RED', rows[0]['disclosure'])
        self.assertIn('red-evidence decision recorded, not applied', rows[0]['disclosure'])
        self.assertIn('B2', rows[0]['disclosure'])

    def test_an_exemption_a_recorded_test_review_applied_is_accepted_without_red(self):
        self.add_review(self.key)
        rows = self.rows()
        self.assertIn('accepted without RED', rows[0]['disclosure'])

    def test_a_review_that_cites_another_key_or_does_not_pass_applies_nothing(self):
        for name, args in (('other key', {'red_exemption': '0' * 64}), ('not passing', {'red_exemption': self.key,
                                                                                         'verdict': 'request-changes'}),
                           ('other behavior', {'red_exemption': self.key, 'behavior': 'B1'}),
                           ('code perspective', {'red_exemption': self.key, 'perspective': 'code'})):
            with self.subTest(name=name):
                self.setUp()
                self.add_review(**args)
                self.assertIn('red-evidence decision recorded, not applied', self.rows()[0]['disclosure'])


if __name__ == '__main__':
    unittest.main()
