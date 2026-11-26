"""Events written before the SEC-5 hardening replay to their original identities.

Expected values are literals computed once by running the same inputs through the
pre-hardening reducer (2482b13); no old code is imported at test time.
"""
import copy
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
PR_FINDINGS = {  # id -> (definition_hash, finding_hash) under 2482b13
    'f-plain': ('c061ddcfb64026b15fc7793aec164f4b890be2da163e4d9647e25fcca931c081',
                'e5ff8d5a036298744cb707ec71a8bd921ddb2eaf1ec3512dba5f4ed6758cf9d2'),
    'f-human': ('f5b3b3718701a4785f24aaf74470e6611c74b596922f9a56018b7747f6e0aba9',
                'b89e0a24e689dfc470a0224a51dee1d33e5637d9a4b2d9279a46b8b3947de277'),
    'f-tags': ('45f624fda05fe30ba870b2dfc05caa2ff7b86c5b784ce9544de2465da90d0cec',
               '7b5d76ecdb2aa78dcf9abdfbb90acb1d0f6981683d411342f478efec682ea8ff'),
}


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

    def legacy_pr_stream(self):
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
            {**base, 'id': 'f-tags', 'source_tags': ['external']}])
        subject['model_receipts'][code['model_invocation_id']]['review_report_hash'] = fixture.api().semantic_report_hash(code)
        seed = copy.deepcopy(subject)
        state = _empty(); state['data']['runs'] = {'r': subject}; events = []
        for report in reports:
            actual = record_pr_review(state['data']['runs']['r'], package['package_hash'], {
                'role': 'pr', 'actor_id': report['actor_id'], 'invocation_ref': report['invocation_ref'],
                'model_invocation_id': report['model_invocation_id'], 'tool_available': True}, report)
            event = {'kind': 'review.recorded', 'payload': {'run_id': 'r', 'review': actual}}
            _apply_event(state, copy.deepcopy(event)); events.append(event)
        # The stream is byte-identical to the one 2482b13 writes for the same reports.
        self.assertEqual(digest(seed), PR_SEED)
        self.assertEqual(digest(events), PR_EVENTS)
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


if __name__ == '__main__':
    unittest.main()
