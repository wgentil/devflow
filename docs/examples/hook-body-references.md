# Hook body reference inspection

This optional developer example uses illustrative IDs/hashes. Replace them with
actual returned values; placeholders are not approvals or usable artifact IDs.
Plugin users ask their agent to load the verified artifact and need no shell setup.

A lifecycle result contains fields of this form alongside unchanged decisions:

```json
{
  "control_projection_version": 1,
  "collection_projection_version": 1,
  "work_items": [{"id": "W1", "binding_hash": "ACTUAL_ITEM_BODY_HASH"}],
  "work_item_count": 1,
  "implementation_contracts": {
    "required": true,
    "binding": "ACTUAL_CONTRACT_BINDING",
    "records": [{"id": "item:W1", "contract_hash": "ACTUAL_CONTRACT_HASH"}],
    "count": 1
  },
  "unresolved_findings": {
    "name": "unresolved_findings", "record_count": 1,
    "binding_hash": "ACTUAL_COMPLETE_ORDERED_COLLECTION_HASH",
    "severity_counts": {"critical": 0, "important": 1, "minor": 0, "info": 0, "other": 0},
    "status_counts": {"open": 1, "resolved": 0, "waived": 0, "rejected": 0,
      "deferred": 0, "active": 0, "issued": 0, "verified": 0, "result_recorded": 0,
      "abandoned": 0, "expired": 0, "answered": 0, "superseded": 0, "other": 0}
  },
  "full_result_artifact_id": "ACTUAL_FULL_RESULT_ID"
}
```

Using the conventions in the [developer reference](../developer-cli.md), inspect
that actual full result, rather than the document-only `task_view` artifact:

```sh
df context-artifact inspect --root "$CONTROL" --id ACTUAL_FULL_RESULT_ID
```

For Claude, select `artifact_ref.artifact_id` from the hook brief instead. The
inspector verifies the content address before returning complete bodies. Check
complete ordered collections, finite aggregates, inline decisions, counts and hashes against those bodies before use;
the shared Python `hook_envelopes.load_control` boundary performs that check and
returns the full object. Internal consumers keep their existing full-view APIs.
A missing, corrupt or mismatched reference is a refusal, not permission to work.
See [the complete wire contract](../context-efficiency.md#hook-body-references).

For a prepared lifecycle reply, artifact correspondence is followed by independent
parent checks of context, preparation identities and extracted document units.
Only validated timing/telemetry fields vary; named optional omissions must remain
necessary and ordered. `HOOK_REFERENCE_INVALID` includes `details.field` for a
prepared-authority mismatch. Rebuild from current inputs after a refusal.
Public workflow hydration requires current retained parent inputs. Claude checks
the requesting locator against current journal scope before forwarding any body.
A full `expected` round trip alone establishes transport correspondence only.
Matching artifacts do not authorize redundant sparse delta units. A refusal names
`task_view.changed_units` for extra changes, `task_view.units` for a full-units
key inside a sparse delta, or `budget.serialized_bytes` for an
oversized returned delta or full checkpoint. Rebuild the exact delta or request
full context; rebuild an oversized full checkpoint from current inputs.
See [retained authority](../context-efficiency.md#retained-workflow-authority).
