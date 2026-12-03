"""Task 27f G1-b (ruling AX2). The live bare-ValueError sites get named codes and recoveries, and an inventory pins the
remaining bare `raise ValueError`/`raise OSError` sites in workflow_lib and commands per file, so their number cannot
grow. A bare one reaches run.py's catch-all as REQUEST_REJECTED with no recovery. No generic fallback recovery is
added: it would make an opaque refusal look recoverable.

codex1 package-W*-final passed `--input-paths-json` as a JSON array; the shape is `{repo_id: [paths]}`."""
import ast
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / 'skills/workflow/scripts'
sys.path.insert(0, str(SCRIPTS))
sys.path.insert(0, str(ROOT / 'tests'))
from test_hosts import host_state  # noqa: E402
from test_refusal_recovery import assert_entry_parses  # noqa: E402
from workflow_lib.recovery import attach  # noqa: E402
from workflow_lib.reviews import prepare_review  # noqa: E402
from workflow_lib.store import WorkflowError  # noqa: E402

# The bare raise sites at 27f, per file. A file may only go down: convert a site to a named WorkflowError with a
# recovery, then lower its number here.
BARE_RAISES = {
    'commands/__init__.py': 1, 'commands/build.py': 1, 'commands/host.py': 1, 'workflow_lib/clarifications.py': 3,
    'workflow_lib/context_artifacts.py': 9, 'workflow_lib/context_checkpoints.py': 5,
    'workflow_lib/context_metrics.py': 6, 'workflow_lib/context_transport.py': 3, 'workflow_lib/delivery.py': 30,
    'workflow_lib/document_units.py': 6, 'workflow_lib/documentation.py': 9, 'workflow_lib/evidence.py': 3,
    'workflow_lib/failure_digests.py': 2, 'workflow_lib/gate_reports.py': 3, 'workflow_lib/gates.py': 25,
    'workflow_lib/git_paths.py': 5, 'workflow_lib/hardening.py': 2, 'workflow_lib/host_hook.py': 1,
    'workflow_lib/host_locators.py': 4, 'workflow_lib/host_models.py': 3, 'workflow_lib/improvement_eval.py': 1,
    'workflow_lib/ingestion.py': 4, 'workflow_lib/interactive_routing.py': 1, 'workflow_lib/issues.py': 6,
    'workflow_lib/legacy.py': 2, 'workflow_lib/lifecycle_hooks.py': 1, 'workflow_lib/migrations.py': 3,
    'workflow_lib/model_discovery.py': 1, 'workflow_lib/model_policy.py': 2, 'workflow_lib/native_executables.py': 11,
    'workflow_lib/native_models.py': 2, 'workflow_lib/outbox.py': 2, 'workflow_lib/platform_lock.py': 1,
    'workflow_lib/pr_delivery.py': 16, 'workflow_lib/pr_reporting.py': 14, 'workflow_lib/pr_reviews.py': 36,
    'workflow_lib/pricing.py': 2, 'workflow_lib/process_transport.py': 16, 'workflow_lib/reporting.py': 1,
    'workflow_lib/review_inputs.py': 6, 'workflow_lib/review_sessions.py': 2, 'workflow_lib/reviews.py': 27,
    'workflow_lib/routing_receipts.py': 1, 'workflow_lib/run_archives.py': 3, 'workflow_lib/sqlite_store.py': 6,
    'workflow_lib/storage_audit.py': 2, 'workflow_lib/storage_backups.py': 2, 'workflow_lib/storage_format.py': 6,
    'workflow_lib/storage_pins.py': 1, 'workflow_lib/test_changes.py': 19, 'workflow_lib/usage.py': 3,
    'workflow_lib/utf8_io.py': 2, 'workflow_lib/verifiers.py': 3,
}


def bare_raises():
    counts = {}
    for base in ('workflow_lib', 'commands'):
        for path in sorted((SCRIPTS / base).glob('*.py')):
            count = 0
            for node in ast.walk(ast.parse(path.read_text(encoding='utf-8'))):
                if isinstance(node, ast.Raise) and node.exc is not None:
                    called = node.exc.func if isinstance(node.exc, ast.Call) else node.exc
                    if isinstance(called, ast.Name) and called.id in ('ValueError', 'OSError'):
                        count += 1
            if count:
                counts[base + '/' + path.name] = count
    return counts


def complete_run(project):
    run = host_state(str(project))['runs']['run']
    run.update(items={'W1': {'status': 'complete', 'attempts': [{'token': 't'}]}}, active_attempt=None)
    return run


CTX = {'root': '/control', 'run_id': 'run', 'item_id': 'W1', 'state_version': 4,
       'argv': ['review', 'package', '--root', '/control', '--run-id', 'run', '--role', 'item', '--item', 'W1',
                '--repositories-json', 'repos.json', '--input-paths-json', '["src/a.py"]', '--operation-id', 'package-W1']}


