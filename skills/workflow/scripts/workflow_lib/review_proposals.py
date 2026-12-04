"""AUT-8 command layer: gather the explicit inputs of `select_reviewer`. The selection itself stays pure."""
from pathlib import Path

from .store import WorkflowError


def _blocked(message, **details):
    return WorkflowError('REVIEW_AUTHORIZATION_BLOCKED', message, details)


def implementer_model(run, binding_id):
    """observed.model of the latest model receipt scoped to the implementer's binding; None when unknown.

    The latest receipt decides: an unobserved model (None) is unknown, never an older receipt's model.
    Backend re-pin records are not model receipts."""
    from .backend_pin import is_repin
    for receipt in reversed(list((run.get('model_receipts') or {}).values())):
        scope = receipt.get('scope') if isinstance(receipt, dict) else None
        if is_repin(receipt) or not (isinstance(scope, dict) and scope.get('binding_id') == binding_id):
            continue
        observed = receipt.get('observed')
        model = observed.get('model') if isinstance(observed, dict) else None
        return model if isinstance(model, str) and model else None
    return None


def _observed_models(run, binding_id):
    """Every model a binding-scoped, non-repin receipt of ``binding_id`` observed, in receipt order, without repeats."""
    from .backend_pin import is_repin
    seen = []
    for receipt in (run.get('model_receipts') or {}).values():
        scope = receipt.get('scope') if isinstance(receipt, dict) else None
        if is_repin(receipt) or not (isinstance(scope, dict) and scope.get('binding_id') == binding_id):
            continue
        observed = receipt.get('observed')
        model = observed.get('model') if isinstance(observed, dict) else None
        if isinstance(model, str) and model and model not in seen:
            seen.append(model)
    return seen


def implementer_evidence(run, binding):
    """(model, evidence class) of the implementer: 'observed' from its latest model receipt; else the model its host
    attach declared (ruling AU4: 'declared', never observed); else (None, 'unknown').

    Review I1 (task 27d): the declared model is a fallback only. It is used only when no binding-scoped, non-repin
    receipt ever observed a model. A declared value that differs from any observed model is refused, naming both; when
    a receipt observed a model but the latest did not, the model is unknown, as before."""
    binding = binding if isinstance(binding, dict) else {}
    declared = binding.get('declared_model')
    declared = declared if isinstance(declared, str) and declared else None
    observed_models = _observed_models(run, binding.get('binding_id'))
    if declared is not None and any(model != declared for model in observed_models):
        raise _blocked('The implementer binding declared model ' + declared + ' at host attach, but its receipts observed '
                       + ', '.join(observed_models) + '. A declared model never overrides an observed one.',
                       blocker_ids=['binding:declared-model-differs'], declared_model=declared,
                       observed_models=observed_models)
    observed = implementer_model(run, binding.get('binding_id'))
    if observed:
        return observed, 'observed'
    if observed_models:
        return None, 'unknown'
    if declared is not None:
        return declared, 'declared'
    return None, 'unknown'


OPT_OUT_NOTE = ('The host declared its implementer model unknown (explicit opt-out at review model-proposal), so the '
                'reviewer\'s independence of model rests on that statement.')


def require_implementer_model(run, binding, reviewer_host, opt_out: bool):
    """Task 27h (CX2-F2, ruling HB5): a reviewer on the implementer's own host is compared with the implementer model.
    When no receipt of the implementer binding ever observed a model and its host attach declared none, the proposal
    needs that declaration (the AU4 `declared_model` route) or the explicit opt-out, which the proposal then states.
    Returns the note the proposal's rationale carries, or None."""
    if not isinstance(binding, dict) or binding.get('host') != reviewer_host:
        return None
    if _observed_models(run, binding.get('binding_id')) or isinstance(binding.get('declared_model'), str) and binding['declared_model']:
        return None
    if opt_out:
        return OPT_OUT_NOTE
    raise WorkflowError('IMPLEMENTER_MODEL_UNDECLARED',
                        'No receipt of implementer binding ' + str(binding.get('binding_id')) + ' observed its model and its '
                        'host attach declared none: refresh the attachment with declared_model, or state explicitly that '
                        'the model is unknown.',
                        {'binding_id': binding.get('binding_id'), 'revision': binding.get('revision'),
                         'host': binding.get('host'), 'run_id': run.get('id')})


