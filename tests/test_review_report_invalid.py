"""AUT-9 (D8): every validation failure of a submitted review report is a named refusal with the failing field, what
was expected, a blocker id and the `review record` rerun with the corrected report."""
import ast
import contextlib
import io
import json
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/workflow/scripts'))
sys.path.insert(0, str(ROOT / 'tests'))
import run as devflow_run
import test_review_report_fields as fields_fixture
from workflow_lib import store
from workflow_lib.recovery import RECOVERY

LIBRARY = ROOT / 'skills/workflow/scripts/workflow_lib'
# The report-validation path of `review record`: the functions that judge the submitted report.
REPORT_VALIDATORS = {'reviews.py': ('record_review', 'validate_item_review_scope', 'validate_review_contract'),
                     'pr_reviews.py': ('record_pr_review',)}
# Checks in those functions that judge the run, the package or the reviewer identity, not the report's content. A new
# `raise ValueError` there fails until it is named (REVIEW_REPORT_INVALID) or listed here as not about the report.
NOT_REPORT = {
    'reviewer role, distinct actor ID, and invocation reference are required', 'independent reviewer tooling is unavailable',
    'reviewer actor must be distinct from implementer and prior reviewer roles',
    'review package is missing, stale, or bound to a different role', 'review package is stale after a plan or specification amendment',
    'Review artifact inputs changed after package preparation.', 'Review inputs changed in ', 'Review inputs changed after package preparation: ',
    'Review untracked inputs changed after package preparation: ', 'reviewer actor IDs must be distinct across review roles',
    'Item review must match the completed item, current attempt and governing inputs.',
    'Actual reviewer actor and invocation required.', 'Each assessment requires a fresh actual invocation.',
    'Different perspectives require distinct actual actors.', 'current PR review package is required',
    'PR reviewer needs a distinct actor, real invocation, and available tooling', 'human rejected this PR delivery; start a fresh run',
    # Gates on the run's recorded human decisions and the PR's hosted state, which a corrected report cannot change.
    'human-required PR findings need accepting decisions before pass',
    'findings sourced from external hosted text need an accepting human decision ',
    'PR CI must be complete and successful before pass', 'PR mergeability is unknown or blocked',
}


