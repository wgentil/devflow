"""Current-schema A2 representations of eight Revision6Tests targets.

Every test below represents its same-named historical target from
1a4ded142b6e3c15dcdafcdc378b8d6c1c2825f8 (test_hook_authority_revision6.py).
This source contains only A2 obligations; B-owned retained/adapter/default-budget
oracles are introduced in B. Historical files are never imported. No old-table
finding assertions are present. Helpers consume the new parent representation.
"""

import copy
import hashlib
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

import test_hook_body_refs as body_refs
import test_hook_parent_authority as authority
from workflow_lib.context_preparation import _identity, compose_prepared
from workflow_lib.document_units import canonical, digest
from workflow_lib.store import WorkflowError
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


class Revision6Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temporary = tempfile.TemporaryDirectory(prefix="owned-v9r2-r6-")
        base = Path(cls.temporary.name)
        cls.standard = body_refs._Project(base / "standard", targets=1)
        cls.optional = _OptionalProject(base / "optional", targets=1)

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

    def invalid(self, call):
        with self.assertRaises(WorkflowError) as caught:
            call()
        self.assertEqual(caught.exception.code, "HOOK_REFERENCE_INVALID")
        self.assertTrue(
            caught.exception.details.get("field"), "Refusal must name the exact field"
        )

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
