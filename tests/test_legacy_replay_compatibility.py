"""Events written before the SEC-5 / REPAIR-5 hardening replay to their original identities.

Expected values are literals computed once by running the same inputs through the
pre-hardening reducer (2482b13); no old code is imported at test time.
"""
import copy
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/workflow/scripts'))
from workflow_lib.store import WorkflowError
from workflow_lib.document_units import digest
from control_store_fixtures import owned_control

FINDING = {'id': 'F1', 'severity': 'important', 'path': 'a.py', 'line': 3, 'evidence_refs': ['a.py:3'],
           'failure_scenario': 'x', 'impact': 'y', 'requested_correction': 'z'}
EXTRAS = {'plain': {}, 'human_decision': {'human_decision': {'choice': 'accept'}},
          'source_tags': {'source_tags': ['external']}}
# (role, label) -> (definition_hash, finding_hash) under 2482b13.
GOLDEN = {
    ('branch', 'plain'): ('fb33ffa21394fa1c535bff464d57dcdf495d75f02dd41ac99d2cbd783fac28d3',
                          '683d0adb9064ea3fffcc4a3746e5693773dac1768a0cd614f5252772240f5241'),
    ('branch', 'human_decision'): ('ce8d5e471342b2a3ee5f868a9463b06af2a98926a23e9d7577a6c09a7f5860ea',
                                   'b66185e9b1d82fb860ba8ecabd38e468808d42c76b7cb9bb0d1a8942e45176a6'),
    ('branch', 'source_tags'): ('fe39aa14a2e400c265500d3f241693f300c79bcde19b820a242630d1050b4134',
                                '26cb8a2fcb69399e37a5750b75451297d78d529e499b0aceff1d892017bc1a7a'),
    ('pr', 'plain'): ('fb33ffa21394fa1c535bff464d57dcdf495d75f02dd41ac99d2cbd783fac28d3',
                      'a1c47549395af92cbc0f3a7c362f5d24aa05b6a71671b998d973f9bd81ee3fee'),
    ('pr', 'human_decision'): ('ce8d5e471342b2a3ee5f868a9463b06af2a98926a23e9d7577a6c09a7f5860ea',
                               'dd8f9335db823c36b138c515069fb9649ac438eb81fb01dd0b247bb4c57109c4'),
    ('pr', 'source_tags'): ('fe39aa14a2e400c265500d3f241693f300c79bcde19b820a242630d1050b4134',
                            '8d680aaa119119963f1587c30134629e03ec4a57b62433eff1c63c2d7d0694c4'),
}
# PR review stream from AdversarialReviewTests.fixture('pr') (no envelope) with three findings.
PR_SEED = '61c77c8c263a25f714e89b8cc5f76938a5f8b1b78458541f21b6aafae543fa72'
PR_EVENTS = 'a432f6fa2034c8c3a81e8d7edd02cd5c6703b7ca98265bab2aa6871c02639c86'
PR_RUN = 'b1d61758951bf09fe99e25ce5c639ddf2885c5d9c40502ebf398b63045e0d3b0'
# The same stream with reviewer-emitted non-list f-tags source_tags (JSON) ->
# (seed digest, events digest, run digest, (definition_hash, finding_hash)) under 2482b13.
LEGACY_ODD_TAGS = {
    '"external"': ('17ba7eca8d621409c77c32961d0beae82ebd65bae8dee37608b868dfa2640246',
                   '201e37c8da4a622b7b7c3f5000266169d03bd80b75bf0b76ff4eee0df4ff906d',
                   'a13abab14f7ec1b817863c0ebfe225d36f62aa51a156437662e8a3fbfd4a8e51',
                   ('934f3895a4de903053ea41352a551d4a4e138957dedc5a695b0237f864907d6f',
                    '7502ffa56275236ada48861d004fe0e6fac1dd941cd5140073171358cb08a4a8')),
    '5': ('f6bf9862a4f90e607860468a0252c2c609ccbf10382ee4423c58f4d370c57777',
          '274062a2345f9d55f6822758d0983b307e599064c366c8af1264cb6b718df338',
          '3911c97c3740030a8911bc182ecb8d89cb99b80c3887708913c9197aeb2d6305',
          ('69347a40b08bbcbf15470fb1e5bba077dad6aac77891158faf420d60ab37bfa7',
           'ebb8c3b3a105d399160e46c984426d53d075af93069e328d8d6155516fbc17ba')),
}
# Repair claim on a pre-envelope finding with reviewer source_tags ['external'] under 2482b13:
# (delta_hash, run digest after the claim).
LEGACY_CLAIM = ('da5a337b8c2fca1b7ae838e6f9141252e1dc4fe39df0ca0734da8ee885d0d9d7',
                '30adf762925c7a9a49866299dcac4edec05da940984ab5fa62fddf964c42f9be')
