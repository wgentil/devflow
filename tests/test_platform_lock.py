import multiprocessing
import tempfile
import unittest
import time
import os
from pathlib import Path

from skills.workflow.scripts.workflow_lib.platform_lock import exclusive_file


def contend(path, queue):
    with Path(path).open('a+b') as handle:
        try:
            with exclusive_file(handle, blocking=False):
                queue.put('acquired')
        except BlockingIOError:
            queue.put('blocked')


class PlatformLockTests(unittest.TestCase):
    def test_nonblocking_contention_and_release_across_processes(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'lock'
            queue = multiprocessing.Queue()
            with path.open('a+b') as handle:
                with exclusive_file(handle):
                    child = multiprocessing.Process(target=contend, args=(str(path), queue))
                    child.start(); child.join(5)
                    self.assertEqual(child.exitcode, 0)
                    self.assertEqual(queue.get(timeout=2), 'blocked')
            child = multiprocessing.Process(target=contend, args=(str(path), queue))
            child.start(); child.join(5)
            self.assertEqual(child.exitcode, 0)
            self.assertEqual(queue.get(timeout=2), 'acquired')

    @unittest.skipUnless(os.name == 'nt', 'Windows byte-range lock retry behavior')
    def test_blocking_lock_waits_longer_than_msvcrt_default_retry_window(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'lock'
            queue = multiprocessing.Queue()
            with path.open('a+b') as handle:
                with exclusive_file(handle):
                    child = multiprocessing.Process(target=contend_blocking, args=(str(path), queue))
                    child.start()
                    time.sleep(1.5)
                child.join(5)
                self.assertEqual(child.exitcode, 0)
                self.assertEqual(queue.get(timeout=2), 'acquired')


def contend_blocking(path, queue):
    with Path(path).open('a+b') as handle:
        with exclusive_file(handle):
            queue.put('acquired')

class DirectorySyncTests(unittest.TestCase):
    def test_windows_directory_sync_is_skipped_after_file_fsync(self):
        from unittest.mock import patch
        from skills.workflow.scripts.workflow_lib import platform_lock
        directory = Path('unused')
        with patch.object(platform_lock.os, 'name', 'nt'):
            with patch.object(platform_lock.os, 'open', side_effect=AssertionError('directory opened')):
                platform_lock.sync_directory(directory)


class WindowsInitializationRaceTests(unittest.TestCase):
    """Two processes open a new lock file together: both see it empty, one writes and locks byte 0 first, and the
    other's initializing write then hits that locked byte (Windows CI: PermissionError from handle.flush)."""

    def test_refused_initializing_write_is_contention_not_a_crash(self):
        import errno
        import sys
        import types
        from unittest.mock import patch
        from skills.workflow.scripts.workflow_lib import platform_lock

        def locked(*_args):
            raise PermissionError(errno.EACCES, 'Permission denied')

        fake = types.SimpleNamespace(LK_NBLCK=2, LK_UNLCK=0, locking=locked)

        class RacingHandle:
            # The winner locked byte 0 after we saw the file empty: any write we push to the file is refused.
            mode = 'a+b'

            def __init__(self, raw):
                self.raw, self.pending = raw, b''

            def fileno(self):
                return self.raw.fileno()

            def seek(self, *args):
                self.flush()
                return self.raw.seek(*args)

            def tell(self):
                return self.raw.tell() + len(self.pending)

            def write(self, data):
                self.pending += data
                return len(data)

            def flush(self):
                if self.pending:
                    locked()

        with tempfile.TemporaryDirectory() as directory, (Path(directory) / 'lock').open('a+b') as raw:
            handle = RacingHandle(raw)
            with patch.object(platform_lock.os, 'name', 'nt'), patch.dict(sys.modules, {'msvcrt': fake}), \
                    patch.object(platform_lock.os, 'write', side_effect=locked):
                with self.assertRaises(BlockingIOError):
                    with platform_lock.exclusive_file(handle, blocking=False):
                        self.fail('acquired a lock another process holds')
            handle.flush()  # nothing left buffered to fail when the caller closes the file
