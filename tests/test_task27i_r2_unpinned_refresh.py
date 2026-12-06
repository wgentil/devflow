"""Task 27i-2 fix round 2 (review N2): a Codex refresh of a binding that holds no Codex home pin (attached before 27h)
pins the current home in the hashed form, so the changed-home check keeps working; a Claude refresh still pins nothing."""
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/workflow/scripts'))
sys.path.insert(1, str(ROOT / 'tests'))
from test_hosts import attachment, host_state  # noqa: E402
from workflow_lib.hosts import apply_host_event  # noqa: E402
from workflow_lib.releases import release_descriptor  # noqa: E402
from workflow_lib.store import read_state, transact  # noqa: E402


class UnpinnedRefresh(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.home = self.base / 'operator-home'
        (self.home / '.codex').mkdir(parents=True)
        self.project = self.base / 'project'
        self.project.mkdir()
        subprocess.run(['git', 'init', '-q', str(self.project)], check=True)
        self.root = self.base / 'control'
        self.loaded = self.base / 'loaded.json'
        self.loaded.write_text(json.dumps(release_descriptor()))
        self.env = {key: value for key, value in os.environ.items() if key != 'CODEX_HOME'}
        self.env['HOME'] = self.env['USERPROFILE'] = str(self.home)  # Windows: expanduser reads USERPROFILE

    def refresh(self, host):
        state = host_state(str(self.project))
        record = apply_host_event(state, 'attach', attachment(str(self.project), host=host))  # no pin: before 27h
        self.assertEqual([key for key in record if key.startswith('codex_home')], [])
        transact(self.root, 0, 'seed', {'kind': 'fixture', 'payload': state})
        request = attachment(str(self.project), host=host, refresh=True, revision=record['revision'])
        request.pop('release')
        payload = self.base / 'refresh.json'
        payload.write_text(json.dumps(request))
        result = subprocess.run([sys.executable, '-B', str(ROOT / 'skills/workflow/scripts/run.py'), 'host', 'attach',
                                 '--root', str(self.root), '--file', str(payload), '--loaded-release', str(self.loaded),
                                 '--operation-id', 'refresh-1'], capture_output=True, text=True, env=self.env)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return read_state(self.root)['data']['host_bindings']['b1'], result.stdout

    def test_a_codex_refresh_pins_the_current_home_hashed(self):
        binding, out = self.refresh('codex')
        real = os.path.realpath(str(self.home / '.codex'))
        self.assertEqual(binding.get('codex_home_id'), hashlib.sha256(os.path.normcase(real).encode('utf-8')).hexdigest())
        self.assertEqual(binding.get('codex_home_shown'), '~/.codex')
        self.assertNotIn('codex_home', binding)
        self.assertNotIn(str(self.home), out)

    def test_a_claude_refresh_pins_nothing(self):
        binding, _ = self.refresh('claude')
        self.assertEqual([key for key in binding if key.startswith('codex_home')], [])


if __name__ == '__main__':
    unittest.main()