# Owner decision on a human-decision-required finding with non-list tags, under 2482b13.
LEGACY_OWNER_DECISION = 'f01fde2a74bece4e40123163a5589f337efa6501356b167a7223650618865a36'
# Pre-envelope PR reports (verdict, source_tags JSON) -> review_id under 2482b13.
LEGACY_RECORDS = {
    ('changes-requested', '"external"'): '5393d94ed96898ccba036d04ea3e2f2b22c71ec4c415f5d0a42839ce5b0e3ad7',
    ('changes-requested', '5'): '2891819e13e602368b6677ed4513eacf8efffa039fb92172698b5cdef3d4269b',
    ('pass', '["external"]'): 'cc7a027a6cb78ae4a49653b87a4bdb37b010a6676f4f95dc6609fe0116a6e387',
}
PR_FINDINGS = {  # id -> (definition_hash, finding_hash) under 2482b13
    'f-plain': ('c061ddcfb64026b15fc7793aec164f4b890be2da163e4d9647e25fcca931c081',
                'e5ff8d5a036298744cb707ec71a8bd921ddb2eaf1ec3512dba5f4ed6758cf9d2'),
    'f-human': ('f5b3b3718701a4785f24aaf74470e6611c74b596922f9a56018b7747f6e0aba9',
                'b89e0a24e689dfc470a0224a51dee1d33e5637d9a4b2d9279a46b8b3947de277'),
    'f-tags': ('45f624fda05fe30ba870b2dfc05caa2ff7b86c5b784ce9544de2465da90d0cec',
               '7b5d76ecdb2aa78dcf9abdfbb90acb1d0f6981683d411342f478efec682ea8ff'),
}
# Two unversioned proposals (A then B) for one shared observation, under 2482b13.
PROPOSAL_RUN = '4163a33b4c6337e839937b9032dbb54e96b8b83882885c17835aa2405d8dd96b'


def stored(events):
    """Number frozen source events the way the store commits them."""
    return [{'schema_version': 1, 'sequence': i, 'operation_id': e['id'], 'kind': e['kind'],
             'payload': e['payload']} for i, e in enumerate(events, 1)]


