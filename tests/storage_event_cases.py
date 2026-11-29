"""Pure reducer fixtures. Frozen streams were captured from owned temporary roots
in the existing journal/host/review tests; their paths are inert synthetic inputs.
No fixture contains a real project control root or requires those paths to exist.
"""


def basic_event_streams():
    yield [{'id':'maintenance-policy','kind':'maintenance.policy.recorded','payload':{
        'maintenance_policy_authorization':{'actor_id':'owner','operation_id':'maintenance-policy'},
        'maintenance_policy':{'schema_version':1,'post_terminal_compaction':False}}}]

    yield [{'id': 'note', 'kind': 'note', 'payload': {'unknown': {'bytes': 'é東京'}}},
           {'id': 'replace', 'kind': 'another-extension', 'payload': {'unknown': None}}]
    yield [{'id': 'register', 'kind': 'domain.host.init', 'payload': {'request': {
               'repo_id': 'app', 'location': '/owned/application'}}}]
    yield [{'id': 'run', 'kind': 'run.started', 'payload': {'run': {
               'id': 'run', 'status': 'active', 'items': {}, 'active_attempt': None}}},
           {'id': 'discard', 'kind': 'run.discarded', 'payload': {
               'run_id': 'run', 'reason': 'explicit discard', 'actor_id': 'human'}}]

    yield [{'id':'cache-seed','kind':'fixture','payload':{'context_projections':{'old':{'value':'retained'}}}},
           {'id':'cache-delta','kind':'context.resolution.recorded','payload':{'resolved_context':{},
            'resolved_context_source_hash':'source','context_projections_delta':{'new':{'value':'added'}}}}]
    seed = {'id': 'r', 'status': 'active', 'active_attempt': {'token': 't'},
            'verification_proofs': {'p': {'kind': 'iac-plan', 'token': 't', 'repo_id': 'app'}},
            'unresolved_findings': [{'id': 'park'}, {'id': 'resolve'}, {'id': 'waive'}],
            'reviews': {'branch': [{'verdict': 'request-changes'}]}}
    details = [
        ('authorization.recorded', {'run_id': 'r', 'authorization': {
            'id': 'a', 'attempt_id': 't', 'plan_proof_id': 'p', 'repo_id': 'app'}}),
        ('finding.parked', {'run_id': 'r', 'finding_id': 'park', 'ruling': {
            'actor_id': 'owner', 'why': 'later', 'cost_if_wrong': 'rework'}}),
        ('finding.resolved', {'run_id': 'r', 'finding_id': 'resolve', 'resolution': {
            'actor_id': 'owner', 'why': 'fixed', 'evidence_refs': ['proof']}}),
        ('finding.waived', {'run_id': 'r', 'finding_id': 'waive', 'authorization': {
            'approved': True, 'run_id': 'r', 'finding_id': 'waive', 'scope': 'explicit',
            'provenance': {'kind': 'user-message', 'ref': 'fixture:user-waiver'}}}),
        ('review.adjudicated', {'run_id': 'r', 'adjudication': {
            'id': 'd', 'role': 'branch', 'decision': 'return', 'actor_id': 'owner',
            'rationale': 'correct issue', 'cost_if_wrong': 'rework'}}),
        ('test.change.proposed', {'run_id': 'r', 'proposal': {'id': 'change', 'run_id': 'r', 'proposal_hash': 'h'}}),
        ('test.change.approved', {'run_id': 'r', 'proposal_id': 'change', 'approval': {'actor_id': 'owner', 'proposal_hash': 'h'}}),
        ('run.approval.recorded', {'run_id': 'r', 'approval': {
            'kind': 'limit-override', 'subject': {'run_id': 'r', 'limit': 'context.brief_max_bytes', 'value': 131072},
            'actor_id': 'owner', 'provenance': {'kind': 'user-message', 'ref': 'fixture:user-approval'}}}),
        ('run.limit.overridden', {'run_id': 'r', 'limit': 'context.brief_max_bytes', 'value': 131072}),
    ]
    yield [{'id': 'seed', 'kind': 'run.started', 'payload': {'run': seed}}] + [
        {'id': f'manual-{i}', 'kind': kind, 'payload': payload} for i, (kind, payload) in enumerate(details)]


def captured_event_streams():
    import gzip
    import json
    from pathlib import Path
    return json.loads(gzip.decompress((Path(__file__).parent /
        'fixtures/control-storage-events.json.gz').read_bytes()))


