"""Retained parent verification reuses the accepted prepared-result validator."""

from copy import deepcopy
from dataclasses import replace

from .document_units import canonical
from .hook_envelopes import _require


def compare(actual, expected, path=()):
    if (
        len(path) == 2
        and path[0] == "preparation"
        and path[1] in ("preflight_ms", "worker_ms", "total_ms")
    ):
        _require(type(actual) is int and actual >= 0, path)
    elif isinstance(expected, dict):
        _require(isinstance(actual, dict), path)
        for key in sorted(actual.keys() - expected.keys()):
            _require(False, path + (key,))
        for key in sorted(expected.keys() - actual.keys()):
            _require(False, path + (key,))
        for key in expected:
            compare(actual[key], expected[key], path + (key,))
    else:
        _require(canonical(actual) == canonical(expected), path)


def verify_prepared(root, prepared, result, *, finished=False):
    from .prepared_authority import validate_prepared_result

    payload = deepcopy(prepared.payload)
    if finished:
        payload["envelope"]["preparation"].update(
            journal_version=prepared.journal_version, binding_hash=prepared.binding_hash
        )
    validate_prepared_result(replace(prepared, payload=payload), result)
