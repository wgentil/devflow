"""AUT-10, rulings AL1 and AL2: a gate that fires correctly and is cleared by the command its recovery names is
agent-recovered, not a defect, unless its code is in the always-defect set."""
import json
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/workflow/scripts'))
sys.path.insert(0, str(ROOT / 'tests'))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_stop_taxonomy import defects_of, passes_once_delivered  # noqa: E402
from workflow_lib import recovery
from workflow_lib.recovery import attach
from workflow_lib.store import WorkflowError
from workflow_lib import stop_taxonomy
from workflow_lib.stop_taxonomy import acceptance_report, classify_stop

RUN = 'run-al1'
ROOT_ARG = ['--root', '/control', '--run-id', RUN]
_counter = [0]


def _op():
    _counter[0] += 1
    return f'al1-{_counter[0]:04d}'


def stop_row(code, details, argv, item='W1', attempt='att-1', source='cli'):
    """A stop row as run._measure_cli writes it: code, argv, the printed recovery and its blocker ids."""
    context = {'root': '/control', 'run_id': RUN, 'item_id': item, 'attempt_id': attempt, 'argv': argv}
    attached = attach(code, details, context)
    row = {'source': source, 'operation_id': _op(), 'run_id': RUN, 'work_item': item, 'reason_code': code, 'argv': argv,
           'recovery': attached.get('recovery', []), 'result': 'error'}
    if attached.get('blocker_ids'):
        row['blocker_ids'] = attached['blocker_ids']
    return row


def call(argv, result='ok', **extra):
    return {'operation_id': _op(), 'run_id': RUN, 'argv': argv, 'result': result, **extra}


def mismatch_details():
    """The details the real RED/GREEN contract-equality check (test_integrity.py:38) raises with."""
    from workflow_lib.test_integrity import validate_test_pair
    contract = {'schema_version': 2, 'targets': ['t'], 'input_hashes': {'a': 'h'}, 'tool': ['x'], 'oracle_authority': ['r']}
    red = {'phase': 'RED', 'passed': True, 'contract': {**contract, 'targets': ['old']}}
    green = {'phase': 'GREEN', 'passed': True, 'contract': contract}
    try:
        validate_test_pair(red, green, contract, require_review=False)
    except WorkflowError as exc:
        assert exc.code == 'TEST_INTEGRITY_BLOCKED' and exc.message == 'Matching linked proof contracts required.', exc.message
        return exc.details
    raise AssertionError('the contract mismatch did not refuse')


GREEN = ['build', 'verify', *ROOT_ARG, '--attempt-id', 'att-1', '--phase', 'green', '--argv-json', 'argv.json',
         '--test-path', 'tests/t.py', '--target-id', 't', '--operation-id', 'g1']
RED = ['build', 'verify', *ROOT_ARG, '--attempt-id', 'att-1', '--phase', 'red', '--argv-json', 'argv.json',
       '--test-path', 'tests/t.py', '--target-id', 't', '--operation-id', 'r1']
RECORD = ['review', 'record', *ROOT_ARG, '--package-hash', 'p' * 64, '--actor-id', 'reviewer-test', '--invocation-ref', 'inv-1',
          '--report-json', 'report.json', '--tool-available', '--operation-id', 'rr1']


def quality_stop():
    return stop_row('TEST_QUALITY_BLOCKED', {}, RECORD)


