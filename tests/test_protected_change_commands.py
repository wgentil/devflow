"""AUT-6 through the real commands: approve, run review, PR review and session review stay valid after the commit."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'skills/workflow/scripts'))
from workflow_lib import store,sqlite_store
from workflow_lib.store import WorkflowError
import test_refusal_recovery


def git(repo,*args):
    return subprocess.run(['git',*args],cwd=repo,check=True,capture_output=True).stdout


class CommandBase(unittest.TestCase):
    def cli(self,*args,request=None,expected=0):
        argv=[sys.executable,str(ROOT/'skills/workflow/scripts/run.py'),*map(str,args)]
        if request is not None:
            path=self.base/'request.json';path.write_text(json.dumps(request));argv+=['--input',str(path)]
        result=subprocess.run(argv,capture_output=True,text=True,timeout=60)
        self.assertEqual(result.returncode,expected,result.stdout+result.stderr)
        return json.loads(result.stdout)

    def repository(self,paths):
        self.base=Path(self.enterContext(tempfile.TemporaryDirectory()));self.repo=self.base/'repo';self.repo.mkdir()
        for argv in (['init','-q'],['config','user.email','fixture@example.invalid'],['config','user.name','Fixture']):
            git(self.repo,*argv)
        for name in paths:(self.repo/name).write_text('original '+name)
        git(self.repo,'add','.');git(self.repo,'commit','-qm','fixture baseline')

    def assert_refusal_recovers(self,error):
        from workflow_lib.recovery import attach
        self.assertEqual(error.code,'PROTECTED_CHANGE_BLOCKED')
        attached=attach(error.code,error.details,test_refusal_recovery.CTX)
        self.assertTrue(attached.get('recovery'))
        for entry in attached['recovery']:
            test_refusal_recovery.RefusalRecoveryTests.assert_entry_parses(self,entry)


class RunCommandTests(CommandBase):
    def setUp(self):
        from workflow_lib.document_units import digest
        self.repository(['acceptance.py','notes.txt'])
        self.root=self.base/'control';sqlite_store.initialize_store(self.root)
        run={'id':'r','state_version':0,'status':'active','governing_digest':'g','actors':{'implementer':'implementer'},
             'repositories':{'repo':{'location':str(self.repo)}}}
        store.transact(self.root,0,'seed',{'kind':'fixture','payload':{'runs':{'r':run}}})
        self.cli('enforcement','adopt','--root',self.root,'--operation-id','adopt',request={'run_id':'r',
            'authorization':{'approved':True,'actor_id':'fixture-user','run_id':'r','state_version':0}})
        inventory={'paths':['acceptance.py'],'governing_digest':'g'}
        self.cli('enforcement','protect-inventory','--root',self.root,'--operation-id','inventory',request={'run_id':'r',
            'record':{'repo_id':'repo','inventory':inventory,'authorization':{'approved':True,'actor_id':'fixture-user',
            'reason':'declared acceptance contract','governing_digest':'g','inventory_hash':digest(inventory)}}})
        (self.repo/'acceptance.py').write_text('candidate rule')
        self.cli('enforcement','propose-protected-change','--root',self.root,'--operation-id','proposal',
                 request={'run_id':'r','record':{'repo_id':'repo'}})
        self.observation_hash=next(iter(self.run()['protected_change_proposals']))
        self.cli('enforcement','approve-protected-change','--root',self.root,'--operation-id','approval',request={'run_id':'r',
            'record':{'repo_id':'repo','observation_hash':self.observation_hash,'approved':True,'actor_id':'fixture-user',
            'reason':'actual fixture decision','provenance':{'kind':'user-message','ref':'fixture-message'}}})

    def run(self,*args,**kwargs):
        if args or kwargs:return super().run(*args,**kwargs)
        return store.read_state(self.root)['data']['runs']['r']

    def test_approve_command_records_the_proposed_content_and_survives_the_commit(self):
        from workflow_lib.protected_changes import protected_content_hash
        from workflow_lib.enforcement_live import protection_observations,assert_protection_current
        approval=self.run()['protected_authorizations'][0]
        proposal=self.run()['protected_change_proposals'][self.observation_hash]
        self.assertEqual(approval['protected_content_hash'],protected_content_hash(proposal['observation']))
        # A retry of the same operation replays; a supplied hash is never trusted.
        again=self.cli('enforcement','approve-protected-change','--root',self.root,'--operation-id','approval',request={'run_id':'r',
            'record':{'repo_id':'repo','observation_hash':self.observation_hash,'approved':True,'actor_id':'fixture-user',
            'reason':'actual fixture decision','provenance':{'kind':'user-message','ref':'fixture-message'}}})
        self.assertTrue(again['replayed'])
        self.assertEqual(self.run()['protected_authorizations'][0],approval)

    def record_run_review(self):
        packages=self.cli('review','package','--root',self.root,'--run-id','r','--role','branch',
            '--repositories-json',json.dumps({'repo':{'location':str(self.repo),
                'base':git(self.repo,'rev-parse','HEAD').decode().strip(),'head':git(self.repo,'rev-parse','HEAD').decode().strip()}}),
            '--operation-id','package')
        package=packages['package']
        self.assertIn('protected_content_hashes',package)
        report={'package_hash':package['package_hash'],'verdict':'pass','findings':[],
            'protected_dispositions':[{'observation_hash':self.observation_hash,'verdict':'pass'}]}
        review=self.cli('review','record','--root',self.root,'--run-id','r','--package-hash',package['package_hash'],
            '--actor-id','reviewer','--invocation-ref','independent://1','--tool-available','--report-json',json.dumps(report),
            '--operation-id','record')
        self.assertIn(self.observation_hash,review['protected_content_hashes'])
        return package

    def test_run_review_and_approval_stay_valid_after_the_commit_and_refuse_a_protected_edit(self):
        from workflow_lib.enforcement_live import assert_protection_current
        self.record_run_review()
        self.assertTrue(assert_protection_current(self.run()))
        git(self.repo,'add','-A');git(self.repo,'commit','-qm','commit the approved acceptance change')
        (self.repo/'notes.txt').write_text('an unprotected edit after the commit')
        from workflow_lib.enforcement_live import source_observation
        receipts=assert_protection_current(self.run())
        self.assertIn('approved_observation_hash',receipts['repo'])
        (self.repo/'acceptance.py').write_text('a different rule')
        with self.assertRaises(WorkflowError) as caught:assert_protection_current(self.run())
        self.assert_refusal_recovers(caught.exception)

    def test_pr_review_records_the_content_stamp(self):
        from workflow_lib.pr_reviews import record_pr_review
        from workflow_lib.protected_changes import protected_content_hash
        from test_adversarial_reviews import AdversarialReviewTests
        fixture=AdversarialReviewTests()
        subject,package,reports=fixture.fixture('pr')
        subject['protected_change_proposals']=self.run()['protected_change_proposals']
        code=next(r for r in reports if r['perspective']=='code')
        code['protected_dispositions']=[{'observation_hash':self.observation_hash,'verdict':'pass'}]
        subject['model_receipts'][code['model_invocation_id']]['review_report_hash']=fixture.api().semantic_report_hash(code)
        review=record_pr_review(subject,package['package_hash'],{'role':'pr','actor_id':code['actor_id'],
            'invocation_ref':code['invocation_ref'],'model_invocation_id':code['model_invocation_id'],'tool_available':True},code)
        expected=protected_content_hash(subject['protected_change_proposals'][self.observation_hash]['observation'])
        self.assertEqual(review['protected_content_hashes'],{self.observation_hash:expected})


class SessionCommandTests(CommandBase):
    def test_session_review_and_approval_stay_valid_after_the_commit(self):
        from workflow_lib.review_sessions import initialize_session,read_session,transact_session
        from workflow_lib.session_evidence import prepare,record_review
        from workflow_lib.enforcement_live import source_observation,assert_protection_current,protection_observations
        from workflow_lib.protected_changes import snapshot_protected,protected_content_hash
        from workflow_lib.document_units import digest
        self.repository(['README','other.txt'])
        path=self.base/'s.db';repo=self.repo
        initialize_session(path,{'id':'s','repositories':[str(repo)],'source_identity':'declared'})
        def event(op,action,record):
            state=read_session(path);return transact_session(path,state['version'],op,{'action':action,'record':record})
        subject=read_session(path)['subject'];inv={'paths':['README'],'governing_digest':subject['governing_digest']}
        event('inv','protect-inventory',{'repo_id':'repo-1','inventory':inv,'baseline':snapshot_protected(repo,inv),
            'authorization':{'approved':True,'actor_id':'fixture-user','reason':'explicit protection scope',
                'inventory_hash':digest(inv),'governing_digest':subject['governing_digest']}})
        (repo/'README').write_text('approved wording')
        observation=protection_observations(read_session(path)['subject'])['repo-1']
        event('propose','propose-protected-change',{'repo_id':'repo-1','observation':observation,'proposal_version':2})
        approval={'repo_id':'repo-1','observation_hash':observation['observation_hash'],'approved':True,'actor_id':'fixture-user',
            'reason':'approve the wording','provenance':{'kind':'user-message','ref':'fixture-message'}}
        # The session-event entry point records the approved content from the retained proposal.
        self.cli('enforcement','session-event','--session',path,'--operation-id','approve','--expected-version',
                 read_session(path)['version'],request={'action':'approve-protected-change','record':approval})
        stored=read_session(path)['subject']['protected_authorizations'][0]
        self.assertEqual(stored['protected_content_hash'],protected_content_hash(observation))
        event('authorize','authorize-session-repair',{'contract_hash':subject['review_contract_hash'],'implementer_actor':'fixture-writer',
            'authorization':{'approved':True,'actor_id':'fixture-user','reason':'name the implementer',
                'provenance':{'kind':'user-message','ref':'fixture-message'}}})
        event('source','observe-source',source_observation(read_session(path)['subject']))
        package=prepare(path,'package')
        review=record_review(path,{'actor_id':'fixture-reviewer','invocation_ref':'fixture-call','package_hash':package['package_hash'],
            'verdict':'pass','findings':[],'protected_dispositions':[{'observation_hash':observation['observation_hash'],'verdict':'pass'}],
            'execution_inapplicable':{'reason':'Prose wording changed.','evidence_refs':['package:'+package['package_hash']]}},'review')
        self.assertEqual(review['protected_content_hashes'],{observation['observation_hash']:protected_content_hash(observation)})
        git(repo,'add','-A');git(repo,'commit','-qm','commit the approved wording')
        (repo/'other.txt').write_text('unprotected edit')
        event('moved','observe-source',source_observation(read_session(path)['subject']))
        subject=read_session(path)['subject']
        self.assertIn('approved_observation_hash',assert_protection_current(subject)['repo-1'])
        (repo/'README').write_text('different wording')
        with self.assertRaises(WorkflowError) as caught:assert_protection_current(subject)
        self.assert_refusal_recovers(caught.exception)


if __name__=='__main__':unittest.main()
