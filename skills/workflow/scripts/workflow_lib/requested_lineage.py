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
import posixpath

from .store import WorkflowError

LINEAGE = 'reviewer-requested-lineage'
ADD_STATUSES = ('A', 'untracked')  # AP4: the only changes a reviewer-requested retry may make
CLEAN_WORKTREE = hashlib.sha256(b'').hexdigest()  # repository_fingerprint of a tree with no change and nothing untracked
# Contract fields the requested additions may change; every other field must equal the RED's.
ADDITIVE_FIELDS = ('targets', 'input_hashes', 'input_bindings', 'test_extension_hash', 'tool')


def blocked(message, details=None):
    raise WorkflowError('TEST_EXTENSION_BLOCKED', message, details or {})


UNTRACKED_BLOCKER = 'test-integrity:lineage-untracked'
CHANGED_BLOCKER = 'test-integrity:lineage-changed'


def untracked_refused(paths: list, item_id: str, token) -> None:
    """Ruling AP8: an untracked file the extension does not declare could change behaviour, so it refuses the lineage. The
    refusal names it, and its recovery removes or commits it and verifies GREEN again; it never falls back to RED."""
    raise WorkflowError('TEST_INTEGRITY_BLOCKED', 'Untracked files that are not inputs of the reviewer-requested extension: '
                        + ', '.join(paths) + '. Remove (or ignore) them, or commit them, then verify GREEN again.',
                        {'item_id': item_id, 'integrity': 'lineage-untracked', 'paths': list(paths),
                         **({'attempt_id': token} if token else {}), 'blocker_ids': [UNTRACKED_BLOCKER, 'item:' + item_id, *('path:' + path for path in paths)]})


def requested_finding(subject: dict, item_id: str, finding_id, *, renewal: bool = False) -> dict:
    """(a): the finding must exist in this run, be open, belong to this item and come from a review the run recorded.

    ``renewal`` (task 27i, W8-F3): a same-content renewal of the item's current reviewer-requested extension, for a new
    attempt after `run reverify`, may name a finding that a re-review has since closed. It admits no new test: only the
    carried lineage (``carried_lineage_source``) can use it, and a new lineage still needs an open finding."""
    if not isinstance(finding_id, str) or not finding_id.strip():
        blocked('requested_by_finding names the open review finding this test answers.')
    finding = next((f for f in subject.get('unresolved_findings', []) or [] if isinstance(f, dict) and f.get('id') == finding_id), None)
    if finding is None:
        blocked('requested_by_finding must name a review finding recorded in this run.', {'finding_id': finding_id})
    if finding.get('status') != 'open' and not renewal:
        blocked('The requested finding is no longer open.', {'finding_id': finding_id, 'status': finding.get('status')})
    if finding.get('item_id') != item_id:
        blocked('The requested finding belongs to another item.', {'finding_id': finding_id, 'item_id': finding.get('item_id')})
    provenance = finding.get('provenance') if isinstance(finding.get('provenance'), dict) else {}
    reviews = [row for rows in (subject.get('reviews') or {}).values() for row in rows or [] if isinstance(row, dict)]
    source = next((row for row in reviews if provenance.get('review_id') and row.get('review_id') == provenance['review_id']), None)
    if source is None or (provenance.get('perspective') and source.get('perspective') not in (None, provenance['perspective'])):
        blocked('The requested finding must come from a review recorded in this run.', {'finding_id': finding_id})
    # AP6: only a re-review of the raising perspective closes it, so that perspective must be one the closure requires.
    perspective = provenance.get('perspective')
    if not isinstance(perspective, str) or not perspective or perspective not in (finding.get('required_perspectives') or []):
        blocked('The requested finding must name the perspective that raised it, among its required perspectives.',
                {'finding_id': finding_id})
    return finding


