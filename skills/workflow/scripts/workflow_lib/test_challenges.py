"""Optional owned counterexamples and independently assessed assertion relevance.

Authorized project test commands are trusted code, not a sandbox. A challenge
never authorizes commands and never constitutes an accepted workflow proof alone.
"""
from copy import deepcopy
import hashlib
from pathlib import Path,PurePosixPath
import tempfile
from .store import WorkflowError
from .document_units import digest
from .review_policy import bounded
from .test_integrity import parse_test_evidence,validate_test_pair
from .subprocess_env import minimal_env


def need(ok,message,*,field=None,rule=None):
    """Task 27c F6: a refusal of a submitted test-perspective report names its report field and the rule it broke."""
    if not ok:raise WorkflowError('TEST_QUALITY_BLOCKED',message+(f' ({field}: {rule})' if field else ''),
        {'field':field,'rule':rule,'perspective':'test'} if field else None)


def _paths(repo,names):
    need(isinstance(names,list) and names and len(names)==len(set(names)), 'Explicit unique source and fixture paths required.')
    result={}
    for name in names:
        need(isinstance(name,str) and name and '\\' not in name and not PurePosixPath(name).is_absolute()
             and not set(PurePosixPath(name).parts)&{'..','.git'},'Challenge paths must stay in the owned snapshot.')
        path=repo/name
        need(path.is_file() and path.resolve().is_relative_to(repo) and
             not any(p.is_symlink() for p in [path,*path.parents] if p!=repo.parent),'No missing, external or symlinked inputs.')
        result[name]=path
    return result


def execute_challenge(repository:Path,request:dict,artifact_dir:Path)->dict:
    """Execute ONLY a caller-authorized argv in two disposable selected-input copies.

    The caller must supply all required source/test/oracle/config inputs and its
    ordinary live execution reservation. The result is supplementary diagnostic
    evidence, never a substitute for independently accepted RED/GREEN.
    """
    from .limits import settings_at
    bounded(request,settings=settings_at(Path(repository)));repo=Path(repository).resolve();artifacts=Path(artifact_dir).resolve()
    need(not artifacts.is_relative_to(repo) and not repo.is_relative_to(artifacts),'Keep challenge output outside user source.')
    source=_paths(repo,request.get('source_paths'));inputs=_paths(repo,request.get('input_paths'))
    need(not set(source)&set(inputs),'Source and protected fixtures must be disjoint.')
    paths={**source,**inputs};original={name:path.read_bytes() for name,path in paths.items()}
    hashes={name:hashlib.sha256(data).hexdigest() for name,data in original.items()}
    need(request.get('schema_version')==1 and request.get('input_hashes')==hashes,'Exact complete current source/fixture hashes required.')
    replacements=request.get('replacements');changed=dict(original)
    need(isinstance(replacements,list) and replacements,'Declare a meaningful incorrect behavior.')
    for replacement in replacements:
        name=replacement.get('path');before=replacement.get('before');after=replacement.get('after')
        need(name in source and name not in request.get('protected_paths',[]),'Only declared implementation source may change.')
        need(isinstance(before,str) and before and isinstance(after,str) and before!=after,'Reject empty/no-op replacement.')
        old=before.encode();new=after.encode()
        need(changed[name].count(old)==1,'Literal preimage must occur exactly once.')
        changed[name]=changed[name].replace(old,new,1)
    argv=request.get('argv');targets=request.get('target_ids');timeout=request.get('timeout_seconds')
    need(isinstance(argv,list) and argv and all(isinstance(a,str) and a for a in argv)
         and isinstance(targets,list) and targets and all(isinstance(t,str) and t for t in targets)
         and type(timeout) is int and 0<timeout<=900,'Explicit authorized test command, targets and finite timeout required.')
    need(request.get('incorrect_behavior') and request.get('authority_refs'),'Cite independently intended behavior and the wrong alternative.')
    # Absolute executable paths are supported; arguments cannot point back into
    # the user's checkout. Trusted test code itself is not OS-sandboxed.
    need(all(str(repo) not in arg for arg in argv),'Test argv must use the disposable copy, not the user checkout.')
    from .evidence import _blob
    from .native_models import run_bounded,NativeError
    def run(files):
        with tempfile.TemporaryDirectory(prefix='devflow-challenge-') as directory:
            copy=Path(directory)
            for name,data in files.items():
                target=copy/name;target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes(data)
            try:
                process=run_bounded(argv,copy,timeout,raw=True, env=minimal_env())
                stdout=process.stdout;stderr=process.stderr
                try:parsed=parse_test_evidence(stdout.decode('utf-8','strict'),stderr.decode('utf-8','replace'),request.get('report_format','json'))
                except (WorkflowError,ValueError,KeyError,TypeError,UnicodeError):parsed={'outcomes':{},'classification':{}}
                result={**parsed,'exit_code':process.returncode,'stdout_ref':_blob(artifacts,stdout),
                        'stderr_ref':_blob(artifacts,stderr),'capture_encoding':'raw-bytes',
                        'source_hash':digest({n:hashlib.sha256(d).hexdigest() for n,d in files.items()})}
            except NativeError as exc:
                result={'outcomes':{},'classification':{},'exit_code':None,'failure':str(exc)}
            result['inputs_unchanged']=all((copy/name).is_file() and (copy/name).read_bytes()==data for name,data in files.items())
            return result
    baseline=run(original);mutant=run(changed)
    unchanged=all(path.read_bytes()==original[name] for name,path in paths.items())
    need(unchanged,'User source or fixture changed during the experiment; discard this result.')
    available=baseline['inputs_unchanged'] and baseline['exit_code']==0 and all(baseline['outcomes'].get(t)=='passed' for t in targets)
    detected=available and mutant['inputs_unchanged'] and type(mutant['exit_code']) is int and mutant['exit_code']!=0 and all(
        mutant['outcomes'].get(t) in {'passed','failed'} for t in targets) and any(
        mutant['outcomes'].get(t)=='failed' and mutant['classification'].get(t)=='assertion' for t in targets)
    receipt={'schema_version':1,'request_hash':digest(request),'input_hashes':hashes,'request':deepcopy(request),
        'baseline':baseline,'changed':mutant,'user_source_unchanged':unchanged,'detected':detected,
        'disposition':'detected' if detected else 'baseline-unavailable' if not available else 'survived',
        'acceptance':'supplementary-diagnostic-only'}
    receipt['challenge_hash']=digest(receipt)
    return receipt


