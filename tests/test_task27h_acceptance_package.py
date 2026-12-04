"""Task 27h item 4 (W7-F2, M4 accept-text-helpers-v1, CX3-F4).

- Recording a passing acceptance review's own finding no longer stales the package it was recorded against: `run
  accept` compares the stored package with the rebuilt one treating newly indexed findings as outputs (as
  review_enforcement.review_bindings_current does); every other difference is ACCEPTANCE_PACKAGE_STALE, named, with a
  recovery.
- The blanket ValueError -> REQUEST_REJECTED cases of diagnosis B are named refusals with recoveries: a review
  repository missing location/base/head, `review record` without --tool-available, a package whose head was not
  verified.
- `review package` refuses an abbreviated base or head.
"""
import copy
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/workflow/scripts'))
sys.path.insert(0, str(ROOT / 'tests'))
import run as devflow_run  # noqa: E402
from test_refusal_recovery import assert_entry_parses  # noqa: E402
from workflow_lib.recovery import attach  # noqa: E402
from workflow_lib.store import WorkflowError  # noqa: E402


def parses(case, entries):
    case.assertTrue(entries)
    for entry in entries:
        assert_entry_parses(case, entry)
        devflow_run.build_parser().parse_args(entry['argv'])


class Fixture(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.repo = Path(temp.name) / 'repo'
        (self.repo / 'src').mkdir(parents=True)
        (self.repo / 'src/app.py').write_text('VALUE = 1\n')
        for args in (['init', '-q'], ['config', 'user.email', 't@example.test'], ['config', 'user.name', 'T'],
                     ['add', '.'], ['commit', '-qm', 'base']):
            subprocess.run(['git', *args], cwd=self.repo, check=True)
        self.base = self.rev('HEAD')
        (self.repo / 'src/app.py').write_text('VALUE = 2\n')
        subprocess.run(['git', 'commit', '-qam', 'change'], cwd=self.repo, check=True)
        self.head = self.rev('HEAD')
        self.run = {'id': 'r1', 'status': 'active', 'plan': {'spec_hash': 's', 'work_items': [
            {'id': 'W1', 'kind': 'code', 'requirement_ids': ['R1'],
             'acceptance_criteria': [{'kind': 'code-test', 'text': 'test'}], 'dependencies': []}]},
            'items': {'W1': {'status': 'complete', 'attempts': [{'token': 't1'}]}}, 'active_attempt': None,
            'verification_proofs': {}, 'verifier_proofs': {}, 'reviews': {}, 'review_packages': {},
            'unresolved_findings': [], 'acceptances': []}

    def rev(self, name):
        return subprocess.run(['git', 'rev-parse', name], cwd=self.repo, capture_output=True, text=True,
                              check=True).stdout.strip()

    def repositories(self, **override):
        return {'repo-1': {'location': str(self.repo), 'base': self.base, 'head': self.head, **override}}


class OwnFindingIsAnOutput(Fixture):
    def stored(self):
        from workflow_lib.reviews import prepare_review
        from workflow_lib.reviews import _canonical  # noqa: F401  (the package body hashing the store uses)
        package = prepare_review(self.run, 'acceptance', self.repositories())
        package['finding_index'] = {'schema_version': 1, 'canonical': {'c-old': {'id': 'c-old', 'member_ids': ['F0']}},
                                    'aliases': {'F0': {'canonical_id': 'c-old'}}, 'members': {'F0': {'severity': 'minor'}},
                                    'original_records': {'h0': {'id': 'F0'}}, 'history': [{'event': 'F0'}],
                                    'verified_history': []}
        package['enforcement_bindings'] = {'logical': {'role': 'acceptance', 'findings': {'F0': {'finding_hash': 'h0'}}},
                                           'observed_inputs': {}}
        package['package_hash'] = 'stored-hash'
        self.run['review_packages'] = {'stored-hash': package}
        self.run['reviews'] = {'acceptance': [{'role': 'acceptance', 'package_hash': 'stored-hash', 'verdict': 'pass',
                                               'fresh': True}]}
        return package

    def accept(self, rebuilt):
        from workflow_lib.gates import accept_requirements
        report = {'package_hash': 'stored-hash', 'requirements': [{'id': 'R1', 'verdict': 'MET', 'citations': [
            {'repo_id': 'repo-1', 'path': 'src/app.py', 'line': 1}]}]}
        snapshots = {'repo-1': {'location': str(self.repo), 'changed_paths': ['src/app.py'], 'head': self.head}}
        with mock.patch('workflow_lib.reviews.prepare_review', return_value=rebuilt):
            return accept_requirements(self.run, report, snapshots)

    def with_new_finding(self, package):
        rebuilt = copy.deepcopy(package)
        index = rebuilt['finding_index']
        index['canonical']['c-new'] = {'id': 'c-new', 'member_ids': ['ACC-F1']}
        index['aliases']['ACC-F1'] = {'canonical_id': 'c-new'}
        index['members']['ACC-F1'] = {'severity': 'info'}
        index['original_records']['h1'] = {'id': 'ACC-F1'}
        index['history'].append({'event': 'ACC-F1'})
        rebuilt['enforcement_bindings']['logical']['findings']['ACC-F1'] = {'finding_hash': 'h1'}
        rebuilt['package_hash'] = 'rebuilt-hash'
        return rebuilt

    def test_the_reviews_own_new_finding_does_not_stale_its_package(self):
        package = self.stored()
        accepted = self.accept(self.with_new_finding(package))
        self.assertEqual(accepted['requirements'][0]['verdict'], 'MET')

    def test_a_changed_existing_finding_still_stales_it(self):
        package = self.stored()
        rebuilt = self.with_new_finding(package)
        rebuilt['finding_index']['members']['F0'] = {'severity': 'important'}
        with self.assertRaises(WorkflowError) as caught:
            self.accept(rebuilt)
        self.assertEqual(caught.exception.code, 'ACCEPTANCE_PACKAGE_STALE')
        self.assertIn('finding_index', caught.exception.details['changed'])
        self.assertIsInstance(caught.exception, ValueError)

    def test_another_change_is_named_with_a_recovery(self):
        package = self.stored()
        rebuilt = copy.deepcopy(package)
        rebuilt['spec_hash'] = 'changed'
        with self.assertRaises(WorkflowError) as caught:
            self.accept(rebuilt)
        error = caught.exception
        self.assertEqual(error.code, 'ACCEPTANCE_PACKAGE_STALE')
        self.assertEqual(error.details['changed'], ['spec_hash'])
        argv = ['run', 'accept', '--root', '/control', '--run-id', 'r1', '--report-json', 'accept.json',
                '--operation-id', 'accept-1']
        recovery = attach(error.code, error.details, {'root': '/control', 'run_id': 'r1', 'argv': argv})['recovery']
        self.assertEqual(recovery[0]['argv'][:2], ['review', 'package'])
        self.assertIn('acceptance', recovery[0]['argv'])
        parses(self, recovery)


class NamedRefusals(Fixture):
    def test_a_repository_missing_its_head_is_named(self):
        from workflow_lib.reviews import prepare_review
        repositories = self.repositories()
        del repositories['repo-1']['head']
        with self.assertRaises(WorkflowError) as caught:
            prepare_review(self.run, 'acceptance', repositories)
        error = caught.exception
        self.assertEqual(error.code, 'REVIEW_REPOSITORY_INCOMPLETE')
        self.assertEqual(error.details['missing'], ['head'])
        self.assertIsInstance(error, ValueError)
        argv = ['review', 'package', '--root', '/control', '--run-id', 'r1', '--role', 'acceptance',
                '--repositories-json', json.dumps(repositories), '--operation-id', 'pkg-1']
        recovery = attach(error.code, error.details, {'root': '/control', 'run_id': 'r1', 'argv': argv})['recovery']
        self.assertIn('--repositories-json', recovery[0]['inputs'])
        parses(self, recovery)

    def test_record_without_tool_available_names_the_flag(self):
        from workflow_lib.reviews import record_review
        with self.assertRaises(WorkflowError) as caught:
            record_review(self.run, 'p', {'role': 'acceptance', 'actor_id': 'rev', 'invocation_ref': 'ref'},
                          {'package_hash': 'p', 'verdict': 'pass'})
        error = caught.exception
        self.assertEqual(error.code, 'REVIEW_TOOL_UNCONFIRMED')
        argv = ['review', 'record', '--root', '/control', '--run-id', 'r1', '--package-hash', 'p', '--actor-id', 'rev',
                '--invocation-ref', 'ref', '--report-from-receipt', '--model-invocation-id', 'inv',
                '--operation-id', 'rec-1']
        recovery = attach(error.code, error.details, {'root': '/control', 'run_id': 'r1', 'argv': argv})['recovery']
        self.assertIn('--tool-available', recovery[0]['inputs'])  # round 1: named as an input, never added to the argv
        parses(self, recovery)

    def test_a_package_whose_head_was_not_verified_is_named(self):
        from workflow_lib.reviews import prepare_review, record_review
        package = prepare_review(self.run, 'acceptance', self.repositories())
        package['repositories']['repo-1']['head_verified'] = False
        self.run['review_packages'] = {package['package_hash']: package}
        self.run['actors'] = {'implementer': 'writer'}
        with self.assertRaises(WorkflowError) as caught:
            record_review(self.run, package['package_hash'], {'role': 'acceptance', 'actor_id': 'rev',
                                                              'invocation_ref': 'ref', 'tool_available': True},
                          {'package_hash': package['package_hash'], 'verdict': 'pass'})
        error = caught.exception
        self.assertEqual(error.code, 'REVIEW_HEAD_NOT_VERIFIED')
        self.assertEqual(error.details['repo_id'], 'repo-1')
        argv = ['review', 'record', '--root', '/control', '--run-id', 'r1', '--package-hash', package['package_hash'],
                '--actor-id', 'rev', '--invocation-ref', 'ref', '--report-from-receipt', '--tool-available',
                '--operation-id', 'rec-1']
        recovery = attach(error.code, error.details, {'root': '/control', 'run_id': 'r1', 'argv': argv})['recovery']
        self.assertEqual(recovery[0]['argv'][:2], ['review', 'package'])
        parses(self, recovery)


class FullRevisions(Fixture):
    def test_review_package_refuses_an_abbreviated_head(self):
        from workflow_lib.reviews import require_full_revisions
        with self.assertRaises(WorkflowError) as caught:
            require_full_revisions(self.repositories(head=self.head[:7]))
        error = caught.exception
        self.assertEqual(error.code, 'REVIEW_REVISION_ABBREVIATED')
        self.assertEqual(error.details['field'], 'head')
        self.assertEqual(error.details['full'], self.head)
        argv = ['review', 'package', '--root', '/control', '--run-id', 'r1', '--role', 'item', '--item', 'W1',
                '--repositories-json', json.dumps(self.repositories(head=self.head[:7])), '--operation-id', 'pkg-1']
        recovery = attach(error.code, error.details, {'root': '/control', 'run_id': 'r1', 'argv': argv})['recovery']
        self.assertIn(self.head, json.dumps(recovery))
        parses(self, recovery)

    def test_full_revisions_pass(self):
        from workflow_lib.reviews import require_full_revisions
        require_full_revisions(self.repositories())

    def test_the_command_checks_before_preparing(self):
        source = (ROOT / 'skills/workflow/scripts/commands/review.py').read_text(encoding='utf-8')
        package = source[source.index('if parsed.review_command == "package":'):]
        self.assertLess(package.index('require_full_revisions'), package.index('prepare_review('))


if __name__ == '__main__':
    unittest.main()
