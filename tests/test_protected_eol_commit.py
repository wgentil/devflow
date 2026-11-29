"""AUT-6/AUT-12: a protected file committed through git's own end-of-line conversion counts as committed; nothing else does.

Every repository is configured explicitly (core.autocrlf, core.safecrlf, .gitattributes) and every file is written as
bytes with explicit line endings, so these tests prove the same thing on every OS whatever the machine's git defaults.
"""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'skills/workflow/scripts'))

from workflow_lib.protected_changes import (committed_equals_worktree, observe_protected_changes, protected_content_hash,
                                            snapshot_protected, validate_protected_changes)
from workflow_lib.run_preflight import uncommitted_paths
from workflow_lib.store import WorkflowError

INVENTORY = {'paths': ['p.txt'], 'governing_digest': 'g'}


def git(repo, *args, input=None):
    return subprocess.run(['git', *args], cwd=repo, check=True, capture_output=True, input=input).stdout


class EolCommittedTests(unittest.TestCase):
    def setUp(self):
        self.repo = Path(self.enterContext(tempfile.TemporaryDirectory())) / 'repo'
        self.repo.mkdir()
        git(self.repo, 'init', '-q')
        for key, value in (('user.email', 'fixture@example.invalid'), ('user.name', 'Fixture'),
                           ('core.autocrlf', 'true'), ('core.safecrlf', 'false'), ('core.eol', 'native')):
            git(self.repo, 'config', key, value)
        self.write(b'one\n')
        git(self.repo, 'add', 'p.txt')
        git(self.repo, 'commit', '-qm', 'baseline')
        self.baseline = snapshot_protected(self.repo, INVENTORY)

    def write(self, data):
        (self.repo / 'p.txt').write_bytes(data)

    def observe(self):
        return observe_protected_changes(self.repo, INVENTORY, self.baseline)

    def approve(self, content):
        """Propose and approve `content` (uncommitted) by protected content; returns validate's keyword arguments."""
        self.write(content)
        proposal = self.observe()
        stamp = protected_content_hash(proposal)
        approval = {'approved': True, 'observation_hash': proposal['observation_hash'], 'protected_content_hash': stamp,
                    'actor_id': 'owner', 'reason': 'intended'}
        review = {'observation_hash': proposal['observation_hash'], 'protected_content_hash': stamp, 'verdict': 'pass',
                  'actor_id': 'reviewer', 'implementer_actor': 'implementer', 'invocation_ref': 'independent://1'}
        return {'authorizations': [approval], 'reviews': [review],
                'proposals': {proposal['observation_hash']: {'repo_id': 'app', 'observation': proposal}}}

    def validate(self, observation, approved, repo=True):
        return validate_protected_changes(observation, approved['authorizations'], approved['reviews'],
                                          proposals=approved['proposals'], repo_id='app',
                                          repo=self.repo if repo else None)

    def commit(self):
        git(self.repo, 'add', 'p.txt')
        git(self.repo, 'commit', '-qm', 'approved change')

    def blob(self):
        return git(self.repo, 'cat-file', 'blob', 'HEAD:p.txt')

    def test_crlf_file_committed_under_autocrlf_is_admitted(self):
        approved = self.approve(b'two\r\n')
        self.commit()
        self.assertEqual(self.blob(), b'two\n')                       # git converted it on the way in
        self.assertEqual(uncommitted_paths(self.repo, ['p.txt']), [])  # and git reports it unmodified
        observation = self.observe()
        self.assertTrue(committed_equals_worktree(observation, repo=self.repo))
        self.assertTrue(self.validate(observation, approved)['passed'])
        # Without the repository (replay, no live read) only identical bytes count.
        self.assertFalse(committed_equals_worktree(observation))
        with self.assertRaises(WorkflowError):
            self.validate(observation, approved, repo=False)

    def test_identical_bytes_still_count_without_any_conversion(self):
        git(self.repo, 'config', 'core.autocrlf', 'false')
        approved = self.approve(b'two\r\n')
        self.commit()
        self.assertEqual(self.blob(), b'two\r\n')
        observation = self.observe()
        self.assertTrue(committed_equals_worktree(observation))
        self.assertTrue(self.validate(observation, approved)['passed'])

    def test_no_conversion_configured_is_blocked(self):
        for name in ('autocrlf-false', '-text'):
            with self.subTest(name):
                self.setUp()
                approved = self.approve(b'two\r\n')
                # An old mtime makes the index entry non-racy, so after only a configuration change git status may
                # trust its stat cache and still call the file clean: the check must bind the observed bytes itself.
                os.utime(self.repo / 'p.txt', (1_000_000_000, 1_000_000_000))
                self.commit()                                   # an LF blob, committed while autocrlf was true
                self.assertEqual(self.blob(), b'two\n')
                if name == 'autocrlf-false':
                    git(self.repo, 'config', 'core.autocrlf', 'false')
                else:
                    (self.repo / '.gitattributes').write_bytes(b'p.txt -text\n')
                observation = self.observe()
                self.assertFalse(committed_equals_worktree(observation, repo=self.repo))
                with self.assertRaises(WorkflowError) as caught:
                    self.validate(observation, approved)
                self.assertEqual(caught.exception.code, 'PROTECTED_CHANGE_BLOCKED')

    def test_content_change_hidden_behind_an_eol_change_is_blocked(self):
        approved = self.approve(b'TWO\r\n')
        self.write(b'two\n')                       # commit other content, then restore the approved worktree bytes
        self.commit()
        self.write(b'TWO\r\n')
        observation = self.observe()
        self.assertEqual(uncommitted_paths(self.repo, ['p.txt']), ['p.txt'])
        self.assertFalse(committed_equals_worktree(observation, repo=self.repo))
        with self.assertRaises(WorkflowError) as caught:
            self.validate(observation, approved)
        self.assertEqual(caught.exception.code, 'PROTECTED_CHANGE_BLOCKED')

    def test_eol_difference_with_a_staged_entry_unlike_head_is_blocked(self):
        approved = self.approve(b'two\r\n')
        self.commit()
        staged = git(self.repo, 'hash-object', '-w', '--stdin', input=b'three\n').decode().strip()
        git(self.repo, 'update-index', '--cacheinfo', f'100644,{staged},p.txt')
        observation = self.observe()
        self.assertEqual(uncommitted_paths(self.repo, ['p.txt']), ['p.txt'])
        self.assertFalse(committed_equals_worktree(observation, repo=self.repo))
        with self.assertRaises(WorkflowError) as caught:
            self.validate(observation, approved)
        self.assertEqual(caught.exception.code, 'PROTECTED_CHANGE_BLOCKED')

    def test_other_conversion_attributes_are_never_accepted(self):
        # git itself reports these unmodified (the attributes change nothing here), but only end-of-line conversion counts.
        for attribute in (b'ident', b'filter=devflow-undefined', b'working-tree-encoding=UTF-8'):
            with self.subTest(attribute.decode()):
                self.setUp()
                (self.repo / '.gitattributes').write_bytes(b'p.txt ' + attribute + b'\n')
                approved = self.approve(b'two\r\n')
                self.commit()
                observation = self.observe()
                self.assertFalse(committed_equals_worktree(observation, repo=self.repo))
                with self.assertRaises(WorkflowError):
                    self.validate(observation, approved)


if __name__ == '__main__':
    unittest.main()
