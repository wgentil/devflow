"""GATE-8: Claude reviewers whose effort is declared, not observed.

The Claude CLI is replaced by a labeled in-process transport double at the
``run_bounded`` boundary, so the real ``ClaudeBackend`` adapter, coordinator,
reducers and admission code run. No live model is called. Codex is made
unavailable for the Claude-only walkthrough.
"""
import copy
import json
import ntpath
import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'skills/workflow/scripts'))
import platform_runners
from workflow_lib import review_authorizations as auth
from workflow_lib.store import WorkflowError

PERSPECTIVES = ('code', 'test', 'architecture', 'security')
CLAUDE_MODEL = 'claude-fixture-reviewer'
CLAUDE_FLAGS = ('--agents', '--agent', '--model', '--effort', '--tools', '--output-format',
                '--strict-mcp-config', '--setting-sources', '--settings', '--disable-slash-commands')


def claude_selection(**overrides):
    return {'host': 'claude', 'provider': 'anthropic', 'model': CLAUDE_MODEL, 'profile': 'deep-reasoning',
            'effort': 'high', 'roles': ['item', 'branch', 'acceptance', 'pr'],
            'perspectives': list(PERSPECTIVES), **overrides}


class CodexUnavailable:
    """The Claude-only project has no Codex host; constructing one is a test failure."""
    def __init__(self, *args, **kwargs):
        raise AssertionError('Codex must not be used by a Claude-only project.')


def claude_cli(controlled_factory, calls):
    """Synthetic Claude CLI: answers auth/help/version and runs -p turns through the fixture actor."""
    def run(argv, cwd, timeout=30, *, raw=False, env=None, input=None):
        argv = list(argv)
        if argv and argv[0] == fixture_host('claude'):
            argv[0] = 'claude'  # the pinned fixture host, matched by name below
        if argv[:3] == ['claude', 'auth', 'status']:
            out = json.dumps({'loggedIn': True, 'email': 'fixture@example.invalid', 'apiProvider': 'firstParty'})
        elif argv == ['claude', '--help']:
            out = ' '.join(CLAUDE_FLAGS)
        elif argv == ['claude', '--version']:
            out = '2.1.300 (Claude Code)'
        elif argv[:2] == ['claude', '-p']:
            option = lambda name: argv[argv.index(name) + 1]
            agents = json.loads(option('--agents'))
            text = agents[option('--agent')]['prompt']
            actor = text.split('You are the scoped DevFlow actor ', 1)[1].split('. Preserve work identity.', 1)[0]
            tools = option('--tools')
            access = 'none' if tools == '' else 'workspace-write' if 'Edit' in tools else 'read-only'
            resolved = {'provider': 'anthropic', 'model': option('--model'), 'effort': option('--effort')}
            calls.append({'actor': actor, 'access': access, 'resolved': resolved})
            result = controlled_factory(cwd).invoke(resolved, input.decode('utf-8'), actor, access, timeout)
            out = json.dumps({'result': result['output'], 'session_id': 'fixture-session-' + str(len(calls)),
                              'modelUsage': {resolved['model']: {'inputTokens': 1, 'outputTokens': 1}},
                              'usage': {'input_tokens': 1, 'output_tokens': 1}})
        else:
            raise AssertionError('Unexpected synthetic Claude CLI call: ' + repr(argv))
        return subprocess.CompletedProcess(argv, 0, out, '')
    return run


def fixture_host(host):
    # Drive-qualified on Windows: Python 3.13+ does not treat a root without a drive as absolute there.
    return os.path.join(platform_runners.abs_path('/fixture/bin'), host)


def fixture_launch(host, project, environment=None):
    # The resolved host; its version comes from the synthetic CLI's --version answer (2.1.300).
    return {'argv': [fixture_host(host)], 'identity': {'path': fixture_host(host), 'sha256': '0' * 64}}


_WALKTHROUGH = {}


