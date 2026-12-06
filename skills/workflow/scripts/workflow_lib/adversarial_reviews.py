"""Content-bound specialist validation and optional root-verified live coverage."""
from copy import deepcopy
from pathlib import Path
from .document_units import digest
from .review_policy import require_review_policy,review_bindings,review_requirements,PERSPECTIVES,bounded
from .implementation_contracts import review_prerequisites
from .store import WorkflowError


def need(ok,message,details=None):
    if not ok:raise WorkflowError('ADVERSARIAL_REVIEW_BLOCKED',message,details)


def _differs(review):
    """What a refusal for a report that is not the reviewer's actual output names: the perspective to dispatch again."""
    return {'reason':'REPORT_DIFFERS_FROM_OUTPUT','perspective':review.get('perspective'),'package_hash':review.get('package_hash'),
            'invocation_ref':review.get('invocation_ref')}


def logical_scope(role,item_id=None):
    return {'role':role,**({'item_id':item_id} if item_id else {})}


def assessment(subject,scope,like=None):
    """``like``: the review bindings a stored package carries (task 27i), so its assessment uses the same question form."""
    risk=subject.get('risk_assessments',{}).get(digest(scope),{}).get('risk',{})
    return review_requirements(subject,scope,risk,like=like)


def pre_review_checks(subject,scope):
    """Task 27c F5(a): the configured checks a review of ``scope`` sees, as ``{'config', 'proofs'}``. Only pre_review gates
    apply, and for an item review only those whose item_ids name the item (or name none), the selection
    review_prerequisites uses. Each gate binds its own configuration and proof; the run-wide config_hash a reconfigure
    restamps on an unchanged gate's proof is not part of it. With no such gate it is the empty form an unconfigured run
    always had."""
    config={};proofs={}
    for identifier,gate in (subject.get('hardening_config') or {}).items():
        if not isinstance(gate,dict) or gate.get('pre_review') is not True:continue
        if scope.get('item_id') and gate.get('item_ids') and scope['item_id'] not in gate['item_ids']:continue
        config[identifier]=gate
        proof=(subject.get('hardening_proofs') or {}).get(identifier)
        if isinstance(proof,dict):proofs[identifier]={k:v for k,v in proof.items() if k!='config_hash'}
    return {'config':config,'proofs':proofs}


def adversarial_bindings(subject,scope,*,like=None):
    """The inputs a review of ``scope`` is bound to. ``like``: the bindings a stored package carries. A package bound
    before task 27c F5 carries the run-wide checks_hash (every gate's config and proof); when it still equals the run-wide
    value it is compared in that form, so recorded reviews replay unchanged. Every new package binds the scoped value."""
    require_review_policy(subject)
    # Semantic approval writes live in verifier_proofs, not these raw executions;
    # accepting one perspective must not invalidate another's input package.
    proofs={key:digest(value) for key,value in subject.get('verification_proofs',{}).items()
            if not scope.get('item_id') or value.get('item_id')==scope['item_id']}
    checks=digest(pre_review_checks(subject,scope))
    if isinstance(like,dict) and like.get('checks_hash')!=checks:
        run_wide=digest({'config':subject.get('hardening_config',{}),'proofs':subject.get('hardening_proofs',{})})
        if like.get('checks_hash')==run_wide:checks=run_wide
    inputs_like=like.get('inputs') if isinstance(like,dict) else None
    return {'schema_version':1,'inputs':review_bindings(subject,scope,like=inputs_like),
        'assessment_hash':assessment(subject,scope,like=inputs_like)['assessment_hash'],'proofs':proofs,
        'checks_hash':checks,
        'challenges_hash':digest(subject.get('test_challenges',{})),
        **({'test_extensions_hash':digest(subject['test_extensions'])} if subject.get('test_extensions') else {})}


def _named(review,field,rule):
    """Task 27c round 1 M2: what a report-shape refusal names, so its recovery re-dispatches with the rule."""
    return {'field':field,'rule':rule,'perspective':review.get('perspective') or review.get('role'),'package_hash':review.get('package_hash')}


DEFERRED_QUESTION_RULE=('a deferred minor/info finding of a passing review carries no question: when business intent is '
                        'missing, raise a blocking finding with the question; otherwise keep the finding deferred with a '
                        'requested_correction, or state the fact in test_quality.limitations')


def refuse_deferred_question(review):
    """Task 27i-2 (M5-F1, ruling IB3): a passing review's deferred finding that also asks a question contradicts the report
    contract (a deferred finding does not block; a question says business intent is missing). `review record` refuses it
    before anything is recorded, so a reviewer's aside never opens a run-wide clarification. Fresh calls only: the reducer
    and replay never call this."""
    if review.get('verdict')!='pass' or not isinstance(review.get('findings'),list):return
    for number,raw in enumerate(review['findings']):
        if (isinstance(raw,dict) and raw.get('question') and raw.get('severity') in {'minor','info'}
                and raw.get('mandatory') is not True and isinstance(raw.get('disposition'),dict)
                and raw['disposition'].get('status')=='deferred'):
            identifier=str(raw.get('id') or number)
            details={**_named(review,'findings['+str(number)+'].question',DEFERRED_QUESTION_RULE),
                     'reason':'REVIEW_FINDING_QUESTION_DEFERRED','finding_id':identifier,'blocker_ids':['finding:'+identifier]}
            need(False,'Finding '+identifier+' is deferred on a passing review and also asks a question; a question '
                 'means business intent is missing, which a deferred finding cannot carry.',details)


