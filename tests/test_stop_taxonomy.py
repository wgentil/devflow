"""AUT-10: every stop of an acceptance run is a human approval or a defect, and the evidence report says which."""
import copy
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/workflow/scripts'))
sys.path.insert(0, str(ROOT / 'tests'))
from workflow_lib import recovery
from workflow_lib.recovery import attach, human
from workflow_lib.stop_taxonomy import HUMAN_APPROVALS, acceptance_report, classify_stop, record_stop, safe_argv

FIXTURES = ROOT / 'tests/fixtures/autonomy'
RUN = 'run-acc-1'
SCRIPT = ROOT / 'scripts/autonomy_acceptance_report.py'
STEPS = ['--root', '/control', '--run-id', RUN]
_counter = [0]


def defects_of(report):
    """The report's defects other than AP7's run-undelivered: these fixtures stop before delivery, and the undelivered
    rule has its own tests (test_stop_taxonomy_undelivered)."""
    return [d for d in report['defects'] if d.get('defect_kind') != 'run-undelivered']


def passes_once_delivered(report):
    """Whether the report would pass once the run is delivered (AP7 adds run-undelivered to every undelivered run)."""
    return not defects_of(report) and not report['outside_spec_list'] and not report['approvals_over_limit']


def seed_state(root, *runs):
    """Give a fixture control root a readable state holding exactly these runs, through the real store. The report always
    reads the state, and fails closed when it is unreadable or lacks the run."""
    from control_store_fixtures import legacy_root
    from workflow_lib.store import transact
    root = legacy_root(root)
    transact(root, 0, 'seed', {'kind': 'fixture', 'payload': {'runs': {run: {'status': 'active'} for run in runs}}})
    return root


def rec(kind, subject, op, item='(run)', seq=1):
    """A decision record as `journal_records` returns it (AI1), for fixtures whose events cannot be committed through a reducer."""
    return {'kind': kind, 'subject': subject, 'item': item, 'seq': seq, 'op': op}


def patch_records(testcase, records):
    patcher = mock.patch('workflow_lib.stop_taxonomy.journal_records', create=True, side_effect=lambda root, run_id: list(records) if run_id == RUN else [])
    patcher.start()
    testcase.addCleanup(patcher.stop)


FIXTURE_RECORDS = [rec('specification-approval', 'spec-hash', 'op-03', seq=3), rec('reviewer-authorization', 'auth-hash', 'op-06', seq=6)]


def _op():
    _counter[0] += 1
    return f'op-{_counter[0]:04d}'


def refusal(code, details=None, argv=None, item='W1', source='cli'):
    """A stop record built from the real recovery the refusal prints."""
    argv = argv or ['run', 'next'] + STEPS
    context = {'root': '/control', 'run_id': RUN, 'item_id': item, 'argv': argv}
    entries = attach(code, details or {}, context).get('recovery', [])
    return {'source': source, 'operation_id': _op(), 'run_id': RUN, 'work_item': item, 'reason_code': code,
            'argv': argv, 'recovery': entries, 'result': 'error'}


def call(argv, result='ok', **extra):
    return {'operation_id': _op(), 'run_id': RUN, 'argv': argv, 'result': result, **extra}


BACKEND = {'repinnable': True, 'attempt': {'attempt_id': 'att-2', 'run_id': RUN, 'item_id': 'W1'}}
ABANDON = ['run', 'abandon', '--root', '/control', '--run-id', RUN, '--attempt-id', 'att-2']
RETRY = ['run', 'retry', '--root', '/control', '--run-id', RUN, '--item', 'W1']


def chained():
    """A gate whose printed recovery is the two-step abandon-then-retry of a backend change. AL1: WORKER_BACKEND_CHANGED
    itself is always a defect, so the recovery-matching tests use a code outside the always-defect set."""
    return {**refusal('WORKER_BACKEND_CHANGED', BACKEND), 'reason_code': 'ATTEMPT_ACTIVE'}


