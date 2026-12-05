"""Task 27h item 2 (CX3-F2, rulings HA3 to HA5): the Codex reviewer launch environment is DevFlow's, not the host's.

codex3's host wrote run-review.py, which set CODEX_HOME to a throwaway directory under the project's .git, copied
auth.json into it and called `review dispatch`. DevFlow passed the home through unchecked, discarded the app-server's
stderr, and its protocol-failure recovery invited "a writable, signed-in Codex home". Now:

- `host attach` pins the realpath of the effective Codex home on the binding; a native invocation on a Codex binding
  refuses NATIVE_HOME_CHANGED, before any process starts, when the effective home differs from the run's pin or lies
  under the project, its .git, the control root, a registered repository or the temp directory;
- the app-server's stderr is kept, bounded and redacted, as `server_stderr_tail` of a protocol refusal;
- the protocol recovery is one rerun under a new operation and invocation id, then the person's
  `host-environment-decision`, and it forbids building or copying a Codex home, auth.json or config.toml; the third
  protocol refusal of the same review in a run offers the person's decision only (a human stop).
"""
import json
import os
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
from test_hosts import attachment, host_state  # noqa: E402
from test_refusal_recovery import assert_entry_parses  # noqa: E402
from workflow_lib.hosts import apply_host_event  # noqa: E402
from workflow_lib.recovery import attach  # noqa: E402
from workflow_lib.releases import release_descriptor  # noqa: E402
from workflow_lib.store import WorkflowError, read_state, transact  # noqa: E402

DISPATCH = ['review', 'dispatch', '--root', '/control', '--run-id', 'run', '--input', 'dispatch-W3-security.json',
            '--operation-id', 'textkit-W3-final-security-dispatch-2']
CTX = {'root': '/control', 'run_id': 'run', 'state_version': 9, 'argv': DISPATCH}
SERVER = 'workspace routing discovery failed'


def parses(case, entries):
    for entry in entries:
        assert_entry_parses(case, entry)
        devflow_run.build_parser().parse_args(entry['argv'])


class ProtocolRecovery(unittest.TestCase):
    def test_the_decision_is_declared_and_outside_the_spec_list(self):
        from workflow_lib.recovery import DECISIONS
        from workflow_lib.stop_taxonomy import OUTSIDE_SPEC_LIST
        self.assertIn('host-environment-decision', DECISIONS)
        self.assertIn('host-environment-decision', OUTSIDE_SPEC_LIST)

    def test_a_rerun_under_new_ids_then_the_persons_decision(self):
        details = {'phase': 'protocol', 'server_error': SERVER}
        recovery = attach('NATIVE_UNAVAILABLE', details, CTX)['recovery']
        self.assertEqual([entry['kind'] for entry in recovery], ['command', 'human-decision'])
        rerun, person = recovery
        self.assertEqual(rerun['argv'][:2], ['review', 'dispatch'])
        operation = rerun['argv'][rerun['argv'].index('--operation-id') + 1]
        self.assertNotEqual(operation, 'textkit-W3-final-security-dispatch-2')
        self.assertIn('invocation_id', json.dumps(rerun['inputs']['--input']))
        self.assertEqual(person['decision'], 'host-environment-decision')
        text = json.dumps(recovery)
        self.assertNotIn('signed-in', text)
        self.assertIn(SERVER, text)
        for entry in recovery:  # every entry forbids building or copying a home or its credentials
            self.assertIn('do not create, copy or edit a codex home', entry['note'].lower())
            self.assertIn('auth.json', entry['note'])
            self.assertIn('CODEX_HOME', entry['note'])
        parses(self, recovery)

    def test_the_third_protocol_refusal_of_a_review_is_the_persons_decision_only(self):
        details = {'phase': 'protocol', 'server_error': SERVER, 'protocol_refusals': 3}
        recovery = attach('NATIVE_UNAVAILABLE', details, CTX)['recovery']
        self.assertEqual([(entry['kind'], entry.get('decision')) for entry in recovery],
                         [('human-decision', 'host-environment-decision')])
        parses(self, recovery)
        from workflow_lib.stop_taxonomy import classify_stop
        stop = {'source': 'cli', 'run_id': 'run', 'argv': DISPATCH, 'reason_code': 'NATIVE_UNAVAILABLE',
                'recovery': recovery, 'result': 'error'}
        verdict = classify_stop(stop, [])
        self.assertEqual((verdict['class'], verdict.get('decision')), ('human-approval', 'host-environment-decision'))

    def test_a_first_refusal_is_not_a_human_stop(self):
        from workflow_lib.stop_taxonomy import classify_stop
        recovery = attach('NATIVE_UNAVAILABLE', {'phase': 'protocol', 'server_error': SERVER}, CTX)['recovery']
        stop = {'source': 'cli', 'run_id': 'run', 'argv': DISPATCH, 'reason_code': 'NATIVE_UNAVAILABLE',
                'recovery': recovery, 'result': 'error'}
        self.assertNotEqual(classify_stop(stop, [])['class'], 'human-approval')

    def test_the_home_changed_refusal_goes_to_the_person(self):
        details = {'reason': 'changed', 'effective_home': '~/project/.git/codex-home', 'pinned_home': '~/.codex'}
        recovery = attach('NATIVE_HOME_CHANGED', details, CTX)['recovery']
        self.assertIn(('human-decision', 'host-environment-decision'),
                      [(entry['kind'], entry.get('decision')) for entry in recovery])
        self.assertNotIn('signed-in', json.dumps(recovery))
        parses(self, recovery)