def _fails(red,targets):
    """A cited target failed by assertion in ``red``."""
    integrity=red.get('integrity') or {}
    return any((integrity.get('outcomes') or {}).get(t)=='failed' and (integrity.get('classification') or {}).get(t)=='assertion'
               for t in targets)


def retained(red,green):
    """Task 27f G2: ``red`` is not the current GREEN's own RED (its attempt, or its recorded reuse/lineage source)."""
    return red.get('token')!=green.get('token') and (green.get('red_source') or {}).get('proof_id')!=red.get('id')


def own_red(subject,green):
    """The RED the current GREEN pairs with, by evidence.py's selection: its recorded source, else the latest RED of its
    attempt under the same integrity contract."""
    proofs=subject.get('verification_proofs',{})
    source=green.get('red_source') or {}
    if source.get('proof_id'):
        return proofs.get(source['proof_id']) or green.get('red_baseline') or {}
    contract=(green.get('integrity') or {}).get('contract')
    reds=[p for p in proofs.values() if p.get('phase')=='RED' and p.get('passed') is True and p.get('token')==green.get('token')
          and (p.get('integrity') or {}).get('contract')==contract]
    return reds[-1] if reds else {}


def retained_red_refusal(subject,red,green):
    """Task 27f G2, option A (user decision): why ``red``, a RED of an earlier attempt, cannot stand for a behaviour's
    discrimination under the current GREEN, or None when it can:
    (i) a passed, fresh, versioned RED of this item's earlier attempt; (ii) ``contract_additions`` holds: every
    non-additive contract field equal, every RED-bound file and locked input byte-identical in the GREEN, targets only
    added, the runner argv extended only by added files, and the runner binary unchanged; (v) its source differs from the
    GREEN's. (iii), a cited target failing by assertion, and (iv), the current pair, are checked by the caller."""
    from .requested_lineage import contract_additions
    item_id=green.get('item_id')
    tokens=[a.get('token') for a in subject.get('items',{}).get(item_id,{}).get('attempts',[])]
    integrity=red.get('integrity') if isinstance(red.get('integrity'),dict) else {}
    green_integrity=green.get('integrity') or {}
    if red.get('phase')!='RED' or red.get('passed') is not True or red.get('fresh') is False:
        return 'not a passed, fresh RED'
    if red.get('item_id')!=item_id:
        return 'a RED of another item'
    if red.get('token') not in tokens[:-1]:
        return "not a RED of an earlier attempt of this item"
    if (integrity.get('phase')!='RED' or integrity.get('passed') is not True or type(integrity.get('exit_code')) is not int
            or integrity.get('exit_code')==0 or not (integrity.get('stdout_ref') and integrity.get('stderr_ref'))
            or not isinstance(integrity.get('contract'),dict)):
        return 'no versioned RED evidence'
    try:
        contract_additions(integrity['contract'],green_integrity.get('contract') or {})
    except WorkflowError as exc:
        return 'its bound test files, runner or contract changed: '+exc.message
    runner=red.get('runner')
    if isinstance(runner,dict) and (green.get('runner') or {}).get('sha256')!=runner.get('sha256'):
        return 'the runner binary changed'
    if integrity.get('source_identity')==green_integrity.get('source_identity'):
        return 'it ran on the same source as the GREEN'
    return None


