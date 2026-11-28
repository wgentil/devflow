"""Immutable parent inputs in journal-selected scope/epoch directories.

Control-root write access is the trust boundary, as for journal/artifact files.
No returned artifact selects a directory/record; no journal write or mutable index.
"""

import json
import re
from copy import deepcopy
from pathlib import Path

from .document_units import canonical, digest
from .limits import LIMITS, effective_value, limit_error
from .store import WorkflowError, _atomic_json, _exclusive

PATH = ("preparation", "retained_inputs")
MAX_RECORDS = 64


def read_cap():
    """A read-back is bounded only by the artifact limit's hard bound; the content hash guards integrity."""
    return LIMITS["context.artifact_max_bytes"].hard_max


def write_cap(p):
    """The effective ``context.artifact_max_bytes`` for a retained input: the parent holds the run, and a hook path never
    blocks on settings."""
    data = p._state.get("data") if isinstance(getattr(p, "_state", None), dict) else None
    run = (data or {}).get("runs", {}).get(p.scope.get("run_id")) if isinstance(data, dict) else None
    return effective_value("context.artifact_max_bytes", data=data, run=run, lenient=True)


def over_cap(what, measured, cap):
    name = "context.artifact_max_bytes"
    if cap["source"] == "hard-bound":
        # The hard bound cannot be raised; the retained inputs of other scopes must go instead. No command removes them:
        # releasing the preparations that hold them lets the next preparation collect the retired scopes.
        advice = (f"This is the hard bound of {name}, which no setting raises. Release the preparations that hold retained parent "
                  "inputs; the next preparation collects retired scopes.")
    else:
        advice = f"Raise {cap['setting']} in docs/devflow-settings.json."
    raise limit_error("CONTEXT_PARENT_INPUT_OVERFLOW", name, measured, cap, f"{what} is {measured} bytes; {name} is {cap['value']} bytes. {advice}")


def require(ok, path):
    from .hook_envelopes import _require

    _require(ok, path)


def scope_identity(scope, version):
    binding = scope.get("binding_id")
    return {
        "kind": "binding" if binding is not None else "run",
        "id": binding if binding is not None else scope["run_id"],
        "revision": scope.get("revision"),
        "journal_version": version,
    }


def directory(root, scope, version):
    from .storage_format import confined_path

    try:
        return confined_path(
            Path(root),
            "context-verification-inputs/" + digest(scope_identity(scope, version)),
        )
    except WorkflowError as exc:
        from .hook_envelopes import HookReferenceError

        raise HookReferenceError(PATH + ("content",)) from exc


def read_record(path):
    from .hook_envelopes import HookReferenceError

    try:
        require(not path.is_symlink() and path.is_file(), PATH + ("content",))
        with path.open("rb") as stream:
            raw = stream.read(read_cap() + 1)
        require(len(raw) <= read_cap(), PATH + ("size",))
        wrapper = json.loads(raw)
        require(
            isinstance(wrapper, dict)
            and set(wrapper) == {"schema_version", "content_hash", "value"}
            and type(wrapper["schema_version"]) is int
            and wrapper["schema_version"] == 1,
            PATH + ("schema",),
        )
        body = wrapper["value"]
        require(digest(body) == wrapper["content_hash"], PATH + ("digest",))
        require(
            isinstance(body, dict)
            and set(body)
            == {
                "schema_version",
                "envelope",
                "selection",
                "scope",
                "preparation_identity",
            }
            and type(body["schema_version"]) is int
            and body["schema_version"] == 1,
            PATH + ("schema",),
        )
        return body
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise HookReferenceError(PATH + ("content",)) from exc