class Taxonomy(unittest.TestCase):
    def test_taxonomy_lists_every_spec_human_approval(self):
        self.assertEqual(set(HUMAN_APPROVALS), {
            'specification-approval', 'reviewer-authorization', 'external-finding-decision', 'waiver-provenance',
            'waiver-independence', 'waiver-severity', 'protected-change-approval', 'limit-override-approval',
            'amend-item-approval', 'delivery-approval'})
        self.assertEqual(len(HUMAN_APPROVALS), 10)
        self.assertEqual(HUMAN_APPROVALS['specification-approval'], frozenset({'SPEC_NOT_APPROVED', 'SPEC_APPROVAL_STALE'}))
        self.assertEqual(HUMAN_APPROVALS['reviewer-authorization'], frozenset({'REVIEW_AUTHORIZATION_BLOCKED'}))
        self.assertEqual(HUMAN_APPROVALS['external-finding-decision'], frozenset({'EXTERNAL_FINDING_HUMAN_DECISION'}))
        self.assertEqual(HUMAN_APPROVALS['waiver-provenance'], frozenset({'WAIVER_PROVENANCE_REQUIRED'}))
        self.assertEqual(HUMAN_APPROVALS['waiver-independence'], frozenset({'WAIVER_INDEPENDENCE_REQUIRED'}))
        self.assertEqual(HUMAN_APPROVALS['waiver-severity'], frozenset({'WAIVER_SEVERITY_FORBIDDEN'}))
        self.assertEqual(HUMAN_APPROVALS['protected-change-approval'], frozenset({'PROTECTED_CHANGE_BLOCKED'}))
        self.assertEqual(HUMAN_APPROVALS['limit-override-approval'], frozenset({'HUMAN_APPROVAL_REQUIRED'}))
        self.assertEqual(HUMAN_APPROVALS['amend-item-approval'], frozenset({'HUMAN_APPROVAL_REQUIRED'}))
        for codes in HUMAN_APPROVALS.values():
            self.assertIsInstance(codes, frozenset)

    def test_every_spec_decision_with_its_code_and_decision_entry_is_a_human_approval(self):
        for decision, codes in HUMAN_APPROVALS.items():
            for code in sorted(codes):
                with self.subTest(decision=decision, code=code):
                    kind = {'limit-override-approval': 'limit-override', 'amend-item-approval': 'amend-item'}.get(decision)
                    entry = human(decision, ['run', 'approve'] + STEPS,
                                  inputs={'--input': {'kind': kind}} if kind else {})
                    stop = {'run_id': RUN, 'reason_code': code, 'recovery': [entry], 'result': 'error',
                            **({'approval_kind': kind} if kind else {})}
                    self.assertEqual(classify_stop(stop, []),
                                     {'class': 'human-approval', 'decision': decision, 'reason_code': code})

    def test_real_recovery_entries_classify_as_human_approvals(self):
        cases = [('SPEC_NOT_APPROVED', {}, 'specification-approval'), ('SPEC_APPROVAL_STALE', {}, 'specification-approval'),
                 ('REVIEW_AUTHORIZATION_BLOCKED', {}, 'reviewer-authorization'),
                 ('HUMAN_APPROVAL_REQUIRED', {'approval_kind': 'limit-override', 'subject_hash': 'a' * 64}, 'limit-override-approval'),
                 ('EXTERNAL_FINDING_HUMAN_DECISION', {}, 'external-finding-decision'),
                 ('WAIVER_SEVERITY_FORBIDDEN', {}, 'waiver-severity'),
                 ('WAIVER_PROVENANCE_REQUIRED', {}, 'waiver-provenance'),
                 ('WAIVER_INDEPENDENCE_REQUIRED', {}, 'waiver-independence'),
                 ('PROTECTED_CHANGE_BLOCKED', {}, 'protected-change-approval')]
        for code, details, decision in cases:
            with self.subTest(code=code):
                result = classify_stop(refusal(code, details), [])
                self.assertEqual((result['class'], result.get('decision')), ('human-approval', decision), result)

    def test_a_matching_code_without_the_human_decision_entry_is_not_a_human_approval(self):
        # REVIEW_AUTHORIZATION_BLOCKED whose recovery is a command (an authorization is recorded) is not a human stop.
        stop = {'run_id': RUN, 'reason_code': 'REVIEW_AUTHORIZATION_BLOCKED', 'result': 'error',
                'recovery': [recovery.command(['review', 'status'] + STEPS)]}
        self.assertNotEqual(classify_stop(stop, [])['class'], 'human-approval')
        # A decision from the list on the wrong code is not one either.
        wrong = {'run_id': RUN, 'reason_code': 'SPEC_NOT_APPROVED', 'result': 'error',
                 'recovery': [human('reviewer-authorization', ['review', 'authorize-model'] + STEPS)]}
        self.assertNotEqual(classify_stop(wrong, [])['class'], 'human-approval')
        # HUMAN_APPROVAL_REQUIRED needs the matching approval kind.
        mismatch = {'run_id': RUN, 'reason_code': 'HUMAN_APPROVAL_REQUIRED', 'approval_kind': 'amend-item', 'result': 'error',
                    'recovery': [human('limit-override-approval', ['run', 'approve'] + STEPS,
                                       inputs={'--input': {'kind': 'limit-override'}})]}
        self.assertNotEqual(classify_stop(mismatch, [])['class'], 'human-approval')

    def test_limit_refusal_recovered_by_a_run_scoped_override_is_a_human_approval_and_without_one_is_fixed(self):
        entries = attach('LIMIT_ABOVE_EFFECTIVE', {'limit': 'context.brief_max_bytes', 'measured': 70000, 'effective': 65536,
                                                   'source': 'default'},
                         {'root': '/control', 'run_id': RUN, 'item_id': 'W1', 'argv': ['run', 'next'] + STEPS})['recovery']
        override = {'run_id': RUN, 'reason_code': 'LIMIT_ABOVE_EFFECTIVE', 'recovery': entries, 'result': 'error'}
        self.assertEqual(classify_stop(override, []).get('decision'), 'limit-override-approval')
        fixed = refusal('HOOK_OUTPUT_OVERFLOW', {'limit': 'hook.wire_max_bytes', 'measured': 9000, 'source': 'hard-bound'})
        self.assertEqual(classify_stop(fixed, []), {'class': 'defect', 'defect_kind': 'fixed-limit', 'reason_code': 'HOOK_OUTPUT_OVERFLOW'})
        settings = refusal('CONTEXT_BUDGET_EXCEEDED', {'required_bytes': 70000, 'max_bytes': 65536,
                                                       'limit': 'context.brief_max_bytes', 'source': 'default'})
        self.assertEqual(classify_stop(settings, [])['defect_kind'], 'fixed-limit')

    def test_outside_spec_list_decisions_are_human_approvals_that_cannot_pass_silently(self):
        for decision in ('restore-release-files', 'release-refresh-approval', 'repair-limit-reached'):
            with self.subTest(decision=decision):
                stop = {'run_id': RUN, 'reason_code': 'RELEASE_FILES_CHANGED', 'result': 'error',
                        'recovery': [human(decision, ['run', 'status'] + STEPS)]}
                self.assertEqual(classify_stop(stop, []), {'class': 'human-approval', 'decision': decision,
                                                           'reason_code': 'RELEASE_FILES_CHANGED', 'outside_spec_list': True})
        document = {'run_id': RUN, 'reason_code': 'DOCUMENT_APPROVAL_REQUIRED', 'result': 'error',
                    'recovery': [human('document-approval', ['document', 'approve', '--root', '/control'])]}
        self.assertEqual(classify_stop(document, []), {'class': 'human-approval', 'decision': 'document-approval',
                                                       'reason_code': 'DOCUMENT_APPROVAL_REQUIRED'})
        with tempfile.TemporaryDirectory() as folder:
            stop = {'source': 'cli', 'operation_id': 'o1', 'run_id': RUN, 'work_item': 'W1', 'reason_code': 'ATTEMPT_LIMIT',
                    'result': 'error', 'ts': '2026-11-28T10:00:00.000000Z',
                    'recovery': [human('repair-limit-reached', ['repair', 'status'] + STEPS)]}
            seed_state(Path(folder), RUN)
            record_stop(Path(folder), stop)
            report = acceptance_report(Path(folder), RUN, approval_limits={'W1': 5})
            self.assertEqual([s['reason_code'] for s in report['outside_spec_list']], ['ATTEMPT_LIMIT'])
            self.assertFalse(passes_once_delivered(report))
            self.assertEqual(defects_of(report), [])

    def test_plan_stale_new_run_is_a_restart_unless_a_human_respecification_came_first(self):
        stale = refusal('PLAN_STALE', {'run_plan': True})
        self.assertEqual(classify_stop(stale, []), {'class': 'defect', 'defect_kind': 'run-restart', 'reason_code': 'PLAN_STALE'})
        approval = {'operation_id': _op(), 'run_id': RUN, 'argv': ['spec', 'approve', '--root', '/control',
                    '--confirm-hash', 'h', '--actor-id', 'person-1'], 'result': 'ok'}
        result = classify_stop(stale, [], earlier=[approval])
        self.assertEqual(result, {'class': 'human-approval', 'decision': 'specification-approval',
                                  'reason_code': 'PLAN_STALE', 'deviation': 'respecification-new-run'})
        record = {'source': 'human-decision', 'decision': 'specification-approval', 'run_id': RUN}
        self.assertEqual(classify_stop(stale, [], earlier=[record])['deviation'], 'respecification-new-run')
        with tempfile.TemporaryDirectory() as folder:
            seed_state(Path(folder), RUN)
            record_stop(Path(folder), {**stale, 'ts': '2026-11-28T10:05:00.000000Z'})
            record_stop(Path(folder), {'source': 'human-decision', 'decision': 'specification-approval', 'run_id': RUN,
                                       'operation_id': 'h1', 'ts': '2026-11-28T10:01:00.000000Z'})
            report = acceptance_report(Path(folder), RUN, approval_limits={'(run)': 1})
            self.assertEqual([d['reason_code'] for d in report['deviations']], ['PLAN_STALE'])
            self.assertEqual(defects_of(report), [])

    def test_agent_recovered_backend_change_is_not_a_stop(self):
        # AL1: a backend change the in-run recovery covers is still a defect; the same recovery on another gate is not a stop.
        later = [call(ABANDON), call(['run', 'status'] + STEPS), call(RETRY, operation_id='x')]
        self.assertEqual(classify_stop(refusal('WORKER_BACKEND_CHANGED', BACKEND), later)['class'], 'defect')
        stop = chained()
        self.assertEqual(classify_stop(stop, later), {'class': 'agent-recovered', 'reason_code': 'ATTEMPT_ACTIVE',
                                                      'resolved_by': {'operation_id': 'x', 'command': 'run retry'}})
        # A placeholder, and an operation id, match any value.
        retry_with_id = RETRY + ['--operation-id', 'unique-1']
        later = [call(ABANDON + ['--operation-id', 'unique-0']), call(retry_with_id)]
        self.assertEqual(classify_stop(stop, later)['class'], 'agent-recovered')
        # A single-step recovery (the printed command is itself the recovery) is matched too.
        rerun = refusal('SPEC_APPROVAL_STALE')
        rerun['recovery'] = [recovery.command(['host', 'backend-repin', '--root', '/control', '--binding-id', 'b1', '--revision', '1'],
                                              then=['run', 'next'] + STEPS)]
        later = [call(['host', 'backend-repin', '--root', '/control', '--binding-id', 'b1', '--revision', '1']),
                 call(['run', 'next'] + STEPS)]
        self.assertEqual(classify_stop(rerun, later)['class'], 'agent-recovered')

    def test_recovery_not_rerun_or_human_between_is_not_agent_recovered(self):
        stop = chained()
        # AL1: the success of the final command-kind step counts, so an earlier step that failed, or a failed call
        # between, no longer makes the stop a defect when the named command then succeeds.
        for name, later in {'a failing first step': [call(ABANDON, result='error'), call(RETRY)],
                            'a failing mutating call between': [call(ABANDON), call(['run', 'reverify'] + STEPS, result='error'),
                                                                call(RETRY)]}.items():
            with self.subTest(name):
                self.assertEqual(classify_stop(stop, later)['class'], 'agent-recovered')
        cases = {
            'a different command': [call(['run', 'status'] + STEPS), call(['run', 'next'] + STEPS)],
            'only the first step': [call(ABANDON)],
            'a failing re-run': [call(ABANDON), call(RETRY, result='error')],
            'a different argument': [call(ABANDON), call(RETRY[:-1] + ['W9'])],
            'a human decision between': [call(ABANDON), call(['spec', 'approve', '--root', '/control', '--confirm-hash', 'h',
                                                              '--actor-id', 'p']), call(RETRY)],
            'a recorded human decision between': [call(ABANDON), {'source': 'human-decision', 'run_id': RUN,
                                                                  'decision': 'specification-approval'}, call(RETRY)],
        }
        for name, later in cases.items():
            with self.subTest(name):
                self.assertEqual(classify_stop(stop, later)['class'], 'defect')
        # Reads and successful calls between the steps do not break the chain.
        between = [call(ABANDON), call(['run', 'inspect'] + STEPS, result='error'), call(['state', 'verify', '--root', '/control']),
                   call(['run', 'reverify'] + STEPS), call(RETRY)]
        self.assertEqual(classify_stop(stop, between)['class'], 'agent-recovered')

    def test_backend_and_gate_runner_changes_are_defects(self):
        stuck = refusal('WORKER_BACKEND_CHANGED', {})  # not re-pinnable: a new run is the only recovery
        self.assertEqual(classify_stop(stuck, []), {'class': 'defect', 'defect_kind': 'run-restart',
                                                    'reason_code': 'WORKER_BACKEND_CHANGED'})
        unrecovered = refusal('WORKER_BACKEND_CHANGED', BACKEND)
        self.assertEqual(classify_stop(unrecovered, [call(['run', 'status'] + STEPS)])['class'], 'defect')
        runner = refusal('GATE_RUNNER_CHANGED', {})
        self.assertEqual(classify_stop(runner, [])['class'], 'defect')
        self.assertEqual(classify_stop(runner, [])['reason_code'], 'GATE_RUNNER_CHANGED')
        # AL1: the same code cleared by the printed recovery is still a defect (AUT-10 counts it even when covered in-run).
        argv = runner['recovery'][0]['argv']
        self.assertEqual(classify_stop(runner, [call(argv)])['class'], 'defect')

    def test_fixed_limit_deadlock_late_prerequisite_opaque_and_restart_are_defects(self):
        fixtures = {
            'fixed-limit': refusal('HOOK_OUTPUT_OVERFLOW', {'limit': 'hook.wire_max_bytes', 'measured': 9000, 'source': 'hard-bound'}),
            'hook-deadlock': {**refusal('HOST_CHECK_FAILED', {}, source='hook'), 'recovery': [
                recovery.command(['host', 'brief', '--root', '/control', '--binding-id', 'b1', '--revision', '1'])]},
            'late-prerequisite': {**refusal('TEST_INTEGRITY_BLOCKED', {}), 'recovery': [
                recovery.command(['build', 'verify', '--root', '/control', '--run-id', RUN])]},
            'opaque-error': {**refusal('INVALID_INPUT', {}), 'recovery': [
                recovery.command(['run', 'inspect', '--root', '/control', '--run-id', RUN])]},
            'run-restart': refusal('RUN_NOT_FOUND', {}),
        }
        fixtures['run-restart']['recovery'] = [recovery.command(['run', 'start', '--root', '/control', '--run-id', '<new-run-id>'])]
        for kind, stop in fixtures.items():
            with self.subTest(kind):
                self.assertEqual(classify_stop(stop, []), {'class': 'defect', 'defect_kind': kind,
                                                          'reason_code': stop['reason_code']})
        for no_recovery in ([], None):
            with self.subTest(recovery=no_recovery):
                stop = {**fixtures['opaque-error'], 'recovery': no_recovery}
                self.assertEqual(classify_stop(stop, [])['defect_kind'], 'opaque-error')
        # A discarded run is a restart.
        discarded = {**fixtures['late-prerequisite']}
        later = [call(['run', 'discard', '--root', '/control', '--run-id', RUN, '--reason', 'start over'])]
        self.assertEqual(classify_stop(discarded, later)['defect_kind'], 'run-restart')