def red_evidence(subject,green,targets):
    """Task 27f G2: the REDs that can stand for a behaviour citing ``targets`` under ``green``: its own pair's RED (when
    that pair validates and its source differs) and every qualifying retained RED, each with a cited target failing by
    assertion. Returns (qualifying ids, {refused id: reason})."""
    from .requested_lineage import validate_green_pair
    verification=(green.get('integrity') or {}).get('contract') or {}
    qualifying,refused=[],{}
    own=own_red(subject,green)
    try:
        validate_green_pair(own.get('integrity') or {},green,verification)
        pair=(own.get('integrity') or {}).get('source_identity')!=(green.get('integrity') or {}).get('source_identity')
    except WorkflowError:
        pair=False
    if own.get('id') and pair and _fails(own,targets):
        qualifying.append(own['id'])
    if not pair:
        return qualifying,{**({own['id']:'the current RED/GREEN pair does not validate'} if own.get('id') else {})}
    for pid,red in subject.get('verification_proofs',{}).items():
        if red is own or red.get('phase')!='RED' or red.get('item_id')!=green.get('item_id') or not retained(red,green):
            continue
        problem=retained_red_refusal(subject,red,green)
        if problem:refused[pid]=problem
        elif _fails(red,targets):qualifying.append(pid)
        else:refused[pid]='no cited target failed by assertion in it'
    return qualifying,refused


def target_split(subject,green,behavior_targets):
    """Task 27j item 5 (M6-F1): a behavior's targets, and those a qualifying RED shows failing by assertion under ``green``.
    A red-evidence decision applies only to a behavior with none proven, naming all of its targets."""
    targets=[t for t in behavior_targets or [] if isinstance(t,str)]
    return {'behavior_target_ids':targets,'proven_target_ids':[t for t in targets if red_evidence(subject,green,[t])[0]]}


def _no_red_evidence(subject,green,row,targets,wrong,alternative,cited,behavior_targets=None):
    """Task 27f side defect 1: the cited RED does not show a cited target failing. If another admissible RED does, the
    reviewer can cite it (a field refusal). If none does, no report can cure it: RED_EVIDENCE_UNAVAILABLE, whose recovery is
    the evidence step (a regression test in a new test file under unchanged RED-bound files), never a redispatch."""
    qualifying,refused=red_evidence(subject,green,targets)
    refused={**refused,**cited}
    if qualifying:
        need(False,'Actual relevant assertion RED required, not setup/import failure or unrelated RED.',
             field=wrong+'.red_proof_id',rule='cite a RED in which a cited target failed by assertion: '+', '.join(qualifying))
    raise WorkflowError('TEST_QUALITY_BLOCKED','No RED shows a cited target of behaviour '+str(row.get('id'))+' failing by '
        'assertion: not the current attempt\'s RED, and no retained RED of an earlier attempt whose bound test files and '
        'runner are unchanged. No reviewer report can supply it; regression tests for a review-driven fix go in a new test '
        'file (`build extend-tests`) so the earlier RED-bound files stay byte-identical.',
        {'field':wrong+'.red_proof_id','rule':'a RED in which a cited target failed by assertion','perspective':'test',
         'reason':'RED_EVIDENCE_UNAVAILABLE','item_id':green.get('item_id'),'behavior_id':row.get('id'),
         'target_ids':list(targets),'red_proof_id':alternative.get('red_proof_id'),
         **target_split(subject,green,behavior_targets if behavior_targets is not None else targets),
         'refused_reds':{str(k):v for k,v in sorted(refused.items(),key=lambda kv:str(kv[0]))}})


