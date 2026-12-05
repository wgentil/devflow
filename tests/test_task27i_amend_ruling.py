"""Task 27i-2 item 4 (M5-O1, ruling IB5): the person's `run approve` for `run amend-item` binds the ruling (decision, why,
cost_if_wrong) by hash, beside the replacement and plan hashes, and the amendment records the approving person as the
ruling's actor (the agent that wrote it is kept as `proposed_by`). An approval of other ruling text does not amend.
Amendments recorded before 27i-2 replay unchanged."""
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/workflow/scripts'))
sys.path.insert(1, str(ROOT / 'tests'))
import test_in_run_amendments as base  # noqa: E402
from workflow_lib import store  # noqa: E402
from workflow_lib.document_units import digest  # noqa: E402


class RulingBound(base.InRunAmendmentTests):
    def inputs(self, **ruling_changes):
        replacement, ruling = self.amend_inputs()
        ruling = {**ruling, 'actor_id': 'claude-implementer', **ruling_changes}
        (self.base / 'ruling.json').write_text(json.dumps(ruling))
        return replacement, ruling

    def approve_subject(self, subject):
        path = self.base / 'approval.json'
        path.write_text(json.dumps({'kind': 'amend-item', 'subject': subject, 'actor_id': 'user-1', 'provenance': base.USER}))
        return self.cli('run', 'approve', '--root', self.root, '--run-id', 'run', '--input', path,
                        '--operation-id', 'approve-ruling')

    def test_the_refusal_shows_the_ruling_and_binds_its_hash(self):
        self.fixture(attempt_open=False)
        replacement, ruling = self.inputs()
        code, error = self.amend()
        self.assertEqual(error['error'], 'HUMAN_APPROVAL_REQUIRED', error)
        entry = error['recovery'][0]
        subject = entry['inputs']['--input']['subject']
        self.assertEqual(subject['ruling_hash'],
                         digest({key: ruling[key] for key in ('decision', 'why', 'cost_if_wrong')}))
        shown = entry['inputs']['--input'].get('ruling')
        self.assertEqual(shown, {key: ruling[key] for key in ('decision', 'why', 'cost_if_wrong')})

    def test_the_approving_person_is_the_rulings_actor(self):
        self.fixture(attempt_open=False)
        replacement, ruling = self.inputs()
        from workflow_lib.gates import amend_approval_subject
        subject = amend_approval_subject(self.run_state(), 'W1', replacement, ruling)
        self.assertIn('ruling_hash', subject)
        self.assertEqual(self.approve_subject(subject)[0], 0)
        code, value = self.amend()
        self.assertEqual(code, 0, value)
        recorded = self.run_state()['amendments'][-1]['ruling']
        self.assertEqual(recorded['actor_id'], 'user-1')
        self.assertEqual(recorded['proposed_by'], 'claude-implementer')
        self.assertEqual((recorded['why'], recorded['cost_if_wrong']), (ruling['why'], ruling['cost_if_wrong']))

    def test_an_approval_without_the_ruling_hash_does_not_amend(self):
        self.fixture(attempt_open=False)
        replacement, ruling = self.inputs()
        from workflow_lib.gates import amend_approval_subject
        legacy = amend_approval_subject(self.run_state(), 'W1', replacement)
        legacy.pop('ruling_hash', None)
        self.assertEqual(self.approve_subject(legacy)[0], 0)
        code, error = self.amend()
        self.assertEqual(error['error'], 'HUMAN_APPROVAL_REQUIRED', error)

    def test_an_approval_of_other_ruling_text_does_not_amend(self):
        self.fixture(attempt_open=False)
        replacement, ruling = self.inputs()
        from workflow_lib.gates import amend_approval_subject
        approved = amend_approval_subject(self.run_state(), 'W1', replacement, ruling)
        self.assertEqual(self.approve_subject(approved)[0], 0)
        self.inputs(why='a different reason the person never saw')
        code, error = self.amend()
        self.assertEqual(error['error'], 'HUMAN_APPROVAL_REQUIRED', error)

    def test_a_recorded_amendment_without_a_ruling_hash_replays(self):
        state = store._empty()
        plan = {'spec_hash': 's', 'work_items': [{'id': 'W1', 'kind': 'code'}]}
        state['data']['runs'] = {'run': {'id': 'run', 'plan': plan, 'items': {'W1': {'status': 'complete'}},
                                         'active_attempt': None}}
        new_plan = {'spec_hash': 's', 'work_items': [{'id': 'W1', 'kind': 'code', 'note': 'x'}]}
        import hashlib
        canonical = lambda value: json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(',', ':'))
        amendment = {'item_id': 'W1', 'replacement': new_plan['work_items'][0],
                     'ruling': {'actor_id': 'claude-implementer', 'decision': 'approve', 'why': 'w', 'cost_if_wrong': 'c'},
                     'old_plan_hash': hashlib.sha256(canonical(plan).encode()).hexdigest(),
                     'new_plan_hash': hashlib.sha256(canonical(new_plan).encode()).hexdigest()}
        store._apply_event(state, {'kind': 'run.item.amended',
                                   'payload': {'run_id': 'run', 'plan': new_plan, 'amendment': amendment,
                                               'approval_hash': 'legacy-approval'}})
        self.assertEqual(state['data']['runs']['run']['amendments'][-1]['ruling']['actor_id'], 'claude-implementer')


for _name in [n for n in dir(base.InRunAmendmentTests) if n.startswith('test_')]:
    setattr(RulingBound, _name, None)  # only this module's tests run here


if __name__ == '__main__':
    unittest.main()
