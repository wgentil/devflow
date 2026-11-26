"""Prepared worker admission from parent facts and approved document extraction.

This validates a returned view. It never calls composition, caches, or worker
code to establish authority and does not implement public retained hydration.
"""

import hashlib
from copy import deepcopy
from pathlib import Path

from .context_artifacts import inspect_context_artifact
from .context_budget import decision_bytes, retrieval_limit
from .document_units import canonical, select_document_units
from .store import WorkflowError

TIMINGS = frozenset({"preflight_ms", "worker_ms", "total_ms"})
REFERENCES = frozenset({"artifact_id", "artifact_ref", "content_bytes", "inspection"})


def require(condition, field):
    if not condition:
        raise WorkflowError(
            "HOOK_REFERENCE_INVALID",
            "Worker result differs from parent authority.",
            {"field": field},
        )


def exact(actual, expected, field):
    if isinstance(expected, dict):
        require(isinstance(actual, dict), field)
        require(set(actual) == set(expected), field)
        for key in expected:
            exact(actual[key], expected[key], field + "." + key if field else key)
    elif isinstance(expected, list):
        require(isinstance(actual, list) and len(actual) == len(expected), field)
        for index, body in enumerate(expected):
            exact(actual[index], body, field + "[" + str(index) + "]")
    else:
        require(canonical(actual) == canonical(expected), field)


def omission_prefix(full, authority):
    require(isinstance(authority.get("budget", {}), dict), "budget")
    require(isinstance(full.get("budget", {}), dict), "budget")
    previous = authority.get("budget", {}).get("optional_omitted", [])
    current = full.get("budget", {}).get("optional_omitted", [])
    require(
        isinstance(previous, list) and isinstance(current, list),
        "budget.optional_omitted",
    )
    require(
        all(isinstance(key, str) for key in current)
        and len(current) == len(set(current)),
        "budget.optional_omitted",
    )
    exact(current[: len(previous)], previous, "budget.optional_omitted")
    return previous, current, current[len(previous) :]


def parent_controls(full, authority):
    """Check nested controls exactly; only explicitly omitted slice bodies vary."""
    from .hook_envelopes import OMITTED

    _, _, appended = omission_prefix(full, authority)
    for key, body in authority.items():
        if key in OMITTED:
            continue
        require(key in full, key)
        expected = deepcopy(body)
        if key == "context":
            require(isinstance(expected, dict), key)
            for name in appended:
                for field in ("values", "provenance"):
                    expected.get(field, {}).pop(name, None)
            exact(full[key], expected, key)
        elif key == "preparation":
            require(
                isinstance(full[key], dict)
                and isinstance(expected, dict)
                and set(full[key]) == set(expected),
                key,
            )
            for name, value in expected.items():
                if name in TIMINGS:
                    require(
                        type(full[key][name]) is int and full[key][name] >= 0,
                        key + "." + name,
                    )
                else:
                    exact(full[key][name], value, key + "." + name)
        else:
            exact(full[key], expected, key)


