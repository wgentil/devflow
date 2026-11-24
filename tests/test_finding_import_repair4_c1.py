"""REPAIR-4B correction round 1: supplemental finding-import regressions.

Closes the gaps reported by R4B-TEST-001/002/003: an imported business question
stays a pending clarification that blocks closure, same/aliased/nested roots are
refused, the source is never locked, opened for write or given sidecar files,
a source changing during the read is refused, an exact retry needs no source,
and replaying the recorded event needs no source access at all.
"""
import argparse
import contextlib
import copy
import io
import json
import os
from pathlib import Path
import sqlite3
import sys
import threading
import unittest
from unittest import mock
from urllib.parse import parse_qsl, unquote

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/workflow/scripts'))
sys.path.insert(0, str(ROOT / 'tests'))
from workflow_lib import sqlite_store, store  # noqa: E402
from workflow_lib.action_policy import subject_decision  # noqa: E402
import test_finding_import_repair4 as locked  # noqa: E402

QUESTION = 'Should values above 100 be rejected or clamped?'
FINDING_Q = {**locked.FINDING, 'id': 'F-QUESTION', 'question': QUESTION}


class SourceOracle:
    """Portable source-untouched oracle for ubuntu, macos and windows (no platform lock module, no skips).

    While active it records, for the source under its literal or resolved path:
    every DevFlow lock (store._exclusive and platform_lock.exclusive_file, wherever
    they were imported), every open for write (builtins/io open by mode, os.open by
    flags, and os.replace/rename/remove/unlink/mkdir/rmdir), every sqlite3.connect
    (plain paths and every SQLite file: URI form), and every file or directory that
    appears under the source tree, even briefly. With reads=True it also records every
    read-only open and every DevFlow store read (connection, read_* and lookup calls).
    """
    WRITE_FLAGS = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_APPEND | os.O_TRUNC
    STORE_READERS = ('connection', 'read_working_state', 'read_state', 'read_quiescent_run', 'read_head_event',
                     'lookup_operation', 'read_current', 'operation_lookup', 'read_command', 'read_operation_context',
                     'read_context_state', 'detect_layout')

    def __init__(self, source, reads=False):
        text = os.fspath(source)
        self.source = Path(text)
        self.spellings = tuple(sorted({os.path.normcase(os.path.abspath(text)), os.path.normcase(os.path.realpath(text))}))
        self.track_reads = reads
        self.locks, self.writes, self.connects, self.reads, self.appeared = [], [], [], [], set()
        self.connect_calls = []  # (database, uri flag) exactly as passed to sqlite3.connect

    @staticmethod
    def uri_path(text):
        """The filesystem path an SQLite file: URI names: file:/p, file:///p, file://localhost/p,
        percent-encoding, and the Windows drive forms file:///C:/p, file://localhost/C:/p, file:/C:/p, file:C:/p."""
        rest = text[5:].split('?', 1)[0].split('#', 1)[0]
        if rest.startswith('//'):
            authority, slash, path = rest[2:].partition('/')
            # SQLite accepts an empty authority or localhost; any other is kept as a UNC-style path.
            rest = slash + path if authority in ('', 'localhost') else '//' + authority + slash + path
        rest = unquote(rest)
        if os.name == 'nt' and len(rest) > 2 and rest[0] == '/' and rest[2] == ':' and rest[1].isalpha():
            rest = rest[1:]
        return rest

    @staticmethod
    def read_only_immutable(database, uri):
        """True only for a connection SQLite interprets as a URI (uri=True and the case-sensitive file:
        scheme) whose actual query has exactly one mode=ro and exactly one immutable=1."""
        if uri is not True or not isinstance(database, str) or not database.startswith('file:'):
            return False
        pairs = parse_qsl(database[5:].split('#', 1)[0].partition('?')[2], keep_blank_values=True)
        return ([value for key, value in pairs if key == 'mode'] == ['ro']
                and [value for key, value in pairs if key == 'immutable'] == ['1'])

    def under(self, target):
        if isinstance(target, int) or not isinstance(target, (str, bytes, os.PathLike)):
            return False
        text = os.fsdecode(os.fspath(target))
        if text.startswith('file:'):  # SQLite's URI scheme is case-sensitive; FILE:... is an ordinary file name.
            text = self.uri_path(text)
        if not text:
            return False
        candidates = {os.path.normcase(os.path.abspath(text)), os.path.normcase(os.path.realpath(text))}
        return any(c == s or c.startswith(s.rstrip(os.sep) + os.sep) for c in candidates for s in self.spellings)

    def _listing(self):
        found = set()
        for spelling in self.spellings:
            for top, dirs, names in os.walk(spelling):
                found.update(os.path.relpath(os.path.join(top, n), spelling) for n in dirs + names)
        return found

    def _watch(self):
        while not self._stop.is_set():
            try:
                self.appeared.update(self._listing() - self._before)
            except OSError:
                pass

    def __enter__(self):
        from workflow_lib import platform_lock
        self._before = self._listing()
        stack = self._stack = contextlib.ExitStack()
        real_exclusive, real_file = store._exclusive, platform_lock.exclusive_file

        def exclusive(root, *args, **kwargs):
            if self.under(root):
                self.locks.append(('_exclusive', os.fsdecode(os.fspath(root))))
            return real_exclusive(root, *args, **kwargs)

        def exclusive_file(handle, *args, **kwargs):
            name = getattr(handle, 'name', None)
            if self.under(name):
                self.locks.append(('exclusive_file', os.fsdecode(os.fspath(name))))
            return real_file(handle, *args, **kwargs)
        for module in [m for n, m in list(sys.modules.items()) if n == 'run' or n.split('.')[0] in {'workflow_lib', 'commands'}]:
            for name, real, wrapper in (('_exclusive', real_exclusive, exclusive), ('exclusive_file', real_file, exclusive_file)):
                if getattr(module, name, None) is real:
                    stack.enter_context(mock.patch.object(module, name, wrapper))

        def opener(real):
            def wrapped(file, *args, **kwargs):
                mode = kwargs.get('mode', args[0] if args else 'r')
                if isinstance(mode, str) and any(ch in mode for ch in 'wax+') and self.under(file):
                    self.writes.append((os.fsdecode(os.fspath(file)), mode))
                elif self.track_reads and self.under(file):
                    self.reads.append(('open', os.fsdecode(os.fspath(file)), mode))
                return real(file, *args, **kwargs)
            return wrapped
        real_os_open = os.open

        def os_open(path, flags, *args, **kwargs):
            if flags & self.WRITE_FLAGS and self.under(path):
                self.writes.append((os.fsdecode(os.fspath(path)), flags))
            elif self.track_reads and self.under(path):
                self.reads.append(('os.open', os.fsdecode(os.fspath(path)), flags))
            return real_os_open(path, flags, *args, **kwargs)
        if self.track_reads:
            loaded = [m for n, m in list(sys.modules.items()) if n == 'run' or n.split('.')[0] in {'workflow_lib', 'commands'}]
            for name in self.STORE_READERS:
                for real in {id(getattr(m, name)): getattr(m, name) for m in loaded if callable(getattr(m, name, None))}.values():
                    def reader(*args, _real=real, _name=name, **kwargs):
                        root = args[0] if args else kwargs.get('root')
                        if self.under(root):
                            self.reads.append(('store', _name, os.fsdecode(os.fspath(root))))
                        return _real(*args, **kwargs)
                    for module in loaded:
                        if getattr(module, name, None) is real:
                            stack.enter_context(mock.patch.object(module, name, reader))

        def changer(real, name):
            def wrapped(*paths, **kwargs):
                if any(self.under(p) for p in paths[:2]):
                    self.writes.append((name,) + tuple(os.fsdecode(os.fspath(p)) for p in paths[:2]
                                                       if isinstance(p, (str, bytes, os.PathLike))))
                return real(*paths, **kwargs)
            return wrapped
        real_connect = sqlite3.connect

        def connect(database, *args, **kwargs):
            if self.under(database):
                self.connects.append(os.fsdecode(os.fspath(database)))
                self.connect_calls.append((os.fsdecode(os.fspath(database)), kwargs.get('uri', args[6] if len(args) > 6 else False)))
            return real_connect(database, *args, **kwargs)
        stack.enter_context(mock.patch('builtins.open', opener(open)))
        stack.enter_context(mock.patch.object(io, 'open', opener(io.open)))
        stack.enter_context(mock.patch.object(os, 'open', os_open))
        for name in ('replace', 'rename', 'remove', 'unlink', 'mkdir', 'rmdir'):
            stack.enter_context(mock.patch.object(os, name, changer(getattr(os, name), name)))
        stack.enter_context(mock.patch.object(sqlite3, 'connect', connect))
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._watch, daemon=True)
        self._thread.start()
        return self

    def __exit__(self, *exc):
        self._stack.close()
        self._stop.set()
        self._thread.join()
        self.appeared.update(self._listing() - self._before)
        return False


