"""Ruling AP1 (task 27b F5): a reviewer-requested test in a retried, test-only attempt.

A test review can find a gap the code already handles (walkthrough2's T-1: no test uses a digit). The new test passes on
the current source, so it can never fail first. In a retried attempt, a GREEN may then pair with the RED of the item's
prior attempt that passed its checks, only when all of these hold:

(a) the extension on the active attempt names, in ``requested_by_finding``, a recorded open finding of this run and item
    from a recorded review;
(b) the implementation is unchanged since the prior passed GREEN: that GREEN's tree was clean and nothing but the files
    this extension adds changed since its commit;
(c) the GREEN contract differs from the RED's only by the requested additions: targets the RED report never ran, in files
    the extension adds, with every RED-bound file hash and locked input unchanged;
(d) the extension is bound to the active retried attempt (the existing current-attempt rule);
(e) the GREEN is recorded on that active attempt, as always.

The proof names the path (``red_source.lineage``) with the prior attempt, its GREEN, the finding and the perspective. The
finding closes only through the ordinary closure path, so the item cannot pass until a same-perspective re-review resolves
it. Every other GREEN keeps RED-before-GREEN unchanged.
"""
from copy import deepcopy
import hashlib

from .store import WorkflowError

LINEAGE = 'reviewer-requested-lineage'
CLEAN_WORKTREE = hashlib.sha256(b'').hexdigest()  # repository_fingerprint of a tree with no change and nothing untracked
# Contract fields the requested additions may change; every other field must equal the RED's.
ADDITIVE_FIELDS = ('targets', 'input_hashes', 'input_bindings', 'test_extension_hash', 'tool')


def blocked(message, details=None):
    raise WorkflowError('TEST_EXTENSION_BLOCKED', message, details or {})


def requested_finding(subject: dict, item_id: str, finding_id) -> dict:
    """(a): the finding must exist in this run, be open, belong to this item and come from a review the run recorded."""
    if not isinstance(finding_id, str) or not finding_id.strip():
        blocked('requested_by_finding names the open review finding this test answers.')
    finding = next((f for f in subject.get('unresolved_findings', []) or [] if isinstance(f, dict) and f.get('id') == finding_id), None)
    if finding is None:
        blocked('requested_by_finding must name a review finding recorded in this run.', {'finding_id': finding_id})
    if finding.get('status') != 'open':
        blocked('The requested finding is no longer open.', {'finding_id': finding_id, 'status': finding.get('status')})
    if finding.get('item_id') != item_id:
        blocked('The requested finding belongs to another item.', {'finding_id': finding_id, 'item_id': finding.get('item_id')})
    provenance = finding.get('provenance') if isinstance(finding.get('provenance'), dict) else {}
    reviews = [row for rows in (subject.get('reviews') or {}).values() for row in rows or [] if isinstance(row, dict)]
    source = next((row for row in reviews if provenance.get('review_id') and row.get('review_id') == provenance['review_id']), None)
    if source is None or (provenance.get('perspective') and source.get('perspective') not in (None, provenance['perspective'])):
        blocked('The requested finding must come from a review recorded in this run.', {'finding_id': finding_id})
    return finding


def prior_passed_attempt(subject: dict, item_id: str):
    """(d): the active attempt is a retry of an attempt that passed its checks. Returns (prior attempt, its GREEN proof)."""
    attempts = (subject.get('items', {}).get(item_id) or {}).get('attempts', [])
    active = subject.get('active_attempt') or {}
    if len(attempts) < 2 or active.get('item_id') != item_id or attempts[-1].get('token') != active.get('token'):
        blocked('A reviewer-requested test belongs to an active retry of an attempt that passed its checks.')
    prior = attempts[-2]
    result = prior.get('result') if isinstance(prior.get('result'), dict) else {}
    green = subject.get('verification_proofs', {}).get(result.get('verifier_proof_id'), {})
    if (prior.get('status') != 'verified' or result.get('outcome') != 'passed' or green.get('phase') != 'GREEN'
            or green.get('passed') is not True or green.get('token') != prior.get('token')):
        blocked('A reviewer-requested test belongs to an active retry of an attempt that passed its checks.')
    return prior, green


