"""V9S3-B-CODE-1 / REPAIR-3-TEST-5 coordinator-authorized regressions.

Authority: approved REPAIR-3B and this thread's s3 c1 decision. Existing tests
and pins are untouched. Current fixture helpers represent historical Revision6
blob 1a4ded142b6e3c15dcdafcdc378b8d6c1c2825f8; no historical module is imported.
The adversarial double changes only the adapter's untrusted helper reply. Its
locator, binding, artifact loading, validation and stdout path remain real.
"""

import copy
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import hook_v9_historical_facts as facts
import test_hook_authority_revision6 as revision6
from test_hook_body_refs import _Project
from workflow_lib.briefs import _size_and_estimate
from workflow_lib.context_artifacts import inspect_context_artifact
from workflow_lib.context_checkpoints import apply_context_delta, checkpoint_read
from workflow_lib.hook_envelopes import load_control
from workflow_lib.host_completion import host_brief
from workflow_lib.host_hook import evaluate
from workflow_lib.hosts import validate_binding
from workflow_lib.interactive_routing import prepare_delegation
from workflow_lib.native_runtime import invocation_context
from workflow_lib.store import WorkflowError


class CheckpointControlTests(unittest.TestCase):
    adapter = revision6.Revision6Tests.adapter
    decode_stdout = revision6.Revision6Tests.decode_stdout
    wire = revision6.Revision6Tests.wire
    cli_checked = revision6.Revision6Tests.cli_checked

    @classmethod
    def setUpClass(cls):
        cls.temporary = tempfile.TemporaryDirectory(prefix="owned-s3-c1-")
        cls.host = _Project(
            Path(cls.temporary.name) / "host", host="claude", compact=True
        )

    @classmethod
    def tearDownClass(cls):
        cls.temporary.cleanup()

    def genuine_full(self):
        event = evaluate(self.host.repo, "owned-session", "SessionStart")
        self.assertEqual(event["status"], "allow", event)
        full = inspect_context_artifact(
            self.host.root, event["brief"]["artifact_ref"]["artifact_id"]
        )
        self.assertEqual(full["context_mode"], "full")
        return full

    def refuse_mutation(self, path, mutation, field):
        full = copy.deepcopy(self.genuine_full())
        if mutation == "change-mode":
            full["context_mode"] = "worker-selected"
        elif mutation == "delete-mode":
            del full["context_mode"]
        else:
            full["checkpoint"]["allowed"] = True
        full = _size_and_estimate(
            full, full["budget"]["max_bytes"], full["budget"]["optional_omitted"]
        )
        wire = self.wire(self.host, full)
        if path == "public":
            error = None
            try:
                load_control(self.host.root, wire)
            except (WorkflowError, KeyError, ValueError, TypeError, OSError) as exc:
                error = exc
            self.assertIsInstance(
                error, WorkflowError, "Tampered generated controls must be refused"
            )
            self.assertEqual(error.code, "HOOK_REFERENCE_INVALID")
            self.assertEqual(error.details.get("field"), field)
        else:
            code, stdout, stderr = self.adapter(
                self.host, "SessionStart", reply={"status": "allow", "brief": wire}
            )
            self.assertEqual(code, 2, "Adapter forwarded tampered controls: " + stdout)
            self.assertEqual(stdout, "")
            self.assertEqual(stderr, "DevFlow: HOOK_REFERENCE_INVALID: " + field + "\n")

    def test_public_changed_context_mode(self):
        self.refuse_mutation("public", "change-mode", "context_mode")

    def test_public_deleted_context_mode(self):
        self.refuse_mutation("public", "delete-mode", "context_mode")

    def test_public_added_checkpoint_control(self):
        self.refuse_mutation("public", "add-control", "checkpoint.allowed")

    def test_adapter_changed_context_mode(self):
        self.refuse_mutation("adapter", "change-mode", "context_mode")

    def test_adapter_deleted_context_mode(self):
        self.refuse_mutation("adapter", "delete-mode", "context_mode")

    def test_adapter_added_checkpoint_control(self):
        self.refuse_mutation("adapter", "add-control", "checkpoint.allowed")

    def test_valid_full_public_and_adapter(self):
        full = self.genuine_full()
        wire = self.wire(self.host, full)
        self.assertEqual(load_control(self.host.root, wire), full)
        code, stdout, stderr = self.adapter(
            self.host, "SessionStart", reply={"status": "allow", "brief": wire}
        )
        self.assertEqual(code, 0, stderr)
        out = self.decode_stdout(stdout)
        self.assertEqual(
            inspect_context_artifact(
                self.host.root, out["artifact_ref"]["artifact_id"]
            ),
            full,
        )

    def test_valid_delta_public_and_adapter(self):
        f = self.host
        code, stdout, stderr = self.adapter(f, "SessionStart")
        self.assertEqual(code, 0, stderr)
        first = self.decode_stdout(stdout)
        base = inspect_context_artifact(f.root, first["artifact_ref"]["artifact_id"])
        f.cli(
            "host",
            "task-bind",
            "--file",
            str(
                f.request(
                    {
                        "binding_id": "owner",
                        "revision": 1,
                        "task_id": "s3-c1-delta",
                        "scope": "item",
                        "item_id": "W1",
                        "token": f.run()["active_attempt"]["token"],
                    }
                )
            ),
        )
        code, stdout, stderr = self.adapter(f, "UserPromptSubmit")
        self.assertEqual(code, 0, stderr)
        wire = self.decode_stdout(stdout)
        delta = inspect_context_artifact(f.root, wire["artifact_ref"]["artifact_id"])
        self.assertEqual(delta["context_mode"], "delta")
        self.assertEqual(load_control(f.root, wire), delta)
        rebuilt = apply_context_delta(base, delta)
        self.assertEqual(rebuilt["task_view"]["units"], base["task_view"]["units"])

    def assert_findings(self, f, returned, expected):
        self.assertIsInstance(returned, dict)
        body = returned.get("brief", returned)
        if "artifact_ref" in body or "full_result_artifact_id" in body:
            body = load_control(f.root, body)
        self.assertEqual(body.get("unresolved_findings"), expected)
        return body

    def test_all_consumer_returned_finding_bodies(self):
        rows = copy.deepcopy(facts.FINDINGS) + facts.finding_rows(2)
        for row in rows[4:]:
            row["item_id"] = "REPAIR-2"
        with tempfile.TemporaryDirectory(prefix="owned-c1-consumers-") as tmp:
            f = revision6._FindingProject(
                Path(tmp), host="claude", compact=True, findings=rows
            )
            first = self.cli_checked(
                f,
                "run",
                "next",
                "--run-id",
                "bounded-fixture",
                "--item",
                "W1",
                "--max-bytes",
                "40000",
            )
            self.assert_findings(f, first, rows)
            self.assertEqual(f.run()["unresolved_findings"], rows)
            self.cli_checked(
                f,
                "run",
                "abandon",
                "--run-id",
                "bounded-fixture",
                "--attempt-id",
                f.run()["active_attempt"]["token"],
            )
            retry = self.cli_checked(
                f,
                "run",
                "retry",
                "--run-id",
                "bounded-fixture",
                "--item",
                "W1",
                "--max-bytes",
                "40000",
            )
            self.assert_findings(f, retry, rows)
            self.assert_findings(
                f,
                self.cli_checked(
                    f,
                    "run",
                    "brief",
                    "--run-id",
                    "bounded-fixture",
                    "--item",
                    "W1",
                    "--max-bytes",
                    "40000",
                ),
                rows,
            )
            state = f.state("owner")
            binding = validate_binding(state["data"], "owner", 1)
            view = host_brief(
                state["data"],
                binding,
                control_root=f.root,
                max_bytes=40000,
                authoritative_state=state,
            )
            self.assert_findings(f, view, rows)
            scope = {
                "consumer_id": "s3-c1-findings",
                "run_id": "bounded-fixture",
                "binding_id": "owner",
                "session_id": "owned-session",
                "revision": 1,
                "stage": view["stage"],
                "role": "implementer",
                "task_ids": ["W1"],
            }
            full = checkpoint_read(f.root, view, scope, full=True)
            self.assert_findings(f, full, rows)
            delta = checkpoint_read(f.root, view, scope, since=full["checkpoint"]["id"])
            self.assert_findings(f, delta, rows)
            rebuilt = apply_context_delta(full, delta)
            self.assert_findings(f, rebuilt, rows)
            native = invocation_context(
                binding,
                "implementation",
                rebuilt,
                "Inspect every retained finding.",
                40000,
            )
            native_view = json.loads(
                native["prompt"]
                .split("Scoped authoritative brief:\n", 1)[1]
                .split("\nTask:\n", 1)[0]
            )
            self.assert_findings(f, native_view, rows)
            task = {
                "schema_version": 1,
                "task_id": "s3-c1-delegation",
                "run_id": "bounded-fixture",
                "stage": "implementation",
                "actor_id": "owned-fixture-implementer",
                "item_id": "W1",
                "kind": "implementation",
                "scope": ["fixture_cases.py"],
                "required_output": "Inspect complete finding intent.",
                "complexity": "bounded",
                "uncertainty": "resolved",
                "consequence": "ordinary",
                "evidence_refs": ["spec:" + f.spec_hash + "#R1"],
                "origin": "plan",
            }
            delegated = prepare_delegation(
                f.root,
                {
                    "binding_id": "owner",
                    "revision": 1,
                    "invocation_id": "s3-c1-delegation",
                    "stage": "implementation",
                    "execution_path": "interactive-nonfork",
                    "prompt": "Inspect all findings.",
                    "context_max_bytes": 40000,
                    "task": task,
                },
            )
            self.assertFalse(delegated["dispatch"])
            prompt = delegated["worker_input"]["prompt"]
            delegated_view = json.loads(
                prompt.split("Scoped authoritative brief:\n", 1)[1].split(
                    "\nTask:\n", 1
                )[0]
            )
            self.assert_findings(f, delegated_view, rows)
            code, stdout, stderr = self.adapter(f, "SessionStart")
            self.assertEqual(code, 0, stderr)
            self.assert_findings(f, self.decode_stdout(stdout), rows)
            self.assertLessEqual(len(stdout.encode()), 8192)
            self.assertFalse(f.run().get("effects"))
            self.assertFalse(f.run().get("native_invocations"))

    def test_retained_operation_base_hash_must_match_stored_base(self):
        # hook_envelopes.py :317: the parent's retained delta operation names the base
        # document hash it captured. A record whose captured hash disagrees with the
        # stored base checkpoint is refused even though every returned field and the
        # stored snapshots are genuine.
        import workflow_lib.host_hook as host_hook

        real_brief = host_hook.host_brief

        def misrecorded(*args, **kwargs):
            operation = kwargs.get("checkpoint_operation")
            if operation is not None and operation.get("base_id") is not None:
                operation["base_document_hash"] = "f" * 64
            return real_brief(*args, **kwargs)

        with tempfile.TemporaryDirectory(prefix="owned-c1-op-base-") as tmp:
            f = _Project(Path(tmp), host="claude", compact=True)
            first = evaluate(f.repo, "owned-session", "SessionStart")
            self.assertEqual(first["status"], "allow", first)
            f.cli(
                "host",
                "task-bind",
                "--file",
                str(
                    f.request(
                        {
                            "binding_id": "owner",
                            "revision": 1,
                            "task_id": "c1-op-base",
                            "scope": "item",
                            "item_id": "W1",
                            "token": f.run()["active_attempt"]["token"],
                        }
                    )
                ),
            )
            with patch.object(host_hook, "host_brief", side_effect=misrecorded):
                event = evaluate(f.repo, "owned-session", "UserPromptSubmit")
            self.assertEqual(event["status"], "allow", event)
            delta = inspect_context_artifact(
                f.root, event["brief"]["artifact_ref"]["artifact_id"]
            )
            self.assertEqual(delta["context_mode"], "delta")
            self.assertNotEqual(delta["checkpoint"]["base_document_hash"], "f" * 64)
            error = None
            try:
                load_control(f.root, event["brief"])
            except WorkflowError as exc:
                error = exc
            self.assertIsInstance(
                error, WorkflowError, "Misrecorded retained operation was accepted"
            )
            self.assertEqual(error.code, "HOOK_REFERENCE_INVALID")
            self.assertEqual(error.details.get("field"), "checkpoint.base_document_hash")
            code, stdout, stderr = self.adapter(
                f, reply={"status": "allow", "brief": event["brief"]}
            )
            self.assertEqual(code, 2, "Adapter forwarded delta of a misrecorded operation")
            self.assertEqual(stdout, "")
            self.assertEqual(
                stderr, "DevFlow: HOOK_REFERENCE_INVALID: checkpoint.base_document_hash\n"
            )
