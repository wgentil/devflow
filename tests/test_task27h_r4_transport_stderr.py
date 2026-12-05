"""Task 27h round 4, item 1: the Windows transport path (JsonLineProcess) keeps the app-server's stderr as a bounded
tail, like the POSIX path, so a protocol refusal carries server_stderr_tail on every platform."""
import os
import sys
import time
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/workflow/scripts'))


class _AsWindows:
    """An `os` stand-in seen only by native_models, so RPC takes its Windows (transport) branch on any platform."""
    name = 'nt'

    def __getattr__(self, attribute):
        return getattr(os, attribute)


class TransportStderr(unittest.TestCase):
    def test_json_line_process_keeps_a_bounded_tail_and_never_blocks_on_a_full_pipe(self):
        from workflow_lib.process_transport import JsonLineProcess, STDERR_RAW
        server = ('import sys,json\n'
                  'for _ in range(200):\n'
                  '    sys.stderr.write("n" * 1000 + "\\n")\n'
                  'sys.stderr.write("LAST-LINE\\n");sys.stderr.flush()\n'
                  'print(json.dumps({"ok":1}),flush=True)\n')
        with JsonLineProcess([sys.executable, '-c', server], str(ROOT), 1 << 20) as process:
            self.assertEqual(process.next(10), {'ok': 1})
            deadline = time.monotonic() + 10
            while 'LAST-LINE' not in process.stderr_text() and time.monotonic() < deadline:
                time.sleep(0.05)
            text = process.stderr_text()
        self.assertIn('LAST-LINE', text)
        self.assertLessEqual(len(text.encode('utf-8')), STDERR_RAW)

    def test_a_protocol_refusal_on_the_transport_path_keeps_a_redacted_stderr_tail(self):
        from workflow_lib import native_models
        secret = 'sk-proj-abcdefghij0123456789ABCDEFGHIJ'
        server = ('import sys,json\n'
                  f'sys.stderr.write("ERROR codex_core: boom token={secret}\\n");sys.stderr.flush()\n'
                  'v=json.loads(sys.stdin.readline())\n'
                  'print(json.dumps({"id":v["id"],"error":{"code":-32000,"message":"failed"}}),flush=True)\n')
        with mock.patch.object(native_models, 'os', _AsWindows()):
            with self.assertRaises(native_models.NativeError) as caught:
                native_models.RPC(str(ROOT), [sys.executable, '-c', server])
        tail = caught.exception.details.get('server_stderr_tail')
        self.assertIsInstance(tail, str)
        self.assertIn('boom', tail)
        self.assertNotIn(secret, tail)


if __name__ == '__main__':
    unittest.main()
