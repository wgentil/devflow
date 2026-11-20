"""Structured envelope errors through actual attached legacy/SQLite transactions."""

import copy
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills/workflow/scripts"))

from control_store_fixtures import legacy_root
from test_hosts import attachment, host_state
from workflow_lib import hosts, sqlite_store, storage_access, store


class HostEnvelopeTests(unittest.TestCase):
    def assert_invalid_envelopes(self, events):
        for initialize in (legacy_root, sqlite_store.initialize_store):
            with self.subTest(storage=initialize.__name__):
                base = Path(self.enterContext(tempfile.TemporaryDirectory()))
                project = base / "project"
                project.mkdir()
                root = base / "control"
                initialize(root)
                data = host_state(str(project.resolve()))
                binding = hosts.apply_host_event(
                    data, "attach", attachment(str(project.resolve()))
                )
                state = store.read_state(root)
                store.transact(
                    root,
                    state["version"],
                    "host-envelope-fixture",
                    {"kind": "fixture", "payload": data},
                )
                before = store.read_state(root)
                active = hosts.validate_binding(
                    before["data"], binding["binding_id"], binding["revision"]
                )
                self.assertEqual(active["status"], "active")
                self.assertEqual(active["role"], "implementer")
                for index, event in enumerate(events):
                    with self.subTest(shape=event):
                        operation = f"invalid-host-envelope-{index}"
                        context = store.HOST_CONTEXT.set(
                            {
                                "binding_id": binding["binding_id"],
                                "revision": binding["revision"],
                                "release": binding["release"],
                            }
                        )
                        error = None
                        result = None
                        try:
                            try:
                                result = store.transact(
                                    root,
                                    before["version"],
                                    operation,
                                    copy.deepcopy(event),
                                )
                            except (
                                store.WorkflowError,
                                KeyError,
                                AttributeError,
                                TypeError,
                            ) as exc:
                                error = exc
                        finally:
                            store.HOST_CONTEXT.reset(context)
                        self.assertIsInstance(
                            error,
                            store.WorkflowError,
                            f"Expected structured INVALID_EVENT; got {error!r}, result={result!r}",
                        )
                        self.assertEqual(error.code, "INVALID_EVENT")
                        self.assertEqual(store.read_state(root), before)
                        self.assertIsNone(
                            storage_access.operation_lookup(root, operation)
                        )

    def test_domain_without_request_is_structured(self):
        self.assert_invalid_envelopes([{"kind": "domain.pr.rework", "payload": {}}])

    def test_domain_with_non_object_request_is_structured(self):
        self.assert_invalid_envelopes(
            [
                {"kind": "domain.pr.rework", "payload": {"request": request}}
                for request in ([], None, "invalid")
            ]
        )

    def test_non_object_payload_is_structured(self):
        self.assert_invalid_envelopes(
            [
                {"kind": "domain.pr.rework", "payload": payload}
                for payload in ([], None, "invalid")
            ]
        )

    def test_missing_kind_is_structured(self):
        self.assert_invalid_envelopes([{"payload": {"request": {}}}])


if __name__ == "__main__":
    unittest.main()