class AgentRecovered(unittest.TestCase):
    def test_the_live_contract_mismatch_then_red_then_green_is_a_defect(self):
        # AL2: a RED/GREEN contract mismatch after the implementation is committed can only be met by manufacturing RED.
        details = mismatch_details()
        stop = stop_row('TEST_INTEGRITY_BLOCKED', details, GREEN)
        self.assertTrue(stop['recovery'], 'the refusal prints a recovery')
        self.assertIn('build verify', ' '.join(stop['recovery'][-1]['argv'][:2]))
        later = [call(RED), call(GREEN[:-1] + ['g2'])]
        result = classify_stop(stop, later)
        self.assertEqual((result['class'], result['reason_code']), ('defect', 'TEST_INTEGRITY_BLOCKED'), result)

    def test_the_contract_mismatch_without_a_later_red_is_a_defect(self):
        stop = stop_row('TEST_INTEGRITY_BLOCKED', mismatch_details(), GREEN)
        self.assertEqual(classify_stop(stop, [])['class'], 'defect')
        self.assertEqual(classify_stop(stop, [call(['run', 'status'] + ROOT_ARG)])['class'], 'defect')

    def test_the_contract_mismatch_resolved_by_an_unrelated_command_is_a_defect(self):
        stop = stop_row('TEST_INTEGRITY_BLOCKED', mismatch_details(), GREEN)
        later = [call(['run', 'next'] + ROOT_ARG), call(['review', 'package'] + ROOT_ARG + ['--role', 'item'])]
        self.assertEqual(classify_stop(stop, later)['class'], 'defect')

    def test_a_missing_linked_red_then_red_then_green_is_a_defect(self):
        # AL4: evidence.py's "Linked versioned RED proof required." means no RED for the current contract; like AL2,
        # only a manufactured RED can meet it once the implementation is committed.
        from workflow_lib import evidence
        import inspect
        self.assertTrue('LINKED_RED_MISSING_BLOCKER' in inspect.getsource(evidence), 'evidence.py names the refusal')
        from workflow_lib.test_integrity import LINKED_RED_MISSING_BLOCKER
        details = {'item_id': 'W1', 'blocker_ids': [LINKED_RED_MISSING_BLOCKER, 'item:W1']}
        stop = stop_row('TEST_INTEGRITY_BLOCKED', details, GREEN)
        self.assertIn(LINKED_RED_MISSING_BLOCKER, stop['blocker_ids'])
        self.assertTrue(stop['recovery'])
        self.assertEqual(classify_stop(stop, [call(RED), call(GREEN[:-1] + ['g2'])])['class'], 'defect')

    def test_an_old_test_integrity_row_without_blocker_ids_fails_closed(self):
        stop = stop_row('TEST_INTEGRITY_BLOCKED', mismatch_details(), GREEN)
        stop.pop('blocker_ids')
        self.assertEqual(classify_stop(stop, [call(RED), call(GREEN)])['class'], 'defect')

    def test_another_test_integrity_refusal_cleared_by_its_command_is_agent_recovered(self):
        # Only the contract mismatch is always a defect: a proof-binding refusal re-captured by its printed RED is a gate.
        stop = stop_row('TEST_INTEGRITY_BLOCKED', {'field': 'argv', 'item_id': 'W1'}, GREEN)
        final = stop['recovery'][-1]['argv']
        self.assertEqual(final[:2], ['build', 'verify'])
        result = classify_stop(stop, [call(final[:-1] + ['g9'])])
        self.assertEqual(result['class'], 'agent-recovered', result)

    def test_a_test_quality_refusal_resolved_by_the_named_command_is_agent_recovered(self):
        stop = quality_stop()
        self.assertEqual([e['argv'][:3] for e in stop['recovery']],
                         [['build', 'test-change', 'list'], ['review', 'record', '--root']])
        later = [call(['build', 'test-change', 'list'] + ROOT_ARG), call(RECORD[:-1] + ['rr2'], operation_id='rr2')]
        result = classify_stop(stop, later)
        self.assertEqual(result['class'], 'agent-recovered', result)
        self.assertEqual(result['resolved_by'], {'operation_id': 'rr2', 'command': 'review record'})

    def test_a_test_quality_refusal_cleared_only_by_its_listing_or_another_package_is_a_defect(self):
        stop = quality_stop()
        self.assertEqual(classify_stop(stop, [call(['build', 'test-change', 'list'] + ROOT_ARG)])['class'], 'defect')
        other = [a if a != 'p' * 64 else 'q' * 64 for a in RECORD]
        self.assertEqual(classify_stop(stop, [call(other)])['class'], 'defect')
        self.assertEqual(classify_stop(stop, [call(RECORD, result='error')])['class'], 'defect')
        self.assertEqual(classify_stop(stop, [call(['run', 'next'] + ROOT_ARG)])['class'], 'defect')
        human = [call(['spec', 'approve', '--root', '/control', '--confirm-hash', 'h', '--actor-id', 'p']), call(RECORD)]
        self.assertEqual(classify_stop(stop, human)['class'], 'defect', 'a human decision between is not an agent recovery')

    def test_an_empty_recovery_followed_by_success_is_still_a_defect(self):
        for empty in ([], None):
            with self.subTest(recovery=empty):
                stop = {**quality_stop(), 'recovery': empty}
                result = classify_stop(stop, [call(RECORD)])
                self.assertEqual((result['class'], result['defect_kind']), ('defect', 'opaque-error'))

    def test_backend_and_gate_runner_changes_recovered_in_run_are_still_defects(self):
        backend = stop_row('WORKER_BACKEND_CHANGED', {'repinnable': True, 'attempt': {'attempt_id': 'att-2', 'run_id': RUN,
                                                                                         'item_id': 'W1'}},
                           ['run', 'next'] + ROOT_ARG + ['--item', 'W1'])
        runner = stop_row('GATE_RUNNER_CHANGED', {'gate_ids': ['g1']}, ['run', 'next'] + ROOT_ARG)
        for stop in (backend, runner):
            with self.subTest(code=stop['reason_code']):
                self.assertTrue(stop['recovery'])
                later = []
                for entry in stop['recovery']:
                    for step in stop_taxonomy._chain(entry):
                        later.append(call(step))
                self.assertEqual(classify_stop(stop, later)['class'], 'defect')

    def test_a_preflight_code_appearing_mid_run_and_recovered_is_still_a_defect(self):
        self.assertTrue({'VERIFY_ARGV_UNBOUND', 'VERIFY_INTERPRETER_FORBIDDEN', 'GATE_RUNNER_UNRESOLVED', 'ENV_ALLOW_INVALID',
                         'VERIFICATION_DECLARATION_MISSING', 'EFFECT_LIMITS_MISSING', 'GATE_RUNNER_HASH_DIFFERS',
                         'PROTECTED_PATHS_UNCOMMITTED'} <= stop_taxonomy.PREFLIGHT_CODES)
        from workflow_lib.run_preflight import PROBLEM_CODES
        self.assertTrue(PROBLEM_CODES <= stop_taxonomy.PREFLIGHT_CODES, 'derived from run_preflight, not copied')
        for code in sorted(stop_taxonomy.PREFLIGHT_CODES):
            with self.subTest(code=code):
                stop = {**stop_row(code, {'item_id': 'W1'}, GREEN),
                        'recovery': [recovery.command(GREEN)]}  # the rerun its recovery names
                self.assertEqual(classify_stop(stop, [call(GREEN)])['class'], 'defect')

    def test_a_restart_recovery_is_always_a_defect(self):
        stop = {**quality_stop(), 'recovery': [recovery.command(['run', 'start', '--root', '/control', '--run-id', '<new-run-id>'])]}
        self.assertEqual(classify_stop(stop, [call(['run', 'start', '--root', '/control', '--run-id', 'r2'])])['defect_kind'],
                         'run-restart')

    def test_a_hook_stop_is_never_cleared_by_a_command_path_match_alone(self):
        stop = {**quality_stop(), 'source': 'hook'}
        loose = RECORD[:-1] + ['other-op']  # same path and subject, not the printed argv
        loose = [a if a != 'report.json' else 'report2.json' for a in loose]
        self.assertEqual(classify_stop(stop, [call(loose)])['class'], 'defect')
        self.assertEqual(classify_stop(stop, [call(loose)])['defect_kind'], 'hook-deadlock')


