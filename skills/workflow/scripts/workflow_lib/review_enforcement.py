"""Bound review inputs: pure logical bindings plus separately observed file facts."""
from pathlib import Path
from copy import deepcopy
from .document_units import digest
from .clarifications import clarification_binding, current_questions
from .test_inputs import capture_input_bindings
from .store import WorkflowError


def review_bindings(subject: dict, role: str, item_id: str | None = None, *, live: bool = False) -> dict:
    selected = [i for i in subject.get('plan', {}).get('work_items', []) if item_id is None or i['id'] == item_id]
    proofs, observed = {}, {}
    for item in selected:
        attempts = subject.get('items', {}).get(item['id'], {}).get('attempts', [])
        if not attempts: continue
        candidates = [p for p in subject.get('verification_proofs', {}).values()
            if p.get('item_id') == item['id'] and p.get('token') == attempts[-1].get('token')
            and p.get('phase') == 'GREEN' and p.get('passed') is True and p.get('fresh') is not False]
        if not candidates: continue
        proof = candidates[-1]
        contract = proof.get('integrity', {}).get('contract', {})
        proofs[proof['id']] = {'item_id': item['id'], 'token': proof.get('token'),
            'contract_hash': digest(contract), 'source_identity': proof.get('source_identity'),
            'stdout_ref': proof.get('stdout_ref'), 'stderr_ref': proof.get('stderr_ref')}
        expected = contract.get('input_bindings', {})
        if live:
            try:
                repo = subject['repositories'][proof['repo_id']]['location']
                observed[proof['id']] = capture_input_bindings(Path(repo), list(contract.get('input_hashes', {})))
            except (KeyError, OSError, ValueError, WorkflowError):
                observed[proof['id']] = {'unavailable': True}
        else: observed[proof['id']] = expected
    scope = {'item_id': item_id} if item_id is not None else {}
    from .finding_closure import finding_hash
    findings={f['id']:{'finding_hash':finding_hash(f),'finding':{k:v for k,v in f.items() if k not in {'status','resolution'}}}
        for f in subject.get('unresolved_findings',[]) if item_id is None or not f.get('item_id') or f['item_id']==item_id}
    return {'logical': {'policy_hash': digest(subject.get('enforcement', {})), 'role': role,
        'item_id': item_id, 'clarifications': clarification_binding(subject, scope),
        'question_answers': deepcopy(current_questions(subject, scope)), 'proofs': proofs,'findings':findings},
        'observed_inputs': observed}


def review_bindings_current(subject: dict, package: dict, *, live: bool) -> bool:
    binding = package.get('enforcement_bindings')
    if not isinstance(binding, dict): return False
    current = review_bindings(subject, package.get('role'), package.get('item_id'), live=live)
    from .review_policy import review_version
    if review_version(subject)==1:
        old=deepcopy(binding.get('logical',{}));now=deepcopy(current['logical'])
        input_findings=old.pop('findings',{});current_findings=now.pop('findings',{})
        if old!=now or any(current_findings.get(key)!=value for key,value in input_findings.items()):return False
        # Newly reported findings are outputs. They block progression separately,
        # but cannot retroactively change what the completed reviewer inspected.
        return not live or binding.get('observed_inputs')==current.get('observed_inputs')
    return binding == current if live else binding.get('logical') == current['logical']


def changed_review_bindings(subject: dict, package: dict) -> dict:
    """What changed since the package was prepared, for the refusal that names it (AUT-9): the binding keys that differ,
    the pending questions and the perspectives the scope requires. Never raises."""
    try:
        old = (package.get('enforcement_bindings') or {}).get('logical') or {}
        scope = {'role': package.get('role'), **({'item_id': package['item_id']} if package.get('item_id') else {})}
        now = review_bindings(subject, package.get('role'), package.get('item_id'), live=True)['logical']
        changed = sorted(key for key in set(old) | set(now) if old.get(key) != now.get(key))
        from .clarifications import clarification_blockers
        questions = sorted(str(q['id']) for q in clarification_blockers(subject, {'item_id': package['item_id']} if package.get('item_id') else {}))
        from .document_units import digest
        from .review_policy import review_requirements
        risk = subject.get('risk_assessments', {}).get(digest(scope), {}).get('risk', {})
        perspectives = list(review_requirements(subject, scope, risk).get('required_perspectives') or [])
        return {'changed': changed, 'question_ids': questions, 'perspectives': perspectives}
    except Exception:
        return {'changed': [], 'question_ids': [], 'perspectives': []}