class Report(unittest.TestCase):
    def fixture_root(self, run=RUN):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name) / 'control'
        root.mkdir()
        for name in ('offload.jsonl', 'stops.jsonl'):
            shutil.copy(FIXTURES / name, root / name)
        patch_records(self, FIXTURE_RECORDS)  # the two decisions the fixture's commands recorded (op-03, op-06)
        return seed_state(root, run)

    def test_report_lists_every_stop_with_class_and_code(self):
        report = acceptance_report(self.fixture_root(), RUN, approval_limits={'(run)': 3})
        self.assertEqual([(s['reason_code'], s['class'], s.get('decision')) for s in report['stops'] if s.get('evidence') != 'derived-from-record'], [
            ('SPEC_NOT_APPROVED', 'human-approval', 'specification-approval'),
            ('REVIEW_AUTHORIZATION_BLOCKED', 'human-approval', 'reviewer-authorization'),
            ('WORKER_BACKEND_CHANGED', 'defect', None),
            ('DELIVERY_CONFIRMATION', 'human-approval', 'delivery-approval')])
        self.assertEqual(report['human_approvals_per_item'], {'(run)': 3})
        # AL1: the fixture's backend change, cleared in-run by abandon and retry, is still a defect.
        self.assertEqual([(d['defect_kind'], d['reason_code']) for d in defects_of(report)],
                         [('late-prerequisite', 'WORKER_BACKEND_CHANGED')])
        self.assertEqual([a['reason_code'] for a in report['advisories']], ['SETTINGS_ADVISORY'])
        self.assertFalse(passes_once_delivered(report))
        for stop in report['stops']:
            self.assertTrue(stop['operation_id'])

    def test_report_fails_on_any_defect_and_on_excess_approvals(self):
        root = self.fixture_root()
        self.assertFalse(acceptance_report(root, RUN, approval_limits={'(run)': 2})['passed'])
        self.assertFalse(acceptance_report(root, RUN, approval_limits={'(run)': 1})['passed'])
        self.assertFalse(passes_once_delivered(acceptance_report(root, RUN, approval_limits={'W9': 1})), 'an uncapped item fails closed')
        # AL1: the fixture's in-run backend change is a defect, so no limit makes it pass.
        self.assertFalse(passes_once_delivered(acceptance_report(root, RUN, approval_limits={'*': 3})))
        with (root / 'stops.jsonl').open('a', encoding='utf-8') as handle:
            stop = refusal('HOOK_OUTPUT_OVERFLOW', {'limit': 'hook.wire_max_bytes', 'measured': 9000, 'source': 'hard-bound'})
            handle.write(json.dumps({**stop, 'ts': '2026-11-28T11:00:00.000000Z'}) + '\n')
        report = acceptance_report(root, RUN, approval_limits={'(run)': 3})
        self.assertFalse(passes_once_delivered(report))
        self.assertEqual([(d['defect_kind'], d['reason_code']) for d in defects_of(report)],
                         [('late-prerequisite', 'WORKER_BACKEND_CHANGED'), ('fixed-limit', 'HOOK_OUTPUT_OVERFLOW')])
        # Another run's records are not this run's stops: a root whose state holds that run, over the same telemetry.
        other = acceptance_report(self.fixture_root('another-run'), 'another-run', approval_limits={})
        self.assertEqual((other['stops'], passes_once_delivered(other)), ([], True))

    def test_a_hook_stop_before_the_run_is_known_is_listed_as_unattributed(self):
        root = self.fixture_root()
        # After the run start (10:01): task 27b F4(b) attributes a stop before the start of a root's only run.
        record_stop(root, {'source': 'hook', 'reason_code': 'BINDING_DETACHED', 'recovery': [], 'ts': '2026-11-28T10:01:40.000000Z'})
        report = acceptance_report(root, RUN, approval_limits={'(run)': 3})
        self.assertEqual([(s['reason_code'], s['class']) for s in report['unattributed']], [('BINDING_DETACHED', 'defect')])
        self.assertEqual([d['reason_code'] for d in defects_of(report)], ['WORKER_BACKEND_CHANGED', 'BINDING_DETACHED'])
        self.assertFalse(passes_once_delivered(report))

    def test_a_discarded_run_is_a_defect_even_without_a_refusal(self):
        root = self.fixture_root()
        with (root / 'offload.jsonl').open('a', encoding='utf-8') as handle:
            handle.write(json.dumps({**call(['run', 'discard', '--root', '/control', '--run-id', RUN, '--reason', 'x']),
                                     'operation': 'run.discard', 'duration_ms': 1, 'input_bytes': 0, 'output_bytes': 1,
                                     'ts': '2026-11-28T11:00:00.000000Z'}) + '\n')
        report = acceptance_report(root, RUN, approval_limits={'(run)': 3})
        self.assertEqual([d['defect_kind'] for d in defects_of(report)], ['run-restart', 'run-restart'])  # with AL1's backend change
        self.assertFalse(passes_once_delivered(report))

    def test_script_writes_the_report_and_exits_by_the_verdict(self):
        root = self.fixture_root()  # its state holds this run: the script reads the state too
        output = root.parent / 'report.json'
        # The journal cannot hold a reviewer authorization without a real proposal; the script runs with the two fixture records.
        wrapper = ('import json, runpy, sys\nfrom unittest import mock\nsys.path.insert(0, %r)\n'
                   'with mock.patch("workflow_lib.stop_taxonomy.journal_records", return_value=json.loads(%r)):\n'
                   '    sys.argv = sys.argv[1:]\n    runpy.run_path(sys.argv[0], run_name="__main__")\n') % (
                       str(ROOT / 'skills/workflow/scripts'), json.dumps(FIXTURE_RECORDS))
        argv = [sys.executable, '-B', '-c', wrapper, str(SCRIPT), '--root', str(root), '--run-id', RUN, '--output', str(output)]
        # AL1: the fixture's in-run backend change is a defect, so the script exits 1 even within the limits.
        passed = subprocess.run(argv + ['--approval-limits', json.dumps({'(run)': 3})], capture_output=True, text=True)
        self.assertEqual(passed.returncode, 1, passed.stderr)
        self.assertTrue(output.exists(), passed.stdout)
        self.assertEqual([d['reason_code'] for d in json.loads(output.read_text(encoding='utf-8'))['defects']], ['WORKER_BACKEND_CHANGED'])
        failed = subprocess.run(argv + ['--approval-limits', json.dumps({'W1': 0})], capture_output=True, text=True)
        self.assertEqual(failed.returncode, 1, failed.stderr)
        self.assertFalse(json.loads(output.read_text(encoding='utf-8'))['passed'])

    def test_fixtures_are_public_safe(self):
        for name in ('offload.jsonl', 'stops.jsonl'):
            text = (FIXTURES / name).read_text(encoding='utf-8')
            self.assertNotIn('/Users', text)
            self.assertNotIn('/private', text)


class Recording(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name).resolve()

    def test_record_stop_appends_one_locked_line_and_ignores_a_repeated_operation(self):
        root = self.base / 'control'
        stop = {'source': 'hook', 'operation_id': 'o1', 'reason_code': 'X', 'run_id': RUN, 'recovery': []}
        self.assertTrue(record_stop(root, stop)['recorded'])
        self.assertTrue(record_stop(root, stop)['duplicate'])
        record_stop(root, {'source': 'hook', 'reason_code': 'Y', 'run_id': RUN, 'recovery': []})
        rows = [json.loads(line) for line in (root / 'stops.jsonl').read_text(encoding='utf-8').splitlines()]
        self.assertEqual([r['reason_code'] for r in rows], ['X', 'Y'])
        self.assertTrue(all(r['ts'] for r in rows))

    def test_safe_argv_keeps_paths_and_drops_inline_json_and_secrets(self):
        argv = ['run', 'approve', '--root', 'ctl', '--input', 'approval.json', '--evidence-refs-json', '["a","b"]',
                '--token', 'abc123', '--authorization-json', 'auth.json', '--why', 'text']
        self.assertEqual(safe_argv(argv), ['run', 'approve', '--root', 'ctl', '--input', 'approval.json',
                                           '--evidence-refs-json', '<inline-json>', '--token', '<redacted>',
                                           '--authorization-json', 'auth.json', '--why', 'text'])

    def test_a_hook_block_on_a_missing_control_root_creates_nothing(self):
        from test_hosts import host_state, attachment
        from control_store_fixtures import legacy_root
        from workflow_lib.store import transact
        from workflow_lib.host_locators import write_locator, write_task_index
        from workflow_lib.host_hook import evaluate
        project = self.base / 'project'
        project.mkdir()
        subprocess.run(['git', 'init', '-q', str(project)], check=True)
        root = legacy_root(project / '.devflow/control')
        transact(root, 0, 'seed', {'kind': 'fixture', 'payload': host_state(str(project))})
        transact(root, 1, 'attach', {'kind': 'domain.host.attach', 'payload': {'request': attachment(str(project), host='claude')}})
        write_locator(project, 'claude', 's1', root, 'b1')
        write_task_index(project, 'claude', 's1', root, ['task'])
        shutil.rmtree(root)
        decision = evaluate(str(project), 's1', 'TaskCompleted', 'task')
        self.assertEqual((decision['status'], decision['reason_code']), ('block', 'CONTROL_ROOT_UNAVAILABLE'))
        self.assertFalse(root.exists(), 'a hook records no stop under a control root that does not exist')

    def run_cli(self, *argv):
        return subprocess.run([sys.executable, '-B', str(ROOT / 'skills/workflow/scripts/run.py'), *argv],
                              capture_output=True, text=True, timeout=60)

    def test_cli_and_hook_stops_are_recorded(self):
        from control_store_fixtures import legacy_root
        from workflow_lib.store import transact
        from workflow_lib.host_locators import write_locator
        from test_hosts import host_state, attachment
        from workflow_lib.host_hook import evaluate
        # A refused CLI command's measurement carries its code, argv and recovery; that row is the stop.
        control = legacy_root(self.base / 'cli-control')
        refused = self.run_cli('run', 'status', '--root', str(control), '--run-id', 'missing-run')
        self.assertEqual(refused.returncode, 2, refused.stdout + refused.stderr)
        printed = json.loads(refused.stdout)
        self.assertTrue((control / 'offload.jsonl').exists())
        row = json.loads((control / 'offload.jsonl').read_text(encoding='utf-8').splitlines()[-1])
        self.assertEqual((row['result'], row['reason_code'], row['run_id'], row['argv'][:2]),
                         ('error', printed['error'], 'missing-run', ['run', 'status']))
        self.assertEqual(row['recovery'], printed.get('recovery', []))
        self.assertTrue(row['ts'])
        self.assertFalse((control / 'stops.jsonl').exists(), 'a refusal changes no file but its measurement')
        report = acceptance_report(control, 'missing-run', approval_limits={})
        self.assertEqual([(s['reason_code'], s['class']) for s in report['stops']], [(printed['error'], 'defect')])
        # A hook block appends a stop with its recovery.
        project = self.base / 'project'
        project.mkdir()
        subprocess.run(['git', 'init', '-q', str(project)], check=True)
        root = legacy_root(project / '.devflow/control')
        transact(root, 0, 'seed', {'kind': 'fixture', 'payload': host_state(str(project))})
        transact(root, 1, 'attach', {'kind': 'domain.host.attach', 'payload': {'request': attachment(str(project), host='claude')}})
        transact(root, 2, 'task', {'kind': 'domain.host.task-bind', 'payload': {'request': {
            'binding_id': 'b1', 'revision': 1, 'task_id': 'task', 'scope': 'item', 'item_id': 'W1', 'token': 't'}}})
        write_locator(project, 'claude', 's1', root, 'b1')
        decision = evaluate(str(project), 's1', 'TaskCompleted', 'task')
        self.assertEqual(decision['status'], 'block')
        self.assertTrue((root / 'stops.jsonl').exists(), 'a hook block records a stop')
        hook_stops = [json.loads(line) for line in (root / 'stops.jsonl').read_text(encoding='utf-8').splitlines()]
        self.assertEqual(len(hook_stops), 1)
        self.assertEqual((hook_stops[0]['source'], hook_stops[0]['reason_code']), ('hook', decision['reason_code']))
        self.assertEqual(hook_stops[0]['recovery'], decision['recovery'])
        self.assertTrue(hook_stops[0]['ts'])
        self.assertEqual((hook_stops[0]['run_id'], hook_stops[0]['binding_id']), ('run', 'b1'))

    def test_a_replayed_blocked_decision_still_names_its_recovery(self):
        import run as devflow_run
        from control_store_fixtures import legacy_root
        control = legacy_root(self.base / 'replay-control')
        blocked = {'status': 'blocked', 'reason_code': 'SPEC_NOT_APPROVED'}
        with mock.patch.object(devflow_run, 'dispatch_command_group', side_effect=devflow_run._OperationReplay(blocked)):
            completed = self.run_in_process('state', 'verify', '--root', str(control))
        self.assertEqual(completed['status'], 'blocked')
        self.assertTrue(completed.get('recovery'), completed)
        self.assertTrue(completed.get('blocker_ids'))

    def run_in_process(self, *argv):
        import io
        import run as devflow_run
        buffer = io.BytesIO()
        out = io.TextIOWrapper(buffer, encoding='utf-8')
        with mock.patch.object(sys, 'stdout', out):
            devflow_run.main(list(argv))
            out.flush()
        return json.loads(buffer.getvalue().decode('utf-8'))