def prior_passed_attempt(subject: dict, item_id: str):
    """(d): the active attempt is a retry of an attempt that passed its checks. Returns (prior attempt, its GREEN proof)."""
    attempts = (subject.get('items', {}).get(item_id) or {}).get('attempts', [])
    active = subject.get('active_attempt') or {}
    message = 'A reviewer-requested test belongs to an active retry of an attempt that passed its checks.'
    if len(attempts) < 2 or active.get('item_id') != item_id or attempts[-1].get('token') != active.get('token'):
        # Task 27i (M5-F2): named, so the recovery says which attempt is missing (AUT-9).
        blocked(message, {'reason': PRIOR_ATTEMPT_NOT_PASSED, 'item_id': item_id, 'retry_active': False,
                          **({'active_attempt': active['token']} if isinstance(active.get('token'), str) else {})})
    prior = attempts[-2]
    result = prior.get('result') if isinstance(prior.get('result'), dict) else {}
    green = subject.get('verification_proofs', {}).get(result.get('verifier_proof_id'), {})
    if (prior.get('status') != 'verified' or result.get('outcome') != 'passed' or green.get('phase') != 'GREEN'
            or green.get('passed') is not True or green.get('token') != prior.get('token')):
        blocked(message, {'reason': PRIOR_ATTEMPT_NOT_PASSED, 'item_id': item_id, 'retry_active': True,
                          'active_attempt': active.get('token'), 'prior_attempt': prior.get('token'),
                          'prior_status': prior.get('status'), 'prior_outcome': result.get('outcome')})
    return prior, green


PRIOR_ATTEMPT_NOT_PASSED = 'PRIOR_ATTEMPT_NOT_PASSED'


def requested_trailing_files(subject: dict, item: dict, input_paths) -> list:
    """Task 27i (M5-F2, ruling IA4): the files a reviewer-requested extension adds, which the GREEN argv may name as
    trailing tokens (``contract_additions``): its inputs that are neither the item's own verification inputs nor bound by
    the prior passed GREEN, plus the requested files of a lineage GREEN already recorded for the item (so a rerun
    preflight after the retry finds them bound too). Empty when no prior passed attempt can be read."""
    paths = [name for name in input_paths or [] if isinstance(name, str)]
    own = set(item.get('verification_inputs') or [])
    found = set()
    try:
        _, green = prior_passed_attempt(subject, item['id'])
        found |= set(paths) - own - green_bound_inputs(green)
    except WorkflowError:
        pass
    for proof in (subject.get('verification_proofs') or {}).values():
        source = proof.get('red_source') if isinstance(proof.get('red_source'), dict) else {}
        if proof.get('item_id') == item['id'] and source.get('lineage') == LINEAGE:
            found |= {name for name in source.get('requested_files') or [] if isinstance(name, str)} & set(paths)
    return sorted(found)


def same_content_renewal(subject: dict, item: dict, finding_id, input_paths, target_ids, reason) -> bool:
    """Task 27i (W8-F3): the item's current extension row names the same finding with the same input paths, targets and
    reason, so this extension only renews it for a new attempt (``extension_content_hash`` is unchanged)."""
    row = (subject.get('test_extensions') or {}).get(item['id'])
    return (isinstance(row, dict) and isinstance(finding_id, str) and row.get('requested_by_finding') == finding_id
            and sorted(row.get('input_bindings') or {}) == sorted(input_paths or [])
            and sorted(row.get('target_ids') or []) == sorted(target_ids or []) and row.get('reason') == reason)


def validate_requested_extension(subject: dict, record: dict, item: dict) -> None:
    """The extension-time checks of (a) and (d)."""
    renewal = same_content_renewal(subject, item, record.get('requested_by_finding'), list(record.get('input_bindings') or {}),
                                   record.get('target_ids'), record.get('reason'))
    requested_finding(subject, item['id'], record.get('requested_by_finding'), renewal=renewal)
    prior_passed_attempt(subject, item['id'])
    active = subject.get('active_attempt') or {}
    if record.get('token') != active.get('token'):
        blocked('Record the reviewer-requested test on the active retried attempt.')


