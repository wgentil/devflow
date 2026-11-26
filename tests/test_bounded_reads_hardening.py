import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills/workflow/scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from workflow_lib import bounded_io, evidence
from workflow_lib.document_units import select_document_units
from workflow_lib.repo_specs import read_spec_pair
from workflow_lib.store import WorkflowError

CAP = bounded_io.DEFAULT_READ_LIMIT


def git_repo(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q", str(path)], check=True)
    subprocess.run(["git", "-C", str(path), "-c", "user.name=x", "-c", "user.email=x@y", "commit",
                    "--allow-empty", "-qm", "base"], check=True)
    return path


def legacy_fingerprint(repo: Path) -> dict:
    """The pre-streaming algorithm: whole-file read_bytes for every untracked file."""
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo, capture_output=True, text=True, check=True).stdout.strip()
    status = subprocess.run(["git", "status", "--porcelain", "--untracked-files=all"], cwd=repo,
                            capture_output=True, text=True, check=True).stdout
    changed = subprocess.run(["git", "diff", "--binary", "HEAD"], cwd=repo, capture_output=True, check=True).stdout
    names = subprocess.run(["git", "ls-files", "--others", "--exclude-standard", "-z"], cwd=repo,
                           capture_output=True, check=True).stdout.decode().split("\0")
    digest = hashlib.sha256(status.encode("utf-8") + changed)
    for name in sorted(n for n in names if n):
        digest.update(name.encode("utf-8"))
        digest.update((repo / name).read_bytes())
    return {"head": head, "worktree_digest": digest.hexdigest()}


class FingerprintStreamingTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.repo = git_repo(Path(self.temp.name) / "repo")

    def test_fingerprint_streams_untracked_files(self):
        big = self.repo / "big.bin"
        payload = b"abc" * (3 * 1024 * 1024)
        big.write_bytes(payload)
        (self.repo / "small.txt").write_text("hi")
        expected = legacy_fingerprint(self.repo)
        with mock.patch.object(Path, "read_bytes", side_effect=AssertionError("whole-file read")):
            current = evidence.repository_fingerprint(self.repo)
        self.assertEqual(current, expected)
        self.assertEqual(hashlib.sha256(payload).hexdigest(), bounded_io.sha256_file(big))
        big.write_bytes(payload[:-1] + b"d")
        self.assertNotEqual(evidence.repository_fingerprint(self.repo), expected)

    def test_fingerprint_matches_legacy_for_sizes_around_chunk_and_cap(self):
        for size in (0, 1, bounded_io.CHUNK_BYTES - 1, bounded_io.CHUNK_BYTES, bounded_io.CHUNK_BYTES + 1, CAP + 5):
            (self.repo / f"f{size}.dat").write_bytes(bytes(i % 251 for i in range(size)))
        self.assertEqual(evidence.repository_fingerprint(self.repo), legacy_fingerprint(self.repo))

    def test_fingerprint_computed_once_per_gate(self):
        from workflow_lib import gates
        run = {"repositories": {"r": {"location": str(self.repo)}}, "required_hardening_gates": ["a", "b", "c"],
               "hardening_config_hash": "h"}
        fingerprint = evidence.repository_fingerprint(self.repo)
        run["hardening_proofs"] = {k: {"passed": True, "config_hash": "h", "repo_id": "r",
                                       "repository_fingerprint": fingerprint} for k in "abc"}
        with mock.patch.object(evidence, "repository_fingerprint", wraps=evidence.repository_fingerprint) as spy:
            self.assertTrue(gates.hardening_ready(run))
        self.assertEqual(spy.call_count, 1)


class CappedReadTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def over(self, name, text="x"):
        path = self.root / name
        path.write_text(text * (CAP + 1))
        return path

    def test_read_capped_contract(self):
        small = self.root / "s.txt"
        small.write_bytes(b"data")
        self.assertEqual(bounded_io.read_capped(small, 4), (b"data", None))
        raw, omission = bounded_io.read_capped(small, 3)
        self.assertIsNone(raw)
        self.assertEqual(omission, {"path": str(small), "reason": "READ_LIMIT_EXCEEDED", "bytes": 4})

    def test_document_unit_over_cap_omitted(self):
        self.over("big.md", "a")
        sources = {"big": {"root": str(self.root), "path": "big.md"}}
        with self.assertRaises(WorkflowError) as caught:
            select_document_units(sources, [{"source_id": "big", "selector": {"kind": "whole"}}], {})
        self.assertEqual(caught.exception.code, "CONTEXT_SOURCE_OVER_LIMIT")
        self.assertEqual(caught.exception.details["omission"]["reason"], "READ_LIMIT_EXCEEDED")
        self.assertEqual(caught.exception.details["omission"]["bytes"], CAP + 1)

    def test_governing_doc_over_cap_omitted(self):
        from workflow_lib import governing_docs as gd
        project, org = (git_repo(self.root / n) for n in ("project", "org"))
        (org / "rules.md").write_text("## A: First\n" + "x" * (CAP + 1))
        (org / "docs").mkdir()
        (org / "docs/devflow-org.json").write_text(json.dumps({"schema_version": 1, "id": "o", "documents": [
            {"category": "coding-standards", "path": "rules.md", "rule_ids": ["A"]}]}))
        (project / "docs").mkdir()
        (project / "docs/devflow-context.json").write_text(json.dumps({
            "schema_version": 1, "org": {"id": "o", "url": str(org)}, "documents": [], "overrides": {}}))
        with self.assertRaises(WorkflowError) as caught:
            gd.resolve_governing_docs(project, org)
        self.assertEqual(caught.exception.code, "INVALID_GOVERNING_DOCS")
        self.assertEqual(caught.exception.details["omission"]["reason"], "READ_LIMIT_EXCEEDED")

    def test_repo_spec_over_cap_omitted(self):
        repo = git_repo(self.root / "specrepo")
        (repo / "docs/specs").mkdir(parents=True)
        (repo / "docs/specs/0001-x.json").write_text("{" + " " * (CAP + 1) + "}")
        (repo / "docs/specs/0001-x.md").write_text("# x\n")
        with self.assertRaises(WorkflowError) as caught:
            read_spec_pair(repo, "docs/specs/0001-x.json")
        self.assertEqual(caught.exception.code, "SPEC_PAIR_OVER_LIMIT")
        self.assertEqual(caught.exception.details["omission"]["reason"], "READ_LIMIT_EXCEEDED")


if __name__ == "__main__":
    unittest.main()
