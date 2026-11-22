"""Current-schema representations of ReplacementTests authority/lifecycle targets.

Each named test represents the same-named historical target in Git blob
be2fa3caddf5848ffac59be17a1c695467b2f582. Historical modules are never imported;
obsolete per-row finding table tests are superseded by accepted 8a collections.
"""

import copy
import importlib.util
import io
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from test_hook_body_refs import PACKAGE, _Project
from workflow_lib.context_artifacts import (
    inspect_context_artifact,
    store_context_artifact,
)
from workflow_lib.context_preparation import compose_prepared
from workflow_lib.document_units import digest
from workflow_lib.hook_envelopes import (
    HOST_MESSAGE,
    HOST_OMITTED,
    OMITTED,
    load_control,
    project_control,
)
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

    def host(self, root, full, *, legacy=True):
        """Representation of ReplacementTests.host; historical blob be2fa3caddf5848ffac59be17a1c695467b2f582."""
        ref = store_context_artifact(root, full, {"owned-regression": "legacy-host"})
        wire = (
            {k: copy.deepcopy(v) for k, v in full.items() if k not in HOST_OMITTED}
            if legacy
            else project_control(full, omitted=HOST_OMITTED)
        )
        wire.update(
            artifact_ref=ref,
            reason_code="FULL_CONTEXT_REFERENCE",
            context_complete=False,
            message=HOST_MESSAGE,
        )
        return wire, ref

    def test_legacy_host(self):
        """Representation of ReplacementTests.test_legacy_host; historical blob be2fa3caddf5848ffac59be17a1c695467b2f582."""
        f = self.project(targets=1, host="claude", compact=True)
        # Obtain the exact complete host-event body for this owner session.
        # Re-encode only its historical markerless transport representation.
        from workflow_lib.host_hook import evaluate

        event = evaluate(f.repo, "owned-session", "SessionStart")
        if event.get("status") != "allow":
            raise RuntimeError("Owned host specimen setup refused: " + repr(event))
        full = inspect_context_artifact(
            f.root, event["brief"]["artifact_ref"]["artifact_id"]
        )
        wire, ref = self.host(f.root, full)
        parent_authority = {
            k: copy.deepcopy(v)
            for k, v in event["brief"].items()
            if k != "artifact_ref"
        }
        with self.subTest(case="shared-loader-hydrates"):
            self.assertEqual(
                self.successful_load(f.root, wire, expected=parent_authority), full
            )
        with self.subTest(case="public-loader-hydrates-and-refuses-foreign-scope"):
            self.assertEqual(self.successful_load(f.root, wire, expected=None), full)
        with self.subTest(case="public-loader-refuses-foreign-scope"):
            foreign = copy.deepcopy(full)
            foreign["run_id"] = "foreign-run"
            foreign_wire, _ = self.host(f.root, foreign)
            self.invalid(lambda: load_control(f.root, foreign_wire, expected=None))
        module_spec = importlib.util.spec_from_file_location(
            "owned_claude_adapter", PACKAGE / "adapters/claude-code/hook.py"
        )
        adapter = importlib.util.module_from_spec(module_spec)
        module_spec.loader.exec_module(adapter)
        payload = json.dumps(
            {
                "hook_event_name": "UserPromptSubmit",
                "cwd": str(f.repo),
                "session_id": "owned-session",
            }
        )
        for label in (
            "genuine-inspection",
            "missing-blocks",
            "corrupt-blocks",
            "inline-body-blocks",
        ):
            with self.subTest(case=label):
                candidate = copy.deepcopy(wire)
                if label == "missing-blocks":
                    candidate["artifact_ref"]["artifact_id"] = "f" * 64
                elif label == "corrupt-blocks":
                    Path(ref["artifact_ref"]).write_text("{}")
                elif label == "inline-body-blocks":
                    candidate["work_items"][0]["id"] = "forged"
                stdout, stderr = io.StringIO(), io.StringIO()
                reply = subprocess.CompletedProcess(
                    [],
                    0,
                    json.dumps({"status": "allow", "brief": candidate}).encode(),
                    b"",
                )
                # Substitute only the helper reply. Root discovery, source
                # verification and Git probes keep their real subprocess calls.
                real_run = subprocess.run
                stub_hits = 0

                def helper_reply(argv, *args, reply=reply, real_run=real_run, **kwargs):
                    nonlocal stub_hits
                    if (
                        isinstance(argv, list)
                        and len(argv) > 4
                        and argv[2] == str(PACKAGE / "skills/workflow/scripts/run.py")
                        and argv[3:5] == ["host", "hook-evaluate"]
                    ):
                        stub_hits += 1
                        return reply
                    return real_run(argv, *args, **kwargs)

                with (
                    patch.object(adapter.subprocess, "run", side_effect=helper_reply),
                    patch.object(
                        adapter.sys,
                        "stdin",
                        io.TextIOWrapper(io.BytesIO(payload.encode())),
                    ),
                    patch.object(adapter.sys, "stdout", stdout),
                    patch.object(adapter.sys, "stderr", stderr),
                    patch(
                        "workflow_lib.hook_envelopes.inspect_context_artifact",
                        wraps=inspect_context_artifact,
                    ) as inspector,
                ):
                    code = adapter.main()
                self.assertEqual(
                    stub_hits, 1, "hook-evaluate stub must be hit exactly once"
                )
                if label == "genuine-inspection":
                    self.assertEqual(code, 0, stderr.getvalue())
                    self.assertGreater(
                        inspector.call_count,
                        0,
                        "Claude adapter did not inspect markerless artifact_ref",
                    )
                else:
                    self.assertEqual(code, 2, stdout.getvalue())
                    self.assertEqual(
                        stdout.getvalue(), "", "Unverified context escaped the adapter"
                    )
                if label == "corrupt-blocks":
                    store_context_artifact(
                        f.root, full, {"owned-regression": "legacy-host"}
                    )

    def successful_load(self, *args, **kwargs):
        """Preserve historical success expectations; unexpected real refusals are assertions."""
        try:
            return load_control(*args, **kwargs)
        except WorkflowError as exc:
            self.fail(f"Expected successful legacy hydration; got {exc.code}: {exc}")
