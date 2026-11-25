"""CODE-3: diagnostics instead of swallowed exceptions.

Gate validators catch named exception types only and emit the exception class and message
through `warn_utf8`; any other exception propagates instead of silently failing the gate.
`run.py main()` maps `ValueError` to `INVALID_INPUT` only for failures parsing CLI JSON
input; a `ValueError` raised by runtime work is reported with a distinguishable code.
Every CLI JSON parse site in run.py and commands/*.py goes through one explicit boundary
helper, so even a parser failure that is a plain `ValueError` (a long integer) is input.
"""
import ast
import contextlib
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
from workflow_lib import gates, sqlite_store, store  # noqa: E402
from workflow_lib.store import WorkflowError  # noqa: E402


class HardeningTests(unittest.TestCase):
    def stderr_of(self, call):
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            value = call()
        return value, err.getvalue()

    def main(self, argv):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            code = entry.main([str(value) for value in argv])
        return code, json.loads(out.getvalue().strip().splitlines()[-1])

    def control_root(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name) / 'control'
        sqlite_store.initialize_store(root)
        run = {'id': 'run', 'status': 'active', 'state_version': 0, 'active_attempt': None, 'items': {},
               'plan': {'spec_hash': 'fixture', 'work_items': []}, 'unresolved_findings': [{'id': 'F-1'}],
               'reviews': {}, 'unavailable_gates': []}
        store.transact(root, 0, 'fixture-seed', {'kind': 'fixture', 'payload': {'runs': {'run': run}}})
        return root

    def validator_cases(self):
        """Each case: (name, call, patch target for the failing dependency)."""
        hardening = {'required_hardening_gates': ['g'], 'hardening_config_hash': 'h', 'repositories': {'app': {'location': '/owned/app'}},
                     'hardening_proofs': {'g': {'passed': True, 'config_hash': 'h', 'repo_id': 'app'}}}
        proof_run = {'items': {'W1': {'attempts': [{'token': 't'}]}}, 'repositories': {'app': {'location': '/owned/app'}},
                     'verifier_proofs': {'p': {'passed': True, 'item_id': 'W1', 'token': 't', 'evidence_id': 'p'}},
                     'verification_proofs': {'p': {'kind': 'code', 'phase': 'GREEN', 'repo_id': 'app'}}}
        review = {'review_id': 'r', 'verdict': 'pass', 'role': 'item', 'item_id': 'W1', 'perspective': 'code', 'package_hash': 'pkg'}
        acceptance = {'review_id': 'a', 'verdict': 'pass', 'role': 'acceptance', 'perspective': 'acceptance', 'package_hash': 'pkg'}
        enforced = {'reviews': {'item': [review], 'acceptance': [acceptance]}, 'review_packages': {'pkg': {'package_hash': 'pkg'}}}
        snapshot = mock.patch.object(gates, '_review_snapshot_current', return_value=True)
        enforce = mock.patch.object(gates, 'enforcement_version', return_value=1)
        return [
            ('hardening_ready', lambda: gates.hardening_ready(hardening), 'workflow_lib.evidence.repository_fingerprint', []),
            ('_required_proof', lambda: gates._required_proof(proof_run, {'id': 'W1', 'kind': 'code'}), 'workflow_lib.evidence.repository_fingerprint', []),
            ('_review_snapshot_current', lambda: gates._review_snapshot_current(enforced, review, False), 'workflow_lib.stored_records.require_package', [enforce]),
            ('_review_current acceptance', lambda: gates._review_current(enforced, acceptance, False), 'workflow_lib.adversarial_reviews.validate_acceptance_review',
             [snapshot, enforce, mock.patch('workflow_lib.review_policy.review_version', return_value=1)]),
            ('_review_current item', lambda: gates._review_current(enforced, review, False), 'workflow_lib.oracle_acceptance.validate_oracle_acceptance',
             [snapshot, enforce, mock.patch('workflow_lib.review_policy.review_version', return_value=None)]),
        ]

    def test_runtime_value_error_not_invalid_json(self):
        # Gate validators: a named failure is reported with class and message; anything else propagates.
        for name, call, target, extra in self.validator_cases():
            for raised in (OSError('fixture fingerprint unavailable'), ValueError('fixture value rejected'),
                           KeyError('fixture-key'), WorkflowError('FIXTURE_REFUSED', 'fixture refused')):
                with self.subTest(validator=name, raised=type(raised).__name__), contextlib.ExitStack() as stack:
                    for patcher in extra:
                        stack.enter_context(patcher)
                    stack.enter_context(mock.patch(target, side_effect=raised))
                    value, err = self.stderr_of(call)
                    self.assertFalse(value)
                    self.assertIn(type(raised).__name__, err)
                    self.assertIn(str(raised.message if isinstance(raised, WorkflowError) else raised.args[0]), err)
            with self.subTest(validator=name, raised='RuntimeError'), contextlib.ExitStack() as stack:
                for patcher in extra:
                    stack.enter_context(patcher)
                stack.enter_context(mock.patch(target, side_effect=RuntimeError('fixture defect')))
                with self.assertRaises(RuntimeError):
                    self.stderr_of(call)

        # main(): malformed CLI JSON input is INVALID_INPUT; a runtime ValueError is not.
        root = self.control_root()
        common = ['run', 'park-finding', '--root', root, '--run-id', 'run', '--finding-id', 'F-1']
        code, value = self.main([*common, '--ruling-json', '{not json', '--operation-id', 'code3-malformed'])
        self.assertEqual((code, value['error']), (2, 'INVALID_INPUT'), value)
        code, value = self.main([*common, '--ruling-json', json.dumps({'actor_id': 'owner'}), '--operation-id', 'code3-runtime'])
        self.assertEqual(code, 2, value)
        self.assertNotEqual(value['error'], 'INVALID_INPUT', value)
        self.assertEqual(value['error'], 'REQUEST_REJECTED', value)
        self.assertEqual(value.get('exception'), 'ValueError', value)
        self.assertIn('parking requires', value['message'])
        self.assertEqual(store.read_state(root)['version'], 1)

        # Explicit CLI parse boundary: a 4,301-digit integer in otherwise valid CLI JSON makes the json
        # parser raise a plain ValueError (not JSONDecodeError); it is still a CLI input failure.
        big = '{"n": ' + '1' * 4301 + '}'
        with self.assertRaises(ValueError):
            json.loads(big)  # fixture precondition: Python's integer-string conversion limit applies
        code, value = self.main([*common, '--ruling-json', big, '--operation-id', 'code3-long-integer'])
        self.assertEqual((code, value['error']), (2, 'INVALID_INPUT'), value)
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        bad = Path(directory.name) / 'long-integer.json'
        bad.write_text(big, encoding='utf-8')
        undecodable = Path(directory.name) / 'undecodable.json'
        undecodable.write_bytes(b'{"n": "\xff"}')
        missing = Path(directory.name) / 'missing.json'
        families = [
            ('run.py input file', ['context', 'resolve', '--org', bad]),
            ('command input file', ['review', 'coverage', '--root', root, '--run-id', 'run', '--input', bad]),
            ('command inline argument', ['stats', 'inspect', '--options', big]),
            ('run.py input file, undecodable', ['context', 'resolve', '--org', undecodable]),
            ('command input file, missing', ['review', 'coverage', '--root', root, '--run-id', 'run', '--input', missing]),
        ]
        for family, argv in families:
            code, value = self.main(argv)
            self.assertEqual((code, value['error']), (2, 'INVALID_INPUT'), (family, value))
        self.assertEqual(store.read_state(root)['version'], 1)

        # A JSONDecodeError raised by runtime work, not by CLI input parsing, is not INVALID_INPUT.
        with mock.patch.object(entry, 'park_finding', side_effect=json.JSONDecodeError('stored record unreadable', 'x', 0)):
            code, value = self.main([*common, '--ruling-json', '{}', '--operation-id', 'code3-runtime-json'])
        self.assertEqual((code, value['error'], value.get('exception')), (2, 'REQUEST_REJECTED', 'JSONDecodeError'), value)

        # The boundary helper: every read or parse failure becomes CliInputError (a ValueError) with its cause.
        from workflow_lib.cli_input import CliInputError, cli_json, cli_json_file
        self.assertTrue(issubclass(CliInputError, ValueError))
        good = Path(directory.name) / 'good.json'
        good.write_text('[1]', encoding='utf-8')
        self.assertEqual((cli_json('{"a": 1}'), cli_json_file(good)), ({'a': 1}, [1]))
        for label, call in [('argument, long integer', lambda: cli_json(big)), ('argument, malformed', lambda: cli_json('{not json')),
                            ('file, long integer', lambda: cli_json_file(bad)), ('file, undecodable', lambda: cli_json_file(undecodable)),
                            ('file, missing', lambda: cli_json_file(missing))]:
            with self.assertRaises(CliInputError, msg=label) as caught:
                call()
            self.assertIsInstance(caught.exception.__cause__, (OSError, ValueError), label)
            self.assertEqual(str(caught.exception), str(caught.exception.__cause__), label)

        # Every CLI JSON parse site in run.py and commands/*.py goes through the boundary helper.
        scripts = ROOT / 'skills/workflow/scripts'
        raw = []
        for path in [scripts / 'run.py', *sorted((scripts / 'commands').glob('*.py'))]:
            for node in ast.walk(ast.parse(path.read_text(encoding='utf-8'))):
                if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in {'load', 'loads'}
                        and isinstance(node.func.value, ast.Name) and node.func.value.id == 'json'):
                    raw.append(f'{path.relative_to(scripts)}:{node.lineno}')
        self.assertEqual(raw, [], 'CLI JSON parsed outside workflow_lib.cli_input')


if __name__ == '__main__':
    unittest.main()
