"""Full checkpoint bytes must fit independently of the prepared view."""

import tempfile
import unittest
from pathlib import Path

import test_hook_authority_revision6 as r6
from test_hook_body_refs import _Project
from workflow_lib.briefs import _size_and_estimate
from workflow_lib.context_budget import decision_bytes
from workflow_lib.context_checkpoints import checkpoint_read, project_checkpoint
from workflow_lib.hook_envelopes import load_control
from workflow_lib.host_completion import host_brief
from workflow_lib.store import WorkflowError


class FullBudgetTests(unittest.TestCase):
    wire = r6.Revision6Tests.wire
    adapter = r6.Revision6Tests.adapter

    def refusal(self, adapter):
        with tempfile.TemporaryDirectory(prefix="owned-c4-") as tmp:
            f = _Project(Path(tmp), targets=1, host="claude", compact=True)
            state = f.state("owner")
            binding = state["data"]["host_bindings"]["owner"]
            raw = host_brief(state["data"], binding)
            scope = {
                "consumer_id": "owned-session",
                "session_id": "owned-session",
                "run_id": binding["run_id"],
                "binding_id": "owner",
                "revision": 1,
                "stage": raw["stage"],
                "role": "implementer",
                "task_ids": ["W1"],
            }
            operation = {
                "scope": scope,
                "base_id": None,
                "reason_code": "session-start",
            }

            def view(limit):
                return host_brief(
                    state["data"],
                    binding,
                    control_root=f.root,
                    authoritative_state=state,
                    max_bytes=limit,
                    checkpoint_operation=operation,
                )

            good = view(65536)
            full = checkpoint_read(f.root, good, scope, recovery_reason="session-start")
            wire = self.wire(f, full)
            self.assertEqual(load_control(f.root, wire), full)
            self.assertEqual(
                self.adapter(f, reply={"status": "allow", "brief": wire})[0], 0
            )
            limit = decision_bytes(good) + 100
            bounded = view(limit)
            self.assertLessEqual(decision_bytes(bounded), limit)
            full = project_checkpoint(
                f.root, bounded, scope, recovery_reason="session-start"
            )
            full = _size_and_estimate(
                full, limit, bounded["budget"]["optional_omitted"]
            )
            # The retained operation owns this padding, so its matching full
            # checkpoint is authoritative but larger than the prepared view.
            operation["reason_code"] += "x" * max(
                0, limit - decision_bytes(full) + 1024
            )
            bounded = view(limit)
            self.assertLessEqual(decision_bytes(bounded), limit)
            full = project_checkpoint(
                f.root, bounded, scope, recovery_reason=operation["reason_code"]
            )
            full = _size_and_estimate(
                full, limit, bounded["budget"]["optional_omitted"]
            )
            self.assertGreater(decision_bytes(full), limit + 512)
            wire = self.wire(f, full)
            if adapter:
                code, stdout, stderr = self.adapter(
                    f, reply={"status": "allow", "brief": wire}
                )
                self.assertEqual(code, 2, "Adapter forwarded oversized full checkpoint")
                self.assertEqual(stdout, "")
                self.assertEqual(
                    stderr, "DevFlow: HOOK_REFERENCE_INVALID: budget.serialized_bytes\n"
                )
            else:
                with self.assertRaises(WorkflowError) as caught:
                    load_control(f.root, wire)
                self.assertEqual(caught.exception.code, "HOOK_REFERENCE_INVALID")
                self.assertEqual(
                    caught.exception.details["field"], "budget.serialized_bytes"
                )

    def test_public_full_budget(self):
        self.refusal(False)

    def test_adapter_full_budget(self):
        self.refusal(True)
