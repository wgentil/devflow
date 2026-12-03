"""Task 27e round 2 (review task-27e-review.md: I1, M1-M7)."""
import contextlib
import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/workflow/scripts'))
sys.path.insert(0, str(ROOT / 'tests'))
import test_task27e_neighbor_targets as nt  # noqa: E402  (fixtures only)
import test_task27e_attempt_active as aa  # noqa: E402  (fixtures only)
from test_refusal_recovery import assert_entry_parses  # noqa: E402
from workflow_lib import host_hook, recovery, stop_taxonomy  # noqa: E402
from workflow_lib.implementation_contracts import record_implementation_contract  # noqa: E402
from workflow_lib.recovery import attach  # noqa: E402
from workflow_lib.stop_taxonomy import classify_stop  # noqa: E402
from workflow_lib.store import WorkflowError  # noqa: E402
from workflow_lib.test_challenges import validate_test_quality  # noqa: E402

RECORD = ['review', 'record', '--root', '/control', '--run-id', 'run', '--package-hash', 'p' * 64, '--actor-id', 'reviewer-test',
          '--invocation-ref', 'inv-1', '--report-json', 'report.json', '--operation-id', 'record-W2-test-1']


def contract_side_refusal(contract):
    rt = nt.RecordTime()
    state_subject = rt.subject()
    subject = record_implementation_contract({k: v for k, v in state_subject.items() if k != 'implementation_contracts'},
                                             contract)
    try:
        validate_test_quality(subject, {'source_identity': 'src-1'}, rt.report(subject, nt.W2_TARGETS))
    except WorkflowError as exc:
        return exc
    raise AssertionError('not refused')


def recovery_of(exc):
    return attach(exc.code, exc.details, {'root': '/control', 'run_id': 'run', 'argv': RECORD})['recovery']


class M7SharedStripper(unittest.TestCase):
    def test_one_helper_strips_both_forms_for_recovery_and_taxonomy(self):
        for argv in (['--binding-id', 'b', '--binding-revision', '2', 'review', 'contract', '--root', 'r'],
                     ['--binding-id=b', '--binding-revision=2', 'review', 'contract', '--root', 'r']):
            with self.subTest(argv=argv[0]):
                self.assertEqual(recovery.strip_global_options(argv), ['review', 'contract', '--root', 'r'])
                self.assertEqual(recovery._words_of(argv)[:2], ['review', 'contract'])
                self.assertEqual(stop_taxonomy._path(argv), ('review', 'contract'))
        self.assertIs(stop_taxonomy.strip_global_options, recovery.strip_global_options)


class M6BehaviourTargets(unittest.TestCase):
    def test_a_behaviour_target_outside_the_verifier_is_contract_side(self):
        spec = nt.RecordTime().subject()['plan']['spec_hash']
        record = nt.contract(spec, neighbors=nt.W2_TARGETS[:1])
        record['behaviors'][0]['target_ids'] = nt.W2_TARGETS + nt.W1_TARGETS[:1]
        exc = contract_side_refusal(record)
        self.assertEqual(exc.code, 'TEST_QUALITY_BLOCKED')
        self.assertEqual(exc.details.get('reason'), 'CONTRACT_TARGET_UNVERIFIED')
        self.assertEqual(exc.details['target_ids'], nt.W1_TARGETS[:1])
        entries = recovery_of(exc)
        for entry in entries:
            assert_entry_parses(self, entry)
            self.assertNotEqual(entry['argv'][:2], ['review', 'dispatch'])
        self.assertIn('the behaviour target_ids', json.dumps(entries))

    def test_the_receipt_advises_on_behaviour_targets_too(self):
        from workflow_lib.implementation_contracts import contract_advisories
        rt = nt.RecordTime()
        subject = rt.subject()
        record = nt.contract(subject['plan']['spec_hash'], neighbors=nt.W2_TARGETS[:1])
        record['behaviors'][0]['target_ids'] = nt.W2_TARGETS + nt.W1_TARGETS[:1]
        advisories = contract_advisories(subject, record, {'root': '/control', 'run_id': 'run'})
        self.assertEqual([a['target_ids'] for a in advisories], [nt.W1_TARGETS[:1]])


