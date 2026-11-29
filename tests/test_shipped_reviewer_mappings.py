"""AUT-8: shipped same-harness reviewer mappings. Hosts are synthetic; no CLI or live model is started."""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/workflow/scripts'))
import test_refusal_recovery
from test_refusal_recovery import CTX
from test_review_authorizations import subject
from workflow_lib import review_authorizations as auth
from workflow_lib import review_proposals
from workflow_lib.recovery import attach
from workflow_lib.reviewer_selection import select_reviewer, shipped_mappings
from workflow_lib.store import WorkflowError

SHIPPED = {'mapping': 'shipped', 'roles': ['item', 'branch', 'acceptance', 'pr'],
           'perspectives': ['code', 'test', 'architecture', 'security']}
HUMAN = {'actor_id': 'fixture-human', 'provenance': {'kind': 'user-message', 'ref': 'synthetic:shipped-consent'}}


def binding(binding_id, host, role='implementer', **extra):
    return {'binding_id': binding_id, 'host': host, 'role': role, 'run_id': 'run-fixture', 'revision': 1,
            'status': 'active', **extra}


def data_for(*bindings):
    return {'host_bindings': {b['binding_id']: b for b in bindings}}


def run_with_receipts(*pairs):
    run = subject()
    run['model_receipts'] = {f'inv{n}': {'scope': {'binding_id': b}, 'observed': {'model': m}}
                             for n, (b, m) in enumerate(pairs)}
    return run


def propose(run, data, selection=SHIPPED, *, available, require=False, binding_id='impl'):
    with patch.object(review_proposals, 'available_models', return_value=available), \
            patch('workflow_lib.limits.settings_for', return_value={'review': {'require_different_model': require}}):
        reviewer = review_proposals.shipped_reviewer(Path('/control'), data, run, selection, binding_id)
    return reviewer, auth.propose_authorization(run, selection, reviewer=reviewer)