# The oracle labels a test review may give a behavior; report_contract lists them for the reviewer (task 27b F6).
ORACLE_KINDS=('approved-rule','actual-user-decision','independent-example','published-contract')


def validate_test_quality(subject:dict,package:dict,report:dict)->dict:
    """Validate an independent review's semantic mapping against real bound proof.

    Meaning/relevance is reviewer judgment; schema validation cannot establish
    that an English assertion is correct. Existing identity/transport gates apply.
    """
    from .implementation_contracts import selected_contracts,contract_current,contract_binding,unverified_targets
    scope={'role':report.get('role','session'),**({'item_id':report['item_id']} if report.get('item_id') else {})}
    contracts=selected_contracts(subject,scope)
    need(contracts and all(contract_current(subject,c) for c in contracts),'Current derived intent required for test-quality assessment.',
         field='test_quality',rule='the item or scope needs a current implementation contract before a test review')
    need(package.get('source_identity')==subject.get('source_identity') and subject.get('source_identity'),'Review actual current source.',
         field='package_hash',rule='the package must be prepared on the current source')
    quality=report.get('test_quality',{})
    need(isinstance(quality,dict) and 'contract_binding' in quality,'Bind test quality to exact derived contracts.',
         field='test_quality.contract_binding',rule='required: the package adversarial_bindings.inputs.contract_hash')
    need(quality.get('contract_binding')==contract_binding(subject,scope),'Bind test quality to exact derived contracts.',
         field='test_quality.contract_binding',rule='must equal the package adversarial_bindings.inputs.contract_hash')
    behaviors=quality.get('behaviors');expected={(c['scope'].get('item_id'),b['id']):(c,b) for c in contracts for b in c['behaviors']}
    def key(row):return (row.get('item_id',report.get('item_id')),row.get('id'))
    # Task 27i (ruling IA7): an item package carries its dependencies' contracts as context (carried_contracts). A row
    # for a carried behavior is accepted as carried, never as this item's evidence; any other difference is named.
    carried=carried_behavior_keys(subject,scope)-set(expected)
    rows=[b for b in behaviors if isinstance(b,dict)] if isinstance(behaviors,list) else []
    carried_rows=[b for b in rows if key(b) in carried]
    own_rows=[b for b in rows if key(b) not in carried]
    if isinstance(behaviors,list) and len(rows)==len(behaviors) and (len(own_rows)!=len(expected) or {key(b) for b in own_rows}!=set(expected)):
        named=lambda keys:sorted(str(i)+':'+str(b) for i,b in keys)
        seen=[key(b) for b in own_rows]
        raise WorkflowError('TEST_QUALITY_BLOCKED','Map every changed behavior to assertions. (test_quality.behaviors: exactly '
            'one row per contract behavior of this scope)',{'field':'test_quality.behaviors','perspective':'test',
            'rule':'exactly one row for each of '+', '.join(named(expected))+(('; rows for the carried behaviors '
                +', '.join(named(carried))+' are accepted as carried') if carried else ''),
            'missing_behaviors':named(set(expected)-set(seen)),
            'unexpected_behaviors':named({k for k in seen if k not in expected}),
            'duplicate_behaviors':named({k for k in seen if seen.count(k)>1})})
    behaviors=own_rows if isinstance(behaviors,list) and len(rows)==len(behaviors) else behaviors
    need(isinstance(behaviors,list) and len(behaviors)==len(expected) and all(isinstance(b,dict) for b in behaviors) and {key(b) for b in behaviors}==set(expected),'Map every changed behavior to assertions.',
         field='test_quality.behaviors',rule='exactly one row per contract behavior (id, and item_id outside an item package)')
    need(isinstance(quality.get('limitations'),list),'Disclose limitations explicitly, including an empty list when none are known.',
         field='test_quality.limitations',rule='required array, [] when none')
    accepted={}
    for row in behaviors:
        contract,behavior=expected[key(row)];authority=set(behavior['authority_refs'])
        at='test_quality.behaviors['+str(row.get('id'))+']'
        need(row.get('oracle_kind') in ORACLE_KINDS
             and row.get('oracle_rationale') and authority.issubset(set(row.get('authority_refs',[]))), 'Do not copy expected values from implementation output.',
             field=at+'.oracle_kind',rule='oracle_kind from the allowed list, an oracle_rationale, and every authority_ref of the behavior')
        assertions=row.get('assertions',[]);alternatives=row.get('incorrect_behaviors',[])
        exemption=_red_exemption(subject,contract,behavior,row,at,assertions) if row.get('red_exemption') is not None else None
        if exemption is None:_honest_no_red(subject,contract,behavior,row,at,alternatives)
        need(isinstance(assertions,list) and assertions and all(isinstance(a,dict) and a.get('target_id') and a.get('input_path') and a.get('assertion_ref') for a in assertions), 'Map authority to actual assertion locations and targets.',
             field=at+'.assertions',rule='a nonempty array of {target_id, input_path, assertion_ref}')
        need(isinstance(alternatives,list) and (exemption or alternatives) and all(a.get('text') and a.get('failure_relevance') for a in alternatives),'Identify plausible wrong behaviors and why the assertion detects them.',
             field=at+'.incorrect_behaviors',rule='a nonempty array, each with text and failure_relevance')
        unverified,sources=unverified_targets(subject,contract)
        if unverified:  # task 27e (AV1, M6): the contract, not this report, breaks the coverage and GREEN rules below
            item_id=contract['scope'].get('item_id')
            raise WorkflowError('TEST_QUALITY_BLOCKED','The implementation contract names '+' and '.join(sources)+' targets that '
                +(('item '+item_id) if item_id else 'this scope')+"'s own verification does not run: "+', '.join(unverified)
                +'. No report can assert them inside its GREEN; renew the contract (`build extend-tests`, or take them out '
                'of the contract), then review a new package.',
                {'field':at+'.assertions','rule':"contract targets must be in the item's own verification",'perspective':'test',
                 'reason':'CONTRACT_TARGET_UNVERIFIED',**({'item_id':item_id} if item_id else {}),'target_ids':unverified,
                 'sources':sources})
        required=set(behavior.get('target_ids',[]))|{t for n in contract.get('neighboring',[]) for t in n.get('target_ids',[])}
        need(required.issubset({a['target_id'] for a in assertions}),'Cover declared behavior and at-risk neighboring targets.',
             field=at+'.assertions',rule='assert every target of the behavior and of its neighboring cases: '+', '.join(sorted(required)))
        for number,alternative in enumerate(alternatives):
            wrong=at+'.incorrect_behaviors['+str(number)+']'
            green=subject.get('verification_proofs',{}).get(alternative.get('green_proof_id'),{})
            red=subject.get('verification_proofs',{}).get(alternative.get('red_proof_id'),{})
            if not red and green.get('red_source',{}).get('proof_id')==alternative.get('red_proof_id'):red=green.get('red_baseline',{})
            need(green.get('passed') is True and green.get('fresh') is not False and red.get('passed') is True
                 and red.get('fresh') is not False and green.get('source_identity')==subject['source_identity'],'Actual current linked regression evidence required; a disposition cannot manufacture proof.',
                 field=wrong+'.red_proof_id',rule='a passing, fresh RED and current GREEN proof of this run')
            item_id=contract['scope'].get('item_id')
            if item_id:
                attempts=subject.get('items',{}).get(item_id,{}).get('attempts',[])
                need(attempts and green.get('item_id')==item_id and red.get('item_id')==item_id
                     and green.get('token')==attempts[-1].get('token'), 'A behavior must use its own current item attempt proof.',
                     field=wrong+'.green_proof_id',rule="the GREEN of the item's current attempt")
            integrity=green.get('integrity',{});verification=integrity.get('contract',{})
            from .requested_lineage import validate_green_pair
            relevant=alternative.get('target_ids',[])
            if retained(red,green):  # task 27f G2 (option A): a retained RED of an earlier attempt, a separate path
                validate_green_pair(own_red(subject,green).get('integrity',{}),green,verification)  # (iv) the current pair
                problem=retained_red_refusal(subject,red,green)
                if problem:_no_red_evidence(subject,green,row,relevant,wrong,alternative,{red.get('id'):problem},behavior.get('target_ids'))
            else:
                validate_green_pair(red.get('integrity',{}),green,verification)
                need(red['integrity']['source_identity']!=integrity['source_identity'],'Unchanged source does not demonstrate a corrected implementation defect.',
                     field=wrong+'.red_proof_id',rule='the RED must be on source before the correction')
            need(all(a['target_id'] in verification['targets'] and a['input_path'] in verification['input_hashes'] for a in assertions),'Assertions must exist in the executed locked verifier inputs.',
                 field=at+'.assertions',rule="each target_id and input_path must be in the GREEN's verification contract")
            need(relevant and set(relevant).issubset({a['target_id'] for a in assertions}),
                 'Cite only targets this behavior asserts.',
                 field=wrong+'.target_ids',rule="nonempty, and each target_id one of this behavior's assertions[].target_id")
            if not _fails(red,relevant):
                _no_red_evidence(subject,green,row,relevant,wrong,alternative,{},behavior.get('target_ids'))
            for challenge_id in alternative.get('challenge_ids',[]):
                challenge=subject.get('test_challenges',{}).get(challenge_id,{})
                need(challenge.get('detected') is True and challenge.get('user_source_unchanged') is True,'Surviving relevant wrong behavior prevents a pass.',
                     field=wrong+'.challenge_ids',rule='each cited challenge detected the wrong behavior with user source unchanged')
        accepted[(str(key(row)[0])+':'+row['id'])]={'authority_refs':sorted(authority),'assertion_targets':[a['target_id'] for a in assertions],
            **({'evidence':'accepted without RED','red_exemption':exemption} if exemption else {})}
    return {'passed':True,'behaviors':accepted,'contract_binding':quality['contract_binding'],'limitations':quality['limitations'],
            **({'carried_behaviors':sorted(str(key(b)[0])+':'+str(key(b)[1]) for b in carried_rows)} if carried_rows else {}),
            **({'red_exemptions':{k:v['red_exemption'] for k,v in accepted.items() if v.get('red_exemption')}}
               if any(v.get('red_exemption') for v in accepted.values()) else {})}


