"""Task 27d round 3, I1 and M5: a declared implementer model is a fallback, never an override, and never rewritten.

I1: the attach-time `declared_model` is used only when no binding-scoped, non-repin receipt ever observed a model. A
declared value that differs from any observed one is refused, naming both, on the named path and in shipped_reviewer.
M5: `declared_model` is immutable across a host attach refresh or resume (27f AX8: a missing one may be added once); a changed value is refused, an omitted one
keeps the original."""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/workflow/scripts'))
sys.path.insert(0, str(ROOT / 'tests'))
from test_shipped_reviewer_mappings import binding, data_for, propose  # noqa: E402
from test_task27d_named_independence import named, propose_named  # noqa: E402
from workflow_lib import review_proposals  # noqa: E402
from workflow_lib.store import WorkflowError  # noqa: E402


def observed_then_unobserved():
    from test_shipped_reviewer_mappings import run_with_receipts
    run = run_with_receipts(('impl', 'claude-opus-5-5'))
    run['model_receipts']['later'] = {'scope': {'binding_id': 'impl'}, 'observed': None}  # an interrupted call
    return run


class DeclaredIsAFallback(unittest.TestCase):
    def test_a_declared_model_that_differs_from_an_earlier_observed_one_is_refused(self):
        run = observed_then_unobserved()
        data = data_for(binding('impl', 'claude', declared_model='claude-sonnet-5-5'))
        with self.assertRaises(WorkflowError) as caught:
            review_proposals.implementer_evidence(run, data['host_bindings']['impl'])
        self.assertEqual(caught.exception.details['declared_model'], 'claude-sonnet-5-5')
        self.assertEqual(caught.exception.details['observed_models'], ['claude-opus-5-5'])
        for require in (False, True):
            with self.subTest(path='named', require=require), self.assertRaises(WorkflowError):
                propose_named(run, data, named('claude-opus-5-5'), require=require)
            with self.subTest(path='shipped', require=require), self.assertRaises(WorkflowError):
                propose(run, data, available=[], require=require)

    def test_an_earlier_observed_model_with_no_declaration_stays_unknown(self):
        run = observed_then_unobserved()
        data = data_for(binding('impl', 'claude'))
        self.assertEqual(review_proposals.implementer_evidence(run, data['host_bindings']['impl']), (None, 'unknown'))
        _, proposal = propose_named(run, data, named('claude-opus-5-5'))
        self.assertNotEqual(proposal['reviewer_independence'], 'different-model')
        with self.assertRaises(WorkflowError):
            propose_named(run, data, named('claude-opus-5-5'), require=True)

    def test_a_matching_declaration_after_an_observed_model_is_not_used(self):
        run = observed_then_unobserved()
        data = data_for(binding('impl', 'claude', declared_model='claude-opus-5-5'))
        self.assertEqual(review_proposals.implementer_evidence(run, data['host_bindings']['impl']), (None, 'unknown'))

    def test_a_declaration_differing_from_the_latest_observed_model_is_refused(self):
        from test_shipped_reviewer_mappings import run_with_receipts
        run = run_with_receipts(('impl', 'claude-opus-5-5'))
        data = data_for(binding('impl', 'claude', declared_model='claude-sonnet-5-5'))
        with self.assertRaises(WorkflowError):
            review_proposals.implementer_evidence(run, data['host_bindings']['impl'])

    def test_with_no_observed_receipt_the_declaration_is_used(self):
        from test_shipped_reviewer_mappings import run_with_receipts
        run = run_with_receipts()
        run['model_receipts'] = {'r': {'scope': {'binding_id': 'impl'}, 'observed': None}}
        data = data_for(binding('impl', 'claude', declared_model='claude-opus-5-5'))
        self.assertEqual(review_proposals.implementer_evidence(run, data['host_bindings']['impl']),
                         ('claude-opus-5-5', 'declared'))


class DeclaredIsImmutable(unittest.TestCase):
    def attached(self, **extra):
        from test_hosts import attachment, host_state
        from workflow_lib.hosts import apply_host_event
        state = host_state()
        record = apply_host_event(state, 'attach', attachment(declared_model='claude-opus-5-5'))
        return state, record

    def test_a_refresh_cannot_change_the_declared_model(self):
        from test_hosts import attachment
        from workflow_lib.hosts import apply_host_event
        state, record = self.attached()
        with self.assertRaises(WorkflowError):
            apply_host_event(state, 'attach', attachment(declared_model='claude-sonnet-5-5', refresh=True, revision=record['revision']))
        self.assertEqual(state['host_bindings']['b1']['declared_model'], 'claude-opus-5-5')

    def test_a_refresh_that_omits_it_keeps_the_original(self):
        from test_hosts import attachment
        from workflow_lib.hosts import apply_host_event
        state, record = self.attached()
        refreshed = apply_host_event(state, 'attach', attachment(refresh=True, revision=record['revision']))
        self.assertEqual(refreshed['declared_model'], 'claude-opus-5-5')
        self.assertEqual(state['host_bindings']['b1']['declared_model'], 'claude-opus-5-5')

    def test_a_resume_follows_the_same_rule(self):
        from test_hosts import attachment
        from workflow_lib.hosts import apply_host_event
        state, record = self.attached()
        detached = apply_host_event(state, 'detach', {'binding_id': 'b1', 'revision': record['revision']})
        with self.assertRaises(WorkflowError):
            apply_host_event(state, 'attach', attachment(declared_model='claude-sonnet-5-5', resume=True, revision=detached['revision']))
        resumed = apply_host_event(state, 'attach', attachment(resume=True, revision=detached['revision']))
        self.assertEqual(resumed['declared_model'], 'claude-opus-5-5')

    def test_a_refresh_may_add_a_declaration_once(self):
        # Task 27f G7 (ruling AX8): adding one to a binding that has none is allowed once; changing it is not.
        from test_hosts import attachment, host_state
        from workflow_lib.hosts import apply_host_event
        state = host_state()
        record = apply_host_event(state, 'attach', attachment())
        added = apply_host_event(state, 'attach', attachment(declared_model='claude-opus-5-5', refresh=True, revision=record['revision']))
        self.assertEqual(added['declared_model'], 'claude-opus-5-5')
        with self.assertRaises(WorkflowError):
            apply_host_event(state, 'attach', attachment(declared_model='claude-sonnet-5-5', refresh=True, revision=added['revision']))


if __name__ == '__main__':
    unittest.main()
