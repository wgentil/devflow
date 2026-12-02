"""Task 27b F2/F3: `review dispatch` creates its own reviewer binding.

A native reviewer has no host session before dispatch. In the walkthrough the host had to invent session ids with `host
attach` (HOST_CONFLICT four times, then refusals by the host's own safety classifier). `review dispatch` now takes the
reviewer scope (role, package_hash, perspective, item_id for an item) and creates the binding itself, under the run's
current reviewer authorization, through the same attach reducer. Passing an attached binding_id keeps working, and every
refusal stays."""
import copy
import json
from pathlib import Path
import itertools
import unittest
from unittest.mock import patch

import test_authorized_review_execution as executions
from workflow_lib import store, review_authorizations as auth
from workflow_lib.review_dispatch import dispatch_workflow_review, validate_review_model
CREATED_BY = 'devflow-dispatch'

PERSPECTIVES = ('code', 'test', 'architecture', 'security')


class ScopeDispatch(unittest.TestCase):
    def fixture(self, layout=1):
        case = executions.AuthorizedReviewExecutionTests()
        self.addCleanup(case.doCleanups)
        if layout == 2:  # the walkthrough's control root is a v2 store: partial reads must find the derived binding
            from workflow_lib import sqlite_store
            real = store.transact

            def first_write_v2(root, *args, **kwargs):
                if not root.exists():
                    sqlite_store.initialize_store(root)
                return real(root, *args, **kwargs)
            with patch('workflow_lib.store.transact', first_write_v2):
                root, repo, request, backend, policy = case.fixture()
            from workflow_lib.storage_format import detect_layout
            assert detect_layout(root)['layout'] == 'v2'
        else:
            root, repo, request, backend, policy = case.fixture()
        refs = itertools.count(1)
        selected = {'provider': 'openai', 'model': 'small-sounding-preferred', 'effort': 'high'}
        backend.invoke.side_effect = lambda *a, **k: {
            'status': 'completed', 'observed': dict(selected), 'observation_source': 'host-invocation-metadata',
            'invocation_ref': 'fixture:independent-call-%d' % next(refs), 'output': '{"verdict":"pass","findings":[]}'}
        package_hash = request_package(root)
        return root, request, backend, policy, package_hash

    def scoped(self, request, package_hash, perspective, invocation):
        """The dispatch input a host writes now: the reviewer scope, no binding_id and no revision."""
        out = {k: v for k, v in request.items() if k not in ('binding_id', 'revision')}
        out.update(run_id='run', role='branch', package_hash=package_hash, perspective=perspective, invocation_id=invocation)
        return out

    def call(self, root, request, backend, policy, operation):
        with patch('workflow_lib.native_runtime.policy', return_value=policy), \
                patch('workflow_lib.native_runtime.CodexBackend', return_value=backend):
            return dispatch_workflow_review(root, request, operation)

    def test_four_perspectives_dispatch_with_no_prior_attach(self):
        for layout in (1, 2):
            with self.subTest(layout=layout):
                self.four_perspectives(layout)

    def four_perspectives(self, layout):
        root, request, backend, policy, package_hash = self.fixture(layout)
        before = set(store.read_state(root)['data']['host_bindings'])
        results = {}
        for perspective in PERSPECTIVES:
            results[perspective] = self.call(root, self.scoped(request, package_hash, perspective, 'call-' + perspective),
                                             backend, policy, 'dispatch-' + perspective)
            self.assertEqual(results[perspective]['status'], 'allow', results[perspective])
        data = store.read_state(root)['data']
        created = {key: b for key, b in data['host_bindings'].items() if key not in before}
        self.assertEqual(sorted(b['perspective'] for b in created.values()), sorted(PERSPECTIVES))
        for binding in created.values():
            self.assertEqual((binding['created_by'], binding['role'], binding['package_hash'], binding['host'], binding['status']),
                             (CREATED_BY, 'branch-reviewer', package_hash, 'codex', 'active'))
        self.assertEqual(len({b['session_id'] for b in created.values()}), 4, 'each reviewer gets its own session')
        run = data['runs']['run']
        package = run['review_packages'][package_hash]
        for perspective, result in results.items():
            with self.subTest(perspective=perspective):
                named = result['reviewer_binding']
                self.assertTrue(named['created'])
                binding = created[named['binding_id']]
                self.assertEqual(result['scope']['actor_id'], binding['actor_id'])
                self.assertEqual(result['scope']['perspective'], perspective)
                # The record path's model admission accepts the receipt as an independent specialist invocation.
                review = {'actor_id': binding['actor_id'], 'perspective': perspective, 'package_hash': package_hash,
                          'model_invocation_id': result['invocation_id'], 'invocation_ref': result['invocation_ref']}
                self.assertEqual(validate_review_model(run, package, review)['status'], 'allow')
                self.assertEqual(auth.validate_authorized_receipt(run, result, {'role': 'branch', 'perspective': perspective})['status'], 'allow')
        self.assertEqual(backend.invoke.call_count, 4)

    def test_the_cli_dispatches_one_command_per_perspective(self):
        root, request, backend, policy, package_hash = self.fixture()
        case = executions.AuthorizedReviewExecutionTests()
        self.addCleanup(case.doCleanups)
        for perspective in PERSPECTIVES:
            with self.subTest(perspective=perspective):
                code, result = case.cli_dispatch(root, self.scoped(request, package_hash, perspective, 'cli-' + perspective),
                                                 backend, policy, 'cli-dispatch-' + perspective)
                self.assertEqual((code, result['status']), (0, 'allow'), result)
                self.assertTrue(result['reviewer_binding']['created'])

    def test_a_re_dispatch_reuses_the_binding_without_host_conflict(self):
        root, request, backend, policy, package_hash = self.fixture()
        scoped = self.scoped(request, package_hash, 'code', 'call-code')
        first = self.call(root, scoped, backend, policy, 'dispatch-code')
        again = self.call(root, scoped, backend, policy, 'dispatch-code')
        self.assertTrue(again['replayed'])
        self.assertEqual(again['reviewer_binding']['binding_id'], first['reviewer_binding']['binding_id'])
        self.assertFalse(again['reviewer_binding']['created'])
        # A new invocation (after a refused record, say) gets a binding and session of its own: no HOST_CONFLICT.
        second = self.call(root, self.scoped(request, package_hash, 'code', 'call-code-2'), backend, policy, 'dispatch-code-2')
        self.assertEqual(second['status'], 'allow', second)
        self.assertNotEqual(second['reviewer_binding']['binding_id'], first['reviewer_binding']['binding_id'])
        # AP3: the reviewer actor is stable per run, scope and perspective, so it does not change with the invocation.
        self.assertEqual(second['reviewer_binding']['actor_id'], first['reviewer_binding']['actor_id'])
        other = self.call(root, self.scoped(request, package_hash, 'test', 'call-test'), backend, policy, 'dispatch-test')
        self.assertNotEqual(other['reviewer_binding']['actor_id'], first['reviewer_binding']['actor_id'])
        self.assertEqual(backend.invoke.call_count, 3)

    def test_a_re_dispatch_after_stale_state_creates_the_binding_once(self):
        root, request, backend, policy, package_hash = self.fixture()
        scoped = self.scoped(request, package_hash, 'test', 'call-test')
        real = store.transact
        failures = [store.WorkflowError('STALE_STATE', 'moved')]

        def flaky(*args, **kwargs):
            if failures and args[3]['kind'] == 'domain.host.attach':
                raise failures.pop()
            return real(*args, **kwargs)
        with patch('workflow_lib.store.transact', flaky):
            result = self.call(root, scoped, backend, policy, 'dispatch-test')
        self.assertEqual(result['status'], 'allow', result)
        created = [b for b in store.read_state(root)['data']['host_bindings'].values() if b.get('created_by') == CREATED_BY]
        self.assertEqual(len(created), 1)

    def test_the_attached_binding_id_path_still_works(self):
        root, request, backend, policy, package_hash = self.fixture()
        result = self.call(root, request, backend, policy, 'dispatch-attached')
        self.assertEqual(result['status'], 'allow', result)
        self.assertNotIn('reviewer_binding', result)
        self.assertEqual(result['scope']['binding_id'], 'review')
        self.assertFalse([b for b in store.read_state(root)['data']['host_bindings'].values() if b.get('created_by')])

    def test_dispatch_without_authorization_is_refused_and_creates_no_binding(self):
        root, request, backend, policy, package_hash = self.fixture()
        state = store.read_state(root)
        state['data']['runs']['run'].pop('review_model_authorizations')
        store.transact(root, state['version'], 'no-authorization', {'kind': 'fixture', 'payload': state['data']})
        scoped = self.scoped(request, package_hash, 'security', 'call-security')
        scoped.pop('review_authorization_hash')
        result = self.call(root, scoped, backend, policy, 'dispatch-unauthorized')
        self.assertEqual((result['status'], result['reason_code']), ('block', 'NO_VALIDATED_PERMITTED_MODEL'))
        entries = [e for e in result['recovery'] if e['kind'] == 'human-decision']
        self.assertEqual([e['decision'] for e in entries], ['reviewer-authorization'])
        self.assertFalse([b for b in store.read_state(root)['data']['host_bindings'].values() if b.get('created_by')])
        backend.invoke.assert_not_called()

    def test_a_perspective_the_authorization_does_not_cover_is_refused(self):
        root, request, backend, policy, package_hash = self.fixture()
        from test_review_authorizations import selection
        state = store.read_state(root)  # a genuine consent that covers only the security perspective
        run = state['data']['runs']['run']
        run.pop('review_model_authorizations')
        proposal = auth.propose_authorization(run, {**selection(), 'model': 'small-sounding-preferred', 'perspectives': ['security']})
        run = auth.record_authorization(run, {'proposal': proposal, 'confirmed_hash': proposal['proposal_hash'],
            'actor_id': 'fixture-human', 'provenance': {'kind': 'user-message', 'ref': 'synthetic:narrow-consent'}})
        state['data']['runs']['run'] = run
        store.transact(root, state['version'], 'narrow', {'kind': 'fixture', 'payload': state['data']})
        scoped = {**self.scoped(request, package_hash, 'code', 'call-code'), 'review_authorization_hash': proposal['proposal_hash']}
        with self.assertRaises(store.WorkflowError) as raised:
            self.call(root, scoped, backend, policy, 'dispatch-narrow')
        self.assertEqual((raised.exception.code, raised.exception.message),
                         ('REVIEW_AUTHORIZATION_BLOCKED', 'Authorization does not cover this role or perspective.'))
        self.assertFalse([b for b in store.read_state(root)['data']['host_bindings'].values() if b.get('created_by')])

    def test_an_incomplete_scope_is_refused(self):
        root, request, backend, policy, package_hash = self.fixture()
        for missing in ('role', 'package_hash', 'perspective', 'invocation_id'):
            with self.subTest(missing=missing):
                scoped = self.scoped(request, package_hash, 'code', 'call-code')
                scoped.pop(missing)
                with self.assertRaises(store.WorkflowError) as raised:
                    self.call(root, scoped, backend, policy, 'dispatch-incomplete')
                self.assertEqual((raised.exception.code, raised.exception.details.get('field')), ('REVIEW_MODEL_BLOCKED', missing))
                # Review I3: the printed recovery reruns `review dispatch` and names the missing field.
                entry = self.recovery(raised.exception, root)[-1]
                self.assertEqual(entry['argv'][:2], ['review', 'dispatch'])
                self.assertIn(missing, json.dumps(entry['inputs']))
                self.assertNotIn('must equal the --run-id', json.dumps(entry))
        backend.invoke.assert_not_called()

    def recovery(self, exc, root):
        from workflow_lib.recovery import attach
        argv = ['review', 'dispatch', '--root', str(root), '--run-id', 'run', '--input', 'dispatch.json', '--operation-id', 'op']
        return attach(exc.code, exc.details, {'root': str(root), 'run_id': 'run', 'argv': argv})['recovery']

    def test_a_detached_derived_binding_reruns_dispatch_with_a_new_invocation(self):
        root, request, backend, policy, package_hash = self.fixture()
        scoped = self.scoped(request, package_hash, 'code', 'call-code')
        first = self.call(root, scoped, backend, policy, 'dispatch-code')
        state = store.read_state(root)
        state['data']['host_bindings'][first['reviewer_binding']['binding_id']]['status'] = 'detached'
        store.transact(root, state['version'], 'detach', {'kind': 'fixture', 'payload': state['data']})
        with self.assertRaises(store.WorkflowError) as raised:
            self.call(root, {**scoped, 'prompt': scoped['prompt'] + ' again'}, backend, policy, 'dispatch-code-again')
        self.assertEqual((raised.exception.code, raised.exception.details.get('derived')), ('STALE_BINDING', True))
        steps = self.recovery(raised.exception, root)
        self.assertEqual([step['argv'][:2] for step in steps], [['review', 'dispatch']], 'never host attach for a derived reviewer')
        self.assertIn('invocation_id', json.dumps(steps[0]['inputs']))

    def test_host_attach_cannot_mark_a_binding_devflow_created(self):
        # Review M6: created_by and created_for_invocation are DevFlow's; a host attach file cannot set them.
        import contextlib, io, tempfile
        import run as devflow_run
        from workflow_lib.releases import release_descriptor
        root, request, backend, policy, package_hash = self.fixture()
        state = store.read_state(root)  # the CLI resolves project_dir (/var -> /private/var on macOS): match the run to it
        run = state['data']['runs']['run']
        for repo in run['repositories'].values():
            repo['location'] = str(Path(repo['location']).resolve())
        store.transact(root, state['version'], 'resolved-location', {'kind': 'fixture', 'payload': state['data']})
        work = Path(self.enterContext(tempfile.TemporaryDirectory()))
        attach = {'binding_id': 'forged', 'host': 'codex', 'session_id': 'forged-session', 'actor_id': 'forged-reviewer',
                  'role': 'branch-reviewer', 'run_id': 'run', 'project_dir': next(iter(run['repositories'].values()))['location'],
                  'package_hash': package_hash, 'perspective': 'code', 'created_by': 'devflow-dispatch', 'created_for_invocation': 'x'}
        (work / 'attach.json').write_text(json.dumps(attach))
        (work / 'release.json').write_text(json.dumps(release_descriptor()))
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = devflow_run.main(['host', 'attach', '--root', str(root), '--file', str(work / 'attach.json'),
                                     '--loaded-release', str(work / 'release.json'), '--operation-id', 'forged-attach'])
        self.assertEqual(code, 0, out.getvalue())
        binding = store.read_state(root)['data']['host_bindings']['forged']
        self.assertNotIn('created_by', binding)
        self.assertNotIn('created_for_invocation', binding)


def request_package(root):
    run = store.read_state(root)['data']['runs']['run']
    (package_hash,) = run['review_packages']
    return package_hash


if __name__ == '__main__':
    unittest.main()
