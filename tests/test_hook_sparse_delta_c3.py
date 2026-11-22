"""V9S3-C2-B-CODE-1: sparse IPC fields retain exact independent authority.

Only the adapter's untrusted helper reply is substituted. Matching artifact and
wire bytes do not authorize extra units or bypass the parent context-byte cap.
"""

import copy
import json
import tempfile
import unittest
from pathlib import Path

import test_hook_authority_revision6 as revision6
from test_hook_body_refs import _Project
from workflow_lib.briefs import _size_and_estimate
from workflow_lib.context_artifacts import inspect_context_artifact
from workflow_lib.context_budget import decision_bytes
from workflow_lib.document_units import canonical
from workflow_lib.hook_envelopes import load_control
from workflow_lib.host_hook import evaluate
from workflow_lib.store import WorkflowError


class SparseDeltaTests(unittest.TestCase):
    adapter = revision6.Revision6Tests.adapter
    wire = revision6.Revision6Tests.wire
    decode_stdout = revision6.Revision6Tests.decode_stdout

    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory(prefix="owned-s4-c3-")
        cls.f = f = _Project(
            Path(cls.temp.name), targets=1, host="claude", compact=True
        )
        first = evaluate(f.repo, "owned-session", "SessionStart")
        if first["status"] != "allow":
            raise RuntimeError(first)
        base = inspect_context_artifact(
            f.root, first["brief"]["artifact_ref"]["artifact_id"]
        )
        f.cli(
            "host",
            "task-bind",
            "--file",
            str(
                f.request(
                    {
                        "binding_id": "owner",
                        "revision": 1,
                        "task_id": "s4-c3-delta",
                        "scope": "item",
                        "item_id": "W1",
                        "token": f.run()["active_attempt"]["token"],
                    }
                )
            ),
        )
        event = evaluate(f.repo, "owned-session", "UserPromptSubmit", "s4-c3-delta")
        if event["status"] != "allow":
            raise RuntimeError(event)
        cls.delta = inspect_context_artifact(
            f.root, event["brief"]["artifact_ref"]["artifact_id"]
        )
        if cls.delta["context_mode"] != "delta":
            raise RuntimeError("Expected a real same-scope delta")
        current = json.loads(
            (
                f.root
                / "context-checkpoints"
                / (cls.delta["checkpoint"]["id"] + ".json")
            ).read_text()
        )["view"]
        old = {u["id"]: u for u in base["task_view"]["units"]}
        changed = {u["id"] for u in cls.delta["task_view"]["changed_units"]}
        unchanged = [
            u
            for u in current["task_view"]["units"]
            if old.get(u["id"]) == u and u["id"] not in changed
        ]
        cls.unit = max(unchanged, key=lambda u: len(canonical(u)))

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def refusal(self, route, mutation):
        f = self.f
        good = self.wire(f, self.delta)
        self.assertEqual(
            load_control(f.root, good), self.delta
        )  # Hydration preservation only.
        code, stdout, stderr = self.adapter(f, reply={"status": "allow", "brief": good})
        self.assertEqual(code, 0, stderr)
        self.assertTrue(self.decode_stdout(stdout))
        bad = copy.deepcopy(self.delta)
        count = 2 if mutation == "duplicate" else 1
        if mutation == "oversized":
            count = bad["budget"]["max_bytes"] // len(canonical(self.unit)) + 2
        bad["task_view"]["changed_units"] += [
            copy.deepcopy(self.unit) for _ in range(count)
        ]
        bad = _size_and_estimate(
            bad, bad["budget"]["max_bytes"], bad["budget"]["optional_omitted"]
        )
        field = "task_view.changed_units"
        if mutation == "oversized":
            self.assertGreater(len(canonical(bad)), bad["budget"]["max_bytes"])
            self.assertGreater(decision_bytes(bad), bad["budget"]["max_bytes"])
            field = "budget.serialized_bytes"
        else:
            self.assertLessEqual(decision_bytes(bad), bad["budget"]["max_bytes"])
        wire = self.wire(
            f, bad
        )  # Store the matching artifact and rebuild its envelope.
        if route == "public":
            error = None
            try:
                load_control(f.root, wire)
            except WorkflowError as exc:
                error = exc
            self.assertIsInstance(
                error, WorkflowError, "Altered sparse delta was accepted"
            )
            self.assertEqual(error.code, "HOOK_REFERENCE_INVALID")
            self.assertEqual(error.details["field"], field)
        else:
            code, stdout, stderr = self.adapter(
                f, reply={"status": "allow", "brief": wire}
            )
            self.assertEqual(code, 2, "Adapter forwarded altered sparse delta")
            self.assertEqual(stdout, "")
            self.assertEqual(stderr, "DevFlow: HOOK_REFERENCE_INVALID: " + field + "\n")

    def test_public_duplicate_units(self):
        self.refusal("public", "duplicate")

    def test_adapter_duplicate_units(self):
        self.refusal("adapter", "duplicate")

    def test_public_redundant_unit(self):
        self.refusal("public", "redundant")

    def test_adapter_redundant_unit(self):
        self.refusal("adapter", "redundant")

    def test_public_oversized_sparse_delta(self):
        self.refusal("public", "oversized")

    def test_adapter_oversized_sparse_delta(self):
        self.refusal("adapter", "oversized")
