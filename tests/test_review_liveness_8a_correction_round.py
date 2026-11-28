"""Additive8a correction regressions; owned transports, both storage layouts.

The three retained findings below are copied byte-for-byte as logical values,
without shortened IDs, summaries, controls, provenance or obligations. Existing
refusal/empty-envelope cases are preservation; only the four actual defects
claim RED. No imported TestCase class is exposed for duplicate collection.
"""
import copy
import hashlib
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import test_hook_body_refs as hook_fixture
import test_review_dispatch as native_fixture
import test_review_replay_conflicts as replay_fixture
import test_review_phase_evidence_liveness as phase_fixture
import test_pr_integration as pr_fixture
from commands import review as command_review
from workflow_lib import store, sqlite_store, native_runtime, review_dispatch
from workflow_lib import adversarial_reviews, reviews
from workflow_lib.briefs import assemble_brief
from workflow_lib.context_artifacts import store_context_artifact, inspect_context_artifact
from workflow_lib.document_units import canonical, digest
from workflow_lib.hook_envelopes import project_control, load_control, HOST_MESSAGE
from workflow_lib.lifecycle_hooks import run_lifecycle_hook

REAL_FINDINGS = json.loads(r'''
[
  {
    "definition_hash": "47eeaf983d75a62ed25cd3bfe128b5f8bf50c02a3a4222c6bd1c9a31dc89206f",
    "evidence_refs": [
      "package:0f0625c9ba84a5464ee8492e7f8961cd1d5c69faede82df73640f5b4308685dc",
      "skills/workflow/scripts/commands/review.py:249",
      "skills/workflow/scripts/workflow_lib/pr_reviews.py:241",
      "skills/workflow/scripts/workflow_lib/pr_reviews.py:307",
      "skills/workflow/scripts/workflow_lib/adversarial_reviews.py:183",
      "skills/workflow/scripts/run.py:381",
      "spec:f4b5df0e5071523f5b29aede180f3f7e8d280b18dccc90896ff94c669d1a8988#PHASE-LIVE-ADMISSION-ACCEPTANCE"
    ],
    "failure_scenario": "Inside the 8a boundary: the new shared review-record replay comparison must preserve exact committed retries, including legacy-policy PR records. For a PR changing a.py and z.py, a legacy-policy report with reviewed_files [\"z.py\", \"a.py\"] passes record_pr_review's sorted coverage check. Recording stores [\"a.py\", \"z.py\"]. Retrying the identical accepted request with the same operation, package, actor, invocation and receipt then compares semantic_report_hash(recorded) against semantic_report_hash(report). That hash preserves array order, so the new comparison raises OPERATION_CONFLICT. Both the command handler and CLI shortcut reach this comparison. This follows directly from the inspected source; no reproduction was executed.",
    "id": "CODE-8A-PR-EXACT-REPLAY-NORMALIZATION",
    "impact": "A successfully committed PR review cannot be retried with its original accepted inputs. This breaks the required exact-replay compatibility despite no report or reviewer input changing.",
    "item_id": "PHASE-LIVE-ADMISSION-ACCEPTANCE",
    "line": 253,
    "mandatory": true,
    "obligations": [
      "CODE-8A-PR-EXACT-REPLAY-NORMALIZATION"
    ],
    "path": "skills/workflow/scripts/commands/review.py",
    "provenance": {
      "actor_id": "codex-phase-live-item-code-reviewer",
      "invocation_ref": "codex://01a1ebbb-7b6f-70f1-af5d-f69599e5302c",
      "package_hash": "0f0625c9ba84a5464ee8492e7f8961cd1d5c69faede82df73640f5b4308685dc",
      "perspective": "code",
      "review_id": "ec065c126b1927bac217922447e7fea4c52c5d6c51271f8734e8deb8eb91720d",
      "role": "item"
    },
    "requested_correction": "Make the shared replay identity comparison account for the existing PR admission/storage representation consistently, while retaining historical hashes, seals and stored facts. Add an additive regression covering an identical legacy-policy PR retry with an unsorted multi-file reviewed_files list through command and CLI paths in both stores. Keep conflicting semantic inputs rejected and committed retries free of phase-file reads.",
    "required_perspectives": [
      "code"
    ],
    "severity": "important",
    "status": "open"
  },
  {
    "definition_hash": "34a9282875ed3afcb3e760688b22191598cac54d32c64a80a58d987daf8d5963",
    "evidence_refs": [
      "spec:f4b5df0e5071523f5b29aede180f3f7e8d280b18dccc90896ff94c669d1a8988#PHASE-LIVE-ADMISSION-ACCEPTANCE",
      "package:0f0625c9ba84a5464ee8492e7f8961cd1d5c69faede82df73640f5b4308685dc",
      "skills/workflow/scripts/commands/review.py:124",
      "skills/workflow/scripts/workflow_lib/review_driver.py:56",
      "skills/workflow/scripts/workflow_lib/review_summary.py:57",
      "skills/workflow/scripts/workflow_lib/finding_index.py:88",
      "skills/workflow/scripts/workflow_lib/review_dispatch.py:44",
      "tests/test_review_phase_evidence_liveness.py:133"
    ],
    "failure_scenario": "Inside the 8a boundary: the bound implementation contract explicitly requires a new reuse event to refuse unavailable original phase evidence. Record two passing reviews for the same unchanged package and perspective, using separate invocations of the established reviewer actor. Delete only the older review's phase artifact, then issue a fresh review reuse operation naming that older review_id. The command calls adapter.live(subject), which verifies only review_coverage(...).effective, selecting the newer report. The subsequent record_reuse reducer calls review_reuse(..., live=False); _recorded_review and validate_review_model perform journal-only checks and do not reject an otherwise current older report merely because another report superseded its seat. Consequently, the named older report's unavailable evidence is never inspected. This is a producer dependency-selection gap, not a demand to implement the deferred 8b generic append hook. The scenario was established by static inspection, not execution.",
    "id": "ARCH-LIVE8A-REUSE-ORIGINAL-EVIDENCE",
    "impact": "A fresh reuse event can record reusable=true and UNCHANGED_ORIGINAL_REVIEW for an original report whose retained phase evidence is unavailable. The supplied reuse regression checks the latest report and therefore does not exercise this bypass.",
    "item_id": "PHASE-LIVE-ADMISSION-ACCEPTANCE",
    "line": 130,
    "mandatory": true,
    "obligations": [
      "ARCH-LIVE8A-REUSE-ORIGINAL-EVIDENCE"
    ],
    "path": "skills/workflow/scripts/commands/review.py",
    "provenance": {
      "actor_id": "codex-phase-live-item-architecture-reviewer",
      "invocation_ref": "codex://01a1ef32-5c7a-7d62-84dd-d2d32e204821",
      "package_hash": "0f0625c9ba84a5464ee8492e7f8961cd1d5c69faede82df73640f5b4308685dc",
      "perspective": "architecture",
      "review_id": "9738e999ebfede7578984810962df5b71a4e20c6acd0bdaac1d21fbb33106918",
      "role": "item"
    },
    "requested_correction": "Before a fresh reuse operation calls adapter.event, verify the exact journal-held review named by record.review_id using the actual workflow root or selected session artifact directory. Preserve committed-operation replay without live phase reads and preserve the deferred 8b append partition. Add an exercising regression with two reports for the same current seat, missing evidence only for the older report being reused, and verify refusal without mutation.",
    "required_perspectives": [
      "architecture"
    ],
    "severity": "important",
    "status": "open"
  },
  {
    "definition_hash": "7a04f6070931887450eb56f88f61d8cbf41c2235253b1628b051f85194618751",
    "evidence_refs": [
      "package:0f0625c9ba84a5464ee8492e7f8961cd1d5c69faede82df73640f5b4308685dc",
      "skills/workflow/scripts/commands/review.py:249",
      "skills/workflow/scripts/workflow_lib/reviews.py:232",
      "skills/workflow/scripts/workflow_lib/reviews.py:279",
      "skills/workflow/scripts/workflow_lib/review_authorizations.py:220",
      "tests/test_review_replay_identity.py:74",
      "spec:f4b5df0e5071523f5b29aede180f3f7e8d280b18dccc90896ff94c669d1a8988#PHASE-LIVE-ADMISSION-ACCEPTANCE"
    ],
    "failure_scenario": "Inside the 8a boundary: this concerns the changed shared acceptance replay-identity comparison and the mandatory preservation of genuine legacy exact retries. A legacy acceptance review without controlled-acceptance opt-in can admit a report containing a nonempty requirements array. record_review retains requirements only inside the controlled_acceptance branch, so the committed review lacks that array. Repeating the identical review-record request now selects acceptance_report_hash solely because the stored role is acceptance. It compares requirements=null in the committed projection with the original requirements array in the unchanged request and raises OPERATION_CONFLICT. The CLI shares this handler, so both command and CLI retries are affected in both stores. This conclusion follows from static inspection; no reproduction was executed.",
    "id": "SEC-LIVE8A-LEGACY-ACCEPTANCE-RETRY",
    "impact": "An already-committed acceptance request cannot reliably return its stored facts on an exact retry. This breaks the explicitly preserved legacy retry contract and can obstruct recovery after a lost response despite unchanged report, actor, invocation, receipt and package inputs. The supplied acceptance replay regression exercises controlled acceptance, which retains requirements, and therefore does not cover this case.",
    "item_id": "PHASE-LIVE-ADMISSION-ACCEPTANCE",
    "line": 249,
    "mandatory": true,
    "obligations": [
      "SEC-LIVE8A-LEGACY-ACCEPTANCE-RETRY"
    ],
    "path": "skills/workflow/scripts/commands/review.py",
    "provenance": {
      "actor_id": "codex-phase-live-item-security-reviewer",
      "invocation_ref": "codex://01a1ef39-bc42-7150-a2d3-007b11ff79a3",
      "package_hash": "0f0625c9ba84a5464ee8492e7f8961cd1d5c69faede82df73640f5b4308685dc",
      "perspective": "security",
      "review_id": "80dde114d3b97059af408c23529f458cc68249140ac2ebb849df4bbaf9898155",
      "role": "item"
    },
    "requested_correction": "Preserve exact legacy acceptance retries using identity information actually retained for the original request, while retaining complete requirements comparison for controlled acceptance and rejecting genuinely changed requests. Do not rewrite historical reports, IDs or seals. Add coverage for identical legacy acceptance reports containing requirements through command and CLI paths in both layouts, alongside the existing controlled-acceptance conflict cases.",
    "required_perspectives": [
      "security"
    ],
    "severity": "important",
    "status": "open"
  }
]
''')

