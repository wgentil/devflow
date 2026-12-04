"""AUT-8: pick a shipped reviewer mapping from explicit inputs. Pure: no store, settings or discovery reads."""
import json
from copy import deepcopy
from functools import lru_cache

from .releases import PACKAGE_ROOT
from .store import WorkflowError

SETTING = 'review.require_different_model'
PRELAUNCH_UNLISTED_HOSTS = {'claude'}  # discovery lists no models before launch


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
    # A host that lists no models before launch (Claude) offers its shipped models; any other host offers the
    # shipped models its discovery also lists. A model that is neither shipped nor discovered is never chosen.
    prelaunch = host in PRELAUNCH_UNLISTED_HOSTS
    listed = [m for m in (available or []) if isinstance(m, str)]
    candidates = list(entry['models']) if prelaunch else [m for m in entry['models'] if m in listed]
    base = {'host': host, 'provider': entry['provider'], 'effort': mapping['effort'], 'profile': mapping['profile']}
    cross = implementer_host is not None and implementer_host != host

    def result(model, independence, rationale):
        return {**base, 'model': model, 'independence': independence, 'rationale': rationale}

    def same(model):
        return model == implementer_model  # exact: shipped IDs are the concrete IDs the host reports

    if cross:
        if not candidates:
            _refuse('Discovery lists no shipped model for host ' + host + '; refresh discovery before selecting it.',
                    host=host, discovery='unavailable')
        return result(candidates[0], 'cross-harness',
                      f'Reviewer host {host} differs from implementer host {implementer_host}; first available shipped model.')
    if implementer_model is None:
        if not candidates:
            _refuse('No listed reviewer model and the implementer model is unknown; refresh host discovery.',
                    host=host, discovery='unavailable')
        if require_different:
            _refuse('The implementer model is unknown, so a different reviewer model cannot be established and '
                    + SETTING + ' requires one.', setting=SETTING, host=host, blocker_ids=['setting:' + SETTING])
        return result(candidates[0], 'same-model',
                      'Reviewer chosen with implementer model unknown, so independence of model is not established; first available shipped model.')
    different = [m for m in candidates if not same(m)]
    if different:
        return result(different[0], 'different-model',
                      f'{different[0]} is the first available shipped model that differs from implementer model {implementer_model}.')
    if not prelaunch and listed and implementer_model in listed and implementer_model not in entry['models']:
        _refuse('The implementer model is listed but not shipped for host ' + host + ', so no shipped reviewer fits; '
                'propose a named model instead.', host=host, binding='named-model-required')
    if not prelaunch and (implementer_model not in entry['models'] or listed and implementer_model not in listed):
        _refuse('Neither a listed shipped model nor a shipped implementer model is available for host ' + host + '.',
                host=host, discovery='unavailable')
    if require_different:
        _refuse('Only one capable model is available and ' + SETTING + ' requires a different one.',
                setting=SETTING, host=host, blocker_ids=['setting:' + SETTING])
    why = ('Discovery listed no models, so ' if not listed and not prelaunch else 'No other shipped model is available, so ')
    return result(implementer_model, 'same-model', why + 'the reviewer uses the implementer model ' + implementer_model + ' at the required effort.')


DECLARED_NOTE = 'declared at host attach, not observed'


def named_independence(model: str, host: str, implementer_model: str | None, *, require_different: bool,
                       implementer_host: str | None = None, evidence: str = 'observed') -> dict:
    """Task 27d W4-F2: the independence of a named reviewer model (task 27h, ruling HB6: the rationale never says a person
    named it; that attribution comes only from the authorization's provenance), by the comparison ``select_reviewer`` uses
    (exact model equality, cross-harness when the hosts differ) and the same ``review.require_different_model`` rule.

    ``evidence`` is how the implementer model is known: 'observed' (its latest receipt) or 'declared' (host attach)."""
    source = DECLARED_NOTE if evidence == 'declared' else 'observed in its latest model receipt'

    def result(independence, rationale):
        return {'independence': independence, 'rationale': rationale}
    if implementer_host is not None and implementer_host != host:
        return result('cross-harness', f'Reviewer host {host} differs from implementer host {implementer_host}; '
                                       f'reviewer {model} named in the proposal input.')
    if implementer_model is None:
        if require_different:
            _refuse('The implementer model is unknown, so a different reviewer model cannot be established and '
                    + SETTING + ' requires one.', setting=SETTING, host=host, blocker_ids=['setting:' + SETTING])
        return result('same-model', f'Reviewer {model} (named in the proposal input) with implementer model unknown, so independence of '
                                    'model is not established.')
    if model == implementer_model:
        if require_different:
            _refuse('The named reviewer model ' + model + ' is the implementer model and ' + SETTING
                    + ' requires a different one.', setting=SETTING, host=host, blocker_ids=['setting:' + SETTING])
        return result('same-model', f'Reviewer {model} (named in the proposal input) is the implementer model ({source}).')
    return result('different-model', f'Reviewer {model} (named in the proposal input) differs from implementer model {implementer_model} '
                                     f'({source}).')


def expand_shipped(selection: dict, reviewer: dict) -> dict:
    """The exact selection a shipped mapping stands for, with the roles and perspectives the human asked for."""
    from .review_authorizations import need
    need(isinstance(selection, dict) and selection.get('mapping') == 'shipped'
         and set(selection) <= {'mapping', 'roles', 'perspectives', 'host'} and {'roles', 'perspectives'} <= set(selection)
         and isinstance(reviewer, dict), 'A shipped mapping names only roles and perspectives (and optionally a host).')
    return {'host': reviewer['host'], 'provider': reviewer['provider'], 'model': reviewer['model'],
            'profile': reviewer['profile'], 'effort': reviewer['effort'],
            'roles': selection['roles'], 'perspectives': selection['perspectives']}