class LegacyFindingIdentityTests(unittest.TestCase):
    def ingest(self, role, extra, envelope=False):
        from workflow_lib.adversarial_reviews import ingest_report_findings
        package = {'role': role, 'package_hash': 'P', **({'untrusted_envelope': 1} if envelope else {})}
        subject = {'plan': {'work_items': [{'id': 'W1'}]}, 'source_identity': 's', 'review_packages': {'P': package}}
        review = {'review_id': 'R1', 'package_hash': 'P', 'actor_id': 'a', 'invocation_ref': 'i', 'role': role,
                  'perspective': 'code', 'verdict': 'changes-requested' if role == 'pr' else 'request-changes',
                  'findings': [{**FINDING, **extra}]}
        return ingest_report_findings(subject, review)

    def test_legacy_finding_identity_unchanged(self):
        from workflow_lib.finding_closure import finding_hash
        for (role, label), (definition, identity) in GOLDEN.items():
            with self.subTest(role=role, finding=label):
                out = self.ingest(role, EXTRAS[label])
                finding = out['unresolved_findings'][0]
                self.assertEqual(finding['definition_hash'], definition)
                self.assertEqual(finding_hash(finding), identity)
                self.assertEqual(sorted(out['finding_index']['canonical']), ['finding-' + identity[:24]])
                for key, value in EXTRAS[label].items():
                    self.assertEqual(finding.get(key), value)
                self.assertNotIn('external_finding_packages', out)

    def test_enveloped_pr_finding_identity_ignores_external_tag(self):
        plain = self.ingest('pr', {}, envelope=True)['unresolved_findings'][0]
        out = self.ingest('pr', EXTRAS['source_tags'], envelope=True)
        tagged = out['unresolved_findings'][0]
        self.assertEqual(tagged['definition_hash'], plain['definition_hash'])
        self.assertEqual(tagged['source_tags'], ['external'])
        self.assertEqual(out['external_finding_packages'], {'F1': 'P'})
        decided = self.ingest('pr', EXTRAS['human_decision'], envelope=True)['unresolved_findings'][0]
        self.assertNotIn('human_decision', decided)
        self.assertEqual(decided['definition_hash'], plain['definition_hash'])

    def test_enveloped_rereport_of_legacy_tagged_finding_is_refused(self):
        """A pre-envelope finding's identity covers its human_decision/source_tags, so an enveloped
        re-report of that ID differs and is refused (fail closed); the reviewer must use a new ID."""
        from workflow_lib.adversarial_reviews import ingest_report_findings
        for label in ('human_decision', 'source_tags'):
            with self.subTest(finding=label):
                subject = {'plan': {'work_items': [{'id': 'W1'}]}, 'source_identity': 's', 'review_packages': {
                    'OLD': {'role': 'pr', 'package_hash': 'OLD'},
                    'NEW': {'role': 'pr', 'package_hash': 'NEW', 'untrusted_envelope': 1}}}
                def review(package, finding):
                    return {'review_id': 'R-' + package, 'package_hash': package, 'actor_id': 'a', 'invocation_ref': 'i',
                            'role': 'pr', 'perspective': 'code', 'verdict': 'changes-requested', 'findings': [finding]}
                subject = ingest_report_findings(subject, review('OLD', {**FINDING, **EXTRAS[label]}))
                sealed = {**FINDING, **({'source_tags': ['external']} if label == 'source_tags' else {})}
                with self.assertRaisesRegex(WorkflowError, 'Finding IDs cannot replace another obligation'):
                    ingest_report_findings(subject, review('NEW', sealed))
                renamed = ingest_report_findings(subject, review('NEW', {**sealed, 'id': 'F2'}))
                self.assertEqual(sorted(f['id'] for f in renamed['unresolved_findings']), ['F1', 'F2'])

    def legacy_pr_stream(self, tags=('external',), expected=(PR_SEED, PR_EVENTS)):
        from test_adversarial_reviews import AdversarialReviewTests
        from workflow_lib.pr_reviews import record_pr_review
        from workflow_lib.store import _apply_event, _empty
        fixture = AdversarialReviewTests()
        subject, package, reports = fixture.fixture('pr')
        self.assertNotIn('untrusted_envelope', package)
        code = next(r for r in reports if r['perspective'] == 'code')
        base = {'severity': 'minor', 'path': 'test.py', 'line': 1, 'reason': 'r', 'acceptance_condition': 'c',
                'evidence_refs': ['e'], 'failure_scenario': 's', 'impact': 'i', 'requested_correction': 'fix'}
        code.update(verdict='changes-requested', findings=[
            {**base, 'id': 'f-plain'}, {**base, 'id': 'f-human', 'human_decision': {'effect': 'accept'}},
            {**base, 'id': 'f-tags', 'source_tags': list(tags) if isinstance(tags, tuple) else tags}])
        subject['model_receipts'][code['model_invocation_id']]['review_report_hash'] = fixture.api().semantic_report_hash(code)
        seed = copy.deepcopy(subject)
        state = _empty(); state['data']['runs'] = {'r': subject}; events = []
        for report in reports:
            try:
                actual = record_pr_review(state['data']['runs']['r'], package['package_hash'], {
                    'role': 'pr', 'actor_id': report['actor_id'], 'invocation_ref': report['invocation_ref'],
                    'model_invocation_id': report['model_invocation_id'], 'tool_available': True}, report)
            except ValueError as exc:
                self.fail('2482b13 accepted this pre-envelope PR report: ' + str(exc))
            event = {'kind': 'review.recorded', 'payload': {'run_id': 'r', 'review': actual}}
            _apply_event(state, copy.deepcopy(event)); events.append(event)
        # The stream is byte-identical to the one 2482b13 writes for the same reports.
        self.assertEqual(digest(seed), expected[0])
        self.assertEqual(digest(events), expected[1])
        return seed, events

    def assert_legacy_pr_run(self, run):
        from workflow_lib.finding_closure import finding_hash
        findings = {f['id']: f for f in run['unresolved_findings']}
        for finding_id, (definition, identity) in PR_FINDINGS.items():
            with self.subTest(finding=finding_id):
                self.assertEqual(findings[finding_id]['definition_hash'], definition)
                self.assertEqual(finding_hash(findings[finding_id]), identity)
                self.assertEqual(run['finding_index']['aliases'][finding_id]['canonical_id'], 'finding-' + identity[:24])
        self.assertEqual(findings['f-human'].get('human_decision'), {'effect': 'accept'})
        self.assertNotIn('external_finding_packages', run)
        self.assertEqual(digest(run), PR_RUN)

    def test_legacy_pr_review_stream_replays_to_original_state(self):
        from workflow_lib.store import _apply_event, _empty
        seed, events = self.legacy_pr_stream()
        replay = _empty(); replay['data']['runs'] = {'r': copy.deepcopy(seed)}
        for event in events:
            _apply_event(replay, copy.deepcopy(event), replay=True)
        self.assert_legacy_pr_run(replay['data']['runs']['r'])

    def test_legacy_pr_non_list_source_tags_replay(self):
        from workflow_lib.finding_closure import finding_hash
        from workflow_lib.store import _apply_event, _empty
        for tags, expected in LEGACY_ODD_TAGS.items():
            with self.subTest(source_tags=tags):
                stream, events_digest, run_digest, (definition, identity) = expected
                seed, events = self.legacy_pr_stream(json.loads(tags), (stream, events_digest))
                replay = _empty(); replay['data']['runs'] = {'r': copy.deepcopy(seed)}
                for event in events:
                    try:
                        _apply_event(replay, copy.deepcopy(event), replay=True)
                    except WorkflowError as exc:
                        self.fail('pre-envelope PR review no longer replays: ' + exc.code + ': ' + str(exc))
                run = replay['data']['runs']['r']
                finding = next(f for f in run['unresolved_findings'] if f['id'] == 'f-tags')
                self.assertEqual(finding['source_tags'], json.loads(tags))
                self.assertEqual(finding['definition_hash'], definition)
                self.assertEqual(finding_hash(finding), identity)
                self.assertEqual(digest(run), run_digest)

    def test_legacy_pr_report_validates_as_before(self):
        from workflow_lib.pr_reviews import record_pr_review
        for (verdict, tags), review_id in LEGACY_RECORDS.items():
            with self.subTest(verdict=verdict, source_tags=tags):
                run, reviewer, report = self.simple_pr(verdict, json.loads(tags))
                try:
                    review = record_pr_review(run, 'pkg', reviewer, report)
                except ValueError as exc:
                    self.fail('2482b13 accepted this pre-envelope PR report: ' + str(exc))
                self.assertEqual(review['review_id'], review_id)
                self.assertEqual(review['findings'][0]['source_tags'], json.loads(tags))

    def test_enveloped_pr_report_still_refuses_reviewer_source_tags(self):
        from workflow_lib.pr_reviews import record_pr_review
        for tags in ('external', 5, ['external'], ['internal']):
            with self.subTest(source_tags=tags):
                run, reviewer, report = self.simple_pr('changes-requested', tags, envelope=True)
                with self.assertRaisesRegex(ValueError, 'source_tags are assigned by DevFlow'):
                    record_pr_review(run, 'pkg', reviewer, report)
        run, reviewer, report = self.simple_pr('pass', None, envelope=True)
        with self.assertRaisesRegex(ValueError, 'external hosted text'):
            record_pr_review(run, 'pkg', reviewer, report)

    def simple_pr(self, verdict, tags, envelope=False):
        package = {'package_hash': 'pkg', 'role': 'pr', 'changed_files': ['a.py'], 'pr_id': '1', 'head_sha': 'a' * 40,
                   'snapshot': {'checks': [{'name': 'u', 'status': 'completed', 'conclusion': 'success'}], 'mergeable': True},
                   **({'untrusted_envelope': 1} if envelope else {})}
        run = {'id': 'run', 'pending_pr': {'pr_id': '1', 'head_sha': 'a' * 40}, 'actors': {'implementer': 'dev'},
               'review_packages': {'pkg': package}, 'reviews': {}}
        finding = {'id': 'f1', 'severity': 'minor', 'path': 'a.py', 'line': 1, 'reason': 'r', 'acceptance_condition': 'c',
                   **({} if tags is None else {'source_tags': tags})}
        report = {'package_hash': 'pkg', 'verdict': verdict, 'reviewed_files': ['a.py'], 'findings': [finding]}
        return run, {'role': 'pr', 'actor_id': 'fresh', 'invocation_ref': 'i', 'tool_available': True}, report

    def test_legacy_pr_review_projection_passes_full_verify(self):
        from workflow_lib import store, sqlite_store
        from workflow_lib.storage_maintenance import verify_store
        seed, events = self.legacy_pr_stream()
        root = self.enterContext(owned_control())
        sqlite_store.initialize_store(root)
        source = [{'id': 'seed', 'kind': 'fixture', 'payload': {'runs': {'r': seed}}}]
        source += [{'id': f'review-{i}', **event} for i, event in enumerate(events)]
        with patch.object(store, '_guard_enforcement_transaction'), patch.object(store, '_guard_spec_approval'):
            for event in stored(source):
                store.transact(root, event['sequence'] - 1, event['operation_id'],
                               {'kind': event['kind'], 'payload': event['payload']})
        self.assert_legacy_pr_run(store.read_state(root)['data']['runs']['r'])
        result = verify_store(root, full=True)
        self.assertTrue(result['valid'], result)


