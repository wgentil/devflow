"""Task 27h round 1, Minor 1: the app-server stderr tail is redacted before it is cut, so a secret split by the tail
boundary never survives as a bare fragment, and the server's own error text is redacted too (it is echoed into
recovery notes)."""
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/workflow/scripts'))


class Redaction(unittest.TestCase):
    def test_a_secret_cut_by_the_tail_boundary_is_redacted(self):
        from workflow_lib.native_models import RPC, NativeError
        secret = 'sk-' + 'Q7' * 30
        server = ('import sys,json\n'
                  f'sys.stderr.write({secret!r} + "\\n" + "y" * 4080)\n'
                  'sys.stderr.flush()\n'
                  'v=json.loads(sys.stdin.readline())\n'
                  'print(json.dumps({"id":v["id"],"error":{"code":-32000,"message":"failed"}}),flush=True)\n')
        with self.assertRaises(NativeError) as caught:
            RPC(str(ROOT), [sys.executable, '-c', server])
        details = caught.exception.details  # task 27i-2: a failure names the NativeError kind it saw
        self.assertIn('server_stderr_tail', details, (caught.exception.error_kind, str(caught.exception), details))
        tail = details['server_stderr_tail']
        self.assertLessEqual(len(tail.encode('utf-8')), 4096)
        self.assertNotIn('Q7Q7', tail)

    def test_the_server_error_text_is_redacted(self):
        from workflow_lib.native_models import protocol_error
        error = protocol_error({'code': -32000, 'message': 'auth failed token=sk-proj-abcdefghijklmnop0123'})
        self.assertNotIn('abcdefghijklmnop0123', error.details['server_error'])
        self.assertNotIn('abcdefghijklmnop0123', str(error))
        self.assertIn('auth failed', error.details['server_error'])


if __name__ == '__main__':
    unittest.main()
