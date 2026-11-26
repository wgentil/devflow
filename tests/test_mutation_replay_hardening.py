"""CODE-2: the seven direct run mutations honour operation replay.

`run amend-item`, `discard`, `accept`, `park-finding`, `waive-finding`, `adjudicate` and
`resolve-finding` must route their append through `_commit`. The entry point already
replays an operation found by its early lookup; this covers the retry that read state
before the original append committed (two submissions of one operation racing). Its
lookup misses, the domain check passes on the old state, and the store replays the
committed event. The retry must then return the historical receipt and append nothing,
exactly like the other `_commit` mutations.
"""
import contextlib
import copy
import hashlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/workflow/scripts'))
import run as entry  # noqa: E402
from workflow_lib import sqlite_store, store  # noqa: E402
from workflow_lib.gates import _canonical, acceptance_identity  # noqa: E402


def _plan():
    def item(identifier, requirement):
        return {'id': identifier, 'kind': 'code', 'requirement_ids': [requirement], 'dependencies': [],
                'acceptance_criteria': [{'kind': 'code-test', 'text': 'Original criterion for ' + requirement + '.'}]}
    return {'spec_hash': 'fixture-spec-hash', 'stage': 'approved', 'work_items': [item('W1', 'R1'), item('W2', 'R2')]}


def _run():
    return {'id': 'run', 'status': 'active', 'state_version': 0, 'active_attempt': None,
            'items': {'W1': {'status': 'pending'}, 'W2': {'status': 'pending'}}, 'plan': _plan(),
            'unresolved_findings': [{'id': 'F-park'}, {'id': 'F-waive'}, {'id': 'F-resolve'}],
            'reviews': {'branch': [{'verdict': 'request-changes'}],
                        'acceptance': [{'role': 'acceptance', 'verdict': 'pass', 'package_hash': 'fixture-package'}]},
            'implementer_actors': ['implementer'], 'actors': {}, 'unavailable_gates': []}


class HardeningTests(unittest.TestCase):
    def root(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name) / 'control'
        sqlite_store.initialize_store(root)
        store.transact(root, 0, 'fixture-seed', {'kind': 'fixture', 'payload': {'runs': {'run': _run()}}})
        return root

    def main(self, argv):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = entry.main([str(value) for value in argv])
        lines = out.getvalue().strip().splitlines()
        return code, (json.loads(lines[-1]) if lines else None)

    def commands(self, root):
        plan = _plan()
        replacement = copy.deepcopy(plan['work_items'][0])
        replacement['acceptance_criteria'] = [{'kind': 'code-test', 'text': 'Amended criterion for R1.'}]
        ruling = {'decision': 'approve', 'actor_id': 'owner', 'why': 'clarified', 'cost_if_wrong': 'rework',
                  'plan_hash': hashlib.sha256(_canonical(plan).encode()).hexdigest(), 'spec_hash': plan['spec_hash']}
        common = ['--root', root, '--run-id', 'run']
        return [
            ('accept', ['run', 'accept', *common, '--report-json', '{}', '--repositories-json', '{}']),
            ('amend-item', ['run', 'amend-item', *common, '--item-id', 'W1', '--replacement-json', json.dumps(replacement),
                            '--ruling-json', json.dumps(ruling)]),
            ('park-finding', ['run', 'park-finding', *common, '--finding-id', 'F-park', '--ruling-json',
                              json.dumps({'actor_id': 'owner', 'why': 'later', 'cost_if_wrong': 'rework'})]),
            ('waive-finding', ['run', 'waive-finding', *common, '--finding-id', 'F-waive', '--authorization-json',
                               json.dumps({'approved': True, 'run_id': 'run', 'finding_id': 'F-waive', 'scope': 'explicit',
                                           'actor_id': 'owner', 'reason': 'accepted risk',
                                           'provenance': {'kind': 'user-message', 'ref': 'fixture:user-waiver'}})]),
            ('resolve-finding', ['run', 'resolve-finding', *common, '--finding-id', 'F-resolve', '--actor-id', 'owner',
                                 '--why', 'fixed', '--evidence-refs-json', json.dumps(['proof'])]),
            ('adjudicate', ['run', 'adjudicate', *common, '--role', 'branch', '--actor-id', 'adjudicator',
                            '--decision', 'return', '--rationale', 'correct the issue', '--cost-if-wrong', 'rework']),
            ('discard', ['run', 'discard', *common, '--reason', 'superseded', '--actor-id', 'owner']),
        ]

    def test_direct_mutation_retry_preserves_receipt(self):
        root = self.root()
        # Acceptance evidence needs a complete delivery; only that domain check is a fixture here.
        acceptance = {'id': 'acceptance-fixture', 'run_id': 'run', 'package_hash': 'fixture-package', 'complete': True,
                      'requirements': [{'id': 'R1', 'verdict': 'MET'}, {'id': 'R2', 'verdict': 'MET'}]}
        acceptance['acceptance_hash'] = acceptance_identity(acceptance)
        with mock.patch.object(entry, 'accept_requirements', return_value=acceptance):
            for name, argv in self.commands(root):
                with self.subTest(command=name):
                    operation = 'code2-' + name
                    argv = [*argv, '--operation-id', operation]
                    seen = {}
                    real_context, real_command = entry.read_operation_context, entry.read_command

                    def context_spy(*args, **kwargs):
                        seen.setdefault('context', copy.deepcopy(real_context(*args, **kwargs)))
                        return copy.deepcopy(seen['context'])

                    def command_spy(*args, **kwargs):
                        seen.setdefault('command', copy.deepcopy(real_command(*args, **kwargs)))
                        return copy.deepcopy(seen['command'])

                    with mock.patch.object(entry, 'read_operation_context', context_spy), \
                            mock.patch.object(entry, 'read_command', command_spy):
                        code, first = self.main(argv)
                    self.assertEqual(code, 0, first)
                    committed = store.read_state(root)
                    event = committed['operations'][operation]
                    head = committed['version']
                    self.assertEqual(event['sequence'], head)

                    # The racing retry read the same pre-commit state: its lookup misses and the store replays.
                    with mock.patch.object(entry, 'read_operation_context', lambda *a, **k: copy.deepcopy(seen['context'])), \
                            mock.patch.object(entry, 'read_command', lambda *a, **k: copy.deepcopy(seen['command'])):
                        code, retry = self.main(argv)
                    self.assertEqual(code, 0, retry)
                    self.assertEqual(store.read_state(root)['version'], head, 'a retry must append nothing')
                    self.assertIs((retry or {}).get('replayed'), True, retry)
                    self.assertEqual((retry or {}).get('operation_id'), operation, retry)
                    self.assertEqual((retry or {}).get('event_sequence'), event['sequence'], retry)
                    self.assertEqual((retry or {}).get('event_kind'), event['kind'], retry)

                    # An ordinary sequential retry is answered by the early lookup with the same receipt.
                    code, again = self.main(argv)
                    self.assertEqual(code, 0, again)
                    self.assertEqual(store.read_state(root)['version'], head)
                    self.assertEqual({k: (again or {}).get(k) for k in ('replayed', 'operation_id', 'event_sequence', 'event_kind')},
                                     {k: (retry or {}).get(k) for k in ('replayed', 'operation_id', 'event_sequence', 'event_kind')})


if __name__ == '__main__':
    unittest.main()