def risk_confirmation_problem(confirmation,package):
    """Task 27j: why ``confirmation`` is not the one review_coverage accepts for ``package`` (its exact rule), or None."""
    if not isinstance(confirmation,dict):return 'missing'
    expected=(package.get('review_requirements') or {}).get('assessment_hash')
    if confirmation.get('assessment_hash')!=expected:return 'assessment_hash'
    if confirmation.get('disposition') not in RISK_DISPOSITIONS:return 'disposition'
    if not (isinstance(confirmation.get('reason'),str) and confirmation['reason'].strip()):return 'reason'
    refs=confirmation.get('evidence_refs')
    if not isinstance(refs,list) or 'package:'+str(package.get('package_hash')) not in refs:return 'evidence_refs'
    if confirmation['disposition']=='raise':
        extra=confirmation.get('required_perspectives')
        if not isinstance(extra,list) or not extra or not set(extra).issubset(PERSPECTIVES):return 'required_perspectives'
    return None


def _gate_field_refusal(message,field,expected,rule,reason,review,package):
    from .reviews import report_invalid
    error=report_invalid(message,field=field,expected=expected,package_hash=package.get('package_hash'))
    error.details.update(rule=rule,reason=reason,perspective=review.get('perspective'),role=package.get('role'))
    return error


def require_gate_fields(subject,package,review):
    """Task 27j (W9-F1, M6-F2): refuse a passing report that leaves out, or gets wrong, a field its gate requires: the
    risk_confirmation of a whole-scope code report (review_coverage) and the red_exemption of each behavior the package
    lists in red_exemptions (validate_test_quality). A mechanical field refusal (REVIEW_REPORT_INVALID with the field and
    the expected value), so the correction_of redispatch is the recovery. Fresh records only: replay never calls this."""
    if review.get('verdict')!='pass':return
    role=package.get('role') or review.get('role');perspective=review.get('perspective')
    if perspective=='code' and role in WHOLE_SCOPE_ROLES and 'review_requirements' in package:
        problem=risk_confirmation_problem(review.get('risk_confirmation'),package)
        if problem:
            expected={**risk_confirmation_shape((package.get('review_requirements') or {}).get('assessment_hash')),
                      'evidence_refs':['package:'+str(package.get('package_hash'))]}
            raise _gate_field_refusal('A passing '+str(role)+' code report needs risk_confirmation, which the coverage gate '
                                      'requires ('+problem+' '+('is missing' if problem=='missing' else 'is not valid')+').',
                                      'risk_confirmation',expected,'the risk_confirmation report_contract.risk_confirmation '
                                      'states, with the exact assessment_hash and package evidence','RISK_CONFIRMATION_REQUIRED',
                                      review,package)
    if perspective=='test':
        listed=package.get('red_exemptions') if isinstance(package.get('red_exemptions'),dict) else {}
        quality=review.get('test_quality') if isinstance(review.get('test_quality'),dict) else {}
        rows=[r for r in quality.get('behaviors') or [] if isinstance(r,dict)]
        for item_id,behaviors in sorted(listed.items()):
            for behavior_id,row in sorted((behaviors or {}).items()):
                match=next((r for r in rows if r.get('id')==behavior_id and r.get('item_id',review.get('item_id'))==item_id),None)
                if match is None or match.get('red_exemption')==row.get('approval_key'):continue
                raise _gate_field_refusal('Behavior '+str(behavior_id)+' of '+str(item_id)+' has no RED and the person '
                                          'accepted it without one; its row must cite that decision.',
                                          'test_quality.behaviors['+str(behavior_id)+'].red_exemption',row.get('approval_key'),
                                          'the approval_key package.red_exemptions lists for this behavior','RED_EXEMPTION_REQUIRED',
                                          review,package)


def normalized_findings(review):
    findings=review.get('findings');need(isinstance(findings,list),'Explicit structured findings required.',_named(review,'findings','a JSON array'))
    seen=set();result=[]
    for number,finding in enumerate(findings):
        at='findings['+str(number)+']'
        need(isinstance(finding,dict) and isinstance(finding.get('id'),str) and finding['id']
             and finding['id'] not in seen,'Finding IDs must be unique.',_named(review,at+'.id','a nonempty id, unique in the report'))
        need(finding.get('severity') in {'critical','important','minor','info'},'Cite severity and an actual evidence location.',
             _named(review,at+'.severity','critical, important, minor or info'))
        need(finding.get('path') and (finding.get('path')=='PR' or type(finding.get('line')) is int and finding['line']>0),
             'Cite severity and an actual evidence location.',_named(review,at+'.line','a cited path and a positive integer line'))
        for key,ok,rule in (('evidence_refs',isinstance(finding.get('evidence_refs'),list) and finding['evidence_refs']
                                and all(isinstance(v,str) and v for v in finding['evidence_refs']),'a nonempty array of nonempty strings'),
                            ('failure_scenario',bool(finding.get('failure_scenario')),'required'),('impact',bool(finding.get('impact')),'required'),
                            ('requested_correction',bool(finding.get('requested_correction') or finding.get('question')),
                             'required, or a question instead')):
            need(ok,'Findings need evidence, failure scenario, impact and correction or actual question.',_named(review,at+'.'+key,rule))
        seen.add(finding['id']);result.append(deepcopy(finding))
    return result