def _message(node):
    """The constant text a raise starts with (a literal, an f-string's first part, or `x + ' ...'`)."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr) and node.values and isinstance(node.values[0], ast.Constant):
        return node.values[0].value
    if isinstance(node, ast.BinOp):
        left = _message(node.left)
        return left if left is not None else '<field> ' + (_message(node.right) or '').strip()
    return None


def report_sites():
    """(file, function, kind, message, field) for every raise in the report-validation functions."""
    out = []
    for name, functions in REPORT_VALIDATORS.items():
        tree = ast.parse((LIBRARY / name).read_text(encoding='utf-8'))
        for fn in [n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name in functions]:
            for node in ast.walk(fn):
                if not isinstance(node, ast.Raise) or not isinstance(node.exc, ast.Call):
                    continue
                call = node.exc
                callee = call.func.id if isinstance(call.func, ast.Name) else getattr(call.func, 'attr', None)
                field = next((k.value for k in call.keywords if k.arg == 'field'), None)
                out.append((name, fn.name, callee, _message(call.args[0]) if call.args else None,
                            field.value if isinstance(field, ast.Constant) else ast.unparse(field) if field else None))
    return out


class Enumeration(unittest.TestCase):
    def test_every_report_check_is_named_or_listed_as_not_about_the_report(self):
        sites = report_sites()
        self.assertGreater(len([s for s in sites if s[2] == 'report_invalid']), 20, 'the scan finds the report checks')
        for name, function, callee, message, field in sites:
            with self.subTest(site=f'{name}:{function}', message=message):
                if callee == 'ValueError':
                    self.assertTrue(any(message and message.startswith(known) for known in NOT_REPORT),
                                    f'{message!r} is a bare ValueError in the report-validation path: raise report_invalid')
                elif callee == 'report_invalid':
                    self.assertTrue(field, 'a named report refusal says which field failed')
        self.assertIn('REVIEW_REPORT_INVALID', RECOVERY)

    def test_the_two_live_messages_are_named(self):
        messages = {message for _, _, callee, message, _ in report_sites() if callee == 'report_invalid'}
        self.assertIn('review report must bind the package and use a supported verdict', messages)
        self.assertIn('<field> must be an array of records', messages)
        self.assertIn('PR report must bind the package and use a supported verdict', messages)


class Recovery(unittest.TestCase):
    def test_the_rerun_never_echoes_the_report_in_either_spelling(self):
        from workflow_lib.recovery import attach
        base = ['review', 'record', '--root', '/control', '--run-id', 'run', '--package-hash', 'p' * 64, '--actor-id', 'a',
                '--invocation-ref', 'i', '--tool-available']
        details = {'field': 'verdict', 'fields': ['verdict'], 'expected': ['pass'], 'package_hash': 'p' * 64,
                   'blocker_ids': ['review-report:pppppppppppp:verdict']}
        for spelled in (['--report-json', '{"verdict":"x"}'], ['--report-json={"verdict":"x"}']):
            with self.subTest(spelled=spelled):
                entry = attach('REVIEW_REPORT_INVALID', details, {'root': '/control', 'run_id': 'run', 'argv': base + spelled})['recovery'][-1]
                self.assertEqual(entry['argv'], base + ['--report-json', '<report.json>'])


class LiveRefusals(unittest.TestCase):
    """The real CLI, on an enforced run with a sealed reviewer report (the shape the walkthrough recorded)."""

    def fixture(self, **fields):
        owned = fields_fixture.ReviewReportFieldsTests()
        self.addCleanup(owned.doCleanups)
        return owned.fixture(**fields)

    def record(self, **fields):
        root, state, subject, package, reviewer, report = self.fixture(**fields)
        argv = ['review', 'record', '--root', str(root), '--run-id', 'run', '--package-hash', package['package_hash'],
                '--actor-id', 'independent', '--invocation-ref', reviewer['invocation_ref'],
                '--model-invocation-id', reviewer['model_invocation_id'], '--tool-available', '--report-json', json.dumps(report)]
        before = store.read_state(root)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = devflow_run.main(argv)
        self.assertEqual(code, 2)
        self.assertEqual(store.read_state(root), before, 'a refused report changes nothing')
        return json.loads(out.getvalue()), package, argv, root

    def assert_rerun(self, result, package, argv, field):
        self.assertEqual(result['error'], 'REVIEW_REPORT_INVALID', result)
        self.assertEqual(result['field'], field)
        self.assertEqual(result['blocker_ids'], [f"review-report:{package['package_hash'][:12]}:{field}"])
        final = result['recovery'][-1]
        self.assertEqual(final['kind'], 'command')
        given = argv[:argv.index('--report-json')]
        self.assertEqual(final['argv'][:len(given)], given, 'the same review record, its arguments filled from the run')
        self.assertEqual(final['argv'][len(given):], ['--report-json', '<report.json>'], 'never the refused JSON echoed back')
        self.assertIn(field, json.dumps(final['inputs']['--report-json']))

    def test_a_report_bound_to_another_package_names_the_hash_to_bind(self):
        result, package, argv, root = self.record(package_hash='0' * 64)
        self.assertEqual(result['message'], 'review report must bind the package and use a supported verdict')
        self.assert_rerun(result, package, argv, 'package_hash')
        self.assertEqual(result['expected'], {'package_hash': package['package_hash']})  # M2: keyed by every failing field
        rows = [json.loads(line) for line in (root / 'offload.jsonl').read_text(encoding='utf-8').splitlines()]
        self.assertEqual((rows[-1]['reason_code'], bool(rows[-1]['recovery'])), ('REVIEW_REPORT_INVALID', True))

    def test_an_unsupported_verdict_names_the_allowed_verdicts(self):
        result, package, argv, _ = self.record(verdict='approve')
        self.assert_rerun(result, package, argv, 'verdict')
        self.assertEqual(result['expected'], {'verdict': ['pass', 'request-changes', 'block']})

    def test_a_wrong_hash_and_verdict_get_both_expected_values(self):
        result, package, argv, _ = self.record(package_hash='0' * 64, verdict='approve')
        self.assertEqual(result['fields'], ['package_hash', 'verdict'])
        self.assertEqual(result['expected'], {'package_hash': package['package_hash'], 'verdict': ['pass', 'request-changes', 'block']})

    def test_test_oracles_that_are_not_records_name_the_record_shape(self):
        for value in ('x', ['x']):
            with self.subTest(test_oracles=value):
                result, package, argv, _ = self.record(test_oracles=value)
                self.assertEqual(result['message'], 'test_oracles must be an array of records')
                self.assert_rerun(result, package, argv, 'test_oracles')
                expected = json.dumps(result['expected'])
                for key in ('red_proof_id', 'green_proof_id', 'input_hashes', 'target_ids', 'authority_refs'):
                    self.assertIn(key, expected)

    def test_a_library_caller_still_gets_a_value_error(self):
        from workflow_lib import reviews
        root, state, subject, package, reviewer, report = self.fixture(test_oracles='x')
        with self.assertRaises(ValueError) as caught:
            reviews.record_review(subject, package['package_hash'], reviewer, report)
        self.assertEqual(caught.exception.code, 'REVIEW_REPORT_INVALID')


if __name__ == '__main__':
    unittest.main()
