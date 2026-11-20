"""Receipt/acceptance replay identity and stale-only append preservation.

Owned native transports and repository fixtures are synthetic. Public command
and CLI paths use the same real persisted operations, without phase-file reads
on retry. Stale-only append is preservation, not commit-7 defect RED.
"""
import copy
import json
import unittest
from unittest.mock import patch

import test_review_replay_conflicts as replay
import test_review_dispatch as native
import test_review_authorizations as authorization
from workflow_lib import adversarial_reviews, native_runtime, review_dispatch, reviews, store


class ReviewReplayIdentityTests(unittest.TestCase):
    def helper(self):
        helper = replay.ReviewReplayConflictTests()
        self.addCleanup(helper.doCleanups)
        return helper

    def branch_fixture(self, initialize):
        helper = self.helper()
        live, fixture = helper.fixture(initialize, admitted=True)
        live.damage(fixture, 'missing')
        return helper, fixture

    def arguments(self, fixture):
        root, package, report, receipt = fixture
        return ['review', 'record', '--root', str(root), '--run-id', 'run',
                '--package-hash', package['package_hash'], '--actor-id', 'independent',
                '--invocation-ref', receipt['invocation_ref'], '--tool-available',
                '--model-invocation-id', receipt['invocation_id'],
                '--report-json', json.dumps(report), '--operation-id', 'owned-review']

    def change(self, args, flag, value):
        args = list(args)
        offset = args.index(flag)
        args[offset:offset + 2] = [] if value is None else [flag, value]
        return args

    def reply(self, helper, fixture, endpoint, args, conflict=None):
        root = fixture[0]
        before = store.read_state(root)
        code, response = helper.call(endpoint, args)
        if conflict:
            self.assertNotEqual(code, 0, conflict)
            self.assertEqual(response['error'], 'OPERATION_CONFLICT')
        else:
            self.assertEqual(code, 0, response)
            self.assertTrue(response['replayed'])
        self.assertEqual(store.read_state(root), before)

    def test_record_replay_binds_receipt_identity(self):
        for initialize in replay.ReviewReplayConflictTests.layouts:
            helper, fixture = self.branch_fixture(initialize)
            args = self.arguments(fixture)
            for endpoint in ('command', 'cli'):
                for via in ('flag', 'report'):
                    with self.subTest(storage=initialize.__name__, endpoint=endpoint, via=via):
                        changed = self.change(args, '--model-invocation-id', 'foreign-receipt' if via == 'flag' else None)
                        if via == 'report':
                            changed = self.change(changed, '--report-json', json.dumps(
                                {**fixture[2], 'model_invocation_id': 'foreign-receipt'}))
                        self.reply(helper, fixture, endpoint, changed,
                                   'A changed receipt ID is not the committed review retry.')
                for via in ('explicit', 'omitted'):
                    with self.subTest(storage=initialize.__name__, endpoint=endpoint, exact=via):
                        exact = args if via == 'explicit' else self.change(args, '--model-invocation-id', None)
                        self.reply(helper, fixture, endpoint, exact)

    def acceptance_fixture(self, initialize, helper):
        owned = native.ReviewDispatchTests()
        self.addCleanup(owned.doCleanups)
        original, repo, request, backend = owned.native_fixture()
        data = store.read_state(original)['data']
        run = data['runs']['run']
        run.update(review_ids=[], state_version=0, unavailable_gates=[])
        run['verification_proofs'] = {'owned-green': {'id': 'owned-green', 'passed': True,
            'kind': 'code', 'phase': 'GREEN', 'source_identity': run['source_identity'],
            'item_id': 'W1', 'token': 't', 'fresh': True}}
        head = next(iter(run['review_packages'].values()))['repositories']['repo']['head']
        package = reviews.prepare_review(run, 'acceptance',
                    {'repo': {'location': str(repo), 'base': head, 'head': head}})
        run['review_packages'] = {package['package_hash']: package}
        binding = data['host_bindings']['review']
        binding.update(role='acceptance-reviewer', package_hash=package['package_hash'])
        binding.pop('perspective', None)
        request.pop('perspective', None)
        root = original.parent / 'acceptance'
        initialize(root)
        store.transact(root, 0, 'owned-acceptance-fixture', {'kind': 'fixture', 'payload': data})
        def command(name, value, operation=None):
            path = root.parent / 'owned-input.json'
            path.write_text(json.dumps(value))
            args = ['review', name, '--root', str(root), '--run-id', 'run', '--input', str(path)]
            if operation:
                args += ['--operation-id', operation]
            code, response = helper.call('command', args)
            if code:
                raise RuntimeError('Owned acceptance setup refused: ' + repr(response))
            return response
        proposed = command('model-proposal', {**authorization.selection(), 'model': 'small-sounding-preferred'})
        command('authorize-model', {'proposal': proposed, 'confirmed_hash': proposed['proposal_hash'],
                'actor_id': 'fixture-human', 'provenance': {'kind': 'user-message',
                'ref': 'synthetic:owned-replay-consent'}}, 'owned-consent')
        report = {'package_hash': package['package_hash'], 'verdict': 'pass', 'findings': [],
            'review_input_ref': adversarial_reviews.review_input_id(package),
            'reviewed_inputs': copy.deepcopy(package['review_inputs']), 'requirements': [
                {'id': 'R1', 'verdict': 'MET', 'citations': [{'repo_id': 'repo', 'path': 'code.py', 'line': 1}],
                 'rationale': 'Owned fixture requirement.'}]}
        backend.invoke.return_value['output'] = json.dumps(report)
        request.update(review_authorization_hash=proposed['proposal_hash'], diagnostic=False, context_max_bytes=32768)
        policy = owned.policy()
        policy['hosts'] = {'codex': {}}
        policy['stages']['acceptance'] = 'deep-reasoning'
        with patch.object(native_runtime, 'policy', return_value=policy), \
             patch.object(native_runtime, 'CodexBackend', return_value=backend):
            receipt = review_dispatch.dispatch_workflow_review(root, request, 'owned-acceptance-dispatch')
        if receipt['status'] != 'allow':
            raise RuntimeError('Owned acceptance dispatch refused: ' + repr(receipt))
        fixture = root, package, report, receipt
        code, response = helper.call('command', self.arguments(fixture))
        if code:
            raise RuntimeError('Owned acceptance admission refused: ' + repr(response))
        self.assertEqual(response['requirements'], report['requirements'])
        return fixture

    def test_record_replay_binds_acceptance_requirements(self):
        for initialize in replay.ReviewReplayConflictTests.layouts:
            helper = self.helper()
            fixture = self.acceptance_fixture(initialize, helper)
            arguments = self.arguments(fixture)
            for endpoint in ('command', 'cli'):
                for field, value in (('rationale', 'Different evidence rationale.'), ('verdict', 'CANNOT VERIFY'),
                                     ('citations', [{'repo_id': 'repo', 'path': 'code.py', 'line': 2}])):
                    with self.subTest(storage=initialize.__name__, endpoint=endpoint, field=field):
                        altered = copy.deepcopy(fixture[2])
                        altered['requirements'][0][field] = value
                        changed = self.change(arguments, '--report-json', json.dumps(altered))
                        self.reply(helper, fixture, endpoint, changed,
                                   'Changed acceptance requirements are not the committed report.')
                with self.subTest(storage=initialize.__name__, endpoint=endpoint, exact=True):
                    self.reply(helper, fixture, endpoint, arguments)

    def test_stale_only_append_does_not_consume_unrelated_reviews(self):
        for initialize in replay.ReviewReplayConflictTests.layouts:
            helper, fixture = self.branch_fixture(initialize)
            state = store.read_state(fixture[0])
            run = state['data']['runs']['run']
            run.pop('enforcement_version', None)
            run.pop('enforcement', None)
            review = run['reviews']['branch'][-1]
            review['fresh'] = False
            for event in ('run.result.recorded', 'domain.pr.refresh', 'domain.pr.open-start',
                          'domain.pr.open-finish', 'acceptance.recorded', 'delivery.recorded'):
                with self.subTest(storage=initialize.__name__, event=event):
                    payload = {'run_id': 'run'}
                    event_value = {'kind': event, 'payload': {'request': payload} if event.startswith('domain.') else payload}
                    try:
                        store._guard_enforcement_transaction(state, event_value, fixture[0])
                        allowed, error = True, None
                    except store.WorkflowError as exc:
                        allowed, error = False, exc.code
                    self.assertTrue(allowed, 'An event must not consume a stale unrelated review: ' + repr(error))