class ScopedInputPaths(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.project = Path(temporary.name) / 'project'
        self.project.mkdir()
        subprocess.run(['git', 'init', '-q', str(self.project)], check=True)
        self.heads = {'repo-6b5f': {'location': str(self.project), 'base': 'a', 'head': 'b'}}

    def refused(self, input_paths, item_id='W1', role='item'):
        with self.assertRaises(WorkflowError) as caught:
            prepare_review(complete_run(self.project), role, self.heads, item_id=item_id, input_paths=input_paths)
        self.assertEqual(caught.exception.code, 'REVIEW_INPUT_PATHS_INVALID')
        return caught.exception

    def test_a_json_array_names_the_expected_shape_and_known_repositories(self):
        error = self.refused(['src/a.py'])
        self.assertEqual(error.details['reason'], 'not-an-object')
        self.assertEqual(error.details['received_type'], 'array')
        self.assertEqual(error.details['known_repository_ids'], ['repo-6b5f'])
        self.assertEqual(error.details['expected'], {'<repo_id>': ['<path>', '...']})
        recovery = attach(error.code, error.details, CTX)['recovery']
        self.assertEqual(len(recovery), 1)
        entry = recovery[0]
        assert_entry_parses(self, entry)
        argv = entry['argv']
        self.assertEqual(argv[:2], ['review', 'package'])
        self.assertEqual(argv[argv.index('--input-paths-json') + 1], '<input-paths.json>')
        self.assertEqual(entry['inputs']['--input-paths-json']['known_repository_ids'], ['repo-6b5f'])

    def test_unknown_repository_and_missing_item_are_named(self):
        self.assertEqual(self.refused({'repo-other': ['a.py']}).details['reason'], 'unknown-repository')
        self.assertEqual(self.refused({'repo-other': ['a.py']}).details['unknown_repository_ids'], ['repo-other'])
        self.assertEqual(self.refused({'repo-6b5f': ['a.py']}, item_id=None, role='item').details['reason'], 'item-required')


class Inventory(unittest.TestCase):
    def test_bare_value_and_os_error_sites_cannot_grow(self):
        found = bare_raises()
        grown = {name: (count, BARE_RAISES.get(name, 0)) for name, count in found.items() if count > BARE_RAISES.get(name, 0)}
        self.assertEqual(grown, {}, 'new bare raise sites (found, allowed): raise a named WorkflowError with a recovery')
        # Review F6 (27f round 1): a ratchet. A converted site must lower its pin, so the count can never regrow.
        self.assertEqual(found, BARE_RAISES, 'bare raise sites changed: lower BARE_RAISES to the new counts')


class ExcludeWrite(unittest.TestCase):
    """Task 27f G1-c (ruling AX3): codex1's init hit a read-only .git, so appending to .git/info/exclude raised EPERM and
    the CLI said INVALID_INPUT with no recovery. Exclude is hygiene: with an external control root it is a warning; with a
    project-local root (whose state it keeps out of `git status`) the refusal names the path and the cause."""
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.temp = Path(temporary.name)
        self.project = self.temp / 'project'
        self.project.mkdir()
        subprocess.run(['git', 'init', '-q', str(self.project)], check=True)

    def read_only_exclude(self):
        """A real write failure: the exclude file exists and is read-only (as under codex1's read-only .git)."""
        import os
        import stat
        exclude = (self.project / '.git/info/exclude').resolve()
        exclude.parent.mkdir(parents=True, exist_ok=True)
        exclude.touch()
        exclude.chmod(stat.S_IRUSR)
        self.addCleanup(exclude.chmod, stat.S_IRUSR | stat.S_IWUSR)
        if os.access(exclude, os.W_OK):
            self.skipTest('this user can write a read-only file (root)')
        return str(exclude)

    def test_external_control_root_warns_and_initializes(self):
        import errno
        from workflow_lib.bootstrap import initialize_project
        path = self.read_only_exclude()
        result = initialize_project(self.project, self.temp / 'control', 'init-ext', None)
        self.assertEqual(result['control_root'], str((self.temp / 'control').resolve()))
        warning = result['warnings'][0]
        self.assertEqual((warning['code'], warning['path'], warning['errno']), ('EXCLUDE_NOT_WRITTEN', path, errno.EACCES))

    def test_project_local_root_refuses_naming_path_and_cause(self):
        import errno
        from workflow_lib.bootstrap import initialize_project
        path = self.read_only_exclude()
        with self.assertRaises(WorkflowError) as caught:
            initialize_project(self.project, None, 'init-local', None)
        error = caught.exception
        self.assertEqual(error.code, 'PATH_ACCESS_DENIED')
        self.assertEqual(error.details['path'], path)
        self.assertEqual(error.details['errno'], errno.EACCES)
        self.assertIn('Permission denied', error.message)
        context = {'root': str(self.project / '.devflow/control'), 'state_version': 0,
                   'argv': ['host', 'init', '--project-dir', str(self.project), '--operation-id', 'init-local']}
        recovery = attach(error.code, error.details, context)['recovery']
        self.assertEqual(recovery[0]['argv'], context['argv'])
        self.assertIn('environment', recovery[0]['inputs'])
        self.assertIn(path, recovery[0]['inputs']['environment']['do'])
        for entry in recovery:
            assert_entry_parses(self, entry)


if __name__ == '__main__':
    unittest.main()
