"""Current-schema representations of ReplacementTests authority/lifecycle targets.

Each named test represents the same-named historical target in Git blob
be2fa3caddf5848ffac59be17a1c695467b2f582. Historical modules are never imported;
obsolete per-row finding table tests are superseded by accepted 8a collections.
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
from workflow_lib.hook_envelopes import OMITTED, load_control, project_control
from workflow_lib.lifecycle_hooks import _prepared_response
from workflow_lib.store import WorkflowError


class ReplacementTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="owned-v9r2-representation-")
        self.addCleanup(self.temp.cleanup)

    def project(self, **kwargs):
        return _Project(Path(self.temp.name), **kwargs)

    def invalid(self, call):
        with self.assertRaises(WorkflowError) as caught:
            call()
        self.assertEqual(caught.exception.code, "HOOK_REFERENCE_INVALID")

    def lifecycle(self, root, full, *, legacy=False):
        ref = store_context_artifact(root, full, {"owned-v9r2": "untrusted-ipc"})
        wire = (
            {k: copy.deepcopy(v) for k, v in full.items() if k not in OMITTED}
            if legacy
            else project_control(full)
        )
        wire["full_result_artifact_id"] = ref["artifact_id"]
        return wire, ref

    def test_authority(self):
        # Historical ReplacementTests.test_authority, blob be2fa3caddf5848ffac59be17a1c695467b2f582.
        fixture = self.project(targets=1)
        prepared = fixture.prepare(style="run")
        self.addCleanup(prepared.release)
        full = compose_prepared(prepared.payload)
        mutations = [
            (
                "context-values",
                lambda v: v["context"]["values"].update(required="forged"),
            ),
            (
                "context-provenance",
                lambda v: v["context"]["provenance"].update(
                    required={"source": "forged"}
                ),
            ),
            (
                "context-missing",
                lambda v: v["context"].update(missing_required_slices=["forged"]),
            ),
            (
                "context-conflict",
                lambda v: v["context"].update(
                    conflicts=[{"slice": "required", "value": "forged"}]
                ),
            ),
            (
                "context-declined",
                lambda v: v["context"].update(declined=[{"slice": "required"}]),
            ),
            (
                "nested-budget-name",
                lambda v: v["context"]["values"].update(budget={"allowed": True}),
            ),
            (
                "preparation-journal",
                lambda v: v["preparation"].update(journal_version=-1),
            ),
            (
                "preparation-binding",
                lambda v: v["preparation"].update(binding_hash="f" * 64),
            ),
            ("preparation-extra", lambda v: v["preparation"].update(allowed=True)),
            (
                "generated-cache-outcome",
                lambda v: v["task_view"].update(cache_outcome="forged"),
            ),
            (
                "generated-retrieval-count",
                lambda v: v["task_view"].update(retrieval_calls=999),
            ),
            (
                "generated-task-coverage",
                lambda v: v["task_view"]["coverage"].update(missing_ids=["R1"]),
            ),
        ]
        worker = fixture.root / "untrusted-representation-reply.py"
        for label, mutate in mutations:
            with self.subTest(case=label):
                changed = copy.deepcopy(full)
                mutate(changed)
                wire, ref = self.lifecycle(fixture.root, changed)
                reply = {
                    "status": "allow",
                    "reason_code": "HOOK_COMPLETE",
                    "result": wire,
                    "source_hashes": changed["task_view"]["source_hashes"],
                    "configuration_hash": digest(prepared.payload["policy"]),
                    "artifact_refs": [ref],
                }
                worker.write_text(
                    "import json,sys\nsys.stdin.readline()\nprint("
                    + repr(json.dumps(reply))
                    + ")\n"
                )
                with patch("workflow_lib.lifecycle_hooks.WORKER_PATH", worker):
                    self.invalid(lambda: _prepared_response(fixture.root, prepared))

    def test_legacy_lifecycle(self):
        # Historical ReplacementTests.test_legacy_lifecycle, same blob above.
        fixture = self.project(targets=1)
        prepared = fixture.prepare(style="run")
        self.addCleanup(prepared.release)
        full = compose_prepared(prepared.payload)
        good, _ = self.lifecycle(fixture.root, full, legacy=True)
        self.assertEqual(
            load_control(fixture.root, good, expected=prepared.payload["envelope"]),
            full,
        )
        for label in ("foreign-scope", "inline-bodies", "inline-decision"):
            with self.subTest(case=label):
                wire = copy.deepcopy(good)
                if label == "foreign-scope":
                    other = copy.deepcopy(full)
                    other["run_id"] = "another-run"
                    ref = store_context_artifact(
                        fixture.root, other, {"owned-v9r2": label}
                    )
                    wire["full_result_artifact_id"] = ref["artifact_id"]
                elif label == "inline-bodies":
                    wire["work_items"][0]["id"] = "another-item"
                else:
                    wire["context"]["conflicts"] = [{"slice": "required"}]
                self.invalid(
                    lambda wire=wire: load_control(
                        fixture.root, wire, expected=prepared.payload["envelope"]
                    )
                )
