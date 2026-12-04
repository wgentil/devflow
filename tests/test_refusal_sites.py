"""AUT-9: every refusal site names its blockers and a runnable recovery.

The scan reads the helper and adapter sources, never the registry under test, so a refusal added later fails here
until it has a builder."""
import ast
import collections
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'skills/workflow/scripts'))
sys.path.insert(0, str(ROOT / 'tests'))
import run as devflow_run
from test_refusal_recovery import CTX, SAMPLES, RecoveryBase, assert_entry_parses
from workflow_lib import recovery
from workflow_lib.recovery import (BLOCKER_FIELDS, DECISIONS, INTERNAL_INVARIANTS, RECOVERY, attach, blocker_ids_for,
                                   recovery_for)
from workflow_lib.store import WorkflowError

SOURCES = (ROOT / 'skills/workflow/scripts', ROOT / 'adapters')
KINDS = {'command', 'human-decision', 'settings-change'}
# A code is the upper-case token a refusal is named by.
CODE = lambda node: (isinstance(node, ast.Constant) and isinstance(node.value, str) and node.value
                     and node.value.replace('_', '').isalnum() and node.value == node.value.upper())


def _name(func):
    return func.id if isinstance(func, ast.Name) else (func.attr if isinstance(func, ast.Attribute) else None)


BLOCKING = {'block', 'blocked'}


def _consts(expr):
    """Every upper-case string constant an expression can evaluate to directly (literal, conditional, .get default)."""
    if CODE(expr):
        return {expr.value}
    if isinstance(expr, ast.IfExp):
        return _consts(expr.body) | _consts(expr.orelse)
    if isinstance(expr, ast.Call) and _name(expr.func) == 'get' and len(expr.args) == 2:
        return _consts(expr.args[1])
    return set()


class _Scope:
    """The names a function binds to code constants, and its parameters (so a forwarded code is found at the callers)."""
    def __init__(self, fn):
        self.params = [a.arg for a in fn.args.args] if fn is not None else []
        self.assigned = collections.defaultdict(set)
        if fn is None:
            return
        defaults = dict(zip(self.params[len(self.params) - len(fn.args.defaults):], fn.args.defaults))
        for name, default in defaults.items():
            self.assigned[name] |= _consts(default)
        for node in ast.walk(fn):
            if isinstance(node, ast.Assign):
                for target in node.targets:
                    if isinstance(target, ast.Name):
                        self.assigned[target.id] |= _consts(node.value)

    def resolve(self, expr):
        """(codes, parameter name or None)."""
        codes = set(_consts(expr))
        names = [expr] if isinstance(expr, ast.Name) else [n for n in ast.walk(expr) if isinstance(n, ast.Name)] \
            if isinstance(expr, ast.IfExp) else []
        parameter = None
        for name in names:
            codes |= self.assigned.get(name.id, set())
            if name.id in self.params:
                parameter = name.id
        return codes, parameter


def _blocking_status(row):
    for key in ('status', 'kind'):
        value = row.get(key)
        if isinstance(value, ast.Constant) and value.value in BLOCKING:
            return True
        if isinstance(value, ast.IfExp) and any(isinstance(n, ast.Constant) and n.value in BLOCKING for n in ast.walk(value)):
            return True
    return False


