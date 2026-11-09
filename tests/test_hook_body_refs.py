"""REPAIR-2 boundary regressions: real disposable runs and actual hook processes.

Fixture-human approvals below belong only to fresh owned temporary repositories.
No supplied journal, token, locked input or host receipt is copied or rewritten.
The sole worker double is an adversarial IPC producer used to inject corrupted
references into the real parent validator; successful previews use the real worker.
"""
import copy
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

PACKAGE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PACKAGE / 'skills/workflow/scripts'))
from workflow_lib.context_artifacts import inspect_context_artifact, store_context_artifact
from workflow_lib.context_preparation import (prepare_context, compose_prepared,
                                             read_context_state)
from workflow_lib.document_units import canonical, digest
from workflow_lib.host_completion import host_brief
from workflow_lib.hosts import validate_binding
from workflow_lib.lifecycle_hooks import _prepared_response, prepared_context
from workflow_lib.storage_access import read_current
from workflow_lib.store import WorkflowError

ENTRY = PACKAGE / 'skills/workflow/scripts/run.py'
DIAGNOSTICS = []


class _Project:
    """Build a supported current-policy run, never a hand-edited state snapshot."""
    def __init__(self, base, *, targets=13, items=1, active=True,
                 contracts=True, host='codex', pending=False, large_decision=False, compact=False):
        self.repo = base / 'repo'
        self.root = base / 'control'
        self.repo.mkdir(parents=True)
        self.serial = 0
        self.host = host
        self.git('init', '-q')
        for key, value in [('user.name', 'Owned Hook Fixture'),
                           ('user.email', 'fixture@example.test'),
                           ('maintenance.auto', 'false'), ('gc.auto', '0')]:
            self.git('config', key, value)
        (self.repo / 'README.md').write_text('Owned transport regression fixture.\n')
        self.git('add', 'README.md')
        self.git('commit', '-qm', 'Initial owned fixture')
        self.base_head = self.git('rev-parse', 'HEAD')
        self.target_ids = []
        lines = ['import unittest', 'class LongTargets(unittest.TestCase):']
        for i in range(targets):
            name = 'test_rule_%02d_' % i
            name += 'x' * (95 - len('fixture_cases.LongTargets.') - len(name))
            self.target_ids.append('fixture_cases.LongTargets.' + name)
            lines += ['    def ' + name + '(self):', '        self.assertEqual(1, 1)']
        (self.repo / 'fixture_cases.py').write_text('\n'.join(lines) + '\n')
        docs = self.repo / 'docs'
        docs.mkdir()
        (docs / 'devflow-context.json').write_text(json.dumps({
            'schema_version': 1, 'org': None, 'documents': [], 'overrides': {},
            'ground_interview': {'path': 'docs/devflow-ground-interview.json'}}))
        from workflow_lib.ground_interview import TOPICS
        (docs / 'devflow-ground-interview.json').write_text(json.dumps({
            'schema_version': 1, 'topics': {topic: {
                'status': 'established', 'material': True,
                'decision': 'Owned offline fixture: ' + topic,
                'sources': ['README.md']} for topic in TOPICS}}))
        self.git('add', '.')
        self.git('commit', '-qm', 'Owned fixture governing inputs\n\nWork-Item: W1')
        initialized = self.cli('host', 'init', '--project-dir', str(self.repo))
        self.rid = initialized['repo_id']
        self.spec = {'mode': 'new', 'title': 'Bounded review fixture',
            'diagrams': [{'title': 'Verified context',
                          'mermaid': 'flowchart LR\n    Input --> Artifact --> Consumer'}],
            'requirements': [{'id': 'R1', 'title': 'Preserve complete review context',
                'text': 'Keep complete test intent and immutable evidence while exposing bounded control decisions. '
                        'References must retain exact identities; trusted consumers verify full artifacts before using bodies.',
                'acceptance_criteria': ['Review preserves all declared behavior targets and source bindings.'],
                'provenance': {'kind': 'authored'}}]}
        stored = self.cli('spec', 'store', '--file', str(self.request(self.spec)),
                          '--repo-id', self.rid, '--path', 'docs/spec.json')
        self.spec_hash = stored['content_hash']
        self.cli('spec', 'approve', '--confirm-hash', self.spec_hash,
                 '--actor-id', 'owned-fixture-human')
        self.ids = ['W' + str(i + 1) for i in range(items)]
        self.plan = {'spec_hash': self.spec_hash, 'stage': {'name': 'implementation',
            'instructions': 'Preserve mandatory decisions and full intent. Review all specified neighboring cases.'},
            'work_items': [{'id': wid, 'kind': 'code', 'repo_id': self.rid,
                'requirement_ids': ['R1'], 'dependencies': [],
                'verification_inputs': ['fixture_cases.py'],
                'verification_target_ids': self.target_ids,
                'acceptance_criteria': [{'kind': 'code-test', 'text': text} for text in (
                    'Keep complete behavior-to-assertion mapping and actual attempt evidence for every named target.',
                    'Preserve current approval, source and artifact identities across the worker/parent boundary.',
                    'Reject corrupt references and retain explicit decision failures without truncating required facts.')]
                } for wid in self.ids]}
        if compact:
            self.plan['stage']['instructions'] = 'Keep verified complete target context.'
            for item in self.plan['work_items']:
                item['acceptance_criteria'] = [{'kind':'code-test','text':'Keep every declared target and decision intact.'}]
        self.cli('plan', 'validate', '--file', str(self.request(self.plan)))
        self.cli('run', 'start', '--run-id', 'bounded-fixture',
                 '--actor-id', 'owned-fixture-implementer')
        self.git('add', '.')
        self.git('commit', '-qm', 'Owned review inputs\n\nWork-Item: W1')
        release = self.cli('version', root=False)
        owner = {'binding_id': 'owner', 'host': host, 'session_id': 'owned-session',
            'actor_id': 'owned-fixture-implementer', 'role': 'implementer',
            'run_id': 'bounded-fixture', 'project_dir': str(self.repo)}
        self.cli('host', 'attach', '--file', str(self.request(owner)),
                 '--loaded-release', str(self.request(release)))
        self.cli('enforcement', 'observe-source', '--input',
                 str(self.request({'run_id': 'bounded-fixture'})))
        run = self.run()
        if not compact:
            question = {'id': 'artifact-authority', 'scope': self.ids,
                'spec_hash': self.spec_hash, 'source_identity': run['source_identity'],
                'text': ('Which verified context establishes the item and contract body authority, '
                         'and what must remain visible in a blocked decision?')}
            if large_decision:
                question['text'] = 'Required approval condition; ' * 360
            self.cli('enforcement', 'question', '--input', str(self.request({
                'run_id': 'bounded-fixture', 'record': question})))
            if not pending:
                answer = {'id': question['id'], 'question_version': 1,
                    'spec_hash': self.spec_hash, 'actor_id': 'owned-fixture-human',
                    'answer': 'Use the complete approved artifact. Preserve every actual source, attempt, '
                              'package, blocker and clarification binding; summaries never authorize work.',
                    'material': False, 'provenance': {'kind': 'user-message',
                        'ref': 'synthetic-owned-fixture-answer'}}
                self.cli('enforcement', 'answer', '--input', str(self.request({
                    'run_id': 'bounded-fixture', 'record': answer})))
        if contracts:
            for wid in self.ids:
                c = {'scope': {'role': 'item', 'item_id': wid},
                    'source_identity': self.run()['source_identity'],
                    'behaviors': [{'id': 'bounded-context',
                        'text': 'Full bodies must survive verified hydration with unchanged target intent.',
                        'authority_refs': ['spec:' + self.spec_hash + '#R1'],
                        'target_ids': self.target_ids,
                        'incorrect_behaviors': [
                            'Repeated target strings overflow mandatory inline controls at review time.',
                            'Unverified artifacts or incomplete summaries silently replace approved bodies.']}],
                    'invariants': [
                        'Keep tokens, locked inputs, source/protection receipts and every authorization gate unchanged.'],
                    'non_goals': ['No opt-out, limit increase, target shortening, native invocation or external effect.'],
                    'interfaces': ['Verified body references cross the worker boundary; internal consumers keep full views.'],
                    'neighboring': [{'behavior': 'Keep artifact integrity and current source scope.',
                        'target_ids': self.target_ids[:2],
                        'reason': 'Shared artifact trust boundary.',
                        'evidence_refs': ['fixture_cases.py']},
                        {'behavior': 'Keep full neighboring targets and control-only overflow refusal.',
                         'target_ids': self.target_ids[-1:],
                         'reason': 'Shared complete-context requirement.',
                         'evidence_refs': ['fixture_cases.py']}], 'checks': []}
                if compact:
                    c['behaviors'][0].update(text='Full bodies must survive verified hydration.',incorrect_behaviors=[])
                    # This host-event case selects all targets through the approved item;
                    # the live review reproducer separately repeats all 13 in its contract.
                    c['behaviors'][0].pop('target_ids')
                    c.update(invariants=['Keep every evidence gate.'],non_goals=['No external effects.'],
                             interfaces=['Verified complete bodies.'])
                    c.pop('neighboring')
                    c['neighboring_disposition']={'applicability':'not-applicable',
                        'reason':'Isolated owned host-event fixture; adjacent consumers are tested separately.',
                        'evidence_refs':['README.md']}
                self.cli('review', 'contract', '--run-id', 'bounded-fixture',
                         '--input', str(self.request(c)))
        inventory = {'paths': sorted(self.git('ls-files').splitlines()),
                     'governing_digest': self.run()['governing_digest']}
        self.cli('enforcement', 'protect-inventory', '--input', str(self.request({
            'run_id': 'bounded-fixture', 'record': {'repo_id': self.rid,
            'inventory': inventory, 'authorization': {'approved': True,
            'actor_id': 'owned-fixture-human', 'inventory_hash': digest(inventory),
            'governing_digest': inventory['governing_digest'],
            'reason': 'Protect all original files of this owned temporary fixture.',
            'provenance': {'kind': 'user-message', 'ref': 'synthetic-owned-fixture-inventory'}}}})))
        if active:
            self.cli('run', 'next', '--run-id', 'bounded-fixture', '--item', 'W1',
                     '--max-bytes', '40000')
        manifest = {self.rid: {'location': str(self.repo), 'base': self.base_head,
                               'head': self.git('rev-parse', 'HEAD')}}
        package = self.cli('review', 'package', '--run-id', 'bounded-fixture',
            '--role', 'branch', '--repositories-json', json.dumps(manifest))['package']
        reviewer = {'binding_id': 'reviewer', 'host': host, 'session_id': 'owned-review-session',
            'actor_id': 'owned-fixture-independent', 'role': 'branch-reviewer',
            'run_id': 'bounded-fixture', 'project_dir': str(self.repo),
            'package_hash': package['package_hash'], 'perspective': 'architecture'}
        self.cli('host', 'attach', '--file', str(self.request(reviewer)),
                 '--loaded-release', str(self.request(release)))

    def git(self, *args):
        return subprocess.check_output(['git', *args], cwd=self.repo,
                                       text=True, encoding='utf-8').strip()

    def request(self, value):
        self.root.mkdir(parents=True, exist_ok=True)
        self.serial += 1
        path = self.root / ('request-%03d.json' % self.serial)
        path.write_text(json.dumps(value, ensure_ascii=False))
        return path

    def cli(self, *args, root=True):
        self.serial += 1
        command = [sys.executable, '-B', str(ENTRY), *args]
        if root:
            command += ['--root', str(self.root), '--operation-id', 'fixture-op-%03d' % self.serial]
        p = subprocess.run(command, cwd=self.repo, capture_output=True, text=True,
                           encoding='utf-8', timeout=30,
                           env={**os.environ, 'PYTHONDONTWRITEBYTECODE': '1'})
        if p.returncode:
            raise RuntimeError('Owned fixture setup command failed: ' + repr(args) + '\n' + p.stdout + p.stderr)
        return json.loads(p.stdout)

    def state(self, binding=None):
        return read_context_state(self.root, run_id='bounded-fixture', binding_id=binding)

    def run(self):
        return self.state()['data']['runs']['bounded-fixture']

    def prepare(self, *, style='host', ids=None, stage='review'):
        if style == 'host':
            state = self.state('reviewer')
            binding = validate_binding(state['data'], 'reviewer', 1)
            envelope = host_brief(state['data'], binding)
            ids = [item['id'] for item in envelope['work_items']]
        else:
            from workflow_lib.briefs import assemble_brief
            state = self.state()
            run = state['data']['runs']['bounded-fixture']
            ids = self.ids if ids is None else ids
            envelope = assemble_brief(run, run.get('context', {}), run['plan']['stage'], ids, 40000)
        run = state['data']['runs']['bounded-fixture']
        return prepare_context(self.root, run, envelope, ids, stage=stage,
                               state=state, max_bytes=40000)


class HookRefTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='owned-hook-ref-')
        self.addCleanup(self.temp.cleanup)
        self.counter = 0

    def project(self, **kw):
        self.counter += 1
        return _Project(Path(self.temp.name) / str(self.counter), **kw)

    def allow(self, response):
        if response['status'] != 'allow' and response.get('reason_code') != 'HOOK_OUTPUT_OVERFLOW':
            raise RuntimeError('Unexpected hook refusal, not assertion RED: '+json.dumps(response))
        # The expected baseline overflow still MUST fail this assertion.
        self.assertEqual(response['status'], 'allow', response)
        self.assertLessEqual(len(canonical(response)), 8192)
        if 'output_bytes' in response:
            self.assertEqual(response['output_bytes'], len(canonical(response)))

    def references(self, project, wire, artifact_id, expected_ids):
        full = inspect_context_artifact(project.root, artifact_id)
        self.assertEqual(wire.get('control_projection_version'), 1)
        bodies = full.get('work_items', [])
        self.assertEqual([row['id'] for row in bodies], expected_ids)
        self.assertEqual(wire['work_item_count'], len(bodies))
        self.assertEqual(wire['work_items'], [
            {'id': row['id'], 'binding_hash': digest(row)} for row in bodies])
        contracts = full.get('implementation_contracts')
        if contracts is not None:
            projected = wire['implementation_contracts']
            self.assertEqual(projected['required'], contracts['required'])
            self.assertEqual(projected['binding'], contracts['binding'])
            self.assertEqual(projected['count'], len(contracts['records']))
            self.assertEqual(projected['records'], [
                {'id': 'item:' + row['scope']['item_id'], 'contract_hash': row['contract_hash']}
                for row in contracts['records']])
            for row in contracts['records']:
                if 'target_ids' in row['behaviors'][0]:
                    self.assertEqual(row['behaviors'][0]['target_ids'], project.target_ids)
                else:
                    self.assertEqual(full['work_items'][0]['verification_target_ids'], project.target_ids)
                self.assertTrue(row['behaviors'][0]['text'].startswith('Full bodies must survive'))
        removed = {'work_items', 'implementation_contracts', 'task_view', 'budget',
                   'units', 'content', 'stdout', 'stderr'}
        for key, value in full.items():
            if key not in removed:
                self.assertEqual(wire[key], value, key)
        encoded = canonical(wire).decode()
        for target in project.target_ids:
            self.assertNotIn(target, encoded)
        return full

    def response(self, project, **kw):
        p = project.prepare(**kw)
        try:
            response = _prepared_response(project.root, p)
            if response['status'] != 'allow':
                refs = response.get('details', {}).get('artifact_refs', [])
                if refs:
                    full = inspect_context_artifact(project.root, refs[0]['artifact_id'])
                    DIAGNOSTICS.append({'case': self.id(), 'reason': response['reason_code'],
                        'target_count': len(project.target_ids),
                        'target_lengths': sorted(set(map(len, project.target_ids))),
                        'full_result_bytes': len(canonical(full)),
                        'control_bytes': len(canonical({k:v for k,v in full.items() if k not in
                            {'task_view','budget','units','content','stdout','stderr'}}))})
            return response
        finally:
            p.release()

    def test_review(self):
        # Removing reference projection reproduces an assertion failure at the
        # actual worker/parent boundary; no successful hook is mocked.
        long = self.project()
        self.assertEqual(len(long.target_ids), 13)
        self.assertEqual(set(map(len, long.target_ids)), {95})
        token = copy.deepcopy(long.run()['active_attempt'])
        with self.subTest(case='live-long-review'):
            response = self.response(long)
            self.allow(response)
            self.references(long, response['result'], response['result']['full_result_artifact_id'], ['W1'])
        self.assertEqual(long.run()['active_attempt'], token)
        with self.subTest(case='small-bodies-still-referenced'):
            small = self.project(targets=1)
            response = self.response(small)
            self.allow(response)
            self.references(small, response['result'], response['result']['full_result_artifact_id'], ['W1'])
        with self.subTest(case='empty-records-pending-decision'):
            empty = self.project(targets=1, active=False, contracts=False, pending=True)
            response = self.response(empty)
            self.allow(response)
            full = self.references(empty, response['result'], response['result']['full_result_artifact_id'], [])
            self.assertEqual(full['implementation_contracts']['records'], [])
            self.assertEqual(response['result']['clarifications']['records'][0]['status'], 'pending')
            self.assertEqual(response['result']['clarifications']['binding'], full['clarifications']['binding'])
        with self.subTest(case='multiple-items-and-contracts'):
            many = self.project(items=2)
            response = self.response(many, style='run')
            self.allow(response)
            self.references(many, response['result'], response['result']['full_result_artifact_id'], ['W1', 'W2'])
        with self.subTest(case='decision-only-overflow-stays-blocked'):
            decision = self.project(targets=1, active=False, large_decision=True)
            response = self.response(decision)
            self.assertEqual((response['status'], response['reason_code']), ('block', 'HOOK_OUTPUT_OVERFLOW'))
        self.assertFalse(long.run().get('effects'))
        self.assertFalse(long.run().get('model_receipts'))

    def test_integrity(self):
        # Removing artifact/hash/scope checks must admit one of these corrupt
        # IPC replies and fail an assertion. The real parent/inspector runs.
        f = self.project(targets=1,items=2)
        p = f.prepare(style='run')
        self.addCleanup(p.release)
        full = compose_prepared(p.payload)
        original_ref = store_context_artifact(f.root, full, {'owned-fixture': 'wire'})
        control = {k:copy.deepcopy(v) for k,v in full.items() if k not in
                   {'task_view','budget','units','content','stdout','stderr'}}
        contract = full['implementation_contracts']['records'][0]
        control.update(control_projection_version=1, work_item_count=2,
            work_items=[{'id':'W1', 'binding_hash':digest(full['work_items'][0])},
                        {'id':'W2', 'binding_hash':digest(full['work_items'][1])}])
        control['implementation_contracts'] = {'required':True,
            'binding':full['implementation_contracts']['binding'], 'count':2,
            'records':[{'id':'item:W1','contract_hash':contract['contract_hash']},
                       {'id':'item:W2','contract_hash':full['implementation_contracts']['records'][1]['contract_hash']}]}
        good = {'status':'allow','reason_code':'HOOK_COMPLETE',
            'result':{**control,'full_result_artifact_id':original_ref['artifact_id']},
            'source_hashes':full['task_view']['source_hashes'],
            'configuration_hash':digest(p.payload['policy']), 'artifact_refs':[original_ref]}
        worker = f.root / 'adversarial-ipc-worker.py'
        def receive(reply):
            worker.write_text('import json,sys\nsys.stdin.readline()\nprint('+repr(json.dumps(reply))+')\n')
            with patch('workflow_lib.lifecycle_hooks.WORKER_PATH', worker):
                return _prepared_response(f.root, p)
        with self.subTest(case='valid-reference-is-accepted'):
            response = receive(good)
            self.allow(response)
            self.references(f, response['result'], response['result']['full_result_artifact_id'], ['W1','W2'])
        for label in ('item-id','item-hash','item-count','item-order','contract-id','contract-hash','contract-order',
                      'contract-count','contract-binding','unknown-projection-version',
                      'foreign-artifact','foreign-package','missing-artifact','invalid-artifact-id','corrupt-artifact'):
            reply = copy.deepcopy(good)
            r = reply['result']
            if label == 'item-id': r['work_items'][0]['id'] = 'FOREIGN'
            elif label == 'item-hash': r['work_items'][0]['binding_hash'] = '0'*64
            elif label == 'item-count': r['work_item_count'] = 3
            elif label == 'item-order': r['work_items'].reverse()
            elif label == 'contract-id': r['implementation_contracts']['records'][0]['id'] = 'item:OTHER'
            elif label == 'contract-hash': r['implementation_contracts']['records'][0]['contract_hash'] = '0'*64
            elif label == 'contract-count': r['implementation_contracts']['count'] = 0
            elif label == 'contract-order': r['implementation_contracts']['records'].reverse()
            elif label == 'contract-binding': r['implementation_contracts']['binding'] = '0'*64
            elif label == 'unknown-projection-version': r['control_projection_version'] = 99
            elif label in {'foreign-artifact','foreign-package'}:
                other = copy.deepcopy(full)
                if label == 'foreign-artifact': other['work_items'][0]['id'] = 'OTHER'
                else: other['package_hash'] = 'f'*64
                ref = store_context_artifact(f.root, other, {'owned-fixture':label})
                r['full_result_artifact_id'] = ref['artifact_id'];reply['artifact_refs'] = [ref]
            elif label == 'missing-artifact': r['full_result_artifact_id'] = 'f'*64
            elif label == 'invalid-artifact-id': r['full_result_artifact_id'] = '../outside'
            elif label == 'corrupt-artifact':
                ref = store_context_artifact(f.root, full, {'owned-fixture':label})
                Path(ref['artifact_ref']).write_text('{}')
                r['full_result_artifact_id'] = ref['artifact_id'];reply['artifact_refs'] = [ref]
            with self.subTest(case=label):
                with self.assertRaises(WorkflowError): receive(reply)
        spec_md = f.repo / 'docs/spec.md'
        raw = spec_md.read_bytes()
        try:
            spec_md.write_bytes(raw+b'\nUnauthorized drift\n')
            with self.assertRaises(WorkflowError): receive(good)
        finally:
            spec_md.write_bytes(raw)
        self.assertFalse(f.run().get('effects'))

    def test_consumers(self):
        # If any consumer treats reference rows as full bodies, it either loses
        # the long target/intent text or misses its exact checkpoint scope.
        f = self.project()
        from workflow_lib.context_checkpoints import checkpoint_read, apply_context_delta
        from workflow_lib.native_runtime import invocation_context
        from workflow_lib.interactive_routing import prepare_delegation
        from commands.host import dispatch as host_command
        state = f.state('reviewer')
        binding = validate_binding(state['data'], 'reviewer', 1)
        run = state['data']['runs']['bounded-fixture']
        scope = {'consumer_id':'fixture-consumer','run_id':'bounded-fixture',
            'binding_id':'reviewer','session_id':'owned-review-session','revision':1,
            'stage':'review','role':'branch-reviewer','task_ids':['W1']}
        consumers = {
            'prepared-context': lambda: self.full_prepared(f),
            'host-brief': lambda: host_brief(state['data'], binding, control_root=f.root,
                max_bytes=40000, stage_override='review', authoritative_state=state),
            'host-cli-brief': lambda: host_command(SimpleNamespace(host_command='brief',
                root=str(f.root),binding_id='reviewer',revision=1,max_bytes=40000,
                representation='markdown',output_mode='full',consumer_id='fixture-cli',
                since_checkpoint=None,full_context=False)),
        }
        module_spec = importlib.util.spec_from_file_location('owned_hook_fixture_cli', ENTRY)
        module = importlib.util.module_from_spec(module_spec)
        module_spec.loader.exec_module(module)
        consumers['run-brief'] = lambda: module._run_brief(run, ['W1'],40000,root=f.root,state=state)
        for label, consumer in consumers.items():
            with self.subTest(consumer=label):
                try: view = consumer()
                except WorkflowError as exc:
                    if exc.code == 'HOOK_OUTPUT_OVERFLOW':
                        raise AssertionError('Full-view hook overflow: '+str(exc)) from exc
                    raise
                self.assertIn('acceptance_criteria', view['work_items'][0])
                record = view['implementation_contracts']['records'][0]
                self.assertEqual(record['behaviors'][0]['target_ids'], f.target_ids)
                first = checkpoint_read(f.root,view,scope,full=True)
                delta = checkpoint_read(f.root,view,scope,since=first['checkpoint']['id'])
                rebuilt = apply_context_delta(first,delta)
                self.assertEqual(rebuilt['implementation_contracts'], first['implementation_contracts'])
                self.assertEqual(rebuilt['work_items'], first['work_items'])
                self.assertEqual(rebuilt['task_view'],first['task_view'])
                native = invocation_context(binding,'review',first,'Inspect the full intent.',40000)
                for target in f.target_ids: self.assertIn(target,native['prompt'])
                self.assertIn('Full bodies must survive',native['prompt'])
        with self.subTest(consumer='interactive-preparation-no-model'):
            task = {'schema_version':1,'task_id':'owned-delegation','run_id':'bounded-fixture',
                'stage':'implementation','actor_id':'owned-fixture-implementer','item_id':'W1',
                'kind':'implementation','scope':['fixture_cases.py'],'required_output':'Report scoped verification.',
                'complexity':'bounded','uncertainty':'resolved','consequence':'ordinary',
                'evidence_refs':['spec:'+f.spec_hash+'#R1'],'origin':'plan'}
            request = {'binding_id':'owner','revision':1,'invocation_id':'owned-delegation',
                'stage':'implementation','execution_path':'interactive-nonfork',
                'prompt':'Inspect original target context.','context_max_bytes':40000,'task':task}
            try: result = prepare_delegation(f.root, request)
            except WorkflowError as exc:
                if exc.code == 'HOOK_OUTPUT_OVERFLOW':
                    raise AssertionError('Delegation hook overflow: '+str(exc)) from exc
                raise
            self.assertFalse(result['dispatch'])
            for target in f.target_ids: self.assertIn(target,result['worker_input']['prompt'])
            self.assertIn('Full bodies must survive',result['worker_input']['prompt'])
        self.assertFalse(f.run().get('effects'))
        self.assertFalse(f.run().get('native_invocations'))
        self.assertFalse(f.run().get('model_receipts'))

    def full_prepared(self, f):
        state = f.state('reviewer')
        binding = validate_binding(state['data'], 'reviewer', 1)
        run = state['data']['runs']['bounded-fixture']
        envelope = host_brief(state['data'], binding)
        p = prepare_context(f.root,run,envelope,['W1'],stage='review',state=state,max_bytes=40000)
        return prepared_context(f.root,run,envelope,['W1'],stage='review',prepared=p,max_bytes=40000)

    def test_host_hook(self):
        # Keeping full bodies in the final host-event projection fails this
        # assertion even when the smaller lifecycle preview already fits.
        from workflow_lib.host_hook import evaluate
        for count in (1,13):
            with self.subTest(target_count=count):
                f = self.project(targets=count,host='claude',compact=True)
                token = copy.deepcopy(f.run()['active_attempt'])
                result = evaluate(f.repo,'owned-session','SessionStart')
                self.allow(result)
                wire = result['brief']
                self.assertIn('artifact_ref',wire)
                self.references(f,wire,wire['artifact_ref']['artifact_id'],['W1'])
                payload = {'hook_event_name':'SessionStart','cwd':str(f.repo),'session_id':'owned-session'}
                p = subprocess.run([sys.executable,'-B',str(PACKAGE/'adapters/claude-code/hook.py')],
                    input=json.dumps(payload),capture_output=True,text=True,timeout=15)
                self.assertEqual(p.returncode,0,p.stderr)
                output = json.loads(p.stdout)['hookSpecificOutput']['additionalContext']
                prefix = 'DevFlow resume: '
                self.assertTrue(output.startswith(prefix))
                brief = json.loads(output[len(prefix):])
                self.assertLessEqual(len(canonical(brief)),8192)
                self.references(f,brief,brief['artifact_ref']['artifact_id'],['W1'])
                self.assertEqual(f.run()['active_attempt'],token)
                self.assertFalse(f.run().get('model_receipts'))