def _prior_red(subject: dict, green: dict) -> dict:
    """The RED the prior passed GREEN paired with: its own attempt's RED under the same integrity contract, or (task 27g,
    ruling BX1) the RED it reused with --red-proof-id after a reverification, when that RED is a passed, fresh RED of the
    same item and run proved under an identical integrity contract. A prior GREEN that is itself a lineage GREEN stays
    refused: a chained lineage is a known limit of 0.3.21."""
    contract = (green.get('integrity') or {}).get('contract')
    source = green.get('red_source')
    if source:
        if not isinstance(source, dict) or 'lineage' in source:
            blocked('The prior GREEN used another RED lineage; a reviewer-requested test needs its own attempt\'s RED.',
                    {'reason': 'LINEAGE_CHAINED'})
        red = subject.get('verification_proofs', {}).get(source.get('proof_id')) or {}
        run_id = subject.get('id', green.get('run_id'))
        if not (red.get('id') == source.get('proof_id') and source.get('run_id') == run_id and red.get('run_id') == run_id
                and red.get('phase') == 'RED' and red.get('passed') is True and red.get('fresh') is not False
                and red.get('item_id') == green.get('item_id') and red.get('token') == source.get('token')
                and isinstance(red.get('integrity'), dict) and contract is not None
                and red['integrity'].get('contract') == contract):
            blocked('The prior GREEN reused a RED that is not a passed, fresh RED of this item and run under an identical '
                    'integrity contract.', {'proof_id': source.get('proof_id')})
        return red
    reds = [row for row in subject.get('verification_proofs', {}).values() if row.get('phase') == 'RED' and row.get('passed') is True
            and row.get('token') == green.get('token') and (row.get('integrity') or {}).get('contract') == contract]
    if not reds or not isinstance(reds[-1].get('integrity'), dict):
        blocked('The prior passed attempt has no versioned RED to pair with.')
    return reds[-1]


def contract_additions(red_contract: dict, green_contract: dict) -> dict:
    """(c): what the GREEN contract adds to the RED's. Any other difference, a changed RED-bound hash or binding, or a
    removed target is refused."""
    for key in set(red_contract) | set(green_contract):
        if key == 'argv_file_hashes' and red_contract.get(key) != green_contract.get(key):
            blocked('A file the verify argv names changed since the prior RED (task 27h); the retry may only add files, '
                    'so the ordinary RED-before-GREEN rules apply.', {'field': key})
        if key not in ADDITIVE_FIELDS and red_contract.get(key) != green_contract.get(key):
            blocked('Only reviewer-requested tests may differ from the prior RED contract.', {'field': key})
    red_inputs, green_inputs = red_contract.get('input_hashes') or {}, green_contract.get('input_hashes') or {}
    red_bindings, green_bindings = red_contract.get('input_bindings') or {}, green_contract.get('input_bindings') or {}
    if any(green_inputs.get(name) != value for name, value in red_inputs.items()) or any(
            green_bindings.get(name) != value for name, value in red_bindings.items()):
        blocked('A RED-bound test file or locked input changed; the ordinary RED-before-GREEN rules apply.')
    added_files = set(green_inputs) - set(red_inputs)
    if any(name.startswith('-') for name in added_files):
        blocked("An added test file name starts with '-'; it could be read as a runner option.", {'field': 'tool'})
    # AP4: an added file sits in a directory that already holds one of the item's RED-bound test files.
    red_dirs = {posixpath.dirname(name) for name in red_inputs}
    outside = sorted(name for name in added_files if posixpath.dirname(name) not in red_dirs)
    if outside:
        blocked('An added file must sit in a directory that holds one of the item\'s RED-bound test files.', {'paths': outside})
    # M2: the runner may only name the added files as trailing positional tokens after the RED's own command.
    red_tool, green_tool = list(red_contract.get('tool') or []), list(green_contract.get('tool') or [])
    tail = green_tool[len(red_tool):]
    if green_tool[:len(red_tool)] != red_tool or not set(tail) <= added_files or len(tail) != len(set(tail)):
        blocked('The runner command may differ from the RED\'s only by naming the added test files as trailing arguments.',
                {'field': 'tool'})
    targets = set(green_contract.get('targets') or [])
    if not set(red_contract.get('targets') or []) <= targets:
        blocked('Targets the RED bound cannot be dropped.')
    return {'targets': sorted(targets - set(red_contract.get('targets') or [])),
            'files': sorted(set(green_inputs) - set(red_inputs))}


