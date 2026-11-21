"""Additive accepted-collection representation coverage, authorized for v9 r2.

Literal20 represents ReplacementTests.test_stress from historical blob
be2fa3caddf5848ffac59be17a1c695467b2f582: ordinary IDs, full >=1024-byte
summaries, actual formatter/transport, 7424/8192 bounds and canonical hydration.
Unlineaged represents the legacy fallback case in ReplacementTests.test_fields
(same blob), superseded only in its old-table representation by accepted 8a.
No historical test module is imported. B's default65536/four-finding actual
Claude SessionStart obligation remains B-owned and is not claimed by this file.
"""

import copy
import json
import tempfile
import time
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

import test_hook_body_refs as body_refs
import test_hook_control_collections as collections
from workflow_lib.context_artifacts import inspect_context_artifact
from workflow_lib.context_preparation import compose_prepared
from workflow_lib.context_transport import remove_preparation, store_preparation
from workflow_lib.document_units import canonical, digest
from workflow_lib.hook_envelopes import load_control, project_control
from workflow_lib.lifecycle_hooks import _dispatch_worker, _finish
from workflow_lib.store import WorkflowError


class CollectionCoverageTests(unittest.TestCase):
    def emitted(self, fixture, prepared, full):
        # Substitute only the producer's full test frame. Actual preparation
        # loading, execute_hook, formatter, storage, pipe transport and _finish run.
        data = fixture.root / "owned-current-collection.json"
        data.write_text(json.dumps(full, ensure_ascii=False), encoding="utf-8")
        worker = fixture.root / "owned-current-collection-worker.py"
        worker.write_text(
            "import json,sys\nsys.path.insert(0,"
            + repr(str(body_refs.PACKAGE / "skills/workflow/scripts"))
            + ")\n"
            "import workflow_lib.context_preparation as composition\n"
            "composition.compose_prepared=lambda payload: json.loads(open("
            + repr(str(data))
            + ",encoding='utf-8').read())\n"
            "from context_hooks import main\nmain()\n"
        )
        ref = store_preparation(fixture.root, prepared)
        request = {
            "root": str(fixture.root),
            "run_id": prepared.scope["run_id"],
            "preparation_ref": ref,
            "binding_hash": prepared.binding_hash,
        }
        try:
            with patch("workflow_lib.lifecycle_hooks.WORKER_PATH", worker):
                response = _dispatch_worker("prepare-context", request, required=True)
        finally:
            remove_preparation(fixture.root, ref)
        self.assertEqual(response["status"], "allow", response)
        self.assertLessEqual(len(canonical(response)), 8192)
        artifact = response["artifact_refs"][0]
        actual = inspect_context_artifact(fixture.root, artifact["artifact_id"])
        wire = {
            **project_control(actual),
            "full_result_artifact_id": artifact["artifact_id"],
        }
        raw = {
            "status": "allow",
            "reason_code": "HOOK_COMPLETE",
            "result": wire,
            "source_hashes": actual["task_view"]["source_hashes"],
            "configuration_hash": digest(prepared.payload["policy"]),
            "artifact_refs": [artifact],
        }
        self.assertLessEqual(len(canonical(raw)), 7424)
        wrapped = _finish(
            raw, "prepare-context", request, time.monotonic(), 5, 8192, True
        )
        self.assertLessEqual(len(canonical(wrapped)), 8192)
        self.assertEqual(wrapped["status"], "allow", wrapped)
        self.assertEqual(
            canonical(actual["unresolved_findings"]),
            canonical(full["unresolved_findings"]),
        )
        self.assertEqual(
            wire["unresolved_findings"],
            collections.row("unresolved_findings", full["unresolved_findings"]),
        )
        self.assertEqual(
            canonical(load_control(fixture.root, wire, expected=copy.deepcopy(full))),
            canonical(actual),
        )
        return wire

    def test_literal20_full_summaries(self):
        with (
            tempfile.TemporaryDirectory(prefix="owned-v9r2-literal20-") as temp,
            ExitStack() as cleanup,
        ):
            fixture = body_refs._Project(Path(temp), targets=1)
            prepared = fixture.prepare(style="run")
            cleanup.callback(prepared.release)
            full = compose_prepared(prepared.payload)
            rows = []
            for index in range(20):
                row = copy.deepcopy(collections.retained.REAL_FINDINGS[index % 3])
                row["id"] = f"OWNED-FINDING-{index:02d}"
                row["summary"] = (
                    f"Distinct finding {index:02d}: " + "Long retained body. " * 64
                )
                self.assertGreaterEqual(len(row["summary"].encode("utf-8")), 1024)
                rows.append(row)
            full["unresolved_findings"] = rows
            self.assertEqual(len(rows), 20)
            self.emitted(fixture, prepared, full)

    def test_nonempty_unlineaged_missing_status(self):
        with (
            tempfile.TemporaryDirectory(prefix="owned-v9r2-unlineaged-") as temp,
            ExitStack() as cleanup,
        ):
            fixture = body_refs._Project(Path(temp), targets=1)
            prepared = fixture.prepare(style="run")
            cleanup.callback(prepared.release)
            full = compose_prepared(prepared.payload)
            full["unresolved_findings"] = [
                {
                    "id": "LEGACY-UNLINEAGED",
                    "severity": "important",
                    "summary": "Complete retained legacy body.",
                }
            ]
            wire = self.emitted(fixture, prepared, full)
            self.assertEqual(wire["unresolved_findings"]["status_counts"]["other"], 1)
            for key, value in [("record_count", 0), ("binding_hash", "f" * 64)]:
                changed = copy.deepcopy(wire)
                changed["unresolved_findings"][key] = value
                with self.assertRaises(WorkflowError):
                    load_control(fixture.root, changed, expected=full)
            changed = copy.deepcopy(wire)
            changed.pop("collection_projection_version")
            with self.assertRaises(WorkflowError):
                load_control(fixture.root, changed, expected=full)
