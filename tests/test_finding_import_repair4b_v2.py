"""REPAIR-4B-v2: root separation before run.py's binding read, and the portable oracle.

R4B-TEST-002: with the global --binding-id/--binding-revision options, run.py reads the
control root to validate the binding before the command runs. An import whose source is
the destination, an alias of it, or a directory nested in or containing it must be
refused with FINDING_IMPORT_BLOCKED before that read, so the source is never locked,
opened for write, connected to or given a new file. Binding validation still applies
to an import from a distinct root.

R4B-TEST-003: the portable SourceOracle (tests/test_finding_import_repair4_c1.py) must
detect a planted lock, write, sidecar and sqlite connection on every platform.
"""
import contextlib
import contextvars
import io
import json
import os
from pathlib import Path
import shutil
import sqlite3
import sys
import tempfile
import unittest
from unittest import mock
from urllib.parse import quote

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/workflow/scripts'))
sys.path.insert(0, str(ROOT / 'tests'))
from workflow_lib import sqlite_store, store  # noqa: E402
from workflow_lib.finding_closure import finding_hash  # noqa: E402
import test_finding_import_repair4 as locked  # noqa: E402
from test_finding_import_repair4_c1 import SourceOracle  # noqa: E402
import run as entry  # noqa: E402


class BindingOrderTests(unittest.TestCase):
    seeded = locked.FindingImportTests.seeded
    cli = locked.FindingImportTests.cli
    dispatch = locked.FindingImportTests.dispatch
    run_state = locked.FindingImportTests.run_state
    source = locked.FindingImportTests.source
    destination = locked.FindingImportTests.destination
    binding = locked.FindingImportTests.binding

    def main(self, *argv):
        """Run the actual run.py entry point in this process so the oracle can observe it."""
        buffer = io.BytesIO()
        stream = io.TextIOWrapper(buffer, encoding='utf-8')
        with mock.patch.object(sys, 'stdout', stream):
            try:
                code = contextvars.copy_context().run(entry.main, list(argv))  # binding context stays inside the call
            except SystemExit as exc:  # Uniform: an argument the CLI refuses is a failed call, never an error.
                return (exc.code if isinstance(exc.code, int) else 2), {'error': 'CLI_ARGUMENTS_REJECTED'}
        stream.flush()
        lines = buffer.getvalue().decode('utf-8').strip().splitlines()
        return code, (json.loads(lines[-1]) if lines else None)

    def bound_import(self, destination, path, operation, binding_id, binding, root_text=None, bound=True, source_option=None):
        flags = ('--binding-id', binding_id, '--binding-revision', str(binding['revision'])) if bound else ()
        if source_option is None:
            source_option = json.loads(Path(path).read_text())['record']['source_root']  # Read before the call, by the test.
        return self.main(*flags, 'enforcement', 'import-finding', '--root', root_text or str(destination), '--input', str(path),
                         '--source-root', source_option, '--operation-id', operation)

    def implementer_binding(self, root):
        """Test fixture only: attach an implementer binding (the fixture's reviewer binding re-roled for the run's implementer)."""
        state = store.read_state(root)
        bindings = state['data']['host_bindings']
        reviewer = next(iter(bindings.values()))
        implementer = {k: v for k, v in reviewer.items() if k not in {'package_hash', 'perspective'}}
        implementer.update(binding_id='implementer', role='implementer', session_id='implementer-session',
                           actor_id=state['data']['runs']['run']['actors']['implementer'])
        store.transact(root, state['version'], 'implementer-binding-fixture',
                       {'kind': 'fixture', 'payload': {'host_bindings': {**bindings, 'implementer': implementer}}})
        return 'implementer', implementer

    def overlapping(self, destination, source_root):
        state = store.read_state(destination)
        finding = state['data']['runs']['run']['unresolved_findings'][0]
        return {'source_root': str(source_root), 'source_run_id': 'run', 'source_journal_head': state['version'],
                'finding_id': finding['id'], 'finding_hash': finding_hash(finding), 'severity': finding['severity']}

    def refused_untouched(self, destination, source_root, operation, root_text=None, input_dir=None, bound=True, source_option=None):
        record = self.overlapping(destination, source_root)
        files, version = locked.tree(destination), store.read_state(destination)['version']
        binding_id, binding = next(iter(store.read_state(destination)['data']['host_bindings'].items()))
        inputs = input_dir or Path(tempfile.mkdtemp(prefix='import-input-'))  # Default: outside both roots.
        if input_dir is None:
            self.addCleanup(shutil.rmtree, inputs, True)
        path = inputs / (operation + '.json')
        path.write_text(json.dumps({'run_id': 'run', 'record': record}))
        files = locked.tree(destination)
        source_option = str(source_root) if source_option is None else source_option
        with SourceOracle(destination, reads=True) as target, SourceOracle(source_root, reads=True) as oracle:
            code, value = self.bound_import(destination, path, operation, binding_id, binding, root_text, bound, source_option)
        self.assertEqual(code, 2, value)
        self.assertEqual((value or {}).get('error'), 'FINDING_IMPORT_BLOCKED', value)
        self.assertEqual(oracle.locks, [], 'The overlapping source must not be locked by the binding read.')
        self.assertEqual(oracle.writes, [], 'The overlapping source must not be opened for write.')
        self.assertEqual(oracle.connects, [], 'The overlapping source must not be connected to before the refusal.')
        self.assertEqual(oracle.appeared, set(), 'No new lock, sidecar or metrics file may appear in the source.')
        self.assertEqual(oracle.reads, [], 'The overlapping source must not be opened or store-read before the refusal.')
        self.assertEqual(target.locks, [], 'The destination must not be locked before the refusal.')
        self.assertEqual(target.writes, [], 'The destination must not be opened for write before the refusal.')
        self.assertEqual(target.connects, [], 'The destination database must not be connected to before the refusal.')
        self.assertEqual(target.reads, [], 'The destination must not be opened or store-read before the refusal.')
        self.assertEqual(target.appeared, set(), 'No new file may appear in the destination.')
        self.assertEqual(locked.tree(destination), files)
        self.assertEqual(store.read_state(destination)['version'], version)

    def overlapping_root(self, name):
        root, *_ = self.seeded(name, findings=[{**locked.FINDING, 'status': 'open'}])
        return root

    def test_identical_root_refused_before_binding_read(self):
        destination = self.overlapping_root('identical-root')
        self.refused_untouched(destination, destination, 'identical-import')
        home = {'HOME': str(destination.parent), 'USERPROFILE': str(destination.parent)}
        for label, bound in (('tilde-bound', True), ('tilde-unbound', False)):  # A literal ~ root names the same directory.
            scratch = Path(tempfile.mkdtemp(prefix='tilde-cwd-'))  # An unexpanded ~ would land here, never in the repository.
            self.addCleanup(shutil.rmtree, scratch, True)
            with self.subTest(root=label), mock.patch.dict(os.environ, home), contextlib.chdir(scratch):
                self.refused_untouched(destination, destination, label + '-import', root_text='~/' + destination.name, bound=bound)
        with self.subTest(input='inside-destination'):  # The request file itself lies in the overlapping root.
            self.refused_untouched(destination, destination, 'input-in-destination-import', input_dir=destination)

    def test_alias_root_refused_before_binding_read(self):
        destination = self.overlapping_root('aliased-root')
        alias = destination.parent / 'alias-of-destination'
        alias.symlink_to(destination, target_is_directory=True)
        self.refused_untouched(destination, alias, 'alias-import')
        probe = destination.parent / 'Case-Probe'
        probe.mkdir()
        insensitive = (destination.parent / 'cASE-pROBE').is_dir()  # The filesystem's actual behaviour, detected at runtime.
        variants = {'case-root': destination.parent / destination.name.swapcase(),
                    'case-ancestor': destination.parent.parent / destination.parent.name.swapcase() / destination.name}
        for label, variant in variants.items():
            with self.subTest(case=label, insensitive=insensitive):
                if insensitive:  # Another spelling of the same directory: refused before any access.
                    self.refused_untouched(destination, variant, label + '-import')
                else:  # A genuinely distinct directory: not refused as overlapping.
                    variant.mkdir(parents=True)
                    sqlite_store.initialize_store(variant)
                    store.transact(variant, 0, label + '-fixture', {'kind': 'fixture', 'payload': store.read_state(destination)['data']})
                    binding_id, binding = next(iter(store.read_state(destination)['data']['host_bindings'].items()))
                    path = destination.parent / (label + '.json')
                    path.write_text(json.dumps({'run_id': 'run', 'record': self.overlapping(destination, variant)}))
                    code, value = self.bound_import(destination, path, label + '-import', binding_id, binding)
                    self.assertNotEqual((value or {}).get('error'), 'FINDING_IMPORT_BLOCKED', value)

    def test_nested_or_parent_root_refused_before_binding_read(self):
        destination = self.overlapping_root('overlap-root')
        nested = destination / 'nested-source'
        nested.mkdir()
        for name, source_root in (('nested', nested), ('parent', destination.parent)):
            with self.subTest(root=name):
                self.refused_untouched(destination, source_root, name + '-import')
        with self.subTest(input='inside-nested-source'):  # The request file lies in the source nested in the destination.
            self.refused_untouched(destination, nested, 'input-in-nested-source-import', input_dir=nested)
        with self.subTest(input='inside-parent-source'):  # Outside the destination but inside the parent source: never opened.
            self.refused_untouched(destination, destination.parent, 'input-in-parent-source-import', input_dir=destination.parent)
        elsewhere = Path(tempfile.mkdtemp(prefix='other-source-'))
        self.addCleanup(shutil.rmtree, elsewhere, True)
        with self.subTest(source_option='differs-from-record'):  # --source-root must equal record.source_root exactly.
            self.refused_untouched(destination, nested, 'source-option-mismatch-import', source_option=str(elsewhere))

    def test_binding_still_validated_for_distinct_roots(self):
        source = self.source()
        destination, *_ = self.destination()
        binding = self.binding(source)
        path = destination.parent / 'stale-binding.json'
        path.write_text(json.dumps({'run_id': 'run', 'record': binding}))
        version = store.read_state(destination)['version']
        bindings = store.read_state(destination)['data']['host_bindings']
        binding_id, current = next(iter(bindings.items()))
        for name, args in (('unknown', ('no-such-binding', '1')), ('stale-revision', (binding_id, str(current['revision'] + 1)))):
            with self.subTest(binding=name):
                code, value = self.main('--binding-id', args[0], '--binding-revision', args[1], 'enforcement', 'import-finding',
                                        '--root', str(destination), '--input', str(path), '--source-root', binding['source_root'],
                                        '--operation-id', 'stale-' + name)
                self.assertEqual(code, 2, value)
                self.assertEqual((value or {}).get('error'), 'STALE_BINDING', value)
                self.assertEqual(store.read_state(destination)['version'], version)
                self.assertEqual(self.run_state(destination).get('unresolved_findings', []), [])
        inputs = Path(tempfile.mkdtemp(prefix='import-input-'))
        self.addCleanup(shutil.rmtree, inputs, True)
        request = inputs / 'request.json'
        request.write_text(json.dumps({'run_id': 'run', 'record': binding}))
        bystander = Path(tempfile.mkdtemp(prefix='distinct-option-root-'))  # Distinct from both roots and from the record.
        self.addCleanup(shutil.rmtree, bystander, True)
        with self.subTest(source_option='differs-from-record-distinct'):  # Distinct roots: the mismatch alone refuses.
            with SourceOracle(destination, reads=True) as target, SourceOracle(source, reads=True) as oracle, \
                    SourceOracle(bystander, reads=True) as named:
                code, value = self.main('--binding-id', binding_id, '--binding-revision', str(current['revision']), 'enforcement',
                                        'import-finding', '--root', str(destination), '--input', str(request),
                                        '--source-root', str(bystander), '--operation-id', 'source-option-mismatch-distinct')
            self.assertEqual(code, 2, value)
            self.assertEqual((value or {}).get('error'), 'FINDING_IMPORT_BLOCKED', value)
            for watched, label in ((target, 'destination'), (oracle, 'bound source'), (named, '--source-root directory')):
                self.assertEqual((watched.locks, watched.writes, watched.connects, watched.reads), ([], [], [], []),
                                 'The ' + label + ' must not be read, locked or connected to before the refusal.')
            self.assertEqual(store.read_state(destination)['version'], version)
        for label, folder in (('inside-destination', destination), ('inside-source', source)):
            with self.subTest(input=label + '-distinct'):  # Distinct roots: a request file inside either root is never opened.
                placed = folder / ('request-' + label + '.json')
                placed.write_text(json.dumps({'run_id': 'run', 'record': binding}))
                self.addCleanup(placed.unlink, True)
                with SourceOracle(destination, reads=True) as target, SourceOracle(source, reads=True) as oracle:
                    code, value = self.main('--binding-id', binding_id, '--binding-revision', str(current['revision']), 'enforcement',
                                            'import-finding', '--root', str(destination), '--input', str(placed),
                                            '--source-root', binding['source_root'], '--operation-id', 'input-' + label + '-distinct')
                placed.unlink()
                self.assertEqual(code, 2, value)
                self.assertEqual((value or {}).get('error'), 'FINDING_IMPORT_BLOCKED', value)
                self.assertEqual(target.reads, [], 'A request file inside the destination must not be opened.')
                self.assertEqual(oracle.reads, [], 'A request file inside the source must not be opened.')
                self.assertEqual((target.locks, oracle.locks, oracle.connects), ([], [], []))
                self.assertEqual(store.read_state(destination)['version'], version)
        with self.subTest(source_root='required'):  # Without --source-root nothing is imported.
            code, value = self.main('--binding-id', binding_id, '--binding-revision', str(current['revision']), 'enforcement',
                                    'import-finding', '--root', str(destination), '--input', str(request),
                                    '--operation-id', 'missing-source-root')
            self.assertEqual(code, 2, value)
            self.assertEqual(store.read_state(destination)['version'], version)
        with self.subTest(request='read-once-and-used-as-checked'):  # A request swapped after the check is never used.
            from commands import enforcement as command_enforcement
            real = command_enforcement.import_root_preflight
            swapped = {'run_id': 'run', 'record': {**binding, 'source_root': str(destination)}}

            def preflight_then_swap(parsed):
                checked = real(parsed)
                request.write_text(json.dumps(swapped))
                return checked
            with mock.patch.object(command_enforcement, 'import_root_preflight', preflight_then_swap), \
                    SourceOracle(inputs, reads=True) as reads:
                code, value = self.main('enforcement', 'import-finding', '--root', str(destination), '--input', str(request),
                                        '--source-root', binding['source_root'], '--operation-id', 'checked-request')
            self.assertEqual(code, 0, value)
            self.assertEqual([os.path.realpath(row[1]) for row in reads.reads if row[0] == 'open'], [os.path.realpath(request)],
                             'The request file must be read exactly once, before the binding read.')
            imported = next(f for f in self.run_state(destination)['unresolved_findings'] if f['id'] == 'F-IMPORT')
            self.assertEqual(imported['import_binding'], binding)
        with self.subTest(destination='tilde-binding-read'):  # ~ is expanded and assigned before the binding read.
            other, *_ = self.destination()
            other_id, other_binding = next(iter(store.read_state(other)['data']['host_bindings'].items()))
            cwd = Path(tempfile.mkdtemp(prefix='tilde-cwd-'))
            self.addCleanup(shutil.rmtree, cwd, True)
            decoy = cwd / '~' / other.name  # Where an unexpanded ~/<name> would land: the import source itself.
            shutil.copytree(source, decoy)
            decoy_binding = self.binding(decoy)
            path = inputs / 'tilde.json'
            path.write_text(json.dumps({'run_id': 'run', 'record': decoy_binding}))
            home = {'HOME': str(other.parent), 'USERPROFILE': str(other.parent)}
            with mock.patch.dict(os.environ, home), contextlib.chdir(cwd), SourceOracle(decoy) as oracle:
                code, value = self.main('--binding-id', other_id, '--binding-revision', str(other_binding['revision']),
                                        'enforcement', 'import-finding', '--root', '~/' + other.name, '--input', str(path),
                                        '--source-root', decoy_binding['source_root'], '--operation-id', 'tilde-destination')
            self.assertEqual(oracle.locks, [], 'The source at the literal ~ path must never be locked by the binding read.')
            self.assertEqual(oracle.writes, [], 'The source must not be opened for write.')
            for database, uri in oracle.connect_calls:
                self.assertTrue(SourceOracle.read_only_immutable(database, uri), database)
            # The fixture's only binding is a reviewer binding: validated against the real destination, it cannot mutate.
            self.assertEqual((value or {}).get('error'), 'HOST_CONFLICT', value)
            self.assertEqual(self.run_state(other).get('unresolved_findings', []), [])
        with self.subTest(destination='tilde-permitted-import'):  # A literal ~ destination with a valid implementer binding.
            target, *_ = self.destination()
            implementer_id, implementer = self.implementer_binding(target)
            cwd = Path(tempfile.mkdtemp(prefix='tilde-cwd-'))
            self.addCleanup(shutil.rmtree, cwd, True)
            decoy = cwd / '~' / target.name  # The source sits where an unexpanded ~/<name> would land.
            shutil.copytree(source, decoy)
            decoy_binding = self.binding(decoy)
            path = inputs / 'tilde-permitted.json'
            path.write_text(json.dumps({'run_id': 'run', 'record': decoy_binding}))
            version = store.read_state(target)['version']
            home = {'HOME': str(target.parent), 'USERPROFILE': str(target.parent)}
            with mock.patch.dict(os.environ, home), contextlib.chdir(cwd), SourceOracle(decoy) as oracle:
                code, value = self.main('--binding-id', implementer_id, '--binding-revision', str(implementer['revision']),
                                        'enforcement', 'import-finding', '--root', '~/' + target.name, '--input', str(path),
                                        '--source-root', decoy_binding['source_root'], '--operation-id', 'tilde-permitted')
            self.assertEqual(oracle.locks, [], 'The source at the literal ~ path must never be locked by the binding read.')
            self.assertEqual(oracle.writes, [], 'The source must not be opened for write.')
            self.assertEqual(oracle.appeared, set(), 'No file may appear in the source.')
            self.assertTrue(oracle.connects, 'The source is read once, read-only, by the import itself.')
            for database, uri in oracle.connect_calls:
                self.assertTrue(SourceOracle.read_only_immutable(database, uri), database)
            self.assertEqual(code, 0, value)
            self.assertGreater(store.read_state(target)['version'], version)
            imported = next(f for f in self.run_state(target)['unresolved_findings'] if f['id'] == 'F-IMPORT')
            self.assertEqual(imported['status'], 'open')
            self.assertEqual(imported['import_binding'], decoy_binding)
        with self.subTest(input='literal-tilde-with-cwd-in-source'):  # --input is resolved once; only that path is opened.
            target, *_ = self.destination()
            home = Path(tempfile.mkdtemp(prefix='tilde-home-'))
            self.addCleanup(shutil.rmtree, home, True)
            (home / 'import.json').write_text(json.dumps({'run_id': 'run', 'record': binding}))
            planted = source / '~' / 'import.json'  # Where an unexpanded ~/import.json would land: inside the source.
            planted.parent.mkdir()
            planted.write_text(json.dumps({'run_id': 'run', 'record': {**binding, 'severity': 'minor'}}))
            self.addCleanup(shutil.rmtree, planted.parent, True)
            env = {'HOME': str(home), 'USERPROFILE': str(home)}
            with mock.patch.dict(os.environ, env), contextlib.chdir(source), SourceOracle(source, reads=True) as oracle:
                code, value = self.main('enforcement', 'import-finding', '--root', str(target), '--input', '~/import.json',
                                        '--source-root', binding['source_root'], '--operation-id', 'tilde-input')
            opened = [os.path.realpath(row[1] if os.path.isabs(row[1]) else os.path.join(source, row[1]))  # cwd was the source
                      for row in oracle.reads if row[0] in ('open', 'os.open')]
            self.assertNotIn(os.path.realpath(planted), opened, 'The literal ~ request inside the source must never be opened.')
            self.assertEqual(code, 0, value)
            imported = next(f for f in self.run_state(target)['unresolved_findings'] if f['id'] == 'F-IMPORT')
            self.assertEqual(imported['import_binding'], binding)


