"""Task 27i-2 item 6(a) (CI at 09e17ab: macOS test_task27h_r1_stderr_redaction KeyError server_stderr_tail). On POSIX the
app-server's stderr tail was read with a non-blocking drain at the moment of the refusal, so what the server wrote around
that moment could be missing. As 27h round 4 did on Windows, the tail is now read when the exchange ends: stdin is closed,
the process is given a bounded wait and then stopped, stderr is drained to EOF, then read. Every NativeError the RPC
lifecycle raises carries the bounded, redacted tail, including one raised while `initialize` runs (the
`except BaseException: close(); raise` path of RPC.__init__)."""
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/workflow/scripts'))
sys.path.insert(1, str(ROOT / 'tests'))
from workflow_lib import native_models  # noqa: E402
from workflow_lib.native_models import RPC, NativeError  # noqa: E402

SECRET = 'sk-' + 'Q7' * 30


def refused(server, **patches):
    with mock.patch.object(native_models.RPC.request, '__defaults__', (patches.get('timeout', 20),)):
        try:
            RPC(str(ROOT), [sys.executable, '-c', server])
        except NativeError as exc:
            return exc
    raise AssertionError('RPC did not refuse')


@unittest.skipUnless(os.name == 'posix', 'the POSIX transport; the Windows path is covered by test_task27h_r4_transport_stderr')
class PosixTail(unittest.TestCase):
    def assert_tail(self, error, text):
        details = error.details or {}
        self.assertIn('server_stderr_tail', details, (error.error_kind, str(error), details))
        tail = details['server_stderr_tail']
        self.assertIn(text, tail)
        self.assertLessEqual(len(tail.encode('utf-8')), 4096)
        self.assertNotIn('Q7Q7', tail)

    def test_a_diagnostic_written_just_after_the_error_response_is_kept(self):
        server = ('import sys,json,time\n'
                  'v=json.loads(sys.stdin.readline())\n'
                  'print(json.dumps({"id":v["id"],"error":{"code":-32000,"message":"failed"}}),flush=True)\n'
                  'time.sleep(0.05)\n'
                  f'sys.stderr.write("late diagnostic: workspace routing failed " + {SECRET!r} + "\\n")\n'
                  'sys.stderr.flush()\n'
                  'sys.stdin.read()\n')
        error = refused(server)
        self.assertEqual(error.details['phase'], 'protocol')
        self.assert_tail(error, 'late diagnostic: workspace routing failed')

    def test_a_slow_writer_before_the_response_is_kept_whole(self):
        server = ('import sys,json,time\n'
                  'for n in range(8):\n'
                  '    sys.stderr.write("chunk-%d " % n + "y" * 600 + "\\n"); sys.stderr.flush(); time.sleep(0.05)\n'
                  f'sys.stderr.write({SECRET!r} + " final words\\n"); sys.stderr.flush()\n'
                  'v=json.loads(sys.stdin.readline())\n'
                  'print(json.dumps({"id":v["id"],"error":{"code":-32000,"message":"failed"}}),flush=True)\n')
        self.assert_tail(refused(server), 'final words')

    def test_an_initialize_timeout_carries_the_tail(self):
        server = ('import sys,time\n'
                  'sys.stderr.write("stuck before initialize\\n"); sys.stderr.flush()\n'
                  'time.sleep(30)\n')
        error = refused(server, timeout=1)
        self.assertEqual(error.error_kind, 'timeout')
        self.assert_tail(error, 'stuck before initialize')

    def test_a_server_that_exits_before_answering_carries_the_tail(self):
        server = ('import sys\n'
                  'sys.stderr.write("fatal: cannot load config\\n"); sys.stderr.flush()\n'
                  'sys.exit(3)\n')
        error = refused(server)
        self.assert_tail(error, 'fatal: cannot load config')


if __name__ == '__main__':
    unittest.main()
