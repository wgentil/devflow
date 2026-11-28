"""AUT-6: an approved protected change stays approved after it is committed, bound to protected content."""
import copy
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'skills/workflow/scripts'))
from test_protected_change_repositories import SharedObservationTests as Shared
from workflow_lib.store import WorkflowError
import test_refusal_recovery

EDIT='assert True  # protected fixture edit'


def git(repo,*args):
    return subprocess.run(['git',*args],cwd=repo,check=True,capture_output=True).stdout


class CommitBase(unittest.TestCase):
    def fixture(self):
        subject=Shared().__class__.fixture(self)
        self.repo=Path(subject['repositories']['repo-a']['location'])
        return subject

    def approve(self,subject,*,stamp=True,review_stamp=True,version=2):
        """Propose, approve and review the current protected edit the way the command entry points record them."""
        from workflow_lib.enforcement_events import apply_enforcement
        from workflow_lib.enforcement_live import protection_observations,source_observation
        from workflow_lib.protected_changes import protected_content_hash,stamp_protected_dispositions
        from workflow_lib.review_enforcement import review_bindings
        observations=protection_observations(subject);obs=observations['repo-a']
        for repo_id in ('repo-a','repo-b'):
            record={'repo_id':repo_id,'observation':observations[repo_id]}
            if version:record['proposal_version']=version
            subject=apply_enforcement(subject,'propose-protected-change',record)
        approval={'repo_id':'repo-b','observation_hash':obs['observation_hash'],'approved':True,'actor_id':'user',
            'reason':'Approve the fixture edit.','provenance':{'kind':'user-message','ref':'fixture:approval'}}
        if stamp:approval['protected_content_hash']=protected_content_hash(obs)
        subject=apply_enforcement(subject,'approve-protected-change',approval)
        package=self.prepare(subject)
        dispositions=[{'observation_hash':obs['observation_hash'],'verdict':'pass'}]
        self.assertIn('protected_content_hashes',package)
        review={'actor_id':'reviewer','invocation_ref':'invocation-1','verdict':'pass','package_hash':'package-1',
            'protected_dispositions':dispositions}
        if review_stamp:review['protected_content_hashes']=stamp_protected_dispositions(subject,dispositions)
        subject={**subject,'review_packages':{'package-1':package},'reviews':{'item':[review]},
            'actors':{'implementer':'implementer'}}
        return subject

    def prepare(self,subject):
        from workflow_lib.reviews import prepare_review
        head=git(self.repo,'rev-parse','HEAD').decode().strip()
        package=prepare_review(subject,'item',{'repo-a':{'location':str(self.repo),'base':head,'head':head}})
        package['package_hash']='package-1'  # fixture identity; the package body is the real prepared one
        return package

    def receipts(self,subject,*,live=False):
        from workflow_lib.enforcement_live import protection_observations
        from workflow_lib.protection_receipts import make_receipts
        return make_receipts(subject,protection_observations(subject),live=live)

    def commit_all(self,message='commit the approved runner change'):
        git(self.repo,'add','-A');git(self.repo,'commit','-qm',message)

    def renew_source(self,subject):
        from workflow_lib.enforcement_live import source_observation
        return {**subject,'source_identity':source_observation(subject)['source_identity']}


