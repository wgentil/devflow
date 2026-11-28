import io
import os
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import platform_runners


class PlatformRunnerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.dir = Path(self.temp.name)

    def test_runner_is_native_on_windows(self):
        path = platform_runners.make_runner(self.dir, 'check')
        head = path.read_bytes()[:2]
        if os.name == 'nt':
            self.assertTrue(path.name.endswith('.exe'), path)
            self.assertEqual(head, b'MZ')
        else:
            self.assertEqual(head, b'#!')

    def test_runner_prints_and_exits_as_asked(self):
        path = platform_runners.make_runner(self.dir, 'check', exit_code=3, stdout='hello\n')
        result = subprocess.run([str(path)], capture_output=True, text=True)
        self.assertEqual((result.returncode, result.stdout.replace('\r\n', '\n')), (3, 'hello\n'))

    def test_abs_path_is_absolute(self):
        self.assertTrue(os.path.isabs(platform_runners.abs_path('/p')))
        self.assertTrue(os.path.isabs(platform_runners.abs_path('/fixture/codex')))
        if os.name != 'nt':
            self.assertEqual(platform_runners.abs_path('/fixture/codex'), '/fixture/codex')

    def test_bare_returns_the_name(self):
        self.assertEqual(platform_runners.bare('devflow-check'), 'devflow-check')

    def test_windows_runner_bytes_follow_the_distlib_layout(self):
        launcher = b'MZ' + b'\x00' * 30
        body = platform_runners._python_body(7, 'out\n', False, None, None, '')
        path = platform_runners._build_windows_runner(self.dir, 'check', launcher, body)
        self.assertEqual(path.name, 'check.exe')
        data = path.read_bytes()
        self.assertEqual(data[:2], b'MZ')
        shebang = b'#!"' + os.fsencode(os.path.abspath(sys.executable)) + b'"\n'
        self.assertEqual(data[len(launcher):len(launcher) + len(shebang)], shebang)
        archive = zipfile.ZipFile(io.BytesIO(data[len(launcher) + len(shebang):]))
        self.assertEqual(archive.namelist(), ['__main__.py'])
        code = archive.read('__main__.py').decode()
        self.assertIn("sys.stdout.write('out\\n')", code)
        self.assertIn('sys.exit(7)', code)
        compile(code, '__main__.py', 'exec')

    def test_windows_body_variants_compile_and_run(self):
        seen = self.dir / 'seen'
        body = platform_runners._python_body(0, '', False, seen, self.dir / 'touched', 'x')
        subprocess.run([sys.executable, '-c', body], check=True)
        self.assertTrue((self.dir / 'touched').exists() and seen.exists())
        passthrough = platform_runners._python_body(0, '', True, None, None, '')
        result = subprocess.run([sys.executable, '-c', passthrough, '-c', 'print(5)'], capture_output=True, text=True)
        self.assertIn('5', result.stdout)

    def test_launcher_resolves_when_pip_is_present(self):
        try:
            data = platform_runners.read_launcher()
        except unittest.SkipTest:
            self.fail('pip._vendor.distlib launcher missing: CI must have pip')
        self.assertEqual(data[:2], b'MZ')


if __name__ == '__main__':
    unittest.main()
