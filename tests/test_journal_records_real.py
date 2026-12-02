"""AUT-10 (task 27a round 3): `journal_records` reads the events the real commands and reducers write, and a decision command's
telemetry row names the journal operation id it committed, so a derived id (document approve) still times its record."""
import contextlib
import copy
import io
import json
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/workflow/scripts'))
sys.path.insert(0, str(ROOT / 'tests'))
import run as devflow_run
sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_stop_taxonomy import defects_of, passes_once_delivered  # noqa: E402
from workflow_lib.recovery import attach
from workflow_lib.stop_taxonomy import acceptance_report, journal_records
from workflow_lib.store import read_state, transact
from workflow_lib.telemetry import record_offload

RUN = 'run-acc-1'
HUMAN = {'kind': 'user-message', 'ref': 'this-thread:user-decision'}


def cli(*argv):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = devflow_run.main([str(a) for a in argv])
    return code, json.loads(out.getvalue())


class DocumentApprovalIsTimed(unittest.TestCase):
    def test_a_document_refusal_is_resolved_by_the_real_document_approve(self):
        import test_document_approvals as documents
        case = documents.DocumentApprovalTests('test_replay_is_pure')
        case.setUp()
        self.addCleanup(case.tmp.cleanup)
        case.write('rules.md', '## A: Rule\nchanged\n')
        transact(case.root, read_state(case.root)['version'], 'runs', {'kind': 'test.setup', 'payload': {'runs': {RUN: {'id': RUN, 'status': 'active'}}}})
        stop = attach('DOCUMENT_APPROVAL_REQUIRED', {'repo_id': 'p', 'path': 'rules.md'}, {'root': str(case.root), 'run_id': RUN})
        self.assertEqual([e['decision'] for e in stop['recovery'] if e['kind'] == 'human-decision'], ['document-approval'])
        record_offload(case.root, {'operation_id': 'refused-1', 'operation': 'run.next', 'duration_ms': 1, 'result': 'error', 'input_bytes': 0,
                                   'output_bytes': 1, 'run_id': RUN, 'argv': ['run', 'next', '--root', str(case.root), '--run-id', RUN],
                                   'reason_code': 'DOCUMENT_APPROVAL_REQUIRED', 'recovery': stop['recovery'], 'ts': '2026-11-01T00:00:00.000000Z'})
        code, proposal = cli('document', 'propose', '--root', case.root, '--repo-id', 'p', '--paths', 'rules.md')
        self.assertEqual(code, 0, proposal)
        code, approved = cli('document', 'approve', '--root', case.root, '--proposal-hash', proposal['proposal_hash'], '--actor-id', 'wayne')
        self.assertEqual(code, 0, approved)
        records = journal_records(case.root, RUN)
        self.assertEqual([(r['kind'], r['subject']) for r in records], [('document-approval', proposal['proposal_hash'])])
        report = acceptance_report(case.root, RUN, approval_limits={'(run)': 1})
        self.assertEqual(defects_of(report), [], report)
        self.assertEqual(report['human_approvals_per_item'], {'(run)': 1})
        refused = [s for s in report['stops'] if s.get('reason_code') == 'DOCUMENT_APPROVAL_REQUIRED']
        self.assertEqual([(s['class'], s['resolved_by']) for s in refused], [('human-approval', records[0]['op'])])
        self.assertTrue(passes_once_delivered(report), report)


