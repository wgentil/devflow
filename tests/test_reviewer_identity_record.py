"""Task 27c round 1, I3: F4 through the real `review record`.

Walkthrough3 failed at `review record` (REVIEWER_ROLE_IDENTITY_CONFLICT), not at dispatch. Here a reviewer is dispatched
by scope and recorded through the CLI, then the same role and perspective is dispatched and recorded on a second package
(the r2 shape): it records under the same actor."""
import contextlib
import copy
import io
import json
import unittest

import test_review_dispatch_scope as scope_tests
from workflow_lib import store
from workflow_lib.stored_records import require_package
import run as devflow_run

OUTPUT = {'verdict': 'block', 'findings': [], 'perspective': 'code'}


class ReviewerIdentityRecord(unittest.TestCase):
    fixture = scope_tests.ScopeDispatch.fixture
    scoped = scope_tests.ScopeDispatch.scoped
    call = scope_tests.ScopeDispatch.call

    def setUp(self):
        self.root, self.request, self.backend, self.policy, self.package_hash = self.fixture()
        refs = iter(range(1, 50))
        self.backend.invoke.side_effect = lambda *a, **k: {
            'status': 'completed', 'observed': {'provider': 'openai', 'model': 'small-sounding-preferred', 'effort': 'high'},
            'observation_source': 'host-invocation-metadata', 'invocation_ref': 'fixture:call-%d' % next(refs),
            'output': json.dumps(OUTPUT)}

    def cli(self, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = devflow_run.main([str(a) for a in args])
        return code, json.loads(out.getvalue())

    def dispatch_and_record(self, package_hash, invocation):
        result = self.call(self.root, self.scoped(self.request, package_hash, 'code', invocation), self.backend, self.policy,
                           'dispatch-' + invocation)
        self.assertEqual(result['status'], 'allow', result)
        report = {**OUTPUT, 'package_hash': package_hash}
        code, out = self.cli('review', 'record', '--root', self.root, '--run-id', 'run', '--package-hash', package_hash,
                             '--actor-id', result['reviewer_binding']['actor_id'], '--invocation-ref', result['invocation_ref'],
                             '--report-json', json.dumps(report), '--model-invocation-id', result['invocation_id'],
                             '--tool-available', '--operation-id', 'record-' + invocation)
        return result['reviewer_binding']['actor_id'], code, out

    def second_package(self):
        """A second branch package after a pre-review gate was configured and proved (walkthrough3: harden configure)."""
        from workflow_lib.reviews import prepare_review
        state = store.read_state(self.root)
        run = state['data']['runs']['run']
        old = require_package(run['review_packages'][self.package_hash])
        gate = {'repo_id': 'repo', 'command': ['check'], 'pre_review': True, 'kind': 'lint'}
        run['hardening_config'] = {'lint': gate}
        run['hardening_config_hash'] = 'h1'
        run['hardening_proofs'] = {'lint': {'passed': True, 'config_hash': 'h1', 'source_identity': run['source_identity'],
                                            'repo_id': 'repo'}}
        repositories = {key: {'location': repo['location'], 'base': repo['base'], 'head': repo['head']}
                        for key, repo in old['repositories'].items()}
        package = prepare_review(run, 'branch', repositories)
        run['review_packages'][package['package_hash']] = package
        store.transact(self.root, state['version'], 'second-package', {'kind': 'fixture', 'payload': state['data']})
        self.assertNotEqual(package['package_hash'], self.package_hash)
        return package['package_hash']

    def test_a_re_review_after_a_package_change_records_under_the_same_actor(self):
        first, code, out = self.dispatch_and_record(self.package_hash, 'p1')
        self.assertEqual(code, 0, out)
        other = self.second_package()
        second, code, out = self.dispatch_and_record(other, 'p2')
        self.assertEqual(second, first)
        self.assertEqual(code, 0, out)

    def test_a_re_review_records_under_the_same_actor(self):
        first, code, out = self.dispatch_and_record(self.package_hash, 'r1')
        self.assertEqual(code, 0, out)
        run = store.read_state(self.root)['data']['runs']['run']
        self.assertEqual(run['actors'].get('branch_code_reviewer'), first)
        # A second dispatch and record of the same role and perspective (walkthrough3's r2).
        second, code, out = self.dispatch_and_record(self.package_hash, 'r2')
        self.assertEqual(second, first)
        self.assertEqual(code, 0, out)
        self.assertNotEqual(out.get('error'), 'REVIEWER_ROLE_IDENTITY_CONFLICT')


    def test_a_second_items_reviews_record(self):
        """W1 and W2 item packages; the code reviewer of each is dispatched and recorded through `review record`."""
        from workflow_lib.reviews import prepare_review
        state = store.read_state(self.root)
        run = state['data']['runs']['run']
        second = copy.deepcopy(run['plan']['work_items'][0])
        second['id'] = 'W2'
        run['plan']['work_items'].append(second)
        for item in ('W1', 'W2'):
            run['items'][item] = {'attempts': [{'token': 't-' + item}], 'status': 'complete'}
        old = require_package(run['review_packages'][self.package_hash])
        repositories = {key: {'location': repo['location'], 'base': repo['base'], 'head': repo['head']}
                        for key, repo in old['repositories'].items()}
        packages = {}
        for item in ('W1', 'W2'):
            package = prepare_review(run, 'item', repositories, item_id=item)
            run['review_packages'][package['package_hash']] = package
            packages[item] = package['package_hash']
        store.transact(self.root, state['version'], 'items', {'kind': 'fixture', 'payload': state['data']})
        actors = []
        for item in ('W1', 'W2'):
            scoped = {**self.scoped(self.request, packages[item], 'code', 'item-' + item), 'role': 'item', 'item_id': item}
            result = self.call(self.root, scoped, self.backend, self.policy, 'dispatch-item-' + item)
            self.assertEqual(result['status'], 'allow', result)
            report = {**OUTPUT, 'package_hash': packages[item], 'item_id': item}
            code, out = self.cli('review', 'record', '--root', self.root, '--run-id', 'run', '--package-hash', packages[item],
                                 '--actor-id', result['reviewer_binding']['actor_id'], '--invocation-ref', result['invocation_ref'],
                                 '--report-json', json.dumps(report), '--model-invocation-id', result['invocation_id'],
                                 '--tool-available', '--operation-id', 'record-item-' + item)
            self.assertEqual(code, 0, out)
            actors.append(result['reviewer_binding']['actor_id'])
        self.assertEqual(actors[0], actors[1])
        self.assertEqual(len(store.read_state(self.root)['data']['runs']['run']['reviews']['item']), 2)

if __name__ == '__main__':
    unittest.main()