BASE_CONTROL = {'implementation_contracts': {'binding': {'owned': 'binding'},
                              'records': [{'behaviors': [{'id': 'owned',
                                                          'text': 'Preserve full bodies.'}],
                                           'contract_hash': 'cccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccc',
                                           'scope': {'item_id': 'W1', 'role': 'item'}}],
                              'required': True},
 'run_id': 'owned',
 'stage': 'implementation',
 'verdict': 'block',
 'work_items': [{'id': 'W1', 'kind': 'code', 'verification_target_ids': ['owned.case']}]}
NO_FINDING_VARIANTS = [{}, {'unresolved_findings': []}, {'unresolved_findings': [], 'blocking': True}, {'status': 'block', 'blockers': ['owned-control']}]
NO_FINDING_DIGESTS = ['ea32f3745af2e69e8ef8057619fa728f756a2ff51307a929eb000d06b0270347', 'c3a92e0d1c0c0725aebf3203f8f12f992e9414cf3679ab01605ccecc8f4006d5', '080d57876a9d344d7f80804ee197fb6a719d9d82d7ddff7b25c92f33e57e8130', '10225fbc8ff2e1703b08dd321b54b4ff85913d8da6092ef87e776270e74bbec3']

class CorrectionRoundTests(unittest.TestCase):
    layouts = (phase_fixture.legacy_root, sqlite_store.initialize_store)

    def helper(self, cls):
        value = cls()
        self.addCleanup(value.doCleanups)
        return value

    def seed(self, root, data, operation):
        state = store.read_state(root)
        store.transact(root, state['version'], operation, {'kind': 'fixture', 'payload': data})

    def replay_args(self, root, package, report, actor, invocation, operation):
        return ['review', 'record', '--root', str(root), '--run-id', 'run',
                '--package-hash', package['package_hash'], '--actor-id', actor,
                '--invocation-ref', invocation, '--tool-available',
                '--report-json', json.dumps(report), '--operation-id', operation]

    def successful_setup(self, response):
        code, body = response
        if code:
            raise RuntimeError('Owned correction fixture refused setup: ' + repr(body))
        return body

    def assert_retry(self, helper, endpoint, args, root):
        before = store.read_state(root)
        with patch.object(native_runtime, 'inspect_agent_messages',
                          side_effect=AssertionError('Committed retry must read no phase files.')):
            code, body = helper.call(endpoint, args)
        self.assertEqual(code, 0, body)
        self.assertTrue(body['replayed'])
        self.assertEqual(store.read_state(root), before)

    def test_real_three_findings_fit_and_round_trip(self):
        original = hook_fixture._Project.cli
        def start_with_preserved_findings(project, *args, **kwargs):
            if args[:2] == ('run', 'start'):
                state = store.read_state(project.root)
                store.transact(project.root, state['version'], 'preserved-findings-before-run',
                    {'kind': 'findings.preserved', 'payload': {'unresolved_findings': copy.deepcopy(REAL_FINDINGS)}})
            return original(project, *args, **kwargs)
        with tempfile.TemporaryDirectory() as temp, patch.object(
                hook_fixture._Project, 'cli', start_with_preserved_findings):
            project = hook_fixture._Project(Path(temp), targets=13, active=False)
            # Setup only: a committed project setting puts the request's 98,304 bytes at the effective limit.
            (project.repo / 'docs' / 'devflow-settings.json').write_text(json.dumps(
                {'schema_version': 1, 'limits': {'context.brief_max_bytes': 98304}}))
            project.git('add', 'docs/devflow-settings.json')
            project.git('commit', '-qm', 'Raise the brief budget in committed settings')
            subject = project.run()
            parent = assemble_brief(subject, subject['context'], project.plan['stage'], ['W1'], 98304)
            self.assertEqual(canonical(parent['unresolved_findings']), canonical(REAL_FINDINGS))
            reply = run_lifecycle_hook('prepare-context', {'root': str(project.root),
                'run_id': 'bounded-fixture', 'envelope': parent, 'item_ids': ['W1'],
                'stage': 'implementation', 'context_max_bytes': 98304}, required=True)
            self.assertEqual(reply['status'], 'allow', reply)
            self.assertLessEqual(len(canonical(reply)), 8192)
            wire = reply['result']
            self.assertEqual(wire['control_projection_version'], 1)
            row = wire['unresolved_findings']
            self.assertIsInstance(row, dict)
            self.assertEqual(row['name'], 'unresolved_findings')
            self.assertEqual(row['record_count'], len(REAL_FINDINGS))
            self.assertEqual(row['binding_hash'], digest(REAL_FINDINGS))
            self.assertEqual(row['severity_counts']['important'], 3)
            self.assertEqual(row['status_counts']['open'], 3)
            hydrated = load_control(project.root, wire, expected=parent)
            self.assertEqual(canonical(hydrated['unresolved_findings']), canonical(REAL_FINDINGS))
            self.assertEqual(canonical(hydrated), canonical(inspect_context_artifact(
                project.root, wire['full_result_artifact_id'])))
            self.assertIn('complete', reply['message'])
            self.assertIn('artifact', reply['message'])
            self.assertIn('complete context artifact', HOST_MESSAGE)

    def test_finding_correspondence_and_artifact_integrity(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            parent = {**copy.deepcopy(BASE_CONTROL), 'unresolved_findings': copy.deepcopy(REAL_FINDINGS)}
            reference = store_context_artifact(root, parent, {'kind': 'owned-finding-parent'})
            wire = {**project_control(parent), 'full_result_artifact_id': reference['artifact_id']}
            self.assertIsInstance(wire['unresolved_findings'], dict)
            for field, value in [('name', 'foreign-findings'), ('record_count', 4),
                                 ('binding_hash', '0' * 64), ('status_counts', {'open': 0}),
                                 ('severity_counts', {'important': 0})]:
                with self.subTest(inline=field):
                    changed = copy.deepcopy(wire)
                    changed['unresolved_findings'][field] = value
                    with self.assertRaises(store.WorkflowError):
                        load_control(root, changed, expected=parent)
            for change in ('body', 'missing', 'order', 'insert'):
                with self.subTest(full=change):
                    changed = copy.deepcopy(parent)
                    rows = changed['unresolved_findings']
                    if change == 'body':
                        rows[0]['impact'] += ' Altered.'
                    elif change == 'missing':
                        rows.pop()
                    elif change == 'order':
                        rows.reverse()
                    else:
                        rows.append({**copy.deepcopy(rows[0]), 'id': 'foreign-insertion'})
                    other = store_context_artifact(root, changed, {'kind': 'owned-altered-body'})
                    with self.assertRaises(store.WorkflowError):
                        load_control(root, {**wire, 'full_result_artifact_id': other['artifact_id']}, expected=parent)
            artifact = Path(reference['artifact_ref'])
            original = artifact.read_bytes()
            for change in ('corrupt', 'missing'):
                with self.subTest(artifact=change):
                    artifact.write_bytes(original + b'corrupt') if change == 'corrupt' else artifact.unlink()
                    with self.assertRaises(store.WorkflowError):
                        load_control(root, wire, expected=parent)
                    artifact.write_bytes(original)

    def test_no_findings_wire_bytes_unchanged(self):
        for variant, expected in zip(NO_FINDING_VARIANTS, NO_FINDING_DIGESTS):
            with self.subTest(variant=variant):
                wire = project_control({**copy.deepcopy(BASE_CONTROL), **variant})
                self.assertEqual(hashlib.sha256(canonical(wire)).hexdigest(), expected)
        self.assertEqual(HOST_MESSAGE, 'Load the complete context artifact before proceeding; '
                         'this inline envelope contains control state only.')

    def test_pr_retry_storage_normalization(self):
        for initialize in self.layouts:
            helper = self.helper(replay_fixture.ReviewReplayConflictTests)
            client = pr_fixture.FullPrCommandFlowTests()
            client.setUp()
            self.addCleanup(client.tearDown)
            (client.repo / 'z.txt').write_text('Owned second changed file.\n')
            subprocess.run(['git', 'add', 'z.txt'], cwd=client.repo, check=True)
            subprocess.run(['git', 'commit', '-qm', 'Owned two-file PR'], cwd=client.repo, check=True)
            client.head = subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=client.repo, text=True).strip()
            client.hosted_head = client.head
            data = copy.deepcopy(store.read_state(client.root)['data'])
            data['runs']['run']['pending_pr']['head_sha'] = client.head
            data['runs']['run'].update(items={}, active_attempt=None, state_version=0, unavailable_gates=[])
            root = client.root / ('correction-' + initialize.__name__)
            initialize(root)
            store.transact(root, 0, 'owned-two-file-source', {'kind': 'fixture', 'payload': data})
            client.root = root
            original_api = client.api
            def api(method, path, body=None):
                if method == 'GET' and '/pulls/1/files?' in path:
                    return [{'filename': 'a.txt'}, {'filename': 'z.txt'}]
                if method == 'GET' and '/pulls/1/commits?' in path:
                    commits = subprocess.check_output(
                        ['git', 'rev-list', '--reverse', client.base + '..' + client.head],
                        cwd=client.repo, text=True).splitlines()
                    return [{'sha': commit} for commit in commits]
                result = original_api(method, path, body)
                if method == 'GET' and path.endswith('/pulls/1'):
                    result = {**result, 'changed_files': 2}
                return result
            with patch.object(client, 'api', side_effect=api), patch.object(command_review, 'GithubClient', return_value=client):
                package = self.successful_setup(helper.call('command', ['review', 'pr-package', '--root', str(root),
                    '--run-id', 'run', '--repository', str(client.repo), '--operation-id', 'owned-package']))['package']
                report = {'package_hash': package['package_hash'], 'verdict': 'pass',
                          'reviewed_files': ['z.txt', 'a.txt'], 'findings': []}
                args = self.replay_args(root, package, report, 'independent', 'legacy:owned-pr', 'owned-record')
                recorded = self.successful_setup(helper.call('command', args))
                self.assertEqual(recorded['reviewed_files'], ['a.txt', 'z.txt'])
                for endpoint in ('command', 'cli'):
                    with self.subTest(storage=initialize.__name__, endpoint=endpoint):
                        self.assert_retry(helper, endpoint, args, root)
                        changed = list(args)
                        changed[changed.index('--report-json') + 1] = json.dumps({**report, 'reviewed_files': ['a.txt']})
                        helper.assert_conflict(endpoint, changed, root)

    def test_legacy_acceptance_retry_normalization(self):
        for initialize in self.layouts:
            helper = self.helper(replay_fixture.ReviewReplayConflictTests)
            root = Path(self.enterContext(tempfile.TemporaryDirectory())) / 'control'
            initialize(root)
            run = {'id': 'run', 'status': 'active', 'state_version': 0, 'unavailable_gates': [],
                   'actors': {'implementer': 'owned-dev'}, 'items': {}, 'active_attempt': None,
                   'plan': {'spec_hash': 'owned-legacy', 'work_items': []}, 'reviews': {}}
            package = {'schema_version': 1, 'role': 'acceptance', 'run_id': 'run',
                       'spec_hash': 'owned-legacy', 'plan_hash': digest(run['plan']), 'repositories': {}}
            package['package_hash'] = digest(package)
            run['review_packages'] = {package['package_hash']: package}
            store.transact(root, 0, 'owned-legacy-source', {'kind': 'fixture', 'payload': {'runs': {'run': run}}})
            report = {'package_hash': package['package_hash'], 'verdict': 'pass', 'findings': [],
                      'requirements': [{'id': 'R1', 'verdict': 'MET', 'citations': [],
                                        'rationale': 'Owned historical acceptance without controlled opt-in.'}]}
            args = self.replay_args(root, package, report, 'independent', 'legacy:acceptance', 'owned-record')
            recorded = self.successful_setup(helper.call('command', args))
            self.assertNotIn('requirements', recorded)
            for endpoint in ('command', 'cli'):
                with self.subTest(storage=initialize.__name__, endpoint=endpoint):
                    self.assert_retry(helper, endpoint, args, root)
                    changed = list(args)
                    changed[changed.index('--report-json') + 1] = json.dumps({**report, 'verdict': 'block'})
                    helper.assert_conflict(endpoint, changed, root)

    def test_fresh_reuse_checks_exact_original_evidence(self):
        for initialize in self.layouts:
            helper = self.helper(phase_fixture.PhaseEvidenceLivenessTests)
            fixture = helper.fixture(initialize)
            root, package, report, first_receipt = fixture
            first = self.successful_setup(helper.admit(fixture, 'owned-first-admission'))
            transport = self.helper(native_fixture.ReviewDispatchTests)
            _, _, request, backend = transport.native_fixture()
            request.update(invocation_id='owned-newer-specialist', diagnostic=False, context_max_bytes=32768)
            text = json.dumps(report)
            backend.configured = {'thread_id': 'owned-newer-thread', 'invocation_ref': 'codex://owned-newer-thread'}
            backend.agent_messages = [{'type': 'agentMessage', 'id': 'newer-final', 'phase': 'final_answer', 'text': text}]
            backend.invoke.return_value.update(output=text, invocation_ref='codex://owned-newer-thread')
            with patch.object(native_runtime, 'policy', return_value=transport.policy()), \
                 patch.object(native_runtime, 'CodexBackend', return_value=backend):
                second_receipt = review_dispatch.dispatch_workflow_review(root, request, 'owned-newer-dispatch')
            if second_receipt['status'] != 'allow':
                raise RuntimeError('Owned second specialist refused: ' + repr(second_receipt))
            second = self.successful_setup(helper.admit((root, package, report, second_receipt), 'owned-second-admission'))
            run = store.read_state(root)['data']['runs']['run']
            self.assertEqual(adversarial_reviews.review_coverage(run, 'branch')['effective']['security']['review_id'], second['review_id'])
            self.assertNotEqual(first['review_id'], second['review_id'])
            helper.damage(fixture, 'missing')
            self.assertIsNotNone(native_runtime.inspect_agent_messages(root, second_receipt))
            path = root.parent / 'owned-reuse-older.json'
            path.write_text(json.dumps({'id': 'owned-reuse-older', 'review_id': first['review_id']}))
            before = store.read_state(root)
            code, response = helper.command(root, 'reuse', '--input', str(path), '--operation-id', 'owned-reuse-older')
            self.assertNotEqual(code, 0, 'Fresh reuse must verify the exact older assessment, not only the effective newer seat.')
            self.assertEqual(response['error'], 'NATIVE_MESSAGE_EVIDENCE_INVALID')
            self.assertEqual(store.read_state(root), before)