def mandatory_task(payload):
    """Reconstruct identities with the existing extractor, not a task composer."""
    from .specs import content_hash
    from .task_views import _enveloped, _spec_content

    selection, sources, policy = (
        payload["selection"],
        payload["sources"],
        payload["policy"],
    )
    items = {item["id"]: item for item in payload["run"]["plan"]["work_items"]}
    selected = selection.get("item_ids", [])
    requirement_ids = sorted(
        {rid for item_id in selected for rid in items[item_id]["requirement_ids"]}
    )
    if not selected:
        requirement_ids = sorted(row["id"] for row in selection["spec"]["requirements"])
    spec = selection["spec"]
    subset = {
        **spec,
        "requirements": [
            row for row in spec["requirements"] if row["id"] in requirement_ids
        ],
    }
    # Match the producer's canonical requirement order.
    by_id = {row["id"]: row for row in subset["requirements"]}
    subset["requirements"] = [by_id[rid] for rid in requirement_ids]
    content, requirement_bytes = _spec_content(
        subset, payload["scope"]["representation"]
    )
    spec_hash = selection.get("spec_hash", content_hash(spec))
    unit = {
        "id": "specification",
        "source_id": "specification",
        "content": content,
        "required": True,
        "requirement_content_bytes": requirement_bytes,
        "content_hash": hashlib.sha256(content.encode("utf-8")).hexdigest(),
        "source_hash": spec_hash,
        "reasons": ["task-requirements"],
        "requirement_ids": requirement_ids,
    }
    unit = _enveloped(unit, "approved-spec", payload["scope"]["representation"])
    governing = selection.get("governing", {})
    documents = selection.get("documents", [])
    mandatory = [dict(row) for row in documents if row.get("required", True)]
    mandatory.extend(
        {
            "source_id": row["source_id"],
            "selector": row.get("selector"),
            "reason": "governing:" + rid,
        }
        for rid, row in sorted(governing.items())
    )
    extracted = select_document_units(sources, mandatory, policy)
    governed = {row["source_id"] for row in governing.values()}
    extracted = {
        **extracted,
        "units": [
            _enveloped(row, "governing-rule", payload["scope"]["representation"])
            if row.get("source_id") in governed
            else row
            for row in extracted["units"]
        ],
    }
    required_documents = {
        row["source_id"]
        for row in mandatory
        if not str(row.get("reason", "")).startswith("governing:")
    }
    required = sorted(set(requirement_ids) | set(governing) | required_documents)
    provenance = {
        sid: {**sources[sid], "content_hash": sha}
        for sid, sha in extracted["source_hashes"].items()
    }
    return {
        "schema_version": 1,
        "representation": payload["scope"]["representation"],
        "required_ids": required,
        "units": [unit, *[{**row, "required": True} for row in extracted["units"]]],
        "dependencies": extracted["dependencies"],
        "source_hashes": {"specification": spec_hash, **extracted["source_hashes"]},
        "source_provenance": provenance,
        "governing": governing,
        "coverage": {
            "supplied_ids": required,
            "missing_ids": [],
            "semantic_omissions": "unknown",
        },
        "measurement_coverage": "Emitted context only; hidden host instructions, unrelated reads and history are unknown.",
        "telemetry_max_calls": retrieval_limit(sources),
    }


def add_document(task, extracted):
    result = deepcopy(task)
    present = {row["id"] for row in result["units"]}
    result["units"].extend(
        {**row, "required": False}
        for row in extracted["units"]
        if row["id"] not in present
    )
    result["dependencies"].update(extracted["dependencies"])
    result["source_hashes"].update(extracted["source_hashes"])
    return result


def preview_task(prepared, task, telemetry):
    candidate = {**deepcopy(task), **telemetry}
    candidate.update(
        artifact_id="0" * 64,
        artifact_ref=str(
            Path(prepared.root).resolve() / "context-artifacts" / ("0" * 64 + ".json")
        ),
        content_bytes=len(canonical(candidate)),
    )
    if prepared.scope["output_mode"] == "refs":
        candidate = {
            key: candidate[key]
            for key in (
                "schema_version",
                "artifact_id",
                "artifact_ref",
                "required_ids",
                "coverage",
                "representation",
            )
        }
        candidate["inspection"] = (
            "context-artifact inspect --root CONTROL --id " + "0" * 64
        )
    return candidate


def measured(prepared, envelope, task, omitted, telemetry, details=None):
    from .task_views import _measure_view

    return _measure_view(
        deepcopy(envelope),
        preview_task(prepared, task, telemetry),
        prepared.scope["context_max_bytes"],
        omitted,
        optional_slices=prepared.payload["selection"].get("optional_slices", []),
        details=details,
    )


