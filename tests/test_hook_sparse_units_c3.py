"""Reject full units hidden inside a sparse delta at both public boundaries."""

import copy
import unittest

import test_hook_sparse_delta_c3 as sparse_fixture
from workflow_lib.briefs import _size_and_estimate
from workflow_lib.context_budget import decision_bytes
from workflow_lib.hook_envelopes import load_control
from workflow_lib.store import WorkflowError


class SparseUnitsTests(unittest.TestCase):
    setUpClass = classmethod(sparse_fixture.SparseDeltaTests.setUpClass.__func__)
    tearDownClass = classmethod(sparse_fixture.SparseDeltaTests.tearDownClass.__func__)
    adapter = sparse_fixture.SparseDeltaTests.adapter
    wire = sparse_fixture.SparseDeltaTests.wire
    decode_stdout = sparse_fixture.SparseDeltaTests.decode_stdout

    def refusal(self, route):
        f = self.f
        good = self.wire(f, self.delta)
        self.assertEqual(load_control(f.root, good), self.delta)
        code, stdout, stderr = self.adapter(f, reply={"status": "allow", "brief": good})
        self.assertEqual(code, 0, stderr)
        self.assertTrue(self.decode_stdout(stdout))
        bad = copy.deepcopy(self.delta)
        bad["task_view"]["units"] = [copy.deepcopy(self.unit)]
        bad = _size_and_estimate(
            bad, bad["budget"]["max_bytes"], bad["budget"]["optional_omitted"]
        )
        self.assertLessEqual(decision_bytes(bad), bad["budget"]["max_bytes"])
        wire = self.wire(f, bad)
        if route == "public":
            error = None
            try:
                load_control(f.root, wire)
            except WorkflowError as exc:
                error = exc
            self.assertIsInstance(
                error, WorkflowError, "Sparse full units were accepted"
            )
            self.assertEqual(error.code, "HOOK_REFERENCE_INVALID")
            self.assertEqual(error.details["field"], "task_view.units")
        else:
            code, stdout, stderr = self.adapter(
                f, reply={"status": "allow", "brief": wire}
            )
            self.assertEqual(code, 2, "Adapter forwarded sparse full units")
            self.assertEqual(stdout, "")
            self.assertEqual(
                stderr, "DevFlow: HOOK_REFERENCE_INVALID: task_view.units\n"
            )

    def test_public_extra_units(self):
        self.refusal("public")

    def test_adapter_extra_units(self):
        self.refusal("adapter")