def claude_walkthrough(layout=2):
    """One-item workflow on a Claude-only project: new run, adversarial-review/v1, item review."""
    if layout in _WALKTHROUGH:
        return _WALKTHROUGH[layout]
    from test_review_driver import ReviewDriverTests
    import test_hosts
    from workflow_lib import store
    from workflow_lib.review_driver import run_orchestration
    from workflow_lib.storage_access import read_current
    driver = ReviewDriverTests()
    original_attachment = test_hosts.attachment
    with patch.object(test_hosts, 'attachment', lambda *a, **k: original_attachment(*a, **{'host': 'claude', **k})):
        base, repo, root, request = driver.owned_workflow(layout)
    _, controlled = driver.transport(root, base)
    state = store.read_state(root)
    run = state['data']['runs']['run']
    assert run['review_policy']['protocol'] == 'devflow.adversarial-review/v1'
    assert state['data']['host_bindings']['writer']['host'] == 'claude'
    # The implementer is an explicit advisory Claude pin; reviewers use the human authorization below.
    run['model_overrides'] = [{'stage': 'implementation', 'target_host': 'claude', 'mode': 'advisory',
                               'pin': 'claude-fixture-coder', 'allow_unvalidated': True}]
    proposal = auth.propose_authorization(run, claude_selection(roles=['item'], perspectives=list(PERSPECTIVES)))
    run = auth.record_authorization(run, {'proposal': proposal, 'confirmed_hash': proposal['proposal_hash'],
        'actor_id': 'fixture-user', 'provenance': {'kind': 'user-message', 'ref': 'synthetic:claude-walkthrough-consent'}})
    # Setup only: an approved run override puts the requests' 262,144 bytes at the effective limit.
    run['limit_overrides'] = {'context.brief_max_bytes': 262144}
    state['data']['runs']['run'] = run
    store.transact(root, state['version'], 'claude-only-fixture', {'kind': 'fixture', 'payload': state['data']})
    request['implementer'] = {**request['implementer'], 'context_max_bytes': 262144}
    request['reviewers'] = {'item': {p: {'host': 'claude', 'binding_id': 'review-' + p, 'actor_id': 'review-' + p,
        'session_id': 'session-' + p, 'estimated_cost': 1, 'context_max_bytes': 262144,
        'review_authorization_hash': proposal['proposal_hash']} for p in PERSPECTIVES}}
    calls = []
    with patch('workflow_lib.native_models.run_bounded', claude_cli(controlled, calls)), \
            patch('workflow_lib.native_models.resolve_backend', fixture_launch), \
            patch('workflow_lib.native_runtime.CodexBackend', CodexUnavailable), \
            patch('workflow_lib.session_models.CodexBackend', CodexUnavailable):
        result = run_orchestration(root, request, 'claude-walkthrough', 30)
    current = read_current(root, run_id='run')['data']['runs']['run']
    # Holding the fixture case keeps its owned temporary directory alive for later assertions.
    _WALKTHROUGH[layout] = {'driver': driver, 'root': root, 'repo': repo, 'base': base, 'result': result, 'run': current,
                            'calls': calls, 'authorization_hash': proposal['proposal_hash']}
    return _WALKTHROUGH[layout]


def review_receipts(run):
    return {key: row for key, row in run['model_receipts'].items()
            if row.get('scope', {}).get('role') == 'item-reviewer' and row.get('status') == 'allow'}


