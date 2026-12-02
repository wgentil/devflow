"""Task 27b F4(a): every --loaded-release says it is the path of the JSON file `run.py version` printed when the skill
was loaded, not the release hash. In the walkthrough a host passed the release_id hash and was refused."""
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/workflow/scripts'))


def loaded_release_actions():
    import run
    parser = run.build_parser()
    found = []

    def walk(p, path):
        for action in p._actions:
            if '--loaded-release' in getattr(action, 'option_strings', ()):
                found.append((' '.join(path), action))
            choices = getattr(action, 'choices', None)
            if isinstance(choices, dict):
                for name, sub in choices.items():
                    if hasattr(sub, '_actions'):
                        walk(sub, path + [name])
    walk(parser, [])
    return found


class LoadedReleaseGuidance(unittest.TestCase):
    def test_every_loaded_release_flag_names_the_saved_version_file(self):
        found = loaded_release_actions()
        self.assertEqual(sorted(name for name, _ in found), ['host attach', 'host handoff-accept', 'host legacy-adopt'])
        for name, action in found:
            with self.subTest(command=name):
                text = action.help or ''
                self.assertIn('run.py version', text)
                self.assertIn('path', text.lower())
                self.assertIn('not the release', text.lower())
                self.assertEqual(action.metavar, 'RELEASE_JSON')

    def test_the_docs_tell_the_host_to_save_version_output_at_load(self):
        hosts = (ROOT / 'docs/hosts.md').read_text(encoding='utf-8')
        self.assertNotIn('--loaded-release <descriptor>', hosts)
        self.assertIn('--loaded-release <release.json>', hosts)
        for path in ('docs/hosts.md', 'docs/developer-cli.md', 'skills/workflow/SKILL.md'):
            with self.subTest(path=path):
                text = (ROOT / path).read_text(encoding='utf-8')
                self.assertIn('run.py version > release.json', text)


if __name__ == '__main__':
    unittest.main()
