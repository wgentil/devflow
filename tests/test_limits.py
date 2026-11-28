"""AUT-1: one limits registry, committed project settings, approved run-scoped overrides."""
import contextlib
import copy
import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/workflow/scripts'))
import run as entry  # noqa: E402
from workflow_lib import sqlite_store, store  # noqa: E402
from workflow_lib.store import WorkflowError  # noqa: E402

SETTINGS = 'docs/devflow-settings.json'
# State digest of the pre-release event streams, computed at base 145765e before any new reducer existed.
BASE_REPLAY_DIGEST = '6d58b63a90241fd657eb8341a5d11b34499db0e0b8e43c5d3e44b5d94ddd0411'
EXPECTED = {
    'context.brief_max_bytes': (65536, 1048576),
    'hook.wire_max_bytes': (8192, 8192),
    'hook.wire_reserve_bytes': (768, 4096),
    'claude_adapter.io_max_bytes': (65536, 1048576),
    'claude_adapter.helper_timeout_seconds': (8, 9),
    'hook.worker_deadline_seconds': (5, 7),
    'repository.read_max_bytes': (1048576, 33554432),
    'ingest.file_max_bytes': (1048576, 33554432),
    'review.record_max_bytes': (262144, 16777216),
    'context.artifact_max_bytes': (33554432, 268435456),
    'review.specialist_prompt_max_bytes': (20000, 262144),
    'review.reviewer_prompt_max_bytes': (262144, 524288),
    'review.invoke_timeout_seconds': (300, 3600),
    'build.verify_timeout_seconds': (900, 3600),
    'gate.timeout_seconds': (900, 1200),
    'sqlite.busy_timeout_ms': (1000, 60000),
    'native.invoke_prompt_max_bytes': (65536, 524288),
    'review.standalone_snapshot_max_bytes': (33554432, 268435456),
    'hook.worker_input_max_bytes': (262144, 1048576),
}


def _git(repo, *args):
    subprocess.run(['git', '-c', 'user.name=t', '-c', 'user.email=t@example.invalid', '-c', 'commit.gpgsign=false',
                    *args], cwd=repo, check=True, capture_output=True)


def _repo(directory, settings=None, commit=True):
    repo = Path(directory) / 'repo'
    repo.mkdir()
    _git(repo, 'init', '-q')
    (repo / 'README.md').write_text('x\n', encoding='utf-8')
    _git(repo, 'add', '.')
    _git(repo, 'commit', '-q', '-m', 'init')
    if settings is not None:
        (repo / 'docs').mkdir()
        (repo / SETTINGS).write_text(settings if isinstance(settings, str) else json.dumps(settings), encoding='utf-8')
        if commit:
            _git(repo, 'add', '.')
            _git(repo, 'commit', '-q', '-m', 'settings')
    return repo


def _run():
    return {'id': 'run', 'status': 'active', 'state_version': 0, 'active_attempt': None, 'items': {},
            'plan': {'spec_hash': 'h', 'work_items': []}, 'unresolved_findings': [], 'reviews': {},
            'implementer_actors': ['implementer'], 'actors': {}, 'unavailable_gates': []}


def _approval(subject, actor='owner', provenance='default'):
    if provenance == 'default':
        provenance = {'kind': 'user-message', 'ref': 'fixture:user-approval'}
    return {'kind': 'limit-override', 'subject': subject, 'actor_id': actor, 'provenance': provenance}