def validate_requested_extension(subject: dict, record: dict, item: dict) -> None:
    """The extension-time checks of (a) and (d)."""
    requested_finding(subject, item['id'], record.get('requested_by_finding'))
    prior_passed_attempt(subject, item['id'])
    active = subject.get('active_attempt') or {}
    if record.get('token') != active.get('token'):
        blocked('Record the reviewer-requested test on the active retried attempt.')


def _prior_red(subject: dict, green: dict) -> dict:
    """The RED the prior passed GREEN paired with: its own attempt's RED under the same integrity contract."""
    if green.get('red_source'):
        blocked('The prior GREEN used another RED lineage; a reviewer-requested test needs its own attempt\'s RED.')
    contract = (green.get('integrity') or {}).get('contract')
    reds = [row for row in subject.get('verification_proofs', {}).values() if row.get('phase') == 'RED' and row.get('passed') is True
            and row.get('token') == green.get('token') and (row.get('integrity') or {}).get('contract') == contract]
    if not reds or not isinstance(reds[-1].get('integrity'), dict):
        blocked('The prior passed attempt has no versioned RED to pair with.')
    return reds[-1]


def contract_additions(red_contract: dict, green_contract: dict) -> dict:
    """(c): what the GREEN contract adds to the RED's. Any other difference, a changed RED-bound hash or binding, or a
    removed target is refused."""
    for key in set(red_contract) | set(green_contract):
        if key not in ADDITIVE_FIELDS and red_contract.get(key) != green_contract.get(key):
            blocked('Only reviewer-requested tests may differ from the prior RED contract.', {'field': key})
    red_inputs, green_inputs = red_contract.get('input_hashes') or {}, green_contract.get('input_hashes') or {}
    red_bindings, green_bindings = red_contract.get('input_bindings') or {}, green_contract.get('input_bindings') or {}
    if any(green_inputs.get(name) != value for name, value in red_inputs.items()) or any(
            green_bindings.get(name) != value for name, value in red_bindings.items()):
        blocked('A RED-bound test file or locked input changed; the ordinary RED-before-GREEN rules apply.')
    added_files = set(green_inputs) - set(red_inputs)
    red_tool, green_tool = list(red_contract.get('tool') or []), list(green_contract.get('tool') or [])
    if [t for t in green_tool if t not in added_files] != red_tool or set(green_tool) - set(red_tool) - added_files:
        blocked('The runner command may differ from the RED\'s only by naming the added test files.', {'field': 'tool'})
    targets = set(green_contract.get('targets') or [])
    if not set(red_contract.get('targets') or []) <= targets:
        blocked('Targets the RED bound cannot be dropped.')
    return {'targets': sorted(targets - set(red_contract.get('targets') or [])),
            'files': sorted(set(green_inputs) - set(red_inputs))}


def lineage_source(subject: dict, item: dict, extension: dict, green_contract: dict, changed_paths: list, run_id: str) -> dict:
    """The ``red_source`` a reviewer-requested GREEN records: (a) to (d), from the run state and the changed paths the
    capture observed since the prior GREEN's commit."""
    if not extension or not extension.get('requested_by_finding'):
        blocked('No reviewer-requested extension on this attempt.')
    finding = requested_finding(subject, item['id'], extension['requested_by_finding'])
    prior, green = prior_passed_attempt(subject, item['id'])
    if extension.get('token') != (subject.get('active_attempt') or {}).get('token'):
        blocked('Record the reviewer-requested test on the active retried attempt.')
    red = _prior_red(subject, green)
    added = contract_additions(red['integrity']['contract'], green_contract)
    if not added['targets'] or not added['files']:
        blocked('A reviewer-requested GREEN adds requested targets in new test files.')
    if not set(added['targets']) <= set(extension.get('target_ids') or []) or not set(added['files']) <= set(extension.get('input_bindings') or {}):
        blocked('Every addition must be a target or file of the reviewer-requested extension.')
    ran = set((red['integrity'].get('outcomes') or {}))
    if ran & set(added['targets']):
        blocked('A requested target in an existing RED-bound file needs its own RED.', {'targets': sorted(ran & set(added['targets']))})
    if green.get('worktree_digest') != CLEAN_WORKTREE:
        blocked('The prior passed GREEN ran on an uncommitted tree; the ordinary RED-before-GREEN rules apply.')
    if not isinstance(changed_paths, list) or not set(changed_paths) <= set(added['files']):
        blocked('The implementation changed since the prior passed GREEN; the ordinary RED-before-GREEN rules apply.',
                {'changed_paths': sorted(set(changed_paths or []) - set(added['files']))})
    perspective = (finding.get('provenance') or {}).get('perspective')
    return {'lineage': LINEAGE, 'run_id': run_id, 'proof_id': red['id'], 'token': red['token'],
            'prior_attempt': prior['token'], 'prior_green_id': green['id'], 'finding_id': finding['id'],
            **({'perspective': perspective} if perspective else {}),
            'requested_targets': added['targets'], 'requested_files': added['files'],
            'implementation': {'base_head': green.get('repository_head'), 'changed_paths': sorted(changed_paths)}}