class Report(unittest.TestCase):
    def test_the_report_lists_each_agent_recovered_stop_with_its_resolving_command(self):
        from test_stop_taxonomy import seed_state
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = seed_state(Path(temp.name) / 'control', RUN)
        stop = quality_stop()
        rows = [{**stop, 'ts': '2026-12-01T10:00:00.000000Z'},
                {**call(RECORD, operation_id='rr9'), 'ts': '2026-12-01T10:01:00.000000Z'}]
        with (root / 'offload.jsonl').open('a', encoding='utf-8') as handle:
            for row in rows:
                handle.write(json.dumps({k: v for k, v in row.items() if k != 'source'}) + '\n')
        report = acceptance_report(root, RUN, approval_limits={'*': 9})
        listed = [s for s in report['stops'] if s.get('reason_code') == 'TEST_QUALITY_BLOCKED']
        self.assertEqual([(s['class'], s['resolved_by']) for s in listed],
                         [('agent-recovered', {'operation_id': 'rr9', 'command': 'review record'})])
        self.assertEqual(defects_of(report), [])
        self.assertTrue(passes_once_delivered(report))
        import subprocess
        output = root.parent / 'report.json'
        done = subprocess.run([sys.executable, '-B', str(ROOT / 'scripts/autonomy_acceptance_report.py'), '--root', str(root),
                               '--run-id', RUN, '--approval-limits', '{"*": 0}', '--output', str(output)],
                              capture_output=True, text=True)
        self.assertEqual(done.returncode, 1, 'AP7: an undelivered run fails the script')
        with (root / 'offload.jsonl').open('a', encoding='utf-8') as handle:  # deliver it: the run then passes
            handle.write(json.dumps({'argv': ['delivery', 'record', '--root', str(root), '--run-id', RUN, '--manifest-file', 'm.json'],
                                     'operation_id': 'deliver-1', 'result': 'ok', 'run_id': RUN, 'ts': '2026-12-01T10:02:00.000000Z'}) + '\n')
        done = subprocess.run([sys.executable, '-B', str(ROOT / 'scripts/autonomy_acceptance_report.py'), '--root', str(root),
                               '--run-id', RUN, '--approval-limits', '{"*": 1}', '--output', str(output)],
                              capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stderr + done.stdout)

    def test_the_cli_stop_row_carries_the_blocker_ids(self):
        import run as devflow_run
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name) / 'control'
        root.mkdir()
        argv = ['build', 'verify', '--root', str(root), '--run-id', RUN, '--attempt-id', 'att-1', '--phase', 'green',
                '--argv-json', 'argv.json', '--test-path', 't.py', '--target-id', 't']
        parsed = devflow_run.build_parser().parse_args(argv)
        parsed.measured_argv = list(argv)
        error = devflow_run._refusal(WorkflowError('TEST_INTEGRITY_BLOCKED', 'Matching linked proof contracts required.',
                                                   mismatch_details()), parsed, argv)
        devflow_run._measure_cli(parsed, error, 'error', 0.0, 10, 0)
        rows = [json.loads(line) for line in (root / 'offload.jsonl').read_text(encoding='utf-8').splitlines()]
        self.assertEqual(rows[-1]['blocker_ids'], error['blocker_ids'])
        self.assertIn(stop_taxonomy.CONTRACT_MISMATCH_BLOCKER, rows[-1]['blocker_ids'])


if __name__ == '__main__':
    unittest.main()