class _Report(unittest.TextTestResult):
    def __init__(self,*args,**kw):
        super().__init__(*args,**kw)
        self.rows = {}
    def key(self,test):
        return test.id().replace('__main__.','test_hook_body_refs.')
    def startTest(self,test):
        super().startTest(test)
        self.rows[self.key(test)]={'id':self.key(test),'outcome':'passed'}
    def mark(self,test,error):
        row=self.rows[self.key(test)]
        if issubclass(error[0],test.failureException):
            if row['outcome']!='error':row.update(outcome='failed',failure_phase='test-assertion')
        else:row.update(outcome='error',failure_phase='setup')
    def addFailure(self,test,error):
        self.mark(test,error);super().addFailure(test,error)
    def addError(self,test,error):
        self.mark(test,error);super().addError(test,error)
    def addSubTest(self,test,subtest,error):
        if error is not None:self.mark(test,error)
        super().addSubTest(test,subtest,error)


if __name__ == '__main__':
    suite=unittest.defaultTestLoader.loadTestsFromTestCase(HookRefTests)
    result=unittest.TextTestRunner(stream=sys.stderr,verbosity=2,resultclass=_Report).run(suite)
    if DIAGNOSTICS:print('HOOK_BOUNDARY_MEASUREMENTS '+json.dumps(DIAGNOSTICS),file=sys.stderr)
    print(json.dumps({'schema':'devflow-test-report-v2','tests':list(result.rows.values())}))
    raise SystemExit(0 if result.wasSuccessful() else 1)