def scan_refusal_codes():
    """code -> sites. WorkflowError('CODE'...) and codes bound to a name first, wrapper functions (to any depth) that forward
    a code parameter, NativeError kinds, blocking decisions (status block or blocked, kind blocked, conditional statuses)
    with a literal or name-bound reason_code, and run_preflight.PROBLEM_CODES."""
    files = sorted(p for base in SOURCES for p in base.rglob('*.py'))
    trees = {p: ast.parse(p.read_text(encoding='utf-8')) for p in files}
    functions = {}
    for path, tree in trees.items():
        parents = {}
        for node in ast.walk(tree):
            for child in ast.iter_child_nodes(node):
                parents[child] = node
        functions[path] = parents
    codes = collections.defaultdict(set)
    wrappers = collections.defaultdict(set)   # function name -> {(index, parameter)}

    def enclosing(path, node):
        parents = functions[path]
        while node in parents:
            node = parents[node]
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                return node
        return None

    scopes = {}

    def sites(path):
        for node in ast.walk(trees[path]):
            fn = enclosing(path, node)
            if id(fn) not in scopes:
                scopes[id(fn)] = _Scope(fn)
            yield node, fn, scopes[id(fn)], f'{path.name}:{getattr(node, "lineno", 0)}'

    def code_expressions(node):
        if isinstance(node, ast.Call):
            name = _name(node.func)
            if name == 'WorkflowError' and node.args:
                yield node.args[0]
            if name == '_decision' and len(node.args) > 1 and isinstance(node.args[0], ast.Constant) \
                    and node.args[0].value in BLOCKING:
                yield node.args[1]
        if isinstance(node, ast.Dict):
            row = {k.value: v for k, v in zip(node.keys, node.values) if isinstance(k, ast.Constant)}
            if _blocking_status(row) and 'reason_code' in row:
                yield row['reason_code']

    changed = True
    cache = {path: list(sites(path)) for path in trees}
    while changed:
        changed = False
        for path in trees:
            for node, fn, scope, site in cache[path]:
                for expr in code_expressions(node):
                    found, parameter = scope.resolve(expr)
                    for code in found:
                        codes[code].add(site)
                    if parameter is not None and fn is not None:
                        entry = (scope.params.index(parameter), parameter)
                        if entry not in wrappers[fn.name]:
                            wrappers[fn.name].add(entry)
                            changed = True
                if isinstance(node, ast.Call):
                    name = _name(node.func)
                    if name == 'NativeError' and node.args and isinstance(node.args[0], ast.Constant):
                        codes['NATIVE_' + node.args[0].value.upper().replace('-', '_')].add(site)
                    for index, parameter in list(wrappers.get(name, ())):
                        arguments = [node.args[index]] if len(node.args) > index else []
                        arguments += [k.value for k in node.keywords if k.arg == parameter]
                        for argument in arguments:
                            found, forwarded = scope.resolve(argument)
                            for code in found:
                                codes[code].add(site)
                            if forwarded is not None and fn is not None:
                                entry = (scope.params.index(forwarded), forwarded)
                                if entry not in wrappers[fn.name]:
                                    wrappers[fn.name].add(entry)
                                    changed = True
    for path, tree in trees.items():
        if path.name == 'native_models.py':  # error_kind() names the kinds NativeError is raised with
            for node in ast.walk(tree):
                if isinstance(node, ast.FunctionDef) and node.name == 'error_kind':
                    for pair in ast.walk(node):
                        if (isinstance(pair, ast.Tuple) and len(pair.elts) == 2 and isinstance(pair.elts[0], ast.Constant)
                                and isinstance(pair.elts[1], ast.Tuple)):
                            codes['NATIVE_' + pair.elts[0].value.upper().replace('-', '_')].add(f'{path.name}:{pair.lineno}')
    from workflow_lib import run_preflight
    for code in run_preflight.PROBLEM_CODES:
        codes[code].add('run_preflight.PROBLEM_CODES')
    return codes


LIMIT_CODES = sorted(code for code, details in SAMPLES.items() if 'limit' in details)


# A refusal of these codes comes from a command that lacks the argument; the fixture names such a command.
ARGV_FOR = {
    'OPERATION_ID_REQUIRED': ['enforcement', 'answer', '--root', '/control', '--input', 'answer.json', '--expected-version', '1'],
    'MAINTENANCE_IDENTITY_REQUIRED': ['state', 'compact', '--root', '/control', '--apply', '--plan-hash', 'h'],
    'CONTROL_ROOT_REQUIRED': ['enforcement', 'answer', '--input', 'answer.json', '--operation-id', 'o', '--expected-version', '1'],
}


def context_for(code, context):
    return {**context, 'argv': ARGV_FOR[code]} if code in ARGV_FOR and context.get('argv') else context


# Task 27g round 1: further details a refusal can carry, so every recovery branch is parsed (the declared-paths
# fallback, reached without a `build verify` argv, once printed `--phase <phase>`).
EXTRA_VARIANTS = {
    'TEST_INTEGRITY_BLOCKED': [{'item_id': 'W1', 'contract': 'declaration', 'declared': ['t.py'],
                                'undeclared': ['other.py'], 'missing': ['t.py']}],
}


def variants(code):
    """Details a refusal of this code can carry: none at all, the sample of its builder test, and any extra variants."""
    out = [{}]
    if code in SAMPLES:
        out.append(dict(SAMPLES[code]))
    out.extend(dict(extra) for extra in EXTRA_VARIANTS.get(code, ()))
    return out