class LegacyProtectedProposalTests(unittest.TestCase):
    def stream(self, version=None):
        baseline = {'inventory_hash': 'h', 'files': {}}
        run = {'id': 'r', 'status': 'active', 'active_attempt': None,
               'enforcement': {'protocol': 'devflow.python-enforcement/v1', 'policy_version': 1},
               'repositories': {'A': {'location': '/owned/a'}, 'B': {'location': '/owned/b'}},
               'protected_inventories': {'A': {'baseline': baseline}, 'B': {'baseline': baseline}}}
        observation = {'before': baseline, 'baseline_hash': digest(baseline), 'changed_paths': ['x']}
        observation['observation_hash'] = digest(observation)
        marker = {} if version is None else {'proposal_version': version}
        events = [{'id': 'seed', 'kind': 'fixture', 'payload': {'runs': {'r': run}}}] + [
            {'id': 'propose-' + repo, 'kind': 'domain.enforcement.propose-protected-change',
             'payload': {'request': {'run_id': 'r', 'record': {'repo_id': repo, 'observation': observation, **marker}}}}
            for repo in 'AB']
        return stored(events), observation

    def replay(self, events):
        from workflow_lib.store import _apply_event, _empty
        state = _empty()
        for event in events:
            _apply_event(state, copy.deepcopy(event), replay=True); state['version'] = event['sequence']
        return state

    def approve(self, state, observation, repo):
        from workflow_lib.store import _apply_event
        event = {'schema_version': 1, 'sequence': state['version'] + 1, 'operation_id': 'approve-' + repo,
                 'kind': 'domain.enforcement.approve-protected-change', 'payload': {'request': {'run_id': 'r', 'record': {
                     'observation_hash': observation['observation_hash'], 'repo_id': repo, 'approved': True,
                     'actor_id': 'user', 'reason': 'r', 'provenance': {'kind': 'user-message', 'ref': 'm'}}}}}
        _apply_event(copy.deepcopy(state), event)

    def test_legacy_shared_proposal_replays_last_writer(self):
        events, observation = self.stream()
        state = self.replay(events)
        run = state['data']['runs']['r']
        self.assertEqual(run['protected_change_proposals'],
                         {observation['observation_hash']: {'repo_id': 'B', 'observation': observation}})
        self.assertEqual(digest(run), PROPOSAL_RUN)
        with self.assertRaises(WorkflowError) as caught:
            self.approve(state, observation, 'A')
        self.assertEqual(caught.exception.code, 'PROTECTED_CHANGE_BLOCKED')
        self.approve(state, observation, 'B')

    def test_versioned_shared_proposal_keeps_every_proposer(self):
        events, observation = self.stream(version=2)
        state = self.replay(events)
        proposal = state['data']['runs']['r']['protected_change_proposals'][observation['observation_hash']]
        self.assertEqual(proposal, {'repo_id': 'A', 'observation': observation, 'proposal_version': 2,
                                    'repo_ids': ['A', 'B']})
        for repo in 'AB':
            self.approve(state, observation, repo)

    def test_unknown_proposal_version_and_supplied_membership_refused(self):
        from workflow_lib.store import _apply_event
        events, observation = self.stream(version=3)
        with self.assertRaises(WorkflowError):
            self.replay(events[:2])
        events, observation = self.stream(version=2)
        events[1]['payload']['request']['record']['repo_ids'] = ['A', 'B']
        with self.assertRaises(WorkflowError):
            self.replay(events[:2])

    def test_legacy_proposal_projection_passes_full_verify(self):
        from workflow_lib import store, sqlite_store
        from workflow_lib.storage_maintenance import verify_store
        events, observation = self.stream()
        root = self.enterContext(owned_control())
        sqlite_store.initialize_store(root)
        with patch.object(store, '_guard_enforcement_transaction'):
            for event in events:
                store.transact(root, event['sequence'] - 1, event['operation_id'],
                               {'kind': event['kind'], 'payload': event['payload']})
        run = store.read_state(root)['data']['runs']['r']
        self.assertEqual(digest(run), PROPOSAL_RUN)
        result = verify_store(root, full=True)
        self.assertTrue(result['valid'], result)

    def test_propose_command_marks_new_records_version_2(self):
        import json, subprocess, tempfile
        from workflow_lib import store, sqlite_store
        from workflow_lib.storage_maintenance import verify_store
        def cli(base, *args, request):
            path = base / 'request.json'; path.write_text(json.dumps(request))
            result = subprocess.run([sys.executable, str(ROOT / 'skills/workflow/scripts/run.py'), 'enforcement',
                                     *map(str, args), '--input', str(path)], capture_output=True, text=True, timeout=60)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp); root = base / 'control'; sqlite_store.initialize_store(root); repo = base / 'repo'; repo.mkdir()
            for argv in (['init', '-q'], ['config', 'user.email', 'fixture@example.invalid'], ['config', 'user.name', 'Fixture']):
                subprocess.run(['git', *argv], cwd=repo, check=True)
            target = repo / 'acceptance.py'; target.write_text('original rule')
            subprocess.run(['git', 'add', '.'], cwd=repo, check=True)
            subprocess.run(['git', 'commit', '-qm', 'fixture baseline'], cwd=repo, check=True)
            run = {'id': 'r', 'state_version': 0, 'status': 'active', 'governing_digest': 'g',
                   'repositories': {'repo': {'location': str(repo)}}}
            store.transact(root, 0, 'seed', {'kind': 'fixture', 'payload': {'runs': {'r': run}}})
            cli(base, 'adopt', '--root', root, '--operation-id', 'adopt', request={'run_id': 'r', 'authorization': {
                'approved': True, 'actor_id': 'fixture-user', 'run_id': 'r', 'state_version': 0}})
            inventory = {'paths': ['acceptance.py'], 'governing_digest': 'g'}
            cli(base, 'protect-inventory', '--root', root, '--operation-id', 'inventory', request={'run_id': 'r', 'record': {
                'repo_id': 'repo', 'inventory': inventory, 'authorization': {'approved': True, 'actor_id': 'fixture-user',
                    'reason': 'declared acceptance contract', 'governing_digest': 'g', 'inventory_hash': digest(inventory)}}})
            target.write_text('candidate rule')
            cli(base, 'propose-protected-change', '--root', root, '--operation-id', 'proposal',
                request={'run_id': 'r', 'record': {'repo_id': 'repo'}})
            proposals = store.read_state(root)['data']['runs']['r']['protected_change_proposals']
            self.assertEqual([row.get('proposal_version') for row in proposals.values()], [2])
            self.assertNotIn('repo_ids', next(iter(proposals.values())))
            result = verify_store(root, full=True)
            self.assertTrue(result['valid'], result)

