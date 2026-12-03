"""Best-effort, idempotent measurements for deterministic helper operations."""

from __future__ import annotations

import json
import os
from pathlib import Path
from .platform_lock import exclusive_file
from .utf8_io import warn_utf8

REQUIRED = {"operation_id", "operation", "duration_ms", "result", "input_bytes", "output_bytes"}


def locked_append(root: Path, log_name: str, lock_name: str, entry: dict, *, keep_refusals: bool = True) -> dict:
    """Append one JSON line under an exclusive lock. A repeated ``operation_id`` with the same outcome is not written twice.
    A refusal (an entry with a ``reason_code``) is always written, and a success after a refusal is a different outcome:
    both are evidence of what happened, whatever operation ID the caller reused (AUT-10)."""
    root.mkdir(parents=True, exist_ok=True)
    log_path = root / log_name
    lock_path = root / lock_name
    with lock_path.open("a+") as lock, exclusive_file(lock):
        if log_path.exists() and entry.get("operation_id") is not None and not (keep_refusals and entry.get("reason_code")):
            for line in log_path.read_text(encoding="utf-8").splitlines():
                row = json.loads(line)
                if (row.get("operation_id") == entry["operation_id"] and row.get("result") == entry.get("result")
                        and (not keep_refusals or not row.get("reason_code"))):
                    return {"recorded": True, "duplicate": True}
        with log_path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(entry, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n")
            handle.flush()
            os.fsync(handle.fileno())
    return {"recorded": True, "duplicate": False}


def record_offload(root: Path, measurement: dict) -> dict:
    """Append one measurement without changing the operation's result on failure."""
    try:
        if not isinstance(measurement, dict) or not REQUIRED.issubset(measurement):
            return {"recorded": False, "gap": "invalid_measurement"}
        entry = {key: measurement[key] for key in REQUIRED}
        for key in ("run_id", "attempt_id", "work_item", "stage", "model", "argv", "reason_code", "recovery", "subject", "ts",
                    "journal_operation_ids", "blocker_ids", "perspective", "contract_scope", "extension_scope"):
            if measurement.get(key) is not None:
                entry[key] = measurement[key]
        if any(not isinstance(entry[key], int) or entry[key] < 0 for key in ("duration_ms", "input_bytes", "output_bytes")):
            return {"recorded": False, "gap": "invalid_measurement"}
        return locked_append(Path(root), "offload.jsonl", ".offload.lock", entry)
    except Exception as exc:  # telemetry never masks the measured operation
        warn_utf8(f"devflow: warning: offload telemetry gap: {exc}")
        return {"recorded": False, "gap": str(exc)}
