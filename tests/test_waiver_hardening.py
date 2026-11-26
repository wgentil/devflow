"""GATE-1: a finding waiver is independence-checked and provenance-bound.

`gates.waive_finding` and the `finding.waived` reducer refuse a waiver whose actor is an
implementer (`implementer_actors`), any recorded run actor (`actors.values()`) or a reviewer
(`reviewer_actors`) with `WAIVER_INDEPENDENCE_REQUIRED`; require `provenance.kind ==
'user-message'` with a non-empty `ref`; and under review policy v1 refuse waiving a critical or
important finding (those go through `finding-disposition rejected` with authority). A waived
finding stays visible in readiness (`gate_status`) output with the `waiver` reason code.
"""
import contextlib
import copy
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/workflow/scripts'))
import run as entry  # noqa: E402
from workflow_lib import sqlite_store, store  # noqa: E402
from workflow_lib.gates import gate_status, waive_finding  # noqa: E402
from workflow_lib.review_policy import new_review_policy  # noqa: E402
from workflow_lib.store import WorkflowError, _apply_event  # noqa: E402

USER = {'kind': 'user-message', 'ref': 'this-thread:user-waives-finding'}


def _run(policy=True):
    findings = [{'id': 'F-' + severity, 'severity': severity, 'mandatory': True, 'status': 'open'}
                for severity in ('critical', 'important', 'minor')]
    run = {'id': 'run', 'status': 'active', 'state_version': 0, 'active_attempt': None, 'items': {},
           'plan': {'spec_hash': 'fixture', 'work_items': []}, 'unresolved_findings': findings,
           'reviews': {}, 'unavailable_gates': [],
           'implementer_actors': ['implementer-a'], 'actors': {'implementer': 'implementer-b', 'owner': 'run-owner'},
           'reviewer_actors': ['reviewer-a']}
    if policy:
        run['review_policy'] = new_review_policy()
    return run


def _authorization(finding_id, actor_id='independent-user', provenance=USER):
    value = {'approved': True, 'run_id': 'run', 'finding_id': finding_id, 'scope': 'run',
             'actor_id': actor_id, 'reason': 'Accepted risk for this run.'}
    if provenance is not None:
        value['provenance'] = copy.deepcopy(provenance)
    return value


