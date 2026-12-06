"""Task 27i-2 item 1 (W8-F1, ruling IB1): the Codex home is pinned only on Codex host bindings, as the sha256 of its
realpath plus a "~" display form. The expanded home path is never stored or printed; the changed-home check still
compares realpaths (through the hash), and an older binding that stored the expanded path still compares correctly.

Known limit (0.3.21): older identity fields (project_dir, package_root, the host executable) can still hold expanded home
paths in local records."""
import gzip
import hashlib
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/workflow/scripts'))
sys.path.insert(1, str(ROOT / 'tests'))
from test_hosts import attachment, host_state  # noqa: E402
from workflow_lib.releases import release_descriptor  # noqa: E402
from workflow_lib.store import WorkflowError, read_state, transact  # noqa: E402


def _texts(root):
    """Every byte the control root holds: raw files, gunzipped objects and every sqlite cell."""
    for path in sorted(Path(root).rglob('*')):
        if not path.is_file():
            continue
        raw = path.read_bytes()
        yield str(path), raw
        if raw[:2] == b'\x1f\x8b':
            try:
                yield str(path) + ' (gunzip)', gzip.decompress(raw)
            except OSError:
                pass
        if raw[:16] == b'SQLite format 3\x00':
            connection = sqlite3.connect(f'file:{path}?mode=ro', uri=True)
            try:
                tables = [row[0] for row in connection.execute("select name from sqlite_master where type='table'")]
                for table in tables:
                    for row in connection.execute(f'select * from "{table}"'):
                        for cell in row:
                            if isinstance(cell, str):
                                yield f'{path}:{table}', cell.encode('utf-8')
                            elif isinstance(cell, bytes):
                                yield f'{path}:{table}', cell
                                if cell[:2] == b'\x1f\x8b':
                                    try:
                                        yield f'{path}:{table} (gunzip)', gzip.decompress(cell)
                                    except OSError:
                                        pass
            finally:
                connection.close()


