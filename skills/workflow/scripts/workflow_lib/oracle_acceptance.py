"""Independent review of actual runtime proof, without an extra pre-test review round."""
from .store import WorkflowError
from .document_units import digest
from .clarifications import clarification_binding_for
from .test_integrity import validate_test_pair


# The fields validate_oracle_acceptance reads from each test_oracles record; report_contract renders them for the reviewer.
TEST_ORACLE_FIELDS = ('item_id', 'red_proof_id', 'green_proof_id', 'input_hashes', 'target_ids', 'clarification_binding',
                      'authority_refs', 'failure_relevance', 'rationale')


def _require(ok, message, *, field=None, rule=None, expected=None, perspective=None):
    """Task 27f G3 (ruling AX9): a refusal of a submitted report's oracle names the field, the rule and, where DevFlow
    knows it, the exact expected value; its recovery is then a redispatch naming the field."""
    if not ok:
        details = None
        if field:
            details = {'field': field, 'rule': rule, 'perspective': perspective or 'test',
                       **({'expected': expected} if expected is not None else {})}
        raise WorkflowError('ORACLE_REVIEW_REQUIRED', message + (f' ({field}: {rule})' if field else ''), details)


def _authority_refs(contract: dict) -> list:
    return sorted('spec:' + row['spec_hash'] + '#' + row['requirement_id'] for row in contract.get('oracle_authority', []))


def oracle_expectations(subject: dict, scope: dict) -> list:
    """Task 27f G3 (#25): per code item of ``scope`` with a current GREEN, the exact test_oracles values admission
    compares (validate_oracle_acceptance), derived from the recorded proofs: the GREEN and its own RED, the contract's
    input hashes, its full target set, the clarification binding and the authority refs. Never trusted at record time."""
    from .test_challenges import own_red
    out = []
    for item in subject.get('plan', {}).get('work_items', []):
        if item.get('kind') != 'code' or scope.get('item_id') and item['id'] != scope['item_id']:
            continue
        attempts = subject.get('items', {}).get(item['id'], {}).get('attempts', [])
        if not attempts:
            continue
        greens = [p for p in subject.get('verification_proofs', {}).values() if p.get('item_id') == item['id']
                  and p.get('token') == attempts[-1].get('token') and p.get('phase') == 'GREEN'
                  and p.get('passed') is True and p.get('fresh') is not False]
        if not greens:
            continue
        green = greens[-1]
        contract = (green.get('integrity') or {}).get('contract') or {}
        red_id = (green.get('red_source') or {}).get('proof_id') or own_red(subject, green).get('id')
        out.append({'item_id': item['id'], 'green_proof_id': green.get('id'), 'red_proof_id': red_id,
                    'input_hashes': contract.get('input_hashes'), 'target_ids': sorted(contract.get('targets') or []),
                    'clarification_binding': contract.get('clarification_binding'),
                    'authority_refs': _authority_refs(contract)})
    return out


