"""Protected-change proposals stay bound to each repository that shares one observation."""
import copy
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'skills/workflow/scripts'))
from workflow_lib.store import WorkflowError


class SharedObservationTests(unittest.TestCase):
    def fixture(self):
        from workflow_lib.protected_changes import snapshot_protected
        from workflow_lib.enforcement_live import source_observation
        repo=Path(self.enterContext(tempfile.TemporaryDirectory()))
        for args in (['init','-q'],['config','user.email','fixture@example.invalid'],['config','user.name','Fixture']):
            subprocess.run(['git',*args],cwd=repo,check=True)
        (repo/'z.conf').write_text('strict');(repo/'a.py').write_text('assert True')
        subprocess.run(['git','add','.'],cwd=repo,check=True)
        subprocess.run(['git','commit','-qm','baseline'],cwd=repo,check=True)
        inventory={'paths':['z.conf','a.py'],'governing_digest':'fixture-governing'}
        baseline=snapshot_protected(repo,inventory)
        # Two registered repository IDs for one location: identical inventory and baseline.
        subject={'enforcement':{'protocol':'devflow.python-enforcement/v1','policy_version':1},
            'repositories':{'repo-a':{'location':str(repo)},'repo-b':{'location':str(repo)}},
            'protected_inventories':{key:{'inventory':copy.deepcopy(inventory),'baseline':copy.deepcopy(baseline)}
                                     for key in ('repo-a','repo-b')}}
        (repo/'a.py').write_text('assert True  # protected fixture edit')
        subject['source_identity']=source_observation(subject)['source_identity']
        return subject

    def proposed(self,subject,repo_ids):
        from workflow_lib.enforcement_events import apply_enforcement
        from workflow_lib.enforcement_live import protection_observations
        observations=protection_observations(subject)
        self.assertEqual(observations['repo-a']['observation_hash'],observations['repo-b']['observation_hash'])
        for repo_id in repo_ids:
            subject=apply_enforcement(subject,'propose-protected-change',{'repo_id':repo_id,'observation':observations[repo_id]})
        subject=apply_enforcement(subject,'approve-protected-change',{'repo_id':repo_ids[-1],
            'observation_hash':observations['repo-a']['observation_hash'],'approved':True,'actor_id':'user',
            'reason':'Approve the fixture edit.','provenance':{'kind':'user-message','ref':'fixture:approval'}})
        review=[{'observation_hash':observations['repo-a']['observation_hash'],'verdict':'pass','actor_id':'reviewer',
                 'invocation_ref':'fixture-invocation','implementer_actor':'implementer'}]
        return subject,observations,review

    def test_shared_observation_receipts_validate_for_every_proposed_repository(self):
        from workflow_lib.protection_receipts import make_receipts,validate_receipts
        subject,observations,review=self.proposed(self.fixture(),['repo-a','repo-b'])
        with patch('workflow_lib.protection_receipts.independent_dispositions',return_value=review):
            receipts=make_receipts(subject,observations,live=False)
            self.assertEqual(set(receipts),{'repo-a','repo-b'})
            try:validate_receipts(subject,receipts)
            except WorkflowError as exc:
                self.fail('Shared observation refused for a proposed repository: '+exc.code+': '+str(exc))

    def test_repository_without_its_own_proposal_is_still_refused(self):
        from workflow_lib.protection_receipts import make_receipts,validate_receipts
        subject,observations,review=self.proposed(self.fixture(),['repo-a'])
        with patch('workflow_lib.protection_receipts.independent_dispositions',return_value=review):
            receipts=make_receipts(subject,observations,live=False)
            with self.assertRaises(WorkflowError) as caught:validate_receipts(subject,receipts)
        self.assertEqual(caught.exception.code,'PROTECTION_RECEIPT_REQUIRED')

    def test_approval_must_name_a_proposing_repository(self):
        from workflow_lib.enforcement_events import apply_enforcement
        from workflow_lib.enforcement_live import protection_observations
        subject=self.fixture();observations=protection_observations(subject)
        subject=apply_enforcement(subject,'propose-protected-change',{'repo_id':'repo-a','observation':observations['repo-a']})
        with self.assertRaises(WorkflowError) as caught:
            apply_enforcement(subject,'approve-protected-change',{'repo_id':'repo-b',
                'observation_hash':observations['repo-b']['observation_hash'],'approved':True,'actor_id':'user',
                'reason':'Approve.','provenance':{'kind':'user-message','ref':'fixture:approval'}})
        self.assertEqual(caught.exception.code,'PROTECTED_CHANGE_BLOCKED')


if __name__=='__main__':unittest.main()
