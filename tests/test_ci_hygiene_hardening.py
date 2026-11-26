import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "skills/workflow/scripts"))
from workflow_lib.test_changes import propose_test_change

WORKFLOWS = sorted((ROOT / ".github/workflows").glob("*.yml"))
USES = re.compile(r"^\s*-?\s*uses:\s*(\S+)(.*)$")


class CiHygieneTests(unittest.TestCase):
    def test_workflows_read_only_permissions(self):
        self.assertEqual(len(WORKFLOWS), 3)
        for path in WORKFLOWS:
            text = path.read_text(encoding="utf-8")
            self.assertRegex(text, r"(?m)^permissions:\n  contents: read\n", path.name)
            self.assertNotRegex(text, r"contents:\s*write", path.name)

    def test_actions_pinned_by_sha(self):
        found = 0
        for path in WORKFLOWS:
            for line in path.read_text(encoding="utf-8").splitlines():
                match = USES.match(line)
                if not match:
                    continue
                found += 1
                self.assertRegex(match.group(1), r"^[\w.-]+/[\w./-]+@[0-9a-f]{40}$", f"{path.name}: {line}")
                self.assertRegex(match.group(2), r"^\s+#\s*v\d+\S*\s*$", f"{path.name}: {line}")
        self.assertGreater(found, 0)

    def test_npm_global_installs_pinned(self):
        found = 0
        for path in WORKFLOWS:
            for line in path.read_text(encoding="utf-8").splitlines():
                if "npm install" not in line or " -g" not in line:
                    continue
                packages = [t for t in line.split("npm install", 1)[1].split() if not t.startswith("-")]
                self.assertTrue(packages, line)
                for package in packages:
                    found += 1
                    self.assertRegex(package, r"^@?[^@\s]+@\d+\.\d+\.\d+$", f"{path.name}: {line}")
        self.assertGreater(found, 0)

    def test_mode_change_hunk_rejected(self):
        with tempfile.TemporaryDirectory() as temporary:
            repo = Path(temporary).resolve()
            subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
            (repo / "tests").mkdir()
            (repo / "tests/test_locked.py").write_text("x = 1\n")
            patch = ("diff --git a/tests/test_locked.py b/tests/test_locked.py\n"
                     "old mode 100644\nnew mode 100755\n")
            run = {"id": "r", "plan": {"work_items": [{"id": "W1"}]}, "verification_proofs": {}}
            with self.assertRaisesRegex(ValueError, "mode changes are not allowed"):
                propose_test_change(run, "W1", patch, "reason", repo)


if __name__ == "__main__":
    unittest.main()
