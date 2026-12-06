"""Task 27i-2 fix round 1 (review task-27i2-review.md): I2 (the stale-preparation retry only runs when the effective
helper timeout leaves room for a whole worker deadline plus the adapter's margin; otherwise the hook blocks as before),
M2 (a legacy expanded Codex home pin is migrated to the hashed form on refresh, dropped on a Claude binding, and never
printed expanded), M3 (every RPC NativeError carries the stderr tail), M4 (the drain works for a descriptor of 1024 or
more), M5 (the run-less stop's resolver row itself names the run) and M6 (unexpected failures surface)."""
import hashlib
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/workflow/scripts'))
sys.path.insert(1, str(ROOT / 'tests'))
from test_hosts import attachment, host_state  # noqa: E402
from workflow_lib import host_hook, native_models  # noqa: E402
from workflow_lib.native_models import RPC, NativeError  # noqa: E402
from workflow_lib.store import WorkflowError  # noqa: E402


class StaleRetryBudget(unittest.TestCase):
    """I2: worst case, the retry takes a whole worker deadline; it must still end before the adapter's helper timeout."""

    def evaluate(self, elapsed, helper_timeout=8, worker_deadline=5):
        calls = []

        def stale(project, session, event, task, notes):
            calls.append(event)
            notes['hook_limits'] = {'helper_timeout_seconds': helper_timeout, 'worker_deadline_seconds': worker_deadline}
            return {'status': 'block', 'reason_code': 'CONTEXT_PREPARATION_STALE'}
        clock = iter([0.0] + [elapsed] * 10)
        with mock.patch.object(host_hook, '_evaluate', stale), mock.patch.object(host_hook, '_clock', lambda: next(clock)):
            decision = host_hook.evaluate(tempfile.gettempdir(), 's1', 'UserPromptSubmit')
        self.assertEqual((decision['status'], decision['reason_code']), ('block', 'CONTEXT_PREPARATION_STALE'))
        return len(calls)

    def test_a_slow_first_attempt_blocks_without_a_retry(self):
        # 3.8 s stale, then a retry of up to 5 s: past the 8 s helper timeout, so the adapter would time out.
        self.assertEqual(self.evaluate(3.8), 1)

    def test_a_lowered_helper_timeout_leaves_no_room(self):
        self.assertEqual(self.evaluate(0.2, helper_timeout=6), 1)

    def test_a_fast_first_attempt_is_retried(self):
        self.assertEqual(self.evaluate(0.5), 2)

    def test_the_budget_uses_the_effective_settings(self):
        state = {'runs': {'run': {'limit_overrides': {'claude_adapter.helper_timeout_seconds': 6}}}}
        limits = host_hook._hook_limits(state, 'run')
        self.assertEqual((limits['helper_timeout_seconds'], limits['worker_deadline_seconds']), (6, 5))