def validate_adversarial_review(subject:dict,package:dict,review:dict)->dict:
    bounded(review,run=subject);require_review_policy(subject)
    role=package.get('role');scope=logical_scope(role,package.get('item_id'))
    need(review.get('item_id')==package.get('item_id'),'Review must bind the exact stage/package/item.',
         {'field':'item_id','rule':"exactly the package's item_id for an item package; omit item_id for any other package",
          'perspective':review.get('perspective'),'package_hash':package.get('package_hash')})
    need(role in {'item','branch','pr','session'} and package.get('package_hash')
         and review.get('role')==role and review.get('package_hash')==package['package_hash'],'Review must bind the exact stage/package/item.')
    current=adversarial_bindings(subject,scope,like=package.get('adversarial_bindings'))
    need(package.get('adversarial_bindings')==current==review.get('adversarial_bindings')
         and package.get('source_identity')==subject.get('source_identity'),'Policy/risk/contract/question/check/proof inputs changed.')
    perspective=review.get('perspective');need(perspective in PERSPECTIVES,'One invocation records one explicit perspective.')
    need(review.get('verdict') in {'pass','request-changes','block','changes-requested','human-decision-required','blocked'},'Explicit review verdict required.')
    need(review.get('actor_id') and review.get('invocation_ref') and review.get('review_id'),'Actual independent report identity required.')
    implementers=set(subject.get('implementer_actors',[]))|{subject.get('actors',{}).get('implementer')}
    need(review['actor_id'] not in implementers,'Implementers cannot independently approve their work.')
    findings=normalized_findings(review)
    passing=review['verdict']=='pass';diagnostic=review.get('diagnostic') is True or not passing
    prerequisites=review_prerequisites(subject,scope)
    from .review_dispatch import validate_review_model
    try:compliance=validate_review_model(subject,package,review)
    except WorkflowError as exc:
        if passing:raise
        compliance={'status':'block','reason_code':exc.code,'message':str(exc)}
    from .pr_reviews import reviewer_findings
    sealed={**review,'findings':reviewer_findings(package,review['findings'])}
    receipt=subject.get('model_receipts',{}).get(review.get('model_invocation_id'),{})
    if receipt.get('review_report_hash'):
        need(receipt['review_report_hash']==semantic_report_hash(sealed,run=subject),'Recorded report differs from actual reviewer output.',_differs(review))
    if passing:
        need(not diagnostic and prerequisites['status']=='allow','Diagnostic work or missing prerequisites cannot grant a pass.')
        reviewed=review.get('reviewed_inputs');expected=package.get('review_inputs')
        need(isinstance(reviewed,list) and isinstance(expected,list)
             and all(isinstance(v,dict) and set(v)=={'repo_id','path'} and all(isinstance(x,str) and x for x in v.values()) for v in reviewed)
             and sorted(digest(v) for v in reviewed)==sorted(digest(v) for v in expected), 'Passing review must explicitly cover every repository-qualified input.')
        need(review.get('review_input_ref')==review_input_id(package),'Acknowledge the exact complete package artifact; a hash-only brief is insufficient.')
        receipt=subject.get('model_receipts',{}).get(review.get('model_invocation_id'),{})
        need(receipt.get('diagnostic') is False,'A diagnostic invocation cannot be relabelled as an accepted pass.')
        need(receipt.get('review_report_hash')==semantic_report_hash(sealed,run=subject),'Recorded report differs from the actual independent reviewer output.',_differs(review))
        for finding in findings:
            need(finding['severity'] not in {'critical','important'},'Unresolved critical/important findings prevent a pass.')
            if finding['severity'] in {'minor','info'}:
                disposition=finding.get('disposition',{})
                need(finding.get('mandatory') is not True and disposition.get('status')=='deferred' and disposition.get('reason'),'Only nonmandatory minor/info findings with a visible deferral may accompany a pass.')
        if perspective=='test':
            from .test_challenges import validate_test_quality
            validate_test_quality(subject,package,review)
    return {'status':'allow','passing':passing,'diagnostic':diagnostic,'model_compliance':compliance,
        'prerequisites':prerequisites,'findings':findings,'bindings_hash':digest(current)}


def _recordable(subject,role,receipt):
    """Task 27c F5(b): a dispatch no review records yet supersedes a recorded review only while it can still be recorded:
    an allowed, dispatched call under the actor the role allows. A refused dispatch, or one under an actor the role's
    one-actor rule refuses (walkthrough3's r2 calls), never does."""
    if receipt.get('status')!='allow' or receipt.get('dispatch') is not True or not receipt.get('invocation_ref'):return False
    from .store import require_reviewer_role_identity
    call_scope=receipt.get('scope',{})
    try:require_reviewer_role_identity(subject,{'role':role,'perspective':call_scope.get('perspective'),'actor_id':call_scope.get('actor_id')})
    except WorkflowError:return False
    return True


