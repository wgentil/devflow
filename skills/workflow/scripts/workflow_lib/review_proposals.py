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
    from .limits import settings_for
    from .reviewer_selection import select_reviewer
    bindings = data.get('host_bindings', {})
    binding = bindings.get(binding_id) if binding_id else None
    if not (isinstance(binding, dict) and binding.get('run_id') == run.get('id') and binding.get('role') == 'implementer'):
        raise _blocked('A shipped mapping needs --binding-id naming this run\'s implementer binding.',
                       blocker_ids=['binding:implementer-binding-required'], binding='implementer-required')
    host = selection.get('host', binding['host'])
    reviewer_binding = binding
    if host != binding['host']:
        # Cross-harness is an explicit opt-in on a host the run already has an authorized binding on.
        reviewer_binding = next((b for b in bindings.values() if isinstance(b, dict) and b.get('run_id') == run.get('id')
                                 and b.get('host') == host and b.get('status', 'active') == 'active'), None)
        if reviewer_binding is None:
            raise _blocked('Cross-harness review needs an authorized binding on host ' + str(host) + ' in this run.',
                           blocker_ids=['binding:cross-harness-host-binding-required'], host=host, binding='cross-harness-required')
    settings = settings_for(data)
    if settings.get('unavailable'):
        raise WorkflowError('SETTINGS_UNAVAILABLE', 'The project settings cannot be read: ' + str(settings.get('reason')))
    require = (settings.get('review') or {}).get('require_different_model', False)
    try:
        return select_reviewer(run, host, implementer_model(run, binding['binding_id']),
                               available_models(root, reviewer_binding, data), require_different=require,
                               implementer_host=binding['host'])
    except WorkflowError as exc:
        if exc.details.get('discovery') == 'unavailable':  # name the binding whose discovery to refresh
            exc.details.update(binding_id=reviewer_binding['binding_id'], revision=reviewer_binding['revision'])
        raise