class ShippedReviewerMappingTests(unittest.TestCase):
    def assert_entry_parses(self, entry):
        # The refusal-recovery suite's own parser check, so the recovery is validated against the real CLI parser.
        test_refusal_recovery.RefusalRecoveryTests('assert_entry_parses').assert_entry_parses(entry)

    def test_fresh_install_ships_nonempty_claude_and_codex_mappings(self):
        mapping = json.loads((ROOT / 'definitions/reviewer-mappings.json').read_text(encoding='utf-8'))
        self.assertEqual(mapping, shipped_mappings())
        self.assertEqual((mapping['schema_version'], mapping['effort'], mapping['profile']), (1, 'high', 'deep-reasoning'))
        self.assertEqual(mapping['hosts']['claude'], {'provider': 'anthropic', 'models': ['claude-opus-5-5', 'claude-sonnet-5-5']})
        self.assertEqual(mapping['hosts']['codex'], {'provider': 'openai', 'models': ['gpt-6.1-sol']})

    def test_authorization_selects_shipped_mapping_without_custom_model(self):
        run = run_with_receipts(('impl', 'claude-opus-5-5'))
        reviewer, proposal = propose(run, data_for(binding('impl', 'claude')), available=['claude-opus-5-5', 'claude-sonnet-5-5'])
        self.assertEqual(proposal['selection']['model'], reviewer['model'])
        self.assertEqual(proposal['selection']['model'], 'claude-sonnet-5-5')  # implementer ran claude-opus-5-5
        self.assertEqual(set(proposal['selection']), {'host', 'provider', 'model', 'profile', 'effort', 'roles', 'perspectives'})
        self.assertTrue(auth.declared_effort(proposal['selection']))
        self.assertIs(proposal['effort_declared'], True)  # Claude DISCLOSURE is unchanged
        self.assertIs(proposal['mapping_validated'], False)
        record = {'proposal': proposal, 'confirmed_hash': proposal['proposal_hash'], **HUMAN}
        updated = auth.record_authorization(run, record)
        self.assertEqual(list(updated['review_model_authorizations']), [proposal['proposal_hash']])
        agent = {**record, 'actor_id': 'implementer'}  # no agent self-approval
        with self.assertRaises(WorkflowError):
            auth.record_authorization(run, agent)
        with self.assertRaises(WorkflowError):
            auth.record_authorization(run, {**record, 'actor_id': ''})

    def test_one_reviewer_authorization_per_run(self):
        run = run_with_receipts(('impl', 'gpt-6.1-sol'))
        _, proposal = propose(run, data_for(binding('impl', 'codex')), available=['gpt-6.1-sol'])
        run = auth.record_authorization(run, {'proposal': proposal, 'confirmed_hash': proposal['proposal_hash'], **HUMAN})
        key = proposal['proposal_hash']
        for scope in ({'role': 'item', 'perspective': 'code'}, {'role': 'branch', 'perspective': 'security'},
                      {'role': 'acceptance'}, {'role': 'pr', 'perspective': 'test'}):
            with self.subTest(scope=scope):
                self.assertEqual(auth.current_authorization(run, key, {**scope, 'host': 'codex'})['confirmed_hash'], key)
        self.assertEqual(len(run['review_model_authorizations']), 1)

    def test_different_model_recorded_with_rationale(self):
        run = run_with_receipts(('impl', 'older'), ('impl', 'claude-opus-5-5'))
        reviewer, proposal = propose(run, data_for(binding('impl', 'claude')), available=[])  # Claude lists no models
        self.assertEqual((reviewer['model'], reviewer['independence']), ('claude-sonnet-5-5', 'different-model'))
        self.assertIn('claude-opus-5-5', reviewer['rationale'])
        for implementer, expected in (('claude-sonnet-5-5', 'claude-opus-5-5'), ('claude-opus-fixture-1', 'claude-opus-5-5'), ('claude-sonnet-fixture-1', 'claude-opus-5-5')):
            with self.subTest(implementer=implementer):
                got = select_reviewer(run, 'claude', implementer, [], require_different=False)
                self.assertEqual((got['model'], got['independence']), (expected, 'different-model'))
        # Codex lists models: the available set is the shipped models that discovery also lists.
        two = {'schema_version': 1, 'effort': 'high', 'profile': 'deep-reasoning', 'hosts': {
            'claude': {'provider': 'anthropic', 'models': ['claude-opus-5-5', 'claude-sonnet-5-5']},
            'codex': {'provider': 'openai', 'models': ['gpt-6.1-sol', 'gpt-fixture-2']}}}
        with patch('workflow_lib.reviewer_selection._mappings', return_value=two):
            got = select_reviewer(run, 'codex', 'gpt-6.1-sol', ['gpt-6.1-sol', 'gpt-fixture-2'], require_different=False)
            self.assertEqual((got['model'], got['independence']), ('gpt-fixture-2', 'different-model'))
            got = select_reviewer(run, 'codex', 'gpt-6.1-sol', ['gpt-6.1-sol'], require_different=False)  # second not discovered
            self.assertEqual((got['model'], got['independence']), ('gpt-6.1-sol', 'same-model'))
            got = select_reviewer(run, 'codex', 'gpt-6.1-sol', ['gpt-6.1-sol', 'unshipped'], require_different=False)
            self.assertEqual(got['model'], 'gpt-6.1-sol')
        self.assertEqual(proposal['reviewer_independence'], 'different-model')
        self.assertEqual(proposal['rationale'], reviewer['rationale'])
        run = auth.record_authorization(run, {'proposal': proposal, 'confirmed_hash': proposal['proposal_hash'], **HUMAN})
        facts = auth._shipped_facts(run, proposal['proposal_hash'])
        self.assertEqual(facts, {'reviewer_independence': 'different-model', 'rationale': reviewer['rationale']})
        # A proposal that was not filled by a mapping keeps its exact historic shape.
        plain = auth.propose_authorization(subject(), {'host': 'codex', 'provider': 'openai', 'model': 'm',
            'profile': 'deep-reasoning', 'effort': 'high', 'roles': ['item'], 'perspectives': ['code']})
        self.assertNotIn('rationale', plain)

    def test_review_evidence_carries_independence_and_rationale(self):
        run = run_with_receipts(('impl', 'claude-opus-5-5'))
        reviewer, proposal = propose(run, data_for(binding('impl', 'claude')), available=['claude-opus-5-5', 'claude-sonnet-5-5'])
        run = auth.record_authorization(run, {'proposal': proposal, 'confirmed_hash': proposal['proposal_hash'], **HUMAN})
        key = proposal['proposal_hash']
        run['reviews'] = {'item': [{'verdict': 'pass', 'model_invocation_id': 'r1', 'fresh': True}]}
        run['model_receipts']['r1'] = {'review_authorization_hash': key, 'eligibility': {'basis': auth.DECLARED_BASIS},
            'resolved': {'model': 'claude-sonnet-5-5'}, 'observed': {'model': 'claude-sonnet-5-5', 'effort': None}, 'observation_source': 'declared',
            'declared': {'effort': 'high'}, 'scope': {'binding_id': 'rev'}}
        row = auth.authorized_review_provenance(run)[0]
        self.assertEqual((row['reviewer_independence'], row['rationale']), ('different-model', reviewer['rationale']))
        from workflow_lib.review_summary import summarize_review
        summary = summarize_review(run)
        self.assertEqual(summary['reviewer_models'][-1]['reviewer_independence'], 'different-model')

    def test_single_model_harness_records_same_model(self):
        run = run_with_receipts(('impl', 'gpt-6.1-sol'))
        data = data_for(binding('impl', 'codex'))
        reviewer, proposal = propose(run, data, available=['gpt-6.1-sol'])
        self.assertEqual((reviewer['model'], reviewer['independence']), ('gpt-6.1-sol', 'same-model'))
        self.assertEqual(proposal['reviewer_independence'], 'same-model')
        self.assertEqual((reviewer['effort'], reviewer['profile']), ('high', 'deep-reasoning'))
        one = {'schema_version': 1, 'effort': 'high', 'profile': 'deep-reasoning', 'hosts': {
            'claude': {'provider': 'anthropic', 'models': ['claude-opus-5-5']}, 'codex': {'provider': 'openai', 'models': ['gpt-6.1-sol']}}}
        with patch('workflow_lib.reviewer_selection._mappings', return_value=one):  # a single shipped Claude model
            got = select_reviewer(run, 'claude', 'claude-opus-5-5', [], require_different=False)
            self.assertEqual((got['model'], got['independence']), ('claude-opus-5-5', 'same-model'))
        # Empty or unavailable Codex discovery: the implementer's own model, never an unlisted one.
        reviewer, _ = propose(run, data, available=[])
        self.assertEqual((reviewer['model'], reviewer['independence']), ('gpt-6.1-sol', 'same-model'))
        self.assertIn('Discovery listed no models', reviewer['rationale'])
        with self.assertRaises(WorkflowError) as caught:  # an unshipped implementer model is never reused as the reviewer
            propose(run_with_receipts(('impl', 'gpt-unshipped')), data, available=[])
        self.assertEqual(caught.exception.details['discovery'], 'unavailable')
        with patch('workflow_lib.native_runtime.discover', side_effect=OSError('no host')):
            self.assertEqual(review_proposals.available_models(Path('/control'), binding('impl', 'codex'), {}), [])

    def test_unknown_implementer_model_and_empty_discovery_refuses_with_parseable_recovery(self):
        run = run_with_receipts()
        with self.assertRaises(WorkflowError) as caught:
            propose(run, data_for(binding('impl', 'codex')), available=[])
        exc = caught.exception
        self.assertEqual(exc.code, 'REVIEW_AUTHORIZATION_BLOCKED')
        self.assertEqual((exc.details['binding_id'], exc.details['revision']), ('impl', 1))
        attached = attach(exc.code, exc.details, CTX)
        entry = attached['recovery'][0]
        self.assertEqual(entry['argv'][:2], ['host', 'model-discover'])
        self.assertIn('--refresh', entry['argv'])
        self.assert_entry_parses(entry)
        with self.assertRaises(WorkflowError):  # never a model discovery did not list
            select_reviewer(run, 'codex', 'gpt-6.1-sol', ['other-model'], require_different=False)

    def test_unknown_implementer_model_is_recorded_and_refused_when_different_required(self):
        run = run_with_receipts()
        reviewer, proposal = propose(run, data_for(binding('impl', 'claude')), available=[])
        self.assertEqual(reviewer['independence'], 'same-model')
        self.assertIn('implementer model unknown', reviewer['rationale'])
        self.assertNotIn('The implementer model unknown', reviewer['rationale'])
        self.assertEqual(proposal['rationale'], reviewer['rationale'])
        with self.assertRaises(WorkflowError) as caught:
            propose(run, data_for(binding('impl', 'claude')), available=[], require=True)
        self.assertEqual(caught.exception.code, 'REVIEW_AUTHORIZATION_BLOCKED')
        self.assertEqual(caught.exception.details['setting'], 'review.require_different_model')
        entry = attach(caught.exception.code, caught.exception.details, CTX)['recovery'][0]
        self.assertEqual(entry['key'], 'review.require_different_model')
        self.assert_entry_parses(entry)

    def test_require_different_setting_refuses_naming_setting(self):
        run = run_with_receipts(('impl', 'gpt-6.1-sol'))
        with self.assertRaises(WorkflowError) as caught:
            propose(run, data_for(binding('impl', 'codex')), available=['gpt-6.1-sol'], require=True)
        exc = caught.exception
        self.assertEqual(exc.code, 'REVIEW_AUTHORIZATION_BLOCKED')
        self.assertEqual(exc.details['setting'], 'review.require_different_model')
        self.assertIn('review.require_different_model', exc.message)
        attached = attach(exc.code, exc.details, CTX)
        self.assertIn('setting:review.require_different_model', attached['blocker_ids'])
        entry = attached['recovery'][0]
        self.assertEqual((entry['kind'], entry['key'], entry['file']), ('settings-change', 'review.require_different_model', 'docs/devflow-settings.json'))
        self.assert_entry_parses(entry)
        # An alternative model satisfies the setting.
        run = run_with_receipts(('impl', 'claude-opus-5-5'))
        reviewer, _ = propose(run, data_for(binding('impl', 'claude')), available=['claude-opus-5-5', 'claude-sonnet-5-5'], require=True)
        self.assertEqual(reviewer['independence'], 'different-model')

    def test_codex_project_uses_codex_reviewers(self):
        run = run_with_receipts(('impl', 'gpt-6.1-sol'))
        reviewer, proposal = propose(run, data_for(binding('impl', 'codex')), available=['gpt-6.1-sol'])
        self.assertEqual((reviewer['host'], reviewer['provider']), ('codex', 'openai'))
        self.assertEqual(proposal['selection']['host'], 'codex')
        self.assertFalse(auth.declared_effort(proposal['selection']))
        self.assertNotIn('effort_declared', proposal)

    def test_cross_harness_selection_recorded(self):
        run = run_with_receipts(('impl', 'gpt-6.1-sol'))
        selection = {**SHIPPED, 'host': 'claude'}
        both = data_for(binding('impl', 'codex'), binding('other', 'claude', 'item-reviewer'))
        reviewer, proposal = propose(run, both, selection, available=['claude-opus-5-5', 'claude-sonnet-5-5'])
        self.assertEqual((reviewer['host'], reviewer['model'], reviewer['independence']), ('claude', 'claude-opus-5-5', 'cross-harness'))
        self.assertEqual(proposal['reviewer_independence'], 'cross-harness')
        # Never invented: no authorized binding on the other harness refuses.
        with self.assertRaises(WorkflowError) as caught:
            propose(run, data_for(binding('impl', 'codex')), selection, available=['claude-opus-5-5'])
        self.assertEqual(caught.exception.code, 'REVIEW_AUTHORIZATION_BLOCKED')
        self.assertIn('binding:cross-harness-host-binding-required', caught.exception.details['blocker_ids'])

    def test_binding_id_is_required_for_a_shipped_mapping(self):
        run = run_with_receipts(('impl', 'claude-opus-5-5'))
        for binding_id in (None, 'missing'):
            with self.subTest(binding_id=binding_id), self.assertRaises(WorkflowError):
                propose(run, data_for(binding('impl', 'claude')), available=['claude-opus-5-5'], binding_id=binding_id)
        with self.assertRaises(WorkflowError):  # a reviewer binding is not the implementer's
            propose(run, data_for(binding('impl', 'claude', 'item-reviewer')), available=['claude-opus-5-5'])

    def test_model_proposal_cli_accepts_binding_id(self):
        import run as devflow_run
        parsed = devflow_run.build_parser().parse_args(['review', 'model-proposal', '--root', 'r', '--run-id', 'x',
                                                        '--input', 'f.json', '--binding-id', 'impl'])
        self.assertEqual(parsed.binding_id, 'impl')

    def test_unshipped_implementer_model_recovers_with_a_named_model_proposal(self):
        run = run_with_receipts(('impl', 'gpt-unshipped'))
        for available in (['gpt-unshipped'],):
            with self.subTest(available=available), self.assertRaises(WorkflowError) as caught:
                propose(run, data_for(binding('impl', 'codex')), available=available)
            entries = attach(caught.exception.code, caught.exception.details, CTX)['recovery']
            self.assertEqual(entries[0]['argv'][:2], ['review', 'model-proposal'])
            self.assertNotEqual(entries[0]['argv'][:2], ['host', 'model-discover'])
            self.assertIn('named model', entries[0]['note'])
            self.assert_entry_parses(entries[0])

    def test_selection_is_a_pure_function_of_its_inputs(self):
        run = subject()
        shipped_mappings()
        from workflow_lib import reviewer_selection

        def touches_the_outside():
            Path(ROOT / 'definitions/reviewer-mappings.json').read_text()

        def guarded(call):
            with patch('pathlib.Path.read_text', side_effect=AssertionError('read')), \
                    patch('builtins.open', side_effect=AssertionError('open')), \
                    patch('subprocess.run', side_effect=AssertionError('process')), \
                    patch('subprocess.Popen', side_effect=AssertionError('process')):
                return call()
        with self.assertRaises(AssertionError):  # the guard can fail
            guarded(touches_the_outside)
        reviewer_selection._mappings.cache_clear()
        reviewer_selection._mappings()  # the packaged definitions are the one allowed read, before the guard
        args = (run, 'claude', 'claude-opus-5-5', ['claude-opus-5-5'])
        first = guarded(lambda: select_reviewer(*args, require_different=False))
        self.assertEqual(first, guarded(lambda: select_reviewer(*args, require_different=False)))
        self.assertEqual(first['model'], 'claude-sonnet-5-5')

    def test_implementer_model_is_the_latest_receipt_and_none_is_unknown(self):
        run = run_with_receipts(('impl', 'claude-opus-5-5'), ('other', 'x'), ('impl', None))
        self.assertIsNone(review_proposals.implementer_model(run, 'impl'))
        run = run_with_receipts(('impl', 'older'), ('impl', 'claude-opus-5-5'))
        self.assertEqual(review_proposals.implementer_model(run, 'impl'), 'claude-opus-5-5')

    def test_backend_repin_receipts_are_not_the_implementer_model(self):
        run = run_with_receipts(('impl', 'claude-opus-5-5'))
        run['model_receipts']['repin'] = {'kind': 'backend-repin', 'scope': {'binding_id': 'impl'}, 'backend': {},
                                          'observed': {'model': 'claude-sonnet-5-5'}}
        self.assertEqual(review_proposals.implementer_model(run, 'impl'), 'claude-opus-5-5')

    def test_shipped_claude_ids_pass_declared_admission_exactly(self):
        from workflow_lib.model_policy import check_declared_receipt
        for model in shipped_mappings()['hosts']['claude']['models']:
            resolved = {'provider': 'anthropic', 'model': model, 'effort': 'high'}
            receipt = {'status': 'allow', 'resolved': resolved, 'declared': dict(resolved), 'observation_source': 'declared',
                       'observed': {'provider': 'anthropic', 'model': model, 'effort': None}}  # modelUsage key is the requested ID
            self.assertEqual(check_declared_receipt(receipt)['status'], 'allow', model)
            alias = {**receipt, 'observed': {'provider': 'anthropic', 'model': model.split('-')[1], 'effort': None}}
            self.assertEqual(check_declared_receipt(alias)['reason_code'], 'MODEL_SUBSTITUTED')

    def test_missing_binding_recovery_points_to_the_shipped_proposal_command(self):
        run = run_with_receipts(('impl', 'claude-opus-5-5'))
        with self.assertRaises(WorkflowError) as caught:
            propose(run, data_for(binding('impl', 'claude')), available=[], binding_id=None)
        entries = attach(caught.exception.code, caught.exception.details, CTX)['recovery']
        self.assertEqual(entries[0]['kind'], 'command')
        self.assertEqual(entries[0]['argv'][:2], ['review', 'model-proposal'])
        self.assertNotIn('--binding-id', entries[0]['argv'])  # an input the agent fills, never an echoed value
        self.assertIn('--binding-id', entries[0]['inputs'])
        self.assertNotIn('then', entries[0])
        self.assertNotEqual(entries[0].get('decision'), 'reviewer-authorization')
        self.assert_entry_parses(entries[0])

    def test_proposal_reads_the_bindings_on_both_storage_layouts(self):
        import tempfile
        from test_declared_effort_reviewers import claude_walkthrough
        from commands import review as review_command
        import argparse
        for layout in (1, 2):
            with self.subTest(layout=layout):
                walk = claude_walkthrough(layout)
                path = Path(walk['base']) / f'shipped-input-{layout}.json'
                path.write_text((ROOT / 'docs/examples/review-model-authorization-shipped.json').read_text(encoding='utf-8'))
                parsed = argparse.Namespace(review_command='model-proposal', root=str(walk['root']), run_id='run',
                                            input=str(path), binding_id='writer')
                with patch.object(review_proposals, 'available_models', return_value=[]), \
                        patch('workflow_lib.limits.settings_for', return_value={}):
                    proposal = review_command.dispatch(parsed)
                self.assertEqual(proposal['selection']['host'], 'claude')
                self.assertIn(proposal['selection']['model'], shipped_mappings()['hosts']['claude']['models'])
                self.assertIn(proposal['reviewer_independence'], ('different-model', 'same-model'))
                self.assertTrue(proposal['rationale'])

    def test_one_run_admits_item_reviews_under_one_shipped_authorization(self):
        # The walkthrough's own proposal is replaced by a shipped one; its reviewers then run through the real
        # adapter, coordinator and admission with the shipped model as the host's reported model.
        import test_declared_effort_reviewers as walkthrough
        original = auth.propose_authorization

        def shipped_selection(**overrides):
            return {'mapping': 'shipped', 'roles': ['item'], 'perspectives': list(walkthrough.PERSPECTIVES)}

        def propose_shipped(run, selection, *, reviewer=None):
            if selection.get('mapping') == 'shipped':
                reviewer = select_reviewer(run, 'claude', 'claude-fixture-coder', [], require_different=False)
            return original(run, selection, reviewer=reviewer)
        with patch.dict(walkthrough._WALKTHROUGH, {}, clear=True), \
                patch.object(walkthrough, 'claude_selection', shipped_selection), \
                patch.object(auth, 'propose_authorization', propose_shipped):
            walk = walkthrough.claude_walkthrough(2)
            run = walk['run']
            self.assertEqual(walk['result']['next_action']['scope']['role'], 'branch', walk['result'])
            self.assertEqual(len(run['review_model_authorizations']), 1)
            key = walk['authorization_hash']
            proposal = run['review_model_authorizations'][key]['proposal']
            self.assertEqual(proposal['selection']['model'], 'claude-opus-5-5')
            self.assertEqual(proposal['reviewer_independence'], 'different-model')
            receipts = walkthrough.review_receipts(run)
            self.assertEqual(len(receipts), 4)
            for receipt in receipts.values():
                self.assertEqual(receipt['review_authorization_hash'], key)
                self.assertEqual(receipt['resolved']['model'], 'claude-opus-5-5')
                self.assertEqual(receipt['observed']['model'], 'claude-opus-5-5')

    def test_selection_is_a_pure_function_of_its_inputs(self):
        run = subject()
        shipped_mappings()
        from workflow_lib import reviewer_selection

        def touches_the_outside():
            Path(ROOT / 'definitions/reviewer-mappings.json').read_text()

        def guarded(call):
            with patch('pathlib.Path.read_text', side_effect=AssertionError('read')), \
                    patch('builtins.open', side_effect=AssertionError('open')), \
                    patch('subprocess.run', side_effect=AssertionError('process')), \
                    patch('subprocess.Popen', side_effect=AssertionError('process')):
                return call()
        with self.assertRaises(AssertionError):  # the guard can fail
            guarded(touches_the_outside)
        reviewer_selection._mappings.cache_clear()
        reviewer_selection._mappings()  # the packaged definitions are the one allowed read, before the guard
        args = (run, 'claude', 'claude-opus-5-5', ['claude-opus-5-5'])
        first = guarded(lambda: select_reviewer(*args, require_different=False))
        self.assertEqual(first, guarded(lambda: select_reviewer(*args, require_different=False)))
        self.assertEqual(first['model'], 'claude-sonnet-5-5')

    def test_implementer_model_is_the_latest_receipt_and_none_is_unknown(self):
        run = run_with_receipts(('impl', 'claude-opus-5-5'), ('other', 'x'), ('impl', None))
        self.assertIsNone(review_proposals.implementer_model(run, 'impl'))
        run = run_with_receipts(('impl', 'older'), ('impl', 'claude-opus-5-5'))
        self.assertEqual(review_proposals.implementer_model(run, 'impl'), 'claude-opus-5-5')

    def test_backend_repin_receipts_are_not_the_implementer_model(self):
        run = run_with_receipts(('impl', 'claude-opus-5-5'))
        run['model_receipts']['repin'] = {'kind': 'backend-repin', 'scope': {'binding_id': 'impl'}, 'backend': {},
                                          'observed': {'model': 'claude-sonnet-5-5'}}
        self.assertEqual(review_proposals.implementer_model(run, 'impl'), 'claude-opus-5-5')

    def test_shipped_claude_ids_pass_declared_admission_exactly(self):
        from workflow_lib.model_policy import check_declared_receipt
        for model in shipped_mappings()['hosts']['claude']['models']:
            resolved = {'provider': 'anthropic', 'model': model, 'effort': 'high'}
            receipt = {'status': 'allow', 'resolved': resolved, 'declared': dict(resolved), 'observation_source': 'declared',
                       'observed': {'provider': 'anthropic', 'model': model, 'effort': None}}  # modelUsage key is the requested ID
            self.assertEqual(check_declared_receipt(receipt)['status'], 'allow', model)
            alias = {**receipt, 'observed': {'provider': 'anthropic', 'model': model.split('-')[1], 'effort': None}}
            self.assertEqual(check_declared_receipt(alias)['reason_code'], 'MODEL_SUBSTITUTED')

    def test_missing_binding_recovery_points_to_the_shipped_proposal_command(self):
        run = run_with_receipts(('impl', 'claude-opus-5-5'))
        with self.assertRaises(WorkflowError) as caught:
            propose(run, data_for(binding('impl', 'claude')), available=[], binding_id=None)
        entries = attach(caught.exception.code, caught.exception.details, CTX)['recovery']
        self.assertEqual(entries[0]['kind'], 'command')
        self.assertEqual(entries[0]['argv'][:2], ['review', 'model-proposal'])
        self.assertNotIn('--binding-id', entries[0]['argv'])  # an input the agent fills, never an echoed value
        self.assertIn('--binding-id', entries[0]['inputs'])
        self.assertNotIn('then', entries[0])
        self.assertNotEqual(entries[0].get('decision'), 'reviewer-authorization')
        self.assert_entry_parses(entries[0])

    def test_proposal_reads_the_bindings_on_both_storage_layouts(self):
        import tempfile
        from test_declared_effort_reviewers import claude_walkthrough
        from commands import review as review_command
        import argparse
        for layout in (1, 2):
            with self.subTest(layout=layout):
                walk = claude_walkthrough(layout)
                path = Path(walk['base']) / f'shipped-input-{layout}.json'
                path.write_text((ROOT / 'docs/examples/review-model-authorization-shipped.json').read_text(encoding='utf-8'))
                parsed = argparse.Namespace(review_command='model-proposal', root=str(walk['root']), run_id='run',
                                            input=str(path), binding_id='writer')
                with patch.object(review_proposals, 'available_models', return_value=[]), \
                        patch('workflow_lib.limits.settings_for', return_value={}):
                    proposal = review_command.dispatch(parsed)
                self.assertEqual(proposal['selection']['host'], 'claude')
                self.assertIn(proposal['selection']['model'], shipped_mappings()['hosts']['claude']['models'])
                self.assertIn(proposal['reviewer_independence'], ('different-model', 'same-model'))
                self.assertTrue(proposal['rationale'])

    def test_one_run_item_branch_acceptance_with_a_single_approval(self):
        # The orchestrator fixtures drive item review only; they stop at the branch step with no approval stop.
        from test_declared_effort_reviewers import claude_walkthrough
        import copy
        walk = claude_walkthrough(2)
        self.assertEqual(walk['result']['next_action']['scope']['role'], 'branch', walk['result'])
        self.assertEqual(len(walk['run']['review_model_authorizations']), 1)
        run = copy.deepcopy(walk['run'])
        run['review_model_authorizations'] = {}
        run['review_model_revocations'] = {}
        run['model_receipts'] = {k: v for k, v in run['model_receipts'].items() if not v.get('review_authorization_hash')}
        run['reviews'] = {}
        reviewer, proposal = propose(run, data_for({**binding('writer', 'claude'), 'run_id': 'run'}), available=[], binding_id='writer')
        run = auth.record_authorization(run, {'proposal': proposal, 'confirmed_hash': proposal['proposal_hash'], **HUMAN})
        self.assertEqual(len(run['review_model_authorizations']), 1)
        for scope in ({'role': 'item', 'perspective': 'code'}, {'role': 'branch', 'perspective': 'architecture'},
                      {'role': 'acceptance'}):
            self.assertEqual(auth.current_authorization(run, proposal['proposal_hash'],
                {**scope, 'host': 'claude', 'model': reviewer['model']})['confirmed_hash'], proposal['proposal_hash'])
        self.assertEqual(len(run['review_model_authorizations']), 1)

    def test_discovery_models_come_from_the_cached_binding_discovery(self):
        found = {'discovery': {'models': {'claude-opus-5-5': 'available', 'claude-sonnet-5-5': 'available', 'gone': 'unavailable'}}}
        with patch('workflow_lib.native_runtime.discover', return_value=found) as discover:
            models = review_proposals.available_models(Path('/control'), binding('impl', 'claude'), {'x': 1})
        self.assertEqual(models, ['claude-opus-5-5', 'claude-sonnet-5-5'])
        discover.assert_called_once_with(Path('/control'), binding('impl', 'claude'), refresh=False, data={'x': 1})


if __name__ == '__main__':
    unittest.main()