def review_coverage(subject:dict,role:str,item_id:str|None=None,*,control_root=None,live=False)->dict:
    scope=logical_scope(role,item_id)
    try:current=adversarial_bindings(subject,scope);requirements=assessment(subject,scope)
    except (WorkflowError,ValueError,TypeError,KeyError) as exc:
        return {'complete':False,'required_perspectives':list(PERSPECTIVES),'missing_perspectives':list(PERSPECTIVES),
            'reason_codes':['REVIEW_INPUTS_UNAVAILABLE'],'message':str(exc),'effective':{}}
    required=set(requirements['required_perspectives'])
    if role in {'branch','pr','session'}:required.add('code') # Confirmation uses the existing branch round.
    effective={};packages=subject.get('review_packages',{})
    from .stored_records import require_package
    for report in subject.get('reviews',{}).get(role,[]):
        if report.get('role')!=role or report.get('item_id')!=item_id or report.get('fresh') is False:continue
        package=require_package(packages.get(report.get('package_hash')))
        bound=package.get('adversarial_bindings') if package else None
        expected=adversarial_bindings(subject,scope,like=bound) if isinstance(bound,dict) and bound.get('checks_hash')!=current.get('checks_hash') else current
        if package and bound==expected==report.get('adversarial_bindings'):
            effective[report.get('perspective')]=report
    recorded_calls={r.get('model_invocation_id') for r in subject.get('reviews',{}).get(role,[]) if r.get('item_id')==item_id}
    latest_calls={}
    for receipt in subject.get('model_receipts',{}).values():
        call_scope=receipt.get('scope',{});specialist=call_scope.get('review_scope',{})
        sequence=receipt.get('review_sequence')
        if (call_scope.get('role')==role+'-reviewer' and call_scope.get('item_id')==item_id
                and specialist.get('bindings_hash')==digest(current['inputs']) and type(sequence) is int and sequence>0
                and (receipt.get('invocation_id') in recorded_calls or _recordable(subject,role,receipt))):
            p=call_scope.get('perspective')
            if sequence>latest_calls.get(p,{}).get('review_sequence',0):latest_calls[p]=receipt
    reasons=[];disagreements=[]
    code=effective.get('code',{})
    if role in {'branch','pr','session'}:
        confirmation=code.get('risk_confirmation',{})
        valid=(confirmation.get('assessment_hash')==requirements['assessment_hash']
            and confirmation.get('disposition') in {'confirmed','conservative','raise'} and confirmation.get('reason')
            and 'package:'+str(code.get('package_hash')) in confirmation.get('evidence_refs',[]))
        if not valid:reasons.append('INDEPENDENT_BRANCH_RISK_CONFIRMATION_REQUIRED')
        elif confirmation['disposition']=='raise':
            extra=confirmation.get('required_perspectives')
            if not isinstance(extra,list) or not extra or not set(extra).issubset(PERSPECTIVES):reasons.append('RISK_CONFIRMATION_INVALID')
            else:required.update(extra)
    accepted={};invalid={};evidence_invalid=set()
    for perspective,report in effective.items():
        latest=latest_calls.get(perspective)
        if latest and latest.get('invocation_id')!=report.get('model_invocation_id'):
            invalid[perspective]='Newer review output is pending a valid recorded assessment.'
            continue
        try:
            if live:
                from .review_evidence import verify_review_evidence
                verify_review_evidence(control_root, subject, report)
            result=validate_adversarial_review(subject,require_package(packages[report['package_hash']]),report)
            if result['passing']:
                if perspective=='test':
                    if role!='session':
                        from .oracle_acceptance import validate_oracle_acceptance
                        approvals=validate_oracle_acceptance(subject,require_package(packages[report['package_hash']]),report)
                        need(report.get('semantic_approvals')==approvals,'Semantic oracle approvals must match the recorded independent report.')
                        proof_ids=list(approvals)
                    else:
                        proof_ids=[o.get('green_proof_id') for o in report.get('test_oracles',[])]
                    need(all(subject.get('verifier_proofs',{}).get(p,{}).get('semantic_status')=='reviewed' for p in proof_ids), 'Registered independent semantic proof acceptance required.')
                accepted[perspective]=report
            else:invalid[perspective]=report['verdict']
        except (WorkflowError,ValueError,TypeError,KeyError) as exc:
            invalid[perspective]=str(exc)
            if isinstance(exc,WorkflowError) and exc.code=='NATIVE_MESSAGE_EVIDENCE_INVALID':
                evidence_invalid.add(perspective)
                if exc.code not in reasons:reasons.append(exc.code)
        for finding in report.get('findings',[]):
            if finding.get('unresolved_disagreements'):disagreements.append(finding['id'])
    if invalid:reasons.append('EFFECTIVE_REVIEW_NOT_PASSING')
    if disagreements:reasons.append('REVIEWER_DISAGREEMENT_UNRESOLVED')
    actors=[r.get('actor_id') for r in effective.values()];invocations=[r.get('invocation_ref') for r in effective.values()]
    if len(actors)!=len(set(actors)) or len(invocations)!=len(set(invocations)):reasons.append('PERSPECTIVES_NOT_INDEPENDENT')
    missing=sorted(required-set(accepted))
    if missing:reasons.append('SPECIALIST_COVERAGE_INCOMPLETE')
    blockers=[f['id'] for f in subject.get('unresolved_findings',[]) if f.get('severity') in {'critical','important'}
        and f.get('status') not in {'resolved','waived','rejected'} and (not item_id or not f.get('item_id') or f['item_id']==item_id)]
    if blockers:reasons.append('BLOCKING_FINDINGS_UNRESOLVED')
    prerequisites=review_prerequisites(subject,scope)
    if prerequisites['status']!='allow':reasons.append('REVIEW_PREREQUISITES_REQUIRED')
    return {'complete':not reasons,'required_perspectives':sorted(required),'missing_perspectives':missing,
        'effective':deepcopy({p:r for p,r in effective.items() if p not in evidence_invalid}),'invalid':invalid,'reason_codes':reasons,'blocking_findings':blockers,
        'disagreements':disagreements,'prerequisites':prerequisites,'assessment_hash':requirements['assessment_hash']}


def coverage_blocker(subject,role,item_id=None,*,control_root=None,live=False):
    """Task 27j item 2 (W9-F2): the details naming why ``role``/``item_id`` coverage is not complete once its current
    package exists: the reason codes, the perspectives that need a new report (missing, invalid, and code for a missing
    or invalid risk_confirmation), the open blocking findings and the package. None when complete or no current package."""
    coverage=review_coverage(subject,role,item_id,control_root=control_root,live=live)
    if coverage.get('complete'):return None
    try:current=adversarial_bindings(subject,logical_scope(role,item_id))
    except (WorkflowError,ValueError,TypeError,KeyError):return None
    from .stored_records import require_package
    packages=[require_package(p) for p in (subject.get('review_packages') or {}).values()]
    package=next((p for p in reversed(packages) if p and p.get('role')==role and p.get('item_id')==item_id
                  and p.get('adversarial_bindings')==current),None)
    if package is None:return None
    redo=set(coverage.get('missing_perspectives') or [])|set(coverage.get('invalid') or {})
    if {'INDEPENDENT_BRANCH_RISK_CONFIRMATION_REQUIRED','RISK_CONFIRMATION_INVALID'}&set(coverage.get('reason_codes') or []):
        redo.add('code')
    return {'role':role,**({'item_id':item_id} if item_id else {}),'package_hash':package.get('package_hash'),
            'reason_codes':list(coverage.get('reason_codes') or []),'redispatch_perspectives':[p for p in PERSPECTIVES if p in redo],
            'recorded_perspectives':sorted(set(coverage.get('effective') or {})),
            'blocking_findings':list(coverage.get('blocking_findings') or [])}