def carried_lineage_source(subject: dict, item: dict, green_contract: dict, run_id: str) -> dict:
    """Task 27i (W8-F3, ruling IA3): the ``red_source`` of a GREEN on a new attempt (after `run reverify`, say) whose
    prior passed attempt's GREEN is a reviewer-requested lineage GREEN, when the new integrity contract is byte-identical
    to that GREEN's (tests, runner, argv files, targets, extension content, plan item and question projection). It pairs
    with the same original RED, which must still be a passed, fresh RED of this item and run whose contract the lineage
    contract extends only by the requested additions. Nothing new is admitted, so no additions and no finding are needed;
    every requested target must pass again (``check_lineage_pair``). A new addition still takes ``lineage_source``, where
    a chained lineage stays refused."""
    prior, green = prior_passed_attempt(subject, item['id'])
    source = green.get('red_source')
    if not isinstance(source, dict) or source.get('lineage') != LINEAGE:
        blocked('The prior passed GREEN is not a reviewer-requested lineage GREEN; there is no lineage to carry.',
                {'reason': 'LINEAGE_NOT_CARRIED'})
    if source.get('run_id') != run_id:
        blocked('A carried lineage stays within its run.', {'reason': 'LINEAGE_NOT_CARRIED'})
    prior_contract = (green.get('integrity') or {}).get('contract')
    if not isinstance(prior_contract, dict) or prior_contract != green_contract:
        fields = sorted(k for k in set(prior_contract or {}) | set(green_contract or {})
                        if (prior_contract or {}).get(k) != (green_contract or {}).get(k))
        blocked('A carried lineage needs the integrity contract of the prior lineage GREEN unchanged (tests, runner, argv, '
                'targets and extension); these differ: ' + ', '.join(fields) + '.', {'reason': 'LINEAGE_CONTRACT_CHANGED',
                                                                                   'fields': fields})
    red = subject.get('verification_proofs', {}).get(source.get('proof_id')) or {}
    if not (red.get('id') == source.get('proof_id') and red.get('run_id') == run_id and red.get('phase') == 'RED'
            and red.get('passed') is True and red.get('fresh') is not False and red.get('item_id') == item['id']
            and red.get('token') == source.get('token') and isinstance(red.get('integrity'), dict)):
        blocked('The original RED of the lineage is no longer a passed, fresh RED of this item and run.',
                {'reason': 'LINEAGE_NOT_CARRIED', 'proof_id': source.get('proof_id')})
    added = contract_additions(red['integrity']['contract'], green_contract)
    if added['targets'] != sorted(source.get('requested_targets') or []) or added['files'] != sorted(source.get('requested_files') or []):
        blocked('The carried contract adds other tests than the lineage it carries.', {'reason': 'LINEAGE_CONTRACT_CHANGED'})
    carried = {key: deepcopy(value) for key, value in source.items() if key not in ('implementation', 'carried_from')}
    carried['carried_from'] = {'prior_attempt': prior['token'], 'prior_green_id': green['id']}
    return carried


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
    # AP4: since the prior GREEN's commit the retry may only add files (status A or untracked), and only the added ones.
    statuses = changed_paths if isinstance(changed_paths, dict) else None
    if statuses is None or any(status not in ADD_STATUSES for status in statuses.values()):
        blocked('The retry may only add files since the prior passed GREEN; a modified, deleted or renamed file means the '
                'implementation changed, so the ordinary RED-before-GREEN rules apply.',
                {'changed_paths': sorted(p for p, status in (statuses or {}).items() if status not in ADD_STATUSES)})
    # Task 27g round 1: every added file must show as added since the prior GREEN's commit (status A or untracked).
    unseen = sorted(path for path in added['files'] if statuses.get(path) not in ADD_STATUSES)
    if unseen:
        blocked('Every reviewer-requested file must be added since the prior passed GREEN; these were not: '
                + ', '.join(unseen) + '.', {'paths': unseen})
    extra = set(statuses) - set(added['files'])
    if any(statuses[path] != 'untracked' for path in extra):
        blocked('The implementation changed since the prior passed GREEN; the ordinary RED-before-GREEN rules apply.',
                {'changed_paths': sorted(extra)})
    if extra:  # AP8: only untracked files outside the extension: refused by name, never a silent fall back to RED
        untracked_refused(sorted(extra), item['id'], extension.get('token'))
    perspective = (finding.get('provenance') or {}).get('perspective')
    return {'lineage': LINEAGE, 'run_id': run_id, 'proof_id': red['id'], 'token': red['token'],
            'prior_attempt': prior['token'], 'prior_green_id': green['id'], 'finding_id': finding['id'],
            **({'perspective': perspective} if perspective else {}),
            'requested_targets': added['targets'], 'requested_files': added['files'],
            'implementation': {'base_head': green.get('repository_head'), 'changed_paths': sorted(statuses),
                               'statuses': dict(sorted(statuses.items()))}}