def issued_claims(root, data, run, proposal) -> list:
    """Task 27h round 1 (HC1, the re-derive route of HB6): the (independence, rationale) pairs DevFlow issues for this
    proposal's selection now, from the run's active implementer binding and the proposal's explicit opt-out. A shipped
    selection is re-derived with the selected model as the only listed one, and with none (an empty discovery), so no
    discovery is read; a named selection exactly as `review model-proposal` derives it."""
    from .review_authorizations import NAMED_SCHEMA
    from .reviewer_selection import DECLARED_NOTE, select_reviewer
    selection = proposal['selection']
    binding = _implementer_binding(data, run, None, required=False)
    note = require_implementer_model(run, binding, selection.get('host'), proposal.get('implementer_model_unknown') is True)
    suffix = (' ' + note) if note else ''
    if proposal.get('schema_version') == NAMED_SCHEMA:
        named = named_reviewer(root, data, run, selection, None)
        return [(named['independence'], named['rationale'] + suffix)]
    if binding is None:
        return []
    model, evidence = implementer_evidence(run, binding)
    claims = []
    for available in ([selection.get('model')], []):
        try:
            chosen = select_reviewer(run, selection.get('host'), model, available, require_different=_require_different(data),
                                     implementer_host=binding.get('host'))
        except WorkflowError:
            continue
        if chosen.get('model') != selection.get('model'):
            continue
        rationale = chosen['rationale'] + (f' Implementer model {model} {DECLARED_NOTE}.' if evidence == 'declared' else '')
        claims.append((chosen['independence'], rationale + suffix))
    return claims


def require_issued_claims(root, data, run, proposal) -> None:
    """Refuse REVIEW_PROPOSAL_NOT_ISSUED when a proposal that records a reviewer independence and rationale claims
    anything DevFlow would not issue for it now (a host-edited, re-digested rationale, say). Nothing is stored at
    proposal time: the claim is re-derived."""
    if not (isinstance(proposal, dict) and isinstance(proposal.get('selection'), dict)):
        return
    def refuse(message):
        raise WorkflowError('REVIEW_PROPOSAL_NOT_ISSUED', message, {'run_id': run.get('id'),
                                                                    'proposal_hash': proposal.get('proposal_hash')})
    if 'rationale' not in proposal:
        # Round 2 (R1-I1): a schema-1 named proposal records no claim, so it cannot stand in for the claim DevFlow
        # issues when the run's implementer is on the reviewer's host (a downgraded or hand-built proposal).
        binding = _implementer_binding(data, run, None, required=False)
        if isinstance(binding, dict) and binding.get('host') == proposal['selection'].get('host'):
            refuse('This proposal records no reviewer independence or rationale, but DevFlow issues one for its '
                   'selection: prepare the proposal again with review model-proposal and show that to the person.')
        return
    if proposal.get('implementer_model_unknown') is True:
        # Round 2 (R1-m1): the opt-out is admitted only while no implementer model is observed or declared.
        binding = _implementer_binding(data, run, None, required=False)
        try:
            known = require_implementer_model(run, binding, proposal['selection'].get('host'), False) is None
        except WorkflowError:
            known = False
        if known:
            refuse('The proposal says the implementer model is unknown, but it is observed or declared: prepare the '
                   'proposal again without --implementer-model-unknown.')
    claims = issued_claims(root, data, run, proposal)
    if (proposal.get('reviewer_independence'), proposal.get('rationale')) not in claims:
        raise WorkflowError('REVIEW_PROPOSAL_NOT_ISSUED',
                            'The proposal\'s reviewer independence or rationale is not what DevFlow issues for its '
                            'selection now: prepare the proposal again with review model-proposal and show that to the '
                            'person.', {'run_id': run.get('id'), 'proposal_hash': proposal.get('proposal_hash'),
                                        'issued': [{'independence': i, 'rationale': r} for i, r in claims]})