def validate_prepared_result(prepared, full):
    """Validate every returned field before parent timing replaces worker data."""
    payload = prepared.payload
    authority = payload["envelope"]
    require(
        isinstance(full, dict)
        and set(full) == set(authority) | {"task_view", "budget"},
        "result",
    )
    parent_controls(full, authority)
    previous, omitted, appended = omission_prefix(full, authority)
    selection = payload["selection"]
    slices = selection.get("optional_slices", [])
    documents = selection.get("documents", [])
    optional = [row for row in documents if not row.get("required", True)]
    document_ids = [row["source_id"] for row in documents]
    require(
        len(slices) == len(set(slices)) and len(document_ids) == len(set(document_ids)),
        "selection.optional_namespace",
    )
    require(not set(slices) & set(document_ids), "selection.optional_namespace")
    require(
        all(
            name in set(slices) | {row["source_id"] for row in optional}
            for name in omitted
        ),
        "budget.optional_omitted",
    )
    removed_slices = [name for name in appended if name in slices]
    eligible = [
        name
        for name in slices
        if name not in previous
        and name in authority.get("context", {}).get("values", {})
    ]
    exact(
        removed_slices,
        eligible[: len(removed_slices)],
        "budget.optional_omitted.slices",
    )
    exact(
        appended[: len(removed_slices)], removed_slices, "budget.optional_omitted.order"
    )
    removed_documents = [name for name in appended if name not in slices]
    order = [
        row["source_id"] for row in optional if row["source_id"] in removed_documents
    ]
    exact(removed_documents, order, "budget.optional_omitted.documents")
    task_wire = full["task_view"]
    require(isinstance(task_wire, dict), "task_view")
    identifier = task_wire.get("artifact_id")
    try:
        actual = inspect_context_artifact(Path(prepared.root), identifier)
    except WorkflowError as exc:
        raise WorkflowError(
            "HOOK_REFERENCE_INVALID",
            "Task artifact cannot be verified.",
            {"field": "task_view.artifact_id"},
        ) from exc
    require(isinstance(actual, dict), "task_view")
    references = {
        "artifact_id": identifier,
        "artifact_ref": str(
            Path(prepared.root).resolve() / "context-artifacts" / (identifier + ".json")
        ),
        "content_bytes": len(canonical(actual)),
    }
    expected_wire = {**actual, **references}
    if prepared.scope["output_mode"] == "refs":
        expected_wire = {
            key: expected_wire[key]
            for key in (
                "schema_version",
                "artifact_id",
                "artifact_ref",
                "required_ids",
                "coverage",
                "representation",
            )
        }
        expected_wire["inspection"] = (
            "context-artifact inspect --root CONTROL --id " + identifier
        )
    exact(task_wire, expected_wire, "task_view")
    limit = retrieval_limit(payload["sources"])
    require(
        actual.get("cache_outcome") in ("hit", "miss", "disabled")
        and isinstance(actual.get("cache_outcome"), str),
        "task_view.cache_outcome",
    )
    require(
        type(actual.get("retrieval_calls")) is int
        and 0 <= actual["retrieval_calls"] <= limit,
        "task_view.retrieval_calls",
    )
    exact(actual.get("telemetry_max_calls"), limit, "task_view.telemetry_max_calls")
    telemetry = {key: actual[key] for key in ("cache_outcome", "retrieval_calls")}
    task = mandatory_task(payload)
    maximum = prepared.scope["context_max_bytes"]
    for index, name in enumerate(removed_slices):
        restored = deepcopy(authority)
        for earlier in removed_slices[:index]:
            for field in ("values", "provenance"):
                restored.get("context", {}).get(field, {}).pop(earlier, None)
        candidate = measured(
            prepared, restored, task, previous + removed_slices[:index], telemetry
        )
        require(decision_bytes(candidate) > maximum, "budget.optional_omitted." + name)
    context_envelope = deepcopy(authority)
    for name in removed_slices:
        for field in ("values", "provenance"):
            context_envelope.get("context", {}).get(field, {}).pop(name, None)
    running_omitted = previous + removed_slices
    running_details = [dict(row) for row in authority.get("budget", {}).get("optional_omission_details", [])]
    for document in optional:
        name = document["source_id"]
        if name in previous:
            continue
        try:
            extracted = select_document_units(
                payload["sources"], [document], payload["policy"]
            )
        except WorkflowError as exc:
            require(name in removed_documents, "budget.optional_omitted." + name)
            running_omitted.append(name)
            if exc.details.get("omission"):
                running_details.append({"source_id": name, **exc.details["omission"]})
            continue
        candidate_task = add_document(task, extracted)
        candidate = measured(
            prepared, context_envelope, candidate_task, running_omitted, telemetry, running_details
        )
        if name in removed_documents:
            require(
                decision_bytes(candidate) > maximum, "budget.optional_omitted." + name
            )
            running_omitted.append(name)
        else:
            require(decision_bytes(candidate) <= maximum, "task_view.units." + name)
            task = candidate_task
    exact(running_omitted, omitted, "budget.optional_omitted")
    exact(
        full.get("budget", {}).get("optional_omission_details", []),
        running_details,
        "budget.optional_omission_details",
    )
    exact(actual, {**task, **telemetry}, "task_view")
    from .task_views import _measure_view

    measured_full = _measure_view(
        {key: body for key, body in full.items() if key != "task_view"},
        task_wire,
        maximum,
        omitted,
        optional_slices=slices,
    )
    exact(full["budget"], measured_full["budget"], "budget")
    require(decision_bytes(measured_full) <= maximum, "budget.serialized_bytes")
    return full
