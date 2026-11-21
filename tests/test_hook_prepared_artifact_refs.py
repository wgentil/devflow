"""C1 regression for V9S2-A2-CODE-1: outer prepared-worker reference authority.

Coordinator-authorized new assertions on current candidate, commit11 plus A2.
Only the untrusted worker IPC reply is substituted. Historical files stay intact.
"""

import copy
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from test_hook_body_refs import _Project
from workflow_lib.context_artifacts import store_context_artifact
from workflow_lib.context_preparation import compose_prepared
from workflow_lib.document_units import digest
from workflow_lib.hook_envelopes import project_control
from workflow_lib.lifecycle_hooks import _prepared_response
from workflow_lib.store import WorkflowError


class PreparedArtifactRefsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="owned-prepared-refs-")
        self.addCleanup(self.temp.cleanup)
        self.fixture = _Project(Path(self.temp.name), targets=1)
        self.prepared = self.fixture.prepare(style="run")
        self.addCleanup(self.prepared.release)
        self.full = compose_prepared(self.prepared.payload)

    def receive(self, *, projected, wrong):
        full = copy.deepcopy(self.full)
        if projected:
            ref = store_context_artifact(self.fixture.root, full, {"owned": "c1"})
            result = {
                **project_control(full),
                "full_result_artifact_id": ref["artifact_id"],
            }
            refs = [ref]
        else:
            result, refs = full, []
        if wrong:
            refs = (
                []
                if projected
                else [{"artifact_id": "f" * 64, "artifact_ref": "worker-selected"}]
            )
        reply = {
            "status": "allow",
            "reason_code": "HOOK_COMPLETE",
            "result": result,
            "source_hashes": full["task_view"]["source_hashes"],
            "configuration_hash": digest(self.prepared.payload["policy"]),
            "artifact_refs": refs,
        }
        worker = self.fixture.root / "untrusted-c1-reply.py"
        worker.write_text(
            "import json,sys\nsys.stdin.readline()\nprint("
            + repr(json.dumps(reply))
            + ")\n"
        )
        with patch("workflow_lib.lifecycle_hooks.WORKER_PATH", worker):
            return _prepared_response(
                self.fixture.root, self.prepared, max_bytes=131072
            )

    def refused(self, *, projected):
        caught = None
        try:
            self.receive(projected=projected, wrong=True)
        except (WorkflowError, KeyError, TypeError, ValueError) as exc:
            caught = exc
        self.assertIsInstance(caught, WorkflowError)
        self.assertEqual(caught.code, "HOOK_REFERENCE_INVALID")
        self.assertEqual(caught.details["field"], "artifact_refs")

    def test_inline_worker_selected_refs_refused(self):
        self.assertEqual(self.receive(projected=False, wrong=False)["status"], "allow")
        self.refused(projected=False)

    def test_projected_refs_preservation(self):
        self.refused(projected=True)
        self.assertEqual(self.receive(projected=True, wrong=False)["status"], "allow")