class M1M5ExtendPath(unittest.TestCase):
    def test_extend_tests_path_proves_red_and_green_before_renewing_the_contract(self):
        entries = recovery_of(nt.RecordTime().refusal(nt.W2_TARGETS))
        extend = next(e for e in entries if e['argv'][:2] == ['build', 'extend-tests'])
        red = next(e for e in entries if e['argv'][:2] == ['build', 'verify'] and 'red' in e['argv'])
        green = next(e for e in entries if e['argv'][:2] == ['build', 'verify'] and 'green' in e['argv'])
        self.assertEqual(extend['then'], red['argv'])
        self.assertEqual(red['then'], green['argv'])
        self.assertEqual(green['then'][:2], ['review', 'contract'])
        self.assertLess(entries.index(extend), entries.index(red))
        self.assertLess(entries.index(red), entries.index(green))
        self.assertEqual(entries[-1]['then'][:2] if entries[-1].get('then') else entries[-1]['argv'][:2], ['review', 'contract'])
        for entry in entries:
            assert_entry_parses(self, entry)

    def test_the_not_applicable_evidence_hint_is_this_items_change(self):
        text = json.dumps(recovery_of(nt.RecordTime().refusal(nt.W2_TARGETS)))
        self.assertNotIn("dependency's own verification", text)
        self.assertIn('the files this item changes', text)


