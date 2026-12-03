"""Task 27c F4: a DevFlow-created reviewer actor is stable per run, role and perspective.

Walkthrough3 recorded the W1 code review, then a new item package minted a new reviewer actor and every r2 record was
refused REVIEWER_ROLE_IDENTITY_CONFLICT after the worker ran. Now the dispatch reuses the role's established actor (else a
digest of run, role and perspective only), refuses a conflicting binding before it launches anything, and the recovery
re-dispatches instead of naming a host attach."""
import copy
import json
import unittest
from unittest.mock import patch

import test_review_dispatch_scope as scope_tests
from workflow_lib import store
from workflow_lib.review_dispatch import dispatch_workflow_review, reviewer_identity
from workflow_lib.store import reviewer_actor_key, require_reviewer_role_identity


class ReviewerRoleIdentity(unittest.TestCase):
    fixture = scope_tests.ScopeDispatch.fixture
    scoped = scope_tests.ScopeDispatch.scoped
    call = scope_tests.ScopeDispatch.call

    def second_package(self, root, package_hash):
        """A second package of the same role, as after a harden configure or a correction changed the package inputs."""
        state = store.read_state(root)
        run = state['data']['runs']['run']
        package = copy.deepcopy(store.read_state(root)['data']['runs']['run']['review_packages'][package_hash])
        from workflow_lib.stored_records import require_package
        package = copy.deepcopy(require_package(package))
        other = 'f' * 64
        package['package_hash'] = other
        run['review_packages'][other] = package
        store.transact(root, state['version'], 'second-package', {'kind': 'fixture', 'payload': state['data']})
        return other

    def establish(self, root, key, actor):
        """What `review record` stores once a reviewer of the role is recorded."""
        state = store.read_state(root)
        state['data']['runs']['run'].setdefault('actors', {})[key] = actor
        store.transact(root, state['version'], 'establish-' + key, {'kind': 'fixture', 'payload': state['data']})

    def test_identity_ignores_package_and_item(self):
        base = {'role': 'item', 'perspective': 'code'}
        one = reviewer_identity('run', {**base, 'package_hash': 'a' * 64, 'item_id': 'W1'}, 'call-1')
        two = reviewer_identity('run', {**base, 'package_hash': 'b' * 64, 'item_id': 'W2'}, 'call-2')
        self.assertEqual(one['actor_id'], two['actor_id'])
        self.assertNotEqual(one['binding_id'], two['binding_id'])
        test = reviewer_identity('run', {'role': 'item', 'perspective': 'test', 'package_hash': 'a' * 64, 'item_id': 'W1'}, 'call-3')
        self.assertNotEqual(one['actor_id'], test['actor_id'])
        other_run = reviewer_identity('run-2', {**base, 'package_hash': 'a' * 64, 'item_id': 'W1'}, 'call-1')
        self.assertNotEqual(one['actor_id'], other_run['actor_id'])

    def test_a_re_review_after_a_package_change_records_under_the_same_actor(self):
        root, request, backend, policy, package_hash = self.fixture()
        first = self.call(root, self.scoped(request, package_hash, 'code', 'call-code-1'), backend, policy, 'dispatch-1')
        self.assertEqual(first['status'], 'allow', first)
        actor = first['reviewer_binding']['actor_id']
        run = store.read_state(root)['data']['runs']['run']
        key = reviewer_actor_key(run, 'branch', 'code')
        self.establish(root, key, actor)
        other = self.second_package(root, package_hash)
        second = self.call(root, self.scoped(request, other, 'code', 'call-code-2'), backend, policy, 'dispatch-2')
        created = store.read_state(root)['data']['host_bindings'][second['reviewer_binding']['binding_id']]
        self.assertEqual(created['actor_id'], actor)
        self.assertEqual(created['package_hash'], other)
        # The record-time rule (one actor per role and perspective per run) accepts it.
        run = store.read_state(root)['data']['runs']['run']
        require_reviewer_role_identity(run, {'role': 'branch', 'perspective': 'code', 'actor_id': created['actor_id']})

    def test_an_established_hand_attached_actor_is_reused(self):
        root, request, backend, policy, package_hash = self.fixture()
        run = store.read_state(root)['data']['runs']['run']
        self.establish(root, reviewer_actor_key(run, 'branch', 'code'), 'independent-code')
        result = self.call(root, self.scoped(request, package_hash, 'code', 'call-code'), backend, policy, 'dispatch-code')
        self.assertEqual(result['status'], 'allow', result)
        self.assertEqual(result['reviewer_binding']['actor_id'], 'independent-code')
        self.assertEqual(result['scope']['actor_id'], 'independent-code')

    def test_a_second_item_reviewer_records(self):
        # Item reviewers of every item share the run's item/<perspective> actor.
        a = reviewer_identity('run', {'role': 'item', 'perspective': 'code', 'package_hash': 'a' * 64, 'item_id': 'W1'}, 'i1')
        b = reviewer_identity('run', {'role': 'item', 'perspective': 'code', 'package_hash': 'b' * 64, 'item_id': 'W2'}, 'i2')
        run = {'id': 'run', 'enforcement': {'protocol': 'devflow.python-enforcement/v1', 'policy_version': 1},
               'actors': {'implementer': 'agent', 'item_code_reviewer': a['actor_id']}}
        require_reviewer_role_identity(run, {'role': 'item', 'perspective': 'code', 'actor_id': b['actor_id']})

    def test_record_rule_still_refuses_another_actor(self):
        run = {'id': 'run', 'enforcement': {'protocol': 'devflow.python-enforcement/v1', 'policy_version': 1},
               'actors': {'implementer': 'agent', 'item_code_reviewer': 'first'}}
        with self.assertRaises(store.WorkflowError) as raised:
            require_reviewer_role_identity(run, {'role': 'item', 'perspective': 'code', 'actor_id': 'second'})
        self.assertEqual(raised.exception.code, 'REVIEWER_ROLE_IDENTITY_CONFLICT')

    def test_a_conflicting_binding_is_refused_at_dispatch_before_any_effect(self):
        root, request, backend, policy, package_hash = self.fixture()
        run = store.read_state(root)['data']['runs']['run']
        # The attached binding `review` is the security reviewer `independent`; the role already has another actor.
        self.establish(root, reviewer_actor_key(run, 'branch', 'security'), 'someone-else')
        before = store.read_state(root)
        with self.assertRaises(store.WorkflowError) as raised:
            self.call(root, request, backend, policy, 'dispatch-conflict')
        exc = raised.exception
        self.assertEqual(exc.code, 'REVIEWER_ROLE_IDENTITY_CONFLICT')
        self.assertEqual(exc.details.get('established_actor'), 'someone-else')
        self.assertEqual(exc.details.get('perspective'), 'security')
        backend.invoke.assert_not_called()
        after = store.read_state(root)
        self.assertEqual(after['data']['runs']['run'].get('effect_claims'), before['data']['runs']['run'].get('effect_claims'))
        self.assertEqual(after['data']['runs']['run'].get('model_receipts', {}), before['data']['runs']['run'].get('model_receipts', {}))
        # Recovery: dispatch again by reviewer scope; never host attach, never the refused actor.
        from workflow_lib.recovery import attach
        argv = ['review', 'dispatch', '--root', str(root), '--run-id', 'run', '--input', 'dispatch.json', '--operation-id', 'op']
        steps = attach(exc.code, exc.details, {'root': str(root), 'run_id': 'run', 'argv': argv})['recovery']
        self.assertEqual([s['argv'][:2] for s in steps], [['review', 'dispatch']])
        text = json.dumps(steps)
        self.assertNotIn('host attach', text)
        self.assertNotIn('independent', text.replace('independent reviewer', ''))
        self.assertIn('invocation_id', text)

    def test_record_conflict_recovery_redispatches(self):
        from workflow_lib.recovery import attach
        argv = ['review', 'record', '--root', '/c', '--run-id', 'run', '--input', 'r.json', '--operation-id', 'op']
        steps = attach('REVIEWER_ROLE_IDENTITY_CONFLICT', {'role': 'item', 'perspective': 'code', 'established_actor': 'x'},
                       {'root': '/c', 'run_id': 'run', 'argv': argv})['recovery']
        self.assertEqual(steps[0]['argv'][:2], ['review', 'dispatch'])
        self.assertNotIn('--actor-id', steps[0]['argv'])


if __name__ == '__main__':
    unittest.main()