class RefusalSiteTests(unittest.TestCase):
    def test_every_refusal_code_has_a_recovery_builder(self):
        codes = scan_refusal_codes()
        self.assertGreater(len(codes), 400, 'the scan found too few refusal sites; it no longer reads the sources')
        missing = sorted(set(codes) - set(RECOVERY))
        self.assertEqual(missing, [], f'{len(missing)} refusal codes have no RECOVERY builder')
        unfielded = sorted(set(codes) - set(BLOCKER_FIELDS))
        self.assertEqual(unfielded, [], f'{len(unfielded)} refusal codes have no BLOCKER_FIELDS entry')
        self.assertEqual(sorted(set(BLOCKER_FIELDS) - set(RECOVERY)), [])
        for code, fields in BLOCKER_FIELDS.items():
            self.assertIsInstance(fields, tuple, code)
            self.assertTrue(all(isinstance(f, str) and f for f in fields), code)

    def test_every_then_chain_changes_something(self):
        """A step that only reads, or that starts another run, never hands back to the refused command unchanged."""
        read_only = {('run', 'status'), ('run', 'inspect'), ('run', 'summary'), ('run', 'brief'), ('run', 'gate-status'),
                     ('run', 'preflight'), ('host', 'check'), ('host', 'status'), ('host', 'brief'), ('host', 'goal-status'),
                     ('host', 'profile-resolve'), ('review', 'status'), ('review', 'summary'), ('review', 'report'),
                     ('review', 'model-authorizations'), ('pr', 'inspect'), ('state', 'verify'), ('repair', 'status'),
                     ('setup', 'inspect'), ('setup', 'ground-check'), ('context-artifact', 'inspect'), ('version',)}
        for code in sorted(RECOVERY):
            for details in variants(code):
                context = context_for(code, CTX)
                for entry in recovery_for(code, details, context):
                    then, argv = entry.get('then'), entry.get('argv')
                    if entry['kind'] != 'command' or not isinstance(then, list) or then != context['argv']:
                        continue
                    head = tuple(argv[:2]) if len(argv) > 1 else tuple(argv)
                    self.assertNotIn(head, read_only, f'{code}: {head} only reads, then reruns the refused command')
                    self.assertFalse(argv[:2] == ['run', 'start'] or '--dry-run' in argv,
                                     f'{code}: a new run or a dry run reruns the refused command unchanged')
                    self.assertNotEqual(argv, context['argv'], code)

    def test_nothing_emitted_is_a_template_token_or_an_undeclared_placeholder(self):
        import re
        from workflow_lib.recovery import PLACEHOLDERS, TOKEN
        rich = {**CTX, 'project_dir': '/project', 'session': '/session', 'attempt_id': 'tok', 'task_id': 't1'}
        for code in sorted(RECOVERY):
            for context in (CTX, rich, {}):
                for details in variants(code):
                    for entry in recovery_for(code, details, context_for(code, context)):
                        if context:
                            assert_entry_parses(self, entry)
                        flat = json.dumps(entry)
                        self.assertNotRegex(flat, r'\$[A-Za-z_]', f'{code}: a $ template token reaches the output')
                        inputs = entry.get('inputs') or {}
                        for key in ('argv', 'then'):
                            row = entry.get(key)
                            for index, token in enumerate(row if isinstance(row, list) else []):
                                if not TOKEN.match(token) or token in PLACEHOLDERS:
                                    continue
                                flag = row[index - 1] if key == 'argv' and index else None
                                self.assertTrue(token in inputs or flag in inputs,
                                                f'{code}: {token} is not declared in inputs ({sorted(inputs)})')
        entry = recovery_for('PROJECT_REQUIRED', {}, rich)[0]
        self.assertEqual(entry['argv'][entry['argv'].index('--project-dir') + 1], '/project')
        entry = recovery_for('SESSION_EXISTS', {}, rich)[0]
        self.assertEqual(entry['argv'][entry['argv'].index('--session') + 1], '/session')

    def test_run_inspect_is_only_ever_the_last_entry_outside_the_invariants(self):
        for code in sorted(RECOVERY):
            if code in INTERNAL_INVARIANTS:
                continue
            for details in variants(code):
                heads = [e['kind'] == 'command' and e['argv'][:2] == ['run', 'inspect']
                         for e in recovery_for(code, details, CTX)]
                self.assertFalse(any(heads[:-1]), f'{code}: run inspect is not the trailing entry')
        for code in ('STORAGE_OBJECT_LIMIT', 'STORAGE_RECORD_LIMIT'):
            self.assertNotIn(code, INTERNAL_INVARIANTS)
            entries = recovery_for(code, {}, CTX)
            self.assertEqual(entries[0]['argv'][:3], ['state', 'gc', '--root'])
            self.assertNotIn('settings-change', [e['kind'] for e in entries])

    def test_blocker_fields_use_every_identifier_a_raise_site_names(self):
        keys = collections.defaultdict(set)
        for base in SOURCES:
            for path in base.rglob('*.py'):
                for node in ast.walk(ast.parse(path.read_text(encoding='utf-8'))):
                    if (isinstance(node, ast.Call) and _name(node.func) == 'WorkflowError' and len(node.args) >= 3
                            and CODE(node.args[0]) and isinstance(node.args[2], ast.Dict)):
                        keys[node.args[0].value] |= {k.value for k in node.args[2].keys if isinstance(k, ast.Constant)}
        identifying = lambda key: (key.endswith(('_id', '_ids', '_hash')) or
                                   key in {'path', 'paths', 'field', 'heading', 'names', 'sequence', 'host', 'repo', 'gate'})
        for code, named in sorted(keys.items()):
            missing = sorted(k for k in named if identifying(k)) and sorted(set(k for k in named if identifying(k))
                                                                           - set(BLOCKER_FIELDS.get(code, ())))
            self.assertEqual(missing, [], f'{code}: BLOCKER_FIELDS leaves out {missing}')

    def test_blocker_ids_name_the_run_the_context_carries(self):
        self.assertEqual(blocker_ids_for('RUN_NOT_FOUND', {}, {'run_id': 'r9'}), ['run:r9'])
        self.assertEqual(blocker_ids_for('RUN_NOT_FOUND', {}, {}), ['run:RUN_NOT_FOUND'])
        self.assertEqual(blocker_ids_for('DOCUMENT_APPROVAL_REQUIRED', {'repo_id': 'a', 'path': 'x.md'}),
                         ['repository:a', 'path:x.md'])

    def test_blocked_repair_decisions_carry_blockers_and_recovery(self):
        from workflow_lib.recovery import decorate_blocked
        for code in ('ATTEMPT_LIMIT', 'TIME_LIMIT', 'SPEND_LIMIT', 'REPAIR_DISABLED', 'HUMAN_DECISION', 'NO_PROGRESS',
                     'IMPLEMENTER_UNAVAILABLE', 'VERIFICATION_UNAVAILABLE', 'REPAIR_ALREADY_CLAIMED', 'ATTEMPT_SCOPE_MISMATCH',
                     'MODEL_UNAVAILABLE', 'ORCHESTRATION_RUN_REQUIRED', 'REPAIR_OR_BUDGET_BLOCKED', 'USER_PAUSED',
                     'EXTERNAL_FINDING_HUMAN_DECISION', 'MANUAL_VERIFICATION_REQUIRED', 'AWAITING_STAGE', 'ACTION_BLOCKED'):
            decision = decorate_blocked({'status': 'blocked', 'reason_code': code}, CTX)
            self.assertTrue(decision['blocker_ids'], code)
            self.assertEqual(decision['blockers'], decision['blocker_ids'])
            self.assertTrue(decision['recovery'], code)
            for entry in decision['recovery']:
                assert_entry_parses(self, entry)
        for code in ('ATTEMPT_LIMIT', 'TIME_LIMIT', 'SPEND_LIMIT'):
            kinds = [e['kind'] for e in decorate_blocked({'status': 'blocked', 'reason_code': code}, CTX)['recovery']]
            self.assertEqual(kinds[0], 'human-decision')
            self.assertNotIn('settings-change', kinds)
        free = decorate_blocked({'status': 'blocked', 'reason_code': 'CUSTOM_STOP'}, CTX)
        self.assertEqual(free['blocker_ids'], ['repair-stop:CUSTOM_STOP'])

    def test_attempt_limit_is_an_honest_human_stop(self):
        """A real ATTEMPT_LIMIT decision: the repair policy is frozen after the first claim, so no command here raises it."""
        import types
        from workflow_lib.repair import repair_decision
        run = {'id': 'run-1', 'status': 'active', 'actors': {'implementer': 'worker-1'},
               'repair_policy': {'enabled': True, 'max_attempts': 1, 'max_elapsed_ms': 100000, 'max_estimated_cost': 10,
                                 'no_progress_window': 2},
               'repair_cycles': [{'status': 'recorded', 'estimated_cost': 1}], 'plan': {'work_items': []}, 'items': {},
               'required_hardening_gates': ['security'], 'hardening_config_hash': 'cfg',
               'hardening_proofs': {'security': {'passed': False, 'failure': 'GATE_FINDINGS', 'config_hash': 'cfg'}},
               'unresolved_findings': []}
        argv = ['repair', 'next', '--root', '/control', '--run-id', 'run-1', '--operation-id', 'o2']
        parsed = types.SimpleNamespace(root='/control', run_id='run-1', binding_id=None, revision=None)
        decision = devflow_run._decorate_blocked(repair_decision(run, 1000), parsed, argv)
        self.assertEqual((decision['status'], decision['reason_code']), ('blocked', 'ATTEMPT_LIMIT'))
        self.assertTrue(decision['blocker_ids'])
        entries = decision['recovery']
        self.assertEqual((entries[0]['kind'], entries[0]['decision']), ('human-decision', 'repair-limit-reached'))
        self.assertIsNone(entries[0].get('then'))
        self.assertIn('frozen', entries[0]['note'])
        for entry in entries:
            assert_entry_parses(self, entry)
            self.assertNotEqual(entry['argv'][:2], ['run', 'approve'], 'no approval path raises a repair limit')
            if entry['argv'][:2] == ['repair', 'configure']:
                self.assertEqual(entry['argv'][entry['argv'].index('--run-id') + 1], '<new-run-id>')
            self.assertNotEqual(entry['argv'][:2], ['repair', 'next'])
        heads = [entry['argv'][:2] for entry in entries]
        self.assertIn(['run', 'start'], heads)
        self.assertIn(['repair', 'configure'], heads)
        self.assertNotIn('settings-change', [entry['kind'] for entry in entries])
        self.assertIn('repair-limit-reached', DECISIONS)

    def test_the_catalog_stays_pure_data(self):
        for module in (recovery, __import__('workflow_lib.recovery_catalog', fromlist=['x'])):
            source = Path(module.__file__).read_text(encoding='utf-8')
            for forbidden in ('subprocess', 'settings_for', 'load_project_settings', 'project_settings_at', 'read_state'):
                self.assertNotIn(forbidden, source, module.__name__)

    def test_codes_without_a_raise_site_are_not_invented(self):
        codes = scan_refusal_codes()
        extra = sorted(set(INTERNAL_INVARIANTS) - set(codes))
        self.assertEqual(extra, [], 'INTERNAL_INVARIANTS names a code no source raises')

    def test_every_recovery_command_parses(self):
        parser = devflow_run.build_parser()
        for code in sorted(RECOVERY):
            for context in (CTX, {}):
                for details in variants(code):
                    entries = recovery_for(code, details, context_for(code, context))
                    if context is not CTX:  # a placeholder cannot stand for an integer argument: only the fixture parses
                        self.assertTrue(entries, f'{code} returns no recovery without context')
                        continue
                    self.assertTrue(entries, f'{code} returns no recovery for {sorted(details)}')
                    self.assertLessEqual(len(entries), recovery.MAX_ENTRIES, code)
                    for entry in entries:
                        self.assertIn(entry['kind'], KINDS, code)
                        assert_entry_parses(self, entry)
                        self.assertTrue(recovery.render([entry]), code)
                        if entry['kind'] == 'command':
                            self.assertEqual(entry['cli'], 'devflow', code)
                            self.assertIsInstance(entry['inputs'], dict, code)
                    attached = attach(code, details, context)
                    self.assertTrue(attached.get('blocker_ids'), code)
                    self.assertTrue(all(isinstance(b, str) and b for b in attached['blocker_ids']), code)
                    self.assertTrue(attached.get('recovery'), code)
        self.assertTrue(parser)

    def test_no_recovery_loops_back_to_the_refused_command(self):
        """A rerun of the refused command is only a recovery when an input it names has changed (inputs is non-empty)."""
        for code in sorted(RECOVERY):
            for details in variants(code):
                for entry in recovery_for(code, details, context_for(code, CTX)):
                    if entry['kind'] == 'command' and entry['argv'] == context_for(code, CTX)['argv']:
                        self.assertTrue(entry['inputs'], f'{code}: reruns the refused command unchanged')
                    if entry['kind'] in {'human-decision', 'settings-change'} and entry.get('decision') != 'repair-limit-reached':
                        then = entry.get('then')  # a repair limit is a stop: nothing can be rerun, the note names both paths
                        self.assertTrue(then, f'{code}: a {entry["kind"]} entry names no command to run after it')
                    if entry['kind'] == 'human-decision':
                        self.assertNotEqual(entry['argv'], CTX['argv'], code)

    def test_recovery_is_never_only_run_inspect(self):
        for code in sorted(RECOVERY):
            if code in INTERNAL_INVARIANTS:
                continue
            for details in variants(code):
                entries = recovery_for(code, details, CTX)
                specific = [e for e in entries if not (e['kind'] == 'command' and e['argv'][:2] == ['run', 'inspect'])]
                self.assertTrue(specific, f'{code} offers nothing but run inspect')

    def test_internal_invariants_name_the_state_check(self):
        for code in sorted(INTERNAL_INVARIANTS):
            entries = recovery_for(code, {}, CTX)
            self.assertTrue(entries, code)
            heads = [' '.join(e['argv'][:2]) for e in entries if e['kind'] == 'command']
            self.assertTrue(set(heads) & {'run inspect', 'state verify'}, f'{code}: {heads}')

    def test_hard_bound_refusals_never_offer_a_settings_change(self):
        for code in LIMIT_CODES:
            for context in (CTX, {}):
                details = {**SAMPLES[code], 'source': 'hard-bound', 'hard_max': 1}
                entries = recovery_for(code, details, context)
                self.assertTrue(entries, code)
                self.assertNotIn('settings-change', [e['kind'] for e in entries], code)
                for entry in entries:
                    assert_entry_parses(self, entry)
        # A value above the registered hard maximum is a hard bound whatever the refusal says about its source.
        over = recovery_for('CONTEXT_BUDGET_EXCEEDED', {**SAMPLES['CONTEXT_BUDGET_EXCEEDED'], 'required_bytes': 10 ** 9}, CTX)
        self.assertNotIn('settings-change', [e['kind'] for e in over])

    def test_human_decision_entries_use_known_decisions(self):
        """DECISIONS is the only registry of decision kinds: builders, the approval kinds and the release entries use it."""
        seen = set()
        for code in sorted(RECOVERY):
            for details in variants(code):
                for entry in recovery_for(code, details, CTX):
                    if entry['kind'] == 'human-decision':
                        seen.add(entry['decision'])
                        self.assertIn(entry['decision'], DECISIONS, code)
        for decision in recovery.APPROVAL_DECISIONS.values():
            self.assertIn(decision, DECISIONS)
        literals = set()
        for base in SOURCES:
            for path in base.rglob('*.py'):
                for node in ast.walk(ast.parse(path.read_text(encoding='utf-8'))):
                    if (isinstance(node, ast.Call) and _name(node.func) == 'human' and node.args
                            and isinstance(node.args[0], ast.Constant)):
                        literals.add(node.args[0].value)
        self.assertEqual(sorted(literals - DECISIONS), [], 'human() is called with a decision the registry does not know')
        self.assertTrue({'reviewer-authorization', 'specification-approval', 'protected-change-approval'} <= seen)
        self.assertIn('document-approval', DECISIONS)

    def test_human_decisions_that_a_person_must_make_name_their_follow_up(self):
        for code in ('SPEC_NOT_APPROVED', 'PROTECTED_CHANGE_BLOCKED', 'REVIEW_AUTHORIZATION_BLOCKED',
                     'DOCUMENT_APPROVAL_REQUIRED', 'TEST_CHANGE_NOT_APPROVED'):
            humans = [e for e in recovery_for(code, {}, CTX) if e['kind'] == 'human-decision']
            self.assertTrue(humans, code)
            for entry in humans:
                self.assertTrue(entry.get('then'), (code, entry))

    def test_blocker_ids_are_derived_from_blocker_fields(self):
        self.assertEqual(BLOCKER_FIELDS['GATE_RUNNER_CHANGED'], ('gate_ids',))
        self.assertEqual(BLOCKER_FIELDS['PROTECTED_CHANGE_BLOCKED'][:2], ('changed_paths', 'observation_hash'))
        # AL2/AL4: an integrity refusal that names its own gate carries blocker_ids, which win (see below).
        # Round 4 (review N1, AP8): the lineage refusals also name their paths and attempt.
        self.assertEqual(BLOCKER_FIELDS['TEST_INTEGRITY_BLOCKED'], ('field', 'item_id', 'blocker_ids', 'paths', 'attempt_id'))
        self.assertEqual(blocker_ids_for('GATE_RUNNER_CHANGED', {'gate_ids': ['b', 'a']}), ['gate-runner:a', 'gate-runner:b'])
        self.assertEqual(blocker_ids_for('GATE_RUNNER_CHANGED', {'gate_ids': []}), ['gate-runner:GATE_RUNNER_CHANGED'])
        ids = blocker_ids_for('PROTECTED_CHANGE_BLOCKED', {'changed_paths': ['a.py', 'b.py'], 'observation_hash': 'f' * 64})
        self.assertEqual(ids[:2], ['protected-path:a.py', 'protected-path:b.py'])
        self.assertEqual(ids[2], 'observation:' + 'f' * 12)
        self.assertEqual(blocker_ids_for('TEST_INTEGRITY_BLOCKED', {'field': 'target_outcomes', 'item_id': 'W1'}),
                         ['proof-field:target_outcomes', 'item:W1'])
        self.assertEqual(blocker_ids_for('TEST_INTEGRITY_BLOCKED', {}, {'item_id': 'W2'}), ['item:W2'])
        self.assertEqual(blocker_ids_for('RUN_NOT_FOUND', {}), ['run:RUN_NOT_FOUND'])
        # The refusal's own blocker IDs win, and the legacy limit and approval derivations still apply.
        self.assertEqual(blocker_ids_for('ACTION_BLOCKED', {'blocker_ids': ['q1']}), ['q1'])
        self.assertEqual(blocker_ids_for('LIMIT_ABOVE_HARD_BOUND', {'limit': 'x.y'}), ['limit:x.y'])

    def test_gate_runner_changed_names_one_blocker_per_gate(self):
        attached = attach('GATE_RUNNER_CHANGED', {'gate_ids': ['b', 'a'], 'run_id': 'run', 'state_version': 3}, CTX)
        self.assertEqual(attached['blocker_ids'], ['gate-runner:a', 'gate-runner:b'])
        self.assertEqual(attached['recovery'][0]['argv'][:2], ['harden', 'configure'])

    def test_preflight_gate_runner_hash_differs_reuses_the_run_configuration(self):
        entries = recovery_for('GATE_RUNNER_HASH_DIFFERS', {'gate_id': 'g'}, CTX)
        argv = entries[0]['argv']
        self.assertEqual(argv[:2], ['harden', 'configure'])
        self.assertEqual(argv[argv.index('--reuse-run-config') + 1], 'run')
        self.assertNotIn('--input', argv)
        self.assertIn('--actor-id', argv)
        assert_entry_parses(self, entries[0])
        unresolved = recovery_for('GATE_RUNNER_UNRESOLVED', {'gate_id': 'g'}, CTX)[0]['argv']
        self.assertIn('--input', unresolved)  # a gate that does not resolve has no runner to keep: it needs a new gate entry

    def test_actor_id_inputs_say_the_agents_own_id_is_right(self):
        for code in ('GATE_RUNNER_CHANGED', 'ACTOR_REQUIRED', 'TEST_EXTENSION_BLOCKED', 'VERIFICATION_DECLARATION_MISSING',
                     'GATE_RUNNER_HASH_DIFFERS', 'MAINTENANCE_IDENTITY_REQUIRED'):
            details = SAMPLES.get(code, {'run_id': 'run', 'gate_id': 'g', 'item_id': 'W1'})
            named = 0
            for entry in recovery_for(code, details, CTX):
                need = (entry.get('inputs') or {}).get('--actor-id')
                if need is not None:
                    named += 1
                    text = need['needs'].lower()
                    self.assertIn('your own', text, code)
                    self.assertNotIn('person who asked', text, code)
                    self.assertIn('do not ask', text, code)
            self.assertTrue(named, code)

    def test_native_unavailable_has_a_recovery(self):
        for kind in ('UNAVAILABLE', 'AUTH', 'QUOTA', 'RATE_LIMIT', 'CONTEXT', 'NETWORK', 'RETIRED'):
            entries = recovery_for('NATIVE_' + kind, {}, CTX)
            self.assertTrue(entries, kind)
            self.assertTrue([e for e in entries if e['kind'] == 'command'], kind)
        entry = recovery_for('NATIVE_UNAVAILABLE', {}, CTX)[0]
        self.assertEqual(entry['argv'][:2], ['host', 'model-discover'])
        self.assertIn('PATH', entry['note'])

    def test_action_blocked_builder_reproduces_the_policy_recovery(self):
        details = {'blocker_ids': ['contract:IMPLEMENTATION_CONTRACT_MISSING_OR_STALE', 'q1'],
                   'reason_codes': ['REQUIRED_EVIDENCE_MISSING']}
        built = recovery_for('ACTION_BLOCKED', details, CTX)
        self.assertEqual(built, recovery.action_recovery(details['blocker_ids'], details['reason_codes'], CTX))
        self.assertEqual(built[0]['argv'][:2], ['review', 'contract'])

    def test_harden_refuses_actor_id_outside_reuse_run_config(self):
        with tempfile.TemporaryDirectory() as temporary:
            document = Path(temporary) / 'input.json'
            document.write_text('{}', encoding='utf-8')
            control = Path(temporary) / 'control'
            for argv in (['harden', 'configure', '--root', str(control), '--input', str(document), '--actor-id', 'agent',
                          '--operation-id', 'a1'],
                         ['harden', 'gate', '--root', str(control), '--input', str(document), '--actor-id', 'agent',
                          '--operation-id', 'a2']):
                result = subprocess.run([sys.executable, '-B', str(ROOT / 'skills/workflow/scripts/run.py'), *argv],
                                        capture_output=True, text=True, encoding='utf-8', check=False)
                error = json.loads(result.stdout)
                self.assertEqual(error['error'], 'INVALID_ARGUMENTS', error)
                self.assertIn('--actor-id', error['message'])
                self.assertEqual(result.returncode, 2)
                self.assertTrue(error['blocker_ids'])
                first = error['recovery'][0]
                self.assertNotIn('--actor-id', first['argv'])
                self.assertIn('--actor-id', first['inputs'] if 'configure' in argv else json.dumps(first))
                assert_entry_parses(self, first)