def carried_behavior_keys(subject,scope):
    """Task 27i (ruling IA7): the (item_id, behavior id) pairs of the contracts an item package carries as context: those
    of the item's dependencies, transitively. Empty outside an item scope."""
    item_id=scope.get('item_id') if isinstance(scope,dict) else None
    if not item_id:return set()
    graph={i['id']:i.get('dependencies') or [] for i in subject.get('plan',{}).get('work_items',[]) if isinstance(i,dict)}
    seen,pending=set(),list(graph.get(item_id,[]))
    while pending:
        dependency=pending.pop()
        if dependency in seen or dependency==item_id:continue
        seen.add(dependency);pending.extend(graph.get(dependency,[]))
    contracts=subject.get('implementation_contracts',{})
    return {(dependency,b.get('id')) for dependency in seen for b in (contracts.get('item:'+dependency) or {}).get('behaviors',[])
            if isinstance(b,dict)}


def _current_green(subject,item_id):
    """The latest passed, fresh GREEN of the item's current attempt, or None."""
    attempts=subject.get('items',{}).get(item_id,{}).get('attempts',[])
    token=attempts[-1].get('token') if attempts else None
    greens=[p for p in subject.get('verification_proofs',{}).values() if p.get('item_id')==item_id and p.get('token')==token
            and p.get('phase')=='GREEN' and p.get('passed') is True and p.get('fresh') is not False]
    return greens[-1] if greens else None


