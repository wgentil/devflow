"""Task 27i item 6 (P-F1, ruling IA5).

(a) DevFlow spawns of its own Python (`run.py`) pass -B, so no bytecode is written into the installed plugin whatever
the parent's environment (minimal_env drops PYTHONDONTWRITEBYTECODE).
(b) walkthrough8's host imported workflow_lib to compute the protect-inventory `inventory_hash`, which wrote bytecode into
the install. `enforcement inventory-hash` prints the canonical inventory, its hash and the run's governing digest, read
only, so a host never imports workflow_lib; the pending protected-inventory entry names it."""
import ast
import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/workflow/scripts'))
sys.path.insert(1, str(ROOT / 'tests'))  # M5: the scripts directory stays at sys.path[0]


class SpawnsPassB(unittest.TestCase):
    def test_every_sys_executable_spawn_of_plugin_python_passes_b(self):
        missing = []
        for base in (ROOT / 'skills', ROOT / 'adapters'):
            for path in sorted(base.rglob('*.py')):
                tree = ast.parse(path.read_text(encoding='utf-8'))
                for node in ast.walk(tree):
                    if not isinstance(node, ast.List) or not node.elts:
                        continue
                    first = ast.unparse(node.elts[0])
                    if first != 'sys.executable':
                        continue
                    rest = [ast.unparse(e) for e in node.elts[1:]]
                    if any('.py' in r or 'entry' in r for r in rest) and "'-B'" not in rest and '"-B"' not in rest:
                        missing.append('%s:%d' % (path.relative_to(ROOT), node.lineno))
        self.assertEqual(missing, [])


class InventoryHash(unittest.TestCase):
    def cli(self, *argv):
        import run as devflow_run
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = devflow_run.main([str(a) for a in argv])
        return code, json.loads(out.getvalue())

    def test_inventory_hash_prints_the_canonical_inventory_and_its_hash(self):
        import test_reviewer_requested_lineage as lineage
        h = lineage.RequestedLineage('test_the_t1_shape_end_to_end')
        h.setUp()
        self.addCleanup(h.doCleanups)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'inventory.json'
            path.write_text(json.dumps({'run_id': 'run-1', 'repo_id': 'repo-1', 'paths': ['test_target.py', 'run_tests.py']}))
            code, result = self.cli('enforcement', 'inventory-hash', '--root', h.root, '--input', path)
        self.assertEqual(code, 0, result)
        from workflow_lib.document_units import digest
        inventory = {'paths': ['test_target.py', 'run_tests.py'], 'governing_digest': 'fixture-governing'}
        self.assertEqual(result['inventory'], inventory)
        self.assertEqual(result['inventory_hash'], digest(inventory))
        self.assertEqual(result['governing_digest'], 'fixture-governing')
        self.assertEqual(result['repo_id'], 'repo-1')

    def test_the_pending_inventory_entry_names_the_command(self):
        import run as devflow_run
        from workflow_lib.run_preflight import protection_inventory_pending
        run = {'id': 'run-1', 'enforcement': {'protocol': 'devflow.python-enforcement/v1', 'policy_version': 1},
               'repositories': {'repo-1': {'location': '/repo'}}, 'plan': {'work_items': []}}
        pending = protection_inventory_pending(Path('/control'), {}, run)
        self.assertEqual(len(pending), 1)
        argv = pending[0].get('inventory_hash_argv')
        self.assertEqual(argv[:2], ['enforcement', 'inventory-hash'])
        devflow_run.build_parser().parse_args(argv)


if __name__ == '__main__':
    unittest.main()
