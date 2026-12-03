"""Live source/protection observation. Never called by historical reducers."""

from .action_policy import enforcement_version
from pathlib import Path
from .document_units import digest
from .store import WorkflowError


def source_observation(subject: dict, fingerprints: dict | None = None) -> dict:
    if subject.get('standalone_scope'):
        from .standalone_reviews import snapshot_observation
        return snapshot_observation(subject)
    from .evidence import memoized_fingerprint
    repositories = subject.get('repositories', {})
    if not repositories:
        raise WorkflowError('SOURCE_OBSERVATION_REQUIRED', 'Registered repositories required for current source identity.')
    snapshots = {key: memoized_fingerprint(fingerprints, Path(row['location'])) for key,row in repositories.items()}
    return {'snapshots': snapshots, 'source_identity': digest(snapshots)}


def assert_source_current(subject: dict, fingerprints: dict | None = None) -> None:
    if enforcement_version(subject) is None: return
    observed = source_observation(subject, fingerprints)
    if observed['source_identity'] != subject.get('source_identity'):
        raise WorkflowError('SOURCE_BINDING_STALE', 'Observe current source and renew affected evidence before acceptance.')


def protection_observations(subject: dict) -> dict:
    if enforcement_version(subject) is None: return {}
    from .protected_changes import observe_protected_changes, validate_protected_changes
    protections = subject.get('protected_inventories')
    if not isinstance(protections, dict) or set(protections) != set(subject.get('repositories', {})):
        missing = sorted(set(subject.get('repositories', {})) - set(protections if isinstance(protections, dict) else {}))
        raise WorkflowError('PROTECTION_INVENTORY_REQUIRED', 'Declare the governing protection inventory for every repository.',
                            {'repo_ids': missing} if missing else None)
    observations = {}
    for key,row in protections.items():
        observations[key] = observe_protected_changes(Path(subject['repositories'][key]['location']), row['inventory'], row['baseline'])
    return observations


def assert_protection_current(subject: dict) -> dict:
    if enforcement_version(subject) is None:return {}
    from .protection_receipts import make_receipts
    return make_receipts(subject, protection_observations(subject), live=True)


def assert_registered_repositories(subject:dict,data:dict)->None:
    """Execution cannot silently switch the run's declared physical source."""
    if enforcement_version(subject) is None:return
    for key,row in subject.get('repositories',{}).items():
        current=data.get('repositories',{}).get(key,{})
        if not current.get('location') or Path(current['location']).resolve()!=Path(row['location']).resolve():
            raise WorkflowError('REPOSITORY_BINDING_CHANGED','Registered repository location differs from this bound run; explicitly reconcile scope before execution.')