def changed_since(repo, base_head: str) -> dict:
    """Every path that differs from ``base_head`` now, with its status: ``A``, ``M``, ``D``, ``R``... for committed and
    uncommitted tracked changes (renames split into both names), ``untracked`` for an untracked file."""
    import subprocess
    from .git_paths import git_paths
    from .subprocess_env import minimal_env
    try:
        raw = subprocess.run(['git', 'diff', '--name-status', '-z', '--no-renames', base_head], cwd=repo, capture_output=True,
                             check=True, timeout=10, env=minimal_env()).stdout.decode('utf-8')
        parts = raw.split('\0')[:-1] if raw else []
        out = {}
        for status, path in zip(parts[0::2], parts[1::2]):
            out[path] = status[:1]
        for path in git_paths(repo, 'ls-files', '--others', '--exclude-standard'):
            out.setdefault(path, 'untracked')
        return out
    except Exception as exc:
        blocked('The change since the prior passed GREEN cannot be read: ' + type(exc).__name__ + '.')


def absent_at(repo, base_head: str, paths) -> list:
    """AP4: the paths that already existed in the tree at ``base_head`` (``git cat-file -e``)."""
    import subprocess
    from .subprocess_env import minimal_env
    present = []
    for path in sorted(paths):
        done = subprocess.run(['git', 'cat-file', '-e', base_head + ':' + path], cwd=repo, capture_output=True, timeout=10,
                              env=minimal_env())
        if done.returncode == 0:
            present.append(path)
    return present


def green_bound_inputs(green: dict) -> set:
    """The inputs the prior passed GREEN bound (its integrity contract). Task 27g round 1: the carried set comes from this
    recorded contract, never from the mutable extension row, which a plain `build extend-tests` can rewrite."""
    contract = (green.get('integrity') or {}).get('contract') or {}
    return set(contract.get('input_hashes') or {}) | set(contract.get('input_bindings') or {})


