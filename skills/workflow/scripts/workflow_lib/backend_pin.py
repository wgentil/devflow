"""AUT-11: which host executable identity a run is pinned to, as pure functions over `run['model_receipts']`.

A run is pinned to the `backend` its first receipt recorded. A `backend-repin` receipt (one journaled event, written
by the `host backend-repin` step and never by a reducer that hashes or probes) moves the pin for its host: later
checks compare that receipt and the receipts recorded after it. Receipts of kind `backend-repin` carry no invocation
fields, so readers that expect an invocation skip them with `is_repin`.
"""
REPIN = 'backend-repin'


def is_repin(receipt):
    return isinstance(receipt, dict) and receipt.get('kind') == REPIN


def effective_receipts(run, host):
    """The receipts a host's executable is compared with: its latest re-pin receipt and every receipt after it."""
    rows = [row for row in (run or {}).get('model_receipts', {}).values() if isinstance(row, dict)]
    cut = 0
    for index, row in enumerate(rows):
        backend = row.get('backend')
        if is_repin(row) and isinstance(backend, dict) and backend.get('host', host) == host:
            cut = index
    return rows[cut:]


def pinned_backend(run, host):
    """The identity this run holds for `host`, or None before the first receipt recorded one."""
    for row in effective_receipts(run, host):
        backend = row.get('backend')
        if isinstance(backend, dict) and backend.get('host', host) == host:
            return backend
    return None


def repin_count(run):
    return sum(1 for row in (run or {}).get('model_receipts', {}).values() if is_repin(row))


def pair(identity):
    """The path, sha256 and version of an identity, whichever of them it has."""
    return {key: identity[key] for key in ('path', 'sha256', 'version') if isinstance(identity, dict) and key in identity}


def refusal_details(host, prior, identity):
    """Details of WORKER_BACKEND_CHANGED: both identities, and whether a re-pin could apply.

    `repinnable` is true only for the same path with a different sha256 whose version is not known to be the same.
    Before the host has run, the version is unknown and the host step decides; with the version known and equal
    this is a swapped executable, not an update, and it is never offered a re-pin.
    """
    same_path = prior.get('path') == identity.get('path')
    sha_differs = prior.get('sha256') != identity.get('sha256')
    version_same = 'version' in identity and identity.get('version') == prior.get('version')
    return {'host': host, 'path': identity.get('path'), 'same_path': same_path, 'version_same': version_same,
            'repinnable': bool(same_path and sha_differs and not version_same),
            'previous': pair(prior), 'current': pair(identity)}


def next_receipt_id(run):
    """The first `backend-repin:<n>` id no receipt holds, counting from the re-pins already recorded."""
    receipts = (run or {}).get('model_receipts', {})
    number = repin_count(run) + 1
    while '%s:%d' % (REPIN, number) in receipts:
        number += 1
    return '%s:%d' % (REPIN, number)
