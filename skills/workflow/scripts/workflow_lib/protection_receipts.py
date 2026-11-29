"""Compact protected-content receipts, validated without live reads during replay."""
from copy import deepcopy
from .document_units import digest
from .protected_changes import validate_protected_changes, protected_content_hash, committed_equals_worktree
from .store import WorkflowError


def _require(ok, message):
    if not ok: raise WorkflowError('PROTECTION_RECEIPT_REQUIRED', message)


def _package_content(package):
    """Protected content hash per repository recorded in a review package, or None for an older package."""
    recorded = package.get('protected_content_hashes')
    if isinstance(recorded, dict) and recorded:
        return recorded
    observations = package.get('protection_observations')
    if isinstance(observations, dict) and observations:
        return {key: protected_content_hash(o) for key, o in observations.items()}
    return None


def independent_dispositions(subject: dict, hashes: set[str], *, live: bool, content: dict | None = None,
                           committed: bool = False) -> list[dict]:
    """``content`` maps repository to the current protected content hash; ``committed`` says every changed protected
    path is committed equal to its worktree, which lets a protected-change package outlive an unrelated worktree change."""
    wanted = set(content.values()) if content else set()
    from .stored_records import require_package
    from .review_enforcement import review_bindings_current
    implementers = set(subject.get('implementer_actors', [])) | {subject.get('actors', {}).get('implementer')}
    accepted = []
    for rows in subject.get('reviews', {}).values():
        for review in rows:
            stamps = review.get('protected_content_hashes') if isinstance(review.get('protected_content_hashes'), dict) else {}
            relevant = [d for d in review.get('protected_dispositions', [])
                        if d.get('observation_hash') in hashes or (wanted and stamps.get(d.get('observation_hash')) in wanted)]
            if not relevant: continue
            if (not review.get('actor_id') or review['actor_id'] in implementers or not review.get('invocation_ref')
                    or review.get('fresh') is False or review.get('verdict') not in {'pass', 'request-changes', 'block'}): continue
            package = require_package(subject.get('review_packages', {}).get(review.get('package_hash')))
            if not package: continue
            same_content = bool(content) and _package_content(package) == content
            if package.get('source_identity') != subject.get('source_identity') and not same_content: continue
            if subject.get('review_contract_hash'):
                from .session_evidence import package_current
                if not package_current(subject,package,ignore_source=same_content):continue
                observations=package.get('protection_observations',{})
                if not all(d['observation_hash'] in {o['observation_hash'] for o in observations.values()} for d in relevant):continue
                if live:
                    from .enforcement_live import protection_observations
                    if observations!=protection_observations(subject) and not same_content:continue
            elif live:
                from .host_completion import package_current
                if not package_current(subject, package, skip_worktree=same_content and committed): continue
            elif not review_bindings_current(subject, package, live=False): continue
            accepted.extend({**d, 'protected_content_hash': stamps.get(d.get('observation_hash')), 'actor_id': review['actor_id'], 'invocation_ref': review['invocation_ref'],
                'implementer_actor': subject.get('actors', {}).get('implementer')} for d in relevant)
    return accepted


def make_receipts(subject: dict, observations: dict, *, live: bool, content: dict | None = None) -> dict:
    """Receipts for current observations. ``content`` (replay only) overrides the protected content hashes of ``observations``."""
    required = {o['observation_hash'] for o in observations.values() if o.get('changed_paths') or o.get('inventory_changed')}
    content = content or {repo_id: protected_content_hash(o) for repo_id, o in observations.items()}
    # Live: the repositories the observations were just taken from, so git's own end-of-line conversion can count as
    # committed. Replay (live=False) never reads a repository and compares bytes only.
    repos = {key: (subject.get('repositories', {}).get(key) or {}).get('location') if live else None for key in observations}
    committed = all(committed_equals_worktree(o, repos[key]) for key, o in observations.items()
                    if o.get('changed_paths') or o.get('inventory_changed'))
    independent = independent_dispositions(subject, required, live=live, content=content, committed=committed)
    receipts = {}
    for repo_id, observation in observations.items():
        validate_protected_changes(observation, subject.get('protected_authorizations', []), independent,
            proposals=subject.get('protected_change_proposals', {}), repo_id=repo_id, repo=repos[repo_id])
        inventory = subject['protected_inventories'][repo_id]
        receipts[repo_id] = {'schema_version': 1, 'repo_id': repo_id,
            'inventory_hash': digest(inventory['inventory']), 'baseline_hash': digest(inventory['baseline']),
            'observation_hash': observation['observation_hash'], 'after_hash': digest(observation['after'])}
        approved = _approved_by_content(subject, repo_id, observation)
        if approved:
            # Approved before it was committed: name the approved proposal; replay verifies it without a live read.
            receipts[repo_id].update(protected_content_hash=content[repo_id], approved_observation_hash=approved)
    return receipts


