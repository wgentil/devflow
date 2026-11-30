"""Cross-process exclusive locks on persistent one-byte lock files."""
from contextlib import contextmanager
import os
import time


def _contended(exc: OSError) -> bool:
    """Windows reports a byte range another handle has locked as a lock or sharing violation (EACCES via the CRT)."""
    return getattr(exc, 'winerror', None) in (33, 36) or exc.errno in (13, 36)


@contextmanager
def exclusive_file(handle, *, blocking: bool = True, offset: int = 0, initialize: bool = True):
    """Hold an exclusive lock until the context exits.

    A nonblocking contention raises BlockingIOError on every platform.
    Windows offsets select the mandatory byte range; POSIX uses advisory flock.
    Ownership probes may disable initialization to preserve unknown file bytes.
    """
    if type(offset) is not int or offset < 0:raise ValueError("Lock offset must be a nonnegative integer.")
    owner_pid=os.getpid()
    if os.name == 'nt':
        import msvcrt
        if initialize and offset == 0:
            handle.seek(0, os.SEEK_END)
            if handle.tell() == 0:
                # Unbuffered, so a refused write leaves nothing for a later flush or close to retry. Another process
                # that saw the file empty too may already have written and locked byte 0: that refusal is contention,
                # which the locking loop below reports.
                try:
                    os.write(handle.fileno(), b'\0')
                except OSError as exc:
                    if not _contended(exc):
                        raise
        handle.seek(offset)
        while True:
            try:
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                break
            except OSError as exc:
                if not _contended(exc):
                    raise
                if not blocking:
                    raise BlockingIOError('lock is held by another process') from exc
                time.sleep(0.05)
        try:
            yield
        finally:
            if os.getpid()==owner_pid:
                handle.seek(offset)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
    else:
        import fcntl
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | (0 if blocking else fcntl.LOCK_NB))
        try:
            yield
        finally:
            if os.getpid()==owner_pid:fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def sync_directory(path):
    """Persist a completed rename where the platform exposes directory fsync."""
    if os.name == 'nt':
        return
    descriptor = os.open(path, os.O_RDONLY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)
