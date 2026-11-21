"""Current-schema representation of historical AuthorityTests targets.

Provenance: tests/test_hook_parent_authority.py, Git blob
6463c72b78bd1144d50e3f27a5829c187f09446f. Every test retains its original
behavior; the replacement import is the new compatible current-schema source.
Historical files are provenance only and are never imported.

Revision-2 boundary oracles. Only untrusted IPC replies are substituted.

Optional-value cases use an explicitly constructed parent-owned unit snapshot of
an owned disposable run. Its identity is renewed with the production identity
function; no supplied journal, proof or original locked input is changed.
"""

import copy
import json
import sys
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

import test_hook_body_refs as body_refs
import test_hook_envelope_replacement as replacement
from test_hook_body_refs import PACKAGE, _Project, _Report
from workflow_lib.context_artifacts import store_context_artifact
from workflow_lib.context_preparation import _identity, compose_prepared
from workflow_lib.context_regressions import (
    check_context_regressions,
    evaluate_context_regression,
)
from workflow_lib.document_units import canonical, digest
from workflow_lib.hook_envelopes import project_control
from workflow_lib.lifecycle_hooks import _dispatch_worker, _prepared_response
from workflow_lib.store import WorkflowError
from workflow_lib.task_views import _measure_view


class AuthorityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temporary = tempfile.TemporaryDirectory(prefix="owned-parent-authority-")
        cls.fixture = _Project(Path(cls.temporary.name) / "project", targets=1)
        cls.fixture_policy = PACKAGE / "tests/fixtures/context-efficiency"
        cls.regression = check_context_regressions(cls.fixture_policy)

    @classmethod
    def tearDownClass(cls):
        cls.temporary.cleanup()

    def parent(self, optional=False):
        p = self.fixture.prepare(style="run")
        self.addCleanup(p.release)
        if optional:
            payload = copy.deepcopy(p.payload)
            payload["selection"]["optional_slices"] = ["a", "b"]
            payload["envelope"]["context"]["values"].update(a="A" * 512, b="B" * 512)
            payload["envelope"]["context"]["provenance"].update(
                a="owned-parent", b="owned-parent"
            )
            bindings = copy.deepcopy(p.source_bindings)
            bindings["envelope_hash"] = digest(payload["envelope"])
            p = replace(
                p,
                payload=payload,
                source_bindings=bindings,
                binding_hash=_identity(
                    p.root, p.journal_version, p.scope, payload, bindings
                ),
            )
        # This is the fixture's worker composition, never a parent validator's
        # second composition. The validator under test receives only its inputs.
        full = compose_prepared(p.payload)
        return p, full

    def publish_task(self, p, full):
        bare = {
            k: v
            for k, v in full["task_view"].items()
            if k not in {"artifact_id", "artifact_ref", "content_bytes", "inspection"}
        }
        ref = store_context_artifact(
            self.fixture.root,
            bare,
            {
                "builder": 1,
                "policy": digest(p.payload["policy"]),
                "run_id": p.scope["run_id"],
                "stage": p.scope["stage"],
                "items": sorted(p.scope["item_ids"]),
            },
        )
        full["task_view"] = {**bare, **ref}
        return _measure_view(
            {k: v for k, v in full.items() if k != "task_view"},
            full["task_view"],
            p.scope["context_max_bytes"],
            full.get("budget", {}).get("optional_omitted", []),
            optional_slices=p.payload["selection"].get("optional_slices", []),
        )

    def receive(self, p, full):
        full = self.publish_task(p, full)
        ref = store_context_artifact(
            self.fixture.root, full, {"owned": "adversarial-result"}
        )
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
        worker = self.fixture.root / "untrusted-unit-reply.py"
        worker.write_text(
            "import json,sys\nsys.stdin.readline()\nprint("
            + repr(json.dumps(reply))
            + ")\n"
        )
        with patch("workflow_lib.lifecycle_hooks.WORKER_PATH", worker):
            return _prepared_response(self.fixture.root, p)

    def invalid(self, p, full):
        with self.assertRaises(WorkflowError) as caught:
            self.receive(p, full)
        self.assertEqual(caught.exception.code, "HOOK_REFERENCE_INVALID")

    def test_forged_omission(self):
        p, full = self.parent(optional=True)
        full["context"]["values"].pop("a")
        full["context"]["provenance"].pop("a")
        # Removed a required parent fact without the corresponding omission.
        self.invalid(p, full)

    def test_nonprefix_omission(self):
        p, full = self.parent(optional=True)
        full["context"]["values"].pop("b")
        full["context"]["provenance"].pop("b")
        full["budget"]["optional_omitted"] = ["b"]
        self.invalid(p, full)

    def test_unnecessary_omission(self):
        p, full = self.parent(optional=True)
        self.assertLess(len(canonical(full)), p.scope["context_max_bytes"])
        full["context"]["values"].pop("a")
        full["context"]["provenance"].pop("a")
        full["budget"]["optional_omitted"] = ["a"]
        self.invalid(p, full)

    def test_foreign_optional_unit(self):
        p, full = self.parent()
        row = copy.deepcopy(full["task_view"]["units"][-1])
        row.update(id="foreign#owned", source_id="foreign", required=False)
        full["task_view"]["units"].append(row)
        full["task_view"]["dependencies"][row["id"]] = []
        self.invalid(p, full)

    def test_tampered_source_hash(self):
        p, full = self.parent()
        row = next(
            u for u in full["task_view"]["units"] if u["source_id"] != "specification"
        )
        row["source_hash"] = "f" * 64
        full["task_view"]["source_hashes"][row["source_id"]] = "f" * 64
        self.invalid(p, full)

    def test_required_unit_substitution(self):
        p, full = self.parent()
        row = next(
            u for u in full["task_view"]["units"] if u["source_id"] != "specification"
        )
        row["content"] = "Substituted mandatory constraint.\n"
        import hashlib

        row["content_hash"] = hashlib.sha256(row["content"].encode()).hexdigest()
        self.invalid(p, full)

    def test_measurement_classification(self):
        p, full = self.parent()
        for key, value in [
            ("cache_outcome", "invented"),
            ("cache_outcome", True),
            ("retrieval_calls", -1),
            ("retrieval_calls", True),
            ("retrieval_calls", 1.5),
            ("retrieval_calls", 10**9),
        ]:
            with self.subTest(key=key, value=value):
                changed = copy.deepcopy(full)
                changed["task_view"][key] = value
                self.invalid(p, changed)

    def test_worker_telemetry_noninterference(self):
        p, full = self.parent()
        controls = (
            "run_id",
            "stage",
            "attempt_id",
            "work_items",
            "context",
            "instructions",
            "unresolved_findings",
            "implementation_contracts",
            "authorization_scope",
        )
        baseline = self.receive(p, copy.deepcopy(full))
        self.assertEqual(baseline["status"], "allow")
        from workflow_lib.hook_envelopes import load_control

        before = load_control(self.fixture.root, baseline["result"])
        for key, value in [
            ("cache_outcome", "miss"),
            ("cache_outcome", "hit"),
            ("retrieval_calls", 0),
        ]:
            with self.subTest(key=key, value=value):
                changed = copy.deepcopy(full)
                changed["task_view"][key] = value
                response = self.receive(p, changed)
                self.assertEqual(
                    (response["status"], response["reason_code"]),
                    (baseline["status"], baseline["reason_code"]),
                )
                after = load_control(self.fixture.root, response["result"])
                self.assertEqual(
                    {k: after[k] for k in controls if k in after},
                    {k: before[k] for k in controls if k in before},
                )
        # Valid measurement variation is a preservation oracle; no manufactured
        # RED is required when baseline already keeps these outcomes unchanged.

    def regression_invalid(self, result):
        worker = self.fixture.root / "untrusted-regression-reply.py"
        reply = {
            "status": "allow",
            "reason_code": "HOOK_COMPLETE",
            "result": result,
            "source_hashes": {},
            "configuration_hash": None,
            "artifact_refs": [],
        }
        worker.write_text(
            "import json,sys\nsys.stdin.readline()\nprint("
            + repr(json.dumps(reply))
            + ")\n"
        )
        request = {
            "root": str(self.fixture.root),
            "fixture_root": str(self.fixture_policy),
        }
        with patch("workflow_lib.lifecycle_hooks.WORKER_PATH", worker):
            response = _dispatch_worker(
                "check-context-regressions", request, required=True
            )
        self.assertEqual(
            (response["status"], response["reason_code"]),
            ("block", "HOOK_REFERENCE_INVALID"),
            response,
        )

    def test_regression_false_pass(self):
        result = copy.deepcopy(self.regression)
        result["observed"]["warm_hit"] = False
        self.assertTrue(
            evaluate_context_regression(result["observed"], result["policy"])
        )
        result.update(passed=True, problems=[])
        self.regression_invalid(result)

    def test_regression_policy_substitution(self):
        result = copy.deepcopy(self.regression)
        result["policy"]["budgets"]["full_bytes"] += 1
        result["problems"] = evaluate_context_regression(
            result["observed"], result["policy"]
        )
        result["passed"] = not result["problems"]
        self.regression_invalid(result)

    def test_regression_problems_substitution(self):
        result = copy.deepcopy(self.regression)
        result["problems"] = ["Invented diagnostic inconsistent with observed policy."]
        result["passed"] = False
        self.regression_invalid(result)


class _AuthorityReport(_Report):
    def key(self, test):
        return test.id().replace("__main__.", "test_hook_parent_authority.")


if __name__ == "__main__":
    suite = unittest.TestSuite(
        [
            unittest.defaultTestLoader.loadTestsFromTestCase(c)
            for c in (
                body_refs.HookRefTests,
                replacement.ReplacementTests,
                AuthorityTests,
            )
        ]
    )
    result = unittest.TextTestRunner(
        stream=sys.stderr, verbosity=2, resultclass=_AuthorityReport
    ).run(suite)
    print(
        json.dumps(
            {"schema": "devflow-test-report-v2", "tests": list(result.rows.values())}
        )
    )
    raise SystemExit(0 if result.wasSuccessful() else 1)
