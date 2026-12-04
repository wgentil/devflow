"""Task 27h item 8 (CX3-F3 and the CX3 INVALID_INPUT / ACTION_BLOCKED chain).

- A HUMAN_APPROVAL_REQUIRED refusal whose recovery carries the approval's `subject` is matched to the journal record of
  that subject (`digest_of(subject)`, as journal_records names it), so it is the person's approval, resolved by its own
  `run approve`, not agent-recovered because some later `run amend-item` of another item succeeded (`--item-id` now
  binds that fallback too).
- A human decision that resolves a different refused stop no longer breaks another stop's resolution chain; an
  unattributed human decision still does, so a real unresolved refusal stays a defect."""
from pathlib import Path
import json
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/workflow/scripts'))
sys.path.insert(0, str(ROOT / 'tests'))
from test_stop_taxonomy import patch_records, rec, seed_state, RUN  # noqa: E402
from workflow_lib.recovery import attach  # noqa: E402
from workflow_lib.stop_taxonomy import acceptance_report, digest_of  # noqa: E402


def ts(n):
    return '2026-12-02T18:%02d:00.000000Z' % n


class CX3(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = seed_state(Path(temp.name) / 'control', RUN)
        self.rows = [{'argv': ['run', 'start', '--root', str(self.root), '--run-id', RUN], 'operation_id': 'start',
                      'result': 'ok', 'run_id': RUN, 'ts': ts(0)}]
        self.n = 0

    def amend(self, item):
        return ['run', 'amend-item', '--root', str(self.root), '--run-id', RUN, '--item-id', item,
                '--replacement-json', '{"id": "%s"}' % item, '--ruling-json', '{}', '--operation-id', 'preflight-amend:%s:1:%s' % (item, item)]

    def add(self, argv, result='ok', code=None, details=None, op=None):
        self.n += 1
        row = {'argv': argv, 'operation_id': op or argv[argv.index('--operation-id') + 1] if '--operation-id' in argv else op,
               'result': result, 'run_id': RUN, 'ts': ts(self.n)}
        if code:
            row.update(reason_code=code, recovery=attach(code, details or {}, {'root': str(self.root), 'run_id': RUN,
                                                                               'argv': argv})['recovery'])
        self.rows.append(row)
        return row

    def subject(self, item):
        return {'item_id': item, 'replacement_hash': 'r-' + item}

    def report(self, records):
        with (self.root / 'offload.jsonl').open('w', encoding='utf-8') as handle:
            for row in self.rows:
                handle.write(json.dumps(row) + '\n')
        patch_records(self, records)
        return acceptance_report(self.root, RUN, approval_limits={'*': 9})

    def stop(self, report, op, code):
        return next(s for s in report['stops'] if s.get('operation_id') == op and s.get('reason_code') == code)

    def cx3(self, *, attributed=True):
        self.add(self.amend('W1') + [], 'error', 'INVALID_INPUT',
                 {'option': '--replacement-json', 'reason': 'not-json', 'expects': 'one JSON value written inline'})
        for item in ('W1', 'W2', 'W3'):
            self.add(self.amend(item), 'error', 'HUMAN_APPROVAL_REQUIRED',
                     {'approval_kind': 'amend-item', 'subject_hash': 'h-' + item, 'subject': self.subject(item)})
        records = []
        for item in ('W1', 'W2', 'W3'):
            op = 'approve-' + item
            self.add(['run', 'approve', '--root', str(self.root), '--run-id', RUN, '--input', item + '.json'], op=op)
            records.append(rec('amend-item-approval', digest_of(self.subject(item)) if attributed else 'unrelated-' + item,
                               op, item=item, seq=10 + len(records)))
        for item in ('W1', 'W2', 'W3'):
            self.add(self.amend(item))
        return self.report(records)

    def test_each_refusal_is_the_persons_approval_resolved_by_its_own_record(self):
        report = self.cx3()
        for item in ('W1', 'W2', 'W3'):
            stop = self.stop(report, 'preflight-amend:%s:1:%s' % (item, item), 'HUMAN_APPROVAL_REQUIRED')
            self.assertEqual((stop['class'], stop.get('decision'), stop.get('resolved_by'), stop.get('counted')),
                             ('human-approval', 'amend-item-approval', 'approve-' + item, False), stop)

    def test_the_input_refusal_is_resolved_through_unrelated_approvals(self):
        stop = self.stop(self.cx3(), 'preflight-amend:W1:1:W1', 'INVALID_INPUT')
        self.assertEqual(stop['class'], 'agent-recovered', stop)

    def test_an_unattributed_decision_still_breaks_the_chain(self):
        stop = self.stop(self.cx3(attributed=False), 'preflight-amend:W1:1:W1', 'INVALID_INPUT')
        self.assertEqual(stop['class'], 'defect', stop)


class ItemIdBinds(unittest.TestCase):
    def test_another_items_amendment_is_not_the_same_action(self):
        from workflow_lib.stop_taxonomy import _same_action_succeeded
        refused = {'argv': ['run', 'amend-item', '--root', '/c', '--run-id', RUN, '--item-id', 'W1', '--operation-id', 'a']}
        other = {'argv': ['run', 'amend-item', '--root', '/c', '--run-id', RUN, '--item-id', 'W2', '--operation-id', 'b'],
                 'result': 'ok'}
        self.assertFalse(_same_action_succeeded(refused, [other]))


if __name__ == '__main__':
    unittest.main()
