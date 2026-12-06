"""Task 27i-2 fix round 3 (Windows CI run 47589285689). On Windows the Codex home pin must be derived, hashed and shown
the same way on every path: the effective home is CODEX_HOME, else the user profile's .codex (os.path.expanduser uses
USERPROFILE there and ignores HOME, as Codex itself resolves its home), its identity is the sha256 of the case- and
separator-normalized realpath (os.path.normcase), and its display form uses "~" and "/" whatever the platform. These
tests reproduce the Windows path rules on POSIX through ntpath."""
import hashlib
import ntpath
import posixpath
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/workflow/scripts'))
sys.path.insert(1, str(ROOT / 'tests'))
from workflow_lib import native_models  # noqa: E402

PROFILE = 'C:\\Users\\Someone'


class WindowsRules(unittest.TestCase):
    def test_the_display_form_uses_a_forward_slash(self):
        self.assertEqual(native_models._shown(PROFILE + '\\.codex', pathmod=ntpath, home=PROFILE), '~/.codex')
        self.assertEqual(native_models._shown(PROFILE + '\\work\\codex-home', pathmod=ntpath, home=PROFILE),
                         '~/work/codex-home')

    def test_the_home_prefix_matches_without_regard_to_case(self):
        self.assertEqual(native_models._shown('c:\\users\\someone\\.codex', pathmod=ntpath, home=PROFILE), '~/.codex')

    def test_a_path_outside_the_profile_is_not_shortened(self):
        self.assertEqual(native_models._shown('D:\\codex', pathmod=ntpath, home=PROFILE), 'D:\\codex')
        self.assertEqual(native_models._shown(PROFILE + 'Other\\.codex', pathmod=ntpath, home=PROFILE),
                         PROFILE + 'Other\\.codex')

    def test_the_identity_ignores_case_and_separator_spelling(self):
        self.assertEqual(native_models.codex_home_id(PROFILE + '\\.codex', pathmod=ntpath),
                         native_models.codex_home_id('c:/users/someone/.codex', pathmod=ntpath))
        self.assertNotEqual(native_models.codex_home_id(PROFILE + '\\.codex', pathmod=ntpath),
                            native_models.codex_home_id('C:\\Users\\Other\\.codex', pathmod=ntpath))

    def test_posix_identities_are_unchanged(self):
        self.assertEqual(native_models.codex_home_id('/Users/someone/.codex', pathmod=posixpath),
                         hashlib.sha256(b'/Users/someone/.codex').hexdigest())
        self.assertEqual(native_models._shown('/Users/someone/.codex', pathmod=posixpath, home='/Users/someone'),
                         '~/.codex')


if __name__ == '__main__':
    unittest.main()