def _implementer_binding(data, run, binding_id, *, required):
    bindings = data.get('host_bindings', {})
    if binding_id or required:
        binding = bindings.get(binding_id) if binding_id else None
        if not (isinstance(binding, dict) and binding.get('run_id') == run.get('id') and binding.get('role') == 'implementer'):
            raise _blocked('A shipped mapping needs --binding-id naming this run\'s implementer binding.'
                           if required else '--binding-id must name this run\'s implementer binding.',
                           blocker_ids=['binding:implementer-binding-required'], binding='implementer-required')
        return binding
    return next((b for b in bindings.values() if isinstance(b, dict) and b.get('run_id') == run.get('id')
                 and b.get('role') == 'implementer' and b.get('status', 'active') == 'active'), None)


def _require_different(data):
    from .limits import settings_for
    settings = settings_for(data)
    if settings.get('unavailable'):
        raise WorkflowError('SETTINGS_UNAVAILABLE', 'The project settings cannot be read: ' + str(settings.get('reason')))
    return (settings.get('review') or {}).get('require_different_model', False)


def named_reviewer(root: Path, data: dict, run: dict, selection: dict, binding_id):
    """Task 27d W4-F2: a human-named model's independence and rationale, compared with the implementer the way the
    shipped path compares, and refused under review.require_different_model the same way. Without --binding-id the
    run's active implementer binding is compared; with none, the implementer model is unknown."""
    from .reviewer_selection import named_independence
    binding = _implementer_binding(data, run, binding_id, required=False)
    model, evidence = implementer_evidence(run, binding) if binding else (None, 'unknown')
    return named_independence(selection.get('model'), selection.get('host'), model, require_different=_require_different(data),
                              implementer_host=binding.get('host') if binding else None, evidence=evidence)


def available_models(root, binding, data):
    """The model list of the binding's cached discovery; empty when discovery is unavailable."""
    from . import native_runtime
    try:
        found = native_runtime.discover(root, binding, refresh=False, data=data)
        models = (found.get('discovery') or {}).get('models') or {}
    except Exception:  # an unreadable host is an empty list (ruling), never a guess
        return []
    names = models if isinstance(models, list) else [m for m, state in models.items() if state == 'available']
    return [m for m in names if isinstance(m, str)]


def shipped_reviewer(root: Path, data: dict, run: dict, selection: dict, binding_id):
    from .reviewer_selection import DECLARED_NOTE, select_reviewer
    bindings = data.get('host_bindings', {})
    binding = _implementer_binding(data, run, binding_id, required=True)
    host = selection.get('host', binding['host'])
    reviewer_binding = binding
    if host != binding['host']:
        # Cross-harness is an explicit opt-in on a host the run already has an authorized binding on.
        reviewer_binding = next((b for b in bindings.values() if isinstance(b, dict) and b.get('run_id') == run.get('id')
                                 and b.get('host') == host and b.get('status', 'active') == 'active'), None)
        if reviewer_binding is None:
            raise _blocked('Cross-harness review needs an authorized binding on host ' + str(host) + ' in this run.',
                           blocker_ids=['binding:cross-harness-host-binding-required'], host=host, binding='cross-harness-required')
    require = _require_different(data)
    model, evidence = implementer_evidence(run, binding)
    try:
        reviewer = select_reviewer(run, host, model, available_models(root, reviewer_binding, data),
                                   require_different=require, implementer_host=binding['host'])
        if evidence == 'declared':  # ruling AU4: say that the implementer model was declared, not observed
            reviewer['rationale'] += f' Implementer model {model} {DECLARED_NOTE}.'
        return reviewer
    except WorkflowError as exc:
        if exc.details.get('discovery') == 'unavailable':  # name the binding whose discovery to refresh
            exc.details.update(binding_id=reviewer_binding['binding_id'], revision=reviewer_binding['revision'])
        raise
