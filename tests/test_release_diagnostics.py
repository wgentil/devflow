import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/workflow/scripts'))
from test_hosts import host_state, attachment
import run as devflow_run
from workflow_lib.hosts import apply_host_event
from workflow_lib.releases import (release_descriptor, release_manifest, explain_mismatch, check_release)
from workflow_lib.recovery import attach
from workflow_lib.store import transact, read_state

EDITED = 'skills/workflow/scripts/run.py'


def copy_package(target):
    target.mkdir(parents=True)
    shutil.copy2(ROOT / 'plugin.json', target / 'plugin.json')
    for name in ('skills', 'adapters', 'definitions', '.claude-plugin', '.codex-plugin'):
        if (ROOT / name).exists():
            shutil.copytree(ROOT / name, target / name, ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
    return target


class ReleaseDiagnosticsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.loaded_root = copy_package(self.base / 'loaded')
        self.loaded = release_descriptor(self.loaded_root)
        self.manifest = release_manifest(self.loaded_root)
        self.installed_root = copy_package(self.base / 'installed')

    def explain(self, **kw):
        return explain_mismatch(self.loaded, kw.get('manifest', self.manifest), self.installed_root,
                                kw.get('binding_root'))

    def test_manifest_covers_the_hashed_paths_only(self):
        self.assertEqual(self.manifest['schema_version'], 1)
        (self.loaded_root / 'notes.txt').write_text('outside the hashed folders')
        (self.loaded_root / 'skills/__pycache__').mkdir()
        (self.loaded_root / 'skills/__pycache__/x.pyc').write_bytes(b'c')
        self.assertEqual(release_manifest(self.loaded_root), self.manifest)
        self.assertIn('plugin.json', self.manifest['files'])
        self.assertIn(EDITED, self.manifest['files'])

    def test_one_edited_file_is_named(self):
        with (self.installed_root / EDITED).open('a', encoding='utf-8') as handle:
            handle.write('\n# edited\n')
        explanation = self.explain()
        self.assertEqual(explanation['changed'], [EDITED])
        self.assertEqual((explanation['added'], explanation['removed'], explanation['stray_backups']), ([], [], []))
        result = check_release(self.loaded, release_descriptor(self.installed_root), 1,
                               loaded_manifest=self.manifest, installed_root=self.installed_root)
        self.assertEqual(result['reason_code'], 'RELEASE_MISMATCH')
        self.assertEqual(result['mismatch']['changed'], [EDITED])
        self.assertTrue(result['recovery'])

    def test_added_and_removed_files_are_named(self):
        (self.installed_root / 'skills/workflow/extra.md').write_text('new')
        (self.installed_root / 'definitions').rename(self.base / 'moved')
        explanation = self.explain()
        self.assertEqual(explanation['added'], ['skills/workflow/extra.md'])
        self.assertTrue(explanation['removed'])
        self.assertTrue(all(name.startswith('definitions/') for name in explanation['removed']))

    def test_stray_backup_flagged(self):
        for name in ('a.py.orig', 'b.rej', 'c.bak', 'd.py~'):
            (self.installed_root / 'skills/workflow' / name).write_text('stray')
        explanation = self.explain()
        self.assertEqual(explanation['stray_backups'], sorted(
            'skills/workflow/' + name for name in ('a.py.orig', 'b.rej', 'c.bak', 'd.py~')))
        self.assertEqual(len(explanation['added']), 4)

    def test_other_version_cli_names_both_versions_and_matching_root(self):
        plugin = json.loads((self.installed_root / 'plugin.json').read_text())
        plugin['version'] = '99.0.0'
        (self.installed_root / 'plugin.json').write_text(json.dumps(plugin))
        explanation = self.explain(binding_root=str(self.loaded_root))
        self.assertEqual(explanation['version']['loaded'], self.loaded['plugin_version'])
        self.assertEqual(explanation['version']['installed'], '99.0.0')
        self.assertEqual(explanation['matching_package_root'], str(self.loaded_root))
        entry = [e for e in explanation['recovery'] if e.get('package_root')]
        self.assertEqual([e['package_root'] for e in entry], [str(self.loaded_root)])
        self.assertEqual(self.explain()['matching_package_root'], None)

    def test_recovery_entries_use_the_recovery_machinery(self):
        (self.installed_root / EDITED).write_text('# edited')
        explanation = self.explain(binding_root=str(self.loaded_root))
        details = attach('RELEASE_MISMATCH', {'recovery': explanation['recovery']},
                         {'root': '/r', 'binding_id': 'b1', 'revision': '3'})
        self.assertTrue(details['blocker_ids'])
        parser = devflow_run.build_parser()
        kinds = set()
        for entry in details['recovery']:
            try:
                parser.parse_args(entry['argv'])
            except SystemExit:
                self.fail('argv does not parse: ' + repr(entry['argv']))
            kinds.add(entry['kind'])
            self.assertNotIn('<root>', json.dumps(entry['argv']))
        refresh = [e for e in details['recovery'] if '--loaded-release' in e['argv']]
        self.assertEqual(len(refresh), 1)
        self.assertTrue(refresh[0]['inputs']['--file']['refresh'])
        self.assertEqual(kinds, {'command'})

    def test_explanation_never_raises_on_missing_or_unreadable_inputs(self):
        gone = self.base / 'nowhere'
        for loaded_manifest in (None, {}, {'files': 'bad'}, {'files': {'x': 1}}, 'text', self.manifest):
            for root in (gone, self.installed_root, self.base):
                for binding_root in (None, str(gone), 7):
                    for loaded in (self.loaded, {}, None):
                        explanation = explain_mismatch(loaded, loaded_manifest, root, binding_root)
                        for key in ('added', 'removed', 'changed', 'stray_backups', 'version',
                                    'matching_package_root', 'recovery'):
                            self.assertIn(key, explanation)
        (self.installed_root / 'plugin.json').unlink()
        self.assertTrue(self.explain()['recovery'])
        (self.installed_root / EDITED).unlink()
        (self.installed_root / EDITED).mkdir()
        self.assertTrue(self.explain()['recovery'])

    def test_binding_without_manifest_still_reports_fingerprint_mismatch(self):
        (self.installed_root / EDITED).write_text('# edited')
        result = check_release(self.loaded, release_descriptor(self.installed_root), 1, loaded_manifest=None,
                               installed_root=self.installed_root)
        self.assertEqual((result['status'], result['reason_code']), ('block', 'RELEASE_MISMATCH'))
        self.assertEqual(result['mismatch']['changed'], [])
        self.assertTrue(result['mismatch']['manifest_unavailable'])
        self.assertTrue(result['recovery'])
        plain = check_release(self.loaded, release_descriptor(self.installed_root), 1)
        self.assertEqual(plain['reason_code'], 'RELEASE_MISMATCH')

    def test_refresh_rebinds_to_current_install(self):
        project = self.base / 'project'
        project.mkdir()
        subprocess.run(['git', 'init', '-q', str(project)], check=True)
        root = project / '.devflow/control'
        state = host_state(str(project.resolve()))
        old = {**release_descriptor(), 'fingerprint': 'old', 'release_id': 'old'}
        apply_host_event(state, 'attach', attachment(str(project.resolve()), host='claude', release=old,
                                                     release_manifest={'schema_version': 1, 'files': {}}))
        transact(root, 0, 'seed', {'kind': 'fixture', 'payload': state})
        self.assertEqual(check_release(read_state(root)['data']['host_bindings']['b1']['release'],
                                       release_descriptor(), 1)['status'], 'block')
        request = attachment(str(project.resolve()), host='claude', revision=1, refresh=True)
        request.pop('release')
        payload = project / 'attach.json'
        payload.write_text(json.dumps(request))
        loaded = project / 'loaded.json'
        loaded.write_text(json.dumps(release_descriptor()))
        result = subprocess.run([sys.executable, '-B', str(ROOT / 'skills/workflow/scripts/run.py'), 'host',
                                 'attach', '--root', str(root), '--file', str(payload), '--loaded-release',
                                 str(loaded), '--operation-id', 'refresh-1'], capture_output=True, text=True,
                                cwd=project)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        binding = read_state(root)['data']['host_bindings']['b1']
        self.assertEqual(check_release(binding['release'], release_descriptor(), 1)['status'], 'allow')
        self.assertEqual(binding['release_manifest'], release_manifest())

    def test_hook_decision_and_cli_error_carry_blockers_and_filled_recovery(self):
        from workflow_lib.host_completion import _decision
        from workflow_lib.host_hook import _with_recovery
        (self.installed_root / EDITED).write_text('# edited')
        parity = check_release(self.loaded, release_descriptor(self.installed_root), 1,
                               loaded_manifest=self.manifest, installed_root=self.installed_root)
        decision = _decision('block', 'RELEASE_MISMATCH', message=parity['message'], parity=parity,
                             recovery=parity['recovery'])
        out = _with_recovery(decision, {'root': '/r', 'binding_id': 'b1', 'revision': 2})
        self.assertTrue(out['blocker_ids'])
        self.assertIn(EDITED, out['message'])
        self.assertNotIn('<root>', json.dumps(out['recovery']))
        self.assertIn('/r', out['recovery'][0]['argv'])


if __name__ == '__main__':
    unittest.main()