def restore(root, path, body, state, scope):
    """Reconstruct only the input container; never compose/cache/select a view."""
    from .context_preparation import PreparedContext, _identity

    identity = body["preparation_identity"]
    require(
        isinstance(identity, dict)
        and set(identity)
        == {
            "root",
            "binding_hash",
            "journal_version",
            "binding_id",
            "revision",
            "source_bindings",
            "worker_request_hash",
        },
        PATH + ("identity",),
    )
    require(
        identity["root"] == str(Path(root).resolve())
        and type(identity["journal_version"]) is int
        and identity["journal_version"] == state["version"],
        PATH + ("identity",),
    )
    require(
        scope_identity(body["scope"], identity["journal_version"])
        == scope_identity(scope, state["version"]),
        PATH + ("scope",),
    )
    require(
        body["scope"]["run_id"] == scope["run_id"]
        and all(
            identity[k] == body["scope"].get(k) for k in ("binding_id", "revision")
        ),
        PATH + ("scope",),
    )
    selection = deepcopy(body["selection"])
    sources = selection.pop("source_inputs")
    policy = selection.pop("document_policy")
    files = selection.pop("source_hashes")
    require(files == identity["source_bindings"]["files"], PATH + ("sources",))
    run = state["data"].get("runs", {}).get(scope["run_id"])
    require(isinstance(run, dict), ("scope", "run_id"))
    items = {i["id"]: i for i in run["plan"]["work_items"]}
    ids = selection["item_ids"]
    require(all(i in items for i in ids), PATH + ("items",))
    payload = {
        "root": str(Path(root).resolve()),
        "scope": deepcopy(body["scope"]),
        "run": {
            "id": run["id"],
            "plan": {"work_items": [deepcopy(items[i]) for i in ids]},
        },
        "envelope": deepcopy(body["envelope"]),
        "selection": selection,
        "sources": sources,
        "policy": policy,
    }
    key = _identity(
        str(Path(root).resolve()),
        state["version"],
        body["scope"],
        payload,
        identity["source_bindings"],
    )
    require(
        re.fullmatch("[0-9a-f]{64}", path.stem) is not None
        and path.stem == key == identity["binding_hash"],
        PATH + ("key",),
    )
    transport = {
        "schema_version": 1,
        "root": str(Path(root).resolve()),
        "binding_hash": key,
        "payload": payload,
    }
    request = {
        "root": str(Path(root).resolve()),
        "run_id": run["id"],
        "preparation_ref": {
            "schema_version": 1,
            "id": digest(transport),
            "binding_hash": key,
        },
        "binding_hash": key,
    }
    require(identity["worker_request_hash"] == digest(request), PATH + ("identity",))
    require(
        bool(identity["source_bindings"]["storage_identity"])
        == bool(state.get("_storage")),
        PATH + ("storage_identity",),
    )
    return PreparedContext(
        str(Path(root).resolve()),
        state["version"],
        deepcopy(body["scope"]),
        payload,
        deepcopy(identity["source_bindings"]),
        0,
        key,
        state,
    )


def records(root, state, scopes):
    """Inspect every published file in directories chosen independently of IPC."""
    from .storage_format import confined_path

    result = []
    for scope in scopes:
        base = directory(root, scope, state["version"])
        if not base.exists():
            continue
        require(base.is_dir() and not base.is_symlink(), PATH + ("content",))
        for path in sorted(base.iterdir()):
            # Only the atomic publisher's in-flight temporary name is ignored.
            if re.fullmatch(r"\.[0-9a-f]{64}\.json\.[^/]+\.tmp", path.name):
                continue
            require(
                path.suffix == ".json"
                and re.fullmatch("[0-9a-f]{64}", path.stem) is not None,
                PATH + ("key",),
            )
            try:
                confined_path(
                    Path(root), path.relative_to(Path(root).resolve()).as_posix()
                )
            except WorkflowError:
                require(False, PATH + ("content",))
            body = read_record(path)
            try:
                result.append(restore(root, path, body, state, scope))
            except (OSError, ValueError, KeyError, TypeError) as exc:
                from .hook_envelopes import HookReferenceError

                raise HookReferenceError(PATH + ("content",)) from exc
    require(bool(result), PATH + ("content",))
    return result