class LegacySourceTagConsumerTests(unittest.TestCase):
    """Pre-envelope findings may carry any reviewer source_tags value, including the list ['external'].
    Only DevFlow's own marking (enveloped package or external_finding_packages) makes a finding external."""
    TAGS = ('external', 5, ['external'])

    def decision_run(self, verdict, tags):
        package = {'role': 'pr', 'pr_id': 'pr', 'head_sha': 'head'}
        finding = {'id': 'f', 'owner': 'owner', 'source_tags': tags, 'options': [{'choice': 'reject', 'effect': 'reject'}]}
        return {'id': 'r', 'pending_pr': {'pr_id': 'pr', 'head_sha': 'head'}, 'review_packages': {'pkg': package},
                'reviews': {'pr': [{'review_id': 'review', 'package_hash': 'pkg', 'verdict': verdict,
                                    'actor_id': 'reviewer', 'findings': [finding]}]}}

    def call(self, function, *args, **kwargs):
        try:
            return function(*args, **kwargs)
        except TypeError as exc:
            self.fail('legacy source_tags crashed instead of refusing cleanly: ' + str(exc))

    def test_repair_ignores_non_list_legacy_tags(self):
        from workflow_lib.repair import external_undecided, repair_decision
        for tags in self.TAGS:
            with self.subTest(source_tags=tags):
                run = {'status': 'active', 'actors': {'implementer': 'dev'},
                       'repair_policy': {'enabled': True, 'max_attempts': 3, 'max_elapsed_ms': 10**9, 'max_estimated_cost': 10},
                       'unresolved_findings': [{'id': 'f1', 'severity': 'minor', 'status': 'open', 'source_tags': tags,
                                                'provenance': {'package_hash': 'pkg'}}]}
                self.assertEqual(self.call(external_undecided, run), [])
                self.assertNotEqual(self.call(repair_decision, run, 1)['reason_code'], 'EXTERNAL_FINDING_HUMAN_DECISION')
        # DevFlow-marked findings still need a human decision: listed in the run map, or from an enveloped package.
        run['unresolved_findings'][0]['source_tags'] = ['external']
        self.assertEqual(external_undecided({**run, 'external_finding_packages': {'f1': 'pkg'}}), ['f1'])
        self.assertEqual(external_undecided({**run, 'review_packages': {'pkg': {'role': 'pr', 'untrusted_envelope': 1}}}), ['f1'])
        self.assertEqual(external_undecided({**run, 'review_packages': {'pkg': {'role': 'pr'}}}), [])

    def test_enveloped_rereport_of_untagged_finding_gates_repair(self):
        from workflow_lib.adversarial_reviews import ingest_report_findings
        from workflow_lib.pr_reviews import is_external
        from workflow_lib.repair import external_undecided
        finding = {'id': 'F1', 'severity': 'important', 'path': 'a.py', 'line': 3, 'evidence_refs': ['a.py:3'],
                   'failure_scenario': 'x', 'impact': 'y', 'requested_correction': 'z'}
        run = {'plan': {'work_items': [{'id': 'W1'}]}, 'source_identity': 's',
               'review_packages': {'B': {'role': 'branch', 'package_hash': 'B'},
                                   'NEW': {'role': 'pr', 'package_hash': 'NEW', 'untrusted_envelope': 1}}}

        def review(package, role, row, verdict):
            return {'review_id': 'R-' + package, 'package_hash': package, 'actor_id': 'a', 'invocation_ref': 'i',
                    'role': role, 'perspective': 'code', 'verdict': verdict, 'findings': [row]}
        run = ingest_report_findings(run, review('B', 'branch', finding, 'request-changes'))
        self.assertEqual(external_undecided(run), [])
        run = ingest_report_findings(run, review('NEW', 'pr', {**finding, 'source_tags': ['external']}, 'changes-requested'))
        self.assertEqual(run['external_finding_packages'], {'F1': 'NEW'})
        self.assertIsNone(run['unresolved_findings'][0].get('source_tags'))
        self.assertTrue(is_external(run, run['unresolved_findings'][0]))
        self.assertEqual(external_undecided(run), ['F1'])
        decided = {**run, 'pr_human_decisions': [{'package_hash': 'NEW', 'finding_id': 'F1'}]}
        self.assertEqual(external_undecided(decided), [])

    def test_legacy_repair_claim_replays_ready(self):
        from workflow_lib.store import _apply_event, _empty
        run = {'id': 'r', 'status': 'active', 'actors': {'implementer': 'dev'},
               'repair_policy': {'enabled': True, 'max_attempts': 3, 'max_elapsed_ms': 10**9, 'max_estimated_cost': 10,
                                 'no_progress_window': 2},
               'unresolved_findings': [{'id': 'f1', 'severity': 'important', 'status': 'open', 'source_tags': ['external'],
                                        'provenance': {'package_hash': 'pkg'}}]}
        events = stored([{'id': 'seed', 'kind': 'fixture', 'payload': {'runs': {'r': run}}},
                         {'id': 'claim', 'kind': 'domain.repair.claim', 'payload': {'request': {
                             'run_id': 'r', 'cycle_id': 'c1', 'delta_hash': LEGACY_CLAIM[0], 'claimed_at_ms': 1,
                             'estimated_cost': 1}}}])
        state = _empty()
        for event in events:
            try:
                _apply_event(state, copy.deepcopy(event), replay=True)
            except WorkflowError as exc:
                self.fail('2482b13 repair claim no longer replays: ' + exc.code + ': ' + str(exc))
        self.assertEqual(state['data']['runs']['r']['repair_cycles'][0]['status'], 'claimed')
        self.assertEqual(digest(state['data']['runs']['r']), LEGACY_CLAIM[1])

    def test_external_only_decision_refuses_non_list_legacy_tags(self):
        from workflow_lib.pr_reviews import record_pr_human_decision
        for tags in self.TAGS:
            with self.subTest(source_tags=tags):
                run = self.decision_run('changes-requested', tags)
                with self.assertRaisesRegex(ValueError, 'current review finding option'):
                    self.call(record_pr_human_decision, run, 'pkg', 'owner', 'f', 'accept', 'why',
                              provenance={'kind': 'user-message', 'ref': 'm'})

    def test_owner_decision_with_non_list_legacy_tags_matches_2482b13(self):
        from workflow_lib.pr_reviews import record_pr_human_decision
        for tags in self.TAGS:
            with self.subTest(source_tags=tags):
                run = self.decision_run('human-decision-required', tags)
                try:
                    decision = self.call(record_pr_human_decision, run, 'pkg', 'owner', 'f', 'reject', 'explicit choice')
                except WorkflowError as exc:
                    self.fail('2482b13 accepted this owner decision: ' + exc.code)
                self.assertEqual(decision['id'], LEGACY_OWNER_DECISION)
                self.assertNotIn('provenance', decision)
                with self.assertRaisesRegex(ValueError, 'named owner'):
                    self.call(record_pr_human_decision, run, 'pkg', 'someone', 'f', 'reject', 'explicit choice')

    def test_every_new_pr_package_carries_the_envelope(self):
        """Every runtime writer of a review.package.prepared event takes its package from a builder; only
        prepare_pr_review builds PR packages, and it always sets the envelope marker."""
        import ast
        from test_untrusted_text_hardening import UntrustedEnvelopeTests
        from workflow_lib.pr_reviews import prepare_pr_review
        from workflow_lib.reviews import prepare_review
        builders = {'prepare_pr_review', 'prepare_review', 'prepare'}  # prepare: standalone session packages
        writers = []
        for path in sorted((ROOT / 'skills/workflow/scripts').rglob('*.py')):
            if 'review.package.prepared' not in path.read_text(encoding='utf-8'):
                continue
            tree = ast.parse(path.read_text(encoding='utf-8'))
            for function in (n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))):
                emits = [n for n in ast.walk(function) if isinstance(n, ast.Dict) and any(
                    isinstance(k, ast.Constant) and k.value == 'kind' and isinstance(v, ast.Constant)
                    and v.value == 'review.package.prepared' for k, v in zip(n.keys, n.values))]
                emits += [n for n in ast.walk(function) if isinstance(n, ast.Call) and n.args
                          and isinstance(n.args[0], ast.Constant) and n.args[0].value == 'review.package.prepared']
                if not emits:
                    continue
                assignments = sorted(((n.lineno, n.value) for n in ast.walk(function) if isinstance(n, ast.Assign)
                                      and any(isinstance(t, ast.Name) and t.id == 'package' for t in n.targets)),
                                     key=lambda row: row[0])
                for emit in emits:
                    where = f'{path.relative_to(ROOT)}:{emit.lineno}'
                    writers.append(where)
                    prior = [value for line, value in assignments if line < emit.lineno]
                    self.assertTrue(prior, where + ' writes a package with no builder assignment')
                    value = prior[-1]
                    name = (value.func.attr if isinstance(value.func, ast.Attribute) else getattr(value.func, 'id', None)) \
                        if isinstance(value, ast.Call) else None
                    self.assertIn(name, builders, where + ' writes a package not produced by a known builder')
        self.assertEqual(len(writers), 3, writers)  # pr-package, package, review driver
        for role in ('pr', 'PR'):
            with self.assertRaises(ValueError):
                prepare_review({'id': 'r'}, role, {'repo': {'base': 'a', 'head': 'b'}})
        fixture = UntrustedEnvelopeTests('test_pr_comment_fake_report_contract_enveloped')
        fixture.setUp(); self.addCleanup(fixture.doCleanups)
        package = prepare_pr_review(fixture.run, fixture.snapshot, fixture.repo)
        self.assertEqual(package['untrusted_envelope'], 1)
        self.assertEqual(package['package_hash'], digest({k: v for k, v in package.items() if k != 'package_hash'}))


if __name__ == '__main__':
    unittest.main()