class ExtractorReadsRealEvents(unittest.TestCase):
    def test_inventory_and_protected_change_from_the_real_commands(self):
        import test_protected_change_commands as commands
        case = commands.RunCommandTests('test_approve_command_records_the_proposed_content_and_survives_the_commit')
        case.setUp()
        self.addCleanup(case.doCleanups)
        records = journal_records(case.root, 'r')
        self.assertEqual([(r['kind'], r['subject']) for r in records],
                         [('protection-inventory-approval', 'repo'), ('protected-change-approval', case.observation_hash)])
        self.assertEqual([r['op'] for r in records], ['inventory', 'approval'])

    def test_reviewer_authorization_from_the_authorize_event(self):
        import test_review_dispatch as dispatch
        from test_review_authorizations import selection
        from workflow_lib import review_authorizations as auth
        case = dispatch.ReviewDispatchTests('test_public_dispatch_reports_missing_mapping_without_a_provider')
        self.addCleanup(case.doCleanups)
        root, repo, request, backend = case.native_fixture()
        run = read_state(root)['data']['runs']['run']
        proposal = auth.propose_authorization(run, {**selection(), 'model': 'small-sounding-preferred'})
        transact(root, read_state(root)['version'], 'authorize-1', {'kind': 'domain.enforcement.review-model-authorize', 'payload': {'request': {
            'run_id': 'run', 'record': {'proposal': proposal, 'confirmed_hash': proposal['proposal_hash'], 'actor_id': 'fixture-human', 'provenance': HUMAN}}}})
        self.assertEqual([(r['kind'], r['subject'], r['op']) for r in journal_records(root, 'run')],
                         [('reviewer-authorization', proposal['proposal_hash'], 'authorize-1')])

    def seeded(self, run):
        from control_store_fixtures import legacy_root
        import tempfile
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = legacy_root(Path(temp.name))
        transact(root, 0, 'seed', {'kind': 'fixture', 'payload': {'runs': {run['id']: run}}})
        return root

    def test_a_waiver_counts_under_its_findings_item(self):
        run = {'id': 'run', 'status': 'active', 'state_version': 0, 'active_attempt': None, 'items': {}, 'plan': {'spec_hash': 'f', 'work_items': []},
               'unresolved_findings': [{'id': 'F1', 'severity': 'minor', 'mandatory': True, 'status': 'open', 'item_id': 'W1'}], 'reviews': {},
               'unavailable_gates': [], 'implementer_actors': ['i'], 'actors': {'implementer': 'i2'}, 'reviewer_actors': ['r']}
        root = self.seeded(run)
        transact(root, 1, 'waive-1', {'kind': 'finding.waived', 'payload': {'run_id': 'run', 'finding_id': 'F1', 'authorization': {
            'approved': True, 'run_id': 'run', 'finding_id': 'F1', 'scope': 'run', 'actor_id': 'wayne', 'reason': 'ok', 'provenance': HUMAN}}})
        self.assertEqual([(r['kind'], r['subject'], r['item']) for r in journal_records(root, 'run')], [('waiver-provenance', 'F1', 'W1')])

    def test_a_pr_decision_by_a_finding_owner_is_counted_without_provenance(self):
        from workflow_lib.pr_reviews import record_pr_human_decision
        run = {'id': 'run', 'status': 'active', 'state_version': 0, 'pending_pr': {'pr_id': '1', 'head_sha': 'h'},
               'review_packages': {'ph': {'package_hash': 'ph', 'role': 'pr', 'pr_id': '1', 'head_sha': 'h'}},
               'reviews': {'pr': [{'package_hash': 'ph', 'review_id': 'rv', 'verdict': 'human-decision-required', 'actor_id': 'rev', 'findings': [
                   {'id': 'finding', 'owner': 'human', 'options': [{'choice': 'change', 'effect': 'request-changes', 'consequence': 'x'}]}]}]},
               'actors': {'implementer': 'impl'}}
        root = self.seeded(run)
        decision = record_pr_human_decision(run, 'ph', 'human', 'finding', 'change', 'because')
        self.assertNotIn('provenance', decision)
        transact(root, 1, 'pr-decision-1', {'kind': 'domain.pr.human-decision', 'payload': {'request': {'run_id': 'run', 'decision': decision}}})
        self.assertEqual([(r['kind'], r['subject'], r['op']) for r in journal_records(root, 'run')],
                         [('external-finding-decision', 'finding', 'pr-decision-1')])

    def test_a_question_answer_counts_under_the_questions_item(self):
        import test_review_dispatch as dispatch
        case = dispatch.ReviewDispatchTests('test_public_dispatch_reports_missing_mapping_without_a_provider')
        self.addCleanup(case.doCleanups)
        root, repo, request, backend = case.native_fixture()
        run = read_state(root)['data']['runs']['run']
        transact(root, read_state(root)['version'], 'question-1', {'kind': 'domain.enforcement.question', 'payload': {'request': {'run_id': 'run', 'record': {
            'id': 'q1', 'text': 'Is the info finding material?', 'scope': ['W1'], 'source_identity': run['source_identity'], 'spec_hash': run['plan']['spec_hash']}}}})
        transact(root, read_state(root)['version'], 'answer-1', {'kind': 'domain.enforcement.answer', 'payload': {'request': {'run_id': 'run', 'record': {
            'id': 'q1', 'question_version': 1, 'answer': 'Not material', 'actor_id': 'wayne', 'spec_hash': run['plan']['spec_hash'],
            'material': False, 'provenance': HUMAN}}}})
        self.assertEqual([(r['kind'], r['subject'], r['item'], r['op']) for r in journal_records(root, 'run')],
                         [('reviewer-question-answer', 'q1', 'W1', 'answer-1')])

    def test_a_test_change_approval_with_a_derived_operation_id_is_a_protected_change_decision(self):
        run = {'id': 'run', 'status': 'active', 'test_change_proposals': {'p1': {'id': 'p1', 'item_id': 'W1', 'proposal_hash': 'ph', 'status': 'proposed'}}}
        root = self.seeded(run)
        derived = 'test-change:approve:run:p1:wayne'  # the id `build test-change approve` derives when none is given
        transact(root, 1, derived, {'kind': 'test.change.approved', 'payload': {'run_id': 'run', 'proposal_id': 'p1', 'approval': {
            'approved': True, 'proposal_id': 'p1', 'proposal_hash': 'ph', 'actor_id': 'wayne'}}})
        self.assertEqual([(r['kind'], r['subject'], r['item'], r['op']) for r in journal_records(root, 'run')],
                         [('protected-change-approval', 'p1', 'W1', derived)])


class TelemetryNamesTheJournalIds(unittest.TestCase):
    def test_a_command_row_lists_the_ids_it_committed_and_a_replay_adds_none(self):
        import test_document_approvals as documents
        case = documents.DocumentApprovalTests('test_replay_is_pure')
        case.setUp()
        self.addCleanup(case.tmp.cleanup)
        case.write('rules.md', '## A: Rule\nchanged\n')
        _, proposal = cli('document', 'propose', '--root', case.root, '--repo-id', 'p', '--paths', 'rules.md')
        for _ in range(2):
            cli('document', 'approve', '--root', case.root, '--proposal-hash', proposal['proposal_hash'], '--actor-id', 'wayne')
        rows = [json.loads(line) for line in (case.root / 'offload.jsonl').read_text(encoding='utf-8').splitlines()]
        approvals = [row for row in rows if row['argv'][:2] == ['document', 'approve']]
        self.assertEqual([row.get('journal_operation_ids') for row in approvals], [['document-approval:' + proposal['proposal_hash']], None])
        self.assertNotEqual(approvals[0]['operation_id'], 'document-approval:' + proposal['proposal_hash'])


if __name__ == '__main__':
    unittest.main()