def _approved_by_content(subject, repo_id, observation):
    """The retained proposal an approval covers only by protected content (committed equals worktree), else None."""
    if not (observation.get('changed_paths') or observation.get('inventory_changed')):
        return None
    if any(a.get('observation_hash') == observation['observation_hash'] and a.get('approved') is True
           for a in subject.get('protected_authorizations', [])):
        return None
    from .protected_changes import proposal_repo_ids
    current = protected_content_hash(observation)
    for approval in subject.get('protected_authorizations', []):
        proposal = subject.get('protected_change_proposals', {}).get(approval.get('observation_hash'), {})
        if (approval.get('approved') is True and approval.get('protected_content_hash') == current
                and repo_id in proposal_repo_ids(proposal)
                and protected_content_hash(proposal.get('observation', {})) == current
                and proposal['observation'].get('before') == observation.get('before')):
            return approval['observation_hash']
    return None


def _unchanged(inventory: dict, baseline: dict) -> dict:
    combined = {**inventory, 'paths': sorted(set(inventory['paths']) | set(baseline['inventory']['paths']))}
    after = {**deepcopy(baseline), 'inventory': combined, 'inventory_hash': digest(combined)}
    observation = {'schema_version': 1, 'baseline_hash': digest(baseline), 'before': baseline,
        'after': after, 'inventory_changed': digest(inventory) != baseline['inventory_hash'], 'changed_paths': []}
    observation['observation_hash'] = digest(observation)
    return observation


def validate_receipts(subject: dict, receipts: dict) -> None:
    inventories = subject.get('protected_inventories', {})
    _require(isinstance(receipts, dict) and bool(inventories)
        and set(receipts) == set(inventories) == set(subject.get('repositories', {})),
        'Receipts must cover every declared repository protection inventory.')
    observations = {}
    committed = {}
    for repo_id, receipt in receipts.items():
        _require(isinstance(receipt, dict) and receipt.get('schema_version') == 1 and receipt.get('repo_id') == repo_id,
            'Versioned repository protection receipt required.')
        row = inventories[repo_id]
        _require(receipt.get('inventory_hash') == digest(row['inventory'])
            and receipt.get('baseline_hash') == digest(row['baseline']), 'Current governing inventory and retained baseline required.')
        observation = _unchanged(row['inventory'], row['baseline'])
        if receipt.get('approved_observation_hash'):
            # Committed after approval: the proposal carries the approved content; the live hashes are only recorded.
            proposal = subject.get('protected_change_proposals', {}).get(receipt['approved_observation_hash'], {})
            from .protected_changes import proposal_repo_ids
            approved = proposal.get('observation', {})
            _require(repo_id in proposal_repo_ids(proposal) and approved.get('before') == row['baseline']
                and receipt.get('protected_content_hash') == protected_content_hash(approved),
                'Exact retained protected-change proposal required.')
            observations[repo_id] = approved
            committed[repo_id] = receipt
            continue
        if receipt.get('observation_hash') != observation['observation_hash']:
            proposal = subject.get('protected_change_proposals', {}).get(receipt.get('observation_hash'), {})
            from .protected_changes import proposal_repo_ids
            _require(repo_id in proposal_repo_ids(proposal), 'Exact retained protected-change proposal required.')
            observation = proposal.get('observation', {})
            _require(observation.get('before') == row['baseline'], 'Proposal must retain the current baseline.')
        _require(receipt.get('observation_hash') == observation.get('observation_hash')
            and receipt.get('after_hash') == digest(observation.get('after')), 'Exact protected-content observation required.')
        observations[repo_id] = observation
    content = {repo_id: protected_content_hash(o) for repo_id, o in observations.items()}
    expected = make_receipts(subject, observations, live=False, content=content)
    for repo_id, receipt in committed.items():
        # The approved proposal's receipt, re-stated for the committed observation recorded with it.
        expected[repo_id] = {**expected[repo_id], 'observation_hash': receipt.get('observation_hash'),
            'after_hash': receipt.get('after_hash'), 'protected_content_hash': receipt['protected_content_hash'],
            'approved_observation_hash': receipt['approved_observation_hash']}
    _require(expected == receipts, 'Protection receipt differs from current authorization and review.')


def validate_diagnostic_observations(subject,observations):
    inventories=subject.get('protected_inventories',{})
    _require(isinstance(observations,dict) and bool(inventories) and set(observations)==set(inventories)==set(subject.get('repositories',{})),
             'Diagnostic observations must cover every declared protection inventory.')
    for repo_id,observation in observations.items():
        row=inventories[repo_id]
        _require(observation.get('before')==row['baseline'] and observation.get('baseline_hash')==digest(row['baseline'])
                 and observation.get('after',{}).get('inventory_hash')==digest(row['inventory'])
                 and observation.get('observation_hash')==digest({k:v for k,v in observation.items() if k!='observation_hash'}),
                 'Exact protected observation required for diagnostic review; it is not an approval receipt.')
