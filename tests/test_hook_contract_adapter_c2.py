"""REPAIR-3-TEST-1: self-consistent IPC cannot replace recorded contracts."""

import copy
import tempfile
import unittest
from pathlib import Path

import test_hook_authority_revision6 as revision6
from test_hook_body_refs import _Project
from workflow_lib.briefs import _size_and_estimate
from workflow_lib.context_artifacts import inspect_context_artifact
from workflow_lib.document_units import digest
from workflow_lib.host_hook import evaluate


class ContractAdapterTests(unittest.TestCase):
    adapter = revision6.Revision6Tests.adapter
    wire = revision6.Revision6Tests.wire
    decode_stdout = revision6.Revision6Tests.decode_stdout

    def test_substituted_contract_refused(self):
        with tempfile.TemporaryDirectory(prefix="owned-contract-c2-") as tmp:
            f = _Project(Path(tmp), targets=1, host="claude", compact=True)
            event = evaluate(f.repo, "owned-session", "SessionStart")
            self.assertEqual(event["status"], "allow", event)
            full = inspect_context_artifact(
                f.root, event["brief"]["artifact_ref"]["artifact_id"]
            )
            code, stdout, stderr = self.adapter(
                f,
                "SessionStart",
                reply={"status": "allow", "brief": self.wire(f, full)},
            )
            self.assertEqual(code, 0, stderr)
            self.assertTrue(self.decode_stdout(stdout))
            changed = copy.deepcopy(full)
            record = changed["implementation_contracts"]["records"][0]
            record["behaviors"][0]["text"] = "Forward a different valid contract."
            record["contract_hash"] = digest(
                {k: v for k, v in record.items() if k != "contract_hash"}
            )
            self.assertNotEqual(
                record["contract_hash"],
                f.run()["implementation_contracts"]["item:W1"]["contract_hash"],
            )
            changed = _size_and_estimate(
                changed,
                changed["budget"]["max_bytes"],
                changed["budget"]["optional_omitted"],
            )
            code, stdout, stderr = self.adapter(
                f,
                "SessionStart",
                reply={"status": "allow", "brief": self.wire(f, changed)},
            )
            self.assertEqual(
                code, 2, "Adapter forwarded substituted contract: " + stdout
            )
            self.assertEqual(stdout, "")
            self.assertIn("HOOK_REFERENCE_INVALID", stderr)
            self.assertIn("implementation_contracts", stderr)
