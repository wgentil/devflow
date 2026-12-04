"""Task 27h round 1, Minor 5: argv-named files are hashed in chunks, never read whole into memory."""
import hashlib
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/workflow/scripts'))


class Chunked(unittest.TestCase):
    def test_no_whole_file_read(self):
        from workflow_lib.evidence import argv_file_hashes
        with tempfile.TemporaryDirectory() as temp:
            repo = Path(temp)
            data = b'x' * (3 * 1024 * 1024 + 7)
            (repo / 'runner.py').write_bytes(data)
            with mock.patch.object(Path, 'read_bytes', side_effect=AssertionError('whole-file read')):
                found = argv_file_hashes(['python3', 'runner.py'], repo, [])
            self.assertEqual(found, {'runner.py': hashlib.sha256(data).hexdigest()})


if __name__ == '__main__':
    unittest.main()
