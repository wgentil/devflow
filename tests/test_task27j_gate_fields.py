"""Task 27j item 1 (W9-F1, M6-F2): every report field a review gate requires is asked for in DevFlow's own package and
enforced when the review is recorded.

Walkthrough9: three Claude reviewers left risk_confirmation out of their branch code reports. The coverage gate requires
it, but only one terse line of the package mentioned it, and `review record` accepted all three, so the gate then blocked
with no path the agent could take. multi-item6: a recorded accept-without-red decision could never be applied, because no
brief or package named red_exemption.

Now the package's report_contract states risk_confirmation with its exact shape (the literal assessment_hash, and
'package:' plus the package hash) and the package lists every applicable red exemption (approval key, behavior and
targets). `review record` refuses a passing report that leaves either out, as a mechanical field refusal
(REVIEW_REPORT_INVALID, reason RISK_CONFIRMATION_REQUIRED or RED_EXEMPTION_REQUIRED) whose recovery is the correction_of
redispatch, so DevFlow states the expected value in its own correction note."""
import copy
import json
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/workflow/scripts'))
sys.path.insert(1, str(ROOT / 'tests'))  # the scripts directory stays at sys.path[0]
import test_review_dispatch_scope as scoped_dispatch  # noqa: E402
import test_task27f_retained_red as retained  # noqa: E402
from test_refusal_recovery import assert_entry_parses  # noqa: E402
from workflow_lib import store  # noqa: E402
from workflow_lib.recovery import attach  # noqa: E402
from workflow_lib.store import WorkflowError  # noqa: E402

HASH = re.compile(r'^[0-9a-f]{64}$')
BRIEFS = ROOT / 'definitions/reviewer-briefs.json'


def brief(key):
    return json.loads(BRIEFS.read_text(encoding='utf-8'))['briefs'][key]


def brief_following_report(prompt, perspective):
    """A Claude-style reviewer that knows nothing but what DevFlow gave it: the fixed brief (and any DevFlow correction
    note) in the Task section, and the package in the review input the brief names. It fills the common fields, then
    field the brief says its report carries, from the shape report_contract states, and the
    field a DevFlow correction note names, from the value the note states. It never adds a field nobody asked for."""
    head, task = prompt.split('\nTask:\n', 1)
    brief = json.loads(head.split('\nScoped authoritative brief:\n', 1)[1])
    supplied = brief['review_input']
    package = json.loads(Path(supplied['artifact_ref']).read_text(encoding='utf-8'))['value']['package']
    contract = package['report_contract']
    report = {'package_hash': package['package_hash'], 'perspective': perspective, 'verdict': 'pass', 'findings': [],
              'review_input_ref': supplied['artifact_id'], 'reviewed_inputs': copy.deepcopy(package['review_inputs'])}
    for field, path in re.findall(r'carries (\w+), exactly as report_contract\.([\w.]+) states', task):
        shape = contract
        for key in path.split('.'):
            shape = shape[key]
        report[field] = fill(shape, package)
    if 'DevFlow correction note' in task:
        field = task.split('on the field ', 1)[1].split(':', 1)[0]
        expected = json.loads(task.split('DevFlow expects: ', 1)[1].split('. Review the package', 1)[0])
        report[field] = fill(expected, package)
    return report


def fill(shape, package):
    """The value a careful reviewer writes for a stated shape: a literal value as given, ``<package_hash>`` replaced by the
    package's hash, the first of the listed choices, and a short reason for a described string."""
    out = {}
    for key, rule in shape.items():
        if isinstance(rule, list):
            out[key] = [str(v).replace('<package_hash>', package['package_hash']) for v in rule]
        elif key == 'disposition':
            out[key] = 'conservative' if 'conservative' in rule else rule.split('|')[0]
        elif key == 'required_perspectives':
            continue  # stated as needed only for the raise disposition
        elif isinstance(rule, str) and HASH.match(rule):
            out[key] = rule
        else:
            out[key] = 'The branch risk is unknown, so all four perspectives stay required.'
    return out


