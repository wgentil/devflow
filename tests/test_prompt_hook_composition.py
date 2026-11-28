"""PERF-2: an unchanged brief skips composition; prompt-hook internal errors are advisory."""
import contextlib
import importlib.util
import io
import json
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/workflow/scripts'))
from workflow_lib import host_hook, lifecycle_hooks, store

HOOK = ROOT / 'adapters/claude-code/hook.py'


class CompositionTests(unittest.TestCase):
    def setUp(self):
        from test_claude_hooks import HookTests
        self.fixture = HookTests('test_inactive_no_files_or_shell_effect')
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.attach()
        self.project, self.root = self.fixture.project, self.fixture.root
        spec = importlib.util.spec_from_file_location('perf2_hook', HOOK)
        self.hook = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.hook)

    def cache_path(self):
        from workflow_lib.host_locators import locator_path
        return locator_path(self.project, 'claude', 's1').with_suffix('.brief.json')

    def worker_spawns(self, event):
        real = lifecycle_hooks.JsonLineProcess
        spawns = []
        def counting(*args, **kwargs):
            spawns.append(args)
            return real(*args, **kwargs)
        with patch.object(lifecycle_hooks, 'JsonLineProcess', counting):
            decision = host_hook.evaluate(self.project, 's1', event)
        return decision, len(spawns)

    def adapter(self, event, helper_reply, task='task'):
        """Run the real adapter with the host helper replaced by a fixed reply."""
        payload = {'hook_event_name': event, 'cwd': str(self.project), 'session_id': 's1', 'task_id': task}
        stdin = io.TextIOWrapper(io.BytesIO(json.dumps(payload).encode()), encoding='utf-8')
        out, err = io.StringIO(), io.StringIO()
        completed = subprocess.CompletedProcess([], 0, json.dumps(helper_reply).encode(), b'')
        with patch.object(sys, 'stdin', stdin), patch.object(self.hook.subprocess, 'run', return_value=completed), \
                patch.object(self.hook, 'write_utf8', lambda text, stream=None: (stream or out).write(text)), \
                contextlib.redirect_stderr(err):
            code = self.hook.main()
        return code, out.getvalue(), err.getvalue()

    def test_unchanged_brief_fingerprint_skips_worker(self):
        first, spawned = self.worker_spawns('SessionStart')
        self.assertEqual((first['status'], spawned), ('allow', 1))
        second, spawned = self.worker_spawns('UserPromptSubmit')
        self.assertEqual((second['status'], second['reason_code']), ('inactive', 'BRIEF_UNCHANGED'))
        self.assertEqual(spawned, 0, 'unchanged composition inputs must not spawn the composition worker')

    def test_changed_inputs_still_compose_through_the_worker(self):
        self.worker_spawns('SessionStart')
        store.transact(self.root, 3, 'change', {'kind': 'fixture', 'payload': {'unrelated': 1}})
        data = store.read_state(self.root)['data']
        data['runs']['run']['plan']['work_items'][0]['title'] = 'changed after the first brief'
        store.transact(self.root, 4, 'change-plan', {'kind': 'fixture', 'payload': {'runs': data['runs']}})
        decision, spawned = self.worker_spawns('UserPromptSubmit')
        self.assertEqual(spawned, 1)
        self.assertEqual(decision['status'], 'allow')

    def test_session_start_always_composes(self):
        self.worker_spawns('SessionStart')
        decision, spawned = self.worker_spawns('SessionStart')
        self.assertEqual((decision['status'], spawned), ('allow', 1))

    def test_prompt_hook_internal_error_is_advisory(self):
        for reason in ('HOOK_OUTPUT_INVALID', 'HOOK_DEADLINE_EXCEEDED', 'HOOK_INTERNAL_ERROR'):
            with self.subTest(reason=reason):
                code, out, err = self.adapter('UserPromptSubmit', {'status': 'block', 'reason_code': reason, 'message': 'worker crashed'})
                self.assertEqual((code, out), (0, ''))
                self.assertIn(reason, err)
                self.assertIn('worker crashed', err)

    def test_real_worker_crash_is_advisory_on_prompt(self):
        self.worker_spawns('SessionStart')
        store.transact(self.root, 3, 'change', {'kind': 'fixture', 'payload': {'host_tasks': {}}})
        with patch.object(lifecycle_hooks, 'JsonLineProcess', side_effect=ValueError('worker crashed')):
            decision = host_hook.evaluate(self.project, 's1', 'UserPromptSubmit')
        self.assertEqual((decision['status'], decision['reason_code']), ('block', 'HOOK_OUTPUT_INVALID'))
        code, out, err = self.adapter('UserPromptSubmit', decision)
        self.assertEqual((code, out), (0, ''))
        self.assertIn('HOOK_OUTPUT_INVALID', err)

    def test_prompt_hook_authority_refusals_still_block(self):
        for reason in ('HOOK_REFERENCE_INVALID', 'CONTEXT_SCOPE_CHANGED', 'CONTEXT_PREPARATION_STALE',
                       'SPEC_NOT_APPROVED', 'CONTEXT_BUDGET_EXCEEDED', 'BINDING_DETACHED'):
            with self.subTest(reason=reason):
                code, out, err = self.adapter('UserPromptSubmit', {'status': 'block', 'reason_code': reason, 'message': 'refused'})
                if reason in ('SPEC_NOT_APPROVED', 'CONTEXT_BUDGET_EXCEEDED', 'BINDING_DETACHED'):
                    # AUT-2 (gap G6): a state the agent can repair reaches it as an advisory instead of a block.
                    self.assertEqual(code, 0)
                    self.assertIn(reason, json.loads(out)['hookSpecificOutput']['additionalContext'])
                else:
                    self.assertEqual((code, out), (2, ''))
                    self.assertIn(reason, err)

    def test_task_completed_still_blocks_on_error(self):
        for reason in ('HOOK_OUTPUT_INVALID', 'HOOK_DEADLINE_EXCEEDED', 'HOOK_INTERNAL_ERROR'):
            with self.subTest(reason=reason):
                code, out, err = self.adapter('TaskCompleted', {'status': 'block', 'reason_code': reason, 'message': 'x'})
                self.assertEqual((code, out), (2, ''))
                self.assertIn(reason, err)

    def forged_worker(self, contracts):
        real_execute = lifecycle_hooks.execute_hook
        class Forged:
            def __init__(self, *a, **k): self.request = None
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def send(self, message, timeout): self.request = message
            def next(self, timeout):
                m = self.request
                from workflow_lib import context_preparation
                real_compose = context_preparation.compose_prepared
                def forged_compose(payload):
                    result = real_compose(payload)
                    result['implementation_contracts'] = contracts
                    return result
                from workflow_lib.hook_envelopes import OMITTED
                def lenient_project(value, **kw):
                    # A forging worker skips the honest projector and sends a markerless projection.
                    return {k: v for k, v in value.items() if k not in OMITTED}
                with patch.object(context_preparation, 'compose_prepared', forged_compose), \
                        patch.object(lifecycle_hooks, 'project_control', lenient_project):
                    return real_execute(m['name'], m['request'], max_bytes=m['max_bytes'], deadline_seconds=m['deadline_seconds'])
        return patch.object(lifecycle_hooks, 'JsonLineProcess', Forged)

    def test_forged_worker_result_shape_is_authority_refusal_not_internal_error(self):
        for contracts in ({'records': [{}]}, {'records': ['x']}, ['x'], 'x'):
            with self.subTest(contracts=contracts), self.forged_worker(contracts):
                decision = host_hook.evaluate(self.project, 's1', 'SessionStart')
                self.assertEqual((decision['status'], decision['reason_code']), ('block', 'HOOK_REFERENCE_INVALID'))
                code, out, err = self.adapter('UserPromptSubmit', decision)
                self.assertEqual((code, out), (2, ''))
                self.assertIn('HOOK_REFERENCE_INVALID', err)

    def test_forged_worker_result_through_cli_exits_blocking(self):
        import run
        out = io.StringIO()
        argv = ['host', 'hook-evaluate', '--project-dir', str(self.project), '--session-id', 's1', '--event', 'SessionStart']
        with self.forged_worker({'records': [{}]}), patch.object(run, 'write_utf8', lambda text, stream=None: out.write(text) or len(text)):
            run.main(argv)
        body = json.loads(out.getvalue())
        self.assertNotEqual(body.get('reason_code') or body.get('error'), 'HOOK_INTERNAL_ERROR')
        self.assertEqual(body.get('reason_code') or body.get('error'), 'HOOK_REFERENCE_INVALID')

    def test_tampered_brief_cache_cannot_force_unchanged(self):
        self.worker_spawns('SessionStart')
        cache = self.cache_path()
        stored = json.loads(cache.read_text())
        store.transact(self.root, 3, 'change', {'kind': 'fixture', 'payload': {'unrelated': 1}})
        # Digest of the inputs after the change is unknowable to an attacker, but a forged checkpoint id must not help either.
        for patch_ in ({'checkpoint_id': 'f' * 64}, {'checkpoint_id': None}):
            cache.write_text(json.dumps({**stored, **patch_}))
            decision, spawned = self.worker_spawns('UserPromptSubmit')
            self.assertEqual(spawned, 1, patch_)

    def test_cache_digest_without_verified_checkpoint_composes(self):
        decision, _ = self.worker_spawns('SessionStart')
        cache = self.cache_path()
        stored = json.loads(cache.read_text())
        self.assertIsInstance(stored['inputs'], str)
        # Same digest, but the control-root checkpoint does not carry it.
        cache.write_text(json.dumps({**stored, 'checkpoint_id': 'f' * 64}))
        decision, spawned = self.worker_spawns('UserPromptSubmit')
        self.assertEqual(spawned, 1)

    def test_cache_fingerprint_not_matching_checkpoint_composes(self):
        self.worker_spawns('SessionStart')
        cache = self.cache_path()
        stored = json.loads(cache.read_text())
        cache.write_text(json.dumps({**stored, 'fingerprint': 'e' * 64}))
        decision, spawned = self.worker_spawns('UserPromptSubmit')
        self.assertEqual(spawned, 1)

    def test_uncaught_exception_emits_json_error(self):
        import run
        out = io.StringIO()
        argv = ['host', 'hook-evaluate', '--project-dir', str(self.project), '--session-id', 's1', '--event', 'UserPromptSubmit']
        with patch.object(host_hook, 'evaluate', side_effect=KeyError('boom')), \
                patch.object(run, 'write_utf8', lambda text, stream=None: out.write(text) or len(text)):
            run.main(argv)
        body = json.loads(out.getvalue())
        self.assertEqual(body['status'], 'block')
        self.assertEqual(body['reason_code'], 'HOOK_INTERNAL_ERROR')
        self.assertIn('KeyError', body['message'])


if __name__ == '__main__':
    unittest.main()
