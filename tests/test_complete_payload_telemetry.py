"""C2 boundary regressions for V9S2-C1-A2-CODE-1.

The break caught is actual telemetry-width admission at the final complete
native/delegation payload gate. The owned input producer supplies two valid
finite telemetry variants; rendering, measurement, routing, final checks and
native receipt storage stay real. Only external model I/O uses the established
owned backend double. No historical or locked test bytes are changed.
"""

import copy
import json
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

import test_interactive_routing as interactive_fixtures
from workflow_lib.context_artifacts import store_context_artifact
from workflow_lib.document_units import canonical
from workflow_lib.host_completion import host_brief
from workflow_lib.interactive_routing import prepare_delegation
from workflow_lib.native_runtime import invoke
from workflow_lib.store import WorkflowError, read_state, transact
from workflow_lib.task_views import _measure_view


class CompletePayloadTelemetryTests(unittest.TestCase):
    def fixture(self):
        fixture = interactive_fixtures.InteractiveRoutingTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        # Setup only: an approved run override puts the request's 98,304 bytes at the effective limit.
        state = read_state(fixture.root)
        state["data"]["runs"]["run"]["limit_overrides"] = {"context.brief_max_bytes": 98304}
        transact(fixture.root, state["version"], "brief-limit-override", {"kind": "fixture", "payload": state["data"]})
        return fixture, None

    def call(self, fixture, base, variant, native, identifier, limit):
        def supplied_view(*args, **kwargs):
            # Keep the real prepared-context callback and precommit guard intact.
            view = host_brief(*args, **kwargs)
            task = copy.deepcopy(view["task_view"])
            self.assertLessEqual(variant[1], task["telemetry_max_calls"])
            task.update(cache_outcome=variant[0], retrieval_calls=variant[1])
            original = json.loads(Path(task["artifact_ref"]).read_text())
            bare = {
                k: v
                for k, v in task.items()
                if k
                not in {"artifact_id", "artifact_ref", "content_bytes", "inspection"}
            }
            task.update(
                store_context_artifact(fixture.root, bare, original["identity"])
            )
            envelope = {k: v for k, v in view.items() if k != "task_view"}
            # Finite timing values are irrelevant to this telemetry-width case.
            for field in ("preflight_ms", "worker_ms", "total_ms"):
                envelope["preparation"][field] = 0
            return _measure_view(
                envelope, task, kwargs["max_bytes"], view["budget"]["optional_omitted"]
            )

        request = {
            **fixture.request,
            "invocation_id": identifier,
            "context_max_bytes": limit,
        }
        if native:
            request["execution_path"] = "isolated-native"
        module = (
            "workflow_lib.native_runtime"
            if native
            else "workflow_lib.interactive_routing"
        )
        try:
            with ExitStack() as stack:
                stack.enter_context(
                    patch(module + ".host_brief", side_effect=supplied_view)
                )
                if native:
                    stack.enter_context(
                        patch(
                            module + ".CodexBackend",
                            return_value=fixture.fixture.backend,
                        )
                    )
                    value = invoke(fixture.root, request, identifier + "-operation")
                    self.assertEqual(value["status"], "allow", value)
                    recorded = read_state(fixture.root)["data"]["runs"]["run"][
                        "native_invocations"
                    ][identifier]["decision"]["routing"]["known_payload"]
                    self.assertEqual(recorded, value["routing"]["known_payload"])
                    known = recorded
                    emitted_prompt = fixture.fixture.backend.invoke.call_args.args[1]
                    self.assertEqual(
                        known["turn_bytes"], len(emitted_prompt.encode("utf-8"))
                    )
                else:
                    value = prepare_delegation(fixture.root, request, fixture.context)
                    self.assertEqual(value["reason_code"], "READY", value)
                    known = value["known_payload"]
                    # Independent byte accounting, not the measurement helper.
                    config = {
                        "configuration_text": value["worker_input"][
                            "configuration_text"
                        ],
                        "launch": value["launch"],
                    }
                    actual = len(canonical(config)) + len(
                        value["worker_input"]["prompt"].encode("utf-8")
                    )
                    self.assertEqual(known["known_payload_bytes"], actual)
                self.assertEqual(
                    known["known_payload_bytes"],
                    known["configuration_bytes"]
                    + known["turn_bytes"]
                    + known["preload_bytes"],
                )
                return "allow", known
        except WorkflowError as exc:
            self.assertIsInstance(exc, WorkflowError)
            self.assertEqual(exc.code, "CONTEXT_BUDGET_EXCEEDED", exc.details)
            return exc.code, exc.details["known_payload"]

    def boundary(self, native):
        pairs = [("cache-and-count", [("hit", 9), ("miss", 12)])]
        for label, variants in pairs:
            with self.subTest(width=label):
                fixture, base = self.fixture()
                wide = [
                    self.call(
                        fixture, base, variant, native, label + "-wide-" + str(i), 98304
                    )
                    for i, variant in enumerate(variants)
                ]
                self.assertEqual([row[0] for row in wide], ["allow", "allow"])
                actual = [row[1]["known_payload_bytes"] for row in wide]
                self.assertNotEqual(actual[0], actual[1])
                self.assertLess(actual[0], actual[1])
                limit = actual[0] + 1
                self.assertLess(actual[0], limit)
                self.assertLess(limit, actual[1])
                narrow = [
                    self.call(
                        fixture, base, variant, native, label + "-edge-" + str(i), limit
                    )
                    for i, variant in enumerate(variants)
                ]
                self.assertEqual(
                    [row[1]["known_payload_bytes"] for row in narrow], actual
                )
                self.assertNotEqual(
                    narrow[0][1]["known_payload_bytes"],
                    narrow[1][1]["known_payload_bytes"],
                )
                self.assertEqual(
                    narrow[0][0],
                    narrow[1][0],
                    {
                        "actual_sizes": actual,
                        "limit": limit,
                        "decisions": [row[0] for row in narrow],
                    },
                )

    def test_native_complete_payload_admission_is_telemetry_independent(self):
        self.boundary(native=True)

    def test_delegation_complete_payload_admission_is_telemetry_independent(self):
        self.boundary(native=False)