class BranchCode(unittest.TestCase):
    """A branch package a code reviewer can pass: the scope dispatch fixture with the item's GREEN, prepared again."""
    fixture = scoped_dispatch.ScopeDispatch.fixture
    scoped = scoped_dispatch.ScopeDispatch.scoped
    call = scoped_dispatch.ScopeDispatch.call

    def branch(self):
        from workflow_lib.reviews import prepare_review
        from workflow_lib.stored_records import require_package
        root, request, backend, policy, _ = self.fixture()
        state = store.read_state(root)
        data = state['data']
        run = data['runs']['run']
        old = require_package(next(iter(run['review_packages'].values())))
        run['verification_proofs'] = {'synthetic-green': {'id': 'synthetic-green', 'passed': True, 'kind': 'code',
                                                          'phase': 'GREEN', 'source_identity': run['source_identity'],
                                                          'item_id': 'W1', 'token': 't', 'fresh': True}}
        repo = old['repositories']['repo']
        package = prepare_review(run, 'branch', {'repo': {'location': repo['location'], 'base': repo['base'],
                                                          'head': repo['head']}})
        run['review_packages'] = {package['package_hash']: package}
        store.transact(root, state['version'], 'branch-fixture', {'kind': 'fixture', 'payload': data})
        self.root, self.request, self.backend, self.policy, self.package = root, request, backend, policy, package
        return package

    def dispatch(self, invocation, output_of, **extra):
        refs = iter(range(1, 1000))

        def invoke(*args, **kwargs):
            return {'status': 'completed', 'observed': {'provider': 'openai', 'model': 'small-sounding-preferred',
                                                        'effort': 'high'},
                    'observation_source': 'host-invocation-metadata',
                    'invocation_ref': 'fixture:' + invocation + '-%d' % next(refs), 'output': json.dumps(output_of(args[1]))}
        self.backend.invoke.side_effect = invoke
        request = {**self.scoped(self.request, self.package['package_hash'], 'code', invocation), 'diagnostic': False,
                   **extra}
        result = self.call(self.root, request, self.backend, self.policy, 'dispatch-' + invocation)
        self.assertEqual(result['status'], 'allow', result)
        return result

    def record(self, result):
        from workflow_lib.review_report_text import receipt_report
        from workflow_lib.reviews import record_review
        run = store.read_state(self.root)['data']['runs']['run']
        report = receipt_report(self.root, run, result['invocation_id'])
        reviewer = {'role': 'branch', 'actor_id': result['scope']['actor_id'], 'invocation_ref': result['invocation_ref'],
                    'tool_available': True, 'model_invocation_id': result['invocation_id'], 'perspective': 'code'}
        review = record_review(run, self.package['package_hash'], reviewer, report, control_root=self.root)
        state = store.read_state(self.root)
        store.transact(self.root, state['version'], 'record-' + result['invocation_id'],
                       {'kind': 'review.recorded', 'payload': {'run_id': 'run', 'review': review}})
        return review

    def coverage(self):
        from workflow_lib.adversarial_reviews import review_coverage
        return review_coverage(store.read_state(self.root)['data']['runs']['run'], 'branch')