class LimitsTests(unittest.TestCase):
    def tmp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        return directory.name

    def control(self, repo=None):
        root = Path(self.tmp()) / 'control'
        sqlite_store.initialize_store(root)
        payload = {'runs': {'run': _run()}}
        if repo is not None:
            payload.update({'spec_pair': {'repo_id': 'app'}, 'repositories': {'app': {'location': str(repo)}}})
        store.transact(root, 0, 'fixture-seed', {'kind': 'fixture', 'payload': payload})
        return root

    def main(self, argv):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            code = entry.main([str(value) for value in argv])
        return code, json.loads(out.getvalue().strip().splitlines()[-1])

    def test_registry_lists_every_spec_limit(self):
        from workflow_lib.limits import LIMITS, Limit
        self.assertEqual({name: (limit.default, limit.hard_max) for name, limit in LIMITS.items()}, EXPECTED)
        for name, limit in LIMITS.items():
            self.assertIsInstance(limit, Limit)
            self.assertEqual((limit.name, limit.setting), (name, name))
        with self.assertRaises(Exception):
            LIMITS['gate.timeout_seconds'].default = 1

    def test_hook_timeouts_stay_nested(self):
        from workflow_lib.limits import LIMITS
        hooks = json.loads((ROOT / 'adapters/claude-code/hooks.json').read_text(encoding='utf-8'))
        timeouts = [hook['timeout'] for groups in hooks['hooks'].values() for group in groups for hook in group['hooks']]
        self.assertTrue(timeouts)
        worker = LIMITS['hook.worker_deadline_seconds'].hard_max
        helper = LIMITS['claude_adapter.helper_timeout_seconds'].hard_max
        self.assertTrue(all(worker < helper < timeout for timeout in timeouts), (worker, helper, timeouts))

    def test_missing_settings_use_defaults(self):
        from workflow_lib.limits import effective_limit, load_project_settings
        effective = effective_limit('context.brief_max_bytes')
        self.assertEqual((effective['source'], effective['value']), ('default', 65536))
        repo = _repo(self.tmp())
        self.assertEqual(load_project_settings(repo), {})

    def test_committed_setting_applies(self):
        from workflow_lib.limits import effective_limit, load_project_settings
        repo = _repo(self.tmp(), {'schema_version': 1, 'limits': {'context.brief_max_bytes': 131072}})
        settings = load_project_settings(repo)
        effective = effective_limit('context.brief_max_bytes', settings=settings)
        self.assertEqual((effective['source'], effective['value']), ('project', 131072))
        self.assertNotIn('uncommitted', settings)

    def test_uncommitted_settings_are_ignored_and_reported(self):
        from workflow_lib.limits import effective_limit, load_project_settings
        repo = _repo(self.tmp(), {'schema_version': 1, 'limits': {'context.brief_max_bytes': 131072}})
        (repo / SETTINGS).write_text(json.dumps({'schema_version': 1, 'limits': {'context.brief_max_bytes': 262144}}),
                                     encoding='utf-8')
        settings = load_project_settings(repo)
        self.assertIs(settings['uncommitted'], True)
        self.assertEqual(effective_limit('context.brief_max_bytes', settings=settings)['value'], 131072)
        fresh = _repo(self.tmp(), {'schema_version': 1, 'limits': {'context.brief_max_bytes': 131072}}, commit=False)
        settings = load_project_settings(fresh)
        self.assertIs(settings['uncommitted'], True)
        self.assertEqual(effective_limit('context.brief_max_bytes', settings=settings)['source'], 'default')

    def test_malformed_settings_refuse_naming_field(self):
        from workflow_lib.limits import load_project_settings
        repo = _repo(self.tmp(), {'schema_version': 1, 'limits': {'context.brief_max_bytes': '131072'}})
        with self.assertRaises(WorkflowError) as caught:
            load_project_settings(repo)
        self.assertEqual(caught.exception.code, 'SETTINGS_INVALID')
        self.assertEqual(caught.exception.details['field'], 'limits.context.brief_max_bytes')
        self.assertIn('path', caught.exception.details)
        for body in ('{not json', json.dumps({'schema_version': 2}), json.dumps({'schema_version': 1, 'limits': {'nope': 1}}),
                     json.dumps({'schema_version': 1, 'review': {'require_different_model': 'yes'}})):
            with self.subTest(body=body):
                with self.assertRaises(WorkflowError) as caught:
                    load_project_settings(_repo(self.tmp(), body))
                self.assertEqual(caught.exception.code, 'SETTINGS_INVALID')

    def test_value_above_hard_bound_refused_everywhere(self):
        from workflow_lib.limits import load_project_settings, validate_limit_value
        with self.assertRaises(WorkflowError) as caught:
            validate_limit_value('hook.wire_max_bytes', 8193)
        self.assertEqual(caught.exception.code, 'LIMIT_ABOVE_HARD_BOUND')
        self.assertEqual(caught.exception.details, {'limit': 'hook.wire_max_bytes', 'value': 8193, 'hard_max': 8192})
        repo = _repo(self.tmp(), {'schema_version': 1, 'limits': {'hook.wire_max_bytes': 8193}})
        with self.assertRaises(WorkflowError) as caught:
            load_project_settings(repo)
        self.assertEqual(caught.exception.code, 'LIMIT_ABOVE_HARD_BOUND')
        root = self.control(repo)
        code, value = self.main(['run', 'set-limit', '--root', root, '--run-id', 'run', '--limit', 'hook.wire_max_bytes',
                                 '--value', 8193, '--operation-id', 'hard'])
        self.assertEqual((code, value['error']), (2, 'LIMIT_ABOVE_HARD_BOUND'), value)

    def test_run_override_above_project_needs_human_approval(self):
        repo = _repo(self.tmp(), {'schema_version': 1, 'limits': {'context.brief_max_bytes': 131072}})
        root = self.control(repo)
        base = ['--root', root, '--run-id', 'run']
        set_limit = ['run', 'set-limit', *base, '--limit', 'context.brief_max_bytes', '--value', 200000]
        code, value = self.main([*set_limit, '--operation-id', 'set-1'])
        self.assertEqual((code, value['error']), (2, 'HUMAN_APPROVAL_REQUIRED'), value)
        self.assertEqual(set(value) >= {'approval_kind', 'subject_hash'}, True)
        subject = {'run_id': 'run', 'limit': 'context.brief_max_bytes', 'value': 200000}
        approval = Path(self.tmp()) / 'approval.json'
        approval.write_text(json.dumps(_approval(subject)), encoding='utf-8')
        code, value = self.main(['run', 'approve', *base, '--input', approval, '--operation-id', 'approve-1'])
        self.assertEqual(code, 0, value)
        code, value = self.main([*set_limit, '--operation-id', 'set-2'])
        self.assertEqual(code, 0, value)
        code, status = self.main(['run', 'status', *base])
        self.assertEqual(status['limits']['context.brief_max_bytes']['source'], 'run-override')
        self.assertEqual(status['limits']['context.brief_max_bytes']['value'], 200000)
        # A value at or below the project value needs no approval.
        code, value = self.main(['run', 'set-limit', *base, '--limit', 'context.brief_max_bytes', '--value', 100000,
                                 '--operation-id', 'set-3'])
        self.assertEqual(code, 0, value)

    def test_status_says_where_each_limit_really_applies(self):
        repo = _repo(self.tmp(), {'schema_version': 1, 'limits': {'sqlite.busy_timeout_ms': 5000, 'review.record_max_bytes': 400000,
                                                                  'context.brief_max_bytes': 100000}})
        root = self.control(repo)
        code, status = self.main(['run', 'status', '--root', root, '--run-id', 'run'])
        self.assertEqual(code, 0, status)
        limits = status['limits']
        busy = limits['sqlite.busy_timeout_ms']
        self.assertEqual((busy['value'], busy['source'], busy['applies'], busy['project_value_ignored']), (1000, 'default', 'default-only', 5000))
        record = limits['review.record_max_bytes']
        # The value in effect at replay is the default plus the run's overrides; the committed value is shown apart.
        self.assertEqual((record['value'], record['source']), (262144, 'default'))
        self.assertEqual(record['applies'], 'run overrides only at replay (journal reducers never read settings)')
        self.assertEqual(record['project_value'], 400000)
        self.assertEqual(record['project_value_applies'], 'execute_challenge and session dispatch')
        brief = limits['context.brief_max_bytes']
        self.assertEqual((brief['value'], brief['source'], brief['applies']), (100000, 'project', 'everywhere'))

    def test_agent_approval_without_user_provenance_refused(self):
        from workflow_lib.human_approvals import record_human_approval, require_human_approval
        subject = {'run_id': 'run', 'limit': 'context.brief_max_bytes', 'value': 200000}
        for provenance in (None, {'kind': 'agent', 'ref': 'x'}, {'kind': 'user-message', 'ref': ' '}):
            with self.subTest(provenance=provenance):
                with self.assertRaises(WorkflowError) as caught:
                    record_human_approval(_run(), _approval(subject, provenance=provenance))
                self.assertEqual(caught.exception.code, 'HUMAN_APPROVAL_INVALID')
                self.assertEqual(caught.exception.details['reason'], 'WAIVER_PROVENANCE_REQUIRED')
                self.assertIn('user-message', caught.exception.message)
        with self.assertRaises(WorkflowError) as caught:
            record_human_approval(_run(), _approval(subject, actor='implementer'))
        self.assertEqual((caught.exception.code, caught.exception.details['reason']),
                         ('HUMAN_APPROVAL_INVALID', 'WAIVER_INDEPENDENCE_REQUIRED'))
        with self.assertRaises(WorkflowError) as caught:
            record_human_approval(_run(), {**_approval(subject), 'kind': 'other'})
        self.assertEqual(caught.exception.code, 'HUMAN_APPROVAL_INVALID')
        updated = record_human_approval(_run(), _approval(subject))
        self.assertTrue(require_human_approval(updated, 'limit-override', subject))
        with self.assertRaises(WorkflowError) as caught:
            require_human_approval(updated, 'limit-override', {**subject, 'value': 300000})
        self.assertEqual(caught.exception.code, 'HUMAN_APPROVAL_REQUIRED')
        self.assertEqual(set(caught.exception.details), {'approval_kind', 'subject_hash'})
        # The CLI refuses the same agent-supplied approval and records nothing.
        root = self.control()
        path = Path(self.tmp()) / 'approval.json'
        path.write_text(json.dumps(_approval(subject, provenance={'kind': 'agent', 'ref': 'x'})), encoding='utf-8')
        code, value = self.main(['run', 'approve', '--root', root, '--run-id', 'run', '--input', path, '--operation-id', 'a'])
        self.assertEqual((code, value['error'], value['reason']), (2, 'HUMAN_APPROVAL_INVALID', 'WAIVER_PROVENANCE_REQUIRED'), value)
        self.assertEqual(store.read_state(root)['version'], 1)

    def test_reviewer_actor_approval_refused(self):
        from workflow_lib.human_approvals import record_human_approval
        subject = {'run_id': 'run', 'limit': 'context.brief_max_bytes', 'value': 200000}
        run = {**_run(), 'reviews': {'branch': [{'actor_id': 'reviewer-a', 'verdict': 'pass'}]}}
        with self.assertRaises(WorkflowError) as caught:
            record_human_approval(run, _approval(subject, actor='reviewer-a'))
        self.assertEqual((caught.exception.code, caught.exception.details['reason']),
                         ('HUMAN_APPROVAL_INVALID', 'ACTOR_IS_REVIEWER'))

    def test_missing_actor_approval_refused(self):
        from workflow_lib.human_approvals import record_human_approval
        subject = {'run_id': 'run', 'limit': 'context.brief_max_bytes', 'value': 200000}
        for actor in (None, '', '  ', 7):
            with self.subTest(actor=actor):
                with self.assertRaises(WorkflowError) as caught:
                    record_human_approval(_run(), _approval(subject, actor=actor))
                self.assertEqual((caught.exception.code, caught.exception.details['reason']),
                                 ('HUMAN_APPROVAL_INVALID', 'ACTOR_MISSING'))

    def test_limit_override_subject_shape_checked(self):
        from workflow_lib.human_approvals import record_human_approval
        good = {'run_id': 'run', 'limit': 'context.brief_max_bytes', 'value': 200000}
        for subject in ({**good, 'run_id': 'other'}, {**good, 'limit': 'nope'}, {**good, 'value': '200000'},
                        {**good, 'value': True}, {**good, 'extra': 1}, {'run_id': 'run'}):
            with self.subTest(subject=subject):
                with self.assertRaises(WorkflowError) as caught:
                    record_human_approval(_run(), _approval(subject))
                self.assertEqual((caught.exception.code, caught.exception.details['reason']),
                                 ('HUMAN_APPROVAL_INVALID', 'SUBJECT_INVALID'))
        with self.assertRaises(WorkflowError):
            store._apply_event(store._empty() | {'data': {'runs': {'run': _run()}}}, {
                'kind': 'run.approval.recorded', 'payload': {'run_id': 'run', 'approval': {
                    'kind': 'bogus', 'subject': {'a': 1}}}})

    def test_run_status_shows_effective_limits(self):
        root = self.control()
        code, status = self.main(['run', 'status', '--root', root, '--run-id', 'run'])
        self.assertEqual(code, 0, status)
        self.assertEqual(set(status['limits']), set(EXPECTED))
        self.assertEqual({k: status['limits']['gate.timeout_seconds'][k] for k in ('value', 'source', 'setting')},
                         {'value': 900, 'source': 'default', 'setting': 'gate.timeout_seconds'})

    def test_limits_only_in_status_and_not_in_other_outputs(self):
        repo = _repo(self.tmp(), {'schema_version': 1, 'limits': {'context.brief_max_bytes': 131072}})
        root = self.control(repo)
        code, status = self.main(['run', 'status', '--root', root, '--run-id', 'run'])
        self.assertEqual((status['limits']['context.brief_max_bytes']['source'],
                          status['limits']['context.brief_max_bytes']['value']), ('project', 131072))
        code, discarded = self.main(['run', 'discard', '--root', root, '--run-id', 'run', '--reason', 'done',
                                     '--actor-id', 'owner', '--operation-id', 'discard-1'])
        self.assertEqual(code, 0, discarded)
        self.assertNotIn('limits', discarded)
        code, replay = self.main(['run', 'discard', '--root', root, '--run-id', 'run', '--reason', 'done',
                                  '--actor-id', 'owner', '--operation-id', 'discard-1'])
        self.assertNotIn('limits', replay)

    def test_unreadable_settings_repository_is_reported_not_refused(self):
        from workflow_lib.limits import load_project_settings
        missing = Path(self.tmp()) / 'gone'
        self.assertIs(load_project_settings(missing)['unavailable'], True)
        root = self.control(missing)
        code, status = self.main(['run', 'status', '--root', root, '--run-id', 'run'])
        self.assertEqual(code, 0, status)
        self.assertEqual(status['limits']['context.brief_max_bytes']['source'], 'default')
        self.assertIn('limits_settings_unavailable', status)
        code, value = self.main(['run', 'set-limit', '--root', root, '--run-id', 'run', '--limit',
                                 'context.brief_max_bytes', '--value', 1000, '--operation-id', 'u'])
        self.assertEqual((code, value['error']), (2, 'SETTINGS_UNAVAILABLE'), value)

    def test_not_a_git_repository_is_unavailable_but_absent_file_is_defaults(self):
        from workflow_lib.limits import load_project_settings
        plain = Path(self.tmp()) / 'plain'
        plain.mkdir()
        settings = load_project_settings(plain)
        self.assertIs(settings['unavailable'], True)
        self.assertTrue(settings['reason'])
        root = self.control(plain)
        code, status = self.main(['run', 'status', '--root', root, '--run-id', 'run'])
        self.assertEqual(code, 0, status)
        self.assertIn('limits_settings_unavailable', status)
        # A readable repository whose HEAD has no settings file is not unavailable: defaults, no flag.
        repo = _repo(self.tmp())
        self.assertEqual(load_project_settings(repo), {})
        root = self.control(repo)
        code, status = self.main(['run', 'status', '--root', root, '--run-id', 'run'])
        self.assertNotIn('limits_settings_unavailable', status)

    def test_missing_git_is_unavailable_not_defaults(self):
        from unittest import mock
        from workflow_lib import limits
        repo = _repo(self.tmp(), {'schema_version': 1, 'limits': {'context.brief_max_bytes': 131072}})
        with mock.patch.object(limits.subprocess, 'run', side_effect=FileNotFoundError('git')):
            self.assertIs(limits.load_project_settings(repo)['unavailable'], True)

    def test_crlf_working_tree_copy_is_not_reported_as_uncommitted(self):
        from workflow_lib.limits import load_project_settings
        text = json.dumps({'schema_version': 1, 'limits': {'context.brief_max_bytes': 131072}}, indent=2) + '\n'
        repo = _repo(self.tmp())
        _git(repo, 'config', 'core.autocrlf', 'true')
        (repo / 'docs').mkdir()
        (repo / SETTINGS).write_bytes(text.replace('\n', '\r\n').encode())
        _git(repo, 'add', '.')
        _git(repo, 'commit', '-q', '-m', 'settings')
        (repo / SETTINGS).write_bytes(text.replace('\n', '\r\n').encode())
        settings = load_project_settings(repo)
        self.assertNotIn('uncommitted', settings)
        self.assertEqual(settings['limits']['context.brief_max_bytes'], 131072)

    def test_hard_bound_from_settings_names_path_and_field(self):
        from workflow_lib.limits import load_project_settings
        repo = _repo(self.tmp(), {'schema_version': 1, 'limits': {'hook.wire_max_bytes': 8193}})
        with self.assertRaises(WorkflowError) as caught:
            load_project_settings(repo)
        self.assertEqual(caught.exception.code, 'LIMIT_ABOVE_HARD_BOUND')
        self.assertEqual(caught.exception.details, {'limit': 'hook.wire_max_bytes', 'value': 8193, 'hard_max': 8192,
                                                    'path': SETTINGS, 'field': 'limits.hook.wire_max_bytes'})

    def test_set_limit_refuses_a_run_that_is_not_active(self):
        root = self.control()
        code, value = self.main(['run', 'discard', '--root', root, '--run-id', 'run', '--reason', 'x',
                                 '--actor-id', 'owner', '--operation-id', 'd'])
        self.assertEqual(code, 0, value)
        code, value = self.main(['run', 'set-limit', '--root', root, '--run-id', 'run', '--limit', 'gate.timeout_seconds',
                                 '--value', 100, '--operation-id', 's'])
        self.assertEqual((code, value['error']), (2, 'RUN_NOT_ACTIVE'), value)

    def test_exact_operation_retry_returns_original_receipt(self):
        repo = _repo(self.tmp(), {'schema_version': 1, 'limits': {'context.brief_max_bytes': 131072}})
        root = self.control(repo)
        subject = {'run_id': 'run', 'limit': 'context.brief_max_bytes', 'value': 200000}
        path = Path(self.tmp()) / 'approval.json'
        path.write_text(json.dumps(_approval(subject)), encoding='utf-8')
        approve = ['run', 'approve', '--root', root, '--run-id', 'run', '--input', path, '--operation-id', 'approve-1']
        setter = ['run', 'set-limit', '--root', root, '--run-id', 'run', '--limit', 'context.brief_max_bytes',
                  '--value', 200000, '--operation-id', 'limit-1']
        for argv in (approve, setter):
            code, first = self.main(argv)
            self.assertEqual(code, 0, first)
            version = store.read_state(root)['version']
            code, second = self.main(argv)
            self.assertEqual(code, 0, second)
            self.assertIs(second.get('replayed'), True, second)
            self.assertEqual((second.get('operation_id'), second.get('event_sequence')),
                             (argv[-1], first['state_version']), (first, second))
            self.assertIn(second.get('event_kind'), {'run.approval.recorded', 'run.limit.overridden'})
            self.assertEqual(store.read_state(root)['version'], version)

    def test_limit_error_carries_all_fields(self):
        from workflow_lib.limits import effective_limit, limit_error
        error = limit_error('SPEC_PAIR_OVER_LIMIT', 'repository.read_max_bytes', 2000000,
                            effective_limit('repository.read_max_bytes'), 'too big')
        self.assertIsInstance(error, WorkflowError)
        self.assertEqual(error.code, 'SPEC_PAIR_OVER_LIMIT')
        self.assertEqual(error.details, {'limit': 'repository.read_max_bytes', 'measured': 2000000, 'effective': 1048576,
                                         'source': 'default', 'setting': 'repository.read_max_bytes'})

    def test_earlier_journal_replays_unchanged(self):
        """Replaying journals recorded before this release gives the state digest recorded at base 145765e."""
        from workflow_lib.document_units import digest
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from storage_event_cases import basic_event_streams, captured_event_streams
        new = {'run.approval.recorded', 'run.limit.overridden'}
        states = []
        for events in list(basic_event_streams()) + list(captured_event_streams()):
            state = store._empty()
            for position, source in enumerate(events, 1):
                if source['kind'] in new:
                    continue
                store._apply_event(state, {'schema_version': 1, 'sequence': position,
                                           'operation_id': source.get('operation_id', source.get('id')),
                                           'kind': source['kind'], 'payload': source['payload']})
                state['version'] = position
            states.append(state['data'])
        for data in states:
            for run in data.get('runs', {}).values():
                self.assertNotIn('human_approvals', run)
                self.assertNotIn('limit_overrides', run)
        self.assertEqual(digest(states), BASE_REPLAY_DIGEST)


if __name__ == '__main__':
    unittest.main()