def supplemental_domain_streams():
    from copy import deepcopy
    from workflow_lib import store
    def pair(kind, data, request):
        return [{'id': 'seed', 'kind': 'fixture', 'payload': data},
                {'id': 'event', 'kind': kind, 'payload': {'request': request}}]
    yield pair('domain.enforcement.adopt', {'runs': {'r': {'id': 'r', 'state_version': 0,
        'status': 'active', 'active_attempt': None}}}, {'run_id': 'r', 'authorization': {
        'approved': True, 'actor_id': 'fixture-user', 'run_id': 'r', 'state_version': 0}})
    # Pure historical termination facts; no live process observation during replay.
    import hashlib
    confirmation={'approved':True,'actor_id':'fixture-user','worker_ref':'worker',
        'reason':'all workers/children stopped','provenance':{'kind':'user-message','ref':'fixture-stop'}}
    observation={'effect_id':'e','worker_ref':'worker','owner_pid':12345,'owner_absent':True,
        'lease_key':hashlib.sha256(b'r:e').hexdigest(),'basis':'os-owner-stopped','now_ms':20,
        'evidence_refs':['fixture-stop'],'confirmation':confirmation}
    yield pair('domain.host.native-reconcile',{'host_bindings':{'b':{'binding_id':'b','run_id':'r',
        'status':'active','revision':1,'role':'implementer','actor_id':'fixture-author'}},'runs':{'r':{
        'id':'r','effects':{'e':{'effect_id':'e','status':'uncertain','owner_pid':12345,'worker_ref':'worker',
            'claimed_at_ms':10,'history':[]}},'native_invocations':{}}}},
        {'binding_id':'b','revision':1,'invocation_id':'e','observation_id':'termination','observation':observation})
    abort_binding={'binding_id':'b','revision':1,'role':'branch-reviewer','run_id':'r','actor_id':'fixture-reviewer',
        'host':'codex','session_id':'fixture-session','package_hash':'p','status':'active'}
    from workflow_lib.effect_dispatch import binding_owner
    yield pair('domain.host.native-abort',{'host_bindings':{'b':abort_binding},'runs':{'r':{'id':'r','status':'active',
        'effects':{'e':{'effect_id':'e','status':'claimed','claimed_at_ms':10,'owner_pid':12345,'history':[],
            'owner_binding':binding_owner(abort_binding)}},'native_invocations':{}}}},
        {'binding_id':'b','revision':1,'invocation_id':'e','stage':'review','now_ms':20,'request_hash':'fixture-request',
            'review_request_hash':'fixture-review-request','operation_id':'fixture-abort'})
    # AUT-11: the re-pin only records the pin the command layer resolved, hashed and probed.
    repin_binding={'binding_id':'b','revision':1,'role':'implementer','run_id':'r','actor_id':'fixture-author',
        'host':'codex','session_id':'fixture-session','status':'active'}
    held={'path':'/fixture/bin/codex','sha256':'a'*64,'version':'1.0.0','host':'codex'}
    yield pair('domain.host.backend-repin',{'host_bindings':{'b':repin_binding},'runs':{'r':{'id':'r','status':'active',
        'model_receipts':{'earlier':{'backend':held}},'native_invocations':{}}}},
        {'binding_id':'b','revision':1,'host':'codex','path':'/fixture/bin/codex',
         'previous':{'version':'1.0.0','sha256':'a'*64},'current':{'version':'1.1.0','sha256':'b'*64},
         'identity':{'path':'/fixture/bin/codex','sha256':'b'*64,'version':'1.1.0'}})
    # AUT-11: a configure that asks to keep the proofs of unchanged gates; a proof recorded without gate_config_hash is cleared.
    gate = {'repo_id': 'r', 'command': ['check'], 'contract': {'kind': 'exit-status'},
            'runner': {'which': '/fixture/bin/check', 'sha256': 'c' * 64}}
    from workflow_lib.journal_domains import digest as gate_digest
    yield pair('domain.harden.configure', {'repositories': {'r': {'location': '/fixture/repo'}}, 'runs': {'r': {
        'id': 'r', 'status': 'active', 'plan': {'work_items': [{'id': 'w', 'repo_id': 'r'}]},
        'hardening_config': {'g': gate, 'h': gate}, 'hardening_config_hash': 'earlier',
        'hardening_proofs': {'g': {'passed': True, 'config_hash': 'earlier', 'gate_config_hash': gate_digest(gate)},
                             'h': {'passed': True, 'config_hash': 'earlier'}}}}},
        {'run_id': 'r', 'actor_id': 'fixture-user', 'retain_unchanged_proofs': True, 'gates': {'g': gate, 'h': gate}})
    yield pair('domain.enforcement.review-adopt', {'runs': {'r': {'id': 'r', 'state_version': 0,
        'status': 'active', 'active_attempt': None}}}, {'run_id': 'r', 'authorization': {
        'approved': True, 'actor_id': 'fixture-user', 'run_id': 'r', 'state_version': 0,
        'provenance': {'kind': 'user-message', 'ref': 'fixture-review-adoption'}}})
    yield pair('domain.improve.trace-enable', {'runs': {'r': {'id': 'r'}}},
               {'run_id': 'r', 'actor_id': 'owner'})
    yield pair('domain.stats.legacy-import', {}, {'record': {
        'legacy': True, 'source_hash': 'h', 'source_run_id': 'old'}})
    yield pair('domain.outbox.uncertain', {'outbox': {'o': {
        'status': 'dispatching', 'dispatch_token': 't'}}}, {'id': 'o', 'token': 't'})
    yield pair('domain.migrate.delivered', {'migration': {
        'increments': {'increments': [{'id': 'one', 'depends_on': [], 'criteria': []}]},
        'parity': [{'increment_id': 'one', 'verified': []}]}, 'runs': {'r': {
        'id': 'r', 'status': 'delivered', 'migration_increment_id': 'one',
        'delivery': {'manifest_hash': 'h'}}}}, {'run_id': 'r', 'increment_id': 'one'})
    package = {'role': 'pr', 'pr_id': 'pr', 'head_sha': 'head'}
    run = {'id': 'r', 'pending_pr': {'pr_id': 'pr', 'head_sha': 'head'},
           'review_packages': {'pkg': package}, 'reviews': {'pr': [{
           'review_id': 'review', 'package_hash': 'pkg', 'verdict': 'human-decision-required',
           'actor_id': 'reviewer', 'findings': [{'id': 'f', 'owner': 'owner',
           'options': [{'choice': 'reject', 'effect': 'reject'}]}]}]}}
    from workflow_lib.pr_reviews import record_pr_human_decision
    decision = record_pr_human_decision(run, 'pkg', 'owner', 'f', 'reject', 'explicit choice')
    yield pair('domain.pr.human-decision', {'runs': {'r': run}}, {'run_id': 'r', 'decision': decision})
    # AUT-8: a proposal filled by a shipped mapping carries reviewer_independence and rationale (additive keys).
    from test_review_authorizations import subject as review_subject
    from workflow_lib.review_authorizations import propose_authorization
    shipped_run = {**review_subject(), 'id': 'r'}
    proposal = propose_authorization(shipped_run, {'mapping': 'shipped', 'roles': ['item'], 'perspectives': ['code']},
        reviewer={'host': 'codex', 'provider': 'openai', 'model': 'gpt-6.1-sol', 'effort': 'high',
                  'profile': 'deep-reasoning', 'independence': 'same-model', 'rationale': 'Fixture: one listed model.'})
    yield pair('domain.enforcement.review-model-authorize', {'runs': {'r': shipped_run}}, {'run_id': 'r', 'record': {
        'proposal': proposal, 'confirmed_hash': proposal['proposal_hash'], 'actor_id': 'fixture-human',
        'provenance': {'kind': 'user-message', 'ref': 'fixture:shipped-mapping-consent'}}})
    found = set()
    for events in captured_event_streams():
        state = store._empty()
        for event in events:
            kind = event['kind']
            if kind == 'domain.host.attach' and 'legacy' not in found:
                data = deepcopy(state['data'])
                request = deepcopy(event['payload']['request'])
                data['host_bindings'] = {}
                data['runs'][request['run_id']].pop('host_owner_release', None)
                request['adopt_legacy'] = True
                yield pair('domain.host.legacy-adopt', data, request)
                found.add('legacy')
            store._apply_event(state, event)
            if kind == 'domain.host.model-receipt' and 'interrupt' not in found:
                data = deepcopy(state['data'])
                request = event['payload']['request']
                yield pair('domain.host.model-interrupt', data, {
                    'binding_id': request['binding_id'], 'revision': request['revision'],
                    'invocation': {'invocation_id': request['receipt']['invocation_id']},
                    'error_kind': 'network', 'retry_count': 0})
                found.add('interrupt')