class RiskConfirmation(BranchCode):
    """risk_confirmation: stated in the package, enforced at record time, cured through the correction note."""

    def test_the_package_states_risk_confirmation_with_its_exact_values(self):
        package = self.branch()
        shape = package['report_contract']['risk_confirmation']['code']
        self.assertEqual(shape['assessment_hash'], package['review_requirements']['assessment_hash'])
        self.assertEqual(shape['evidence_refs'], ['package:<package_hash>'])
        for choice in ('confirmed', 'conservative', 'raise'):
            self.assertIn(choice, shape['disposition'])
        for key in ('branch/code', 'pr/code'):
            self.assertIn('carries risk_confirmation, exactly as report_contract.risk_confirmation.code states',
                          brief(key))
            self.assertIn("<package_hash> is this package's hash", brief(key))

    def test_a_claude_style_reviewer_following_only_the_brief_gets_through_the_gate(self):
        self.branch()
        result = self.dispatch('code-1', lambda prompt: brief_following_report(prompt, 'code'))
        review = self.record(result)
        self.assertEqual(review['verdict'], 'pass')
        coverage = self.coverage()
        self.assertNotIn('INDEPENDENT_BRANCH_RISK_CONFIRMATION_REQUIRED', coverage['reason_codes'], coverage)
        self.assertNotIn('code', coverage['missing_perspectives'], coverage)
        self.assertNotIn('code', coverage['invalid'], coverage)

    def test_a_report_without_risk_confirmation_is_refused_and_the_correction_redispatch_records(self):
        self.branch()

        def omits(prompt):  # the walkthrough9 reports: everything but risk_confirmation
            report = brief_following_report(prompt, 'code')
            report.pop('risk_confirmation', None)
            return report
        first = self.dispatch('code-1', omits)
        with self.assertRaises(WorkflowError) as caught:
            self.record(first)
        error = caught.exception
        self.assertEqual((error.code, error.details.get('field'), error.details.get('reason')),
                         ('REVIEW_REPORT_INVALID', 'risk_confirmation', 'RISK_CONFIRMATION_REQUIRED'))
        expected = error.details['expected']
        self.assertEqual(expected['assessment_hash'], self.package['review_requirements']['assessment_hash'])
        self.assertEqual(expected['evidence_refs'], ['package:' + self.package['package_hash']])
        self.assertEqual(store.read_state(self.root)['data']['runs']['run'].get('reviews', {}).get('branch', []), [])
        argv = ['review', 'record', '--root', str(self.root), '--run-id', 'run', '--package-hash',
                self.package['package_hash'], '--actor-id', first['scope']['actor_id'], '--invocation-ref',
                first['invocation_ref'], '--model-invocation-id', first['invocation_id'], '--tool-available',
                '--report-from-receipt']
        recovery = attach(error.code, error.details, {'root': str(self.root), 'run_id': 'run', 'argv': argv})['recovery']
        self.assertEqual(recovery[0]['argv'][:2], ['review', 'dispatch'])
        self.assertEqual(recovery[0]['inputs']['--input']['correction_of'], first['invocation_id'])
        for entry in recovery:
            assert_entry_parses(self, entry)
        second = self.dispatch('code-2', lambda prompt: brief_following_report(prompt, 'code'),
                               correction_of=first['invocation_id'])
        self.assertEqual(second['status'], 'allow', second)
        receipt = store.read_state(self.root)['data']['runs']['run']['model_receipts']['code-2']
        self.assertEqual((receipt['review_correction']['field'], receipt['review_correction']['reason_code']),
                         ('risk_confirmation', 'REVIEW_REPORT_INVALID'))
        task = self.backend.invoke.call_args[0][1].split('\nTask:\n', 1)[1]
        self.assertIn(self.package['review_requirements']['assessment_hash'], task)
        review = self.record(second)
        self.assertEqual(review['risk_confirmation']['assessment_hash'],
                         self.package['review_requirements']['assessment_hash'])
        self.assertNotIn('INDEPENDENT_BRANCH_RISK_CONFIRMATION_REQUIRED', self.coverage()['reason_codes'])

    def test_an_invalid_risk_confirmation_is_refused_naming_the_expected_value(self):
        self.branch()
        for name, change in (('hash', {'assessment_hash': '0' * 64}), ('disposition', {'disposition': 'fine'}),
                             ('reason', {'reason': ''}), ('evidence', {'evidence_refs': ['package:other']}),
                             ('raise', {'disposition': 'raise'})):
            with self.subTest(name=name):
                def wrong(prompt, change=change):
                    report = brief_following_report(prompt, 'code')
                    report['risk_confirmation'].update(change)
                    return report
                result = self.dispatch('code-' + name, wrong)
                with self.assertRaises(WorkflowError) as caught:
                    self.record(result)
                self.assertEqual((caught.exception.code, caught.exception.details.get('reason')),
                                 ('REVIEW_REPORT_INVALID', 'RISK_CONFIRMATION_REQUIRED'))
                self.assertIn('expected', caught.exception.details)


