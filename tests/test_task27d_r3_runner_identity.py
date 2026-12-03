"""Task 27d round 3, M1 and M2: what counts as an importing runner.

M1: `-m unittest` counts only when argv[0] resolves (by `resolve_command`'s own decision) to an interpreter outside the
repository or to a venv interpreter; a repository script named `python3` does not. `-I`, `-P` and `-E` change what the
module import finds, so the rule does not apply under them. M2: the shipped runner is compared with line endings
normalised, so a CRLF checkout of either copy still matches."""
import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/workflow/scripts'))
sys.path.insert(0, str(ROOT / 'tests'))
from test_task27d_importing_runner import PATHS, SHIPPED, WALKTHROUGH4, project, unbound  # noqa: E402


class InterpreterIdentity(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='devflow 27d m1 ')
        self.addCleanup(temp.cleanup)
        self.repo = project(Path(temp.name) / 'app')

    def script(self, relative):
        path = self.repo / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('#!/bin/sh\nexec python3 tests/test_slug.py\n')
        path.chmod(path.stat().st_mode | stat.S_IXUSR)
        return relative

    def test_a_repository_script_named_python_does_not_count(self):
        name = self.script('tools/python3')
        self.assertEqual(unbound([name, '-m', 'unittest', 'tests/test_slug.py'], PATHS, repo=self.repo), ['tests/__init__.py'])
        self.assertEqual(unbound([name, '-B', 'tools/test_runner_v2.py', 'tests/test_slug.py'], PATHS, repo=self.repo),
                         ['tests/__init__.py'])

    @unittest.skipIf(os.name == 'nt', 'POSIX venv layout')
    def test_a_venv_interpreter_in_the_repository_counts(self):
        venv = self.repo / '.venv'
        (venv / 'bin').mkdir(parents=True)
        (venv / 'pyvenv.cfg').write_text('home = /usr/bin\n')
        os.symlink(sys.executable, venv / 'bin' / 'python3')
        self.assertEqual(unbound(['.venv/bin/python3', '-m', 'unittest', 'tests/test_slug.py'], PATHS, repo=self.repo), [])

    def test_an_interpreter_outside_the_repository_counts(self):
        self.assertEqual(unbound([sys.executable, '-m', 'unittest', 'tests/test_slug.py'], PATHS, repo=self.repo), [])

    def test_isolation_flags_turn_the_rule_off(self):
        for flags in (['-I'], ['-P'], ['-E'], ['-BI'], ['-B', '-E']):
            with self.subTest(flags=flags):
                self.assertEqual(unbound([sys.executable, *flags, '-m', 'unittest', 'tests/test_slug.py'], PATHS, repo=self.repo),
                                 ['tests/__init__.py'])
                self.assertEqual(unbound([sys.executable, *flags, 'tools/test_runner_v2.py', 'tests/test_slug.py'], PATHS,
                                         repo=self.repo), ['tests/__init__.py'])


class LineEndings(unittest.TestCase):
    def test_a_crlf_copy_of_the_shipped_runner_still_matches(self):
        with tempfile.TemporaryDirectory(prefix='devflow 27d m2 ') as temp:
            crlf = SHIPPED.read_bytes().replace(b'\r\n', b'\n').replace(b'\n', b'\r\n')
            repo = project(Path(temp) / 'app', crlf)
            self.assertEqual(unbound(WALKTHROUGH4, PATHS, repo=repo), [])
            changed = project(Path(temp) / 'changed', crlf + b'# local change\r\n')
            self.assertEqual(unbound(WALKTHROUGH4, PATHS, repo=changed), ['tests/__init__.py'])

    def test_gitattributes_pins_the_shipped_runner_to_lf(self):
        text = (ROOT / '.gitattributes').read_text(encoding='utf-8')
        self.assertIn('docs/examples/test_runner_v2.py text eol=lf', text.splitlines())


if __name__ == '__main__':
    unittest.main()
