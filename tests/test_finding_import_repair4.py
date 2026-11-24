"""REPAIR-4B: read-only cross-root finding import through the actual run.py CLI.

The source finding is reported by an actual (owned-transport) security review and
admitted by `review record` into a temporary store-v2 root. The importer opens
that root strictly read-only; every test hashes the whole source tree before and
after. Disposed source statuses are seeded with the shapes their own production
paths write (resolution, waiver, ruling).
"""
import copy
import hashlib
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/workflow/scripts'))
sys.path.insert(0, str(ROOT / 'tests'))
from workflow_lib import adversarial_reviews, native_runtime, review_dispatch, reviews, sqlite_store, store  # noqa: E402
from workflow_lib.finding_closure import finding_hash  # noqa: E402
import test_codex_report_phases as phases  # noqa: E402
import test_review_dispatch as dispatch_fixtures  # noqa: E402
import test_review_phase_evidence_liveness as liveness_fixtures  # noqa: E402

ENTRY = ROOT / 'skills/workflow/scripts/run.py'
FINDING = {'id': 'F-IMPORT', 'item_id': 'W1', 'severity': 'important', 'path': 'code.py', 'line': 1,
           'evidence_refs': ['code.py:1'], 'failure_scenario': 'The fixture value is read before validation.',
           'impact': 'An unvalidated value reaches the caller.', 'requested_correction': 'Validate the value first.'}


def tree(root):
    """Every file under the root, by relative path and content hash."""
    return {str(path.relative_to(root)): hashlib.sha256(path.read_bytes()).hexdigest()
            for path in sorted(Path(root).rglob('*')) if path.is_file()}


def head(root):
    database = Path(root) / 'store-v2' / 'control.sqlite3'
    conn = sqlite3.connect(database.as_uri() + '?immutable=1', uri=True)
    try:
        return conn.execute('SELECT max(sequence) FROM events').fetchone()[0]
    except sqlite3.DatabaseError:
        return None
    finally:
        conn.close()