class HardeningTests(unittest.TestCase):
    def refused(self, run, finding_id, authorization, code):
        """Both the command path and the journal reducer refuse with `code`."""
        with self.assertRaises(WorkflowError) as caught:
            waive_finding(run, finding_id, authorization)
        self.assertEqual(caught.exception.code, code, (finding_id, authorization))
        state = {'data': {'runs': {'run': copy.deepcopy(run)}}}
        with self.assertRaises(WorkflowError) as caught:
            _apply_event(state, {'kind': 'finding.waived', 'payload': {'run_id': 'run', 'finding_id': finding_id,
                                                                       'authorization': authorization}})
        self.assertEqual(caught.exception.code, code, ('reducer', finding_id, authorization))
        self.assertEqual(state['data']['runs']['run']['unresolved_findings'], run['unresolved_findings'])

    def accepted(self, run, finding_id, authorization):
        waived = waive_finding(run, finding_id, authorization)
        state = {'data': {'runs': {'run': copy.deepcopy(run)}}}
        _apply_event(state, {'kind': 'finding.waived', 'payload': {'run_id': 'run', 'finding_id': finding_id,
                                                                   'authorization': authorization}})
        for value in (waived, state['data']['runs']['run']):
            finding = next(f for f in value['unresolved_findings'] if f['id'] == finding_id)
            self.assertEqual((finding['status'], finding['waiver']), ('waived', authorization))
        return waived

    def test_implementer_critical_waiver_refused(self):
        run = _run()
        # Independence: an implementer, any recorded run actor or a reviewer cannot waive.
        for actor in ('implementer-a', 'implementer-b', 'run-owner', 'reviewer-a'):
            for finding_id in ('F-critical', 'F-minor'):
                with self.subTest(actor=actor, finding=finding_id):
                    self.refused(run, finding_id, _authorization(finding_id, actor), 'WAIVER_INDEPENDENCE_REQUIRED')

        # Provenance: the waiver must come from a user message with a non-empty reference.
        for provenance in (None, {}, {'kind': 'agent', 'ref': 'x'}, {'kind': 'user-message'},
                           {'kind': 'user-message', 'ref': ''}, {'kind': 'user-message', 'ref': '   '}, 'user-message'):
            with self.subTest(provenance=provenance):
                self.refused(run, 'F-minor', _authorization('F-minor', provenance=provenance), 'WAIVER_PROVENANCE_REQUIRED')

        # Review policy v1: critical and important findings cannot be waived (route through a rejected disposition).
        for finding_id in ('F-critical', 'F-important'):
            with self.subTest(policy='v1', finding=finding_id):
                self.refused(run, finding_id, _authorization(finding_id), 'WAIVER_SEVERITY_FORBIDDEN')
        legacy = _run(policy=False)
        self.accepted(legacy, 'F-critical', _authorization('F-critical'))

        # An independent, user-provenanced waiver of a minor v1 finding is accepted and stays visible in readiness.
        waived = self.accepted(run, 'F-minor', _authorization('F-minor'))
        status = gate_status(waived, live=False)
        self.assertNotIn('F-minor', status['blocking_findings'])
        self.assertEqual(status.get('waived_findings'), [{'id': 'F-minor', 'reason_code': 'waiver'}], status)
        self.assertNotIn('waived_findings', gate_status(run, live=False))

        # The real CLI entry point refuses the implementer's waiver of a critical finding and appends nothing.
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name) / 'control'
        sqlite_store.initialize_store(root)
        store.transact(root, 0, 'fixture-seed', {'kind': 'fixture', 'payload': {'runs': {'run': _run()}}})
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            code = entry.main(['run', 'waive-finding', '--root', str(root), '--run-id', 'run', '--finding-id', 'F-critical',
                               '--authorization-json', json.dumps(_authorization('F-critical', 'implementer-a')),
                               '--operation-id', 'gate1-implementer-waiver'])
        value = json.loads(out.getvalue().strip().splitlines()[-1])
        self.assertEqual((code, value.get('error')), (2, 'WAIVER_INDEPENDENCE_REQUIRED'), value)
        self.assertEqual(store.read_state(root)['version'], 1)

    def test_reviewer_actor_waiver_refused(self):
        run = _run()
        self.refused(run, 'F-minor', _authorization('F-minor', 'reviewer-a'), 'WAIVER_INDEPENDENCE_REQUIRED')

    def test_waiver_without_user_provenance_refused(self):
        run = _run()
        for provenance in (None, {'kind': 'agent', 'ref': 'x'}, {'kind': 'user-message', 'ref': ''}):
            with self.subTest(provenance=provenance):
                self.refused(run, 'F-minor', _authorization('F-minor', provenance=provenance), 'WAIVER_PROVENANCE_REQUIRED')

    def test_important_waiver_forbidden_under_v1(self):
        self.refused(_run(), 'F-important', _authorization('F-important'), 'WAIVER_SEVERITY_FORBIDDEN')
        self.accepted(_run(policy=False), 'F-important', _authorization('F-important'))

    def test_waived_finding_listed_in_gate_status(self):
        waived = self.accepted(_run(), 'F-minor', _authorization('F-minor'))
        status = gate_status(waived, live=False)
        self.assertEqual(status.get('waived_findings'), [{'id': 'F-minor', 'reason_code': 'waiver'}], status)
        self.assertNotIn('F-minor', status['blocking_findings'])

    def _journal_root(self, events):
        """A control root whose stored journal holds `events`, read back by the real replay."""
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name) / 'control'
        journal = root / 'events'
        journal.mkdir(parents=True)
        for sequence, (kind, payload) in enumerate(events, 1):
            (journal / f'{sequence:08d}.json').write_text(json.dumps(
                {'schema_version': store.STATE_SCHEMA_VERSION, 'sequence': sequence,
                 'operation_id': f'op-{sequence}', 'kind': kind, 'payload': payload}), encoding='utf-8')
        return root

    def _legacy_waiver_events(self):
        legacy = {'approved': True, 'run_id': 'run', 'finding_id': 'F-critical', 'scope': 'run',
                  'actor_id': 'implementer-a', 'reason': 'Recorded before GATE-1.'}
        return [('fixture', {'runs': {'run': _run()}}),
                ('finding.waived', {'run_id': 'run', 'finding_id': 'F-critical', 'authorization': legacy})], legacy

    def test_existing_journal_without_waivers_replays_unchanged(self):
        events = [('fixture', {'runs': {'run': _run()}})]
        state, _ = store._read_journal(self._journal_root(events))
        self.assertEqual(state['version'], 1)
        findings = state['data']['runs']['run']['unresolved_findings']
        self.assertEqual(findings, _run()['unresolved_findings'])
        self.assertNotIn('waived_findings', gate_status(state['data']['runs']['run'], live=False))

    def test_legacy_waiver_without_provenance_replays(self):
        events, legacy = self._legacy_waiver_events()
        state, _ = store._read_journal(self._journal_root(events))
        finding = next(f for f in state['data']['runs']['run']['unresolved_findings'] if f['id'] == 'F-critical')
        self.assertEqual((finding['status'], finding['waiver']), ('waived', legacy))

    def test_new_reducer_path_waiver_without_provenance_refused(self):
        events, legacy = self._legacy_waiver_events()
        state = {'data': {'runs': {'run': _run()}}}
        with self.assertRaises(WorkflowError) as caught:
            _apply_event(state, {'kind': 'finding.waived', 'payload': {
                'run_id': 'run', 'finding_id': 'F-minor', 'authorization': _authorization('F-minor', provenance=None)}})
        self.assertEqual(caught.exception.code, 'WAIVER_PROVENANCE_REQUIRED')


if __name__ == '__main__':
    unittest.main()
