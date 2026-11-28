"""Current-schema A2 representations of eight Revision6Tests targets.

Every test below represents its same-named historical target from
1a4ded142b6e3c15dcdafcdc378b8d6c1c2825f8 (test_hook_authority_revision6.py).
A2 obligations remain unchanged. B adds current-schema representations of its
historical retained/adapter/default-budget targets. Historical files are never
imported, and no old-table assertion is introduced.
"""

import copy
import hashlib
import importlib.util
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

import hook_v9_historical_facts as replacement
import test_hook_body_refs as body_refs
import test_hook_control_collections as collections
import test_hook_parent_authority as authority
from workflow_lib.context_artifacts import (
    inspect_context_artifact,
    store_context_artifact,
)
from workflow_lib.context_preparation import _identity, compose_prepared
from workflow_lib.document_units import canonical, digest
from workflow_lib.hook_envelopes import (
    HOST_MESSAGE,
    HOST_OMITTED,
    load_control,
    project_control,
)
from workflow_lib.host_completion import host_brief
from workflow_lib.host_hook import evaluate
from workflow_lib.hosts import validate_binding
from workflow_lib.lifecycle_hooks import _prepared_response
from workflow_lib.storage_access import read_current
from workflow_lib.store import WorkflowError, transact
from workflow_lib.task_views import _measure_view


class _OptionalProject(body_refs._Project):
    def cli(self, *args, **kwargs):
        if args[:2] == ("host", "init"):
            (self.repo / "optional.md").write_text(
                "Parent-owned optional instructions.\n"
            )
            (self.repo / "optional-dependency.md").write_text(
                "Parent-owned dependency constraint.\n"
            )
            self.git("add", "optional.md", "optional-dependency.md")
            self.git("commit", "-qm", "Owned optional document inputs")
        return super().cli(*args, **kwargs)


PACKAGE = body_refs.PACKAGE
MEASUREMENTS = []


class _FindingProject(body_refs._Project):
    def __init__(self, *args, findings=None, **kwargs):
        self.initial_findings = copy.deepcopy(findings or replacement.FINDINGS)
        super().__init__(*args, active=False, **kwargs)

    def cli(self, *args, **kwargs):
        if args[:2] == ("run", "start"):
            state = read_current(self.root)
            transact(
                self.root,
                state["version"],
                "owned-revision6-initial-findings",
                {
                    "kind": "fixture",
                    "payload": {"unresolved_findings": self.initial_findings},
                },
            )
        return super().cli(*args, **kwargs)


