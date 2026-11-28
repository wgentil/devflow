"""Size-capped repository reads with explicit omissions, and streaming digests."""
from __future__ import annotations

import hashlib
from pathlib import Path

from .limits import LIMITS

DEFAULT_READ_LIMIT = LIMITS['repository.read_max_bytes'].default

CHUNK_BYTES = 1_048_576
READ_LIMIT_EXCEEDED = 'READ_LIMIT_EXCEEDED'


def omission(path: Path, size: int) -> dict:
    return {'path': str(path), 'reason': READ_LIMIT_EXCEEDED, 'bytes': size}


def over_limit_error(code: str, message: str, omitted: dict, effective: dict):
    """A refusal of a file over the effective read cap: the limit fields, plus the omission record."""
    from .limits import limit_error
    error = limit_error(code, 'repository.read_max_bytes', omitted['bytes'], effective, message)
    error.details['omission'] = omitted
    return error


def read_capped(path: Path, limit: int | None = None) -> tuple[bytes | None, dict | None]:
    """Return (content, None), or (None, omission) when the file exceeds `limit` bytes.

    `limit` is the effective ``repository.read_max_bytes`` the caller resolved from its settings; None means the
    registered default.

    Never loads more than limit + 1 bytes; OS errors propagate to the caller.
    """
    path = Path(path)
    limit = DEFAULT_READ_LIMIT if limit is None else limit
    with path.open('rb') as handle:
        raw = handle.read(limit + 1)
    if len(raw) <= limit:
        return raw, None
    return None, omission(path, path.stat().st_size)


def update_from_file(digest, path: Path) -> None:
    """Feed a file into a hash object in CHUNK_BYTES chunks, never holding it whole."""
    with Path(path).open('rb') as handle:
        while chunk := handle.read(CHUNK_BYTES):
            digest.update(chunk)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    update_from_file(digest, path)
    return digest.hexdigest()