class AttachPin(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.home = self.base / 'operator-home'
        self.home.mkdir()
        self.project = self.base / 'project'
        self.project.mkdir()
        subprocess.run(['git', 'init', '-q', str(self.project)], check=True)
        self.root = self.base / 'control'
        transact(self.root, 0, 'seed', {'kind': 'fixture', 'payload': host_state(str(self.project))})
        self.loaded = self.base / 'loaded.json'
        self.loaded.write_text(json.dumps(release_descriptor()))
        self.env = {key: value for key, value in os.environ.items() if key != 'CODEX_HOME'}
        self.env['HOME'] = self.env['USERPROFILE'] = str(self.home)  # Windows: expanduser reads USERPROFILE

    def attach(self, **binding):
        request = attachment(str(self.project), **binding)
        request.pop('release')
        payload = self.base / f"attach-{binding.get('binding_id', 'b1')}.json"
        payload.write_text(json.dumps(request))
        result = subprocess.run([sys.executable, '-B', str(ROOT / 'skills/workflow/scripts/run.py'), 'host', 'attach',
                                 '--root', str(self.root), '--file', str(payload), '--loaded-release', str(self.loaded),
                                 '--operation-id', 'attach-' + binding.get('binding_id', 'b1')],
                                capture_output=True, text=True, env=self.env)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return result.stdout

    def test_a_claude_binding_stores_no_codex_home(self):
        out = self.attach(host='claude', codex_home='/forged/home')
        binding = read_state(self.root)['data']['host_bindings']['b1']
        self.assertEqual([key for key in binding if key.startswith('codex_home')], [])
        self.assertNotIn('codex_home', out)
        for where, raw in _texts(self.root):
            self.assertNotIn(b'codex_home', raw, where)

    def test_a_codex_binding_stores_no_expanded_home(self):
        out = self.attach(host='codex', codex_home='/forged/home')
        binding = read_state(self.root)['data']['host_bindings']['b1']
        real = os.path.realpath(str(self.home / '.codex'))
        self.assertEqual(binding.get('codex_home_shown'), '~/.codex')
        self.assertEqual(binding.get('codex_home_id'), hashlib.sha256(os.path.normcase(real).encode('utf-8')).hexdigest())
        self.assertNotIn('codex_home', binding)
        expanded = {str(self.home).encode('utf-8'), os.path.realpath(str(self.home)).encode('utf-8')}
        for value in expanded:
            self.assertNotIn(value.decode('utf-8'), out)
        self.assertNotIn('/forged/home', out)
        for where, raw in _texts(self.root):
            for value in expanded:
                self.assertNotIn(value, raw, where)
            self.assertNotIn(b'/forged/home', raw, where)


class ChangedHome(unittest.TestCase):
    """The comparison stays on the realpath: a "~" string comparison would pass a changed HOME."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.project = self.base / 'project'
        self.project.mkdir()
        self.first = self.base / 'home-one'
        (self.first / '.codex').mkdir(parents=True)

    def refuse(self, bindings, env):
        from workflow_lib import native_models
        environment = {key: value for key, value in os.environ.items() if key != 'CODEX_HOME'}
        environment.update(env)
        with mock.patch.dict(os.environ, environment, clear=True), \
                mock.patch.object(native_models, '_temporary_roots', return_value=set()):
            return native_models.refuse_codex_home(bindings, {'id': 'run'}, str(self.project), ())

    def pinned(self):
        real = os.path.realpath(str(self.first / '.codex'))
        return {'b1': {'run_id': 'run', 'status': 'active', 'host': 'codex',
                       'codex_home_id': hashlib.sha256(os.path.normcase(real).encode('utf-8')).hexdigest(), 'codex_home_shown': '~/.codex'}}

    def test_the_same_home_passes(self):
        self.refuse(self.pinned(), {'HOME': str(self.first), 'USERPROFILE': str(self.first)})

    def test_another_codex_home_is_refused(self):
        other = self.base / 'elsewhere'
        other.mkdir()
        with self.assertRaises(WorkflowError) as caught:
            self.refuse(self.pinned(), {'HOME': str(self.first), 'USERPROFILE': str(self.first), 'CODEX_HOME': str(other)})
        self.assertEqual((caught.exception.code, caught.exception.details['reason']), ('NATIVE_HOME_CHANGED', 'changed'))
        self.assertEqual(caught.exception.details['pinned_home'], '~/.codex')

    def test_a_changed_home_with_its_own_dot_codex_is_refused(self):
        second = self.base / 'home-two'
        (second / '.codex').mkdir(parents=True)
        with self.assertRaises(WorkflowError) as caught:
            self.refuse(self.pinned(), {'HOME': str(second), 'USERPROFILE': str(second)})
        self.assertEqual(caught.exception.details['reason'], 'changed')

    def test_a_legacy_expanded_pin_still_compares(self):
        legacy = {'b1': {'run_id': 'run', 'status': 'active', 'host': 'codex',
                         'codex_home': os.path.realpath(str(self.first / '.codex'))}}
        self.refuse(legacy, {'HOME': str(self.first), 'USERPROFILE': str(self.first)})
        second = self.base / 'home-two'
        (second / '.codex').mkdir(parents=True)
        with self.assertRaises(WorkflowError) as caught:
            self.refuse(legacy, {'HOME': str(second), 'USERPROFILE': str(second)})
        self.assertEqual(caught.exception.details['reason'], 'changed')


class RefreshKeepsThePin(unittest.TestCase):
    def test_a_refresh_keeps_the_hashed_pin(self):
        from workflow_lib.hosts import apply_host_event
        state = host_state('/tmp/project')
        record = apply_host_event(state, 'attach', attachment('/tmp/project', codex_home_id='a' * 64,
                                                              codex_home_shown='~/.codex'))
        refreshed = apply_host_event(state, 'attach', attachment('/tmp/project', codex_home_id='b' * 64,
                                                                 codex_home_shown='~/other', refresh=True,
                                                                 revision=record['revision']))
        self.assertEqual((refreshed['codex_home_id'], refreshed['codex_home_shown']), ('a' * 64, '~/.codex'))

    def test_a_refresh_of_a_legacy_pin_writes_its_hash(self):
        # Round 1 (M2): a 27i-2 refresh of a binding pinned expanded keeps that first pin, written hashed; a refresh
        # recorded before 27i-2 (it carries codex_home) replays unchanged (test_task27i_r1_review_fixes).
        from workflow_lib.hosts import apply_host_event
        state = host_state('/tmp/project')
        record = apply_host_event(state, 'attach', attachment('/tmp/project', codex_home='/pinned/home'))
        refreshed = apply_host_event(state, 'attach', attachment('/tmp/project', codex_home_id='b' * 64,
                                                                 codex_home_shown='~/other', refresh=True,
                                                                 revision=record['revision']))
        self.assertNotIn('codex_home', refreshed)
        self.assertEqual(refreshed['codex_home_id'], hashlib.sha256(os.path.normcase('/pinned/home').encode('utf-8')).hexdigest())
        self.assertNotIn('/pinned/home', json.dumps(refreshed))

if __name__ == '__main__':
    unittest.main()