class FindingImportCorrectionTests(unittest.TestCase):
    cli = locked.FindingImportTests.cli
    run_state = locked.FindingImportTests.run_state
    seeded = locked.FindingImportTests.seeded
    dispatch = locked.FindingImportTests.dispatch
    destination = locked.FindingImportTests.destination
    binding = locked.FindingImportTests.binding
    import_finding = locked.FindingImportTests.import_finding
    unchanged = locked.FindingImportTests.unchanged
    imported = locked.FindingImportTests.imported
    refused = locked.FindingImportTests.refused

    def source(self, findings=(locked.FINDING,)):
        root, repo, request, backend = self.seeded('source-root')
        self.dispatch(root, repo, request, backend, {'verdict': 'request-changes', 'findings': list(findings)}, 'source-review')
        return root

    def enforcement(self, destination, command, record, operation):
        path = destination.parent / (operation + '.json')
        path.write_text(json.dumps({'run_id': 'run', 'record': record}))
        extra = ('--source-root', str(record.get('source_root', ''))) if command == 'import-finding' else ()
        return self.cli('enforcement', command, '--root', str(destination), '--input', str(path), *extra, '--operation-id', operation)

    def replayed_run(self, before, event):
        """Re-apply the recorded event to the pre-import state through the journal reducer."""
        state = copy.deepcopy(before)
        store._apply_event(state, event)
        return state['data']['runs']['run']

    def inprocess_import(self, destination, binding, operation):
        from commands import enforcement as command_enforcement
        parser = argparse.ArgumentParser()
        command_enforcement.register_commands(parser.add_subparsers(dest='command'))
        path = destination.parent / (operation + '.json')
        path.write_text(json.dumps({'run_id': 'run', 'record': binding}))
        try:
            parsed = parser.parse_args(['enforcement', 'import-finding', '--root', str(Path(destination).resolve()),
                                        '--input', str(path), '--source-root', str(binding.get('source_root', '')),
                                        '--operation-id', operation])
        except SystemExit as exc:  # Uniform: an argument the CLI refuses is a failed call, never an error.
            return (exc.code if isinstance(exc.code, int) else 2), {'error': 'CLI_ARGUMENTS_REJECTED'}
        parsed.operation_id_explicit = True
        try:
            return 0, command_enforcement.dispatch(parsed)
        except store.WorkflowError as exc:
            return 2, {'error': exc.code, 'message': exc.message}

    def test_imported_question_blocks_closure_until_answered(self):
        source = self.source((FINDING_Q,))
        self.assertIn('finding:F-QUESTION', self.run_state(source)['clarifications'])
        destination, *_ = self.destination()
        before = store.read_state(destination)
        self.imported(source, destination, self.binding(source, 'F-QUESTION'), 'import-question')
        run = self.run_state(destination)
        question = run.get('clarifications', {}).get('finding:F-QUESTION')
        self.assertIsNotNone(question, 'The imported business question must be a pending clarification in this run.')
        self.assertEqual((question['status'], question['text'], question['scope']), ('pending', QUESTION, ['W1']))
        self.assertNotIn('answer', question)
        self.assertEqual(question['spec_hash'], run['plan']['spec_hash'])
        self.assertEqual(question['source_identity'], run['source_identity'])
        blocked = subject_decision(run, 'finding', {'item_id': 'W1'})
        self.assertNotIn(blocked['status'], {'allow', 'not-applicable'})
        _code, value, stderr = self.enforcement(destination, 'close-finding', {'finding_id': 'F-QUESTION', 'review_id': 'any-review'}, 'close-before-answer')
        self.assertEqual((value or {}).get('error'), 'ACTION_BLOCKED', (value, stderr[-1500:]))
        self.assertIn('finding:F-QUESTION', json.dumps(value))
        event = store.read_state(destination)['operations']['import-question']
        self.assertEqual(self.replayed_run(before, event)['clarifications'], run['clarifications'])
        answer = {'id': 'finding:F-QUESTION', 'question_version': question['version'], 'actor_id': 'owner',
                  'answer': 'Reject them.', 'material': False, 'spec_hash': run['plan']['spec_hash'],
                  'provenance': {'kind': 'user-message', 'ref': 'fixture:owner-answer'}}
        code, value, stderr = self.enforcement(destination, 'answer', answer, 'answer-question')
        self.assertEqual(code, 0, (value, stderr[-1500:]))
        _code, value, stderr = self.enforcement(destination, 'close-finding', {'finding_id': 'F-QUESTION', 'review_id': 'any-review'}, 'close-after-answer')
        self.assertEqual((value or {}).get('error'), 'FINDING_CLOSURE_BLOCKED', (value, stderr[-1500:]))
        self.assertEqual(next(f for f in self.run_state(destination)['unresolved_findings'] if f['id'] == 'F-QUESTION')['status'], 'open')

    def test_same_alias_or_nested_root_is_refused(self):
        destination, *_ = self.seeded('same-root')
        data = store.read_state(destination)
        other = copy.deepcopy(data['data']['runs']['run'])
        other.update(id='other', unresolved_findings=[{**locked.FINDING, 'status': 'open'}])
        store.transact(destination, data['version'], 'second-run', {'kind': 'fixture', 'payload': {
            'runs': {'run': data['data']['runs']['run'], 'other': other}}})
        state = store.read_state(destination)
        finding = state['data']['runs']['other']['unresolved_findings'][0]
        from workflow_lib.finding_closure import finding_hash
        base = {'source_run_id': 'other', 'source_journal_head': state['version'], 'finding_id': finding['id'],
                'finding_hash': finding_hash(finding), 'severity': finding['severity']}
        alias = destination.parent / 'alias-root'
        alias.symlink_to(destination, target_is_directory=True)
        nested = destination / 'nested-source'
        nested.mkdir()
        database = destination / 'store-v2' / 'control.sqlite3'
        for name, path in (('same', destination), ('alias', alias), ('dotted', destination / 'store-v2' / '..'),
                           ('nested', nested), ('parent', destination.parent)):
            with self.subTest(root=name):
                version = store.read_state(destination)['version']
                raw = database.read_bytes()
                _code, value, stderr = self.enforcement(destination, 'import-finding', {**base, 'source_root': str(path)}, 'same-' + name)
                self.assertEqual((value or {}).get('error'), 'FINDING_IMPORT_BLOCKED', (value, stderr[-1500:]))
                self.assertEqual(store.read_state(destination)['version'], version)
                self.assertEqual(database.read_bytes(), raw)
        self.assertEqual([f['id'] for f in self.run_state(destination).get('unresolved_findings', [])], [])

    def test_source_is_never_locked_opened_for_write_or_given_sidecars(self):
        source = self.source()
        destination, *_ = self.destination()
        binding = self.binding(source)
        store.read_state(source)
        files = locked.tree(source)
        with SourceOracle(source) as oracle:
            code, value = self.inprocess_import(destination, binding, 'monitored-import')
        self.assertEqual(code, 0, value)
        self.assertEqual(oracle.locks, [], 'The source root must never be locked.')
        self.assertEqual(oracle.writes, [], 'No source file may be opened for write.')
        self.assertTrue(oracle.connects, 'The source database must be read.')
        for uri in oracle.connects:
            self.assertIn('mode=ro', uri)
            self.assertIn('immutable=1', uri)
        for database, uri in oracle.connect_calls:
            self.assertTrue(SourceOracle.read_only_immutable(database, uri),
                            'Every source connection must be an SQLite URI with exactly one mode=ro and one immutable=1: '
                            + database)
        self.assertEqual(oracle.appeared, set(), 'No sidecar may appear, even transiently.')
        self.assertEqual(locked.tree(source), files)

    def test_source_change_during_read_is_refused(self):
        source = self.source()
        destination, *_ = self.destination()
        binding = self.binding(source)
        store.read_state(source)
        database = source / 'store-v2' / 'control.sqlite3'
        wal = database.with_name(database.name + '-wal')
        real = sqlite_store._read_view
        for change in ('database-rewritten', 'wal-appended'):
            with self.subTest(change=change):
                def changing(conn, root, scope, change=change):
                    result = real(conn, root, scope)
                    if Path(root).resolve() == source.resolve():
                        if change == 'database-rewritten':
                            info = database.stat()
                            os.utime(database, ns=(info.st_atime_ns, info.st_mtime_ns + 1_000_000_000))
                        else:
                            wal.write_bytes(b'concurrent writer')
                    return result
                version = store.read_state(destination)['version']
                with mock.patch.object(sqlite_store, '_read_view', changing):
                    _code, value = self.inprocess_import(destination, binding, 'changing-' + change)
                self.assertEqual(value.get('error'), 'FINDING_IMPORT_SOURCE_UNAVAILABLE', value)
                self.assertEqual(store.read_state(destination)['version'], version)
                if wal.exists():
                    wal.unlink()

    def test_exact_retry_after_source_becomes_unavailable_replays(self):
        source = self.source()
        destination, *_ = self.destination()
        binding = self.binding(source)
        first = self.imported(source, destination, binding, 'retry-import')
        version = store.read_state(destination)['version']
        source.rename(source.with_name('source-gone'))
        code, again, stderr = self.import_finding(destination, binding, 'retry-import')
        self.assertEqual(code, 0, (again, stderr[-1500:]))
        self.assertTrue(again['replayed'])
        self.assertEqual({k: v for k, v in again.items() if k != 'replayed'}, {k: v for k, v in first.items() if k != 'replayed'})
        self.assertEqual(store.read_state(destination)['version'], version)
        _code, value, stderr = self.import_finding(destination, binding, 'fresh-import-after-loss')
        self.assertIn((value or {}).get('error'), {'FINDING_IMPORT_SOURCE_UNAVAILABLE', 'FINDING_IMPORT_DUPLICATE'}, (value, stderr[-1500:]))

    def test_replay_needs_no_source_access(self):
        source = self.source((FINDING_Q,))
        destination, *_ = self.destination()
        before = store.read_state(destination)
        self.imported(source, destination, self.binding(source, 'F-QUESTION'), 'replay-import')
        after = store.read_state(destination)
        event = after['operations']['replay-import']
        prefix = str(source.resolve())
        source.rename(source.with_name('source-forbidden'))
        forbidden = []

        def guard(original):
            def wrapped(target, *args, **kwargs):
                if isinstance(target, (str, bytes, os.PathLike)) and os.fsdecode(target).startswith((prefix, 'file:' + prefix)):
                    forbidden.append(os.fsdecode(target))
                    raise AssertionError('Replay touched the source root.')
                return original(target, *args, **kwargs)
            return wrapped
        with mock.patch('builtins.open', guard(open)), mock.patch.object(sqlite3, 'connect', guard(sqlite3.connect)):
            replayed = self.replayed_run(before, event)
        self.assertEqual(forbidden, [])
        live = after['data']['runs']['run']
        self.assertEqual(replayed['unresolved_findings'], live['unresolved_findings'])
        self.assertEqual(replayed['finding_index'], live['finding_index'])
        self.assertEqual(replayed.get('clarifications'), live.get('clarifications'))
        self.assertIn('finding:F-QUESTION', live.get('clarifications', {}))


if __name__ == '__main__':
    unittest.main()