def decision(subject, behavior, item='W3'):
    from workflow_lib.human_approvals import record_human_approval, approval_key
    sub = {'run_id': subject.get('id'), 'item_id': item, 'behavior_id': behavior, 'target_ids': ['t_' + behavior],
           'choice': 'accept-without-red'}
    updated = record_human_approval(subject, {'kind': 'red-evidence-decision', 'subject': sub, 'actor_id': 'person',
                                              'provenance': {'kind': 'user-message', 'ref': 'm'}})
    return updated, approval_key('red-evidence-decision', sub)


def exempted():
    """multi-item6's shape: W3's basic behavior has no qualifying RED (its test file was edited in place) and the person
    recorded accept-without-red for it."""
    subject, _, report = retained.fixture(in_place=True)
    subject['id'] = 'run'
    subject, key = decision(subject, 'basic')
    for row in report['test_quality']['behaviors']:
        if row['id'] == 'empty':  # empty is covered by its own exemption in every case below
            row['incorrect_behaviors'] = []
    subject, empty = decision(subject, 'empty')
    for row in report['test_quality']['behaviors']:
        if row['id'] == 'empty':
            row['red_exemption'] = empty
    return subject, report, key


class RedExemption(unittest.TestCase):
    def package(self, subject):
        from workflow_lib.adversarial_reviews import review_material, report_contract
        return {**review_material(subject, {'role': 'item', 'item_id': 'W3'}), 'source_identity': subject['source_identity'],
                'package_hash': 'pkg', 'role': 'item', 'item_id': 'W3', 'report_contract': report_contract('item')}

    def test_the_package_lists_each_applicable_exemption_and_the_contract_names_the_field(self):
        subject, _, key = exempted()
        package = self.package(subject)
        self.assertEqual(package['red_exemptions']['W3']['basic'], {'approval_key': key, 'target_ids': ['t_basic']})
        self.assertNotIn('kelvin', package['red_exemptions']['W3'])  # kelvin has its own RED and no decision
        for key in ('item/test', 'branch/test', 'pr/test'):
            self.assertIn('red_exemptions[item_id][behavior_id], that behavior row also carries red_exemption', brief(key))

    def test_a_decision_for_a_red_proven_behavior_is_not_listed(self):
        subject, _, _ = retained.fixture()  # r1 qualifies for basic
        subject['id'] = 'run'
        subject, _ = decision(subject, 'basic')
        self.assertNotIn('red_exemptions', self.package(subject))

    def test_a_report_leaving_out_a_listed_exemption_is_refused_as_a_mechanical_field(self):
        from workflow_lib.adversarial_reviews import require_gate_fields
        subject, report, key = exempted()
        package = self.package(subject)
        for row in report['test_quality']['behaviors']:
            if row['id'] == 'basic':
                row['incorrect_behaviors'] = []
        with self.assertRaises(WorkflowError) as caught:
            require_gate_fields(subject, package, report)
        error = caught.exception
        self.assertEqual((error.code, error.details.get('field'), error.details.get('expected'), error.details.get('reason')),
                         ('REVIEW_REPORT_INVALID', 'test_quality.behaviors[basic].red_exemption', key,
                          'RED_EXEMPTION_REQUIRED'))

    def test_the_exemption_from_the_package_records_and_is_disclosed_as_accepted_without_red(self):
        from workflow_lib.adversarial_reviews import require_gate_fields
        from workflow_lib.test_challenges import validate_test_quality
        subject, report, key = exempted()
        package = self.package(subject)
        for row in report['test_quality']['behaviors']:  # the reviewer follows the package: no RED, the listed key
            listed = package['red_exemptions']['W3'].get(row['id'])
            if listed:
                row['incorrect_behaviors'] = []
                row['red_exemption'] = listed['approval_key']
        require_gate_fields(subject, package, report)
        result = validate_test_quality(subject, package, report)
        self.assertEqual(result['behaviors']['W3:basic'].get('evidence'), 'accepted without RED')
        self.assertEqual(result['red_exemptions']['W3:basic'], key)


# The report fields DevFlow fills itself from the record command, the receipt and the package: never a reviewer's to write.
DEVFLOW_FILLED = {'role', 'review_id', 'actor_id', 'invocation_ref', 'model_invocation_id', 'fresh', 'adversarial_bindings',
                  'semantic_approvals'}


