"""Independent live boundaries; all transports and repositories are owned fixtures."""
import argparse
import contextlib
import copy
import importlib.util
import inspect
import io
import json
import sqlite3
from pathlib import Path
import unittest
from unittest import mock

import test_review_phase_evidence_liveness as live
import test_pr_integration as pr_fixture
import test_review_authorization_final_regressions as acceptance_fixture
import test_finding_index as finding_fixture
import test_gates as gate_fixture
from workflow_lib import session_evidence, enforcement_live
from workflow_lib import review_sessions
from workflow_lib import store, sqlite_store, gates, pr_reviews, finding_index
from commands import review as review_command, pr as pr_command


class PhaseBoundaryTests(unittest.TestCase):
    def fixture(self, initialize=live.legacy_root, verdict='pass'):
        helper = live.PhaseEvidenceLivenessTests()
        self.addCleanup(helper.doCleanups)
        if verdict == 'pass':
            return helper, helper.fixture(initialize)
        original = live.review_dispatch.dispatch_workflow_review
        emitted = {}
        def dispatch(root, request, operation):
            # Set the owned transport response BEFORE the real native dispatch,
            # evidence retention and seal. Never alter an existing raw report.
            backend = live.native_runtime.CodexBackend.return_value
            report = json.loads(backend.invoke.return_value['output'])
            report['verdict'] = verdict
            if verdict == 'request-changes':
                report['findings'] = [{'id': 'OWNED-FINDING', 'severity': 'important',
                    'path': 'code.py', 'line': 1, 'evidence_refs': ['fixture:owned-source'],
                    'failure_scenario': 'Owned fixture defect.', 'impact': 'Owned incorrect result.',
                    'requested_correction': 'Apply the owned correction.'}]
            if verdict == 'block':
                report['blockers'] = [{'reason': 'Owned inspection unavailable.', 'next_action': 'Inspect owned evidence.'}]
            emitted.update(report)
            text = json.dumps(report)
            backend.invoke.return_value['output'] = text
            backend.agent_messages[-1]['text'] = text
            return original(root, request, operation)
        with mock.patch.object(live.review_dispatch, 'dispatch_workflow_review', side_effect=dispatch):
            root, package, _, receipt = helper.fixture(initialize)
        return helper, (root, package, emitted, receipt)

    def refused(self, call):
        with self.assertRaises(store.WorkflowError) as caught:
            call()
        self.assertEqual(caught.exception.code, 'NATIVE_MESSAGE_EVIDENCE_INVALID')

    def pr_fixture(self):
        helper = pr_fixture.FullPrCommandFlowTests()
        helper.setUp()
        self.addCleanup(helper.tearDown)
        helper_phase, phase = self.fixture()
        root, _, _, receipt = phase
        state = store.read_state(helper.root)
        data = copy.deepcopy(state['data'])
        data['runs']['run']['model_receipts'] = {receipt['invocation_id']: receipt}
        target = helper.root / receipt['agent_messages_ref']
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes((root / receipt['agent_messages_ref']).read_bytes())
        output = helper.root / receipt['output_ref']
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_bytes((root / receipt['output_ref']).read_bytes())
        store.transact(helper.root, state['version'], 'owned-phase-seed',
                       {'kind': 'fixture', 'payload': data})
        with mock.patch.object(review_command, 'GithubClient', return_value=helper):
            package = review_command.dispatch(argparse.Namespace(
                root=str(helper.root), run_id='run', review_command='pr-package',
                repository=str(helper.repo), operation_id='owned-pr-package'))['package']
        report = {'package_hash': package['package_hash'], 'verdict': 'pass',
                  'reviewed_files': ['a.txt'], 'findings': []}
        reviewer = {'role': 'pr', 'actor_id': 'independent', 'tool_available': True,
                    'invocation_ref': receipt['invocation_ref'],
                    'model_invocation_id': receipt['invocation_id']}
        return helper, package, report, reviewer, target

    def test_pr_live_recording_refuses_missing_evidence(self):
        helper, package, report, reviewer, target = self.pr_fixture()
        target.unlink()
        with mock.patch.object(review_command, 'GithubClient', return_value=helper):
            self.refused(lambda: review_command.dispatch(argparse.Namespace(
                root=str(helper.root), run_id='run', review_command='record',
                package_hash=package['package_hash'], actor_id=reviewer['actor_id'],
                invocation_ref=reviewer['invocation_ref'], tool_available=True,
                model_invocation_id=reviewer['model_invocation_id'],
                report_json=json.dumps(report), operation_id='owned-pr-record',
                operation_id_explicit=True)))

    def test_pr_historical_reducer_is_filesystem_free(self):
        helper, package, report, reviewer, target = self.pr_fixture()
        run = store.read_state(helper.root)['data']['runs']['run']
        review = pr_reviews.record_pr_review(run, package['package_hash'], reviewer, report)
        event = {'kind': 'review.recorded', 'payload': {'run_id': 'run', 'review': review}}
        state = store.read_state(helper.root)
        expected = copy.deepcopy(state)
        store._apply_event(expected, event)
        target.unlink()
        actual = copy.deepcopy(state)
        store._apply_event(actual, event)
        self.assertEqual(actual, expected)

    def test_pr_completion_rechecks_actual_root(self):
        helper, package, report, reviewer, target = self.pr_fixture()
        state = store.read_state(helper.root)
        run = state['data']['runs']['run']
        kwargs = {'control_root': helper.root} if 'control_root' in inspect.signature(pr_reviews.record_pr_review).parameters else {}
        review = pr_reviews.record_pr_review(run, package['package_hash'], reviewer, report, **kwargs)
        # A legacy PR can retain a phased receipt; this is owned historical input,
        # not a new admission, consent, seal, or permission shortcut.
        review['model_invocation_id'] = reviewer['model_invocation_id']
        data = copy.deepcopy(state['data'])
        data['runs']['run'].setdefault('reviews', {})['pr'] = [review]
        store.transact(helper.root, state['version'], 'owned-recorded-pr', {'kind': 'fixture', 'payload': data})
        with mock.patch.object(pr_command, 'GithubClient', return_value=helper):
            pr_command.dispatch(argparse.Namespace(root=str(helper.root), run_id='run',
                pr_command='publish', review_id=review['review_id'], operation_id='owned-publish'))
            target.unlink()
            for command, operation in (('publish', 'owned-publish'), ('complete', 'owned-complete')):
                with self.subTest(command=command):
                    call=lambda: pr_command.dispatch(argparse.Namespace(root=str(helper.root),
                        run_id='run', pr_command=command, review_id=review['review_id'], operation_id=operation))
                    if command=='publish':self.assertTrue(call()['replayed'])
                    else:self.refused(call)

    def test_final_append_guards_all_permission_events(self):
        # Exercise the shared locked-append guard, not a command preflight. Pure
        # reducers validate the remaining event schema independently.
        kinds = ('acceptance.recorded', 'delivery.recorded', 'domain.pr.delivered',
                 'domain.pr.review-published', 'review.recorded', 'domain.pr.refresh',
                 'domain.pr.open-start', 'domain.pr.open-finish', 'run.result.recorded',
                 *("domain.enforcement." + a for a in ('close-finding', 'close-canonical',
                    'consolidate-findings', 'split-findings', 'finding-disposition',
                    'session-review', 'session-complete', 'record-review-reuse')))
        for initialize in (live.legacy_root, sqlite_store.initialize_store):
            helper, fixture = self.fixture(initialize)
            self.assertEqual(helper.admit(fixture)[0], 0)
            state = store.read_state(fixture[0])
            helper.damage(fixture, 'missing')
            review = state['data']['runs']['run']['reviews']['branch'][-1]
            for kind in kinds:
                with self.subTest(storage=initialize.__name__, event=kind):
                    data = copy.deepcopy(state['data'])
                    run = data['runs']['run']
                    # Isolate phase provenance from independently tested source,
                    # protection and event-schema checks at the append boundary.
                    run.pop('enforcement_version', None)
                    run.pop('enforcement', None)
                    run['reviews'] = {role: [{**review, 'role': role, 'review_id': role + '-owned'}]
                                      for role in ('item', 'branch', 'acceptance', 'pr', 'session')}
                    payload = {'run_id': 'run', 'review': {**review, 'role': 'pr', 'review_id': 'pr-owned'},
                               'review_id': 'pr-owned', 'package_hash': review['package_hash'],
                               'acceptance': {'package_hash': review['package_hash']},
                               'delivery': {'review_id': 'pr-owned'},
                               'receipt': {'review_id': 'pr-owned'},
                               'record': {'review': {**review, 'role': 'pr', 'review_id': 'pr-owned'},
                                          'review_id': 'pr-owned', 'review_ids': ['pr-owned'],
                                          'member_closures': [{'review_id': 'pr-owned'}]}}
                    event = {'kind': kind, 'payload': {'request': payload} if kind.startswith('domain.') else payload}
                    self.refused(lambda: store._guard_enforcement_transaction({'data': data}, event, fixture[0]))

    def test_latest_acceptance_cannot_fall_back(self):
        helper, fixture = self.fixture()
        root, _, _, receipt = fixture
        run, package, older = acceptance_fixture.ReviewAuthorizationFinalRegressions().acceptance()
        latest = {**older, 'review_id': 'latest', 'model_invocation_id': receipt['invocation_id']}
        run['model_receipts'][receipt['invocation_id']] = receipt
        run['reviews']['acceptance'] = [older, latest]
        helper.damage(fixture, 'missing')
        def eligibility(subject, review, live, control_root=None):
            # Unit boundary: synthetic package/source metadata is already tested
            # separately. Phase validity is computed by the REAL native inspector.
            if live:
                try:
                    live_module.inspect_agent_messages(root, subject['model_receipts'][review['model_invocation_id']])
                except store.WorkflowError:
                    return False
            return True
        live_module = live.native_runtime
        with mock.patch.object(gates, '_review_snapshot_current', side_effect=eligibility):
            kwargs = {'control_root': root} if 'control_root' in inspect.signature(gates._review_current).parameters else {}
            self.assertFalse(any(gates._review_current(run, row, True, **kwargs) for row in (older, latest)))

    def test_gate_status_cli_passes_locator_root(self):
        helper, fixture = self.fixture()
        entry = Path(live.native_runtime.__file__).resolve().parents[1] / 'run.py'
        spec = importlib.util.spec_from_file_location('owned_gate_status_entry', entry)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        def inspect_gate(run, live=True, *, control_root=None):
            self.assertEqual(control_root, fixture[0].resolve())
            return {'stage': 'owned-probe'}
        with mock.patch.object(module, 'gate_status', side_effect=inspect_gate), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(module.main(['run', 'gate-status', '--root', str(fixture[0]), '--run-id', 'run']), 0)

    def test_finding_consumer_refuses_changed_evidence(self):
        helper, fixture = self.fixture()
        self.assertEqual(helper.admit(fixture)[0], 0)
        run = store.read_state(fixture[0])['data']['runs']['run']
        review = run['reviews']['branch'][-1]
        helper.damage(fixture, 'missing')
        kwargs = {'control_root': fixture[0]} if 'control_root' in inspect.signature(finding_index.guard_live_finding).parameters else {}
        self.refused(lambda: finding_index.guard_live_finding(run, 'finding-disposition',
                     {'review_id': review['review_id']}, **kwargs))

    def test_record_handler_replay_returns_stored_facts(self):
        helper, fixture = self.fixture()
        self.assertEqual(helper.admit(fixture, 'owned-replay')[0], 0)
        helper.damage(fixture, 'missing')
        root, package, report, receipt = fixture
        code, response = helper.command(root, 'record', '--package-hash', package['package_hash'],
            '--actor-id', 'independent', '--invocation-ref', receipt['invocation_ref'],
            '--tool-available', '--report-json', json.dumps(report), '--operation-id', 'owned-replay')
        self.assertEqual(code,0,response)
        self.assertTrue(response['replayed'])

    def test_acceptance_fresh_append_checks_evidence_and_replay_returns_facts(self):
        for initialize in (live.legacy_root, sqlite_store.initialize_store):
            for replay in (False, True):
                with self.subTest(storage=initialize.__name__, replay=replay):
                    helper, phase = self.fixture(initialize)
                    root, package, report, receipt = phase
                    run = {'id': 'run', 'status': 'active', 'actors': {'implementer': 'author'},
                           'plan': {'work_items': []}, 'review_ids': ['acceptance'],
                           'model_receipts': {receipt['invocation_id']: receipt},
                           'reviews': {'acceptance': [{**report, 'role': 'acceptance',
                               'review_id': 'acceptance', 'fresh': True,
                               'model_invocation_id': receipt['invocation_id']}]}}
                    state = store.read_state(root)
                    store.transact(root, state['version'], 'owned-acceptance-subject',
                                   {'kind': 'fixture', 'payload': {'runs': {'run': run}}})
                    acceptance = {'run_id': 'run', 'package_hash': package['package_hash'],
                                  'requirements': [], 'complete': True}
                    acceptance['acceptance_hash'] = gates.acceptance_identity(acceptance)
                    event = {'kind': 'acceptance.recorded', 'payload': {'run_id': 'run', 'acceptance': acceptance}}
                    if replay:
                        store.transact(root, store.read_state(root)['version'], 'owned-acceptance', event)
                    helper.damage(phase, 'missing')
                    # Pure replay must remain possible after the file disappears.
                    state = store.read_state(root)
                    call=lambda: store.transact(root, state['version'], 'owned-acceptance', event)
                    if replay:self.assertTrue(call()['replayed'])
                    else:self.refused(call)

    def test_finding_transactions_and_replay_in_workflow_and_session(self):
        for layout in ('legacy', 'sqlite', 'session'):
            for replay in (False, True):
                with self.subTest(layout=layout, replay=replay):
                    helper, phase = self.fixture()
                    root, _, _, receipt = phase
                    fixture = finding_fixture.FindingIndexTests()
                    subject = fixture.subject()
                    request = fixture.request()
                    subject['model_receipts'] = {receipt['invocation_id']: receipt}
                    subject['reviews']['branch'][0].update(model_invocation_id=receipt['invocation_id'],invocation_ref=receipt['invocation_ref'])
                    # Explicit synthetic legacy finding facts; no provider/seal or
                    # new-policy authorization is claimed by this fixture.
                    finding_index.consolidate_findings(subject, request)
                    if layout == 'session':
                        path = root.parent / 'owned-finding-session.sqlite'
                        review_sessions.initialize_session(path, {'id': 'owned-session',
                            'repositories': [str(root.parent / 'reviewed-repo')], 'source_identity': 'source'})
                        state = review_sessions.read_session(path)
                        state['subject'] = subject
                        with contextlib.closing(sqlite3.connect(path)) as conn, conn:
                            conn.execute('UPDATE manifest SET body=? WHERE id=1', (review_sessions._encode(state),))
                        artifacts = path.with_name(path.name + '.artifacts')
                        event = {'action': 'consolidate-findings', 'record': request}
                        def execute():
                            return review_sessions.transact_session(path, review_sessions.read_session(path)['version'],
                                                                    'owned-finding-transition', event)
                    else:
                        artifacts = root.parent / ('owned-finding-' + layout)
                        initialize = live.legacy_root if layout == 'legacy' else sqlite_store.initialize_store
                        initialize(artifacts)
                        store.transact(artifacts, 0, 'owned-finding-state',
                                       {'kind': 'fixture', 'payload': {'runs': {subject['id']: subject}}})
                        event = {'kind': 'domain.enforcement.consolidate-findings',
                                 'payload': {'request': {'run_id': subject['id'], 'record': request}}}
                        def execute():
                            return store.transact(artifacts, store.read_state(artifacts)['version'],
                                                  'owned-finding-transition', event)
                    target = artifacts / receipt['agent_messages_ref']
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes((root / receipt['agent_messages_ref']).read_bytes())
                    output = artifacts / receipt['output_ref']
                    output.parent.mkdir(parents=True, exist_ok=True)
                    output.write_bytes((root / receipt['output_ref']).read_bytes())
                    self.assertIsNotNone(live.native_runtime.inspect_agent_messages(artifacts, receipt))
                    if replay:
                        execute()
                    target.unlink()
                    if replay:self.assertTrue(execute()['replayed'])
                    else:self.refused(execute)

    def test_acceptance_producer_cannot_ignore_invalid_latest_block(self):
        helper, phase = self.fixture()
        fixture = gate_fixture.GateTests()
        fixture.setUp()
        self.addCleanup(fixture.tearDown)
        run = fixture.run
        package = live.reviews.prepare_review(run, 'acceptance', {'repo-1': {
            'location': str(fixture.repo), 'base': fixture.base, 'head': fixture.head}})
        run['review_packages'] = {package['package_hash']: package}
        older = {'role': 'acceptance', 'package_hash': package['package_hash'],
                 'review_id': 'older', 'verdict': 'pass', 'fresh': True}
        receipt = phase[3]
        latest = {**older, 'review_id': 'latest', 'verdict': 'block',
                  'model_invocation_id': receipt['invocation_id']}
        run['model_receipts'] = {receipt['invocation_id']: receipt}
        run['reviews'] = {'acceptance': [older, latest]}
        report = {'package_hash': package['package_hash'], 'requirements': [{'id': 'R1',
            'verdict': 'MET', 'citations': [{'repo_id': 'repo-1', 'path': 'src/app.py', 'line': 1}]}]}
        snapshots = {'repo-1': {'location': str(fixture.repo), 'head': fixture.head}}
        kwargs = {'control_root': phase[0]} if 'control_root' in inspect.signature(gates.accept_requirements).parameters else {}
        self.assertTrue(gates.accept_requirements(run, report, snapshots, **kwargs)['complete'])
        helper.damage(phase, 'missing')
        self.refused(lambda: gates.accept_requirements(run, report, snapshots, **kwargs))

    def test_session_completion_checks_fresh_evidence_and_keeps_cached_facts(self):
        for replay in (False, True):
            with self.subTest(replay=replay):
                helper, phase = self.fixture()
                root, package, _, receipt = phase
                repo = Path(next(iter(package['repositories'].values()))['location'])
                path = root.parent / 'owned-completion-session.sqlite'
                identity = enforcement_live.source_observation({'repositories': {
                    'repo-1': {'location': str(repo)}}})['source_identity']
                review_sessions.initialize_session(path, {'id': 'owned-session',
                    'repositories': [str(repo)], 'source_identity': identity})
                subject = review_sessions.read_session(path)['subject']
                inventory = {'paths': [], 'governing_digest': subject['governing_digest']}
                from workflow_lib.protected_changes import snapshot_protected
                from workflow_lib.document_units import digest
                review_sessions.transact_session(path, 0, 'owned-inventory', {
                    'action': 'protect-inventory', 'record': {'repo_id': 'repo-1', 'inventory': inventory,
                        'baseline': snapshot_protected(repo, inventory), 'authorization': {'approved': True,
                            'actor_id': 'fixture-human', 'reason': 'owned report-only fixture',
                            'inventory_hash': digest(inventory), 'governing_digest': subject['governing_digest']}}})
                prepared = session_evidence.prepare(path, 'owned-package')
                state = review_sessions.read_session(path)
                state['subject']['model_receipts'] = {receipt['invocation_id']: receipt}
                with contextlib.closing(sqlite3.connect(path)) as conn, conn:
                    conn.execute('UPDATE manifest SET body=? WHERE id=1', (review_sessions._encode(state),))
                artifacts = path.with_name(path.name + '.artifacts')
                for key in ('agent_messages_ref', 'output_ref'):
                    target = artifacts / receipt[key]
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes((root / receipt[key]).read_bytes())
                report = {'review_id': 'owned-review', 'package_hash': prepared['package_hash'],
                          'actor_id': 'independent', 'invocation_ref': receipt['invocation_ref'],
                          'model_invocation_id': receipt['invocation_id'], 'verdict': 'pass', 'findings': [],
                          'execution_inapplicable': {'reason': 'Owned prose-only assessment; no execution requested.',
                              'evidence_refs': ['package:' + prepared['package_hash']]}}
                session_evidence.record_review(path, report, 'owned-review')
                if replay:
                    self.assertEqual(session_evidence.complete(path, 'owned-completion')['outcome'], 'assessed')
                (artifacts / receipt['agent_messages_ref']).unlink()
                if replay:self.assertEqual(session_evidence.complete(path,'owned-completion')['outcome'],'assessed')
                else:self.refused(lambda: session_evidence.complete(path, 'owned-completion'))

    def test_all_verdict_admission_checks_phase_evidence(self):
        for initialize in (live.legacy_root, sqlite_store.initialize_store):
            for verdict in ('pass', 'request-changes', 'block'):
                with self.subTest(storage=initialize.__name__, verdict=verdict):
                    helper, phase = self.fixture(initialize, verdict)
                    root, package, report, receipt = phase
                    subject = store.read_state(root)['data']['runs']['run']
                    reviewer = {'role': 'branch', 'actor_id': 'independent', 'tool_available': True,
                                'invocation_ref': receipt['invocation_ref'], 'model_invocation_id': receipt['invocation_id']}
                    kwargs = {'control_root': root} if 'control_root' in inspect.signature(live.reviews.record_review).parameters else {}
                    self.assertEqual(live.reviews.record_review(subject, package['package_hash'], reviewer, report, **kwargs)['verdict'], verdict)
                    helper.damage(phase, 'missing')
                    code, response = helper.admit(phase)
                    self.assertNotEqual(code, 0, 'Every verdict needs live phase evidence.')
                    self.assertEqual(response.get('error'), 'NATIVE_MESSAGE_EVIDENCE_INVALID')

    def test_missing_or_foreign_trusted_root_refuses_live_validator(self):
        helper, phase = self.fixture()
        root, package, report, receipt = phase
        run = store.read_state(root)['data']['runs']['run']
        reviewer = {'role': 'branch', 'actor_id': 'independent', 'invocation_ref': receipt['invocation_ref'],
                    'model_invocation_id': receipt['invocation_id'], 'tool_available': True}
        supports_root = 'control_root' in inspect.signature(live.reviews.record_review).parameters
        good = {'control_root': root} if supports_root else {}
        self.assertEqual(live.reviews.record_review(run, package['package_hash'], reviewer, report, **good)['verdict'], 'pass')
        for selected in (None, root.parent / 'foreign-authority'):
            with self.subTest(root=str(selected)):
                kwargs = {'control_root': selected} if supports_root else {}
                self.refused(lambda: live.reviews.record_review(run, package['package_hash'], reviewer, report, **kwargs))

    def test_reuse_operation_replay_returns_original_facts(self):
        for initialize in (live.legacy_root, sqlite_store.initialize_store):
            with self.subTest(storage=initialize.__name__):
                helper, phase = self.fixture(initialize)
                code, review = helper.admit(phase)
                self.assertEqual(code, 0, review)
                root = phase[0]
                request = root.parent / 'owned-reuse-request.json'
                request.write_text(json.dumps({'id': 'owned-reuse', 'review_id': review['review_id']}))
                args = ('--input', str(request), '--operation-id', 'owned-reuse')
                code, response = helper.command(root, 'reuse', *args)
                self.assertEqual(code, 0, response)
                helper.damage(phase, 'missing')
                code, response = helper.command(root, 'reuse', *args)
                self.assertEqual(code,0,response)
                self.assertTrue(response['replayed'])