def retain(root, p):
    """Publish once before dispatch; an existing record is never repaired."""
    from .context_preparation import _identity, assert_preparation_current

    require(
        p.binding_hash
        == _identity(p.root, p.journal_version, p.scope, p.payload, p.source_bindings),
        PATH + ("identity",),
    )
    with _exclusive(Path(root)):
        assert_preparation_current(root, p, p._state, phase="retain")
        collect_retired(root, p._state, ignore_pin=getattr(p._pin, "path", None))
        base = directory(root, p.scope, p.journal_version)
        base.mkdir(parents=True, exist_ok=True, mode=0o700)
        path = base / (p.binding_hash + ".json")
        body = record_for(p)
        wrapper = {"schema_version": 1, "content_hash": digest(body), "value": body}
        size = len(canonical(wrapper))
        cap = write_cap(p)
        if size > cap["value"]:
            over_cap("The retained verification input", size, cap)
        if path.exists() or path.is_symlink():
            require(read_record(path) == body, PATH + ("digest",))
        else:
            files = list(base.parent.glob("*/*.json"))
            require(len(files) < MAX_RECORDS, PATH + ("capacity",))
            held = sum(f.lstat().st_size for f in files) + size
            # The store holds every scope, so its total is bounded by the hard bound; each record by its own run's limit.
            hard = LIMITS["context.artifact_max_bytes"].hard_max
            if held > hard:
                over_cap("The retained verification inputs together", held, {**cap, "value": hard, "source": "hard-bound"})
            _atomic_json(path, wrapper)
        require(read_record(path) == body, PATH + ("digest",))
    return p


def collect_retired(root, state=None, *, ignore_pin=None):
    """Collect expired outer artifacts/inputs using already-held journal state."""
    if state is None:
        return
    from .storage_format import confined_path

    with _exclusive(Path(root)):
        pins = Path(root) / "pins"
        if pins.is_symlink() or (
            pins.exists() and any(f != ignore_pin for f in pins.iterdir())
        ):
            return
        base = confined_path(Path(root), "context-verification-inputs")
        if not base.exists():
            return
        for folder in list(base.iterdir()):
            if folder.is_symlink() or not folder.is_dir():
                continue
            removed = False
            for path in list(folder.glob("*.json")):
                try:
                    body = read_record(path)
                    identity = body["preparation_identity"]
                    version = identity["journal_version"]
                    if type(version) is not int or version >= state["version"]:
                        continue
                    if (
                        folder.name != digest(scope_identity(body["scope"], version))
                        or path.stem != identity["binding_hash"]
                    ):
                        continue
                    artifacts = confined_path(Path(root), "context-artifacts")
                    if artifacts.exists():
                        for artifact in artifacts.glob("*.json"):
                            if artifact.is_symlink():
                                continue
                            value = json.loads(artifact.read_bytes())
                            if (
                                digest(value) != artifact.stem
                                or value.get("builder_version") != 1
                            ):
                                continue
                            content = value.get("value", {})
                            prep = content.get("preparation", {})
                            paired = (
                                prep.get("binding_hash") == path.stem
                                and prep.get("journal_version") == version
                            )
                            worker = value.get("identity") == {
                                "hook": "prepare-context",
                                "request_hash": identity["worker_request_hash"],
                            }
                            if paired or worker:
                                artifact.unlink()
                    path.unlink()
                    removed = True
                except (WorkflowError, OSError, ValueError, KeyError, TypeError):
                    continue
            if removed:
                try:
                    folder.rmdir()
                except OSError:
                    pass


def record_for(p):
    selection = deepcopy(p.payload["selection"])
    selection["source_inputs"] = deepcopy(p.payload["sources"])
    selection["document_policy"] = deepcopy(p.payload["policy"])
    selection["source_hashes"] = deepcopy(p.source_bindings["files"])
    transport = {
        "schema_version": 1,
        "root": p.root,
        "binding_hash": p.binding_hash,
        "payload": p.payload,
    }
    request = {
        "root": p.root,
        "run_id": p.scope["run_id"],
        "preparation_ref": {
            "schema_version": 1,
            "id": digest(transport),
            "binding_hash": p.binding_hash,
        },
        "binding_hash": p.binding_hash,
    }
    return {
        "schema_version": 1,
        "envelope": deepcopy(p.payload["envelope"]),
        "selection": selection,
        "scope": deepcopy(p.scope),
        "preparation_identity": {
            "root": p.root,
            "binding_hash": p.binding_hash,
            "journal_version": p.journal_version,
            "binding_id": p.scope.get("binding_id"),
            "revision": p.scope.get("revision"),
            "source_bindings": deepcopy(p.source_bindings),
            "worker_request_hash": digest(request),
        },
    }