def _rows(path):
    return [json.loads(line) for line in Path(path).read_text(encoding='utf-8').splitlines()]


class FixRound1(unittest.TestCase):
    """The review's findings: stops that vanished (C1, C2, I3), restarts, settings recoveries, approval counts, host commands."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name).resolve()
        self.use_root('control', RUN)
        self.ts = 0

    def use_root(self, name, *runs):
        """Point the recording helpers at a fresh control root whose state holds exactly these runs."""
        self.root = seed_state(self.base / name, *runs)
        return self.root

    def stamp(self):
        self.ts += 1
        return f'2026-11-28T12:{self.ts // 60:02d}:{self.ts % 60:02d}.000000Z'

    def offload(self, argv, result='ok', run_id=RUN, **extra):
        row = {'operation_id': _op(), 'operation': '.'.join(argv[:2]), 'duration_ms': 1, 'result': result,
               'input_bytes': 0, 'output_bytes': 1, 'argv': argv, 'ts': self.stamp(), **extra}
        if run_id:
            row['run_id'] = run_id
        from workflow_lib.telemetry import record_offload
        self.assertTrue(record_offload(self.root, row)['recorded'])
        return row

    def measure(self, argv, result, code):
        """What run.main does after a command: build the parsed namespace and record the measurement."""
        import run as devflow_run
        parsed = devflow_run.build_parser().parse_args(argv)
        parsed.measured_argv = list(argv)
        devflow_run._measure_cli(parsed, result, code, 0.0, 10, 0)

    # -- U1 --------------------------------------------------------------------------------------------------
    def test_a_backend_change_with_the_run_only_in_the_attempt_is_attributed_and_fails_the_report(self):
        error = {'error': 'WORKER_BACKEND_CHANGED', 'attempt': {'run_id': RUN, 'item_id': 'W1'},
                 'recovery': [recovery.command(['run', 'start', '--root', str(self.root), '--run-id', '<new-run-id>'])]}
        self.measure(['host', 'model-run', '--root', str(self.root), '--operation-id', 'native-1', '--file', 'request.json'], error, 'error')
        row = _rows(self.root / 'offload.jsonl')[-1]
        self.assertEqual((row.get('run_id'), row['reason_code']), (RUN, 'WORKER_BACKEND_CHANGED'))
        report = acceptance_report(self.root, RUN, approval_limits={'*': 9})
        self.assertEqual([(s['reason_code'], s['class'], s.get('defect_kind')) for s in report['stops']],
                         [('WORKER_BACKEND_CHANGED', 'defect', 'run-restart')])
        self.assertFalse(passes_once_delivered(report))

    def test_run_attribution_falls_back_to_nested_details_and_the_binding(self):
        import run as devflow_run
        parsed = devflow_run.build_parser().parse_args(['host', 'check', '--root', str(self.root), '--binding-id', 'b1', '--task-id', 't'])
        self.assertEqual(devflow_run._resolve_run_id(parsed, {'error': 'X', 'details': {'a': [{'run_id': 'deep-run'}]}}), 'deep-run')
        self.assertEqual(devflow_run._resolve_run_id(parsed, {'run_id': 'top'}), 'top')
        self.assertIsNone(devflow_run._resolve_run_id(parsed, {'status': 'ok', 'runs': [{'run_id': 'a'}, {'run_id': 'b'}]}))
        from workflow_lib.store import transact
        from control_store_fixtures import legacy_root
        from test_hosts import host_state, attachment
        control = legacy_root(self.base / 'bound')
        transact(control, 0, 'seed', {'kind': 'fixture', 'payload': host_state(str(self.base))})
        transact(control, 1, 'attach', {'kind': 'domain.host.attach', 'payload': {'request': attachment(str(self.base), host='claude')}})
        bound = devflow_run.build_parser().parse_args(['host', 'check', '--root', str(control), '--binding-id', 'b1', '--task-id', 't'])
        self.assertEqual(devflow_run._resolve_run_id(bound, {'status': 'allow'}), 'run')

    def test_a_stop_without_any_run_is_listed_unattributed_and_a_human_one_does_not_fail(self):
        self.offload(['run', 'next', '--root', '/control'], 'error', run_id=None, reason_code='GATE_RUNNER_CHANGED',
                     recovery=[recovery.command(['harden', 'configure', '--root', '/control'])])
        report = acceptance_report(self.root, RUN, approval_limits={'*': 9})
        self.assertEqual([s['reason_code'] for s in report['unattributed']], ['GATE_RUNNER_CHANGED'])
        self.assertFalse(passes_once_delivered(report))
        human_root = seed_state(self.base / 'human', RUN)
        record_stop(human_root, {'source': 'hook', 'reason_code': 'SPEC_NOT_APPROVED', 'recovery': [human('specification-approval', ['spec', 'approve'])]})
        # Task 27a (AH2): a human-decision refusal is an approval only once its decision is recorded afterwards.
        from workflow_lib.telemetry import record_offload
        record_offload(human_root, {'operation_id': 'decision-after', 'operation': 'spec.approve', 'duration_ms': 1, 'result': 'ok',
                                    'input_bytes': 0, 'output_bytes': 1, 'argv': ['spec', 'approve', '--root', '/control'],
                                    'ts': '2999-01-01T00:00:00.000000Z'})
        patch_records(self, [rec('specification-approval', 'h', 'decision-after')])
        report = acceptance_report(human_root, RUN, approval_limits={'*': 9})
        self.assertEqual([s['class'] for s in report['unattributed']], ['human-approval'])
        self.assertTrue(passes_once_delivered(report))

    # -- U2 --------------------------------------------------------------------------------------------------
    def test_a_reused_operation_id_never_drops_a_refusal_or_the_recovering_success(self):
        from workflow_lib.telemetry import record_offload
        base = {'operation_id': 'same', 'operation': 'run.next', 'duration_ms': 1, 'input_bytes': 0, 'output_bytes': 1, 'run_id': RUN}
        for result, code in (('error', 'SPEC_NOT_APPROVED'), ('error', 'GATE_RUNNER_CHANGED'), ('error', 'GATE_RUNNER_CHANGED'),
                             ('ok', None), ('ok', None)):
            record_offload(self.root, {**base, 'result': result, **({'reason_code': code} if code else {})})
        rows = _rows(self.root / 'offload.jsonl')
        self.assertEqual([(r['result'], r.get('reason_code')) for r in rows],
                         [('error', 'SPEC_NOT_APPROVED'), ('error', 'GATE_RUNNER_CHANGED'), ('error', 'GATE_RUNNER_CHANGED'), ('ok', None)])

    def test_a_refusal_then_the_same_operation_id_succeeding_completes_the_recovery(self):
        stop = refusal('SPEC_APPROVAL_STALE')
        stop['recovery'] = [recovery.command(['plan', 'validate', '--root', '/control', '--file', '<plan.json>', '--operation-id', 'plan:1'])]
        argv = ['plan', 'validate', '--root', '/control', '--file', 'plan.json', '--operation-id', 'plan:1']
        self.offload(argv, 'error', operation_id='plan:1', reason_code='SPEC_APPROVAL_STALE', recovery=stop['recovery'], work_item='W1')
        self.offload(argv, 'ok', operation_id='plan:1')
        report = acceptance_report(self.root, RUN, approval_limits={'*': 9})
        self.assertEqual([(s['class']) for s in report['stops']], ['agent-recovered'])
        self.assertTrue(passes_once_delivered(report))

    # -- U4 --------------------------------------------------------------------------------------------------
    def test_starting_a_second_run_without_a_respecification_is_a_restart_defect(self):
        self.use_root('restart', 'old-run', 'new-run')
        self.offload(['run', 'start', '--root', '/control', '--run-id', 'old-run'], run_id='old-run')
        self.offload(['run', 'start', '--root', '/control', '--run-id', 'new-run'], run_id='new-run')
        report = acceptance_report(self.root, 'new-run', approval_limits={'*': 9})
        self.assertEqual([(d['defect_kind'], d['reason_code']) for d in defects_of(report)], [('run-restart', 'RUN_RESTARTED')])
        self.assertFalse(passes_once_delivered(report))
        # The telemetry check is directional: the earlier start is not a restart. Same telemetry, state holding the old run only.
        telemetry = self.root / 'offload.jsonl'
        self.use_root('old-only', 'old-run')
        shutil.copy(telemetry, self.root / 'offload.jsonl')
        self.assertTrue(passes_once_delivered(acceptance_report(self.root, 'old-run', approval_limits={'*': 9})))

    def test_a_restart_after_a_human_specification_approval_is_a_listed_deviation(self):
        self.use_root('respecified', 'old-run', 'new-run')
        self.offload(['run', 'start', '--root', '/control', '--run-id', 'old-run'], run_id='old-run')
        self.offload(['spec', 'approve', '--root', '/control', '--confirm-hash', 'h', '--actor-id', 'p'], run_id=None)
        self.offload(['run', 'start', '--root', '/control', '--run-id', 'new-run'], run_id='new-run')
        report = acceptance_report(self.root, 'new-run', approval_limits={'*': 9})
        self.assertEqual(defects_of(report), [])
        self.assertEqual([d['reason_code'] for d in report['deviations']], ['RUN_RESTARTED'])

    # -- U5 --------------------------------------------------------------------------------------------------
    def test_a_settings_change_recovery_is_cleared_by_the_rerun_succeeding(self):
        stop = refusal('CONTEXT_BUDGET_EXCEEDED', {'required_bytes': 70000, 'max_bytes': 65536, 'limit': 'context.brief_max_bytes', 'source': 'default'})
        rerun = stop['argv']
        self.assertEqual(stop['recovery'][-1]['kind'], 'settings-change')  # task 27h: the run-scoped approval comes first
        self.assertEqual(classify_stop(stop, [call(rerun)])['class'], 'agent-recovered')
        self.assertEqual(classify_stop(stop, [call(rerun, result='error')])['class'], 'defect')
        self.assertEqual(classify_stop(stop, [call(['run', 'status'] + STEPS)])['defect_kind'], 'fixed-limit')
        hard = refusal('HOOK_OUTPUT_OVERFLOW', {'limit': 'hook.wire_max_bytes', 'measured': 9000, 'source': 'hard-bound'})
        self.assertEqual(classify_stop(hard, [call(hard['argv'])])['defect_kind'], 'fixed-limit')

    # -- U6 --------------------------------------------------------------------------------------------------
    def test_repeated_refusals_before_one_decision_count_as_one_approval_and_run_level_ones_count_under_run(self):
        spec = {'recovery': [human('specification-approval', ['spec', 'approve', '--root', '/control'])]}
        for _ in range(3):
            self.offload(['run', 'next', '--root', '/control'], 'error', reason_code='SPEC_NOT_APPROVED', work_item='W1', **spec)
        first = self.offload(['spec', 'approve', '--root', '/control', '--confirm-hash', 'h', '--actor-id', 'p'], run_id=None)
        self.offload(['run', 'next', '--root', '/control'], 'error', reason_code='SPEC_APPROVAL_STALE', work_item='W1', **spec)
        second = self.offload(['spec', 'approve', '--root', '/control', '--confirm-hash', 'h2', '--actor-id', 'p'], run_id=None)
        records = [rec('specification-approval', 'h', first['operation_id'], seq=1), rec('specification-approval', 'h2', second['operation_id'], seq=2)]
        patch_records(self, records)
        report = acceptance_report(self.root, RUN, approval_limits={'(run)': 2})
        self.assertEqual(report['human_approvals_per_item'], {'(run)': 2})
        # AI1: the four refusals are resolved by the records, never counted; the two records are the approvals.
        self.assertEqual([s.get('counted', True) for s in report['stops'] if s.get('evidence') != 'derived-from-record'], [False] * 4)
        self.assertEqual(defects_of(report), [])
        self.assertTrue(passes_once_delivered(report))
        protected = {'recovery': [human('protected-change-approval', ['run', 'approve', '--root', '/control'])]}
        self.offload(['run', 'next', '--root', '/control'], 'error', reason_code='PROTECTED_CHANGE_BLOCKED', work_item='W2', **protected)
        third = self.offload(['run', 'approve', '--root', '/control', '--run-id', RUN])
        patch_records(self, records + [rec('protected-change-approval', 'obs-hash', third['operation_id'], item='W2', seq=3)])
        self.assertEqual(acceptance_report(self.root, RUN, approval_limits={'(run)': 2})['human_approvals_per_item'], {'(run)': 2, 'W2': 1})

    # -- U7 --------------------------------------------------------------------------------------------------
    def test_host_attach_is_measured_and_a_block_status_is_never_a_success(self):
        argv = ['host', 'attach', '--root', str(self.root), '--file', 'attachment.json', '--loaded-release', 'r', '--operation-id', 'a1']
        self.measure(argv, {'binding_id': 'b1', 'run_id': RUN, 'status': 'attached'}, 'ok')
        rows = _rows(self.root / 'offload.jsonl')
        self.assertEqual((rows[-1]['run_id'], rows[-1]['argv'][:2], rows[-1]['result']), (RUN, ['host', 'attach'], 'ok'))
        self.measure(['host', 'check', '--root', str(self.root), '--binding-id', 'b1', '--task-id', 't'],
                     {'status': 'block', 'reason_code': 'BINDING_DETACHED', 'run_id': RUN}, 'ok')
        last = _rows(self.root / 'offload.jsonl')[-1]
        self.assertEqual(last['reason_code'], 'BINDING_DETACHED')
        stop = refusal('BINDING_DETACHED', {})
        stop['recovery'] = [recovery.command(['host', 'check', '--root', '/control', '--binding-id', 'b1', '--task-id', 't'])]
        self.assertEqual(classify_stop(stop, [last])['class'], 'defect')

    # -- U3 --------------------------------------------------------------------------------------------------
    def attach_project(self):
        from control_store_fixtures import legacy_root
        from workflow_lib.store import transact
        from workflow_lib.host_locators import write_locator
        from test_hosts import host_state, attachment
        project = self.base / 'project'
        project.mkdir()
        subprocess.run(['git', 'init', '-q', str(project)], check=True)
        root = legacy_root(project / '.devflow/control')
        transact(root, 0, 'seed', {'kind': 'fixture', 'payload': host_state(str(project))})
        transact(root, 1, 'attach', {'kind': 'domain.host.attach', 'payload': {'request': attachment(str(project), host='claude')}})
        write_locator(project, 'claude', 's1', root, 'b1')
        return project, root

    def test_an_adapter_side_block_is_recorded_when_a_control_root_resolves(self):
        project, root = self.attach_project()
        payload = json.dumps({'hook_event_name': 'TaskCompleted', 'session_id': 's1', 'cwd': str(project), 'task_id': 'task',
                              'task_subject': 'x' * 70000})
        completed = subprocess.run([sys.executable, '-B', str(ROOT / 'adapters/claude-code/hook.py')], input=payload, text=True,
                                   capture_output=True, timeout=30)
        self.assertEqual(completed.returncode, 2, completed.stderr)
        self.assertTrue((root / 'stops.jsonl').exists(), 'the adapter records its own block')
        rows = _rows(root / 'stops.jsonl')
        self.assertEqual([(r['source'], r['reason_code']) for r in rows], [('hook', 'HOOK_INPUT_OVER_LIMIT')])
        self.assertTrue(rows[0]['recovery'])
        # With no resolvable root nothing is created.
        bare = self.base / 'bare'
        bare.mkdir()
        payload = json.dumps({'hook_event_name': 'TaskCompleted', 'session_id': 's9', 'cwd': str(bare), 'task_id': 'task',
                              'task_subject': 'x' * 70000})
        subprocess.run([sys.executable, '-B', str(ROOT / 'adapters/claude-code/hook.py')], input=payload, text=True,
                       capture_output=True, timeout=30)
        self.assertFalse((bare / '.devflow').exists())

    def test_hook_evaluate_failures_are_recorded_and_create_no_root(self):
        from commands import host as host_commands
        from workflow_lib.store import WorkflowError
        from workflow_lib import host_hook
        project, root = self.attach_project()
        args = mock.Mock(host_command='hook-evaluate', project_dir=str(project), session_id='s1', event='TaskCompleted', task_id='task')
        with mock.patch.object(host_hook, 'evaluate', side_effect=RuntimeError('boom')):
            decision = host_commands._dispatch(args)
        self.assertEqual(decision['reason_code'], 'HOOK_INTERNAL_ERROR')
        with mock.patch.object(host_hook, 'evaluate', side_effect=WorkflowError('HOOK_REFERENCE_INVALID', 'bad')):
            with self.assertRaises(WorkflowError):
                host_commands._dispatch(args)
        self.assertEqual([r['reason_code'] for r in _rows(root / 'stops.jsonl')], ['HOOK_INTERNAL_ERROR', 'HOOK_REFERENCE_INVALID'])
        shutil.rmtree(root)
        with mock.patch.object(host_hook, 'evaluate', side_effect=RuntimeError('boom')):
            host_commands._dispatch(args)
        self.assertFalse(root.exists())

    # -- minors ----------------------------------------------------------------------------------------------
    def test_minor_findings(self):
        # An invalid approval is a human stop for both kinds; the limit bypass does not cover other kinds or codes.
        for kind, decision in (('limit-override', 'limit-override-approval'), ('amend-item', 'amend-item-approval')):
            stop = {'run_id': RUN, 'reason_code': 'HUMAN_APPROVAL_INVALID', 'approval_kind': kind, 'result': 'error',
                    'recovery': [human(decision, ['run', 'approve'] + STEPS, inputs={'--input': {'kind': kind}})]}
            self.assertEqual(classify_stop(stop, []).get('decision'), decision)
        other = {'run_id': RUN, 'reason_code': 'SPEC_NOT_APPROVED', 'result': 'error',
                 'recovery': [human('amend-item-approval', ['run', 'approve'] + STEPS, inputs={'--input': {'kind': 'amend-item'}})]}
        self.assertEqual(classify_stop(other, [])['class'], 'defect')
        # review authorize-model is an agent step for a repair, so it never counts as a human decision between steps.
        stop = chained()
        between = [call(ABANDON), call(['review', 'authorize-model'] + STEPS), call(RETRY)]
        self.assertEqual(classify_stop(stop, between)['class'], 'agent-recovered')
        between = [call(ABANDON), call(['build', 'test-change', 'approve', '--root', '/control', '--run-id', RUN]), call(RETRY)]
        self.assertEqual(classify_stop(stop, between)['class'], 'defect')
        # AL1: a failed build verify between the steps does not undo the named command's later success.
        between = [call(ABANDON), call(['build', 'verify', '--root', '/control'], result='error'), call(RETRY)]
        self.assertEqual(classify_stop(stop, between)['class'], 'agent-recovered')
        # --flag=value spellings are scanned too.
        self.assertEqual(safe_argv(['x', '--token=abc', '--evidence-refs-json=["a"]', '--input=a.json']),
                         ['x', '--token=<redacted>', '--evidence-refs-json=<inline-json>', '--input=a.json'])
        # A refused measurement never creates a control root.
        gone = self.base / 'missing-root'
        self.measure(['host', 'status', '--root', str(gone), '--host', 'claude', '--session-id', 's'], {'error': 'X'}, 'error')
        self.assertFalse(gone.exists())


class FixRound2(FixRound1):
    """V1-V4. Inherits the helpers only; the round-1 tests are collected once, from FixRound1."""

    for _name in [n for n in dir(FixRound1) if n.startswith('test_')]:
        locals()[_name] = None
    del _name

    def test_an_unattributed_stop_fails_the_report_even_when_it_looks_recovered(self):
        stop = chained()
        self.offload(stop['argv'], 'error', run_id=None, reason_code='ATTEMPT_ACTIVE', recovery=stop['recovery'])
        self.offload(ABANDON, run_id=None)
        self.offload(RETRY, run_id=None)
        report = acceptance_report(self.root, RUN, approval_limits={'*': 9})
        self.assertEqual([(s['reason_code'], s['class']) for s in report['unattributed']], [('ATTEMPT_ACTIVE', 'agent-recovered')])
        self.assertEqual([d['reason_code'] for d in defects_of(report)], ['ATTEMPT_ACTIVE'])
        self.assertFalse(passes_once_delivered(report))

    def finding_stop(self, finding):
        entry = human('external-finding-decision', ['enforcement', 'finding-disposition', '--root', '/control'])
        self.offload(['repair', 'next', '--root', '/control', '--run-id', RUN], 'ok', reason_code='EXTERNAL_FINDING_HUMAN_DECISION',
                     recovery=[entry], work_item='W1', subject={'finding_ids': [finding]})

    def test_distinct_findings_in_one_item_count_separately_and_repeats_collapse(self):
        self.finding_stop('f1')
        self.finding_stop('f1')
        self.finding_stop('f2')
        one = self.offload(['enforcement', 'finding-disposition', '--root', '/control'])
        two = self.offload(['enforcement', 'finding-disposition', '--root', '/control'])
        patch_records(self, [rec('external-finding-decision', 'f1', one['operation_id'], item='W1', seq=1),
                             rec('external-finding-decision', 'f2', two['operation_id'], item='W1', seq=2)])
        report = acceptance_report(self.root, RUN, approval_limits={'W1': 2})
        self.assertEqual(report['human_approvals_per_item'], {'W1': 2})
        self.assertEqual(defects_of(report), [])

    def test_the_subject_is_read_from_the_refusal_and_its_command(self):
        from workflow_lib.stop_taxonomy import stop_subject
        self.assertEqual(stop_subject({'error': 'X', 'details': {'finding_ids': ['a']}}, ['run', 'next']), {'finding_ids': ['a']})
        self.assertEqual(stop_subject({'error': 'X'}, ['run', 'waive-finding', '--finding-id', 'f7', '--root', '/c']), {'finding-id': 'f7'})
        self.assertEqual(stop_subject({'error': 'X'}, ['run', 'next']), {})

    def test_a_run_in_state_but_not_in_telemetry_still_triggers_a_restart(self):
        control = seed_state(self.base / 'stateful', 'old-run', 'new-run')
        report = acceptance_report(control, 'new-run', approval_limits={'*': 9})
        self.assertEqual([(d['defect_kind'], d['reason_code']) for d in defects_of(report)], [('run-restart', 'RUN_RESTARTED')])
        self.assertFalse(passes_once_delivered(report))

    def test_repeated_successes_stay_deduplicated_and_usage_rows_gain_only_attribution_fields(self):
        from workflow_lib.telemetry import record_offload
        row = {'operation_id': 'same-ok', 'operation': 'context.set', 'duration_ms': 1, 'result': 'ok', 'input_bytes': 3, 'output_bytes': 4}
        for _ in range(2):
            record_offload(self.root, row)
        written = _rows(self.root / 'offload.jsonl')
        self.assertEqual(written, [row])

    def test_a_budget_refusal_recovered_through_a_used_limit_override_is_a_human_approval(self):
        entry = human('limit-override-approval', ['run', 'approve', '--root', '/control', '--run-id', RUN, '--input', '<approval.json>'],
                      inputs={'--input': {'kind': 'limit-override', 'subject': {'limit': 'context.brief_max_bytes'}}})
        stop = {'run_id': RUN, 'reason_code': 'CONTEXT_BUDGET_EXCEEDED', 'result': 'error', 'recovery': [entry]}
        self.assertEqual(classify_stop(stop, []), {'class': 'human-approval', 'decision': 'limit-override-approval',
                                                   'reason_code': 'CONTEXT_BUDGET_EXCEEDED'})


class FixRound3(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name).resolve()

    def state_root(self, runs):
        return seed_state(self.base / 'state', *runs)

    def test_an_unreadable_state_or_an_absent_run_fails_the_report(self):
        control = self.state_root(['only-run'])
        self.assertTrue(passes_once_delivered(acceptance_report(control, 'only-run', approval_limits={'*': 9})))
        absent = acceptance_report(control, 'other-run', approval_limits={'*': 9})
        self.assertEqual([(d['defect_kind'], d.get('detail')) for d in defects_of(absent)], [('run-restart', 'run-absent')])
        self.assertFalse(passes_once_delivered(absent))
        for event in (control / 'events').glob('*.json'):
            event.write_text('{not json', encoding='utf-8')
        broken = acceptance_report(control, 'only-run', approval_limits={'*': 9})
        self.assertEqual([(d['defect_kind'], d.get('detail')) for d in defects_of(broken)], [('run-restart', 'state-unreadable')])
        self.assertFalse(passes_once_delivered(broken))

    def test_a_run_level_decision_counts_once_with_or_without_item(self):
        from workflow_lib.telemetry import record_offload
        root = seed_state(self.base / 'telemetry', RUN)
        spec = [human('specification-approval', ['spec', 'approve', '--root', '/control'])]
        for n, extra in enumerate((['--item', 'W1'], [])):
            argv = ['run', 'next', '--root', '/control', '--run-id', RUN] + extra
            from workflow_lib.stop_taxonomy import stop_subject
            record_offload(root, {'operation_id': f'o{n}', 'operation': 'run.next', 'duration_ms': 1, 'result': 'error', 'input_bytes': 0,
                                  'output_bytes': 1, 'run_id': RUN, 'argv': argv, 'reason_code': 'SPEC_NOT_APPROVED', 'recovery': spec,
                                  'subject': stop_subject({'error': 'SPEC_NOT_APPROVED'}, argv), 'ts': f'2026-11-28T14:00:0{n}.000000Z'})
        record_offload(root, {'operation_id': 'decision', 'operation': 'spec.approve', 'duration_ms': 1, 'result': 'ok', 'input_bytes': 0,
                              'output_bytes': 1, 'argv': ['spec', 'approve', '--root', '/control'], 'ts': '2026-11-28T14:00:09.000000Z'})
        patch_records(self, [rec('specification-approval', 'h', 'decision')])
        report = acceptance_report(root, RUN, approval_limits={'(run)': 1})
        self.assertEqual(report['human_approvals_per_item'], {'(run)': 1})
        self.assertTrue(passes_once_delivered(report))

    def test_the_subject_keeps_only_scalar_ids_and_never_reads_recovery(self):
        from workflow_lib.stop_taxonomy import stop_subject
        result = {'error': 'X', 'finding_ids': ['f1', {'why': 'free text'}, 'a long free text value', 7, ['nested']],
                  'recovery': [{'inputs': {'limit': 'secret-looking limit text', 'finding_id': 'from-recovery'}}]}
        self.assertEqual(stop_subject(result, []), {'finding_ids': ['f1', 7]})


class DeliveryApproval(unittest.TestCase):
    """U8: the report derives delivery approvals from the run's successful delivery record; delivery itself is unchanged."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = seed_state(Path(self.temp.name), RUN)
        self.n = 0

    def row(self, argv, result='ok', **extra):
        from workflow_lib.telemetry import record_offload
        self.n += 1
        record_offload(self.root, {'operation_id': f'd{self.n}', 'operation': '.'.join(argv[:2]), 'duration_ms': 1, 'result': result,
                                   'input_bytes': 0, 'output_bytes': 1, 'run_id': RUN, 'argv': argv,
                                   'ts': f'2026-11-28T13:00:{self.n:02d}.000000Z', **extra})

    def report(self):
        return acceptance_report(self.root, RUN, approval_limits={'(run)': 1})

    RECORD = ['delivery', 'record', '--root', '/control', '--run-id', RUN, '--manifest-file', 'm.json', '--actual-result-file', 'r.json']
    COMPLETE = ['pr', 'complete', '--root', '/control', '--run-id', RUN]

    def test_one_delivery_record_is_exactly_one_derived_delivery_approval(self):
        self.row(self.RECORD)
        report = self.report()
        self.assertEqual(report['human_approvals_per_item'], {'(run)': 1})
        self.assertEqual([(s['reason_code'], s['class'], s['decision'], s['evidence']) for s in report['stops']],
                         [('DELIVERY_CONFIRMATION', 'human-approval', 'delivery-approval', 'derived-from-delivery-record')])
        self.assertEqual(defects_of(report), [])
        self.assertTrue(passes_once_delivered(report))
        self.assertTrue(any('person chose the delivery outcome' in note for note in report['notes']))

    def test_a_refused_delivery_record_gives_no_approval(self):
        self.row(self.RECORD, 'error', reason_code='DELIVERY_GATE_CLOSED', recovery=[])
        report = self.report()
        self.assertEqual(report['human_approvals_per_item'], {})
        self.assertEqual([s['reason_code'] for s in report['stops']], ['DELIVERY_GATE_CLOSED'])

    def test_pr_complete_after_delivery_record_is_not_double_counted(self):
        self.row(self.RECORD)
        self.row(self.COMPLETE)
        self.assertEqual(self.report()['human_approvals_per_item'], {'(run)': 1})
        self.root = seed_state(self.root / 'second', RUN)
        self.row(self.COMPLETE)
        self.assertEqual(self.report()['human_approvals_per_item'], {'(run)': 1})