class CommittedApprovalTests(CommitBase):
    def test_commit_of_approved_runner_then_red_with_stubbed_item_files_succeeds(self):
        from workflow_lib.protection_receipts import validate_receipts
        subject=self.approve(self.fixture())
        before=self.receipts(subject)
        self.commit_all()
        (self.repo/'item_stub.py').write_text('raise NotImplementedError')  # RED stubs unprotected item files
        moved=self.renew_source(subject)
        self.assertNotEqual(moved['source_identity'],subject['source_identity'])
        for live in (False,True):
            receipts=self.receipts(moved,live=live)
            self.assertEqual(receipts['repo-a']['approved_observation_hash'],before['repo-a']['observation_hash'])
            self.assertNotEqual(receipts['repo-a']['observation_hash'],before['repo-a']['observation_hash'])
        validate_receipts(moved,receipts)

    def test_committed_content_differing_from_approved_refuses(self):
        subject=self.approve(self.fixture())
        (self.repo/'a.py').write_text('assert True  # a different committed edit')
        self.commit_all()
        with self.assertRaises(WorkflowError) as caught:self.receipts(self.renew_source(subject))
        self.assertEqual(caught.exception.code,'PROTECTED_CHANGE_BLOCKED')
        self.assertTrue(caught.exception.details['committed_equals_worktree'])

    def test_commit_followed_by_a_further_protected_edit_refuses(self):
        subject=self.approve(self.fixture())
        self.commit_all()
        (self.repo/'a.py').write_text('assert False')
        with self.assertRaises(WorkflowError) as caught:self.receipts(self.renew_source(subject))
        self.assertEqual(caught.exception.code,'PROTECTED_CHANGE_BLOCKED')

    def test_approved_content_staged_but_not_committed_is_covered_only_by_the_exact_observation(self):
        subject=self.approve(self.fixture())
        git(self.repo,'add','-A')  # the index layer now differs from the approved observation
        with self.assertRaises(WorkflowError) as caught:self.receipts(subject)
        self.assertEqual(caught.exception.code,'PROTECTED_CHANGE_BLOCKED')
        self.assertFalse(caught.exception.details['committed_equals_worktree'])

    def test_refusal_recovers_by_proposing_and_approving_again(self):
        subject=self.approve(self.fixture())
        (self.repo/'a.py').write_text('assert True  # a different committed edit');self.commit_all()
        with self.assertRaises(WorkflowError) as caught:self.receipts(self.renew_source(subject))
        from workflow_lib.recovery import attach
        attached=attach('PROTECTED_CHANGE_BLOCKED',caught.exception.details,test_refusal_recovery.CTX)
        argvs=[e['argv'] for e in attached['recovery'] if 'argv' in e]
        self.assertIn('propose-protected-change',argvs[0]);self.assertIn('approve-protected-change',argvs[-1])
        self.assertEqual([a[:2] for a in argvs[1:-1]],[['review','package'],['review','record']])  # independent review between
        for entry in attached['recovery']:
            test_refusal_recovery.RefusalRecoveryTests.assert_entry_parses(self,entry)

    def test_unprotected_edit_keeps_review_valid(self):
        subject=self.approve(self.fixture())
        (self.repo/'unrelated.txt').write_text('edit outside the protected inventory')
        moved=self.renew_source(subject)
        self.assertNotEqual(moved['source_identity'],subject['source_identity'])
        self.assertEqual(self.receipts(moved)['repo-a']['observation_hash'],self.receipts(subject)['repo-a']['observation_hash'])

    def test_code_review_package_still_goes_stale_on_a_commit(self):
        from workflow_lib.host_completion import package_current
        subject=self.fixture();git(self.repo,'checkout','a.py')  # no protected change: a general code review
        subject=self.renew_source(subject)
        package=self.prepare(subject)
        self.assertNotIn('protected_content_hashes',package)
        self.assertTrue(package_current(subject,package))
        (self.repo/'code.py').write_text('x=1');self.commit_all('change code')
        self.assertFalse(package_current(self.renew_source(subject),package))

    def test_unprotected_code_edit_after_the_commit_makes_a_code_review_stale(self):
        from workflow_lib.host_completion import package_current
        from workflow_lib.gates import _review_snapshot_current
        subject=self.approve(self.fixture())
        package=subject['review_packages']['package-1']
        self.commit_all()
        (self.repo/'implementation.py').write_text('unreviewed = True')  # code the review never saw
        moved=self.renew_source(subject)
        self.assertFalse(package_current(moved,package))
        self.assertFalse(_review_snapshot_current(moved,moved['reviews']['item'][0],True))

    def test_protected_disposition_is_still_accepted_after_the_commit_when_content_matches(self):
        from workflow_lib.enforcement_live import protection_observations
        from workflow_lib.protection_receipts import independent_dispositions
        from workflow_lib.protected_changes import protected_content_hash
        subject=self.approve(self.fixture())
        self.commit_all();(self.repo/'implementation.py').write_text('unreviewed = True')
        moved=self.renew_source(subject)
        observations=protection_observations(moved)
        content={k:protected_content_hash(o) for k,o in observations.items()}
        accepted=independent_dispositions(moved,set(),live=True,content=content,committed=True)
        self.assertEqual([d['actor_id'] for d in accepted],['reviewer'])
        self.assertEqual(independent_dispositions(moved,set(),live=True,content=content,committed=False),[])

    def test_unprotected_edit_without_the_content_rule_invalidates_an_old_package(self):
        subject=self.approve(self.fixture())
        del subject['review_packages']['package-1']['protected_content_hashes']
        (self.repo/'unrelated.txt').write_text('edit outside the protected inventory')
        with self.assertRaises(WorkflowError):self.receipts(self.renew_source(subject))

    def test_protected_edit_invalidates_review(self):
        subject=self.approve(self.fixture())
        (self.repo/'a.py').write_text('assert False')
        with self.assertRaises(WorkflowError) as caught:self.receipts(self.renew_source(subject))
        self.assertEqual(caught.exception.code,'PROTECTED_CHANGE_BLOCKED')

    def test_holds_for_proposal_version_2_per_repository(self):
        from workflow_lib.protection_receipts import validate_receipts
        subject=self.approve(self.fixture(),version=2)
        self.assertEqual({p.get('proposal_version') for p in subject['protected_change_proposals'].values()},{2})
        self.commit_all()
        moved=self.renew_source(subject)
        receipts=self.receipts(moved)
        validate_receipts(moved,receipts)
        self.assertEqual(set(receipts),{'repo-a','repo-b'})

    def test_repository_without_its_own_proposal_is_still_refused_after_commit(self):
        from workflow_lib.protection_receipts import validate_receipts
        subject=self.approve(self.fixture())
        only_a=copy.deepcopy(subject)
        only_a['protected_change_proposals']={k:{kk:vv for kk,vv in p.items() if kk!='repo_ids'}|{'repo_id':'repo-a'}
                                              for k,p in only_a['protected_change_proposals'].items()}
        self.commit_all()
        moved=self.renew_source(only_a)
        with self.assertRaises(WorkflowError) as caught:self.receipts(moved)  # make_receipts itself refuses the unlisted repository
        self.assertEqual(caught.exception.code,'PROTECTED_CHANGE_BLOCKED')
        with self.assertRaises(WorkflowError) as replay:validate_receipts(moved,{'repo-a':{},'repo-b':{}})
        self.assertEqual(replay.exception.code,'PROTECTION_RECEIPT_REQUIRED')

    def test_proposal_with_another_baseline_does_not_cover_by_content(self):
        subject=self.approve(self.fixture())
        for proposal in subject['protected_change_proposals'].values():
            proposal['observation']={**proposal['observation'],'before':{**proposal['observation']['before'],'inventory_hash':'other'}}
        self.commit_all()
        with self.assertRaises(WorkflowError) as caught:self.receipts(self.renew_source(subject))
        self.assertEqual(caught.exception.code,'PROTECTED_CHANGE_BLOCKED')

    def test_earlier_proposals_replay_unchanged(self):
        subject=self.approve(self.fixture(),stamp=False,review_stamp=False,version=None)
        approval=subject['protected_authorizations'][0]
        self.assertNotIn('protected_content_hash',approval)
        before=self.receipts(subject)
        self.assertNotIn('approved_observation_hash',before['repo-a'])
        self.commit_all()  # records without the field keep today's behaviour: the commit invalidates them
        with self.assertRaises(WorkflowError) as caught:self.receipts(self.renew_source(subject))
        self.assertEqual(caught.exception.code,'PROTECTED_CHANGE_BLOCKED')

    def test_approval_must_carry_the_proposed_content(self):
        from workflow_lib.enforcement_events import apply_enforcement
        subject=self.approve(self.fixture())
        record=dict(subject['protected_authorizations'][0],protected_content_hash='0'*64)
        subject['protected_authorizations']=[]
        with self.assertRaises(WorkflowError) as caught:apply_enforcement(subject,'approve-protected-change',record)
        self.assertEqual(caught.exception.code,'PROTECTED_CHANGE_BLOCKED')


