import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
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
        self.assertEqual(kinds, {'human-decision', 'command'})
        self.assertEqual({e['decision'] for e in details['recovery'] if 'decision' in e},
                         {'restore-release-files', 'release-refresh-approval'})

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

    # -- fix round 1 ---------------------------------------------------------------------------------------------

    def bump_version(self, version='99.0.0'):
        plugin = json.loads((self.installed_root / 'plugin.json').read_text())
        plugin['version'] = version
        (self.installed_root / 'plugin.json').write_text(json.dumps(plugin))

    def run_cli(self, project, root, request, loaded, operation):
        payload = project / (operation + '-attach.json')
        payload.write_text(json.dumps(request))
        loaded_file = project / (operation + '-loaded.json')
        loaded_file.write_text(json.dumps(loaded))
        result = subprocess.run([sys.executable, '-B', str(ROOT / 'skills/workflow/scripts/run.py'), 'host', 'attach',
                                 '--root', str(root), '--file', str(payload), '--loaded-release', str(loaded_file),
                                 '--operation-id', operation], capture_output=True, text=True, cwd=project)
        return result

    def seeded_project(self, **release):
        project = self.base / 'project'
        project.mkdir()
        subprocess.run(['git', 'init', '-q', str(project)], check=True)
        root = project / '.devflow/control'
        state = host_state(str(project.resolve()))
        old = {**release_descriptor(), **release}
        apply_host_event(state, 'attach', attachment(str(project.resolve()), host='claude', release=old))
        transact(root, 0, 'seed', {'kind': 'fixture', 'payload': state})
        return project, root

    def assert_explained(self, details, *, not_in_message=()):
        self.assertTrue(details.get('recovery'), details)
        self.assertTrue(details.get('mismatch'), details)
        for text in not_in_message:
            self.assertNotIn(text, details['message'])

    def test_repair_runtime_preflight_explains_the_mismatch(self):
        from workflow_lib.repair_runtime import _preflight_worker
        state = host_state('/tmp/project')
        old = {**release_descriptor(), 'fingerprint': 'old', 'release_id': 'old'}
        binding = apply_host_event(state, 'attach', attachment(host='claude', release=old))
        result = _preflight_worker(self.base, state, binding)
        self.assertEqual(result['reason_code'], 'RELEASE_MISMATCH')
        self.assert_explained(result)
        self.assertIn('message', result)

    def test_resume_sites_explain_the_mismatch(self):
        from workflow_lib.store import WorkflowError
        state = host_state('/tmp/project')
        first = apply_host_event(state, 'attach', attachment(host='claude'))
        apply_host_event(state, 'detach', {'binding_id': 'b1', 'revision': 1})
        other = {**release_descriptor(), 'host_protocol_version': 2}
        with self.assertRaises(WorkflowError) as caught:
            apply_host_event(state, 'attach', attachment(host='claude', release=other, resume=True, revision=2))
        self.assertEqual(caught.exception.code, 'RELEASE_MISMATCH')
        self.assert_explained(caught.exception.details)
        newer = {**release_descriptor(), 'fingerprint': 'newer', 'release_id': 'newer'}
        with self.assertRaises(WorkflowError) as caught:
            apply_host_event(state, 'attach', attachment(host='claude', binding_id='b2', session_id='s2',
                                                         actor_id='a2', release=newer))
        self.assertEqual(caught.exception.code, 'RELEASE_MISMATCH')
        self.assertIn('last owner release', caught.exception.message)
        self.assert_explained(caught.exception.details)
        self.assertEqual(first['revision'], 1)

    def test_handoff_and_attach_compare_descriptors_without_the_manifest_line(self):
        other = {**self.loaded, 'fingerprint': 'f' * 64, 'release_id': 'f' * 64}
        for mode in ('handoff', 'attach', 'resume'):
            result = check_release(self.loaded, other, 1, mode=mode)
            self.assertEqual(result['reason_code'], 'RELEASE_MISMATCH')
            self.assert_explained(result, not_in_message=('manifest', 'refresh the attachment'))
            self.assertEqual(result['mismatch']['compared'], 'descriptors')
            self.assertNotIn('refresh', json.dumps(result['recovery']))

    def test_attach_cli_mismatch_explains_without_refresh_advice(self):
        project, root = self.seeded_project()
        request = attachment(str(project.resolve()), host='claude', binding_id='b2', session_id='s2', actor_id='a2')
        request.pop('release')
        loaded = {**release_descriptor(), 'fingerprint': 'stale', 'release_id': 'stale'}
        result = self.run_cli(project, root, request, loaded, 'stale-attach')
        self.assertNotEqual(result.returncode, 0)
        body = json.loads(result.stdout)
        self.assertEqual(body['error'], 'RELEASE_MISMATCH')
        self.assert_explained(body, not_in_message=('manifest', 'refresh the attachment'))
        self.assertEqual(body['recovery'][0]['argv'], ['version'])
        self.assertTrue(body['blocker_ids'])

    def test_installed_version_comes_from_the_installed_descriptor(self):
        explanation = explain_mismatch(self.loaded, self.manifest, self.installed_root, None,
                                       installed={'plugin_version': '7.7.7'})
        self.assertEqual(explanation['version']['installed'], '7.7.7')
        self.assertEqual(self.explain()['version']['installed'], self.loaded['plugin_version'])

    def test_restore_entry_is_a_human_decision_with_the_file_list_ordered_after_the_matching_cli(self):
        self.bump_version()
        (self.installed_root / EDITED).write_text('# edited')
        (self.installed_root / 'skills/workflow/a.orig').write_text('stray')
        explanation = self.explain(binding_root=str(self.loaded_root))
        decisions = [e for e in explanation['recovery'] if e.get('decision') == 'restore-release-files']
        self.assertEqual(len(decisions), 1)
        entry = decisions[0]
        self.assertEqual(entry['kind'], 'human-decision')
        self.assertIn(EDITED, entry['files']['changed'])
        self.assertEqual(entry['files']['stray_backups'], ['skills/workflow/a.orig'])
        self.assertEqual(entry['argv'][:2], ['host', 'brief'])
        order = [e.get('package_root') or e.get('decision') for e in explanation['recovery']]
        self.assertLess(order.index(str(self.loaded_root)), order.index('restore-release-files'))
        filled = attach('RELEASE_MISMATCH', {'recovery': explanation['recovery']},
                        {'root': '/r', 'binding_id': 'b1', 'revision': 1, 'argv': ['host', 'check', '--root', '/r']})
        restore = [e for e in filled['recovery'] if e.get('decision') == 'restore-release-files'][0]
        self.assertEqual(restore['then'], ['host', 'check', '--root', '/r'])

    def test_restore_entry_caps_the_list_and_counts_the_rest(self):
        for n in range(40):
            (self.installed_root / f'skills/workflow/s{n}.bak').write_text('stray')
        entry = [e for e in self.explain()['recovery'] if e.get('decision') == 'restore-release-files'][0]
        self.assertEqual(len(entry['files']['added']), 25)
        self.assertEqual(entry['omitted'], 30)

    def test_in_place_edit_refresh_needs_approval_and_an_upgrade_does_not(self):
        (self.installed_root / EDITED).write_text('# edited')
        refresh = [e for e in self.explain()['recovery'] if '--loaded-release' in e['argv']]
        self.assertEqual([e['kind'] for e in refresh], ['human-decision'])
        self.assertEqual(refresh[0]['decision'], 'release-refresh-approval')
        self.assertIn(EDITED, refresh[0]['files']['changed'])
        self.assertIn('baseline', refresh[0]['note'])
        self.assertTrue(refresh[0]['inputs']['--file']['refresh'])
        self.bump_version()
        (self.installed_root / EDITED).write_bytes((self.loaded_root / EDITED).read_bytes())
        refresh = [e for e in self.explain()['recovery'] if '--loaded-release' in e['argv']]
        self.assertEqual([e['kind'] for e in refresh], ['command'])

    def test_refresh_requires_the_same_plugin_and_protocol(self):
        for field, value in (('plugin', 'other-plugin'), ('host_protocol_version', 2)):
            with self.subTest(field=field):
                self.setUp()
                project, root = self.seeded_project(**{field: value})
                before = read_state(root)['version']
                request = attachment(str(project.resolve()), host='claude', revision=1, refresh=True)
                request.pop('release')
                result = self.run_cli(project, root, request, release_descriptor(), 'refresh-bad')
                self.assertNotEqual(result.returncode, 0, result.stdout)
                body = json.loads(result.stdout)
                self.assertEqual(body['error'], 'RELEASE_MISMATCH')
                self.assertIn('fresh', json.dumps(body['recovery']))
                self.assertEqual(body['recovery'][0]['argv'][:2], ['host', 'attach'])
                self.assertEqual(read_state(root)['version'], before)
                self.addCleanup(lambda: None)
                shutil.rmtree(project)

    def test_full_tree_hashes_are_limited_on_a_mismatch(self):
        self.bump_version()
        with mock.patch('workflow_lib.releases.release_descriptor', wraps=release_descriptor) as described, \
                mock.patch('workflow_lib.releases.release_manifest', wraps=release_manifest) as manifest:
            explain_mismatch(self.loaded, self.manifest, self.installed_root, str(self.installed_root))
            self.assertEqual(described.call_count, 0)
            self.assertEqual(manifest.call_count, 1)
        other = copy_package(self.base / 'other-version')
        plugin = json.loads((other / 'plugin.json').read_text())
        plugin['version'] = '5.5.5'
        (other / 'plugin.json').write_text(json.dumps(plugin))
        with mock.patch('workflow_lib.releases.release_descriptor', wraps=release_descriptor) as described:
            self.assertIsNone(explain_mismatch(self.loaded, self.manifest, self.installed_root,
                                               str(other))['matching_package_root'])
            self.assertEqual(described.call_count, 0)

    def test_run_repair_refusal_carries_the_explanation_and_a_filled_recovery(self):
        from workflow_lib.repair_runtime import run_repair
        root = self.base / 'control'
        run = {'id': 'r', 'status': 'active', 'actors': {'implementer': 'worker'}, 'plan': {'work_items': []},
               'items': {}, 'required_hardening_gates': ['security'], 'hardening_config_hash': 'cfg',
               'hardening_proofs': {'security': {'passed': False, 'config_hash': 'cfg'}},
               'unresolved_findings': [], 'repair_cycles': [],
               'repair_policy': {'enabled': True, 'max_attempts': 3, 'max_elapsed_ms': 100000,
                                 'max_estimated_cost': 10, 'no_progress_window': 2}}
        old = {**release_descriptor(), 'fingerprint': 'old', 'release_id': 'old'}
        binding = {'binding_id': 'b', 'revision': 1, 'run_id': 'r', 'role': 'implementer', 'status': 'active',
                   'actor_id': 'worker', 'release': old, 'release_manifest': {'schema_version': 1, 'files': {}}}
        transact(root, 0, 'fixture', {'kind': 'fixture', 'payload': {'runs': {'r': run},
                                                                    'host_bindings': {'b': binding}}})
        result = run_repair(root, 'r', 'op', 1)
        self.assertEqual((result['status'], result['reason_code']), ('blocked', 'RELEASE_MISMATCH'))
        self.assertIn('Release mismatch', result['message'])
        self.assertTrue(result['mismatch'] and result['blocker_ids'])
        text = json.dumps(result['recovery'])
        self.assertNotIn('<rerun>', text)
        self.assertNotIn('<root>', text)
        self.assertIn(json.dumps(str(root))[1:-1], text)   # the root as it appears in JSON (Windows escapes its backslashes)


if __name__ == '__main__':
    unittest.main()