def _red_exemption(subject,contract,behavior,row,at,assertions):
    """Task 27i (ruling IA2): a behavior accepted without RED. Only with the person's recorded red-evidence decision
    (choice accept-without-red) for this item, behavior and targets, only while no RED qualifies for the behavior's targets
    under the item's current GREEN, and only when every target passes in that GREEN. Never a RED-proven behavior."""
    from .human_approvals import red_evidence_decision
    field=at+'.red_exemption'
    item_id=contract['scope'].get('item_id')
    targets=[t for t in behavior.get('target_ids',[]) if isinstance(t,str)]
    found=red_evidence_decision(subject,item_id,behavior['id']) if item_id else None
    need(found is not None and found[0]==row.get('red_exemption')
         and sorted(found[1]['subject'].get('target_ids') or [])==sorted(targets),
         'A red_exemption cites the person\'s recorded red-evidence decision for this behavior.',
         field=field,rule='the approval key `run approve` returned for kind red-evidence-decision, choice accept-without-red, '
                          'this item, behavior and targets')
    green=_current_green(subject,item_id)
    verification=(green or {}).get('integrity',{}).get('contract',{})
    need(green is not None and targets and all((green.get('integrity',{}).get('outcomes') or {}).get(t)=='passed' for t in targets),
         'An exempted behavior still passes in the current GREEN.',field=field,rule="every target passes in the item's current GREEN")
    need(all(a['target_id'] in verification.get('targets',[]) and a['input_path'] in verification.get('input_hashes',{}) for a in assertions),
         'Assertions must exist in the executed locked verifier inputs.',field=at+'.assertions',
         rule="each target_id and input_path must be in the GREEN's verification contract")
    qualifying,_=red_evidence(subject,green,targets)
    need(not qualifying,'A RED shows this behavior; cite it instead of the exemption.',field=field,
         rule='cite a RED in which a cited target failed by assertion: '+', '.join(qualifying))
    return found[0]