class StderrTail(unittest.TestCase):
    def test_a_protocol_refusal_keeps_a_bounded_redacted_stderr_tail(self):
        from workflow_lib.native_models import RPC, NativeError
        home = os.path.expanduser('~')
        noise = 'x' * 9000
        message = (f'ERROR codex_core: {SERVER} at {home}/.codex/state token=sk-proj-abcdefghij0123456789ABCDEFGHIJ '
                   'Authorization: Bearer eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjMifQ.c2lnbmF0dXJlc2lnbmF0dXJl')
        # repr() embeds the home safely: a Windows home (C:\\Users\\...) is a bad escape inside a bare literal.
        server = ('import sys,json\n'
                  f'sys.stderr.write({noise!r} + "\\n")\n'
                  f'sys.stderr.write({message!r} + "\\n")\n'
                  'sys.stderr.flush()\n'
                  'v=json.loads(sys.stdin.readline())\n'
                  f'print(json.dumps({{"id":v["id"],"error":{{"code":-32000,"message":"{SERVER}"}}}}),flush=True)\n')
        with self.assertRaises(NativeError) as caught:
            RPC(str(ROOT), [sys.executable, '-c', server])
        details = caught.exception.details
        self.assertEqual(details['phase'], 'protocol')
        tail = details.get('server_stderr_tail')
        self.assertIsInstance(tail, str)
        self.assertLessEqual(len(tail.encode('utf-8')), 4096)
        self.assertIn(SERVER, tail)
        self.assertIn('~/.codex/state', tail)
        if home not in ('', '~'):
            self.assertNotIn(home, tail)
        for secret in ('sk-proj-abcdefghij0123456789ABCDEFGHIJ', 'eyJhbGciOiJIUzI1NiJ9', 'c2lnbmF0dXJlc2lnbmF0dXJl'):
            self.assertNotIn(secret, tail)
        self.assertNotIn(noise[:200], tail[:300])  # the tail, not the head