def require_complete_coverage(subject,role,item_id=None,*,control_root=None,live=False):
    """Task 27j item 2: `review coverage --require-complete`: the coverage, or REVIEW_COVERAGE_INCOMPLETE naming the
    blocker (a named stop the AUT-10 scorer classifies). `review coverage` without the flag keeps answering ok."""
    coverage=review_coverage(subject,role,item_id,control_root=control_root,live=live)
    if coverage.get('complete'):return coverage
    blocker=coverage_blocker(subject,role,item_id,control_root=control_root,live=live) or {
        'role':role,**({'item_id':item_id} if item_id else {}),'reason_codes':list(coverage.get('reason_codes') or []),
        'redispatch_perspectives':[],'blocking_findings':list(coverage.get('blocking_findings') or [])}
    raise WorkflowError('REVIEW_COVERAGE_INCOMPLETE','The '+role+' review'+(' of '+item_id if item_id else '')+' coverage is '
                        'not complete: '+', '.join(blocker['reason_codes']),
                        {**blocker,'blocker_ids':['coverage:'+c for c in blocker['reason_codes']]})


REPORT_FIELDS=('verdict','findings','blockers','reviewed_files','test_oracles','test_quality',
               'risk_confirmation','closure_dispositions','protected_dispositions','diagnostic','reviewed_inputs','review_input_ref','finding_equivalences','finding_partitions','finding_dispositions')

def semantic_report_hash(report,*,run=None):
    """Hash of a reviewer report. ``run`` supplies the same effective record cap as the check made before it."""
    bounded(report,run=run)
    need(isinstance(report,dict) and report.get('verdict') in {'pass','request-changes','block','changes-requested','human-decision-required','blocked'}
         and isinstance(report.get('findings'),list),'Actual structured reviewer output required.')
    # Producers add empty optional arrays. Their absence and empty default have
    # the same meaning; actual verdict/findings and every supplied decision bind.
    payload={k:deepcopy(report[k]) for k in REPORT_FIELDS if k in report and
             (k in {'verdict','findings'} or report[k] not in (None,False,[],{}))}
    return digest(payload)


def seal_actual_report(output,*,run=None):
    import json
    try:
        from .review_report_text import report_text
        report=json.loads(report_text(output))
        if isinstance(report,dict) and isinstance(report.get('review'),dict):report=report['review']
        return semantic_report_hash(report,run=run)
    except (WorkflowError,ValueError,TypeError,UnicodeError):return None


def enveloped_pr_review(subject,review):
    """True when SEC-5 finding normalization applies: a PR review whose package carries the
    untrusted envelope marker. A stored package without it predates the marker, so its findings
    keep the original hashing. The store always holds the package of a recorded review; a PR
    review of an unknown package is not a replayed record and gets the current rules."""
    if review.get('role')!='pr':return False
    package=subject.get('review_packages',{}).get(review.get('package_hash'))
    return package is None or bool(package.get('untrusted_envelope'))


def ingest_report_findings(subject,review):
    """Keep every reported obligation until a distinct authorized disposition."""
    updated=deepcopy(subject);known={i['id'] for i in subject.get('plan',{}).get('work_items',[])}
    confirmation=review.get('risk_confirmation',{})
    if review.get('perspective')=='code' and review.get('role') in {'branch','pr','session'} and confirmation.get('disposition')=='raise':
        extra=confirmation.get('required_perspectives')
        need(isinstance(extra,list) and extra and all(p in PERSPECTIVES for p in extra),'Risk raises need explicit supported additional perspectives.')
        scope=logical_scope(review['role'],review.get('item_id'))
        rows=updated.setdefault('review_risk_escalations',[])
        if not any(r.get('review_id')==review['review_id'] for r in rows):
            rows.append({'scope':scope,'bindings':review_bindings(subject,scope),'review_id':review['review_id'],
                'required_perspectives':list(extra),'reason':confirmation.get('reason'),'evidence_refs':confirmation.get('evidence_refs',[])})

    enveloped=enveloped_pr_review(subject,review)
    for raw in normalized_findings(review):
        if enveloped:
            # SEC-5: DevFlow owns source_tags and human decisions for hosted-text packages.
            raw={k:v for k,v in raw.items() if k!='human_decision'}
            if 'external' in (raw.get('source_tags') or []):
                updated.setdefault('external_finding_packages',{})[raw['id']]=review['package_hash']
        need(raw.get('status','open')=='open','Reports cannot resolve, waive or reject their own findings.')
        item_id=raw.get('item_id',review.get('item_id'))
        need(not item_id or item_id in known,'Finding must reference a known affected item.')
        need(not review.get('item_id') or item_id==review['item_id'],'Item findings cannot move to another item.')
        # Findings from pre-envelope packages keep their original identity: every key except status.
        definition=digest({k:v for k,v in raw.items() if k not in ({'status','source_tags'} if enveloped else {'status'})})
        deferred=(review.get('verdict')=='pass' and review.get('diagnostic') is not True
            and subject.get('model_receipts',{}).get(review.get('model_invocation_id'),{}).get('diagnostic') is False
            and raw.get('severity') in {'minor','info'} and raw.get('mandatory') is not True
            and raw.get('disposition',{}).get('status')=='deferred' and bool(raw.get('disposition',{}).get('reason')))
        existing=next((f for f in updated.get('unresolved_findings',[]) if f['id']==raw['id']),None)
        if existing:
            need(existing.get('definition_hash')==definition,'Finding IDs cannot replace another obligation; use a distinct ID and explicit equivalence evidence.',
                 {**_named(review,'findings[].id','use a new finding id: '+raw['id']+' already names another finding of this run'),
                  'finding_id':raw['id']})
            if existing.get('status')=='resolved':
                existing.setdefault('resolution_history',[]).append(deepcopy(existing.get('resolution')))
                existing.pop('resolution',None);existing.update(status='open',reopened_by=review['review_id'])
            from .finding_closure import acceptance_finding  # AT1: only acceptance defers an acceptance finding
            if deferred and (not acceptance_finding(existing) or review.get('role')=='acceptance'):existing.update(status='deferred',disposition_record={**deepcopy(raw['disposition']),'review_id':review['review_id'],'source_identity':subject['source_identity']})
            continue
        obligations=raw.get('obligations') or [raw['id']]
        need(isinstance(obligations,list) and all(isinstance(v,str) and v for v in obligations),'Every finding needs explicit constituent obligations.')
        required=set(raw.get('required_perspectives',[]))
        if review.get('perspective'):required.add(review['perspective'])  # an acceptance review has none
        need(required.issubset(PERSPECTIVES),'Required perspectives must be supported.')
        finding={**raw,'status':'open','definition_hash':definition,'obligations':list(obligations),
            'required_perspectives':sorted(required),'mandatory':raw.get('severity') in {'critical','important'} or raw.get('mandatory') is True,
            'provenance':{k:review[k] for k in ('review_id','package_hash','actor_id','invocation_ref','role','perspective') if k in review}}
        if deferred:finding.update(status='deferred',disposition_record={**deepcopy(raw['disposition']),'review_id':review['review_id'],'source_identity':subject['source_identity']})
        if item_id:finding['item_id']=item_id
        updated.setdefault('unresolved_findings',[]).append(finding)
        if raw.get('question'):
            from .clarifications import record_question,authority_binding
            key,authority=authority_binding(updated);identifier='finding:'+raw['id']
            if identifier not in updated.get('clarifications',{}):
                updated=record_question(updated,{'id':identifier,'text':raw['question'],'scope':[item_id] if item_id else None,
                    'source_identity':updated['source_identity'],key:authority})
    from .finding_index import index_findings
    return index_findings(updated,[review])


