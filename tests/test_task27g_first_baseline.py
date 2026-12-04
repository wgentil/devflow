"""Task 27g W6-F1 (ruling BX5): committing new governing files before their first approval does not remove them from
approval.

Until a governing receipt exists, the governing baseline was `HEAD`. In walkthrough6 the setup proposal recorded that the
manifest did not exist (before_exists False); after the host committed docs/, a new proposal showed no change, and the
next spec approve or plan validate would have accepted files no person had seen. The baseline is now the before image of
the earliest DevFlow-journaled proposal for that path, when it differs from HEAD's, until an approval matches. Repositories
whose documents predate DevFlow keep HEAD."""
import json
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/workflow/scripts'))
sys.path.insert(0, str(ROOT / 'tests'))
import test_project_setup as setup_fixtures  # noqa: E402
from workflow_lib.document_approvals import (approve_document_change, propose_document_change,  # noqa: E402
                                             require_current_governing_inputs)
from workflow_lib.project_setup import initialize_project_documents  # noqa: E402
from workflow_lib.store import WorkflowError, read_state, transact  # noqa: E402

MANIFEST = 'docs/devflow-context.json'


class FirstBaseline(unittest.TestCase):
    def setUp(self):
        self.f = setup_fixtures.ProjectSetupTests()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.repo = self.f.repo
        self.git('commit', '--allow-empty', '-qm', 'base')
        self.root = self.repo / '.devflow/control'

    def git(self, *args):
        subprocess.run(['git', '-c', 'user.name=Test', '-c', 'user.email=test@example.test', *args], cwd=self.repo, check=True,
                       capture_output=True)

    def pair(self, repo_id):
        state = read_state(self.root)
        state['data']['spec_pair'] = {'repo_id': repo_id}
        transact(self.root, state['version'], 'spec-pair-fixture', {'kind': 'fixture', 'payload': state['data']})

    def gate(self):
        return require_current_governing_inputs(self.root, read_state(self.root), 'plan-validation')

    def test_committing_the_setup_documents_before_approval_still_needs_the_approval(self):
        result = initialize_project_documents(self.repo, {'mode': 'project-only'}, 'setup')
        first = result['approval_proposal']
        self.assertFalse(first['files'][MANIFEST]['before_exists'])
        self.git('add', 'docs')
        self.git('commit', '-qm', 'governing documents, committed before approval')
        again = propose_document_change(self.root, result['repo_id'], list(first['files']))
        self.assertFalse(again['files'][MANIFEST]['before_exists'], 'the journaled baseline, not HEAD')
        self.assertEqual(again['files'], first['files'])
        self.pair(result['repo_id'])
        with self.assertRaises(WorkflowError) as caught:
            self.gate()
        self.assertEqual(caught.exception.code, 'DOCUMENT_APPROVAL_REQUIRED')
        approve_document_change(self.root, first['proposal_hash'], 'human')
        self.gate()

    def test_documents_committed_before_devflow_need_no_approval(self):
        (self.repo / 'docs').mkdir()
        (self.repo / 'rules.md').write_text('## A: Rule\nkept\n')
        (self.repo / MANIFEST).write_text(json.dumps({'schema_version': 1, 'documents': [
            {'category': 'coding-standards', 'path': 'rules.md', 'rule_ids': ['A']}]}))
        self.git('add', '.')
        self.git('commit', '-qm', 'documents that predate DevFlow')
        transact(self.root, 0, 'register', {'kind': 'test.setup', 'payload': {'repositories': {'p': {'location': str(self.repo)}}}})
        proposal = propose_document_change(self.root, 'p', [MANIFEST, 'rules.md'])
        self.assertTrue(proposal['files'][MANIFEST]['before_exists'])
        self.pair('p')
        self.gate()

    def test_a_legacy_control_root_uses_the_journaled_baseline_too(self):
        import tempfile
        from control_store_fixtures import legacy_root
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = legacy_root(Path(folder.name) / 'control')
        transact(root, 0, 'register', {'kind': 'test.setup', 'payload': {'repositories': {'p': {'location': str(self.repo)}}}})
        (self.repo / 'docs').mkdir()
        (self.repo / MANIFEST).write_text(json.dumps({'schema_version': 1, 'documents': []}))
        first = propose_document_change(root, 'p', [MANIFEST])
        self.assertFalse(first['files'][MANIFEST]['before_exists'])
        self.git('add', 'docs')
        self.git('commit', '-qm', 'committed before approval')
        again = propose_document_change(root, 'p', [MANIFEST])
        self.assertEqual(again['files'], first['files'])


if __name__ == '__main__':
    unittest.main()
