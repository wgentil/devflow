"""Partial collection summaries must never select historical compatibility."""
import copy
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'skills/workflow/scripts'))

from workflow_lib.context_artifacts import store_context_artifact
from workflow_lib.document_units import canonical, digest
from workflow_lib.hook_envelopes import HOST_MESSAGE, load_control, project_control
from workflow_lib.store import WorkflowError


class CollectionDowngradeTests(unittest.TestCase):
    bodies = {
        'artifacts': {'owned': 'Complete artifact description.'},
        'context.provenance': {'owned': {'source_hash': 'a' * 64}},
        'context.values': {'owned': 'Complete contextual body.'},
        'fix_rationales.records': [{'finding_id': 'F1', 'rationale_hash': 'b' * 64,
                                   'why': 'Complete correction rationale.'}],
        'unresolved_findings': [{'id': 'F1', 'severity': 'important', 'status': 'open',
                                 'summary': 'Complete finding body.'}],
    }

    @staticmethod
    def assign(value, path, body):
        parent = value
        parts = path.split('.')
        for part in parts[:-1]:
            parent = parent.setdefault(part, {})
        parent[parts[-1]] = copy.deepcopy(body)

    @staticmethod
    def at(value, path):
        for part in path.split('.'):
            value = value[part]
        return value

    def frame(self, root, path, host):
        full = {'run_id': 'owned', 'verdict': 'request-changes',
                'instructions': {'message': 'Load complete context before work.'}}
        self.assign(full, path, self.bodies[path])
        ref = store_context_artifact(root, full, {'kind': 'owned-downgrade-regression'})
        wire = project_control(full)
        if host:
            wire.update(artifact_ref={'artifact_id': ref['artifact_id'],
                'artifact_ref': ref['artifact_ref'], 'content_bytes': len(canonical(full))},
                reason_code='FULL_CONTEXT_REFERENCE', context_complete=False, message=HOST_MESSAGE)
        else:
            wire['full_result_artifact_id'] = ref['artifact_id']
        return full, wire

    def refuse(self, root, wire, parent):
        with self.assertRaises(WorkflowError) as caught:
            load_control(root, wire, expected=parent)
        self.assertEqual(caught.exception.code, 'HOOK_REFERENCE_INVALID')

    def test_partial_summary_keys_and_foreign_parent_refuse(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for path in self.bodies:
                for host in (False, True):
                    full, wire = self.frame(root, path, host)
                    for key in ('name', 'record_count', 'binding_hash'):
                        for foreign in (False, True):
                            with self.subTest(path=path, host=host, missing=key, foreign=foreign):
                                changed = copy.deepcopy(wire)
                                changed.pop('control_projection_version', None)
                                changed.pop('collection_projection_version', None)
                                self.at(changed, path).pop(key)
                                if foreign:
                                    other = {**full, 'verdict': 'pass'}
                                    ref = store_context_artifact(root, other, {'kind': 'other-owned-parent'})
                                    if host:
                                        changed['artifact_ref'].update(artifact_id=ref['artifact_id'],
                                            artifact_ref=ref['artifact_ref'], content_bytes=len(canonical(other)))
                                    else:
                                        changed['full_result_artifact_id'] = ref['artifact_id']
                                self.refuse(root, changed, full)

    def test_stripped_markers_on_complete_summaries_refuse(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for path in self.bodies:
                for host in (False, True):
                    full, wire = self.frame(root, path, host)
                    for keys in (('collection_projection_version',), ('control_projection_version',),
                                 ('collection_projection_version', 'control_projection_version')):
                        with self.subTest(path=path, host=host, stripped=keys):
                            changed = copy.deepcopy(wire)
                            for key in keys:
                                changed.pop(key, None)
                            self.refuse(root, changed, full)

    def test_summary_shaped_legacy_list_rows_refuse(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for path in self.bodies:
                for host in (False, True):
                    full, wire = self.frame(root, path, host)
                    for row in ({'name': path}, {'record_count': 1}, {'binding_hash': 'c' * 64},
                                {'severity_counts': {'important': 1}}, {'status_counts': {'open': 1}}):
                        with self.subTest(path=path, host=host, row=row):
                            changed = copy.deepcopy(wire)
                            changed.pop('control_projection_version', None)
                            changed.pop('collection_projection_version', None)
                            self.assign(changed, path, [row])
                            self.refuse(root, changed, full)

    def test_aggregate_only_and_unknown_shapes_refuse(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for path in self.bodies:
                for host in (False, True):
                    full, wire = self.frame(root, path, host)
                    for bad in ({'status_counts': {'open': 1}}, {'unknown': 'shape'},
                                [{'unknown': 'shape'}], None, 7, 'not-a-collection'):
                        with self.subTest(path=path, host=host, bad=bad):
                            changed = copy.deepcopy(wire)
                            changed.pop('control_projection_version', None)
                            changed.pop('collection_projection_version', None)
                            self.assign(changed, path, bad)
                            self.refuse(root, changed, full)

    def test_historical_complete_and_per_record_shapes_preserved(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for path in self.bodies:
                for host in (False, True):
                    full, current = self.frame(root, path, host)
                    for per_record in (False, True):
                        with self.subTest(path=path, host=host, per_record=per_record):
                            wire = copy.deepcopy(current)
                            wire.pop('control_projection_version', None)
                            wire.pop('collection_projection_version', None)
                            self.assign(wire, path, self.bodies[path])
                            if per_record and path == 'unresolved_findings':
                                wire['control_projection_version'] = 1
                                wire[path] = [{'id': 'F1', 'severity': 'important', 'status': 'open',
                                               'binding_hash': digest(full[path][0])}]
                            before = canonical(wire)
                            result = load_control(root, wire, expected=full)
                            self.assertEqual(canonical(result), canonical(
                                wire if host and 'control_projection_version' not in wire else full))
                            self.assertEqual(canonical(wire), before)