class LegacyHomePin(unittest.TestCase):
    """M2."""
    LEGACY = '/legacy-home/someone/.codex'

    def test_a_codex_refresh_migrates_the_legacy_pin(self):
        from workflow_lib.hosts import apply_host_event
        state = host_state('/tmp/project')
        record = apply_host_event(state, 'attach', attachment('/tmp/project', codex_home=self.LEGACY))
        pin = native_models.refreshed_pin(record, 'codex')
        self.assertEqual(pin['codex_home_id'], hashlib.sha256(os.path.normcase(self.LEGACY).encode('utf-8')).hexdigest())
        self.assertNotIn(self.LEGACY, json.dumps(pin))
        refreshed = apply_host_event(state, 'attach', attachment('/tmp/project', refresh=True, revision=record['revision'],
                                                                 **pin))
        self.assertNotIn('codex_home', refreshed)
        self.assertEqual(refreshed['codex_home_id'], pin['codex_home_id'])
        self.assertNotIn(self.LEGACY, json.dumps(refreshed))

    def test_a_claude_refresh_drops_the_legacy_pin(self):
        from workflow_lib.hosts import apply_host_event
        state = host_state('/tmp/project')
        record = apply_host_event(state, 'attach', attachment('/tmp/project', host='claude', codex_home=self.LEGACY))
        self.assertEqual(native_models.refreshed_pin(record, 'claude'), {})
        refreshed = apply_host_event(state, 'attach', attachment('/tmp/project', host='claude', refresh=True,
                                                                 revision=record['revision']))
        self.assertEqual([key for key in refreshed if key.startswith('codex_home')], [])

    def test_a_pre_27i2_refresh_event_replays_unchanged(self):
        from workflow_lib.hosts import apply_host_event
        state = host_state('/tmp/project')
        record = apply_host_event(state, 'attach', attachment('/tmp/project', host='claude', codex_home=self.LEGACY))
        refreshed = apply_host_event(state, 'attach', attachment('/tmp/project', host='claude', codex_home='/other',
                                                                 refresh=True, revision=record['revision']))
        self.assertEqual(refreshed['codex_home'], self.LEGACY)

    def test_a_refusal_never_prints_an_expanded_legacy_pin(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        base = Path(temp.name).resolve()
        (base / 'home' / '.codex').mkdir(parents=True)
        bindings = {'b1': {'run_id': 'run', 'status': 'active', 'host': 'codex', 'codex_home': self.LEGACY}}
        environment = {k: v for k, v in os.environ.items() if k != 'CODEX_HOME'}
        environment['HOME'] = environment['USERPROFILE'] = str(base / 'home')
        with mock.patch.dict(os.environ, environment, clear=True), \
                mock.patch.object(native_models, '_temporary_roots', return_value=set()), \
                self.assertRaises(WorkflowError) as caught:
            native_models.refuse_codex_home(bindings, {'id': 'run'}, str(base / 'project'), ())
        self.assertEqual(caught.exception.details['reason'], 'changed')
        self.assertNotIn(self.LEGACY, json.dumps(caught.exception.details))
        self.assertNotIn(self.LEGACY, str(caught.exception))


@unittest.skipUnless(os.name == 'posix', 'the POSIX transport')
class RpcTails(unittest.TestCase):
    """M3 and M4."""

    def refused(self, server):
        try:
            RPC(str(ROOT), [sys.executable, '-c', server])
        except NativeError as exc:
            return exc
        raise AssertionError('RPC did not refuse')

    def test_a_non_object_result_carries_the_tail(self):
        error = self.refused('import sys,json\nsys.stderr.write("bad result ahead\\n"); sys.stderr.flush()\n'
                             'v=json.loads(sys.stdin.readline())\n'
                             'print(json.dumps({"id":v["id"],"result":"text"}),flush=True)\nsys.stdin.read()\n')
        self.assertIn('bad result ahead', error.details.get('server_stderr_tail', ''), error.details)

    def test_a_notification_flood_carries_the_tail(self):
        error = self.refused('import sys,json\nsys.stderr.write("flooding\\n"); sys.stderr.flush()\n'
                             'v=json.loads(sys.stdin.readline())\n'
                             'for n in range(4200):\n    print(json.dumps({"method":"note","params":{"n":n}}))\n'
                             'sys.stdout.flush()\nsys.stdin.read()\n')
        self.assertIn('flooding', error.details.get('server_stderr_tail', ''), error.details)

    def test_the_drain_does_not_depend_on_select_select(self):
        # A descriptor of 1024 or more makes select.select raise ValueError (FD_SETSIZE). Simulate that: a grandchild in
        # its own session keeps stderr open after the server is stopped and writes later, so the drain must wait.
        server = ('import sys,json,subprocess\n'
                  'subprocess.Popen([sys.executable,"-c","import sys,time; time.sleep(0.3); '
                  'sys.stderr.write(\'written late\\\\n\'); sys.stderr.flush()"], start_new_session=True)\n'
                  'v=json.loads(sys.stdin.readline())\n'
                  'print(json.dumps({"id":v["id"],"error":{"code":-32000,"message":"failed"}}),flush=True)\n')
        with mock.patch('select.select', side_effect=ValueError('filedescriptor out of range in select()')):
            error = self.refused(server)
        self.assertIn('written late', error.details.get('server_stderr_tail', ''), error.details)


class ResolverRow(unittest.TestCase):
    """M5: the row that resolved the run-less stop must itself name this run."""

    def test_a_resolver_for_another_run_does_not_attribute_even_with_a_later_success(self):
        from workflow_lib.stop_taxonomy import _rerun_for_run
        argv = ['harden', 'gate', '--root', '/c', '--input', 'g.json', '--operation-id', 'op']
        stop = {'argv': argv + ['--actor-id', 'x'], 'operation_id': 'op', 'reason_code': 'INVALID_ARGUMENTS'}
        classified = {'class': 'agent-recovered', 'resolved_by': {'operation_id': 'op', 'command': 'harden gate'}}
        later = [{'argv': argv, 'operation_id': 'op', 'result': 'ok', 'run_id': 'other-run'},
                 {'argv': argv, 'operation_id': 'op', 'result': 'ok', 'run_id': 'run'}]
        self.assertFalse(_rerun_for_run(stop, classified, later, 'run'))
        self.assertTrue(_rerun_for_run(stop, classified, later[1:], 'run'))


class FailuresSurface(unittest.TestCase):
    """M6: only the expected failures fall back; any other error surfaces."""

    def test_an_unexpected_coverage_error_surfaces(self):
        from workflow_lib import runs
        run = {'plan': {'work_items': [{'id': 'W1'}]}, 'review_policy': {'version': 1}}
        with mock.patch('workflow_lib.review_policy.review_version', return_value=1), \
                mock.patch('workflow_lib.adversarial_reviews.review_coverage', side_effect=RuntimeError('bug')), \
                self.assertRaises(RuntimeError):
            runs._next_review_scope(run)

    def test_an_unexpected_store_error_surfaces_in_the_governing_note(self):
        from workflow_lib import stop_taxonomy
        with mock.patch('workflow_lib.store.read_state', side_effect=RuntimeError('bug')), self.assertRaises(RuntimeError):
            stop_taxonomy._governing_notes(Path(tempfile.gettempdir()), 'run')


if __name__ == '__main__':
    unittest.main()
