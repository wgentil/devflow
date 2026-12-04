"""Task 27h round 1, Minor 6: a worker whose Process object the executor already closed (`sentinel` raises ValueError)
has exited; the cancellation report never raises for it."""
import unittest

import test_platform_efficiency  # noqa: F401  (puts scripts/ on sys.path)
import platform_test_workers as workers


class Closed:
    exitcode = None

    @property
    def sentinel(self):
        raise ValueError('process object is closed')


class ClosedWorker(unittest.TestCase):
    def test_a_closed_process_has_exited(self):
        self.assertIs(workers.worker_exited(Closed()), True)


if __name__ == '__main__':
    unittest.main()
