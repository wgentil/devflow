"""Conservative structured outcome classification and linked proof validation."""
import json
from .store import WorkflowError

CONTRACT_MISMATCH_BLOCKER = 'test-integrity:red-green-contract-mismatch'
# AL4: GREEN found no RED proof of the attempt under the current contract (evidence.py).
LINKED_RED_MISSING_BLOCKER = 'test-integrity:linked-red-missing'
# AM4: a proof binding field differs from the approved contract (store.py), and a legacy RED cannot be relabeled (evidence.py).
BINDING_FIELD_BLOCKER = 'test-integrity:proof-binding-differs'
LEGACY_RED_BLOCKER = 'test-integrity:legacy-red'
# AN2: the reducer's twins of AL4 (no versioned RED baseline) and of a retained RED baseline that differs (store.py).
BASELINE_MISSING_BLOCKER = 'test-integrity:red-baseline-missing'
RETAINED_BASELINE_BLOCKER = 'test-integrity:retained-red-baseline-differs'
# D12, AL3: the question binding a new item verification contract carries (see clarifications.verification_clarification_binding).
CLARIFICATION_BINDING_KIND = 'verification'


def parse_test_evidence(stdout: str, stderr: str, report_format: str, *, governing_receipt: dict | None = None) -> dict:
    from .evidence import _report
    outcomes = _report(stdout, stderr, report_format)
    # Generic failure reports establish outcome, not failure phase or relevance.
    classifications = {key: 'unknown' for key in outcomes}
    if report_format == 'json':
        report = json.loads(stdout)
        if report.get('schema') == 'devflow-test-report-v2':
            for row in report['tests']:
                phase = row.get('failure_phase')
                if row['outcome'] == 'failed' and phase == 'test-assertion':
                    classifications[row['id']] = 'assertion'
                elif phase in {'setup', 'import', 'discovery', 'teardown'}:
                    classifications[row['id']] = phase
    elif report_format == 'junit':
        from .junit_reports import failure_phases
        phases = failure_phases(stdout, governing_receipt)
        classifications = {key: 'assertion' if phases.get(key) == 'test-assertion' else phases.get(key, 'unknown')
                           for key in outcomes}
        return {'outcomes': outcomes, 'classification': classifications, 'failure_phases': phases,
                'limitation': 'JUnit assertion markers establish phase; independent review establishes business-rule relevance.'}
    return {'outcomes': outcomes, 'classification': classifications,
            'limitation': 'Generic reports do not substantiate assertion phase or business-rule relevance.'}


def validate_test_pair(red: dict, green: dict, contract: dict, *, require_review: bool = True) -> dict:
    def require(ok, reason, details=None):
        if not ok: raise WorkflowError('TEST_INTEGRITY_BLOCKED', reason, details)
    require(contract.get('schema_version') == 2 and contract.get('targets') and contract.get('input_hashes')
            and contract.get('tool') and (contract.get('oracle_review') if require_review else contract.get('oracle_authority')), 'Complete independently reviewed verification contract required.')
    require(red.get('phase') == 'RED' and green.get('phase') == 'GREEN'
            and red.get('passed') is True and green.get('passed') is True
            and red.get('contract') == contract == green.get('contract'), 'Matching linked proof contracts required.',
            # AL2: named, so the acceptance taxonomy never counts a re-captured RED for a changed contract as recovered.
            {'integrity': 'contract-mismatch', 'blocker_ids': [CONTRACT_MISMATCH_BLOCKER]})
    require(red.get('source_identity') and green.get('source_identity')
            and green.get('baseline_source') == red['source_identity'], 'Linked baseline and correction source identities required.')
    require(type(red.get('exit_code')) is int and red['exit_code'] != 0
            and green.get('exit_code') == 0, 'Actual failed baseline and successful correction required.')
    require(all(row.get('stdout_ref') and row.get('stderr_ref') for row in (red, green)), 'Raw reports must be retained.')
    targets = contract['targets']
    require(all(t in red.get('outcomes', {}) for t in targets)
            and any(red['outcomes'][t] == 'failed' and red.get('classification', {}).get(t) == 'assertion' for t in targets)
            and all(red['outcomes'][t] in {'failed', 'passed'} for t in targets)
            and all(green.get('outcomes', {}).get(t) == 'passed' for t in targets), 'Relevant target assertion failure and complete passing targets required.')
    return {'passed': True, 'baseline_source': red['source_identity'], 'source_identity': green['source_identity']}


