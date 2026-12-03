"""Task 27d W4-F2: a human-named reviewer proposal records reviewer independence like a shipped one.

Walkthrough4: the human-named proposal (claude-sonnet-5-5) recorded no `reviewer_independence` and never read
`review.require_different_model`. A named proposal now uses the shipped path's comparison and setting, under a versioned
proposal schema (recorded proposals still replay). Ruling AU4: `host attach` may declare the host's own model
(`declared_model`, evidence class `declared`), which the implementer-model lookup uses when no receipt observed one."""
import argparse
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/workflow/scripts'))
sys.path.insert(0, str(ROOT / 'tests'))
from test_shipped_reviewer_mappings import HUMAN, SHIPPED, binding, data_for, run_with_receipts  # noqa: E402
from test_review_authorizations import subject  # noqa: E402
from test_refusal_recovery import CTX, assert_entry_parses  # noqa: E402
from workflow_lib import review_authorizations as auth  # noqa: E402
from workflow_lib import review_proposals  # noqa: E402
from workflow_lib.recovery import attach  # noqa: E402
from workflow_lib.store import WorkflowError  # noqa: E402

SETTING = 'review.require_different_model'


def named(model='claude-sonnet-5-5'):
    return {'host': 'claude', 'provider': 'anthropic', 'model': model, 'profile': 'deep-reasoning', 'effort': 'high',
            'roles': ['item', 'branch', 'acceptance', 'pr'], 'perspectives': ['code', 'test', 'architecture', 'security']}


def propose_named(run, data, selection, *, require=False, binding_id='impl'):
    with patch('workflow_lib.limits.settings_for', return_value={'review': {'require_different_model': require}}):
        reviewer = review_proposals.named_reviewer(Path('/control'), data, run, selection, binding_id)
    return reviewer, auth.propose_authorization(run, selection, independence=reviewer)


class NamedProposalIndependence(unittest.TestCase):
    def test_a_named_model_that_differs_from_the_observed_implementer_is_different_model(self):
        run = run_with_receipts(('impl', 'claude-opus-5-5'))
        reviewer, proposal = propose_named(run, data_for(binding('impl', 'claude')), named())
        self.assertEqual(proposal['reviewer_independence'], 'different-model')
        self.assertIn('claude-opus-5-5', proposal['rationale'])
        self.assertIn('observed', proposal['rationale'])
        self.assertEqual(proposal['schema_version'], 2)
        recorded = auth.record_authorization(run, {'proposal': proposal, 'confirmed_hash': proposal['proposal_hash'], **HUMAN})
        self.assertEqual(auth._shipped_facts(recorded, proposal['proposal_hash']),
                         {'reviewer_independence': 'different-model', 'rationale': proposal['rationale']})

    def test_a_named_implementer_model_is_refused_when_a_different_model_is_required(self):
        run = run_with_receipts(('impl', 'claude-sonnet-5-5'))
        _, proposal = propose_named(run, data_for(binding('impl', 'claude')), named())
        self.assertEqual(proposal['reviewer_independence'], 'same-model')
        with self.assertRaises(WorkflowError) as caught:
            propose_named(run, data_for(binding('impl', 'claude')), named(), require=True)
        exc = caught.exception
        self.assertEqual(exc.code, 'REVIEW_AUTHORIZATION_BLOCKED')
        self.assertEqual(exc.details['setting'], SETTING)
        self.assertIn(SETTING, exc.message)
        entry = attach(exc.code, exc.details, CTX)['recovery'][0]
        # Review N1 (round 4): a person decides; no agent settings change turns the gate off.
        self.assertEqual((entry['kind'], entry['decision']), ('human-decision', 'reviewer-authorization'))
        assert_entry_parses(self, entry)

    def test_an_unknown_implementer_model_is_refused_when_a_different_model_is_required(self):
        run = run_with_receipts()
        _, proposal = propose_named(run, data_for(binding('impl', 'claude')), named())
        self.assertEqual(proposal['reviewer_independence'], 'same-model')
        self.assertIn('unknown', proposal['rationale'])
        with self.assertRaises(WorkflowError) as caught:
            propose_named(run, data_for(binding('impl', 'claude')), named(), require=True)
        self.assertEqual(caught.exception.details['setting'], SETTING)

    def test_without_a_binding_id_the_runs_implementer_binding_is_compared(self):
        run = run_with_receipts(('impl', 'claude-opus-5-5'))
        _, proposal = propose_named(run, data_for(binding('impl', 'claude')), named(), binding_id=None)
        self.assertEqual(proposal['reviewer_independence'], 'different-model')

    def test_recorded_proposals_still_replay(self):
        plain = auth.propose_authorization(subject(), {**named(), 'host': 'codex', 'provider': 'openai', 'model': 'm'})
        self.assertEqual(plain['schema_version'], 1)
        self.assertNotIn('reviewer_independence', plain)
        auth._proposal_current(subject(), plain)
        run = run_with_receipts(('impl', 'claude-opus-5-5'))
        _, proposal = propose_named(run, data_for(binding('impl', 'claude')), named())
        auth._proposal_current(run, proposal)
        for broken in ({k: v for k, v in proposal.items() if k != 'rationale'},
                       {k: v for k, v in proposal.items() if k not in auth.SHIPPED_FIELDS}, {**proposal, 'schema_version': 3}):
            broken = {**broken, 'proposal_hash': auth.digest({k: v for k, v in broken.items() if k != 'proposal_hash'})}
            with self.subTest(keys=sorted(broken)), self.assertRaises(WorkflowError):
                auth._proposal_current(run, broken)

    def test_the_model_proposal_command_records_independence_for_a_named_model(self):
        from test_declared_effort_reviewers import claude_walkthrough
        from commands import review as review_command
        import json
        walk = claude_walkthrough(2)
        path = Path(walk['base']) / 'named-input.json'
        path.write_text(json.dumps(named()))
        parsed = argparse.Namespace(review_command='model-proposal', root=str(walk['root']), run_id='run',
                                    input=str(path), binding_id=None)
        with patch('workflow_lib.limits.settings_for', return_value={}):
            proposal = review_command.dispatch(parsed)
        self.assertEqual(proposal['reviewer_independence'], 'different-model')  # the walkthrough observed its coder
        self.assertIn('claude-fixture-coder', proposal['rationale'])
        path.write_text(json.dumps(named('claude-fixture-coder')))
        with patch('workflow_lib.limits.settings_for', return_value={'review': {'require_different_model': True}}), \
                self.assertRaises(WorkflowError) as caught:
            review_command.dispatch(parsed)
        self.assertEqual(caught.exception.details['setting'], SETTING)