def validate_acceptance_review(subject,package,review):
    """Requirements acceptance stays separate while sharing current prerequisites."""
    require_review_policy(subject);current=adversarial_bindings(subject,{'role':'acceptance'},like=package.get('adversarial_bindings'))
    need(package.get('role')=='acceptance' and review.get('role')=='acceptance'
         and package.get('adversarial_bindings')==current==review.get('adversarial_bindings')
         and package.get('source_identity')==subject.get('source_identity'),'Acceptance inputs changed.')
    if review.get('verdict')=='pass':need(review_prerequisites(subject,{'role':'acceptance'})['status']=='allow','Acceptance prerequisites are missing or failed.')
    receipt = subject.get('model_receipts', {}).get(review.get('model_invocation_id'), {})
    # Review policy v1 always binds acceptance to its recorded native invocation, authorization or not.
    need(bool(receipt), 'A review-policy-v1 acceptance record requires its recorded native model invocation receipt.')
    from .review_authorizations import validate_acceptance_receipt, acceptance_report_hash, validate_acceptance_requirements, controlled_acceptance
    validate_acceptance_receipt(subject, receipt)
    bound = receipt.get('scope', {})
    need(bound.get('actor_id') == review.get('actor_id') and bound.get('package_hash') == package.get('package_hash')
         and receipt.get('invocation_ref') == review.get('invocation_ref'),
         'Acceptance must bind its actual recorded invocation, actor and package.')
    if controlled_acceptance(subject) or receipt.get('review_authorization_hash') or 'eligibility' in receipt:
        validate_acceptance_requirements(subject, review)
        need(receipt.get('review_input_validation') == {
                 'before': expected_review_input_validation(package), 'after': expected_review_input_validation(package)}
             and receipt.get('review_report_kind') == 'observed-acceptance-output/v1'
             and receipt.get('review_report_hash') == acceptance_report_hash(review,run=subject),
             'Acceptance must bind its actual authorized independent output and complete current package.')
        implementers = set(subject.get('implementer_actors', [])) | {subject.get('actors', {}).get('implementer')}
        need(review.get('actor_id') not in implementers, 'Acceptance cannot be approved by an implementer.')
        if review.get('verdict') == 'pass':
            need(receipt.get('diagnostic') is False and review.get('review_input_ref') == review_input_id(package)
                 and sorted(digest(row) for row in review.get('reviewed_inputs', [])) == sorted(digest(row) for row in package.get('review_inputs', [])),
                 'Accepted requirements need complete non-diagnostic independent input coverage.')
    return {'status':'allow'}


def review_input_id(package):
    return digest({'builder_version':1,'identity':{'kind':'review-input','package_hash':package['package_hash']},
                   'value':{'package':package}})


def publish_review_input(root,package):
    from .context_artifacts import store_context_artifact
    ref=store_context_artifact(root,{'package':package},{'kind':'review-input','package_hash':package['package_hash']})
    need(ref['artifact_id']==review_input_id(package),'Review input artifact identity changed.')
    return {**ref,'required':True,'package_hash':package['package_hash'],'evidence_root':str(Path(root).resolve()),
        'instruction':'Read the complete value.package, including all repository diffs, inputs, proofs and obligations before assessment. Missing input blocks a pass.'}


RISK_DISPOSITIONS=('confirmed','conservative','raise')
# Task 27j (W9-F1): the report fields a review gate requires of one perspective beyond common_required, by role. The
# package's report_contract states each with its exact shape and `review record` refuses a passing report without it.
WHOLE_SCOPE_ROLES=('branch','pr','session')