class Revision6Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temporary = tempfile.TemporaryDirectory(prefix="owned-v9r2-r6-")
        base = Path(cls.temporary.name)
        cls.standard = body_refs._Project(base / "standard", targets=1)
        cls.optional = _OptionalProject(base / "optional", targets=1)
        cls.host = body_refs._Project(base / "host", host="claude", compact=True)
        extra = replacement.finding_rows(2)
        for row in extra:
            row["item_id"] = "REPAIR-2"
        cls.rows = copy.deepcopy(replacement.FINDINGS) + extra
        cls.findings = _FindingProject(
            base / "findings", host="claude", compact=True, findings=cls.rows
        )

    @classmethod
    def tearDownClass(cls):
        cls.temporary.cleanup()

    def setUp(self):
        self.fixture = self.standard

    publish_task = authority.AuthorityTests.publish_task
    receive = authority.AuthorityTests.receive

    def renew(self, prepared, payload=None, scope=None, bindings=None):
        payload = copy.deepcopy(payload if payload is not None else prepared.payload)
        scope = copy.deepcopy(scope if scope is not None else prepared.scope)
        payload["scope"] = copy.deepcopy(scope)
        bindings = copy.deepcopy(
            bindings if bindings is not None else prepared.source_bindings
        )
        bindings["envelope_hash"] = digest(payload["envelope"])
        return replace(
            prepared,
            payload=payload,
            scope=scope,
            source_bindings=bindings,
            binding_hash=_identity(
                prepared.root, prepared.journal_version, scope, payload, bindings
            ),
        )

    def invalid(self, call, field=None):
        """Representation of Revision6Tests.invalid; historical blob 1a4ded142b6e3c15dcdafcdc378b8d6c1c2825f8."""
        with self.assertRaises(WorkflowError) as caught:
            call()
        self.assertEqual(caught.exception.code, "HOOK_REFERENCE_INVALID")
        self.assertTrue(
            caught.exception.details.get("field"), "Refusal must name the exact field"
        )
        if field is not None:
            self.assertEqual(caught.exception.details["field"], field)

    def optional_parent(self, *, existing=()):
        prepared = self.standard.prepare(style="run")
        self.addCleanup(prepared.release)
        payload = copy.deepcopy(prepared.payload)
        payload["selection"]["optional_slices"] = ["a", "b"]
        payload["envelope"]["context"]["values"].update(a="A" * 1024, b="B" * 1024)
        payload["envelope"]["context"]["provenance"].update(
            a="owned-parent", b="owned-parent"
        )
        for key in existing:
            payload["envelope"]["context"]["values"].pop(key, None)
            payload["envelope"]["context"]["provenance"].pop(key, None)
        payload["envelope"]["budget"]["optional_omitted"] = list(existing)
        return self.renew(prepared, payload)

    def test_existing_omission_cannot_be_deleted(self):
        prepared = self.optional_parent(existing=["a"])
        full = compose_prepared(prepared.payload)
        full["budget"]["optional_omitted"] = []
        self.invalid(lambda: self.receive(prepared, full))

    def test_existing_omissions_cannot_be_reordered(self):
        prepared = self.optional_parent(existing=["a", "b"])
        full = compose_prepared(prepared.payload)
        full["budget"]["optional_omitted"] = ["b", "a"]
        self.invalid(lambda: self.receive(prepared, full))

    def test_two_stage_necessary_omission(self):
        prepared = self.optional_parent(existing=["a"])
        full = compose_prepared(prepared.payload)
        without = copy.deepcopy(full)
        without["context"]["values"].pop("b")
        without["context"]["provenance"].pop("b")
        enough = _measure_view(
            {k: v for k, v in without.items() if k != "task_view"},
            without["task_view"],
            40000,
            ["a", "b"],
            optional_slices=["a", "b"],
        )
        limit = (len(canonical(full)) + len(canonical(enough))) // 2
        payload = copy.deepcopy(prepared.payload)
        payload["envelope"]["budget"]["max_bytes"] = limit
        prepared = self.renew(
            prepared, payload, {**prepared.scope, "context_max_bytes": limit}
        )
        actual = compose_prepared(prepared.payload)
        self.assertEqual(actual["budget"]["optional_omitted"], ["a", "b"])
        response = self.receive(prepared, actual)
        self.assertEqual(response["status"], "allow", response)
        from workflow_lib.hook_envelopes import load_control

        loaded = load_control(self.standard.root, response["result"])
        self.assertEqual(loaded["budget"]["optional_omitted"], ["a", "b"])
        self.assertNotIn("a", loaded["context"]["values"])
        self.assertNotIn("b", loaded["context"]["values"])

    def optional_documents_parent(self):
        self.fixture = self.optional
        prepared = self.optional.prepare(style="run")
        self.addCleanup(prepared.release)
        payload = copy.deepcopy(prepared.payload)
        bindings = copy.deepcopy(prepared.source_bindings)
        for sid, name, dependencies in [
            ("owned.optional", "optional.md", ["owned.dependency"]),
            ("owned.dependency", "optional-dependency.md", []),
        ]:
            payload["sources"][sid] = {"root": str(self.optional.repo), "path": name}
            payload["policy"]["sources"][sid] = {
                "path": name,
                "selector": {"kind": "whole"},
                "dependencies": dependencies,
            }
            source_path = (self.optional.repo / name).resolve()
            bindings["files"][str(source_path)] = hashlib.sha256(
                source_path.read_bytes()
            ).hexdigest()
        payload["selection"]["documents"].append(
            {"source_id": "owned.optional", "required": False}
        )
        return self.renew(prepared, payload, bindings=bindings)

    def test_optional_dependency_is_preserved(self):
        prepared = self.optional_documents_parent()
        full = compose_prepared(prepared.payload)
        optional = [unit for unit in full["task_view"]["units"] if not unit["required"]]
        self.assertEqual(
            {unit["source_id"] for unit in optional},
            {"owned.optional", "owned.dependency"},
        )
        response = self.receive(prepared, full)
        self.assertEqual(response["status"], "allow", response)

    def test_optional_units_cannot_interleave_mandatory_order(self):
        prepared = self.optional_documents_parent()
        full = compose_prepared(prepared.payload)
        rows = full["task_view"]["units"]
        row = next(unit for unit in rows if not unit["required"])
        rows.remove(row)
        rows.insert(0, row)
        self.invalid(lambda: self.receive(prepared, full))

    def test_ambiguous_slice_document_namespace_refuses(self):
        prepared = self.optional_documents_parent()
        payload = copy.deepcopy(prepared.payload)
        payload["selection"]["optional_slices"] = ["owned.optional"]
        payload["envelope"]["context"]["values"]["owned.optional"] = (
            "Ambiguous optional slice."
        )
        payload["envelope"]["context"]["provenance"]["owned.optional"] = "owned-parent"
        prepared = self.renew(prepared, payload)
        full = compose_prepared(prepared.payload)
        self.invalid(lambda: self.receive(prepared, full))

    def telemetry_variants(self):
        prepared = self.standard.prepare(style="run")
        self.addCleanup(prepared.release)
        base = compose_prepared(prepared.payload)
        paths = {
            str((Path(source["root"]) / source["path"]).resolve())
            for source in prepared.payload["sources"].values()
        }
        rows = []
        for cache in ("hit", "miss"):
            for calls in (1, 3 * len(paths)):
                variant = copy.deepcopy(base)
                variant["task_view"].update(cache_outcome=cache, retrieval_calls=calls)
                rows.append(self.publish_task(prepared, variant))
        return prepared, rows

    def test_telemetry_native_boundary_is_invariant(self):
        from workflow_lib.native_runtime import invocation_context

        _prepared, rows = self.telemetry_variants()
        binding = self.standard.state("owner")["data"]["host_bindings"]["owner"]
        sizes = [
            invocation_context(binding, "review", row, "Owned boundary.", 131072)[
                "known_text_bytes"
            ]
            for row in rows
        ]
        boundary = min(sizes)
        outcomes = []
        for row in rows:
            try:
                invocation_context(binding, "review", row, "Owned boundary.", boundary)
                outcomes.append("allow")
            except WorkflowError as exc:
                if exc.code != "NATIVE_CONTEXT_OVERFLOW":
                    raise
                outcomes.append(exc.code)
        self.assertEqual(
            len(set(outcomes)),
            1,
            {"boundary": boundary, "actual_bytes": sizes, "outcomes": outcomes},
        )
        for row in rows:
            self.assertLess(
                invocation_context(
                    binding, "review", row, "Owned boundary.", max(sizes) + 1024
                )["known_text_bytes"],
                max(sizes) + 1024,
            )

    def test_telemetry_budget_boundary_is_invariant(self):
        from workflow_lib.context_preparation import finish_prepared

        prepared, rows = self.telemetry_variants()
        finished = [finish_prepared(prepared, row, worker_ms=0) for row in rows]
        boundary = min(value["budget"]["serialized_bytes"] for value in finished)
        payload = copy.deepcopy(prepared.payload)
        payload["envelope"]["budget"]["max_bytes"] = boundary
        bounded = self.renew(
            prepared, payload, {**prepared.scope, "context_max_bytes": boundary}
        )
        outcomes = []
        for row in rows:
            try:
                finish_prepared(bounded, row, worker_ms=0)
                outcomes.append("allow")
            except WorkflowError as exc:
                if exc.code != "CONTEXT_BUDGET_EXCEEDED":
                    raise
                outcomes.append(exc.code)
        self.assertEqual(
            len(set(outcomes)), 1, {"boundary": boundary, "outcomes": outcomes}
        )
        enough = max(value["budget"]["serialized_bytes"] for value in finished) + 1024
        payload = copy.deepcopy(prepared.payload)
        payload["envelope"]["budget"]["max_bytes"] = enough
        admitted = self.renew(
            prepared, payload, {**prepared.scope, "context_max_bytes": enough}
        )
        for row in rows:
            self.assertLess(
                finish_prepared(admitted, row, worker_ms=0)["budget"][
                    "serialized_bytes"
                ],
                enough,
            )

    def entry(self, f, p=None, full=None):
        """Representation of Revision6Tests.entry; historical blob 1a4ded142b6e3c15dcdafcdc378b8d6c1c2825f8."""
        # Owned fixture inspection only; production selection never uses IPC keys.
        scope = p.scope if p is not None else full
        version = (
            p.journal_version
            if p is not None
            else full["preparation"]["journal_version"]
        )
        key = p.binding_hash if p is not None else full["preparation"]["binding_hash"]
        binding = scope.get("binding_id")
        identity = {
            "kind": "binding" if binding is not None else "run",
            "id": binding if binding is not None else scope["run_id"],
            "revision": scope.get("revision"),
            "journal_version": version,
        }
        path = (
            f.root / "context-verification-inputs" / digest(identity) / (key + ".json")
        )
        if not path.is_file():
            return None
        wrapper = json.loads(path.read_bytes())
        return {"path": str(path), "input_digest": wrapper["content_hash"]}

    def retained_path(self, f, entry):
        """Representation of Revision6Tests.retained_path; historical blob 1a4ded142b6e3c15dcdafcdc378b8d6c1c2825f8."""
        return Path(entry["path"])

    def owner_event(self):
        """Representation of Revision6Tests.owner_event; historical blob 1a4ded142b6e3c15dcdafcdc378b8d6c1c2825f8."""
        event = evaluate(self.host.repo, "owned-session", "SessionStart")
        if event.get("status") != "allow":
            raise RuntimeError("Owned genuine host setup refused: " + repr(event))
        full = inspect_context_artifact(
            self.host.root, event["brief"]["artifact_ref"]["artifact_id"]
        )
        return event, full

    def wire(self, f, full):
        """Representation of Revision6Tests.wire; historical blob 1a4ded142b6e3c15dcdafcdc378b8d6c1c2825f8."""
        ref = store_context_artifact(f.root, full, {"owned-revision6": "host-reply"})
        wire = {k: copy.deepcopy(v) for k, v in full.items() if k not in HOST_OMITTED}
        wire.update(
            artifact_ref=ref,
            reason_code="FULL_CONTEXT_REFERENCE",
            context_complete=False,
            message=HOST_MESSAGE,
        )
        return wire

    def adapter(self, f, event="UserPromptSubmit", reply=None):
        """Representation of Revision6Tests.adapter; historical blob 1a4ded142b6e3c15dcdafcdc378b8d6c1c2825f8."""
        spec = importlib.util.spec_from_file_location(
            "owned_revision6_adapter", PACKAGE / "adapters/claude-code/hook.py"
        )
        adapter = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(adapter)
        payload = {
            "hook_event_name": event,
            "cwd": str(f.repo),
            "session_id": "owned-session",
        }
        stdout, stderr = io.StringIO(), io.StringIO()
        real_run = subprocess.run
        hits = 0
        self.adapter_decisions = []

        def helper(argv, *args, **kwargs):
            nonlocal hits
            if (
                isinstance(argv, list)
                and len(argv) > 4
                and argv[2] == str(PACKAGE / "skills/workflow/scripts/run.py")
                and argv[3:5] == ["host", "hook-evaluate"]
            ):
                hits += 1
                response = (
                    subprocess.CompletedProcess(
                        argv, 0, json.dumps(reply).encode(), b""
                    )
                    if reply is not None
                    else real_run(argv, *args, **kwargs)
                )
                self.adapter_decisions.append(json.loads(response.stdout))
                return response
            return real_run(argv, *args, **kwargs)

        with (
            patch.object(adapter.subprocess, "run", side_effect=helper),
            patch.object(
                adapter.sys,
                "stdin",
                io.TextIOWrapper(io.BytesIO(json.dumps(payload).encode())),
            ),
            patch.object(adapter.sys, "stdout", stdout),
            patch.object(adapter.sys, "stderr", stderr),
        ):
            code = adapter.main()
        self.assertEqual(
            hits, 1, "The actual hook-evaluate boundary must be hit exactly once"
        )
        return code, stdout.getvalue(), stderr.getvalue()

    def decode_stdout(self, text):
        """Representation of Revision6Tests.decode_stdout; historical blob 1a4ded142b6e3c15dcdafcdc378b8d6c1c2825f8."""
        self.assertTrue(text, "Expected actual adapter context, received empty stdout")
        outer = json.loads(text)
        context = outer["hookSpecificOutput"]["additionalContext"]
        self.assertTrue(context.startswith("DevFlow resume: "))
        return json.loads(context[len("DevFlow resume: ") :])

    def cli_checked(self, f, *args):
        """Representation of Revision6Tests.cli_checked; historical blob 1a4ded142b6e3c15dcdafcdc378b8d6c1c2825f8."""
        f.serial += 1
        cmd = [
            sys.executable,
            "-B",
            str(body_refs.ENTRY),
            *args,
            "--root",
            str(f.root),
            "--operation-id",
            "owned-r6-consumer-" + str(f.serial),
        ]
        if args[:2] == ("run", "brief"):
            cmd = cmd[:-2]  # Read-only brief has no operation-id argument.
        result = subprocess.run(
            cmd, cwd=f.repo, capture_output=True, text=True, timeout=30, check=False
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return json.loads(result.stdout)

    def test_public_generated_controls(self):
        """Representation of Revision6Tests.test_public_generated_controls; historical blob 1a4ded142b6e3c15dcdafcdc378b8d6c1c2825f8."""
        _, original = self.owner_event()
        mutations = [
            ("journal-version", lambda v: v["preparation"].update(journal_version=-1)),
            ("binding-hash", lambda v: v["preparation"].update(binding_hash="f" * 64)),
            ("preparation-addition", lambda v: v["preparation"].update(allowed=True)),
            (
                "known-root-addition",
                lambda v: v.update(authorization_scope={"allowed": True}),
            ),
        ]
        for name, mutate in mutations:
            with self.subTest(case=name):
                changed = copy.deepcopy(original)
                mutate(changed)
                self.invalid(
                    lambda changed=changed: load_control(
                        self.host.root, self.wire(self.host, changed)
                    )
                )

    def test_projected_parent_rejects_added_controls(self):
        """Representation of Revision6Tests.test_projected_parent_rejects_added_controls; historical blob 1a4ded142b6e3c15dcdafcdc378b8d6c1c2825f8."""
        event, original = self.owner_event()
        parent = {
            k: copy.deepcopy(v)
            for k, v in event["brief"].items()
            if k != "artifact_ref"
        }
        changed = copy.deepcopy(original)
        changed["authorization_scope"] = {"allowed": True}
        self.invalid(
            lambda: load_control(
                self.host.root, self.wire(self.host, changed), expected=parent
            ),
            "authorization_scope",
        )

    def test_adapter_valid_sibling_binding(self):
        """Representation of Revision6Tests.test_adapter_valid_sibling_binding; historical blob 1a4ded142b6e3c15dcdafcdc378b8d6c1c2825f8."""
        self.owner_event()
        f = self.host
        state = f.state("reviewer")
        binding = validate_binding(state["data"], "reviewer", 1)
        # The sibling is a real supported, explicitly bounded 40-KB review
        # result. No refusal assertion relies on the former host default.
        sibling = host_brief(
            state["data"],
            binding,
            control_root=f.root,
            max_bytes=40000,
            stage_override="review",
            authoritative_state=state,
        )
        wire = self.wire(f, sibling)
        self.assertEqual(load_control(f.root, wire, expected=sibling), sibling)
        code, stdout, stderr = self.adapter(f, reply={"status": "allow", "brief": wire})
        self.assertEqual(code, 2, stdout)
        self.assertEqual(stdout, "")
        self.assertIn("HOOK_REFERENCE_INVALID", stderr)
        self.assertIn("scope.binding_id", stderr)

    def test_parent_record_precedes_worker_and_excludes_returned_bytes(self):
        """Representation of Revision6Tests.test_parent_record_precedes_worker_and_excludes_returned_bytes; historical blob 1a4ded142b6e3c15dcdafcdc378b8d6c1c2825f8."""
        f = self.standard
        p = f.prepare(style="run")
        self.addCleanup(p.release)
        entry = self.entry(f, p=p)
        self.assertIsNotNone(
            entry, "Parent preparation must publish immutable inputs before dispatch"
        )
        self.assertEqual(
            read_current(f.root, run_id="bounded-fixture")["version"], p.journal_version
        )
        path = self.retained_path(f, entry)
        before = path.read_bytes()
        record = json.loads(before)["value"]
        self.assertEqual(
            set(record),
            {
                "schema_version",
                "envelope",
                "selection",
                "scope",
                "preparation_identity",
            },
        )
        self.assertEqual(record["envelope"], p.payload["envelope"])
        self.assertEqual(record["scope"], p.scope)
        self.assertEqual(digest(record), entry["input_digest"])
        full = compose_prepared(p.payload)
        full["preparation"]["worker_canary"] = (
            "worker-only-canary-must-never-enter-retained-input"
        )
        ref = store_context_artifact(f.root, full, {"owned-revision6": "worker-canary"})
        reply = {
            "status": "allow",
            "reason_code": "HOOK_COMPLETE",
            "result": {
                **project_control(full),
                "full_result_artifact_id": ref["artifact_id"],
            },
            "source_hashes": full["task_view"]["source_hashes"],
            "configuration_hash": digest(p.payload["policy"]),
            "artifact_refs": [ref],
        }
        worker = f.root / "r6-worker.py"
        worker.write_text(
            "import json,sys\nsys.stdin.readline()\nprint("
            + repr(json.dumps(reply))
            + ")\n"
        )
        from workflow_lib.lifecycle_hooks import _dispatch_worker

        boundaries = []

        def observed(*args, **kwargs):
            boundaries.append((self.entry(f, p=p), path.read_bytes()))
            return _dispatch_worker(*args, **kwargs)

        with (
            patch("workflow_lib.lifecycle_hooks.WORKER_PATH", worker),
            patch(
                "workflow_lib.lifecycle_hooks._dispatch_worker", side_effect=observed
            ),
        ):
            self.invalid(lambda: _prepared_response(f.root, p))
        self.assertEqual(boundaries, [(entry, before)])
        self.assertEqual(path.read_bytes(), before)
        self.assertEqual(self.entry(f, p=p), entry)
        self.assertNotIn(b"worker-only-canary", before)

    def test_tampered_retained_input(self):
        """Representation of Revision6Tests.test_tampered_retained_input; historical blob 1a4ded142b6e3c15dcdafcdc378b8d6c1c2825f8."""
        _, full = self.owner_event()
        f = self.host
        entry = self.entry(f, full=full)
        if entry is None:
            # Baseline has no retained parent input; missing independent
            # authority must refuse rather than silently self-authorize.
            self.invalid(lambda: load_control(f.root, self.wire(f, full)))
            return
        path = self.retained_path(f, entry)
        raw = path.read_bytes()
        try:
            changed = json.loads(raw)
            changed["value"]["scope"]["context_max_bytes"] += 1
            path.write_text(json.dumps(changed))
            self.invalid(
                lambda: load_control(f.root, self.wire(f, full)),
                "preparation.retained_inputs.digest",
            )
        finally:
            path.write_bytes(raw)

    def test_deleted_retained_input(self):
        """Representation of Revision6Tests.test_deleted_retained_input; historical blob 1a4ded142b6e3c15dcdafcdc378b8d6c1c2825f8."""
        _, full = self.owner_event()
        f = self.host
        entry = self.entry(f, full=full)
        if entry is None:
            self.invalid(lambda: load_control(f.root, self.wire(f, full)))
            return
        path = self.retained_path(f, entry)
        raw = path.read_bytes()
        path.unlink()
        try:
            self.invalid(lambda: load_control(f.root, self.wire(f, full)))
        finally:
            path.write_bytes(raw)

    def test_identical_preparation_retains_immutable_record(self):
        """Representation of Revision6Tests.test_identical_preparation_retains_immutable_record; historical blob 1a4ded142b6e3c15dcdafcdc378b8d6c1c2825f8."""
        _, original = self.owner_event()
        entry = self.entry(self.host, full=original)
        self.assertIsNotNone(entry)
        path = self.retained_path(self.host, entry)
        before = (path.read_bytes(), path.stat().st_mtime_ns)
        self.owner_event()
        self.assertEqual(
            load_control(self.host.root, self.wire(self.host, original)), original
        )
        self.assertEqual((path.read_bytes(), path.stat().st_mtime_ns), before)

    def test_other_binding_retained_input(self):
        """Representation of Revision6Tests.test_other_binding_retained_input; historical blob 1a4ded142b6e3c15dcdafcdc378b8d6c1c2825f8."""
        _, full = self.owner_event()
        f = self.host
        state = f.state("reviewer")
        binding = validate_binding(state["data"], "reviewer", 1)
        other = host_brief(
            state["data"],
            binding,
            control_root=f.root,
            max_bytes=40000,
            stage_override="review",
            authoritative_state=state,
        )
        changed = copy.deepcopy(full)
        changed["preparation"]["binding_hash"] = other["preparation"]["binding_hash"]
        changed["preparation"]["journal_version"] = other["preparation"][
            "journal_version"
        ]
        self.invalid(lambda: load_control(f.root, self.wire(f, changed)))

    def test_retained_input_confinement(self):
        """Representation of Revision6Tests.test_retained_input_confinement; historical blob 1a4ded142b6e3c15dcdafcdc378b8d6c1c2825f8."""
        _, full = self.owner_event()
        f = self.host
        entry = self.entry(f, full=full)
        if entry is None:
            self.invalid(lambda: load_control(f.root, self.wire(f, full)))
            return
        if os.name == "nt":
            return  # Native NTFS symlink privilege is external.
        path = self.retained_path(f, entry)
        raw = path.read_bytes()
        outside = f.repo / "not-retained.json"
        outside.write_bytes(raw)
        path.unlink()
        path.symlink_to(outside)
        try:
            self.invalid(lambda: load_control(f.root, self.wire(f, full)))
        finally:
            path.unlink()
            path.write_bytes(raw)
            outside.unlink()

    def test_stale_parent_source_refuses(self):
        """Representation of Revision6Tests.test_stale_parent_source_refuses; historical blob 1a4ded142b6e3c15dcdafcdc378b8d6c1c2825f8."""
        _, full = self.owner_event()
        f = self.host
        path = f.repo / "docs/spec.md"
        raw = path.read_bytes()
        try:
            path.write_bytes(raw + b"\nUnapproved source drift.\n")
            self.invalid(lambda: load_control(f.root, self.wire(f, full)))
        finally:
            path.write_bytes(raw)

    def test_adapter_delta_and_altered_base(self):
        """Representation of Revision6Tests.test_adapter_delta_and_altered_base; historical blob 1a4ded142b6e3c15dcdafcdc378b8d6c1c2825f8."""
        f = self.host
        code, stdout, stderr = self.adapter(f, "SessionStart")
        self.assertEqual(code, 0, stderr)
        first = self.decode_stdout(stdout)
        base = inspect_context_artifact(f.root, first["artifact_ref"]["artifact_id"])
        state = f.state("owner")
        owner = state["data"]["host_bindings"]["owner"]
        token = f.run()["active_attempt"]["token"]
        f.cli(
            "host",
            "task-bind",
            "--file",
            str(
                f.request(
                    {
                        "binding_id": "owner",
                        "revision": owner["revision"],
                        "task_id": "r6-delta-change",
                        "scope": "item",
                        "item_id": "W1",
                        "token": token,
                    }
                )
            ),
        )
        code, stdout, stderr = self.adapter(f, "UserPromptSubmit")
        self.assertEqual(code, 0, stderr)
        wire = self.decode_stdout(stdout)
        delta = inspect_context_artifact(f.root, wire["artifact_ref"]["artifact_id"])
        self.assertEqual(delta["context_mode"], "delta")
        from workflow_lib.context_checkpoints import apply_context_delta

        rebuilt = apply_context_delta(base, delta)
        self.assertEqual(rebuilt["task_view"]["units"], base["task_view"]["units"])
        for label in ("base-hash", "delta-body"):
            with self.subTest(case=label):
                changed = copy.deepcopy(delta)
                if label == "base-hash":
                    changed["checkpoint"]["base_document_hash"] = "f" * 64
                else:
                    changed["task_view"]["unit_order"].reverse()
                code, badout, baderr = self.adapter(
                    f, reply={"status": "allow", "brief": self.wire(f, changed)}
                )
                self.assertEqual(code, 2, badout)
                self.assertEqual(badout, "")
                self.assertIn("HOOK_REFERENCE_INVALID", baderr)

    def test_findings_all_consumers(self):
        """Representation of Revision6Tests.test_findings_all_consumers; historical blob 1a4ded142b6e3c15dcdafcdc378b8d6c1c2825f8."""
        f = self.findings
        _first = self.cli_checked(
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
        self.assertEqual(f.run()["unresolved_findings"], self.rows)
        token = f.run()["active_attempt"]["token"]
        self.cli_checked(
            f, "run", "abandon", "--run-id", "bounded-fixture", "--attempt-id", token
        )
        self.cli_checked(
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
        brief = self.cli_checked(
            f,
            "run",
            "brief",
            "--run-id",
            "bounded-fixture",
            "--item",
            "W1",
            "--max-bytes",
            "40000",
        )
        # The producer's JSON surface contains the full brief under brief.
        if "brief" in brief:
            brief = brief["brief"]
        self.assertEqual(brief["unresolved_findings"], self.rows)
        state = f.state("owner")
        binding = validate_binding(state["data"], "owner", 1)
        view = host_brief(
            state["data"],
            binding,
            control_root=f.root,
            max_bytes=40000,
            authoritative_state=state,
        )
        self.assertEqual(view.get("unresolved_findings"), self.rows)
        from workflow_lib.context_checkpoints import (
            apply_context_delta,
            checkpoint_read,
        )

        scope = {
            "consumer_id": "owned-r6-findings",
            "run_id": "bounded-fixture",
            "binding_id": "owner",
            "session_id": "owned-session",
            "revision": 1,
            "stage": view["stage"],
            "role": "implementer",
            "task_ids": ["W1"],
        }
        full = checkpoint_read(f.root, view, scope, full=True)
        delta = checkpoint_read(f.root, view, scope, since=full["checkpoint"]["id"])
        reconstructed = apply_context_delta(full, delta)
        self.assertEqual(reconstructed["unresolved_findings"], self.rows)
        from workflow_lib.native_runtime import invocation_context

        native = invocation_context(
            binding,
            "implementation",
            reconstructed,
            "Inspect every retained finding.",
            40000,
        )
        native_view = json.loads(
            native["prompt"]
            .split("Scoped authoritative brief:\n", 1)[1]
            .split("\nTask:\n", 1)[0]
        )
        self.assertEqual(native_view["unresolved_findings"], self.rows)
        from workflow_lib.interactive_routing import prepare_delegation

        task = {
            "schema_version": 1,
            "task_id": "owned-r6-delegation",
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
                "invocation_id": "owned-r6-delegation",
                "stage": "implementation",
                "execution_path": "interactive-nonfork",
                "prompt": "Inspect all findings.",
                "context_max_bytes": 40000,
                "task": task,
            },
        )
        self.assertFalse(delegated["dispatch"])
        prompt = delegated["worker_input"]["prompt"]
        for row in self.rows:
            self.assertIn(row["id"], prompt)
            self.assertIn(
                json.dumps(row.get("summary", row["failure_scenario"]))[1:-1], prompt
            )
        code, stdout, stderr = self.adapter(f, "SessionStart")
        self.assertEqual(code, 0, stderr)
        hostwire = self.decode_stdout(stdout)
        actual = inspect_context_artifact(
            f.root, hostwire["artifact_ref"]["artifact_id"]
        )
        self.assertEqual(actual.get("unresolved_findings"), self.rows)
        self.assertEqual(
            canonical(hostwire["unresolved_findings"]),
            canonical(collections.row("unresolved_findings", self.rows)),
        )
        self.assertLessEqual(len(stdout.encode()), 8192)
        self.assertEqual(actual["unresolved_findings"][:4], replacement.FINDINGS)
        MEASUREMENTS.append(
            {
                "case": "actual-finding-bearing-Claude-SessionStart",
                "findings": len(self.rows),
                "full_bytes": len(canonical(actual)),
                "inline_bytes": len(canonical(hostwire)),
                "escaped_stdout_bytes": len(stdout.encode()),
                "target_count": len(f.target_ids),
                "target_lengths": sorted(set(map(len, f.target_ids))),
            }
        )
        print(
            "R6_FINDING_CONSUMER_MEASUREMENTS " + json.dumps(MEASUREMENTS),
            file=sys.stderr,
        )
        self.assertFalse(f.run().get("effects"))
        self.assertFalse(f.run().get("native_invocations"))

    def test_host_default_budget(self):
        """Representation of Revision6Tests.test_host_default_budget; historical blob 1a4ded142b6e3c15dcdafcdc378b8d6c1c2825f8."""
        import argparse
        import inspect

        from commands import host

        from workflow_lib.limits import effective_limit

        effective = effective_limit("context.brief_max_bytes")["value"]
        self.assertIsNone(inspect.signature(host_brief).parameters["max_bytes"].default)
        self.assertEqual(effective, 65536)
        parser = argparse.ArgumentParser()
        host.register_commands(parser.add_subparsers(dest="command"))
        parsed = parser.parse_args(
            [
                "host",
                "brief",
                "--root",
                "owned",
                "--binding-id",
                "owner",
                "--revision",
                "1",
            ]
        )
        self.assertIsNone(parsed.max_bytes)
        self.assertEqual(effective, 65536)

    def test_claude_oversized_findings_refuse_truthfully(self):
        """Representation of Revision6Tests.test_claude_oversized_findings_refuse_truthfully; historical blob 1a4ded142b6e3c15dcdafcdc378b8d6c1c2825f8."""
        rows = copy.deepcopy(replacement.FINDINGS) + replacement.finding_rows(20)
        with tempfile.TemporaryDirectory(prefix="owned-r6-overflow-") as tmp:
            f = _FindingProject(
                Path(tmp) / "findings", host="claude", compact=True, findings=rows
            )
            code, stdout, stderr = self.adapter(f, "SessionStart")
            self.assertEqual(
                stdout, "", "Oversized context must never emit partial context"
            )
            self.assertEqual(len(self.adapter_decisions), 1)
            decision = self.adapter_decisions[0]
            self.assertEqual(decision.get("status"), "block")
            self.assertEqual(decision.get("reason_code"), "CONTEXT_BUDGET_EXCEEDED")
            self.assertEqual(decision.get("max_bytes"), 65536)
            required = decision.get("required_bytes")
            parts = decision.get("component_bytes")
            self.assertIs(type(required), int)
            self.assertGreater(required, 65536)
            self.assertIsInstance(parts, dict)
            self.assertEqual(parts.get("serialized_bytes"), required)
            self.assertEqual(
                sum(v for k, v in parts.items() if k != "serialized_bytes"), required
            )
            self.assertIn(str(required), stderr)
            for key, value in parts.items():
                self.assertIn(json.dumps(key) + ":" + str(value), stderr)
            self.assertEqual(f.run()["unresolved_findings"], rows)
            MEASUREMENTS.append(
                {
                    "case": "oversized-findings-real-Claude-SessionStart",
                    "findings": len(rows),
                    "required_bytes": required,
                    "component_bytes": parts,
                    "escaped_stdout_bytes": len(stdout.encode()),
                    "context_max_bytes": 65536,
                    "adapter_exit": code,
                }
            )
            print(
                "R6_FINDING_CONSUMER_MEASUREMENTS " + json.dumps(MEASUREMENTS),
                file=sys.stderr,
            )

    def test_concurrent_preparations_have_distinct_immutable_records(self):
        """Representation of Revision6Tests.test_concurrent_preparations_have_distinct_immutable_records; historical blob 1a4ded142b6e3c15dcdafcdc378b8d6c1c2825f8."""
        from concurrent.futures import ThreadPoolExecutor

        from workflow_lib.briefs import assemble_brief
        from workflow_lib.context_preparation import prepare_context

        with tempfile.TemporaryDirectory(prefix="owned-r6-concurrent-") as tmp:
            f = body_refs._Project(Path(tmp) / "project", targets=1, compact=True)
            version = read_current(f.root, run_id="bounded-fixture")["version"]

            def prepare(limit):
                state = f.state()
                run = state["data"]["runs"]["bounded-fixture"]
                envelope = assemble_brief(
                    run, run.get("context", {}), run["plan"]["stage"], ["W1"], limit
                )
                p = prepare_context(
                    f.root,
                    run,
                    envelope,
                    ["W1"],
                    stage="implementation",
                    state=state,
                    max_bytes=limit,
                )
                return p, _prepared_response(f.root, p)

            with ThreadPoolExecutor(max_workers=2) as pool:
                values = list(pool.map(prepare, (40000, 65536)))
            try:
                parents = [v[0] for v in values]
                self.assertNotEqual(parents[0].binding_hash, parents[1].binding_hash)
                paths = []
                for parent, response in values:
                    self.assertEqual(response["status"], "allow", response)
                    entry = self.entry(f, p=parent)
                    self.assertIsNotNone(entry)
                    paths.append(self.retained_path(f, entry))
                    full = load_control(f.root, response["result"])
                    self.assertEqual(
                        full["preparation"]["binding_hash"], parent.binding_hash
                    )
                    self.assertEqual(
                        full["budget"]["max_bytes"], parent.scope["context_max_bytes"]
                    )
                self.assertEqual(paths[0].parent, paths[1].parent)
                self.assertEqual(len(list(paths[0].parent.glob("*.json"))), 2)
                self.assertEqual(
                    read_current(f.root, run_id="bounded-fixture")["version"], version
                )
            finally:
                for parent, _ in values:
                    parent.release()

    def test_retained_file_name_tampering_refuses(self):
        """Representation of Revision6Tests.test_retained_file_name_tampering_refuses; historical blob 1a4ded142b6e3c15dcdafcdc378b8d6c1c2825f8."""
        _, full = self.owner_event()
        f = self.host
        entry = self.entry(f, full=full)
        if entry is None:
            self.invalid(lambda: load_control(f.root, self.wire(f, full)))
            return
        original = self.retained_path(f, entry)
        other = original.with_name("f" * 64 + ".json")
        self.assertNotEqual(other, original)
        original.rename(other)
        try:
            self.invalid(
                lambda: load_control(f.root, self.wire(f, full)),
                "preparation.retained_inputs.key",
            )
        finally:
            other.rename(original)

    def test_missing_and_empty_retained_directories_refuse(self):
        """Representation of Revision6Tests.test_missing_and_empty_retained_directories_refuse; historical blob 1a4ded142b6e3c15dcdafcdc378b8d6c1c2825f8."""
        _, full = self.owner_event()
        f = self.host
        entry = self.entry(f, full=full)
        if entry is None:
            self.invalid(lambda: load_control(f.root, self.wire(f, full)))
            return
        folder = self.retained_path(f, entry).parent
        backup = f.root / "owned-retained-backup"
        folder.rename(backup)
        try:
            with self.subTest(case="missing"):
                self.invalid(lambda: load_control(f.root, self.wire(f, full)))
            folder.mkdir()
            with self.subTest(case="empty"):
                self.invalid(lambda: load_control(f.root, self.wire(f, full)))
            folder.rmdir()
        finally:
            backup.rename(folder)

    def test_later_journal_version_refuses(self):
        """Representation of Revision6Tests.test_later_journal_version_refuses; historical blob 1a4ded142b6e3c15dcdafcdc378b8d6c1c2825f8."""
        _, full = self.owner_event()
        f = self.host
        state = f.state("owner")
        owner = state["data"]["host_bindings"]["owner"]
        f.cli(
            "host",
            "task-bind",
            "--file",
            str(
                f.request(
                    {
                        "binding_id": "owner",
                        "revision": owner["revision"],
                        "task_id": "r6-epoch-change",
                        "scope": "item",
                        "item_id": "W1",
                        "token": f.run()["active_attempt"]["token"],
                    }
                )
            ),
        )
        self.invalid(lambda: load_control(f.root, self.wire(f, full)))

    def test_multiple_valid_records_refuse_ambiguity(self):
        """Representation of Revision6Tests.test_multiple_valid_records_refuse_ambiguity; historical blob 1a4ded142b6e3c15dcdafcdc378b8d6c1c2825f8."""
        from workflow_lib.briefs import assemble_brief
        from workflow_lib.context_preparation import prepare_context

        with tempfile.TemporaryDirectory(prefix="owned-r6-ambiguous-") as tmp:
            f = body_refs._Project(Path(tmp) / "project", targets=1, compact=True)
            state = f.state()
            run = state["data"]["runs"]["bounded-fixture"]
            envelope = assemble_brief(
                run, run.get("context", {}), run["plan"]["stage"], ["W1"], 40000
            )
            first = prepare_context(
                f.root,
                run,
                envelope,
                ["W1"],
                stage="implementation",
                state=state,
                max_bytes=40000,
            )
            second = prepare_context(
                f.root,
                run,
                {k: v for k, v in envelope.items() if k != "budget"},
                ["W1"],
                stage="implementation",
                state=state,
                max_bytes=40000,
            )
            try:
                self.assertNotEqual(first.binding_hash, second.binding_hash)
                full = compose_prepared(first.payload)
                ref = store_context_artifact(
                    f.root, full, {"owned-r6": "ambiguous-inputs"}
                )
                wire = {
                    **project_control(full),
                    "full_result_artifact_id": ref["artifact_id"],
                }
                self.invalid(
                    lambda: load_control(f.root, wire),
                    "preparation.retained_inputs.ambiguous",
                )
            finally:
                first.release()
                second.release()

    def test_z_superseded_revision_refuses_and_retires_files(self):
        """Representation of Revision6Tests.test_z_superseded_revision_refuses_and_retires_files; historical blob 1a4ded142b6e3c15dcdafcdc378b8d6c1c2825f8."""
        event, full = self.owner_event()
        f = self.host
        entry = self.entry(f, full=full)
        oldartifact = Path(event["brief"]["artifact_ref"]["artifact_ref"])
        oldpath = self.retained_path(f, entry) if entry else None
        owner = f.state("owner")["data"]["host_bindings"]["owner"]
        request = {
            k: owner[k]
            for k in (
                "binding_id",
                "host",
                "session_id",
                "actor_id",
                "role",
                "run_id",
                "project_dir",
            )
        }
        request.update(refresh=True, revision=owner["revision"])
        f.cli(
            "host",
            "attach",
            "--file",
            str(f.request(request)),
            "--loaded-release",
            str(f.request(f.cli("version", root=False))),
        )
        code, stdout, stderr = self.adapter(
            f, reply={"status": "allow", "brief": self.wire(f, full)}
        )
        self.assertEqual(code, 2, stdout)
        self.assertEqual(stdout, "")
        self.assertIn("HOOK_REFERENCE_INVALID", stderr)
        self.assertIn("scope.revision", stderr)
        if oldpath is not None:
            self.assertFalse(
                oldpath.exists(), "Superseded retained input was not retired"
            )
            self.assertFalse(
                oldartifact.exists(),
                "Superseded input and outer artifact were not retired together",
            )

    def test_claude_current_collection_preservation(self):
        """Representation of Revision6Tests.test_claude_retained_findings_preservation; historical blob 1a4ded142b6e3c15dcdafcdc378b8d6c1c2825f8."""
        with tempfile.TemporaryDirectory(prefix="owned-r6-four-") as tmp:
            f = _FindingProject(
                Path(tmp) / "findings",
                host="claude",
                compact=True,
                findings=replacement.FINDINGS,
            )
            self.cli_checked(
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
            code, stdout, stderr = self.adapter(f, "SessionStart")
            self.assertEqual(code, 0, stderr)
            wire = self.decode_stdout(stdout)
            actual = inspect_context_artifact(
                f.root, wire["artifact_ref"]["artifact_id"]
            )
            self.assertEqual(actual.get("unresolved_findings"), replacement.FINDINGS)
            self.assertEqual(actual["budget"]["max_bytes"], 65536)
            self.assertEqual(
                canonical(wire["unresolved_findings"]),
                canonical(collections.row("unresolved_findings", replacement.FINDINGS)),
            )
            self.assertLessEqual(len(stdout.encode()), 8192)
            MEASUREMENTS.append(
                {
                    "case": "four-retained-findings-real-Claude-SessionStart",
                    "findings": 4,
                    "full_bytes": len(canonical(actual)),
                    "inline_bytes": len(canonical(wire)),
                    "escaped_stdout_bytes": len(stdout.encode()),
                    "context_max_bytes": actual["budget"]["max_bytes"],
                }
            )
            print(
                "R6_FINDING_CONSUMER_MEASUREMENTS " + json.dumps(MEASUREMENTS),
                file=sys.stderr,
            )