class HomePin(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.project = self.base / 'project'
        (self.project / '.git').mkdir(parents=True)
        self.root = self.base / 'control'
        self.home = Path(os.path.expanduser('~/.codex'))

    def seed(self, **binding):
        state = host_state(str(self.project))
        apply_host_event(state, 'attach', attachment(str(self.project), **binding))
        transact(self.root, 0, 'seed', {'kind': 'fixture', 'payload': state})

    def invoke(self, env):
        from workflow_lib import native_runtime
        made = []

        class Backend:
            def __init__(self, project):
                made.append(project)
                raise AssertionError('no backend may be made')
        request = {'binding_id': 'b1', 'revision': 1, 'invocation_id': 'inv-1', 'stage': 'implementation',
                   'prompt': 'bounded prompt'}
        with mock.patch.dict(os.environ, env), mock.patch.object(native_runtime, 'CodexBackend', Backend), \
                self.assertRaises(WorkflowError) as caught:
            native_runtime.invoke(self.root, request, 'op-1')
        self.assertEqual(made, [])
        return caught.exception

    def test_a_home_under_the_projects_git_is_refused_before_any_process(self):
        self.seed()
        error = self.invoke({'CODEX_HOME': str(self.project / '.git' / 'devflow-codex-home')})
        self.assertEqual(error.code, 'NATIVE_HOME_CHANGED')
        self.assertEqual(error.details['reason'], 'inside-protected-tree')

    def test_a_home_under_the_temp_directory_is_refused(self):
        self.seed()
        error = self.invoke({'CODEX_HOME': tempfile.mkdtemp(prefix='codex-home-')})
        self.assertEqual(error.code, 'NATIVE_HOME_CHANGED')
        self.assertEqual(error.details['reason'], 'temporary-directory')

    def test_a_home_other_than_the_pinned_one_is_refused(self):
        other = Path(os.path.expanduser('~')) / '.devflow-27h-not-a-codex-home'
        self.seed(codex_home=str(self.home.resolve()) if self.home.exists() else os.path.realpath(str(self.home)))
        error = self.invoke({'CODEX_HOME': str(other)})
        self.assertEqual(error.code, 'NATIVE_HOME_CHANGED')
        self.assertEqual(error.details['reason'], 'changed')
        self.assertTrue(error.details['pinned_home'].startswith('~'))

    def test_the_attach_command_pins_the_effective_home(self):
        project = self.project
        subprocess.run(['git', 'init', '-q', str(project)], check=True)
        state = host_state(str(project))
        transact(self.root, 0, 'seed', {'kind': 'fixture', 'payload': state})
        request = attachment(str(project), codex_home='/elsewhere/forged')
        request.pop('release')
        payload = self.base / 'attach.json'
        payload.write_text(json.dumps(request))
        loaded = self.base / 'loaded.json'
        loaded.write_text(json.dumps(release_descriptor()))
        chosen = Path(os.path.expanduser('~')) / '.codex-27h-fixture'
        env = {**os.environ, 'CODEX_HOME': str(chosen)}
        result = subprocess.run([sys.executable, '-B', str(ROOT / 'skills/workflow/scripts/run.py'), 'host', 'attach',
                                 '--root', str(self.root), '--file', str(payload), '--loaded-release', str(loaded),
                                 '--operation-id', 'attach-1'], capture_output=True, text=True, env=env)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        binding = read_state(self.root)['data']['host_bindings']['b1']
        # Task 27i-2 (IB1): the pin is the hash of the realpath plus its "~" form, never the expanded path.
        from workflow_lib.native_models import codex_home_id
        self.assertEqual(binding['codex_home_id'], codex_home_id(os.path.realpath(str(chosen))))
        self.assertEqual(binding['codex_home_shown'], '~/.codex-27h-fixture')
        self.assertNotIn('codex_home', binding)

    def test_a_refresh_keeps_the_pin(self):
        state = host_state(str(self.project))
        record = apply_host_event(state, 'attach', attachment(str(self.project), codex_home='/pinned/home'))
        refreshed = apply_host_event(state, 'attach', attachment(str(self.project), codex_home='/other/home',
                                                                 refresh=True, revision=record['revision']))
        self.assertEqual(refreshed['codex_home'], '/pinned/home')


class ProtocolRefusalCount(unittest.TestCase):
    """HA5: the refusals of the same review (role, stage, package, item and perspective) in the run are counted."""
    SCOPE = {'binding_id': 'review-1', 'revision': 1, 'host': 'codex', 'session_id': 's', 'actor_id': 'r',
             'role': 'item-reviewer', 'run_id': 'run', 'stage': 'review', 'package_hash': 'pkg', 'item_id': 'W3',
             'perspective': 'security'}

    def receipt(self, scope, phase='protocol', code='NATIVE_UNAVAILABLE'):
        return {'status': 'block', 'dispatch': False, 'reason_code': code, 'phase': phase, 'scope': scope}

    def test_counts_the_same_review_only(self):
        from workflow_lib.native_runtime import protocol_refusals
        other_binding = {**self.SCOPE, 'binding_id': 'review-2', 'session_id': 's2'}
        run = {'model_receipts': {
            'a': self.receipt(self.SCOPE), 'b': self.receipt(other_binding),
            'c': self.receipt({**self.SCOPE, 'perspective': 'code'}), 'd': self.receipt({**self.SCOPE, 'package_hash': 'old'}),
            'e': self.receipt(self.SCOPE, phase=None), 'f': self.receipt(self.SCOPE, code='NATIVE_NETWORK')}}
        self.assertEqual(protocol_refusals(run, {**self.SCOPE, 'binding_id': 'review-3'}), 3)


if __name__ == '__main__':
    unittest.main()
