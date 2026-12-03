"""Task 27c round 1, I2 (ruling AT1) and M2: an acceptance finding closes only through a later acceptance review on the
current source that returns `resolved` for it, or a recorded human decision. Branch and item reviews never close it.
A reused finding ID for a different finding is refused naming the ID and telling the reviewer to use a new one.

Recorded through `record_review` and the `review.recorded` reducer (the library path of `review record`)."""
import copy
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'skills/workflow/scripts'))
import test_acceptance_released_receipt_hardening as released_fixture  # noqa: E402
from workflow_lib.document_units import digest  # noqa: E402
from workflow_lib.store import WorkflowError, _apply_event, _empty  # noqa: E402

ACC = {'id': 'ACC-1', 'severity': 'important', 'path': 'test.py', 'line': 1, 'evidence_refs': ['package:x'],
       'failure_scenario': 'Root discovery was never run.', 'impact': 'R1 is unproven.',
       'requested_correction': 'Prove discovery from the root.'}

CHAIN = [['enforcement', 'propose-fix'], ['review', 'package'], ['review', 'dispatch'], ['review', 'record'],
         ['enforcement', 'close-finding']]


class AcceptanceFindingClosure(unittest.TestCase):
    def setUp(self):
        fixture = released_fixture.HardeningTests()
        self.subject, self.package, self.report, self.reviewer = fixture.released()
        self.state = _empty()
        self.state['data']['runs'] = {self.subject['id']: self.subject}

    @property
    def current(self):
        return self.state['data']['runs'][self.subject['id']]

    def record(self, verdict, findings, invocation, extra=None):
        """A new acceptance package (with closure_required as prepare_review lists it), a receipt and the record."""
        from workflow_lib.reviews import record_review, closure_pending
        from workflow_lib.adversarial_reviews import adversarial_bindings, expected_review_input_validation
        run = self.current
        package = copy.deepcopy(self.package)
        package.pop('package_hash')
        package['adversarial_bindings'] = adversarial_bindings(run, {'role': 'acceptance'})
        pending = closure_pending(run, 'acceptance')
        if pending:
            package['closure_required'] = pending
        package['nonce'] = invocation
        package['package_hash'] = digest(package)
        run['review_packages'][package['package_hash']] = package
        receipt = copy.deepcopy(run['model_receipts']['released-acceptance-call'])
        receipt.update(invocation_id=invocation, invocation_ref='fixture:' + invocation)
        receipt['scope']['package_hash'] = package['package_hash']
        receipt['review_input_validation'] = {key: expected_review_input_validation(package) for key in ('before', 'after')}
        report = {**copy.deepcopy(self.report), 'package_hash': package['package_hash'], 'verdict': verdict,
                  'findings': copy.deepcopy(findings), 'adversarial_bindings': copy.deepcopy(package['adversarial_bindings']),
                  **(extra(package) if extra else {})}
        from workflow_lib.adversarial_reviews import semantic_report_hash
        receipt['review_report_hash'] = semantic_report_hash(report)  # the sealed actual output
        run['model_receipts'][invocation] = receipt
        run['native_invocations'][invocation] = {
            'status': 'completed', 'scope': copy.deepcopy(receipt['scope']), 'decision': copy.deepcopy(receipt),
            'result': {key: copy.deepcopy(receipt.get(key)) for key in
                       ('observed', 'observation_source', 'invocation_ref', 'output_ref', 'review_input_validation', 'review_report_hash')}}
        reviewer = {**self.reviewer, 'invocation_ref': receipt['invocation_ref'], 'model_invocation_id': invocation}
        review = record_review(run, package['package_hash'], reviewer, report)
        _apply_event(self.state, {'kind': 'review.recorded', 'payload': {'run_id': run['id'], 'review': review}})
        return review, package

    def correct(self):
        from workflow_lib.finding_closure import propose_correction
        run = self.current
        updated = propose_correction(run, {'finding_id': 'ACC-1', 'source_identity': run['source_identity'], 'proof_ids': [],
                                           'rationale': 'Discovery now runs from the root.'})
        self.state['data']['runs'][run['id']] = updated

    def close(self, review_id):
        from workflow_lib.enforcement_events import apply_enforcement
        run = self.current
        updated = apply_enforcement(run, 'close-finding', {'finding_id': 'ACC-1', 'review_id': review_id})
        self.state['data']['runs'][run['id']] = updated

    def acc_status(self):
        return next(f for f in self.current['unresolved_findings'] if f['id'] == 'ACC-1')['status']

    def test_an_acceptance_re_review_closes_its_finding(self):
        self.record('request-changes', [ACC], 'acc-1')
        self.assertEqual(self.acc_status(), 'open')
        from workflow_lib.gates import gate_status
        self.assertIn('ACC-1', gate_status(self.current, live=False)['blocking_findings'])
        self.correct()
        before = gate_status(self.current, live=False)
        self.assertFalse(before['can_advance'])
        self.assertEqual(before['blocking_findings'], ['ACC-1'])
        from workflow_lib.finding_closure import finding_hash
        finding = next(f for f in self.current['unresolved_findings'] if f['id'] == 'ACC-1')
        review, package = self.record('pass', [], 'acc-2', lambda package: {'closure_dispositions': [{
            'finding_id': 'ACC-1', 'disposition': 'resolved', 'source_identity': self.current['source_identity'],
            'finding_hash': finding_hash(finding), 'obligations': ['ACC-1'], 'proof_ids': [],
            'execution_inapplicable': {'reason': 'The correction is a discovery setting, checked in the package.',
                                       'evidence_refs': ['package:' + package['package_hash']]}}]})
        self.assertEqual([row['finding_id'] for row in package['closure_required']], ['ACC-1'])
        self.close(review['review_id'])
        self.assertEqual(self.acc_status(), 'resolved')
        self.assertEqual(gate_status(self.current, live=False)['blocking_findings'], [])
        # Round 2 R5: with the finding closed, nothing the finding held back blocks the run any more. The fixture's run
        # has no delivery evidence, so compare against the same run with the finding never raised.
        after = gate_status(self.current, live=False)
        clean = copy.deepcopy(self.current)
        clean['unresolved_findings'] = [f for f in clean['unresolved_findings'] if f['id'] != 'ACC-1']
        baseline = gate_status(clean, live=False)
        self.assertEqual((after['stage'], after['can_advance']), (baseline['stage'], baseline['can_advance']))
        self.assertNotIn('next_action', after)

    def test_a_branch_review_cannot_close_it(self):
        from workflow_lib.reviews import closure_pending
        self.record('request-changes', [ACC], 'acc-1')
        self.correct()
        self.assertEqual(closure_pending(self.current, 'branch'), [], 'a branch package never lists an acceptance finding')
        self.assertEqual(closure_pending(self.current, 'item', 'W1'), [])
        from workflow_lib.finding_closure import finding_hash
        finding = next(f for f in self.current['unresolved_findings'] if f['id'] == 'ACC-1')
        branch = {'review_id': 'branch-sec', 'role': 'branch', 'perspective': 'security', 'actor_id': 'b', 'invocation_ref': 'x',
                  'verdict': 'pass', 'package_hash': self.package['package_hash'],
                  'closure_dispositions': [{'finding_id': 'ACC-1', 'disposition': 'resolved', 'source_identity': self.current['source_identity'],
                                            'finding_hash': finding_hash(finding), 'obligations': ['ACC-1'], 'proof_ids': []}]}
        self.current['reviews'].setdefault('branch', []).append(branch)
        with self.assertRaises(WorkflowError) as raised:
            self.close('branch-sec')
        self.assertIn('acceptance', str(raised.exception))
        self.assertEqual(self.acc_status(), 'open')

    def disposition(self, role, kind):
        """A recorded review of ``role`` whose finding_dispositions reject or resolve ACC-1 (round 2 R1)."""
        from workflow_lib.finding_closure import finding_hash
        from workflow_lib.finding_index import record_disposition
        from workflow_lib.implementation_contracts import authority_refs
        finding = next(f for f in self.current['unresolved_findings'] if f['id'] == 'ACC-1')
        row = {'id': 'D1', 'finding_id': 'ACC-1', 'disposition': kind, 'finding_hash': finding_hash(finding),
               'source_identity': self.current['source_identity'], 'reason': 'Not required by the approved rule.',
               'evidence_refs': ['package:x'], 'authority_refs': sorted(authority_refs(self.current, {}))[:1]}
        review = {'review_id': role + '-disposer', 'role': role, 'perspective': 'security', 'actor_id': role + '-r',
                  'invocation_ref': 'x', 'verdict': 'pass', 'package_hash': self.package['package_hash'],
                  'finding_dispositions': [row], **({'item_id': 'W1'} if role == 'item' else {})}
        self.current['reviews'].setdefault(role, []).append(review)
        from unittest import mock
        with mock.patch('workflow_lib.finding_index._recorded_review', return_value=(review, self.package)):
            return record_disposition(self.current, {'review_id': review['review_id'], 'disposition_id': 'D1', 'finding_id': 'ACC-1'})

    def test_a_branch_or_item_review_cannot_reject_or_resolve_it(self):
        self.record('request-changes', [ACC], 'acc-1')
        for role in ('branch', 'item'):
            for kind in ('rejected', 'resolved'):
                with self.subTest(role=role, kind=kind):
                    with self.assertRaises(WorkflowError) as raised:
                        self.disposition(role, kind)
                    if kind == 'rejected':
                        self.assertEqual(raised.exception.details.get('finding_id'), 'ACC-1')
                        self.assertIn('acceptance', raised.exception.details.get('rule', ''))
        self.assertEqual(self.acc_status(), 'open')
        from workflow_lib.recovery import attach
        steps = attach(raised.exception.code, raised.exception.details,
                       {'root': '/c', 'run_id': self.current['id'], 'argv': ['enforcement', 'finding-disposition']})['recovery']
        self.assertIn('ACC-1', steps[0]['note'])
        # Ruling AT2 (round 3 S1): on an enforced run the only recovery is a later acceptance review on the current source;
        # `run resolve-finding` is refused on every enforced run, so it is never offered there.
        self.assertTrue(raised.exception.details.get('enforced'))
        self.assertNotIn('resolve-finding', str(steps))
        # Round 4 T1: the complete chain the acceptance report credits, in order. The finding has no correction on the
        # current source yet, so it starts with propose-fix.
        self.assertEqual([s['argv'][:2] for s in steps], CHAIN)
        package = steps[1]['argv']
        self.assertEqual(package[package.index('--role') + 1], 'acceptance')

    def test_the_recovery_runs_on_an_enforced_run(self):
        # Round 3 S1: following the recovery (a later acceptance review on the current source that disposes of the
        # finding) is accepted on this enforced run, while the dropped alternative is refused there.
        from workflow_lib.action_policy import enforcement_version
        from workflow_lib.gates import resolve_finding
        self.record('request-changes', [ACC], 'acc-1')
        self.assertIsNotNone(enforcement_version(self.current))
        with self.assertRaises(WorkflowError) as raised:
            resolve_finding(self.current, 'ACC-1', 'wayne', 'decided', ['message-1'])
        self.assertEqual(raised.exception.code, 'INDEPENDENT_CLOSURE_REQUIRED')
        with self.assertRaises(WorkflowError):
            self.disposition('branch', 'rejected')
        updated = self.disposition('acceptance', 'rejected')
        self.assertEqual(next(f for f in updated['unresolved_findings'] if f['id'] == 'ACC-1')['status'], 'rejected')

    def refused_recovery(self):
        """The recovery the enforced run prints when a branch review tries to reject ACC-1."""
        from workflow_lib.recovery import attach
        with self.assertRaises(WorkflowError) as raised:
            self.disposition('branch', 'rejected')
        self.assertEqual(raised.exception.code, 'FINDING_INDEX_BLOCKED')
        context = {'root': '/c', 'run_id': self.current['id'], 'argv': ['enforcement', 'finding-disposition', '--root', '/c',
                                                                         '--input', 'd.json', '--operation-id', 'op-1']}
        return attach(raised.exception.code, raised.exception.details, context)['recovery'], context

    def test_the_chain_omits_propose_fix_once_a_correction_is_current(self):
        # Round 4 T1: propose-fix is named only while the finding has no recorded fix on the current source.
        self.record('request-changes', [ACC], 'acc-1')
        self.correct()
        steps, _ = self.refused_recovery()
        self.assertEqual([s['argv'][:2] for s in steps], CHAIN[1:])

    def test_every_printed_step_parses(self):
        # Round 4 T1: every argv in the chain (and any `then`) goes through the real parser, with real operation ids.
        import run as devflow_run
        self.record('request-changes', [ACC], 'acc-1')
        steps, _ = self.refused_recovery()
        parser = devflow_run.build_parser()
        ops = []
        for step in steps:
            self.assertEqual(step['kind'], 'command', step)
            for argv in [step['argv']] + ([step['then']] if step.get('then') else []):
                parser.parse_args(argv)
                ops.append(argv[argv.index('--operation-id') + 1])
        self.assertNotIn('<new-operation-id>', str(steps))
        self.assertEqual(len(set(ops)), len(ops), 'each step has its own operation id')
        self.assertFalse([op for op in ops if op.startswith('<')], 'the run is known: no placeholder operation id')
        self.assertTrue(all(self.current['id'] in op for op in ops), ops)

    def test_following_the_chain_closes_the_finding(self):
        # Round 4 T1: follow the printed chain in order on the enforced fixture. Each step goes through its library path
        # (the real-CLI review fixtures are unenforced and carry no acceptance finding): propose-fix through
        # apply_enforcement, package and record as prepare_review and record_review build them with the dispatch receipt
        # in between, and close-finding through apply_enforcement.
        from workflow_lib.enforcement_events import apply_enforcement
        from workflow_lib.finding_closure import finding_hash
        from workflow_lib.gates import gate_status
        self.record('request-changes', [ACC], 'acc-1')
        steps, _ = self.refused_recovery()
        self.assertEqual([s['argv'][:2] for s in steps], CHAIN)
        run = self.current
        self.state['data']['runs'][run['id']] = apply_enforcement(run, 'propose-fix', {
            'finding_id': 'ACC-1', 'source_identity': run['source_identity'], 'proof_ids': [],
            'rationale': 'Discovery now runs from the root.'})
        finding = next(f for f in self.current['unresolved_findings'] if f['id'] == 'ACC-1')
        review, package = self.record('pass', [], 'acc-2', lambda package: {'closure_dispositions': [{
            'finding_id': 'ACC-1', 'disposition': 'resolved', 'source_identity': self.current['source_identity'],
            'finding_hash': finding_hash(finding), 'obligations': ['ACC-1'], 'proof_ids': [],
            'execution_inapplicable': {'reason': 'The correction is a discovery setting, checked in the package.',
                                       'evidence_refs': ['package:' + package['package_hash']]}}]})
        self.assertEqual([row['finding_id'] for row in package['closure_required']], ['ACC-1'])
        self.close(review['review_id'])
        self.assertEqual(self.acc_status(), 'resolved')
        after = gate_status(self.current, live=False)
        self.assertEqual(after['blocking_findings'], [])
        clean = copy.deepcopy(self.current)
        clean['unresolved_findings'] = [f for f in clean['unresolved_findings'] if f['id'] != 'ACC-1']
        baseline = gate_status(clean, live=False)
        self.assertEqual((after['stage'], after['can_advance']), (baseline['stage'], baseline['can_advance']))

    def test_the_stop_is_agent_recovered_when_its_final_step_succeeds(self):
        # Round 4 T1: the acceptance report credits the stop once the chain's final command (close-finding) succeeds,
        # and not when the agent stops after dispatch or record.
        from workflow_lib.stop_taxonomy import classify_stop
        self.record('request-changes', [ACC], 'acc-1')
        steps, context = self.refused_recovery()
        stop = {'source': 'cli', 'operation_id': 'op-1', 'run_id': self.current['id'], 'reason_code': 'FINDING_INDEX_BLOCKED',
                'argv': context['argv'], 'recovery': steps, 'result': 'error'}
        later = [{'operation_id': 'later-%d' % n, 'run_id': self.current['id'], 'argv': step['argv'], 'result': 'ok'}
                 for n, step in enumerate(steps)]
        verdict = classify_stop(stop, later)
        self.assertEqual(verdict['class'], 'agent-recovered', verdict)
        self.assertEqual(verdict['resolved_by']['command'], 'enforcement close-finding')
        self.assertEqual(classify_stop(stop, later[:-1])['class'], 'defect')

    def test_an_unenforced_run_keeps_the_person_alternative(self):
        from workflow_lib.recovery import attach
        steps = attach('FINDING_INDEX_BLOCKED', {'finding_id': 'ACC-1', 'review_role': 'branch', 'rule': 'r', 'enforced': False},
                       {'root': '/c', 'run_id': 'run', 'argv': ['enforcement', 'finding-disposition']})['recovery']
        self.assertIn('resolve-finding', str(steps))

    def test_an_acceptance_review_can_reject_it(self):
        self.record('request-changes', [ACC], 'acc-1')
        updated = self.disposition('acceptance', 'rejected')
        self.assertEqual(next(f for f in updated['unresolved_findings'] if f['id'] == 'ACC-1')['status'], 'rejected')

    def test_a_reused_id_for_another_finding_is_refused_naming_it(self):
        self.record('request-changes', [ACC], 'acc-1')
        other = {**ACC, 'failure_scenario': 'A different gap.'}
        with self.assertRaises(WorkflowError) as raised:
            self.record('request-changes', [other], 'acc-2')
        exc = raised.exception
        self.assertEqual(exc.details.get('finding_id'), 'ACC-1')
        from workflow_lib.recovery import attach
        steps = attach(exc.code, exc.details, {'root': '/c', 'run_id': self.current['id'],
                                               'argv': ['review', 'record', '--root', '/c']})['recovery']
        self.assertEqual(steps[0]['argv'][:2], ['review', 'dispatch'])
        self.assertIn('new', str(steps[0]['inputs']).lower())
        self.assertIn('ACC-1', str(steps[0]))

    def test_an_acceptance_finding_with_a_missing_field_is_named(self):
        broken = {k: v for k, v in ACC.items() if k != 'failure_scenario'}
        with self.assertRaises(WorkflowError) as raised:
            self.record('request-changes', [broken], 'acc-1')
        self.assertEqual(raised.exception.details.get('field'), 'findings[0].failure_scenario')
        self.assertTrue(raised.exception.details.get('rule'))


if __name__ == '__main__':
    unittest.main()