def risk_confirmation_shape(assessment_hash=None):
    """The risk_confirmation the coverage gate accepts. ``assessment_hash``: the package's literal value, when known."""
    return {'assessment_hash':assessment_hash if isinstance(assessment_hash,str) and assessment_hash else
                'review_requirements.assessment_hash',
            'disposition':'|'.join(RISK_DISPOSITIONS),'reason':'nonempty','evidence_refs':['package:<package_hash>'],
            'required_perspectives':'raise only'}


def risk_confirmation_contract(assessment_hash=None):
    """Task 27j: report_contract.risk_confirmation: the shape a code report of a whole-scope review carries."""
    return {'code':risk_confirmation_shape(assessment_hash)}


def report_contract(role=None,assessment=None):
    """``assessment``: the package's review_requirements, so the contract states its literal assessment_hash (task 27j)."""
    from .reviews import (REVIEW_VERDICTS,PR_VERDICTS,FINDING_SHAPE,PERSPECTIVES,RECORD_FIELDS,LINEAGE_RECORD_FIELDS,
                          RECORD_SHAPE,closure_contract)
    from .oracle_acceptance import TEST_ORACLE_FIELDS
    from .test_challenges import ORACLE_KINDS
    contract={'schema_version':1,'common_required':['package_hash','verdict','findings','review_input_ref','reviewed_inputs'],
        'package_hash':'Exactly this package\'s package_hash (the hash review record --package-hash names); any other value is refused.',
        'item_id':'For an item package, exactly this package\'s item_id; omit it for any other package.',
        'perspective':{'allowed':list(PERSPECTIVES),'value':'the perspective you were dispatched for'},
        'verdicts':list(REVIEW_VERDICTS),
        'finding_shape':dict(FINDING_SHAPE),
        'record_arrays':{field:RECORD_SHAPE for field in RECORD_FIELDS+LINEAGE_RECORD_FIELDS},
        'reviewed_files':'Optional: a JSON array of nonempty path strings.',
        'closure_dispositions':closure_contract(),
        'blockers':'Optional: a JSON array of objects with nonempty reason and next_action strings.',
        'input_coverage':'Echo the artifact ID as review_input_ref and every exact repo_id/path row from review_inputs.',
        'findings_required':['id','severity','path','line','evidence_refs','failure_scenario','impact','requested_correction OR question'],
        'pass_findings':'Only nonmandatory minor/info findings with disposition status deferred and an explicit reason.',
        'test_perspective':{'test_oracles':{'shape':RECORD_SHAPE,'record_fields':list(TEST_ORACLE_FIELDS),
                'meaning':'Copy each package oracle_expectations row exactly (target_ids is the full target set, not the '
                    'failing subset) and add failure_relevance and rationale. Omit test_oracles unless the verdict is pass.'},
            'test_quality':{'contract_binding':'Required: adversarial_bindings.inputs.contract_hash','limitations':'Explicit array.',
                'oracle_kind':{'allowed':list(ORACLE_KINDS),'value':'where the expected value comes from; never the implementation output'},
                'requested_tests':'A test you ask for in a finding may be added without its own RED when the code already meets it; it comes back to your perspective: resolve the finding only when the added test covers it.',
                'behaviors':'When the package lists expected_behaviors, exactly those (carried_contracts are dependency context; rows for their behaviors are accepted as carried, never as this item\'s evidence). Every contract behavior with id/item_id, authority_refs, independently justified oracle_kind/oracle_rationale, assertions (target_id/input_path/assertion_ref), and incorrect_behaviors (text/failure_relevance/red_proof_id/green_proof_id/target_ids). Each incorrect_behaviors[].target_ids may cite only targets that this behavior\'s assertions assert. With red_evidence in the package, cite one of the behavior\'s qualifying_red_ids.'}},
        'finding_lineage':{'finding_equivalences':'id, member_ids, exact finding_hashes, source_identity, same_failure (trigger/observed/expected), same_correction, reason, evidence_refs.',
            'finding_partitions':'id, canonical_id, groups covering every original member exactly once, exact finding_hashes, source_identity, reason, evidence_refs.',
            'finding_dispositions':'id, finding_id, exact finding_hash, source_identity, disposition rejected/deferred, reason, evidence_refs and approved authority_refs for rejection; no model waiver or unproved resolution.'},
        'limitations':'Unavailable or surviving required discrimination blocks pass. Missing business intent creates an actual question. Do not invent proof, decisions or execution.'}
    if role in WHOLE_SCOPE_ROLES:
        hash_=assessment.get('assessment_hash') if isinstance(assessment,dict) else None
        contract['risk_confirmation']=risk_confirmation_contract(hash_)
    if role=='session':
        # Review F5 (27f round 1): a standalone session review keeps its test-quality rules but approves no oracles.
        contract['test_perspective'].pop('test_oracles')
        contract['test_oracles']='Must be absent or []: oracle approval belongs to independent item or branch review.'
    if role=='acceptance':
        # Task 27f G3 (ruling AX9): oracle approval belongs to item and branch review; an acceptance report carries none.
        contract.pop('test_perspective')
        contract['test_oracles']='Must be absent or []: oracle approval belongs to independent item or branch review.'
    if role=='pr':
        contract['verdicts']=list(PR_VERDICTS)
        # M3: the PR-only rules pr_reviews.record_pr_review enforces.
        contract['finding_shape']={**contract['finding_shape'],'path':"a changed file of the package, or 'PR' for a PR-level finding",
            'line':"positive integer; omitted when path is 'PR'"}
        contract['source_tags']='Never set source_tags on findings of an enveloped package; DevFlow assigns them.'
        contract['human_decision_options']='Each option: distinct choice, consequence, and effect accept|request-changes|reject.'
        contract['reviewed_files']='Required: every changed file of the package, as a JSON array of paths.'
        contract['findings_required']+=['reason','acceptance_condition']
        contract['blocked_requires']='blockers with reason and next_action'
        contract['human_decision_requires']='Each finding has question, options with distinct choice/consequence/effect, impact, recommendation and owner.'
    return contract