def validate_oracle_acceptance(subject: dict, package: dict, review: dict) -> dict:
    from .review_policy import review_version
    if review_version(subject)==1 and review.get('role') in {'item','branch','pr'} and review.get('perspective')!='test':
        return {} # The required independent test perspective owns oracle acceptance.
    oracles = review.get('test_oracles', [])
    _require(isinstance(oracles, list), 'Test oracle assessments must be an array.',
             field='test_oracles', rule='a JSON array (omit it on a non-pass verdict)')
    supported={'item','branch'}|({'pr'} if review_version(subject)==1 else set())
    if review.get('role') not in supported:
        _require(not oracles, 'Oracle approval belongs to independent item or branch review.',
                 field='test_oracles', rule='must be absent or [] for a ' + str(review.get('role')) + ' review',
                 expected=[], perspective=review.get('perspective') or review.get('role'))
        return {}
    implementers = set(subject.get('implementer_actors', [])) | {subject.get('actors', {}).get('implementer')}
    _require(review.get('actor_id') and review['actor_id'] not in implementers
             and review.get('invocation_ref') and review.get('review_id'), 'Actual independent reviewer identity and invocation required.')
    accepted = {}
    for index, oracle in enumerate(oracles):
        at = 'test_oracles[' + str(index) + ']'
        _require(isinstance(oracle, dict), 'Each oracle assessment must be an object.', field=at, rule='an object')
        item_id = oracle.get('item_id')
        item = next((i for i in subject.get('plan', {}).get('work_items', []) if i['id'] == item_id), None)
        _require(item and item.get('kind') == 'code', 'Oracle assessment needs a planned code item.',
                 field=at + '.item_id', rule='a planned code item')
        if review['role'] == 'item': _require(item_id == review.get('item_id'), 'Oracle assessment is outside the item review scope.',
                                              field=at + '.item_id', rule="the package's item", expected=review.get('item_id'))
        green = subject.get('verification_proofs', {}).get(oracle.get('green_proof_id'), {})
        red = subject.get('verification_proofs', {}).get(oracle.get('red_proof_id'), {})
        if not red and green.get('red_source'):
            red = green.get('red_baseline', {})
            lineage = green['red_source']
            _require(red.get('id') == oracle.get('red_proof_id') == lineage.get('proof_id')
                     and red.get('token') == lineage.get('token'),
                     'Sealed RED must match the original validated reuse lineage.')
        attempts = subject.get('items', {}).get(item_id, {}).get('attempts', [])
        _require(attempts and green.get('token') == attempts[-1].get('token')
                 and green.get('item_id') == item_id and red.get('item_id') == item_id
                 and green.get('passed') is True and green.get('fresh') is not False
                 and red.get('passed') is True and red.get('fresh') is not False,
                 'Current recorded RED/GREEN evidence for the item required.', field=at + '.green_proof_id',
                 rule="the passing, fresh GREEN of the item's current attempt and its linked RED (oracle_expectations)")
        _require(red.get('token') == green.get('token') or green.get('red_source', {}).get('proof_id') == red.get('id'),
                 'RED must belong to the attempt or its explicitly validated reuse lineage.', field=at + '.red_proof_id',
                 rule="the RED this GREEN is linked to (oracle_expectations)")
        _require(green.get('source_identity') and green['source_identity'] == subject.get('source_identity')
                 == package.get('source_identity'), 'Review must cover the actual corrected source.')
        contract = green.get('integrity', {}).get('contract', {})
        _require(contract.get('spec_hash') == subject.get('plan', {}).get('spec_hash')
                 and contract.get('item_contract_hash') == digest(item)
                 and contract.get('oracle_authority') == [
                     {'spec_hash': subject['plan']['spec_hash'], 'requirement_id': rid}
                     for rid in item.get('requirement_ids', [])],
                 'Oracle authority must match the current approved item and specification.')
        from .requested_lineage import validate_green_pair  # AP1: a reviewer-requested GREEN pairs with its lineage RED
        validate_green_pair(red.get('integrity', {}), green, contract)
        exact = 'Exact inputs, targets and user-answer versions required.'
        _require(oracle.get('input_hashes') == contract.get('input_hashes'), exact, field=at + '.input_hashes',
                 rule="exactly the GREEN contract's input_hashes", expected=contract.get('input_hashes'))
        _require(isinstance(oracle.get('target_ids', []), list) and set(oracle.get('target_ids', [])) == set(contract.get('targets', [])),
                 exact, field=at + '.target_ids', rule="the GREEN contract's full target set, not the failing subset",
                 expected=sorted(contract.get('targets', [])))
        live = clarification_binding_for(subject, {'item_id': item_id}, contract.get('clarification_binding_kind'))
        _require(oracle.get('clarification_binding') == contract.get('clarification_binding') == live, exact,
                 field=at + '.clarification_binding', rule="exactly the GREEN contract's clarification_binding",
                 expected=contract.get('clarification_binding'))
        authorities = {'spec:' + row['spec_hash'] + '#' + row['requirement_id'] for row in contract.get('oracle_authority', [])}
        _require(authorities and authorities.issubset(set(oracle.get('authority_refs', []))),
                 'Cite the independent authority and actual failure relevance.', field=at + '.authority_refs',
                 rule='every authority ref of the contract', expected=sorted(authorities))
        _require(oracle.get('failure_relevance') and oracle.get('rationale'),
                 'Cite the independent authority and actual failure relevance.', field=at + '.failure_relevance',
                 rule='nonempty failure_relevance and rationale')
        _require(green['id'] not in accepted, 'Duplicate oracle assessment for one proof.', field=at + '.green_proof_id',
                 rule='one assessment per GREEN')
        accepted[green['id']] = {'review_id': review['review_id'], 'source_identity': green['source_identity'],
            'red_proof_id': red['id'], 'clarification_binding': oracle['clarification_binding'],
            'semantic_status': 'reviewed'}
    if review.get('verdict') == 'pass':
        relevant = [i for i in subject.get('plan', {}).get('work_items', []) if i.get('kind') == 'code'
                    and (review['role'] != 'item' or i['id'] == review.get('item_id'))]
        for item in relevant:
            attempts = subject.get('items', {}).get(item['id'], {}).get('attempts', [])
            _require(attempts, 'Passing review requires executed code evidence.')
            current = [p for p in subject.get('verification_proofs', {}).values() if p.get('item_id') == item['id']
                       and p.get('token') == attempts[-1].get('token') and p.get('phase') == 'GREEN'
                       and p.get('passed') is True and p.get('fresh') is not False]
            _require(current and current[-1]['id'] in accepted, 'Passing review must assess the current code proof, oracle and failure discrimination.')
    from .review_policy import review_version
    if review_version(subject)==1 and review.get('verdict')=='pass' and review.get('perspective')=='test':
        from .test_challenges import validate_test_quality
        validate_test_quality(subject,package,review)
    return accepted