class I1SameItemRenewal(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.dir = Path(temp.name)
        exc = nt.RecordTime().refusal(nt.W2_TARGETS)
        attached = attach(exc.code, exc.details, {'root': '/control', 'run_id': 'run', 'argv': RECORD})
        self.stop = {'source': 'cli', 'operation_id': 'record-W2-test-1', 'run_id': 'run', 'reason_code': exc.code,
                     'argv': RECORD, 'recovery': attached['recovery'], 'blocker_ids': attached['blocker_ids'], 'result': 'error'}

    def contract_row(self, name, record):
        path = self.dir / (name + '.json')
        path.write_text(json.dumps(record), encoding='utf-8')
        # Round 3 (R2-1): the row carries what DevFlow stored for the renewal (stamped from the journal when it succeeded,
        # stop_taxonomy.recorded_scope); the file itself is never read.
        return {'operation_id': name, 'run_id': 'run', 'result': 'ok',
                'argv': ['review', 'contract', '--root', '/control', '--run-id', 'run', '--input', str(path),
                         '--operation-id', name],
                'contract_scope': {'item_id': record['scope'].get('item_id'),
                                   'target_ids': stop_taxonomy._contract_target_ids(record)}}

    def classify(self, later):
        rows = stop_taxonomy._with_attach_scope([self.stop] + later, {})
        return classify_stop(rows[0], rows[1:])

    def fixed_w2(self):
        record = nt.contract('x')
        record.pop('neighboring')
        record['neighboring_disposition'] = {'applicability': 'not-applicable', 'reason': 'W2 does not touch whitespace.py',
                                             'evidence_refs': ['src/truncate.py']}
        return record

    def test_another_items_renewal_leaves_it_a_defect(self):
        w1 = nt.contract('x', neighbors=nt.W1_TARGETS)
        w1['scope'] = {'role': 'item', 'item_id': 'W1'}
        w1['behaviors'][0]['target_ids'] = nt.W1_TARGETS
        self.assertEqual(self.classify([self.contract_row('contract-W1-final-1', w1)])['class'], 'defect')

    def test_a_same_item_renewal_still_naming_the_targets_is_a_defect(self):
        self.assertEqual(self.classify([self.contract_row('contract-W2-again', nt.contract('x'))])['class'], 'defect')

    def test_the_same_item_fixed_renewal_recovers_it(self):
        result = self.classify([self.contract_row('contract-W2-review-2', self.fixed_w2())])
        self.assertEqual(result['class'], 'agent-recovered', result)
        self.assertEqual(result['resolved_by']['operation_id'], 'contract-W2-review-2')

    def test_extend_tests_then_the_same_contract_recovers_it(self):
        extension = self.dir / 'extension.json'
        extension.write_text(json.dumps({'input_paths': ['tests/test_whitespace.py'], 'target_ids': nt.W1_TARGETS,
                                         'reason': 'W2 can break whitespace.'}), encoding='utf-8')
        extend = {'operation_id': 'extend-W2', 'run_id': 'run', 'result': 'ok',
                  'argv': ['build', 'extend-tests', '--root', '/control', '--run-id', 'run', '--item', 'W2', '--input',
                           str(extension), '--operation-id', 'extend-W2', '--actor-id', 'a'],
                  'extension_scope': {'item_id': 'W2', 'target_ids': sorted(nt.W1_TARGETS)}}
        later = [extend, self.contract_row('contract-W2-review-2', nt.contract('x'))]
        self.assertEqual(self.classify(later)['class'], 'agent-recovered')
        other = dict(extend, argv=[a if a != 'W2' else 'W1' for a in extend['argv']],
                     extension_scope={'item_id': 'W1', 'target_ids': sorted(nt.W1_TARGETS)})
        self.assertEqual(self.classify([other, self.contract_row('contract-W2-review-2', nt.contract('x'))])['class'], 'defect')


class M2FailedResult(unittest.TestCase):
    def test_next_and_reverify_recovery_offers_a_failed_or_blocked_result(self):
        exc = aa.refusal()
        entries = attach(exc.code, exc.details, aa.context(aa.reverify('W2', 'x')))['recovery']
        result = next(e for e in entries if e['argv'][:2] == ['run', 'result'])
        self.assertIn('failed', json.dumps(result['inputs']))
        self.assertIn('blocked', json.dumps(result['inputs']))
        self.assertIn('cannot pass', entries[0]['note'])


class M3AdapterMatrix(unittest.TestCase):
    """The adapter's exit code comes from delivered_as_block, and the stop record agrees with it, across the matrix."""
    EVIDENCE = {'reason_code': 'ACTION_BLOCKED', 'reason_codes': ['REQUIRED_EVIDENCE_MISSING']}
    REPLIES = [EVIDENCE, {'reason_code': 'ACTION_BLOCKED', 'reason_codes': ['REQUIRED_EVIDENCE_MISSING', 'UNSUPPORTED_POLICY']},
               {'reason_code': 'SPEC_NOT_APPROVED'}, {'reason_code': 'HUMAN_APPROVAL_REQUIRED'},
               {'reason_code': 'HOOK_INTERNAL_ERROR'}, {'reason_code': 'SOMETHING_ELSE'}]

    def setUp(self):
        import test_prompt_hook_advisories as advisories
        self.harness = advisories.AdapterHarness('run_adapter')
        self.harness.setUp()
        self.addCleanup(self.harness.doCleanups)
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def test_exit_code_and_recorded_kind_match_delivered_as_block(self):
        from workflow_lib.hook_delivery import delivered_as_block
        self.assertIn('delivered_as_block', (ROOT / 'adapters/claude-code/hook.py').read_text(encoding='utf-8'))
        for event in ('SessionStart', 'UserPromptSubmit', 'TaskCompleted'):
            for reply in self.REPLIES:
                with self.subTest(event=event, reply=reply):
                    decision = {'status': 'block', 'message': 'refused', **reply}
                    code = self.harness.run_adapter(event, reply=decision)[0]
                    blocks = delivered_as_block(event, decision)
                    self.assertEqual(code == 2, blocks)
                    stops = self.root / 'stops.jsonl'
                    if stops.exists():
                        stops.unlink()
                    host_hook._record_stops(decision, {'root': str(self.root)}, event)
                    row = json.loads(stops.read_text().splitlines()[0])
                    self.assertEqual(row.get('kind') != 'advisory', blocks, row)


class M4UnconfirmedPromptAdvisory(unittest.TestCase):
    """A prompt advisory whose delivery the adapter never confirmed (the host killed it) counts as a stop: the host's
    onFailure: block then blocked the prompt."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def evaluate(self):
        def fake(project_dir, session_id, event_name, task_id, notes):
            notes['context'].update(root=str(self.root), run_id='run', binding_id='b1')
            return {'status': 'block', 'reason_code': 'ACTION_BLOCKED', 'reason_codes': ['REQUIRED_EVIDENCE_MISSING'],
                    'message': 'evidence missing'}
        with patch.object(host_hook, '_evaluate', fake):
            return host_hook.evaluate('/project', 's1', 'UserPromptSubmit')

    def rows(self):
        return stop_taxonomy._delivery_checked(stop_taxonomy._read_jsonl(self.root / 'stops.jsonl'))

    def test_an_unconfirmed_prompt_advisory_is_a_stop(self):
        decision = self.evaluate()
        self.assertTrue(decision.get('delivery_id'))
        rows = self.rows()
        self.assertEqual(len(rows), 1)
        self.assertTrue(stop_taxonomy._is_stop(rows[0]), rows[0])

    def test_a_confirmed_prompt_advisory_stays_an_advisory(self):
        decision = self.evaluate()
        host_hook.confirm_delivery(str(self.root), decision['delivery_id'])
        rows = self.rows()
        self.assertEqual([r.get('kind') for r in rows], ['advisory'])
        self.assertFalse(stop_taxonomy._is_stop(rows[0]))

    def test_the_adapter_confirms_after_writing_the_advisory(self):
        import test_prompt_hook_advisories as advisories
        harness = advisories.AdapterHarness('run_adapter')
        harness.setUp()
        self.addCleanup(harness.doCleanups)
        seen = []
        with patch('workflow_lib.host_hook.confirm_session_delivery',
                   lambda project_dir, session_id, delivery_id: seen.append((session_id, delivery_id))):
            code, out, _ = harness.run_adapter('UserPromptSubmit', reply={
                'status': 'block', 'reason_code': 'ACTION_BLOCKED', 'reason_codes': ['REQUIRED_EVIDENCE_MISSING'],
                'message': 'evidence missing', 'delivery_id': 'd-1'})
        self.assertEqual(code, 0)
        self.assertTrue(out)
        self.assertEqual(seen, [('s1', 'd-1')])


if __name__ == '__main__':
    unittest.main()