class ApprovalMatching(unittest.TestCase):
    """AI1 (task 27a round 2): approvals are the journal's decision records, counted once under their own item. A human refusal is
    resolved only by a later record of its own kind and a compatible subject; an unrelated command never resolves it."""

    def make(self, questions=None):
        from control_store_fixtures import legacy_root
        from workflow_lib.store import transact
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = legacy_root(Path(temp.name))
        run = {'id': RUN, 'status': 'active', **({'clarifications': questions} if questions else {})}
        transact(root, 0, 'seed', {'kind': 'fixture', 'payload': {'runs': {RUN: run}}})
        self.clock = 0
        return root

    def row(self, root, argv, result='ok', run_id=RUN, op=None, **extra):
        """A telemetry row one minute after the previous one; its operation id is what a journal record is timed by."""
        from workflow_lib.telemetry import record_offload
        self.clock += 1
        op = op or f'm{self.clock:03d}'
        entry = {'operation_id': op, 'operation': '.'.join(argv[:2]), 'duration_ms': 1, 'result': result, 'input_bytes': 0,
                 'output_bytes': 1, 'argv': argv, 'ts': f'2026-11-28T14:{self.clock:02d}:00.000000Z', **extra}
        if run_id:
            entry['run_id'] = run_id
        self.assertTrue(record_offload(root, entry)['recorded'])
        return op

    def refuse(self, root, code, argv, details=None, work_item=None, subject=None, **kw):
        stop = refusal(code, details or {}, argv=argv)
        extra = {'subject': subject} if subject else {}
        return self.row(root, argv, 'error', reason_code=code, recovery=stop['recovery'], work_item=work_item, **extra, **kw)

    def report(self, root, records, limits=None):
        patch_records(self, records)
        return acceptance_report(root, RUN, approval_limits=limits if limits is not None else {'(run)': 9, '*': 9})

    def test_the_catalog_names_the_decision_for_each_refusal(self):
        for code, decision in (('PROTECTION_INVENTORY_BLOCKED', 'protection-inventory-approval'),
                               ('EFFECT_BLOCKED', 'effect-limits-approval')):
            details = {'reason': 'EFFECT_LIMITS_MISSING'} if code == 'EFFECT_BLOCKED' else {}
            entries = refusal(code, details)['recovery']
            self.assertEqual([e['decision'] for e in entries if e['kind'] == 'human-decision'], [decision], code)
        self.assertEqual([e['kind'] for e in refusal('EFFECT_BLOCKED', {})['recovery']], ['command'])

    def test_a_code_alone_is_never_a_human_approval(self):
        stop = {'run_id': RUN, 'reason_code': 'PROTECTION_INVENTORY_BLOCKED', 'result': 'error', 'source': 'hook', 'recovery': []}
        self.assertEqual(classify_stop(stop, [])['class'], 'defect')
        self.assertEqual(classify_stop({**stop, 'recovery': [recovery.command(['run', 'status'] + STEPS)]}, [])['class'], 'defect')

    # -- C2 ------------------------------------------------------------------------------------------------
    def test_an_unrelated_later_human_command_does_not_resolve_a_refusal(self):
        root = self.make()
        self.refuse(root, 'PROTECTED_CHANGE_BLOCKED', ['run', 'next', '--root', '/control', '--run-id', RUN], work_item='W1')
        self.row(root, ['enforcement', 'answer', '--root', '/control', '--input', 'answer.json', '--operation-id', 'ans'], run_id=None)
        report = self.report(root, [])
        self.assertFalse(passes_once_delivered(report), report)
        self.assertEqual([d['defect_kind'] for d in defects_of(report)], ['late-prerequisite'])
        self.assertEqual(report['human_approvals_per_item'], {})

    # -- I1 ------------------------------------------------------------------------------------------------
    def test_an_earlier_record_does_not_resolve_a_later_refusal(self):
        root = self.make()
        spec = self.row(root, ['spec', 'approve', '--root', '/control', '--confirm-hash', 'h', '--actor-id', 'p'], run_id=None)
        self.refuse(root, 'SPEC_NOT_APPROVED', ['run', 'next', '--root', '/control', '--run-id', RUN])
        report = self.report(root, [rec('specification-approval', 'h', spec)])
        self.assertFalse(passes_once_delivered(report), report)
        self.assertEqual([d['defect_kind'] for d in defects_of(report)], ['late-prerequisite'])
        self.assertEqual(report['human_approvals_per_item'], {'(run)': 1})  # the record itself still counts

    def test_a_stale_specification_refusal_is_resolved_only_by_the_new_approval(self):
        root = self.make()
        first = self.row(root, ['spec', 'approve', '--root', '/control', '--confirm-hash', 'h1', '--actor-id', 'p'], run_id=None)
        self.refuse(root, 'SPEC_APPROVAL_STALE', ['run', 'next', '--root', '/control', '--run-id', RUN])
        records = [rec('specification-approval', 'h1', first, seq=1)]
        self.assertEqual([d['defect_kind'] for d in defects_of(self.report(root, records))], ['late-prerequisite'])
        second = self.row(root, ['spec', 'approve', '--root', '/control', '--confirm-hash', 'h2', '--actor-id', 'p'], run_id=None)
        report = self.report(root, records + [rec('specification-approval', 'h2', second, seq=2)])
        self.assertEqual((defects_of(report), report['human_approvals_per_item']), ([], {'(run)': 2}))

    def test_a_reviewer_authorization_refusal_after_the_record_is_a_defect(self):
        root = self.make()
        auth = self.row(root, ['review', 'authorize-model', '--root', '/control', '--run-id', RUN], run_id=RUN)
        self.refuse(root, 'REVIEW_AUTHORIZATION_BLOCKED', ['review', 'dispatch', '--root', '/control', '--run-id', RUN])
        report = self.report(root, [rec('reviewer-authorization', 'a1', auth)])
        self.assertFalse(passes_once_delivered(report))
        self.assertEqual(report['human_approvals_per_item'], {'(run)': 1})  # the record counts once; the refusal counts nothing
        self.assertEqual([s['class'] for s in report['stops'] if s.get('evidence') != 'derived-from-record'], ['defect'])

    # -- I2 / M2 ---------------------------------------------------------------------------------------------
    def test_a_waiver_refusal_and_a_proactive_waiver_count_under_their_own_items(self):
        root = self.make()
        proactive = self.row(root, ['run', 'waive-finding', '--root', '/control', '--run-id', RUN, '--finding-id', 'F2'])
        self.refuse(root, 'WAIVER_PROVENANCE_REQUIRED', ['run', 'waive-finding', '--root', '/control', '--run-id', RUN, '--finding-id', 'F1'],
                    work_item='W1', subject={'finding-id': 'F1'})
        waived = self.row(root, ['run', 'waive-finding', '--root', '/control', '--run-id', RUN, '--finding-id', 'F1'])
        report = self.report(root, [rec('waiver-provenance', 'F2', proactive, item='W2', seq=1), rec('waiver-provenance', 'F1', waived, item='W1', seq=2)],
                             {'W1': 1, 'W2': 1})
        self.assertEqual(report['human_approvals_per_item'], {'W1': 1, 'W2': 1})
        self.assertEqual(defects_of(report), [])
        self.assertTrue(passes_once_delivered(report), report)

    def test_a_record_for_another_subject_does_not_resolve_a_refusal(self):
        root = self.make()
        self.refuse(root, 'WAIVER_PROVENANCE_REQUIRED', ['run', 'waive-finding', '--root', '/control', '--run-id', RUN, '--finding-id', 'F1'],
                    work_item='W1', subject={'finding-id': 'F1'})
        other = self.row(root, ['run', 'waive-finding', '--root', '/control', '--run-id', RUN, '--finding-id', 'F2'])
        report = self.report(root, [rec('waiver-provenance', 'F2', other, item='W1')])
        self.assertFalse(passes_once_delivered(report), report)
        self.assertEqual(report['human_approvals_per_item'], {'W1': 1})

    def test_two_effect_limit_configurations_are_two_decisions(self):
        root = self.make()
        a = self.row(root, ['enforcement', 'configure-effects', '--root', '/control', '--input', 'a.json', '--operation-id', 'e1'], run_id=None, op='e1')
        b = self.row(root, ['enforcement', 'configure-effects', '--root', '/control', '--input', 'b.json', '--operation-id', 'e2'], run_id=None, op='e2')
        report = self.report(root, [rec('effect-limits-approval', RUN, a, seq=1), rec('effect-limits-approval', RUN, b, seq=2)], {'(run)': 2})
        self.assertEqual(report['human_approvals_per_item'], {'(run)': 2})
        self.assertTrue(passes_once_delivered(report))
        self.assertIn('1, plus one for each later change',
                      (ROOT / 'docs/releases/v0.3.21.md').read_text(encoding='utf-8'))

    # -- AH2 (b) ---------------------------------------------------------------------------------------------
    DISPATCH = ['review', 'dispatch', '--root', '/control', '--run-id', RUN, '--input', 'dispatch.json', '--operation-id', 'd1']

    def test_a_limit_refusal_cleared_by_the_same_dispatch_is_agent_recovered_whatever_ran_between(self):
        root = self.make()
        self.refuse(root, 'LIMIT_ABOVE_EFFECTIVE', self.DISPATCH, {'limit': 'context.brief_max_bytes', 'measured': 262144,
                                                                  'effective': 65536, 'source': 'default'})
        self.row(root, ['enforcement', 'answer', '--root', '/control', '--input', 'answer.json', '--operation-id', 'ans'], run_id=None)
        self.row(root, [*self.DISPATCH[:-1], 'd2'])
        report = self.report(root, [])
        self.assertEqual(report['human_approvals_per_item'], {})
        self.assertEqual([s['class'] for s in report['stops']], ['agent-recovered'])
        self.assertTrue(passes_once_delivered(report), report)

    def test_a_limit_refusal_then_its_override_is_resolved_by_the_record(self):
        root = self.make()
        self.refuse(root, 'LIMIT_ABOVE_EFFECTIVE', self.DISPATCH, {'limit': 'context.brief_max_bytes', 'measured': 262144,
                                                                  'effective': 65536, 'source': 'default'},
                    subject={'limit': 'context.brief_max_bytes'})
        approved = self.row(root, ['run', 'approve', '--root', '/control', '--run-id', RUN, '--input', 'approval.json', '--operation-id', 'a1'])
        report = self.report(root, [rec('limit-override-approval', 'context.brief_max_bytes', approved)], {'(run)': 1})
        self.assertEqual((defects_of(report), report['human_approvals_per_item']), ([], {'(run)': 1}))
        refused = [s for s in report['stops'] if s.get('evidence') != 'derived-from-record']
        self.assertEqual([(s['class'], s['decision'], s['resolved_by'], s['counted']) for s in refused],
                         [('human-approval', 'limit-override-approval', approved, False)])

    # -- live shapes -----------------------------------------------------------------------------------------
    PROTECT = ['enforcement', 'protect-inventory', '--root', '/control', '--input', 'inventory.json', '--operation-id', 'inv']

    def test_the_live_four_approvals_are_all_counted(self):
        root = self.make()
        ops = [self.row(root, ['x', 'y'], run_id=None) for _ in range(4)]
        kinds = ['document-approval', 'specification-approval', 'protection-inventory-approval', 'reviewer-authorization']
        report = self.report(root, [rec(kind, f's{n}', op, seq=n) for n, (kind, op) in enumerate(zip(kinds, ops))], {'(run)': 4})
        self.assertEqual(sorted(s['decision'] for s in report['stops']), sorted(kinds))
        self.assertEqual(report['human_approvals_per_item'], {'(run)': 4})
        self.assertTrue(passes_once_delivered(report))

    def test_an_unattributed_inventory_refusal_then_its_record_counts_once(self):
        root = self.make()
        self.refuse(root, 'PROTECTION_INVENTORY_BLOCKED', self.PROTECT, run_id=None)  # an enforcement row has no run id
        done = self.row(root, self.PROTECT, run_id=None, op='inv')
        report = self.report(root, [rec('protection-inventory-approval', 'repo-1', done)], {'(run)': 1})
        self.assertEqual((defects_of(report), report['human_approvals_per_item']), ([], {'(run)': 1}))
        self.assertTrue(passes_once_delivered(report), report)

    def test_unresolved_inventory_refusals_fail_the_report(self):
        root = self.make()
        self.refuse(root, 'PROTECTION_INVENTORY_BLOCKED', self.PROTECT, run_id=None)
        self.assertEqual([d['defect_kind'] for d in defects_of(self.report(root, []))], ['late-prerequisite'])
        reprotected = self.make()
        done = self.row(reprotected, self.PROTECT, run_id=None, op='inv')
        self.refuse(reprotected, 'PROTECTION_INVENTORY_BLOCKED', self.PROTECT, run_id=None)  # refused after the record: nothing follows
        report = self.report(reprotected, [rec('protection-inventory-approval', 'repo-1', done)])
        self.assertFalse(passes_once_delivered(report))
        self.assertEqual(report['human_approvals_per_item'], {'(run)': 1})  # the one record; the refused re-protect adds none

    def test_a_dispatch_before_the_authorization_is_resolved_by_it(self):
        from workflow_lib.recovery import attach
        root = self.make()
        entries = attach('REVIEW_AUTHORIZATION_BLOCKED', {'run_id': RUN}, {'root': '/control', 'run_id': RUN})['recovery']
        self.row(root, self.DISPATCH, 'ok', run_id=RUN, reason_code='NO_VALIDATED_PERMITTED_MODEL', recovery=entries)
        authorized = self.row(root, ['review', 'authorize-model', '--root', '/control', '--run-id', RUN, '--input', 'a.json', '--operation-id', 'au'])
        self.row(root, [*self.DISPATCH[:-1], 'd2'])
        report = self.report(root, [rec('reviewer-authorization', 'proposal-1', authorized)], {'(run)': 1})
        self.assertEqual((defects_of(report), report['human_approvals_per_item']), ([], {'(run)': 1}))
        self.assertEqual([s['class'] for s in report['stops']][:1], ['human-approval'])

    def test_a_hook_stop_with_only_the_code_is_a_defect(self):
        root = self.make()
        from workflow_lib.stop_taxonomy import record_stop
        record_stop(root, {'source': 'hook', 'run_id': RUN, 'reason_code': 'PROTECTION_INVENTORY_BLOCKED', 'recovery': [],
                           'result': 'error', 'operation_id': 'hook-1', 'ts': '2026-11-28T15:00:00.000000Z'})
        later = self.row(root, self.PROTECT, run_id=None, op='inv')
        report = self.report(root, [rec('protection-inventory-approval', 'repo-1', later)])
        self.assertEqual([d['defect_kind'] for d in defects_of(report)], ['hook-deadlock'])
        self.assertEqual(report['human_approvals_per_item'], {'(run)': 1})

    def test_a_record_with_no_timed_command_cannot_resolve_a_refusal(self):
        root = self.make()
        self.refuse(root, 'SPEC_NOT_APPROVED', ['run', 'next', '--root', '/control', '--run-id', RUN])
        report = self.report(root, [rec('specification-approval', 'h', 'no-such-row')])
        self.assertFalse(passes_once_delivered(report))
        self.assertEqual(report['human_approvals_per_item'], {'(run)': 1})

    # -- questions -------------------------------------------------------------------------------------------
    def test_a_question_refusal_then_its_answer_counts_once_under_the_item(self):
        from workflow_lib.prerequisite_recovery import decorate
        root = self.make()
        argv = ['review', 'prerequisites', '--root', '/control', '--run-id', RUN, '--input', 'scope.json']
        entries = decorate({'status': 'block', 'reason_codes': ['BUSINESS_CLARIFICATION_REQUIRED'], 'questions': [{'id': 'q1', 'version': 1}],
                            'missing_checks': []}, '/control', RUN)['recovery']
        self.row(root, argv, 'ok', reason_code='BUSINESS_CLARIFICATION_REQUIRED', recovery=entries, work_item='W1')
        answer = self.row(root, ['enforcement', 'answer', '--root', '/control', '--input', 'answer.json', '--operation-id', 'ans'], run_id=None)
        report = self.report(root, [rec('reviewer-question-answer', 'q1', answer, item='W1')], {'W1': 1})
        self.assertEqual((defects_of(report), report['human_approvals_per_item']), ([], {'W1': 1}))

    def test_an_unanswered_question_in_a_delivered_run_is_a_defect(self):
        root = self.make({'q1': {'status': 'pending', 'scope': ['W1'], 'version': 1}})
        self.assertTrue(passes_once_delivered(self.report(root, [])), 'nothing is delivered yet')
        self.row(root, ['delivery', 'record', '--root', '/control', '--run-id', RUN, '--manifest-file', 'm.json', '--actual-result-file', 'r.json'])
        report = self.report(root, [], {'(run)': 1})
        self.assertEqual([d['question_id'] for d in defects_of(report)], ['q1'])

    def test_the_decisions_are_registered(self):
        from workflow_lib.stop_taxonomy import EXTRA_APPROVALS, RUN_LEVEL
        self.assertEqual(EXTRA_APPROVALS['protection-inventory-approval'], frozenset({'PROTECTION_INVENTORY_BLOCKED', 'PROTECTION_INVENTORY_REQUIRED'}))
        self.assertEqual(EXTRA_APPROVALS['effect-limits-approval'], frozenset({'EFFECT_BLOCKED'}))
        self.assertIn('NO_VALIDATED_PERMITTED_MODEL', EXTRA_APPROVALS['reviewer-authorization'])
        self.assertTrue({'protection-inventory-approval', 'effect-limits-approval'} <= RUN_LEVEL)
        self.assertEqual(len(HUMAN_APPROVALS), 10)


