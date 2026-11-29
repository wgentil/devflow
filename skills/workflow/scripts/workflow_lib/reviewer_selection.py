"""AUT-8: pick a shipped reviewer mapping from explicit inputs. Pure: no store, settings or discovery reads."""
import json
from copy import deepcopy
from functools import lru_cache

from .releases import PACKAGE_ROOT
from .store import WorkflowError

SETTING = 'review.require_different_model'


@lru_cache(maxsize=1)
def _mappings():
    return json.loads((PACKAGE_ROOT / 'definitions/reviewer-mappings.json').read_text(encoding='utf-8'))


def shipped_mappings():
    return deepcopy(_mappings())


def _refuse(message, **details):
    raise WorkflowError('REVIEW_AUTHORIZATION_BLOCKED', message, details)


def select_reviewer(run: dict, host: str, implementer_model: str | None, available: list,
                    *, require_different: bool, implementer_host: str | None = None) -> dict:
    """The shipped reviewer for ``host``. ``available`` is the host's cached discovery list (possibly empty).

    A model discovery did not list is never chosen. An empty list falls back to the implementer's own model.
    ``implementer_host`` differing from ``host`` records cross-harness; the caller has already confirmed that the
    run holds an authorized binding on ``host``."""
    mapping = _mappings()
    entry = mapping['hosts'].get(host)
    if not isinstance(run, dict) or entry is None:
        _refuse('No shipped reviewer mapping exists for host ' + repr(host) + '.', host=host)
    listed = [m for m in (available or []) if isinstance(m, str)]
    candidates = [m for m in entry['models'] if m in listed]
    base = {'host': host, 'provider': entry['provider'], 'effort': mapping['effort'], 'profile': mapping['profile']}
    cross = implementer_host is not None and implementer_host != host

    def result(model, independence, rationale):
        return {**base, 'model': model, 'independence': independence, 'rationale': rationale}

    if cross:
        if not candidates:
            _refuse('Discovery lists no shipped model for host ' + host + '; refresh discovery before selecting it.',
                    host=host, discovery='unavailable')
        return result(candidates[0], 'cross-harness',
                      f'Reviewer host {host} differs from implementer host {implementer_host}; first listed shipped model.')
    if implementer_model is None and not candidates:
        _refuse('No listed reviewer model and the implementer model is unknown; refresh host discovery.',
                host=host, discovery='unavailable')
    different = [m for m in candidates if m != implementer_model]
    if different and implementer_model is not None:
        return result(different[0], 'different-model',
                      f'{different[0]} is the first listed shipped model that differs from implementer model {implementer_model}.')
    if implementer_model is None:
        return result(candidates[0], 'same-model',
                      'The implementer model is unknown, so independence of model is not established; first listed shipped model.')
    if available and implementer_model not in listed:
        _refuse('Discovery does not list the implementer model or a shipped model for host ' + host + '.',
                host=host, discovery='unavailable')
    if require_different:
        _refuse('Only one capable model is available and ' + SETTING + ' requires a different one.',
                setting=SETTING, host=host, blocker_ids=['setting:' + SETTING])
    why = ('Discovery listed no models, so ' if not listed else 'No other shipped model is listed, so ')
    return result(implementer_model, 'same-model', why + 'the reviewer uses the implementer model ' + implementer_model + ' at the required effort.')


def expand_shipped(selection: dict, reviewer: dict) -> dict:
    """The exact selection a shipped mapping stands for, with the roles and perspectives the human asked for."""
    from .review_authorizations import need
    need(isinstance(selection, dict) and selection.get('mapping') == 'shipped'
         and set(selection) <= {'mapping', 'roles', 'perspectives', 'host'} and {'roles', 'perspectives'} <= set(selection)
         and isinstance(reviewer, dict), 'A shipped mapping names only roles and perspectives (and optionally a host).')
    return {'host': reviewer['host'], 'provider': reviewer['provider'], 'model': reviewer['model'],
            'profile': reviewer['profile'], 'effort': reviewer['effort'],
            'roles': selection['roles'], 'perspectives': selection['perspectives']}
