"""Task 27j item 4: the commit requirement of protect-inventory is surfaced before it can refuse.

codex5: `enforcement protect-inventory` refused PROTECTED_PATHS_UNCOMMITTED because the approved spec pair was not
committed, and nothing earlier said it had to be. Now the run start / preflight pending entry that proposes the inventory
says every protected path (the approved spec pair included) is committed before protect-inventory, and
`enforcement inventory-hash`, the read-only step that proposes the exact inventory, names the paths still uncommitted with
"commit before protect-inventory"."""
import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/workflow/scripts'))
sys.path.insert(1, str(ROOT / 'tests'))  # the scripts directory stays at sys.path[0]


def cli(*argv):
    import run as devflow_run
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = devflow_run.main([str(a) for a in argv])
    return code, json.loads(out.getvalue())


class CommitFirst(unittest.TestCase):
    def test_the_pending_inventory_entry_says_commit_before_protect_inventory(self):
        from workflow_lib.run_preflight import protection_inventory_pending
        run = {'id': 'run-1', 'enforcement': {'protocol': 'devflow.python-enforcement/v1', 'policy_version': 1},
               'repositories': {'repo-1': {'location': '/repo'}}, 'plan': {'work_items': []}}
        pending = protection_inventory_pending(Path('/control'), {}, run)
        self.assertIn('commit before protect-inventory', pending[0]['commit_requirement'])
        self.assertIn('spec', pending[0]['commit_requirement'])

    def test_inventory_hash_names_uncommitted_paths_before_protect_inventory_refuses(self):
        import test_reviewer_requested_lineage as lineage
        h = lineage.RequestedLineage('test_the_t1_shape_end_to_end')
        h.setUp()
        self.addCleanup(h.doCleanups)
        (h.repo / 'docs-spec.md').write_text('approved spec, not committed\n')
        (h.repo / 'test_target.py').write_text((h.repo / 'test_target.py').read_text() + '\n# edited\n')
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'inventory.json'
            path.write_text(json.dumps({'run_id': 'run-1', 'repo_id': 'repo-1',
                                        'paths': ['test_target.py', 'run_tests.py', 'docs-spec.md']}))
            code, result = cli('enforcement', 'inventory-hash', '--root', h.root, '--input', path)
        self.assertEqual(code, 0, result)
        self.assertEqual(result['uncommitted_paths'], ['docs-spec.md', 'test_target.py'])
        self.assertIn('commit before protect-inventory', result['advisory'])
        self.assertIn('docs-spec.md', result['advisory'])

    def test_a_committed_inventory_has_no_advisory(self):
        import test_reviewer_requested_lineage as lineage
        h = lineage.RequestedLineage('test_the_t1_shape_end_to_end')
        h.setUp()
        self.addCleanup(h.doCleanups)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'inventory.json'
            path.write_text(json.dumps({'run_id': 'run-1', 'repo_id': 'repo-1', 'paths': ['test_target.py']}))
            code, result = cli('enforcement', 'inventory-hash', '--root', h.root, '--input', path)
        self.assertEqual(code, 0, result)
        self.assertEqual(result['uncommitted_paths'], [])
        self.assertNotIn('advisory', result)


if __name__ == '__main__':
    unittest.main()