class JournalRecordExtraction(unittest.TestCase):
    """`journal_records` reads real journal events, in order, and lists only validly authorized decisions."""
    HUMAN = {'actor_id': 'wayne', 'provenance': {'kind': 'user-message', 'ref': 'm1'}}

    def root(self, run):
        from control_store_fixtures import legacy_root
        from workflow_lib.store import transact
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = legacy_root(Path(temp.name))
        transact(root, 0, 'seed', {'kind': 'fixture', 'payload': {'runs': {RUN: run}}})
        return root

    def commit(self, root, op, event):
        from workflow_lib.store import read_state, transact
        transact(root, read_state(root)['version'], op, event)

    def test_real_events_become_ordered_records_with_their_own_item_and_subject(self):
        from workflow_lib.stop_taxonomy import journal_records
        enforced = {'protocol': 'devflow.python-enforcement/v1', 'policy_version': 1}
        root = self.root({'id': RUN, 'status': 'active', 'enforcement': enforced})
        self.commit(root, 'spec-1', {'kind': 'spec.approved', 'payload': {'approval': {'content_hash': 'c' * 64, 'confirmed': True, 'actor_id': 'wayne'}}})
        for n in (1, 2):
            self.commit(root, f'eff-{n}', {'kind': 'domain.enforcement.configure-effects', 'payload': {'request': {'run_id': RUN, 'record': {
                'max_attempts': n, 'max_estimated_cost': 1, 'max_elapsed_ms': 1000,
                'authorization': {'approved': True, 'actor_id': 'wayne', 'reason': 'ok'}}}}})
        self.commit(root, 'override-1', {'kind': 'run.approval.recorded', 'payload': {'run_id': RUN, 'approval': {
            'kind': 'limit-override', 'subject': {'run_id': RUN, 'limit': 'context.brief_max_bytes', 'value': 100000}, **self.HUMAN}}})
        records = journal_records(root, RUN)
        self.assertEqual([(r['kind'], r['op']) for r in records], [
            ('specification-approval', 'spec-1'), ('effect-limits-approval', 'eff-1'), ('effect-limits-approval', 'eff-2'),
            ('limit-override-approval', 'override-1')])
        self.assertEqual(records[3]['subject'], 'context.brief_max_bytes')
        self.assertEqual([r['seq'] for r in records], sorted(r['seq'] for r in records))
        self.assertEqual({r['item'] for r in records}, {'(run)'})

    def test_a_record_without_valid_human_authority_is_not_listed(self):
        from workflow_lib.stop_taxonomy import journal_records
        events = {
            'a': {'sequence': 1, 'operation_id': 'a', 'kind': 'domain.enforcement.protect-inventory', 'payload': {'request': {'run_id': RUN, 'record': {
                'repo_id': 'r', 'authorization': {'approved': True, 'actor_id': '', 'reason': 'x', 'inventory_hash': 'h'}}}}},
            'b': {'sequence': 2, 'operation_id': 'b', 'kind': 'run.approval.recorded', 'payload': {'run_id': RUN, 'approval': {
                'kind': 'limit-override', 'subject': {'limit': 'l'}, 'actor_id': 'wayne'}}},
            'c': {'sequence': 3, 'operation_id': 'c', 'kind': 'domain.enforcement.configure-effects', 'payload': {'request': {'run_id': RUN, 'record': {
                'authorization': {'approved': False, 'actor_id': 'wayne'}}}}},
            'd': {'sequence': 4, 'operation_id': 'd', 'kind': 'domain.enforcement.configure-effects', 'payload': {'request': {'run_id': 'other', 'record': {
                'authorization': {'approved': True, 'actor_id': 'wayne'}}}}},
        }
        with mock.patch('workflow_lib.store.read_state', return_value={'data': {'runs': {RUN: {}}}, 'operations': events}):
            self.assertEqual(journal_records(Path('/unused'), RUN), [])


if __name__ == '__main__':
    unittest.main()