def applicable_red_exemptions(subject,scope):
    """Task 27j (M6-F2): ``{item_id: {behavior_id: {'approval_key', 'target_ids'}}}`` for the behaviors of ``scope``'s
    contracts that ``_red_exemption`` accepts: the person's accept-without-red decision names all of the behavior's
    targets, every target passes in the item's current GREEN, and no RED qualifies for them. The package lists these and
    `review record` requires each one's row to cite its approval key."""
    from .human_approvals import red_evidence_decision
    from .implementation_contracts import selected_contracts
    out={}
    try:contracts=selected_contracts(subject,scope)
    except (WorkflowError,KeyError,TypeError,AttributeError):return out
    for contract in contracts:
        item_id=((contract or {}).get('scope') or {}).get('item_id') if isinstance(contract,dict) else None
        green=_current_green(subject,item_id) if item_id else None
        if green is None:continue
        outcomes=(green.get('integrity') or {}).get('outcomes') or {}
        for behavior in contract.get('behaviors') or []:
            targets=[t for t in (behavior.get('target_ids') or []) if isinstance(t,str)] if isinstance(behavior,dict) else []
            found=red_evidence_decision(subject,item_id,behavior.get('id'),targets=targets) if targets else None
            if not found or not all(outcomes.get(t)=='passed' for t in targets) or red_evidence(subject,green,targets)[0]:continue
            out.setdefault(item_id,{})[behavior['id']]={'approval_key':found[0],'target_ids':list(targets)}
    return out


def _retained_covers(subject,item_id,token,current,runner,proof,targets):
    """Task 27i (ruling IA2): ``proof`` is a valid retained RED (task 27f G2, option A) for a RED being recorded under
    ``current``: a passed, fresh, versioned RED of an earlier attempt of this item whose bound test files and runner are
    byte-identical (``contract_additions``, the runner binary), in which a target failed by assertion."""
    from .requested_lineage import contract_additions
    tokens=[a.get('token') for a in subject.get('items',{}).get(item_id,{}).get('attempts',[])]
    integrity=proof.get('integrity') if isinstance(proof.get('integrity'),dict) else {}
    if (proof.get('phase')!='RED' or proof.get('item_id')!=item_id or proof.get('passed') is not True or proof.get('fresh') is False
            or proof.get('token')==token or proof.get('token') not in tokens or not isinstance(integrity.get('contract'),dict)):
        return False
    try:
        contract_additions(integrity['contract'],current)
    except WorkflowError:
        return False
    if isinstance(proof.get('runner'),dict) and isinstance(runner,dict):
        if proof['runner'].get('sha256')!=runner.get('sha256'):return False
    elif current.get('argv_file_hashes'):  # review M2: no runner record to compare while the argv names a runner file
        return False
    return _fails(proof,targets)


def behavior_covered(subject,item_id,targets):
    """Task 27i (review I1): the G2 option A rule used at RED time and package time, for a caller with neither in hand
    (the contract-merge route). Under the item's current GREEN, ``red_evidence`` (its own pair's RED or a valid retained
    RED); without a GREEN, the latest passed RED of the current attempt or a valid retained RED for it; without either,
    nothing covers the behavior."""
    green=_current_green(subject,item_id)
    if green is not None:
        return bool(red_evidence(subject,green,targets)[0])
    attempts=subject.get('items',{}).get(item_id,{}).get('attempts',[])
    token=attempts[-1].get('token') if attempts else None
    proofs=subject.get('verification_proofs',{})
    reds=[p for p in proofs.values() if p.get('phase')=='RED' and p.get('item_id')==item_id and p.get('token')==token
          and p.get('passed') is True and p.get('fresh') is not False and isinstance(p.get('integrity'),dict)]
    if not reds:return False
    latest=reds[-1]
    if _fails(latest,targets):return True
    current=latest['integrity'].get('contract') or {}
    return any(_retained_covers(subject,item_id,token,current,latest.get('runner'),p,targets) for p in proofs.values())