class DeclaredImplementerModel(unittest.TestCase):
    def test_host_attach_records_a_declared_model_for_the_implementer(self):
        from test_hosts import attachment, host_state
        from workflow_lib.hosts import apply_host_event
        state = host_state()
        record = apply_host_event(state, 'attach', attachment(declared_model='claude-opus-5-5'))
        self.assertEqual(record['declared_model'], 'claude-opus-5-5')
        for bad in ('', 7, None):
            with self.subTest(bad=bad), self.assertRaises(WorkflowError):
                apply_host_event(host_state(), 'attach', attachment(declared_model=bad))

    def test_a_declared_model_makes_a_different_model_shipped_default(self):
        from test_shipped_reviewer_mappings import propose
        run = run_with_receipts()
        data = data_for(binding('impl', 'claude', declared_model='claude-opus-5-5'))
        self.assertEqual(review_proposals.implementer_evidence(run, data['host_bindings']['impl']),
                         ('claude-opus-5-5', 'declared'))
        reviewer, proposal = propose(run, data, available=[])
        self.assertEqual((reviewer['model'], reviewer['independence']), ('claude-sonnet-5-5', 'different-model'))
        self.assertIn('declared', proposal['rationale'])
        self.assertIn('not observed', proposal['rationale'])

    def test_an_observed_receipt_wins_over_the_declared_model(self):
        run = run_with_receipts(('impl', 'claude-sonnet-5-5'))
        data = data_for(binding('impl', 'claude', declared_model='claude-sonnet-5-5'))  # agrees: the observed one is used
        self.assertEqual(review_proposals.implementer_evidence(run, data['host_bindings']['impl']),
                         ('claude-sonnet-5-5', 'observed'))
        _, proposal = propose_named(run, data, named())
        self.assertEqual(proposal['reviewer_independence'], 'same-model')
        # Round 3 (I1): a declaration that differs from an observed model is refused, not silently outranked.
        differing = data_for(binding('impl', 'claude', declared_model='claude-opus-5-5'))
        with self.assertRaises(WorkflowError):
            review_proposals.implementer_evidence(run, differing['host_bindings']['impl'])

    def test_the_named_rationale_says_the_model_was_declared(self):
        run = run_with_receipts()
        data = data_for(binding('impl', 'claude', declared_model='claude-opus-5-5'))
        _, proposal = propose_named(run, data, named())
        self.assertEqual(proposal['reviewer_independence'], 'different-model')
        self.assertIn('declared at host attach, not observed', proposal['rationale'])


if __name__ == '__main__':
    unittest.main()