class PortableOracleTests(unittest.TestCase):
    seeded = locked.FindingImportTests.seeded

    def test_oracle_detects_planted_source_lock_write_sidecar_and_connect(self):
        source, *_ = self.seeded('oracle-source')
        bystander, *_ = self.seeded('oracle-bystander')
        alias = source.parent / 'oracle-alias'
        alias.symlink_to(source, target_is_directory=True)
        database = Path('store-v2') / 'control.sqlite3'
        for label, spelling in (('literal', str(source)), ('resolved', os.path.realpath(source)), ('alias', str(alias))):
            with self.subTest(spelling=label):
                with SourceOracle(source) as oracle:
                    with store._exclusive(Path(spelling)):
                        pass
                    planted = Path(spelling) / 'store-v2' / ('planted-' + label + '.txt')
                    with open(planted, 'a', encoding='utf-8') as handle:
                        handle.write('x')
                    sqlite3.connect(str(Path(spelling) / database)).close()
                    with store._exclusive(bystander):
                        pass
                    sqlite3.connect(str(bystander / database)).close()
                planted.unlink()
                self.assertTrue(any(kind == '_exclusive' for kind, _ in oracle.locks), oracle.locks)
                self.assertTrue(any(kind == 'exclusive_file' for kind, _ in oracle.locks), oracle.locks)
                self.assertTrue(any(str(row[0]).endswith('planted-' + label + '.txt') for row in oracle.writes), oracle.writes)
                self.assertIn(os.path.join('store-v2', 'planted-' + label + '.txt'), oracle.appeared)
                self.assertEqual(len(oracle.connects), 1, oracle.connects)
                self.assertFalse(any(os.path.realpath(path).startswith(os.path.realpath(bystander))
                                     for _, path in oracle.locks), 'Activity outside the source must not be recorded.')
        # Every SQLite file: URI spelling of the source database resolves to it: a writable connect is caught.
        absolute = Path(os.path.realpath(source)).as_posix() + '/store-v2/control.sqlite3'
        lead = '' if absolute.startswith('/') else '/'  # Windows drive paths take a leading slash after an authority.
        forms = {'empty-authority': 'file://' + lead + absolute, 'localhost': 'file://localhost' + lead + absolute,
                 'single-slash': 'file:' + lead + absolute,
                 'percent-encoded': 'file://localhost' + lead + quote(absolute)}
        if lead:
            forms['drive-without-slash'] = 'file:' + absolute
        for label, uri in forms.items():
            with self.subTest(uri=label):
                with SourceOracle(source) as oracle:
                    sqlite3.connect(uri + '?mode=rw', uri=True).close()
                    sqlite3.connect(bystander.as_uri() + '/store-v2/control.sqlite3?mode=rw', uri=True).close()
                self.assertEqual(oracle.connects, [uri + '?mode=rw'], 'A writable connect through ' + label + ' must be caught.')
        # The actual SQLite query decides: misleading values, duplicates, conflicts and non-URI calls are unsafe.
        base = Path(os.path.realpath(source)).as_uri() + '/store-v2/control.sqlite3'
        self.assertTrue(SourceOracle.read_only_immutable(base + '?mode=ro&immutable=1', True))
        self.assertFalse(SourceOracle.read_only_immutable(base + '?mode=ro&immutable=1', False))
        for label, query in (('misleading-values', 'mode=rw&immutable=0&x=mode=ro&y=immutable=1'),
                             ('duplicate-mode', 'mode=ro&mode=rw&immutable=1'), ('duplicate-immutable', 'mode=ro&immutable=1&immutable=0'),
                             ('conflicting-mode', 'mode=rw&immutable=1'), ('missing-immutable', 'mode=ro'), ('blank-mode', 'mode=&immutable=1')):
            with self.subTest(query=label):
                with SourceOracle(source) as oracle:
                    try:
                        sqlite3.connect(base + '?' + query, uri=True).close()
                    except sqlite3.Error:
                        pass  # SQLite may reject the options; the attempt is still a source connection.
                self.assertEqual([database for database, _ in oracle.connect_calls], [base + '?' + query])
                self.assertFalse(SourceOracle.read_only_immutable(*oracle.connect_calls[0]), 'Unsafe connection accepted: ' + label)
        with SourceOracle(source, reads=True) as oracle:
            with open(Path(source) / 'store-v2' / 'control.sqlite3', 'rb') as handle:
                handle.read(16)
            store.read_state(source)
            with open(bystander / 'store-v2' / 'control.sqlite3', 'rb') as handle:
                handle.read(16)
        self.assertTrue(any(row[0] == 'open' for row in oracle.reads), oracle.reads)
        self.assertTrue(any(row[0] == 'store' for row in oracle.reads), oracle.reads)
        self.assertFalse(any(os.path.realpath(row[2] if row[0] == 'store' else row[1]).startswith(os.path.realpath(bystander))
                             for row in oracle.reads), 'Reads outside the source must not be recorded.')


if __name__ == '__main__':
    unittest.main()