def uncovered_at_red(subject,item_id,token,integrity,runner):
    """Task 27i (ruling IA2): the behaviors of the item's implementation contract, among those whose targets this RED
    runs, that are covered neither by this RED (a target failed by assertion) nor by a valid retained RED, nor by the
    person's recorded accept-without-red decision."""
    from .human_approvals import red_evidence_decision
    contract=(subject.get('implementation_contracts') or {}).get('item:'+item_id)
    if not isinstance(contract,dict):return []
    current=(integrity or {}).get('contract') or {}
    ran=set(current.get('targets') or [])
    missing=[]
    for behavior in contract.get('behaviors') or []:
        targets=[t for t in (behavior.get('target_ids') or []) if isinstance(t,str)] if isinstance(behavior,dict) else []
        if not targets or not set(targets)&ran or _fails({'integrity':integrity},targets):continue
        if red_evidence_decision(subject,item_id,behavior.get('id'),targets=targets):continue
        if any(_retained_covers(subject,item_id,token,current,runner,p,targets) for p in subject.get('verification_proofs',{}).values()):
            continue
        missing.append(behavior)
    return missing


def package_red_guard(subject,item_id):
    """Task 27i (ruling IA2): the same check at package time, before any reviewer runs: every behavior whose targets the
    item's current GREEN runs has a qualifying RED (its own pair's or a retained one), unless the person recorded an
    accept-without-red decision for it."""
    from .human_approvals import red_evidence_decision
    contract=(subject.get('implementation_contracts') or {}).get('item:'+item_id)
    green=_current_green(subject,item_id)
    if not isinstance(contract,dict) or green is None:return
    ran=set(((green.get('integrity') or {}).get('contract') or {}).get('targets') or [])
    for behavior in contract.get('behaviors') or []:
        targets=[t for t in (behavior.get('target_ids') or []) if isinstance(t,str)] if isinstance(behavior,dict) else []
        if not targets or not set(targets)&ran or red_evidence_decision(subject,item_id,behavior.get('id'),targets=targets):continue
        qualifying,refused=red_evidence(subject,green,targets)
        if not qualifying:
            raise WorkflowError('TEST_QUALITY_BLOCKED','No RED shows a target of behaviour '+str(behavior.get('id'))+' failing by '
                'assertion: not the current attempt\'s RED and no retained RED whose bound test files and runner are unchanged. '
                'No reviewer can supply it, so no package is prepared; the person decides.',
                {'field':'package','rule':'every contract behavior has RED evidence','perspective':'test',
                 'reason':'RED_EVIDENCE_UNAVAILABLE','item_id':item_id,'behavior_id':behavior.get('id'),'target_ids':targets,
                 **target_split(subject,green,targets),
                 'refused_reds':{str(k):v for k,v in sorted(refused.items(),key=lambda kv:str(kv[0]))}})


def _honest_no_red(subject,contract,behavior,row,at,alternatives):
    """Task 27i (W8 test-3/test-4, ruling IA7): a reviewer who honestly reports that a behavior has no RED (an empty
    incorrect_behaviors list, or a wrong behavior with no red_proof_id) is answered from the evidence: when no RED
    qualifies for the behavior's targets under the item's current GREEN, RED_EVIDENCE_UNAVAILABLE (the person's
    red-evidence decision, never a redispatch); when one does, the field refusal names it."""
    entries=alternatives if isinstance(alternatives,list) else []
    if entries and all(isinstance(a,dict) and a.get('red_proof_id') for a in entries):return
    targets=[t for t in behavior.get('target_ids',[]) if isinstance(t,str)]
    item_id=contract['scope'].get('item_id')
    if not targets or not item_id:return
    proofs=subject.get('verification_proofs',{})
    cited=next((proofs.get(a.get('green_proof_id')) for a in entries if isinstance(a,dict) and proofs.get(a.get('green_proof_id'))),None)
    green=cited or _current_green(subject,item_id)
    if not green:return
    wrong=at+'.incorrect_behaviors'+('['+str(next(i for i,a in enumerate(entries) if not (isinstance(a,dict) and a.get('red_proof_id'))))+']' if entries else '')
    _no_red_evidence(subject,green,row,targets,wrong,{},{})