class DeclaredEffortReviewerTests(unittest.TestCase):
    def test_fixture_host_path_is_absolute_on_windows(self):
        from test_subprocess_env_hardening import _NamedOs
        # Simulated Windows through the module proxy only (never a global os.name patch); real Windows CI is the native evidence.
        with patch.object(platform_runners, 'os', _NamedOs('nt')), patch.dict(os.environ, {'SystemDrive': 'C:'}):
            argv0 = fixture_launch('claude', None)['argv'][0]
        self.assertTrue(ntpath.isabs(argv0), argv0)
        if os.name != 'nt':
            self.assertEqual(fixture_launch('claude', None)['argv'][0], '/fixture/bin/claude')

    def test_claude_only_project_completes_item_review_v1(self):
        from workflow_lib.adversarial_reviews import review_coverage
        for layout in (1, 2):
            with self.subTest(layout=layout):
                walk = claude_walkthrough(layout)
                run, result = walk['run'], walk['result']
                self.assertEqual(run['review_policy']['protocol'], 'devflow.adversarial-review/v1')
                self.assertEqual(run['items']['W1']['status'], 'complete', result)
                fresh = {r['perspective'] for r in run['reviews']['item'] if r.get('fresh') is not False}
                self.assertEqual(fresh, set(PERSPECTIVES))
                self.assertTrue(review_coverage(run, 'item', 'W1')['complete'])
                self.assertEqual(result['next_action']['scope']['role'], 'branch', result)
                reviewer_calls = [c for c in walk['calls'] if c['actor'].startswith('review-')]
                self.assertEqual(sorted(c['actor'] for c in reviewer_calls), sorted('review-' + p for p in PERSPECTIVES))
                self.assertTrue(all(c['access'] == 'read-only' and c['resolved']['effort'] == 'high' for c in reviewer_calls))
                receipts = review_receipts(run)
                self.assertEqual(len(receipts), 4)
                for receipt in receipts.values():
                    self.assertEqual(receipt['observation_source'], 'declared')
                    self.assertEqual(receipt['evidence_class'], 'declared')
                    self.assertEqual(receipt['declared'], {'provider': 'anthropic', 'model': CLAUDE_MODEL, 'effort': 'high'})
                    self.assertEqual(receipt['observed'], {'provider': 'anthropic', 'model': CLAUDE_MODEL, 'effort': None})
                    self.assertEqual(receipt['eligibility']['basis'], auth.DECLARED_BASIS)
                    self.assertFalse(receipt['capability_validated'])
                    self.assertEqual(receipt['suitability'], 'unvalidated')
                    self.assertEqual(receipt['review_authorization_hash'], walk['authorization_hash'])
                self.assertEqual(len(run['review_model_authorizations']), 1, 'One human approval admits every reviewer.')

    def test_declared_proposal_discloses_declared_effort_and_unvalidated_mapping(self):
        from test_review_authorizations import subject, selection
        claude = auth.propose_authorization(subject(), claude_selection())
        self.assertIn('effort_declared', claude)
        self.assertIs(claude['effort_declared'], True)
        self.assertIs(claude['mapping_validated'], False)
        self.assertEqual(claude['suitability'], 'unvalidated')
        codex = auth.propose_authorization(subject(), selection())
        self.assertNotIn('effort_declared', codex)
        self.assertNotIn('mapping_validated', codex)
        tampered = {**claude, 'effort_declared': False}
        tampered['proposal_hash'] = auth.digest({k: v for k, v in tampered.items() if k != 'proposal_hash'})
        with self.assertRaises(WorkflowError):
            auth.record_authorization(subject(), {'proposal': tampered, 'confirmed_hash': tampered['proposal_hash'],
                'actor_id': 'fixture-human', 'provenance': {'kind': 'user-message', 'ref': 'synthetic:tampered'}})
        for actor, provenance in (('implementer', {'kind': 'user-message', 'ref': 'synthetic:self'}),
                                  ('fixture-human', {'kind': 'agent-inference', 'ref': 'synthetic:inferred'})):
            with self.subTest(actor=actor), self.assertRaises(WorkflowError):
                auth.record_authorization(subject(), {'proposal': claude, 'confirmed_hash': claude['proposal_hash'],
                    'actor_id': actor, 'provenance': provenance})

    def test_declared_below_high_refused_for_code_and_test(self):
        # propose_authorization only admits deep-reasoning/high, so no genuine flow produces a
        # lower declared effort. This test forges the journaled receipt and its native lineage to
        # prove admission itself refuses a declared effort below substantive_effort.
        from workflow_lib.review_dispatch import validate_review_model
        walk = claude_walkthrough(2)
        run = walk['run']
        self.assertIn('item', run.get('reviews', {}), walk['result'])
        by_perspective = {r['perspective']: r for r in run['reviews']['item'] if r.get('fresh') is not False}
        packages = run['review_packages']
        for perspective in ('code', 'test'):
            review = by_perspective[perspective]
            package = packages[review['package_hash']]
            from workflow_lib.stored_records import require_package
            package = require_package(package)
            with self.subTest(perspective=perspective, effort='high'):
                self.assertEqual(validate_review_model(run, package, review)['status'], 'allow')
            for effort in ('low', 'medium'):
                lowered = copy.deepcopy(run)
                receipt = lowered['model_receipts'][review['model_invocation_id']]
                receipt['declared']['effort'] = effort
                lowered['native_invocations'][review['model_invocation_id']]['result']['declared']['effort'] = effort
                with self.subTest(perspective=perspective, effort=effort):
                    with self.assertRaises(WorkflowError) as raised:
                        validate_review_model(lowered, package, review)
                    self.assertEqual(raised.exception.code, 'DECLARED_EFFORT_INSUFFICIENT')

    def test_declared_receipt_not_replayable_as_observed(self):
        from workflow_lib.review_dispatch import validate_review_model
        from workflow_lib.stored_records import require_package
        walk = claude_walkthrough(2)
        run = walk['run']
        self.assertIn('item', run.get('reviews', {}), walk['result'])
        review = next(r for r in run['reviews']['item'] if r.get('perspective') == 'security' and r.get('fresh') is not False)
        package = require_package(run['review_packages'][review['package_hash']])
        identifier = review['model_invocation_id']
        scope = {'role': 'item', 'perspective': 'security'}
        self.assertEqual(auth.validate_authorized_receipt(run, run['model_receipts'][identifier], scope).get('evidence_class'), 'declared')

        def as_observed(subject, *, lineage):
            forged = copy.deepcopy(subject)
            receipt = forged['model_receipts'][identifier]
            targets = [receipt]
            if lineage:
                native = forged['native_invocations'][identifier]
                targets += [native['result'], native['decision']]
            for row in targets:
                row['observation_source'] = 'host-invocation-metadata'
                if isinstance(row.get('observed'), dict): row['observed']['effort'] = 'high'
                row.pop('declared', None); row.pop('evidence_class', None)
                if isinstance(row.get('eligibility'), dict): row['eligibility']['basis'] = auth.BASIS
            return forged
        for lineage in (False, True):
            forged = as_observed(run, lineage=lineage)
            with self.subTest(lineage=lineage):
                with self.assertRaises(WorkflowError):
                    auth.validate_authorized_receipt(forged, forged['model_receipts'][identifier], scope)
                with self.assertRaises(WorkflowError):
                    validate_review_model(forged, package, review)
        # Revoking the one approval stops every declared review counting, without erasing it.
        from workflow_lib.adversarial_reviews import review_coverage
        revoked = copy.deepcopy(run)
        revoked['review_model_revocations'] = {walk['authorization_hash']: {'reason': 'synthetic:revoke'}}
        self.assertFalse(review_coverage(revoked, 'item', 'W1')['complete'])
        self.assertEqual(revoked['model_receipts'], run['model_receipts'])
        # The journal keeps the declared class on both the receipt and its native lineage.
        from workflow_lib.store import read_state
        stored = read_state(walk['root'])['data']['runs']['run']
        self.assertEqual(stored['native_invocations'][identifier]['result']['observation_source'], 'declared')
        self.assertEqual(stored['model_receipts'][identifier]['evidence_class'], 'declared')

    def test_claimed_observation_on_declared_route_is_interrupted(self):
        from workflow_lib import model_policy
        self.assertTrue(hasattr(model_policy, 'check_declared_receipt'))
        check_declared_receipt = model_policy.check_declared_receipt
        walk = claude_walkthrough(2)
        receipt = next(iter(review_receipts(walk['run']).values()))
        self.assertEqual(check_declared_receipt(receipt)['status'], 'allow')
        for change in ('source', 'observed-effort', 'declared-model', 'observed-model'):
            forged = copy.deepcopy(receipt)
            if change == 'source': forged['observation_source'] = 'host-invocation-metadata'
            if change == 'observed-effort': forged['observed']['effort'] = 'high'
            if change == 'declared-model': forged['declared']['model'] = 'other'
            if change == 'observed-model': forged['observed']['model'] = 'other'
            with self.subTest(change=change):
                self.assertEqual(check_declared_receipt(forged)['status'], 'block')
        from workflow_lib.model_policy import check_model_receipt
        self.assertEqual(check_model_receipt(receipt, 'strict')['status'], 'block', 'Declared is never observed evidence.')

    def test_declared_class_shown_in_summary_brief_and_stats(self):
        from workflow_lib.review_summary import summarize_review
        from workflow_lib.host_completion import host_brief
        from workflow_lib.improvement_traces import project_run_trace
        from workflow_lib.store import read_state
        walk = claude_walkthrough(2)
        run = walk['run']
        summary = summarize_review(run)
        reviewers = [row for row in summary['reviewer_models'] if row['invocation_id'] in review_receipts(run)]
        self.assertEqual(len(reviewers), 4)
        self.assertTrue(all(row['evidence_class'] == 'declared' and row['eligibility_basis'] == auth.DECLARED_BASIS
                            for row in reviewers))
        self.assertEqual(summary['reviewer_evidence']['declared'], 4)
        self.assertEqual(summary['reviewer_evidence']['observed'], 0)
        data = read_state(walk['root'])['data']
        brief = host_brief(data, data['host_bindings']['review-code'])
        records = brief['reviewer_evidence']['records']
        self.assertEqual(sorted(row['invocation_id'] for row in records), sorted(review_receipts(run)))
        self.assertTrue(all(row['evidence_class'] == 'declared' for row in records))
        self.assertEqual((brief['reviewer_evidence']['declared'], brief['reviewer_evidence']['observed']), (4, 0))
        traced = copy.deepcopy(data)
        traced['runs']['run']['improvement_trace_enabled'] = True
        trace = project_run_trace(traced, 'run', False)
        # Every Claude receipt is declared: four reviewers at high plus the implementer at its medium profile.
        declared_ids = sorted(k for k, r in run['model_receipts'].items() if r.get('observation_source') == 'declared')
        self.assertEqual(len(declared_ids), 5)
        from workflow_lib.review_authorizations import evidence_class
        classes = [evidence_class(r) for r in run['model_receipts'].values()]
        self.assertEqual(trace['model_evidence'], {c: classes.count(c) for c in ('observed', 'declared', 'unobserved', 'unknown')})
        self.assertEqual(trace['model_evidence']['declared'], 5)
        declared_rows = {row['invocation_id']: row for row in trace['model_observations'] if row.get('evidence_class') == 'declared'}
        self.assertEqual(sorted(declared_rows), declared_ids)
        self.assertTrue(all(row['effort'] is None for row in declared_rows.values()))
        self.assertEqual({declared_rows[k]['declared_effort'] for k in review_receipts(run)}, {'high'})
        self.assertEqual(declared_rows['claude-walkthrough:2:effect:worker']['declared_effort'], 'medium')

    def test_legacy_undisclosed_claude_authorization_replays_but_never_admits(self):
        """A 0.3.20 journal may hold a Claude proposal recorded before the disclosure existed."""
        from control_store_fixtures import legacy_root
        import test_review_dispatch as fixtures
        from workflow_lib import store
        for legacy in (True, False):
            with self.subTest(legacy=legacy):
                case = fixtures.ReviewDispatchTests(); self.addCleanup(case.doCleanups)
                original, repo, request, backend = case.native_fixture()
                data = store.read_state(original)['data']
                root = legacy_root(original.parent / 'legacy') if legacy else original.parent / 'v2'
                store.transact(root, 0, 'seed', {'kind': 'fixture', 'payload': data})
                run = data['runs']['run']
                proposal = auth.propose_authorization(run, claude_selection())
                # Exactly the 0.3.20 body: no effort_declared/mapping_validated keys.
                for key in ('effort_declared', 'mapping_validated', 'proposal_hash'): proposal.pop(key)
                proposal['proposal_hash'] = auth.digest(proposal)
                record = {'proposal': proposal, 'confirmed_hash': proposal['proposal_hash'], 'actor_id': 'fixture-human',
                          'provenance': {'kind': 'user-message', 'ref': 'synthetic:legacy-claude-consent'}}
                try:
                    store.transact(root, 1, 'legacy-claude-consent', {'kind': 'domain.enforcement.review-model-authorize',
                        'payload': {'request': {'run_id': 'run', 'record': record}}})
                except WorkflowError as exc:
                    self.fail('Historical undisclosed Claude consent must replay: ' + exc.code)
                replayed = store.read_state(root)['data']['runs']['run']
                key = proposal['proposal_hash']
                self.assertEqual(replayed['review_model_authorizations'][key], record)
                scope = {'role': 'item', 'perspective': 'code', 'host': 'claude'}
                with self.assertRaises(WorkflowError) as raised:
                    auth.current_authorization(replayed, key, scope)
                self.assertIn('new proposal', str(raised.exception))
                decision = auth.resolve_authorized_review(replayed, {'host': 'claude', 'stage': 'review'}, {'role': 'item', 'perspective': 'code'},
                    {'configure': True, 'observe': False, 'models': [], 'efforts': ['high'], 'model_efforts': {}},
                    {'models': {}, 'model_revisions': {}}, None, key, {'version': '3', 'profiles': {'deep-reasoning': {'effort': 'high'}}, 'hosts': {'claude': {}}})
                self.assertEqual(decision['status'], 'block')
                # Revocation of the historical consent stays possible.
                revoked = auth.revoke_authorization(replayed, {'authorization_hash': key, 'actor_id': 'fixture-human',
                    'reason': 'Superseded', 'provenance': {'kind': 'user-message', 'ref': 'synthetic:legacy-revoke'}})
                self.assertIn(key, revoked['review_model_revocations'])

    def test_many_declared_reviews_keep_hook_control_bounded(self):
        from workflow_lib.host_completion import host_brief
        from workflow_lib.hook_envelopes import project_control, HOST_OMITTED, has_body_collections
        from workflow_lib.context_budget import reserved_wire_bytes
        from workflow_lib.document_units import digest
        from workflow_lib.store import read_state
        walk = claude_walkthrough(2)
        base = read_state(walk['root'])['data']

        def scaled(copies):
            data = copy.deepcopy(base); run = data['runs']['run']
            originals = [r for r in run['reviews']['item'] if r.get('fresh') is not False and r.get('verdict') == 'pass']
            for index in range(1, copies):
                for review in originals:
                    identifier = review['model_invocation_id'] + ':copy-' + str(index)
                    run['model_receipts'][identifier] = {**copy.deepcopy(run['model_receipts'][review['model_invocation_id']]), 'invocation_id': identifier}
                    run['reviews']['item'].append({**copy.deepcopy(review), 'review_id': review['review_id'] + ':' + str(index),
                                                   'model_invocation_id': identifier})
            return data

        sizes = {}
        for copies in (1, 5):
            data = scaled(copies)
            full = host_brief(data, data['host_bindings']['review-code'])
            evidence = full['reviewer_evidence']
            self.assertIsInstance(evidence, dict, 'Inline rows must become aggregate counts plus a bound collection.')
            self.assertEqual(evidence['declared'], 4 * copies)
            self.assertEqual(len(evidence['records']), 4 * copies, 'Full rows stay in the artifact body.')
            self.assertTrue(has_body_collections(full))
            inline = project_control(full, omitted=HOST_OMITTED)
            projected = inline['reviewer_evidence']
            self.assertEqual(projected['declared'], 4 * copies)
            self.assertEqual(projected['records']['record_count'], 4 * copies)
            self.assertEqual(projected['records']['binding_hash'], digest(evidence['records']))
            inline.update(reason_code='FULL_CONTEXT_REFERENCE', context_complete=False,
                          artifact_ref={'artifact_id': '0' * 64, 'artifact_ref': '/fixture/artifact.json', 'content_bytes': 1})
            self.assertLess(reserved_wire_bytes(inline, 262144), 8192)
            sizes[copies] = len(json.dumps(projected, sort_keys=True))
        self.assertLessEqual(abs(sizes[5] - sizes[1]), 4, 'Inline reviewer evidence must not grow per review.')

    def test_evidence_class_labels_agree_in_summary_and_trace(self):
        from workflow_lib.review_summary import summarize_review
        from workflow_lib.improvement_traces import project_run_trace
        from workflow_lib.store import read_state
        walk = claude_walkthrough(2)
        data = copy.deepcopy(read_state(walk['root'])['data']); run = data['runs']['run']
        run['improvement_trace_enabled'] = True
        sample = next(iter(review_receipts(run).values()))
        # A declared-source reviewer receipt outside the authorized route.
        loose = {k: copy.deepcopy(v) for k, v in sample.items() if k not in {'review_authorization_hash', 'eligibility', 'evidence_class'}}
        loose['invocation_id'] = 'loose-declared'
        # A pre-GATE-8 Claude receipt: trusted source label, effort never observed.
        old = {**copy.deepcopy(loose), 'invocation_id': 'pre-gate8', 'observation_source': 'host-invocation-metadata'}
        old.pop('declared')
        run['model_receipts'].update({'loose-declared': loose, 'pre-gate8': old})
        summary = {row['invocation_id']: row['evidence_class'] for row in summarize_review(run)['reviewer_models']}
        trace = {row['invocation_id']: row.get('evidence_class') for row in project_run_trace(data, 'run', False)['model_observations']}
        self.assertEqual(summary['loose-declared'], 'declared')
        self.assertEqual(summary['pre-gate8'], 'unobserved')
        for identifier in ('loose-declared', 'pre-gate8', *review_receipts(run)):
            self.assertEqual(trace[identifier], summary[identifier], identifier)

    def test_codex_observed_receipts_unchanged(self):
        from storage_event_cases import captured_event_streams
        from workflow_lib import store
        from workflow_lib.document_units import digest
        # Frozen historical Codex receipts replay to the same bytes as before GATE-8.
        expected = {20: '3e58033ba129c707159dd749332b47537ac3ee0104b98083794f34d3b52e5d37',
                    60: 'c5b4fedfd2529c4b95c8180eba6135e446900b1e89654319d61779be632dc88a'}
        streams = captured_event_streams()
        for index, value in expected.items():
            old = store._empty()
            with self.subTest(stream=index), patch.object(store, '_guard_spec_approval'):
                for position, source in enumerate(streams[index], 1):
                    event = {'schema_version': 1, 'sequence': position, 'operation_id': source.get('operation_id', source.get('id')),
                             'kind': source['kind'], 'payload': source['payload']}
                    token = store.HOST_CONTEXT.set(source.get('host_binding'))
                    try: store._apply_event(old, event)
                    finally: store.HOST_CONTEXT.reset(token)
                    old['version'] = position
                receipts = {rid: run.get('model_receipts', {}) for rid, run in old['data'].get('runs', {}).items()}
                self.assertEqual(digest(receipts), value)
        # A new observed Codex authorized review keeps the observed basis and gains no declared fields.
        from test_authorized_review_execution import AuthorizedReviewExecutionTests
        case = AuthorizedReviewExecutionTests()
        self.addCleanup(case.doCleanups)
        root, repo, request, backend, policy = case.fixture()
        result = case.call(root, request, backend, policy)
        self.assertEqual(result['status'], 'allow', result)
        self.assertEqual(result['eligibility']['basis'], auth.BASIS)
        self.assertEqual(result['observation_source'], 'host-invocation-metadata')
        for key in ('declared', 'evidence_class'):
            self.assertNotIn(key, result)
        proposal = store.read_state(root)['data']['runs']['run']['review_model_authorizations'][request['review_authorization_hash']]['proposal']
        self.assertNotIn('effort_declared', proposal)
        run = store.read_state(root)['data']['runs']['run']
        self.assertEqual(auth.validate_authorized_receipt(run, result, {'role': 'branch', 'perspective': 'security'}).get('evidence_class'), 'observed')


if __name__ == '__main__':
    unittest.main()