def changed_since(repo, base_head: str) -> list:
    """Every path that differs from ``base_head`` now: committed and uncommitted tracked changes and untracked files."""
    from .git_paths import git_paths
    try:
        return sorted(set(git_paths(repo, 'diff', '--name-only', base_head)) | set(git_paths(repo, 'ls-files', '--others', '--exclude-standard')))
    except Exception as exc:
        blocked('The change since the prior passed GREEN cannot be read: ' + type(exc).__name__ + '.')


def check_lineage_pair(red: dict, green: dict, source: dict) -> None:
    """The RED/GREEN pair of a reviewer-requested GREEN: the ordinary pair check over the RED's contract and targets, then
    every requested target passing on the current source."""
    from .test_integrity import validate_test_pair
    red_contract = red.get('contract') or {}
    contract_additions(red_contract, green.get('contract') or {})
    validate_test_pair(red, {**green, 'contract': red_contract}, red_contract, require_review=False)
    outcomes = green.get('outcomes') or {}
    failing = [t for t in source.get('requested_targets') or [] if outcomes.get(t) != 'passed']
    if failing:
        raise WorkflowError('TEST_INTEGRITY_BLOCKED', 'A reviewer-requested target must pass on the current source.',
                            {'targets': failing})


def validate_green_pair(red: dict, green_proof: dict, contract: dict) -> None:
    """A recorded GREEN's RED/GREEN pair, as a review reads it: the lineage check for a reviewer-requested GREEN, else the
    ordinary pair check."""
    from .test_integrity import validate_test_pair
    source = green_proof.get('red_source') or {}
    if source.get('lineage') == LINEAGE:
        check_lineage_pair(red, green_proof.get('integrity') or {}, source)
    else:
        validate_test_pair(red, green_proof.get('integrity') or {}, contract, require_review=False)


def validate_recorded_lineage(data: dict, run: dict, proof: dict) -> dict:
    """The reducer's check of a recorded reviewer-requested GREEN: the same derivation from the state at this event, with
    the changed paths the capture recorded. Returns the RED proof it pairs with."""
    from .test_extensions import current_extension
    source = proof.get('red_source') or {}
    item = next((row for row in run['plan']['work_items'] if row['id'] == proof['item_id']), None)
    if proof.get('phase') != 'GREEN' or item is None or source.get('run_id') != run['id']:
        raise WorkflowError('INVALID_EVENT', 'Reviewer-requested lineage applies to a GREEN of this run.')
    extension = current_extension(run, item) if run.get('test_extensions', {}).get(item['id']) else None
    contract = (proof.get('integrity') or {}).get('contract') or {}
    expected = lineage_source(run, item, extension, contract,
                              (source.get('implementation') or {}).get('changed_paths'), run['id'])
    if expected != source:
        raise WorkflowError('INVALID_EVENT', 'Reviewer-requested lineage differs from the recorded state.')
    return deepcopy(run['verification_proofs'][source['proof_id']])