class NamedRefusalSiteTests(RecoveryBase):
    """The named non-policy refusals raised from their real sites carry blocker IDs and the exact recovery."""

    def attached(self, error, **context):
        self.assertIsInstance(error, WorkflowError)
        # No item in the context: the blocker IDs come from what the raise site itself names.
        return attach(error.code, error.details, {'root': '/control', 'argv': CTX['argv'], **context})

    def test_named_non_policy_refusals_carry_blockers(self):
        from workflow_lib.test_integrity import verification_integrity_contract
        from workflow_lib.hardening import check_gate_runner
        from workflow_lib.protected_changes import validate_protected_changes
        from workflow_lib.limits import limit_error
        # TEST_INTEGRITY_BLOCKED: an item whose declared inputs differ from what was captured.
        with self.assertRaises(WorkflowError) as caught:
            verification_integrity_contract({'plan': {'spec_hash': 'h'}}, {'id': 'W1', 'verification_inputs': ['t.py'],
                                            'verification_target_ids': ['T1'], 'requirement_ids': ['R1']},
                                           {'other.py': 'a' * 64}, ['T1'], ['python3', 't.py'], 'json', {})
        attached = self.attached(caught.exception, run_id='run')
        self.assertEqual(attached['blocker_ids'], ['item:W1'])
        # Task 27g: the item declares its inputs, so the refusal names the difference and the first step verifies again
        # with exactly the declared paths; recording the undeclared file as an input (`build extend-tests`) comes second.
        self.assertEqual([e['argv'][:2] for e in attached['recovery']][:2], [['build', 'verify'], ['build', 'extend-tests']])
        self.assertEqual(caught.exception.details['contract'], 'declaration')
        self.assertEqual((caught.exception.details['undeclared'], caught.exception.details['missing']), (['other.py'], ['t.py']))
        # GATE_RUNNER_CHANGED: one blocker per gate.
        with self.assertRaises(WorkflowError) as caught:
            check_gate_runner([sys.executable], {'which': '/nowhere/tool', 'sha256': 'a' * 64}, gate_id='g1')
        attached = self.attached(caught.exception)
        self.assertEqual(attached['blocker_ids'], ['gate-runner:g1'])
        self.assertEqual(attached['recovery'][0]['argv'][:2], ['harden', 'configure'])
        # PROTECTED_CHANGE_BLOCKED: the changed paths and the observation hash.
        from workflow_lib.document_units import digest
        observation = {'changed_paths': ['a.py'], 'inventory_changed': False, 'before': {}, 'after': {'entries': {}}}
        observation['observation_hash'] = digest({k: v for k, v in observation.items() if k != 'observation_hash'})
        with self.assertRaises(WorkflowError) as caught:
            validate_protected_changes(observation, [], [])
        attached = self.attached(caught.exception)
        self.assertIn('protected-path:a.py', attached['blocker_ids'])
        self.assertIn('observation:' + observation['observation_hash'][:12], attached['blocker_ids'])
        self.assertEqual(attached['recovery'][0]['argv'][:2], ['enforcement', 'propose-protected-change'])
        self.assertEqual(attached['recovery'][-1]['kind'], 'human-decision')
        # HOOK_OUTPUT_OVERFLOW: the registered limit.
        overflow = limit_error('HOOK_OUTPUT_OVERFLOW', 'hook.wire_max_bytes', 9000,
                               {'value': 8192, 'source': 'hard-bound', 'setting': None}, '')
        attached = self.attached(overflow)
        self.assertEqual(attached['blocker_ids'], ['limit:hook.wire_max_bytes'])
        self.assertNotIn('settings-change', [e['kind'] for e in attached['recovery']])
        self.assertTrue(attached['recovery'])

    def test_locked_inputs_refusal_recovers_by_the_whole_test_change_sequence(self):
        from workflow_lib.test_integrity import verification_integrity_contract
        with self.assertRaises(WorkflowError) as caught:
            verification_integrity_contract({'plan': {'spec_hash': 'h'}}, {'id': 'W1', 'verification_inputs': ['t.py'],
                                            'verification_target_ids': ['T1'], 'requirement_ids': ['R1']},
                                           {'t.py': 'a' * 64}, ['T1'], ['python3', 't.py'], 'json', {})
        self.assertEqual(caught.exception.details, {'integrity': 'locked-inputs'})
        entries = recovery_for(caught.exception.code, caught.exception.details, CTX)
        self.assertEqual([' '.join(e['argv'][:3]) for e in entries],
                         ['build test-change list', 'build test-change propose', 'build test-change approve',
                          'build test-change apply'])
        self.assertEqual(entries[2]['decision'], 'protected-change-approval')
        for entry in entries:
            assert_entry_parses(self, entry)

    def test_missing_reviewer_authorization_recovery_is_human_decision(self):
        with tempfile.TemporaryDirectory() as temporary:
            project, control, state = self.fixture(temporary)
            from workflow_lib.store import transact
            transact(control, 0, 'fixture', {'kind': 'fixture', 'payload': state})
            document = Path(temporary) / 'authorization.json'
            document.write_text(json.dumps({'run_id': 'run', 'actor_id': 'agent-self'}), encoding='utf-8')
            result, error = self.command('review', 'authorize-model', '--root', str(control), '--run-id', 'run',
                                         '--input', str(document), '--operation-id', 'no-consent', '--expected-version', '1')
            self.assertEqual(error['error'], 'REVIEW_AUTHORIZATION_BLOCKED', error)
            self.assertEqual(result.returncode, 2)
            self.assertIn('run:run', error['blocker_ids'])
            first = error['recovery'][0]
            self.assertEqual(first['kind'], 'human-decision')
            self.assertEqual(first['decision'], 'reviewer-authorization')
            self.assertEqual(first['argv'][:2], ['review', 'authorize-model'])
            self.assertTrue(first['then'])
            assert_entry_parses(self, first)
        direct = recovery_for('REVIEW_AUTHORIZATION_BLOCKED', {}, CTX)
        self.assertEqual([(e['kind'], e['decision']) for e in direct], [('human-decision', 'reviewer-authorization')])


if __name__ == '__main__':
    unittest.main()