def _extension_field(extension: dict, recorded) -> dict:
    """Task 27c F3: ``test_extension_hash`` of a new contract is the extension's content hash, so a renewed extension
    with the same content (after reverification, say) still matches an earlier RED. A proof recorded before carries the
    extension's per-attempt ``extension_hash`` there and replays in that form."""
    if isinstance(recorded, dict) and recorded.get('test_extension_hash') == extension['extension_hash']:
        return {'test_extension_hash': extension['extension_hash']}
    from .test_extensions import extension_content_hash
    return {'test_extension_hash': extension_content_hash(extension)}


def verification_integrity_contract(subject: dict, item: dict, input_hashes: dict, targets: list[str], argv: list[str], report_format: str, input_bindings: dict | None = None, protection_receipts: dict | None = None, *, recorded: dict | None = None, argv_files: dict | None = None) -> dict:
    """``recorded``: the contract of a proof being replayed. One recorded before AL3 (no ``clarification_binding_kind``) is
    checked against the full question binding it was made with; every new contract binds the verification projection.

    ``argv_files`` (task 27h): the bytes of the files the argv names besides its declared inputs
    (``evidence.argv_file_hashes``). Bound only when there are some, so a contract recorded before the binding, or with
    none, keeps its shape; a replay passes the recorded value."""
    from .test_extensions import current_extension
    extension=current_extension(subject,item) if subject.get('test_extensions',{}).get(item['id']) else None
    declared = item.get('verification_inputs')
    required_targets=list(item.get('verification_target_ids',[]))
    if extension:
        declared=list(declared or [])+list(extension['input_bindings'])
        required_targets+=extension['target_ids']
        if not input_bindings or any(input_bindings.get(name)!=binding for name,binding in extension['input_bindings'].items()):
            raise WorkflowError('TEST_INTEGRITY_BLOCKED','Additional regression inputs changed; preserve their locked bytes/identity across RED/GREEN.', {'integrity': 'locked-inputs'})
    if not isinstance(declared, list) or not declared or set(declared) != set(input_hashes):
        named = {}
        if isinstance(declared, list) and declared:  # task 27g: name the paths, so the recovery can verify the declared set
            named = {'declared': sorted(set(declared)), 'undeclared': sorted(set(input_hashes) - set(declared)),
                     'missing': sorted(set(declared) - set(input_hashes))}
        raise WorkflowError('TEST_INTEGRITY_BLOCKED', 'Approved item must declare all verification inputs.', {'item_id': item['id'], 'contract': 'declaration', **named})
    if set(required_targets) != set(targets):
        raise WorkflowError('TEST_INTEGRITY_BLOCKED', 'Targets differ from the approved item contract.', {'item_id': item['id']})
    if not isinstance(input_bindings, dict) or set(input_bindings) != set(input_hashes) or any(
            binding.get('sha256') != input_hashes[name] for name,binding in input_bindings.items()):
        raise WorkflowError('TEST_INTEGRITY_BLOCKED', 'Actual input identity bindings required.', {'integrity': 'locked-inputs'})
    authority = item.get('requirement_ids')
    if not subject.get('plan', {}).get('spec_hash') or not isinstance(authority, list) or not authority:
        raise WorkflowError('TEST_INTEGRITY_BLOCKED', 'Approved specification and requirement authority required before runtime capture.', {'item_id': item['id'], 'contract': 'authority'})
    from .clarifications import clarification_binding_for
    from .document_units import digest
    kind = CLARIFICATION_BINDING_KIND if recorded is None else (recorded or {}).get('clarification_binding_kind')
    return {**(_extension_field(extension, recorded) if extension else {}),'schema_version': 2, 'targets': sorted(set(targets)), 'input_hashes': input_hashes,
            'tool': list(argv), **({'argv_file_hashes': dict(argv_files)} if argv_files else {}),
            'report_format': report_format, 'input_bindings': input_bindings,
            'oracle_authority': [{'spec_hash': subject['plan']['spec_hash'], 'requirement_id': rid} for rid in authority],
            'clarification_binding': clarification_binding_for(subject, {'item_id': item['id']}, kind),
            **({'clarification_binding_kind': kind} if kind else {}),
            'spec_hash': subject['plan']['spec_hash'], 'item_id': item['id'], 'item_contract_hash': digest(item),
            **({'protection_context_hash': digest(protection_receipts)} if protection_receipts is not None else {})}
