"""Owned transport fixtures: narrowed live use and filesystem-free replay."""
import argparse,contextlib,copy,hashlib,importlib.util,inspect,io,json
from pathlib import Path
import unittest
from unittest import mock
import test_review_phase_evidence_liveness as live
import test_review_phase_evidence_boundaries as boundary
import test_host_completion as completion
from workflow_lib import store,sqlite_store,gates,pr_reviews,host_completion,hosts
from workflow_lib.document_units import digest
from commands import review,pr

class NarrowBoundaryTests(unittest.TestCase):
    layouts=(live.legacy_root,sqlite_store.initialize_store)
    def phase(self,init,admit=False):
        h=live.PhaseEvidenceLivenessTests();self.addCleanup(h.doCleanups);f=h.fixture(init)
        if admit:self.assertEqual(h.admit(f,'owned-admission')[0],0)
        return h,f
    def refuse(self,call,code='NATIVE_MESSAGE_EVIDENCE_INVALID'):
        with self.assertRaises(store.WorkflowError) as found:call()
        self.assertEqual(found.exception.code,code)
    def seed(self,root,data,label):
        s=store.read_state(root);store.transact(root,s['version'],label,{'kind':'fixture','payload':data})
    def pr_source(self,init):
        h=boundary.PhaseBoundaryTests();self.addCleanup(h.doCleanups)
        c,p,r,a,_=h.pr_fixture();old=c.root;root=old/('v5-'+init.__name__);init(root)
        self.seed(root,store.read_state(old)['data'],'owned-copy')
        receipt=store.read_state(root)['data']['runs']['run']['model_receipts'][a['model_invocation_id']]
        for key in ('agent_messages_ref','output_ref'):
            target=root/receipt[key];target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes((old/receipt[key]).read_bytes())
        c.root=root;return c,p,r,a,root/receipt['agent_messages_ref']
    def record_pr(self,c,p,r,a):
        with mock.patch.object(review,'GithubClient',return_value=c):
            return review.dispatch(argparse.Namespace(root=str(c.root),run_id='run',review_command='record',package_hash=p['package_hash'],
                actor_id=a['actor_id'],invocation_ref=a['invocation_ref'],tool_available=True,model_invocation_id=a.get('model_invocation_id'),
                report_json=json.dumps(r),operation_id='owned-pr-review',operation_id_explicit=True))
    def test_reference_only_public_acceptance_blocks_live_gate(self):
        for init in self.layouts:
            with self.subTest(layout=init.__name__):
                h,f=self.phase(init);root,_,_,receipt=f
                run={'id':'run','status':'active','state_version':0,'actors':{'implementer':'dev'},'plan':{'spec_hash':'owned','work_items':[]},
                    'items':{},'active_attempt':None,'unavailable_gates':[],'reviews':{'branch':[{'role':'branch','verdict':'pass','fresh':True}]},
                    'model_receipts':{receipt['invocation_id']:receipt}}
                p={'schema_version':1,'role':'acceptance','run_id':'run','repositories':{},'plan_hash':digest(run['plan']),'spec_hash':'owned'};p['package_hash']=digest(p)
                run['review_packages']={p['package_hash']:p};self.seed(root,{'runs':{'run':run}},'owned-legacy')
                r={'package_hash':p['package_hash'],'verdict':'pass','findings':[]}
                saved=review.dispatch(argparse.Namespace(root=str(root),run_id='run',review_command='record',package_hash=p['package_hash'],
                    actor_id='acceptance-actor',invocation_ref=receipt['invocation_ref'],tool_available=True,model_invocation_id=None,
                    report_json=json.dumps(r),operation_id='owned-reference-acceptance',operation_id_explicit=True))
                self.assertFalse(saved.get('model_invocation_id'))
                s=store.read_state(root);data=copy.deepcopy(s['data']);subject=data['runs']['run']
                subject['reviews']['acceptance'].insert(0,{'role':'acceptance','review_id':'older','package_hash':p['package_hash'],
                    'verdict':'pass','fresh':True,'actor_id':'older','invocation_ref':'legacy:older'})
                subject['acceptances']=[{'complete':True,'fresh':True,'package_hash':p['package_hash'],'acceptance_hash':'accept'}]
                self.seed(root,data,'owned-older-pass');subject=store.read_state(root)['data']['runs']['run']
                kwargs={'control_root':root} if 'control_root' in inspect.signature(gates.gate_status).parameters else {}
                self.assertEqual(gates.gate_status(subject,**kwargs)['stage'],'delivery');h.damage(f,'missing')
                self.assertNotEqual(gates.gate_status(subject,**kwargs)['stage'],'delivery','Latest reference-only evidence cannot expose an older pass.')
                self.assertEqual(gates.gate_status(subject,live=False)['stage'],'delivery')
    def test_explicit_id_cannot_fall_back_to_another_reference(self):
        for init in self.layouts:
            for case in ('unknown','mismatch'):
                with self.subTest(layout=init.__name__,case=case):
                    c,p,r,a,_=self.pr_source(init)
                    if case=='unknown':a['model_invocation_id']='unknown'
                    else:a['invocation_ref']='owned:conflict'
                    before=store.read_state(c.root);self.refuse(lambda:self.record_pr(c,p,r,a));self.assertEqual(store.read_state(c.root),before)
    def test_record_handler_same_run_package_conflict(self):
        for init in self.layouts:
            with self.subTest(layout=init.__name__):
                h,f=self.phase(init,True);root,p,r,a=f
                other={k:v for k,v in p.items() if k!='package_hash'};other['owned_variant']='other';other['package_hash']=digest(other)
                s=store.read_state(root);store.transact(root,s['version'],'owned-other-package',{'kind':'review.package.prepared','payload':{'run_id':'run','package':other}})
                args=argparse.Namespace(root=str(root),run_id='run',review_command='record',package_hash=other['package_hash'],actor_id='independent',
                    invocation_ref=a['invocation_ref'],tool_available=True,model_invocation_id=None,report_json=json.dumps({**r,'package_hash':other['package_hash']}),
                    operation_id='owned-admission',operation_id_explicit=True)
                before=store.read_state(root);self.refuse(lambda:review.dispatch(args),'OPERATION_CONFLICT');self.assertEqual(store.read_state(root),before)
    def test_cli_replay_rejects_run_action_and_package_conflicts(self):
        for init in self.layouts:
            with self.subTest(layout=init.__name__):
                h,f=self.phase(init,True);root,p,r,a=f;s=store.read_state(root);data=copy.deepcopy(s['data']);data['runs']['run'].update(state_version=0,unavailable_gates=[]);data['runs']['other']={**copy.deepcopy(data['runs']['run']),'id':'other'}
                self.seed(root,data,'owned-other-run');entry=Path(live.native_runtime.__file__).resolve().parents[1]/'run.py'
                spec=importlib.util.spec_from_file_location('owned_liveness5_cli',entry);module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
                common=['--root',str(root),'--run-id','run','--operation-id','owned-admission']
                base=['review','record',*common,'--package-hash',p['package_hash'],'--actor-id','independent','--invocation-ref',a['invocation_ref'],'--tool-available','--report-json',json.dumps(r)]
                for case in ('run','action','package'):
                    with self.subTest(conflict=case):
                        argv=list(base)
                        if case=='run':argv[argv.index('--run-id')+1]='other'
                        elif case=='package':argv[argv.index('--package-hash')+1]='other-package'
                        else:argv=['review','package',*common,'--role','branch','--repositories-json','{}']
                        before=store.read_state(root);output=io.StringIO()
                        with contextlib.redirect_stdout(output):code=module.main(argv)
                        self.assertNotEqual(code,0,'Replay must reject scope conflicts before returning facts.')
                        self.assertEqual(json.loads(output.getvalue())['error'],'OPERATION_CONFLICT');self.assertEqual(store.read_state(root),before)
    def test_locked_replay_checks_integrity_without_live_phase_io(self):
        for init in self.layouts:
            with self.subTest(layout=init.__name__):
                h,f=self.phase(init,True);root=f[0];s=store.read_state(root);event=s['operations']['owned-admission']
                for case in ('run','kind','package'):
                    with self.subTest(conflict=case):
                        new={'kind':event['kind'],'payload':copy.deepcopy(event['payload'])}
                        if case=='run':new['payload']['run_id']='other'
                        elif case=='kind':new={'kind':'domain.enforcement.record-review-reuse','payload':{'request':{'run_id':'run','record':{'review_id':'owned'}}}}
                        else:new['payload']['review']['package_hash']='other-package'
                        self.refuse(lambda:store.transact(root,s['version'],'owned-admission',new),'OPERATION_CONFLICT')
                h.damage(f,'missing');before=store.read_state(root)
                with mock.patch.object(live.native_runtime,'inspect_agent_messages',side_effect=AssertionError('Replay must not read phase artifacts.')):
                    result=store.transact(root,s['version'],'owned-admission',{'kind':event['kind'],'payload':event['payload']})
                self.assertTrue(result['replayed']);self.assertEqual(result['event'],event);self.assertEqual(store.read_state(root),before)
    def test_pr_decision_and_rework_producers_and_final_append(self):
        for init in self.layouts:
            for action in ('human','rework'):
                for endpoint in ('producer','append'):
                    with self.subTest(layout=init.__name__,action=action,endpoint=endpoint):
                        c,p,r,a,evidence=self.pr_source(init)
                        f={'id':'finding','severity':'important','path':'a.txt','line':1,'reason':'Owned defect.','acceptance_condition':'Owned correction.'}
                        r.update(verdict='changes-requested',findings=[f])
                        if action=='human':r['verdict']='human-decision-required';f.update(question='Owned choice?',impact='Owned impact',recommendation='change',owner='human',
                            options=[{'choice':'change','effect':'request-changes','consequence':'Correct'},{'choice':'accept','effect':'accept','consequence':'Retain'}])
                        saved=self.record_pr(c,p,r,a)
                        if action=='human':
                            run=store.read_state(c.root)['data']['runs']['run'];decision=pr_reviews.record_pr_human_decision(run,p['package_hash'],'human','finding','change','Owned choice.',provenance={'kind':'user-message','ref':'fixture:user-decision'})
                            event={'kind':'domain.pr.human-decision','payload':{'request':{'run_id':'run','decision':decision}}}
                            args=argparse.Namespace(root=str(c.root),run_id='run',review_command='pr-human-decision',package_hash=p['package_hash'],actor_id='human',
                                finding_id='finding',choice='change',rationale='Owned choice.',operation_id='owned-human',
                                provenance_json='{"kind":"user-message","ref":"fixture:user-decision"}')
                        else:
                            with mock.patch.object(pr,'GithubClient',return_value=c):pr.dispatch(argparse.Namespace(root=str(c.root),run_id='run',pr_command='publish',review_id=saved['review_id'],operation_id='owned-publish'))
                            event={'kind':'domain.pr.rework','payload':{'request':{'run_id':'run','review_id':saved['review_id'],'direction':None}}}
                            args=argparse.Namespace(root=str(c.root),run_id='run',pr_command='rework',review_id=saved['review_id'],direction_file=None,operation_id='owned-rework')
                        evidence.unlink();before=store.read_state(c.root);writes=copy.deepcopy((c.comments,c.statuses))
                        with mock.patch.object(review,'GithubClient',return_value=c),mock.patch.object(pr,'GithubClient',return_value=c):
                            call=(lambda:store.transact(c.root,before['version'],'owned-fresh',event)) if endpoint=='append' else (lambda:review.dispatch(args) if action=='human' else pr.dispatch(args))
                            self.refuse(call)
                        self.assertEqual(store.read_state(c.root),before);self.assertEqual((c.comments,c.statuses),writes)

    def test_live_host_delivery_rechecks_reviews(self):
            for initialize in self.layouts:
                with self.subTest(layout=initialize.__name__):
                    h,f=self.phase(initialize,True);root=f[0];run=store.read_state(root)['data']['runs']['run']
                    owner=completion.CompletionTests();owner.setUp()
                    data=owner.state;binding=owner.binding
                    data['runs']['run'].update(status='delivered',delivery={'actual_result':{'status':'retained'},'manifest_hash':'owned'},
                        reviews=run['reviews'],model_receipts=run['model_receipts'])
                    hosts.apply_host_event(data,'task-bind',{'binding_id':'b1','revision':1,'task_id':'delivery','scope':'delivery'})
                    self.assertEqual(host_completion.check_completion(data,binding,'delivery',True,control_root=root)['status'],'allow')
                    h.damage(f,'missing')
                    result=host_completion.check_completion(data,binding,'delivery',True,control_root=root)
                    self.assertEqual(result['status'],'block','Terminal host delivery cannot outlive its phased review evidence.')
                    self.assertEqual(result['reason_code'],'NATIVE_MESSAGE_EVIDENCE_INVALID')
                    self.assertEqual(host_completion.check_completion(data,binding,'delivery',False)['status'],'allow')

    def test_live_legacy_acceptance_cannot_fall_back(self):
            h,f=self.phase(live.legacy_root);root=f[0];receipt=f[3]
            run={'id':'run','status':'active','plan':{'work_items':[]},'reviews':{'branch':[{'verdict':'pass','fresh':True}],
                'acceptance':[{'review_id':'older','role':'acceptance','package_hash':'p','verdict':'pass','fresh':True},
                    {'review_id':'latest','role':'acceptance','package_hash':'p','verdict':'pass','fresh':True,'model_invocation_id':receipt['invocation_id']}]},
                'acceptances':[{'complete':True,'fresh':True,'package_hash':'p'}],'model_receipts':{receipt['invocation_id']:receipt}}
            kwargs={'control_root':root} if 'control_root' in inspect.signature(gates.gate_status).parameters else {}
            self.assertEqual(gates.gate_status(run,**kwargs)['stage'],'delivery')
            h.damage(f,'missing')
            self.assertNotEqual(gates.gate_status(run,**kwargs)['stage'],'delivery',
                'A legacy policy cannot hide an invalid latest phased acceptance behind an older pass.')
            self.assertEqual(gates.gate_status(run,live=False)['stage'],'delivery')

    def test_record_handler_cross_run_conflict(self):
            for initialize in self.layouts:
                with self.subTest(layout=initialize.__name__):
                    h,f=self.phase(initialize,True);root,package,report,receipt=f
                    s=store.read_state(root);data=copy.deepcopy(s['data']);data['runs']['other']={'id':'other','review_packages':{package['package_hash']:package}}
                    self.seed(root,data,'owned-other-run');h.damage(f,'missing')
                    parsed=argparse.Namespace(root=str(root),run_id='other',review_command='record',package_hash=package['package_hash'],
                        actor_id='independent',invocation_ref=receipt['invocation_ref'],tool_available=True,model_invocation_id=None,
                        report_json=json.dumps(report),operation_id='owned-admission',operation_id_explicit=True)
                    before=store.read_state(root)
                    self.refuse(lambda:review.dispatch(parsed),'OPERATION_CONFLICT')
                    self.assertEqual(store.read_state(root),before)

    def test_current_pin_claims_have_real_inputs(self):
            root=Path(__file__).resolve().parents[1]
            manifest=json.loads((root/'docs/plans/devflow-review-phase-evidence-liveness-targets.json').read_text())
            missing=[name for name in manifest['unchanged_base_pins'] if not (root/name).is_file()]
            self.assertEqual(missing,[],'Absent historical paths cannot substantiate current coverage.')
            for name,pin in manifest['unchanged_base_pins'].items():
                self.assertEqual(hashlib.sha256((root/name).read_bytes()).hexdigest(),pin['sha256'])

    def test_public_pr_record_retains_receipt_and_historical_replay(self):
        for initialize in self.layouts:
            with self.subTest(layout=initialize.__name__):
                client,package,report,reviewer,evidence=self.pr_source(initialize)
                saved=self.record_pr(client,package,report,reviewer)
                self.assertEqual(saved.get('model_invocation_id'),reviewer['model_invocation_id'],
                    'Public PR recording must retain the phased receipt without a policy opt-out.')
                evidence.unlink()
                self.assertEqual(store.read_state(client.root)['data']['runs']['run']['reviews']['pr'][-1]['review_id'],saved['review_id'])

    def test_public_pr_fresh_publish_and_complete(self):
        for initialize in self.layouts:
            for command in ('publish','complete'):
                with self.subTest(layout=initialize.__name__,command=command):
                    client,package,report,reviewer,evidence=self.pr_source(initialize)
                    saved=self.record_pr(client,package,report,reviewer)
                    def call(name):
                        return pr.dispatch(argparse.Namespace(root=str(client.root),run_id='run',
                            pr_command=name,review_id=saved['review_id'],operation_id='owned-'+name))
                    with mock.patch.object(pr,'GithubClient',return_value=client):
                        if command=='complete':call('publish')
                        evidence.unlink();before=store.read_state(client.root);writes=copy.deepcopy((client.comments,client.statuses))
                        self.refuse(lambda:call(command))
                        self.assertEqual(store.read_state(client.root),before)
                        self.assertEqual((client.comments,client.statuses),writes)