def check_added_inputs(subject: dict, item: dict, repo, input_paths) -> None:
    """AP4, at extension time: every input the reviewer-requested extension adds is new since the prior passed GREEN.

    Task 27g (ruling BX1): the inputs the prior passed GREEN bound are carried, not added (``record_extension`` and
    ``contract_additions`` hold them byte-identical); every other input is checked. Round 1: the carried set is the prior
    GREEN's contract, never the current extension row."""
    _, green = prior_passed_attempt(subject, item['id'])
    carried = green_bound_inputs(green)
    present = absent_at(repo, green.get('repository_head'), [path for path in input_paths if path not in carried])
    if present:
        blocked('A reviewer-requested test adds files: these already existed at the prior passed GREEN.',
                {'reason': 'INPUT_NOT_NEW', 'item_id': item['id'], 'paths': present,
                 **({'carried_paths': sorted(carried)} if carried else {})})


def implementation_unchanged(subject: dict, item: dict, extension, repo) -> bool:
    """Task 27g (ruling BX2): since the prior passed GREEN's clean commit, the retry only added files, and each is an input
    of the active reviewer-requested extension. False whenever that cannot be shown."""
    if not isinstance(extension, dict) or not extension.get('requested_by_finding'):
        return False
    try:
        _, green = prior_passed_attempt(subject, item['id'])
        if green.get('worktree_digest') != CLEAN_WORKTREE:
            return False
        statuses = changed_since(repo, green.get('repository_head'))
    except WorkflowError:
        return False
    inputs = set(extension.get('input_bindings') or {})
    added = inputs - green_bound_inputs(green)  # round 1: each new input must itself show as added
    return bool(added) and all(statuses.get(path) in ADD_STATUSES for path in added) and all(
        status in ADD_STATUSES and path in inputs for path, status in statuses.items())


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
                            {'targets': failing, 'integrity': 'lineage-target-not-passed'})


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
    contract = (proof.get('integrity') or {}).get('contract') or {}
    if 'carried_from' in source:  # task 27i (W8-F3): a carried lineage, derived from the state at this event
        expected = carried_lineage_source(run, item, contract, run['id'])
        if expected != source:
            raise WorkflowError('INVALID_EVENT', 'Reviewer-requested lineage differs from the recorded state.')
        return deepcopy(run['verification_proofs'][source['proof_id']])
    extension = current_extension(run, item) if run.get('test_extensions', {}).get(item['id']) else None
    expected = lineage_source(run, item, extension, contract,
                              (source.get('implementation') or {}).get('statuses'), run['id'])
    if expected != source:
        raise WorkflowError('INVALID_EVENT', 'Reviewer-requested lineage differs from the recorded state.')
    return deepcopy(run['verification_proofs'][source['proof_id']])


def recheck_lineage_greens(subject: dict, item_id: str, repo) -> None:
    """Review M1: the review package re-derives, live, the changes a lineage GREEN of the item's current attempt recorded,
    so the reviewer sees a checked claim rather than a recorded one."""
    attempts = (subject.get('items', {}).get(item_id) or {}).get('attempts', [])
    token = attempts[-1].get('token') if attempts else None
    for proof in subject.get('verification_proofs', {}).values():
        source = proof.get('red_source') or {}
        if (proof.get('item_id') != item_id or proof.get('token') != token or source.get('lineage') != LINEAGE
                or 'carried_from' in source):  # task 27i: a carried lineage records no additions of its own
            continue
        implementation = source.get('implementation') or {}
        recorded = implementation.get('statuses') if isinstance(implementation.get('statuses'), dict) else {}
        live = changed_since(repo, implementation.get('base_head'))
        if live != recorded:
            # Review N1: the recovery verifies GREEN again for this item and attempt, never a RED.
            paths = sorted(path for path in set(live) | set(recorded) if live.get(path) != recorded.get(path))
            raise WorkflowError('TEST_INTEGRITY_BLOCKED', 'The repository changed since the lineage GREEN was recorded; '
                                'its recorded additions no longer match (' + ', '.join(paths) + '). Verify GREEN again.',
                                {'item_id': item_id, 'integrity': 'lineage-changed', 'paths': paths, 'attempt_id': token,
                                 'blocker_ids': [CHANGED_BLOCKER, 'item:' + item_id, *('path:' + path for path in paths)]})