def registered_domain_kinds():
    import ast
    from pathlib import Path
    base = Path(__file__).resolve().parents[1] / 'skills/workflow/scripts/workflow_lib'
    kinds = set()
    for filename, prefix in [('journal_domains.py', ''), ('hosts.py', 'domain.host.')]:
        for node in ast.walk(ast.parse((base / filename).read_text(encoding='utf-8'))):
            if isinstance(node, ast.Compare) and isinstance(node.left, ast.Name) and node.left.id == 'kind':
                for comparator in node.comparators:
                    kinds.update(prefix + value.value for value in ast.walk(comparator)
                                 if isinstance(value, ast.Constant) and isinstance(value.value, str))
    return kinds


def registered_core_kinds():
    import ast
    from pathlib import Path
    source=Path(__file__).resolve().parents[1]/'skills/workflow/scripts/workflow_lib/store.py'
    tree=ast.parse(source.read_text(encoding='utf-8'))
    function=next(node for node in tree.body if isinstance(node,ast.FunctionDef) and node.name=='_apply_event_body')
    kinds=set()
    for node in ast.walk(function):
        if isinstance(node,ast.Compare) and isinstance(node.left,ast.Name) and node.left.id=='kind':
            for comparator in node.comparators:
                kinds.update(value.value for value in ast.walk(comparator)
                    if isinstance(value,ast.Constant) and isinstance(value.value,str))
    return kinds