RAW_JSON_RULE='Return only the raw JSON review: no code fence, no text before or after it.'


def specialist_prompt(prompt,*,interactive=False):
    return prompt+'\nRead the required review_input artifact and follow value.package.report_contract. Include review_input_ref and reviewed_inputs; never pass missing inputs. '+(
        'Put the JSON review in the review field of the required worker report.' if interactive else RAW_JSON_RULE)


def red_evidence_by_behavior(subject,ids):
    """Task 27f G2 (#18): for each item in ``ids`` with an earlier attempt, per contract behaviour, the REDs that may stand
    for its discrimination under the item's current GREEN (its own pair's RED and qualifying retained REDs), by the same
    function the test review uses, with why the others do not qualify. Items with one attempt are left out."""
    from .test_challenges import red_evidence
    out={}
    for item_id in sorted(ids):
        attempts=subject.get('items',{}).get(item_id,{}).get('attempts',[])
        if len(attempts)<2:continue
        token=attempts[-1].get('token')
        greens=[p for p in subject.get('verification_proofs',{}).values() if p.get('item_id')==item_id and p.get('token')==token
                and p.get('phase')=='GREEN' and p.get('passed') is True and p.get('fresh') is not False]
        contract=subject.get('implementation_contracts',{}).get('item:'+item_id)
        if not greens or not isinstance(contract,dict):continue
        rows={}
        for behavior in contract.get('behaviors',[]):
            qualifying,refused=red_evidence(subject,greens[-1],behavior.get('target_ids',[]))
            rows[behavior['id']]={'green_proof_id':greens[-1].get('id'),'target_ids':list(behavior.get('target_ids',[])),
                'qualifying_red_ids':qualifying,'refused':refused}
        out[item_id]=rows
    return out


def review_material(subject,scope):
    """Selected current proof/intent facts, not unbounded historical packages."""
    ids={scope['item_id']} if scope.get('item_id') else {i['id'] for i in subject.get('plan',{}).get('work_items',[])}
    graph={i['id']:i.get('dependencies',[]) for i in subject.get('plan',{}).get('work_items',[])}
    pending=list(ids)
    while pending:
        for dependency in graph.get(pending.pop(),[]):
            if dependency not in ids:ids.add(dependency);pending.append(dependency)
    tokens={item_id:subject.get('items',{}).get(item_id,{}).get('attempts',[])[-1].get('token')
            for item_id in ids if subject.get('items',{}).get(item_id,{}).get('attempts')}
    proofs={key:deepcopy(value) for key,value in subject.get('verification_proofs',{}).items()
        if (not ids or value.get('item_id') in ids) and (not tokens or value.get('token')==tokens.get(value.get('item_id')))}
    for value in list(proofs.values()):
        red=value.get('red_proof_id') or value.get('red_source',{}).get('proof_id')
        if red in subject.get('verification_proofs',{}):proofs[red]=deepcopy(subject['verification_proofs'][red])
    contracts={key:deepcopy(value) for key,value in subject.get('implementation_contracts',{}).items()
        if not ids or value.get('scope',{}).get('item_id') in ids or value.get('scope',{}).get('role') in {'branch','session'}}
    evidence=red_evidence_by_behavior(subject,ids)
    for rows in evidence.values():
        for row in rows.values():
            for red in row['qualifying_red_ids']:proofs.setdefault(red,deepcopy(subject['verification_proofs'][red]))
    # Task 27i (ruling IA7): an item package marks its dependencies' contracts as carried context and names the exact
    # behaviors its test review maps; the validator accepts rows for carried behaviors as carried.
    carried=[]
    if scope.get('item_id'):
        carried=sorted(key for key,value in contracts.items() if value.get('scope',{}).get('item_id') not in (None,scope['item_id']))
    marking={}
    if carried:
        own=contracts.get('item:'+scope['item_id']) or {}
        marking={'carried_contracts':carried,'expected_behaviors':[[scope['item_id'],b.get('id')] for b in own.get('behaviors',[])
                                                                   if isinstance(b,dict)]}
    from .test_challenges import applicable_red_exemptions  # task 27j (M6-F2): what each test row must cite
    exemptions=applicable_red_exemptions(subject,scope)
    return {**({'red_evidence':evidence} if evidence else {}),**marking,**({'red_exemptions':exemptions} if exemptions else {}),'finding_index':deepcopy(subject.get('finding_index',{})),
        'verification_proofs':proofs,'implementation_contracts':contracts,
        'test_extensions':{key:deepcopy(value) for key,value in subject.get('test_extensions',{}).items() if not ids or key in ids},
        'fix_rationales':{key:deepcopy(value) for key,value in subject.get('fix_rationales',{}).items()
            if not ids or not value.get('scope',{}).get('item_id') or value['scope']['item_id'] in ids},
        'configured_checks':deepcopy(subject.get('hardening_config',{})),
        'check_proofs':deepcopy(subject.get('hardening_proofs',{})),
        'review_risk_escalations':[deepcopy(row) for row in subject.get('review_risk_escalations',[]) if row.get('scope')==scope]}


def expected_review_input_validation(package):
    return {'artifact_id':review_input_id(package),'package_hash':package['package_hash'],'verified':True}


def verify_review_input(root,package):
    """Inspect existing bytes only; never repair/republish after consumption."""
    from .context_artifacts import inspect_context_artifact
    expected=expected_review_input_validation(package)
    value=inspect_context_artifact(root,expected['artifact_id'])
    need(value=={'package':package},'Published review input differs from the complete original package.')
    return expected
