"""Actual accounting and separate worst-width task telemetry admission bytes."""

from copy import deepcopy
from pathlib import Path

from .document_units import canonical
from .store import WorkflowError


from .limits import LIMITS

DEFAULT_HOST_CONTEXT_MAX_BYTES = LIMITS['context.brief_max_bytes'].default


def retrieval_limit(sources):
    return 3 * len(
        {
            str((Path(source["root"]) / source["path"]).resolve())
            for source in sources.values()
        }
    )


def reserved_context(view):
    """Reserve finite telemetry widths without altering emitted facts or bytes."""
    value = deepcopy(view)
    task = value.get("task_view")
    if not isinstance(task, dict) or "cache_outcome" not in task:
        return value
    limit = task.get("telemetry_max_calls")
    if type(limit) is not int or limit < 0:
        raise WorkflowError(
            "HOOK_REFERENCE_INVALID",
            "Missing parent-derived telemetry bound.",
            {"field": "task_view.telemetry_max_calls"},
        )
    task.update(cache_outcome="disabled", retrieval_calls=limit)
    if "content_bytes" in task:
        bare = {
            key: body
            for key, body in task.items()
            if key not in {"artifact_id", "artifact_ref", "content_bytes", "inspection"}
        }
        task["content_bytes"] = len(canonical(bare))
    budget = value.get("budget")
    if not isinstance(budget, dict):
        return value
    parts = budget.get("component_bytes")
    if isinstance(parts, dict):
        # Only telemetry and reference byte counts changed; every document,
        # context/control component and optional selection is still identical.
        parts["artifact_references"] = sum(
            len(canonical({key: task[key]})) - 2
            for key in ("artifact_id", "artifact_ref", "content_bytes", "inspection")
            if key in task
        )
    for _ in range(20):
        before = canonical(budget)
        size = len(canonical(value))
        budget.update(serialized_bytes=size, estimated_tokens=(size + 3) // 4)
        if isinstance(parts, dict):
            parts["serialized_bytes"] = size
            parts["serialization_overhead"] = size - sum(
                body
                for key, body in parts.items()
                if key not in {"serialized_bytes", "serialization_overhead"}
            )
        if before == canonical(budget) and size == len(canonical(value)):
            return value
    raise WorkflowError(
        "CONTEXT_ACCOUNTING_INVALID", "Reserved telemetry accounting did not converge."
    )


def decision_bytes(view):
    return len(canonical(reserved_context(view)))


def settled_setting_bytes(measure, first):
    """The setting that clears a refused brief. The check measures the view with the setting inside it, so a larger
    value can change the measured size by its digit width: re-measure at the candidate (at most three times) and
    take the larger need. ``measure(value)`` returns the bytes the view needs with ``value`` as its budget."""
    value = first
    try:
        for _ in range(3):
            need = measure(value)
            if need <= value:
                break
            value = need
    except Exception:  # a refusal path never fails because its advice could not be refined
        return first
    return value


def wire_decision_bytes(body, full=None):
    """Projected wire carries the actual full-artifact size; reserve its width."""
    value = deepcopy(body)
    if full is None:
        candidate = value.get("result")
        if isinstance(candidate, dict) and "task_view" in candidate:
            value["result"] = reserved_context(candidate)
    elif (
        isinstance(full.get("task_view"), dict) and "cache_outcome" in full["task_view"]
    ):
        reserved_bytes = decision_bytes(full)
        actual_bytes = len(canonical(full))
        if isinstance(value.get("result"), dict) and "task_view" in value["result"]:
            value["result"] = reserved_context(value["result"])
        for reference in value.get("artifact_refs", []):
            if (
                isinstance(reference, dict)
                and reference.get("content_bytes") == actual_bytes
            ):
                reference["content_bytes"] = reserved_bytes
    return len(canonical(value))


def reserved_wire_bytes(envelope,maximum):
    """Reserve only finite telemetry-related byte-count widths on host refs."""
    value=deepcopy(envelope)
    ref=value.get('artifact_ref')
    if isinstance(ref,dict) and type(ref.get('content_bytes')) is int:
        ref['content_bytes']=max(ref['content_bytes'],maximum)
    return len(canonical(value))
