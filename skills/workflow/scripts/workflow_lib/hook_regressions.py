"""Parent-owned offline regression policy and finite returned measurements."""

import json
import math
from pathlib import Path

from .context_regressions import evaluate_context_regression
from .prepared_authority import exact, require

BOOLS = (
    "dependency_complete",
    "reconstruction_matches",
    "warm_hit",
    "dependency_change_rebuilt",
    "compaction_full",
    "handoff_full",
)
COUNTS = (
    "full_bytes",
    "delta_bytes",
    "baseline_full_fact_bytes",
    "cold_retrieval_calls",
    "warm_retrieval_calls",
    "duplicate_content_bytes",
    "native_context_copies",
)
TEXT_LISTS = ("missing_ids", "missing_facts")
BASELINE = "Equivalent full-fact fixture with whole sources, JSON+Markdown spec and duplicate native context; not old incomplete helper output."
MEASUREMENTS = "Offline bytes and selector/cache reads only; latency is informational, tokens/cost/semantic omissions remain unknown."


def read_policy(request):
    require(isinstance(request.get("fixture_root"), str), "policy")
    root = Path(request["fixture_root"]).resolve()
    path = root / "policy.json"
    require(not path.is_symlink() and path.resolve().parent == root, "policy")
    value = json.loads(path.read_text(encoding="utf-8"))
    require(
        isinstance(value, dict)
        and type(value.get("schema_version")) is int
        and value["schema_version"] == 1,
        "policy.schema_version",
    )
    return value


def validate_reply(request, body, policy):
    exact(read_policy(request), policy, "policy.current")
    exact(body.get("source_hashes"), {}, "source_hashes")
    exact(body.get("configuration_hash"), None, "configuration_hash")
    exact(body.get("artifact_refs"), [], "artifact_refs")
    result = body.get("result")
    require(
        isinstance(result, dict)
        and set(result)
        == {
            "passed",
            "problems",
            "observed",
            "policy",
            "baseline_scope",
            "measurement_limits",
        },
        "result",
    )
    exact(result["policy"], policy, "policy")
    exact(result["baseline_scope"], BASELINE, "baseline_scope")
    exact(result["measurement_limits"], MEASUREMENTS, "measurement_limits")
    observed = result["observed"]
    require(
        isinstance(observed, dict)
        and set(observed) == set(BOOLS + COUNTS + TEXT_LISTS + ("latency_ms",)),
        "observed",
    )
    for key in BOOLS:
        require(type(observed[key]) is bool, "observed." + key)
    for key in COUNTS:
        require(type(observed[key]) is int and observed[key] >= 0, "observed." + key)
    for key in TEXT_LISTS:
        require(
            isinstance(observed[key], list)
            and all(isinstance(value, str) for value in observed[key]),
            "observed." + key,
        )
    latency = observed["latency_ms"]
    require(
        type(latency) in (int, float) and math.isfinite(latency) and latency >= 0,
        "observed.latency_ms",
    )
    problems = evaluate_context_regression(observed, policy)
    exact(result["problems"], problems, "problems")
    exact(result["passed"], not problems, "passed")