class Recording(dict):
    """A behavior row that records every key the validator reads from it."""
    def __init__(self, *args, seen):
        super().__init__(*args)
        self.seen = seen

    def get(self, key, default=None):
        self.seen.add(key)
        return super().get(key, default)

    def __getitem__(self, key):
        self.seen.add(key)
        return super().__getitem__(key)


class GateFieldGuard(unittest.TestCase):
    """For every role and perspective, the fields the gate requires are derived from the code's own behavior: drop each
    report field of a complete, passing review; every field whose absence the coverage gate then refuses must be named in
    the package's report_contract and refused when the review is recorded. A report that records but cannot pass the gate
    (walkthrough9) fails this test."""

    def test_every_field_the_gate_requires_is_stated_and_enforced_at_record_time(self):
        from test_adversarial_reviews import AdversarialReviewTests
        from workflow_lib import adversarial_reviews as api
        required = {}
        for role in ('item', 'branch', 'pr'):
            subject, package, reports = AdversarialReviewTests().fixture(role)
            subject['reviews'] = {role: reports}
            self.assertTrue(api.review_coverage(subject, role, 'W1' if role == 'item' else None)['complete'], role)
            scope = api.logical_scope(role, 'W1' if role == 'item' else None)
            stated = {**package, 'review_requirements': api.assessment(subject, scope)}
            contract = json.dumps(api.report_contract(role, assessment=stated['review_requirements']))
            for number, report in enumerate(reports):
                for field in sorted(set(report) - DEVFLOW_FILLED):
                    with self.subTest(role=role, perspective=report['perspective'], field=field):
                        dropped = {k: v for k, v in report.items() if k != field}
                        trial = copy.deepcopy(subject)
                        if report['perspective'] == 'test':  # review record derives these itself, as it does here
                            from workflow_lib.oracle_acceptance import validate_oracle_acceptance
                            try:
                                dropped['semantic_approvals'] = validate_oracle_acceptance(trial, package, dropped)
                            except (WorkflowError, ValueError):
                                self.assertIn('"' + field + '"', contract)  # refused at record time
                                continue
                        trial['reviews'][role][number] = dropped
                        receipt = trial['model_receipts'][report['model_invocation_id']]
                        try:
                            receipt['review_report_hash'] = api.semantic_report_hash(dropped)
                        except WorkflowError:  # without it the output is no report at all: never recordable
                            self.assertIn('"' + field + '"', contract)
                            continue
                        if api.review_coverage(trial, role, 'W1' if role == 'item' else None)['complete']:
                            continue  # the gate does not need it
                        required.setdefault((role, report['perspective']), set()).add(field)
                        self.assertIn('"' + field + '"', contract, 'report_contract never names ' + field)
                        self.assertIn(field, brief(role + '/' + report['perspective']) + contract)
                        with self.assertRaises((WorkflowError, ValueError)):
                            api.require_gate_fields(trial, stated, dropped)
                            api.validate_adversarial_review(trial, package, dropped)
        self.assertIn('risk_confirmation', required[('branch', 'code')])
        self.assertIn('risk_confirmation', required[('pr', 'code')])
        self.assertNotIn('risk_confirmation', required.get(('item', 'code'), set()))

    def test_every_behavior_row_field_the_test_gate_reads_is_stated(self):
        from workflow_lib.adversarial_reviews import report_contract
        from workflow_lib.test_challenges import validate_test_quality
        subject, report, key = exempted()
        for row in report['test_quality']['behaviors']:
            if row['id'] == 'basic':
                row.update(incorrect_behaviors=[], red_exemption=key)
        seen = set()
        report['test_quality']['behaviors'] = [Recording(row, seen=seen) for row in report['test_quality']['behaviors']]
        validate_test_quality(subject, {'source_identity': 'v2', 'package_hash': 'pkg'}, report)
        self.assertIn('red_exemption', seen)
        stated = json.dumps(report_contract('item')['test_perspective']) + brief('item/test')
        for field in sorted(seen):
            with self.subTest(field=field):
                self.assertRegex(stated, r'\b' + re.escape(field) + r'\b')  # round 1 (M3): a whole word


if __name__ == '__main__':
    unittest.main()