class ContentIdentityTests(CommitBase):
    def observed(self,subject):
        from workflow_lib.enforcement_live import protection_observations
        return protection_observations(subject)['repo-a']

    def hashes(self,observation):
        from workflow_lib.protected_changes import protected_content_hash,committed_equals_worktree
        return protected_content_hash(observation),committed_equals_worktree(observation)

    def test_deletion_changes_the_hash_and_is_committed_only_once_committed(self):
        subject=self.fixture();present=self.hashes(self.observed(subject))
        (self.repo/'a.py').unlink()
        gone=self.hashes(self.observed(subject))
        self.assertNotEqual(present[0],gone[0])
        self.assertFalse(gone[1])
        self.commit_all()
        self.assertEqual(self.hashes(self.observed(subject)),(gone[0],True))
        (self.repo/'a.py').write_text('assert True')
        self.assertNotEqual(self.hashes(self.observed(subject))[0],gone[0])

    def test_creation_of_an_absent_protected_path_changes_the_hash(self):
        subject=self.fixture()
        subject['protected_inventories']['repo-a']['inventory']['paths'].append('new.conf')
        subject['protected_inventories']['repo-a']['baseline']=__import__('workflow_lib.protected_changes',fromlist=['x']).snapshot_protected(
            self.repo,subject['protected_inventories']['repo-a']['inventory'])
        absent=self.hashes(self.observed(subject))
        (self.repo/'new.conf').write_text('strict')
        self.assertNotEqual(self.hashes(self.observed(subject))[0],absent[0])

    @unittest.skipIf(os.name=='nt','executable bits are not tracked on this platform')
    def test_executable_bit_changes_the_hash_and_must_be_committed(self):
        subject=self.fixture();base=self.hashes(self.observed(subject))
        (self.repo/'a.py').chmod(0o755)
        changed=self.hashes(self.observed(subject))
        self.assertNotEqual(base[0],changed[0]);self.assertFalse(changed[1])
        self.commit_all()
        self.assertEqual(self.hashes(self.observed(subject)),(changed[0],True))
        git(self.repo,'update-index','--chmod=-x','a.py');git(self.repo,'commit','-qm','drop exec bit in the index only')
        self.assertFalse(self.hashes(self.observed(subject))[1])  # committed 100644, worktree executable

    def test_symlink_retarget_changes_the_hash(self):
        from workflow_lib.protected_changes import snapshot_protected
        subject=self.fixture()
        try:os.symlink('a.py',self.repo/'link.py')
        except OSError as exc:self.skipTest('symlinks unavailable: '+str(exc))
        (self.repo/'b.py').write_text('assert True')
        self.commit_all('add link')
        row=subject['protected_inventories']['repo-a']
        row['inventory']['paths'].append('link.py');row['baseline']=snapshot_protected(self.repo,row['inventory'])
        base=self.hashes(self.observed(subject))
        self.assertTrue(base[1])
        (self.repo/'link.py').unlink();os.symlink('b.py',self.repo/'link.py')
        retargeted=self.hashes(self.observed(subject))
        self.assertNotEqual(base[0],retargeted[0]);self.assertFalse(retargeted[1])
        self.commit_all('retarget')
        self.assertEqual(self.hashes(self.observed(subject)),(retargeted[0],True))
        (self.repo/'b.py').write_text('assert False')  # the referent content is part of the identity
        self.assertNotEqual(self.hashes(self.observed(subject))[0],retargeted[0])

    def test_staged_index_blob_differing_from_head_refuses(self):
        subject=self.fixture();self.commit_all()  # worktree equals HEAD; now stage a different blob
        self.assertTrue(self.hashes(self.observed(subject))[1])
        blob=subprocess.run(['git','hash-object','-w','--stdin'],cwd=self.repo,input=b'staged different',check=True,capture_output=True).stdout.decode().strip()
        git(self.repo,'update-index','--cacheinfo','100644,'+blob+',a.py')
        self.assertFalse(self.hashes(self.observed(subject))[1])

    def test_staged_entry_for_a_path_missing_from_the_worktree_refuses(self):
        from workflow_lib.protected_changes import snapshot_protected
        subject=self.fixture();self.commit_all()  # every other protected path is committed equal to its worktree
        row=subject['protected_inventories']['repo-a'];row['inventory']['paths'].append('new.conf')
        row['baseline']=snapshot_protected(self.repo,row['inventory'])
        self.assertTrue(self.hashes(self.observed(subject))[1])
        (self.repo/'new.conf').write_text('x');git(self.repo,'add','new.conf');(self.repo/'new.conf').unlink()
        self.assertFalse(self.hashes(self.observed(subject))[1])

    def test_recorded_git_mode_must_match_the_worktree_mode_on_every_platform(self):
        subject=self.fixture()
        git(self.repo,'update-index','--chmod=+x','a.py');git(self.repo,'commit','-qm','record mode 755')
        entry=self.observed(subject)['after']['entries']['a.py']
        self.assertEqual(entry['commit_preimages'][0]['mode'],'100755')
        self.assertFalse(self.hashes(self.observed(subject))[1])  # the worktree file never gained the bit
        git(self.repo,'update-index','--chmod=-x','a.py');git(self.repo,'commit','-qm','record mode 644')
        self.assertEqual(self.observed(subject)['after']['entries']['a.py']['commit_preimages'][0]['mode'],'100644')
        self.assertTrue(self.hashes(self.observed(subject))[1])

    def test_unmerged_index_stage_is_never_equal(self):
        subject=self.fixture()
        (self.repo/'a.py').write_text('assert True');trunk=git(self.repo,'rev-parse','--abbrev-ref','HEAD').decode().strip()
        git(self.repo,'checkout','-qb','side');(self.repo/'a.py').write_text('side');git(self.repo,'commit','-qam','side')
        git(self.repo,'checkout','-q',trunk);(self.repo/'a.py').write_text('trunk');git(self.repo,'commit','-qam','trunk')
        merge=subprocess.run(['git','merge','side'],cwd=self.repo,capture_output=True)
        self.assertNotEqual(merge.returncode,0)
        (self.repo/'a.py').write_text('trunk')  # worktree equals HEAD; the index still holds stages 1-3
        stages={row.split()[2] for row in git(self.repo,'ls-files','--stage','a.py').decode().splitlines()}
        self.assertEqual(stages,{'1','2','3'})
        self.assertFalse(self.hashes(self.observed(subject))[1])


if __name__=='__main__':unittest.main()