class FindingImportTests(unittest.TestCase):
    def cli(self, *args):
        result = subprocess.run([sys.executable, '-B', str(ENTRY), *args], capture_output=True, text=True, timeout=120)
        try:
            value = json.loads(result.stdout)
        except ValueError:
            value = None
        return result.returncode, value, result.stderr

    def run_state(self, root):
        return store.read_state(root)['data']['runs']['run']

    def seeded(self, name, findings=None):
        helper = dispatch_fixtures.ReviewDispatchTests()
        self.addCleanup(helper.doCleanups)
        original, repo, request, backend = helper.native_fixture()
        data = store.read_state(original)['data']
        if findings is not None:
            data['runs']['run']['unresolved_findings'] = findings
        root = original.parent / name
        sqlite_store.initialize_store(root)
        store.transact(root, 0, name + '-fixture', {'kind': 'fixture', 'payload': data})
        return root, repo, request, backend

    def dispatch(self, root, repo, request, backend, report_fields, operation):
        """Owned-transport review of a fresh branch package, admitted by `review record`."""
        data = store.read_state(root)
        run = data['data']['runs']['run']
        head_sha = subprocess.run(['git', 'rev-parse', 'HEAD'], cwd=repo, capture_output=True, text=True, check=True).stdout.strip()
        run['verification_proofs'] = {'owned-green': {'id': 'owned-green', 'passed': True, 'kind': 'code', 'phase': 'GREEN',
            'source_identity': run['source_identity'], 'item_id': 'W1', 'token': 't', 'fresh': True}}
        package = reviews.prepare_review(run, 'branch', {'repo': {'location': str(repo), 'base': head_sha, 'head': head_sha}})
        bindings = copy.deepcopy(data['data']['host_bindings'])
        bindings['review']['package_hash'] = package['package_hash']
        store.transact(root, data['version'], operation + '-package', {'kind': 'fixture', 'payload': {
            'runs': {'run': {**run, 'review_ids': [], 'review_packages': {package['package_hash']: package}}},
            'host_bindings': bindings}})
        if callable(report_fields):
            report_fields = report_fields(package['package_hash'])
        report = {'package_hash': package['package_hash'], 'perspective': 'security',
                  'review_input_ref': adversarial_reviews.review_input_id(package),
                  'reviewed_inputs': copy.deepcopy(package['review_inputs']), **report_fields}
        output = json.dumps(report, ensure_ascii=False)
        backend.configured = {'thread_id': operation + '-thread', 'invocation_ref': 'codex://' + operation + '-thread'}
        backend.agent_messages = [phases.item('progress', 'Inspecting owned source.', 'commentary'),
                                  phases.item('final', output, 'final_answer')]
        backend.invoke.return_value.update(output=output, invocation_ref='codex://' + operation + '-thread')
        request = {**request, 'diagnostic': False, 'context_max_bytes': 32768, 'invocation_id': operation}
        with mock.patch.object(native_runtime, 'policy', return_value=dispatch_fixtures.ReviewDispatchTests().policy()), \
             mock.patch.object(native_runtime, 'CodexBackend', return_value=backend):
            receipt = review_dispatch.dispatch_workflow_review(root, request, operation + '-dispatch')
        self.assertEqual(receipt['status'], 'allow', receipt)
        helper = liveness_fixtures.PhaseEvidenceLivenessTests('test_intact_and_legacy_evidence_keep_original_behavior')
        self.addCleanup(helper.doCleanups)
        code, saved = helper.admit((root, package, report, receipt), operation + '-record')
        self.assertEqual(code, 0, saved)
        return saved

    def source(self):
        root, repo, request, backend = self.seeded('source-root')
        saved = self.dispatch(root, repo, request, backend, {'verdict': 'request-changes', 'findings': [FINDING]}, 'source-review')
        finding = next(f for f in self.run_state(root)['unresolved_findings'] if f['id'] == 'F-IMPORT')
        self.assertEqual(finding['status'], 'open')
        self.assertEqual(finding['provenance']['review_id'], saved['review_id'])
        return root

    def destination(self):
        return self.seeded('destination-root')

    def binding(self, source, finding_id='F-IMPORT', **changes):
        state = store.read_state(source)
        finding = next(f for f in state['data']['runs']['run']['unresolved_findings'] if f['id'] == finding_id)
        value = {'source_root': str(source), 'source_run_id': 'run', 'source_journal_head': state['version'],
                 'finding_id': finding_id, 'finding_hash': finding_hash(finding), 'severity': finding['severity']}
        value.update(changes)
        return value

    def import_finding(self, destination, binding, operation='import-op'):
        path = destination.parent / (operation + '.json')
        path.write_text(json.dumps({'run_id': 'run', 'record': binding}))
        return self.cli('enforcement', 'import-finding', '--root', str(destination), '--input', str(path),
                        '--source-root', str(binding.get('source_root', '')), '--operation-id', operation)

    def unchanged(self, source, action):
        """Run an action; the source tree bytes and journal head must not change."""
        if (Path(source) / 'store-v2' / 'control.sqlite3').is_file():
            try:  # Settle this test's own production-reader artifacts before the baseline hash.
                store.read_state(source)
            except store.WorkflowError:
                pass
        before = tree(source) if Path(source).is_dir() else None
        before_head = head(source) if before and (Path(source) / 'store-v2' / 'control.sqlite3').exists() else None
        result = action()
        after = tree(source) if Path(source).is_dir() else None
        self.assertEqual(after, before, 'The source root must be byte-for-byte unchanged.')
        if before_head is not None:
            self.assertEqual(head(source), before_head)
        return result

    def imported(self, source, destination, binding=None, operation='import-op'):
        binding = binding or self.binding(source)
        code, value, stderr = self.unchanged(source, lambda: self.import_finding(destination, binding, operation))
        self.assertEqual(code, 0, (value, stderr[-1500:]))
        return value

    def refused(self, source, destination, binding, code, operation='refused-op'):
        version = store.read_state(destination)['version']
        exit_code, value, stderr = self.unchanged(source, lambda: self.import_finding(destination, binding, operation))
        self.assertIsNotNone(value, 'CLI must print a JSON refusal; stderr tail: ' + stderr[-1500:])
        self.assertNotEqual(exit_code, 0)
        self.assertEqual(value.get('error'), code, value)
        self.assertEqual(store.read_state(destination)['version'], version, 'A refusal appends nothing.')

    def test_import_records_live_open_finding_with_binding(self):
        source = self.source()
        destination, *_ = self.destination()
        original = next(f for f in self.run_state(source)['unresolved_findings'] if f['id'] == 'F-IMPORT')
        binding = self.binding(source)
        value = self.imported(source, destination, binding)
        self.assertFalse(value['replayed'])
        finding = next(f for f in self.run_state(destination)['unresolved_findings'] if f['id'] == 'F-IMPORT')
        self.assertEqual(finding['status'], 'open')
        self.assertEqual(finding['import_binding'], binding)
        for key in ('item_id', 'severity', 'provenance', 'obligations', 'required_perspectives', 'mandatory',
                    'definition_hash', 'failure_scenario', 'requested_correction', 'evidence_refs'):
            self.assertEqual(finding[key], original[key], key)
        event = store.read_state(destination)['operations']['import-op']
        self.assertEqual(event['kind'], 'domain.enforcement.import-finding')
        self.assertEqual(event['payload']['request']['record'], {'binding': binding, 'source_finding': original})
        alias = store.read_state(destination)['data']['runs']['run']['finding_index']['aliases']['F-IMPORT']
        self.assertEqual(alias['current_finding_hash'], finding_hash(finding))
        again = self.imported(source, destination, binding)
        self.assertTrue(again['replayed'])

    def test_refuses_changed_finding_hash(self):
        source = self.source()
        destination, *_ = self.destination()
        self.refused(source, destination, self.binding(source, finding_hash='0' * 64), 'FINDING_IMPORT_HASH_MISMATCH')
        with self.subTest(reuse='completed operation with a changed finding hash'):
            self.imported(source, destination, operation='completed-op')
            before = self.run_state(destination)
            self.refused(source, destination, self.binding(source, finding_hash='0' * 64), 'OPERATION_CONFLICT', 'completed-op')
            self.assertEqual(self.run_state(destination), before, 'A conflicting reuse changes no state.')

    def test_refuses_changed_severity(self):
        source = self.source()
        destination, *_ = self.destination()
        self.refused(source, destination, self.binding(source, severity='minor'), 'FINDING_IMPORT_SEVERITY_MISMATCH')
        with self.subTest(reuse='completed operation with a changed severity'):
            self.imported(source, destination, operation='completed-op')
            before = self.run_state(destination)
            self.refused(source, destination, self.binding(source, severity='minor'), 'OPERATION_CONFLICT', 'completed-op')
            self.assertEqual(self.run_state(destination), before, 'A conflicting reuse changes no state.')

    def test_refuses_changed_source_journal_head(self):
        source = self.source()
        destination, *_ = self.destination()
        current = self.binding(source)['source_journal_head']
        for changed in (current - 1, current + 1):
            with self.subTest(head=changed):
                self.refused(source, destination, self.binding(source, source_journal_head=changed),
                             'FINDING_IMPORT_SOURCE_HEAD_CHANGED', 'head-' + str(changed))

    def test_refuses_duplicate_finding(self):
        source = self.source()
        destination, *_ = self.destination()
        self.imported(source, destination)
        self.refused(source, destination, self.binding(source), 'FINDING_IMPORT_DUPLICATE', 'second-import')

    def test_refuses_resolved_waived_or_parked_source(self):
        base = {k: v for k, v in FINDING.items() if k != 'id'}
        rows = [{**base, 'id': 'F-RESOLVED', 'status': 'resolved',
                 'resolution': {'status': 'resolved', 'review_id': 'source-review', 'proof_ids': ['p']}},
                {**base, 'id': 'F-WAIVED', 'status': 'waived',
                 'waiver': {'approved': True, 'actor_id': 'owner', 'reason': 'Accepted risk.', 'scope': 'run'}},
                {**base, 'id': 'F-PARKED', 'status': 'parked',
                 'ruling': {'actor_id': 'owner', 'why': 'Later.', 'cost_if_wrong': 'Low.'}}]
        source, *_ = self.seeded('disposed-source', rows)
        destination, *_ = self.destination()
        for row in rows:
            with self.subTest(status=row['status']):
                self.refused(source, destination, self.binding(source, row['id']), 'FINDING_IMPORT_SOURCE_NOT_OPEN',
                             'disposed-' + row['status'])

    def test_refuses_unreadable_or_missing_source(self):
        source = self.source()
        destination, *_ = self.destination()
        good = self.binding(source)
        empty = destination.parent / 'not-a-store'
        empty.mkdir()
        unreadable = destination.parent / 'unreadable-source'
        subprocess.run(['cp', '-R', str(source), str(unreadable)], check=True)
        (unreadable / 'store-v2' / 'control.sqlite3').write_bytes(b'not a database')
        busy = destination.parent / 'busy-source'
        subprocess.run(['cp', '-R', str(source), str(busy)], check=True)
        (busy / 'store-v2' / 'control.sqlite3-wal').write_bytes(b'uncheckpointed')
        for name, path in (('missing', destination.parent / 'missing-source'), ('not-a-store', empty),
                           ('unreadable', unreadable), ('uncheckpointed', busy), ('file', ENTRY)):
            with self.subTest(source=name):
                self.refused(path, destination, {**good, 'source_root': str(path)}, 'FINDING_IMPORT_SOURCE_UNAVAILABLE',
                             'unavailable-' + name)
        self.refused(source, destination, {**good, 'source_run_id': 'other-run'}, 'FINDING_IMPORT_SOURCE_UNAVAILABLE', 'no-run')
        self.refused(source, destination, {**good, 'finding_id': 'F-ABSENT'}, 'FINDING_IMPORT_SOURCE_UNAVAILABLE', 'no-finding')

    def test_never_imports_status_closures_approvals_or_counters(self):
        source = self.source()
        destination, *_ = self.destination()
        before = self.run_state(destination)
        self.imported(source, destination)
        after = self.run_state(destination)
        finding = next(f for f in after['unresolved_findings'] if f['id'] == 'F-IMPORT')
        for key in ('resolution', 'resolution_history', 'disposition_record', 'disposition_history', 'waiver', 'ruling', 'reopened_by'):
            self.assertNotIn(key, finding)
        for key in ('reviews', 'review_packages', 'verifier_proofs', 'verification_proofs', 'effects', 'corrections',
                    'items', 'model_receipts', 'review_authorizations', 'acceptances', 'effect_policy', 'source_identity'):
            self.assertEqual(after.get(key), before.get(key), key)
        changed = {k for k in set(before) | set(after) if before.get(k) != after.get(k)}
        self.assertEqual(changed - {'state_version'}, {'unresolved_findings', 'finding_index'})

    def test_source_store_unchanged_after_import_or_refusal(self):
        source = self.source()
        destination, *_ = self.destination()
        files = tree(source)
        source_head = head(source)
        self.imported(source, destination)
        self.refused(source, destination, self.binding(source), 'FINDING_IMPORT_DUPLICATE', 'after-import')
        self.refused(source, destination, self.binding(source, severity='critical'), 'FINDING_IMPORT_DUPLICATE', 'after-import-2')
        other, *_ = self.destination()
        self.refused(source, other, self.binding(source, finding_hash='f' * 64), 'FINDING_IMPORT_HASH_MISMATCH', 'other-hash')
        self.assertEqual(tree(source), files)
        self.assertEqual(head(source), source_head)

    def test_imported_finding_closes_only_via_distinct_review(self):
        source = self.source()
        destination, repo, request, backend = self.destination()
        self.imported(source, destination)
        finding = next(f for f in self.run_state(destination)['unresolved_findings'] if f['id'] == 'F-IMPORT')
        provenance = finding['provenance']['review_id']

        def close(review_id, operation):
            path = destination.parent / (operation + '.json')
            path.write_text(json.dumps({'run_id': 'run', 'record': {'finding_id': 'F-IMPORT', 'review_id': review_id}}))
            return self.cli('enforcement', 'close-finding', '--root', str(destination), '--input', str(path),
                            '--operation-id', operation)

        code, value, stderr = close(provenance, 'close-by-provenance')
        self.assertNotEqual(code, 0)
        self.assertEqual((value or {}).get('error'), 'FINDING_CLOSURE_BLOCKED', (value, stderr[-1500:]))
        self.assertEqual(next(f for f in self.run_state(destination)['unresolved_findings'] if f['id'] == 'F-IMPORT')['status'], 'open')

        run = self.run_state(destination)
        fix = destination.parent / 'propose-fix.json'
        fix.write_text(json.dumps({'run_id': 'run', 'record': {'finding_id': 'F-IMPORT', 'source_identity': run['source_identity'],
            'proof_ids': [], 'rationale': 'Prose correction verified by package inspection.', 'finding_hash': finding_hash(finding)}}))
        code, value, stderr = self.cli('enforcement', 'propose-fix', '--root', str(destination), '--input', str(fix),
                                       '--operation-id', 'propose-fix')
        self.assertEqual(code, 0, (value, stderr[-1500:]))

        def disposition(package_hash):
            return {'finding_id': 'F-IMPORT', 'disposition': 'resolved', 'source_identity': run['source_identity'],
                    'finding_hash': finding_hash(finding), 'obligations': finding['obligations'], 'proof_ids': [],
                    'execution_inapplicable': {'reason': 'The correction is verified by inspecting the package.',
                                               'evidence_refs': ['package:' + package_hash]}}

        saved = self.dispatch(destination, repo, request, backend, lambda package_hash: {
            'verdict': 'pass', 'findings': [], 'closure_dispositions': [disposition(package_hash)]}, 'closing-review')
        self.assertNotEqual(saved['review_id'], provenance)
        code, value, stderr = close(saved['review_id'], 'close-by-distinct-review')
        self.assertEqual(code, 0, (value, stderr[-1500:]))
        closed = next(f for f in self.run_state(destination)['unresolved_findings'] if f['id'] == 'F-IMPORT')
        self.assertEqual(closed['status'], 'resolved')
        self.assertEqual(closed['resolution']['review_ids'], [saved['review_id']])


if __name__ == '__main__':
    unittest.main()
