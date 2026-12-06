"""AUT-9: every refusal names its blockers and its exact next step.

A recovery entry is one of
  {'kind': 'command', 'cli': 'devflow', 'argv': [...], 'inputs': {...}}
  {'kind': 'human-decision', 'decision': <name>, 'argv': [...]}   (the command that records the decision)
  {'kind': 'settings-change', 'file': 'docs/devflow-settings.json', 'key': 'limits.<name>', 'value': int|bool,
   'then': [...]}                                                  (the devflow command to re-run after the commit)
Entries may carry the extra keys ``inputs`` (human decisions), ``supply`` and ``note`` (prose).

Everything here is pure data. Nothing reads settings, a repository or the journal, and ``attach`` never raises, so
hook paths may call it: a hook never blocks because of settings.
"""
import hashlib
import json
import re
import shlex

MAX_ENTRIES = 8  # a large denial never pushes the helper's output past its I/O limit
GENERIC_TEXT = 'Supply current required evidence or resolve the reported policy/action error.'
SETTINGS_FILE = 'docs/devflow-settings.json'
DECISIONS = frozenset({'specification-approval', 'reviewer-authorization', 'external-finding-decision',
                       'waiver-provenance', 'waiver-independence', 'waiver-severity', 'protected-change-approval',
                       'limit-override-approval', 'amend-item-approval', 'delivery-approval',
                       'restore-release-files', 'release-refresh-approval', 'document-approval',
                       'protection-inventory-approval', 'effect-limits-approval', 'reviewer-question-answer',
                       'repair-limit-reached', 'gate-change-approval', 'effect-limits-extension-approval',
                       'red-evidence-decision', 'worker-stop-attestation', 'host-environment-decision'})
APPROVAL_DECISIONS = {'limit-override': 'limit-override-approval', 'amend-item': 'amend-item-approval',
                      'gate-change': 'gate-change-approval', 'red-evidence-decision': 'red-evidence-decision'}
ACTOR_NEEDS = ('your own actor id (the id this agent records for itself), for example the id this session '
               'already uses; do not ask a person for it')
PLACEHOLDERS = {'<root>': 'root', '<run-id>': 'run_id', '<item-id>': 'item_id', '<binding-id>': 'binding_id',
                '<revision>': 'revision'}


GLOBAL_OPTIONS = ('--binding-id', '--binding-revision')  # run.build_parser's options before the command, one value each


def strip_global_options(argv) -> list:
    """``argv`` (as strings) without the parser's leading global options, in the space (``--binding-id B``) or ``=``
    (``--binding-id=B``) form. Shared by recovery and the stop taxonomy (task 27e): a binding-prefixed command is matched
    on its command words, never on the binding's values."""
    tokens = [str(a) for a in argv or []]
    while tokens:
        if tokens[0] in GLOBAL_OPTIONS:
            tokens = tokens[2:]
        elif '=' in tokens[0] and tokens[0].split('=', 1)[0] in GLOBAL_OPTIONS:
            tokens = tokens[1:]
        else:
            break
    return tokens


def command(argv, inputs=None, **extra):
    return {'kind': 'command', 'cli': 'devflow', 'argv': [str(a) for a in argv], 'inputs': inputs or {}, **extra}


def human(decision, argv, **extra):
    return {'kind': 'human-decision', 'decision': decision, 'argv': [str(a) for a in argv], **extra}


def setting(key, value, then, **extra):
    return {'kind': 'settings-change', 'file': SETTINGS_FILE, 'key': key, 'value': value,
            'then': [str(a) for a in then], **extra}


class _Ctx:
    """The command context with a readable placeholder for every value the refused command did not carry."""
    def __init__(self, context):
        context = context if isinstance(context, dict) else {}
        self.argv = context.get('argv') if isinstance(context.get('argv'), list) else None
        self.n = context.get('state_version') if type(context.get('state_version')) is int else 1
        for field, token in (('root', '<root>'), ('run_id', '<run-id>'), ('item_id', None), ('binding_id', '<binding-id>'),
                             ('revision', '<revision>'), ('project_dir', '<project-dir>'),
                             ('attempt_id', '<attempt-id>'), ('session_id', '<session-id>'), ('session', '<session>'),
                             ('task_id', '<task-id>')):
            value = context.get(field)
            setattr(self, field, str(value) if value not in (None, '') else token)

    def scope(self, *tokens):
        return [t for t in tokens]

    def rerun(self):
        """The command that was refused, else the closest read-only command that shows the same state."""
        if self.argv:
            return [str(a) for a in self.argv]
        if self.binding_id != '<binding-id>':
            return ['host', 'brief', '--root', self.root, '--binding-id', self.binding_id, '--revision', self.revision]
        return ['run', 'status', '--root', self.root, '--run-id', self.run_id]

    def op(self, prefix, suffix=None):
        """An operation ID unique per blocker. Missing context makes the whole token a placeholder, never a fragment."""
        base = self.item_id or (self.run_id if not self.run_id.startswith('<') else None)
        if base is None:
            return '<operation-id>'
        parts = [prefix, base, str(self.n)]
        if suffix:
            clean = re.sub(r'[^A-Za-z0-9._:-]', '-', str(suffix))
            if clean != str(suffix) or len(clean) > 48:
                clean = clean[:40] + '-' + hashlib.sha256(str(suffix).encode('utf-8')).hexdigest()[:8]
            parts.append(clean)
        return ':'.join(parts)


def cap(entries, context=None, total=None):
    """At most MAX_ENTRIES entries; when some are dropped the last one counts them and names ``run inspect``."""
    if len(entries) <= MAX_ENTRIES:
        return entries
    ctx = _Ctx(context)
    dropped = (total if total is not None else len(entries)) - (MAX_ENTRIES - 1)
    return entries[:MAX_ENTRIES - 1] + [command(['run', 'inspect', '--root', ctx.root, '--run-id', ctx.run_id], {},
        note=f'{dropped} more blockers exist; see blocker_ids, resolve these first, then inspect the run for the rest.')]


def fill(entries, context):
    """Replace the placeholder tokens an entry was built with by the values of this command's context."""
    ctx = _Ctx(context)
    values = {token: getattr(ctx, field) for token, field in PLACEHOLDERS.items() if getattr(ctx, field)}

    def sub(text):
        if text in values:
            return values[text]
        return text
    out = []
    for entry in entries:
        copy = dict(entry)
        for key in ('argv', 'then'):
            if isinstance(copy.get(key), list):
                copy[key] = [sub(a) if isinstance(a, str) else a for a in copy[key]]
        if copy.get('then') == ['<rerun>']:  # a release explanation built without the command that was refused
            copy['then'] = ctx.rerun()
        out.append(copy)
    return out


def fill_text(text, context):
    """``fill`` for a rendered line: the placeholder tokens a message was rendered with, shell-quoted as ``render`` wrote them."""
    ctx = _Ctx(context)
    for token, field in PLACEHOLDERS.items():
        value = getattr(ctx, field)
        if value and value != token:
            text = text.replace(shlex.quote(token), shlex.quote(value))
    return text


# -- limits -------------------------------------------------------------------------------------------------------

def _limit_name(details, default=None):
    name = details.get('limit') if isinstance(details.get('limit'), str) else default
    return name


def _needed(details):
    for key in ('required_setting_bytes', 'required_bytes', 'measured', 'value'):
        if type(details.get(key)) is int and details[key] > 0:
            return details[key]
    return None


def _hard_max(details, name):
    if type(details.get('hard_max')) is int:
        return details['hard_max']
    from .limits import LIMITS  # the registry is static data
    limit = LIMITS.get(name)
    return limit.hard_max if limit else None


def _hard_bound(details, name, needed):
    hard = _hard_max(details, name)
    return details.get('source') == 'hard-bound' or hard is None or (needed is not None and needed > hard)


def _reduce(details, ctx, name):
    """No setting can raise a hard bound: the input has to get smaller, or retained data has to be released."""
    hard = _hard_max(details, name)
    return [command(ctx.rerun(), {'input': {'reduce_below_bytes_or_units': hard, 'limit': name,
                                            'why': 'the limit is at its hard bound; no setting raises it'}},
                    note='Make the input smaller and run this command again; `devflow state gc --dry-run` lists retained data to release.')]


def _limit_setting(default=None):
    def build(details, context):
        ctx = _Ctx(context)
        name = _limit_name(details, default)
        needed = _needed(details)
        if name is None or _hard_bound(details, name, needed):
            return _reduce(details, ctx, name or 'unknown')
        value = needed if needed is not None else (_hard_max(details, name) or 1)
        return [setting('limits.' + name, value, ctx.rerun())]
    return build


def _limit_override(details, context):
    ctx = _Ctx(context)
    name = _limit_name(details)
    needed = _needed(details)
    if name is None or _hard_bound(details, name, needed):
        return _reduce(details, ctx, name or 'unknown')
    approval = human('limit-override-approval',
                     ['run', 'approve', '--root', ctx.root, '--run-id', ctx.run_id, '--input', '<approval.json>'],
                     inputs={'--input': {'schema': 'human-approval', 'kind': 'limit-override',
                                         'subject': {'run_id': ctx.run_id, 'limit': name, 'value': needed},
                                         'needs': ['actor_id', "provenance {kind: 'user-message', ref}"]}})
    set_limit = ['run', 'set-limit', '--root', ctx.root, '--run-id', ctx.run_id, '--limit', name,
                 '--value', needed, '--operation-id', ctx.op('limit', name)]
    approval['then'] = [str(a) for a in set_limit]
    return [approval, command(set_limit, {}, then=ctx.rerun())]


def _native_timeout(details, context):
    """Task 27g CX2-F3: a native invocation that ran past review.invoke_timeout_seconds is a deadline, not a network
    failure. The person may approve a longer run-scoped limit (`run approve`, kind limit-override, then `run set-limit`),
    then the command runs again; a running worker left behind is reconciled first (`host model-reconcile`)."""
    ctx = _Ctx(context)
    words = [str(a) for a in ctx.argv] if ctx.argv else []
    if words[:2] != ['review', 'dispatch']:  # a discovery probe or another host call: its own deadline, not the review limit
        seconds = f" within {details['timeout_seconds']}s" if type(details.get('timeout_seconds')) is int else ' in time'
        return [command(ctx.rerun(), {'host-response': {'do': 'make sure the host answers: its service reachable, not overloaded'}},
                        note='The host did not answer' + seconds + '; run the command again once it '
                                              'responds (check that it can reach its service).')]
    name = 'review.invoke_timeout_seconds'
    from .limits import LIMITS
    limit = LIMITS[name]
    current = details['timeout_seconds'] if type(details.get('timeout_seconds')) is int and details['timeout_seconds'] > 0 else limit.default
    value = min(limit.hard_max, 2 * current)  # a concrete proposal; the person approves this value or names another
    approval = human('limit-override-approval',
                     ['run', 'approve', '--root', ctx.root, '--run-id', ctx.run_id, '--input', '<approval.json>'],
                     inputs={'--input': {'schema': 'human-approval', 'kind': 'limit-override',
                                         'subject': {'run_id': ctx.run_id, 'limit': name, 'value': value},
                                         'needs': ['actor_id', "provenance {kind: 'user-message', ref}",
                                                   f'the value the person approves: seconds above the current limit (default {limit.default}), at most {limit.hard_max}']}},
                     note=f'The invocation ran past {name}'
                          + (f" ({details['timeout_seconds']}s)" if type(details.get('timeout_seconds')) is int else '')
                          + ' and was stopped. Only the person approves a longer run-scoped limit. If the host could not '
                          'reach its service in that time (a captive portal or proxy, say), restore the connection instead.')
    set_limit = ['run', 'set-limit', '--root', ctx.root, '--run-id', ctx.run_id, '--limit', name,
                 '--value', value, '--operation-id', ctx.op('limit', name)]
    approval['then'] = [str(a) for a in set_limit]
    again = list(words)
    if '--operation-id' in again[:-1]:  # the refused dispatch is journaled; the same id would replay its interruption
        again[again.index('--operation-id') + 1] = ctx.op('redispatch')
    return [approval, command(set_limit, {'--value': {'from': 'the approved value, if the person chose another'},
                                          '--input': {'needs': 'the same dispatch request under a new invocation_id'}}, then=again,
                              note='Record the approved limit, then dispatch again under a new operation id and invocation_id. If `run status` still shows the '
                                   'worker running, reconcile it first (`host model-reconcile`).')]


def _prompt_over_limit(details, context):
    """Task 27f G4 (ruling AX5): `native.invoke_prompt_max_bytes` is checked with the run's overrides, so with a run the
    documented route comes first: the person's run-scoped approval and `run set-limit`; the committed project setting is
    the alternative. Without a run, the setting only."""
    ctx = _Ctx(context)
    setting_route = _limit_setting('native.invoke_prompt_max_bytes')(details, context)
    if (ctx.run_id.startswith('<') or _needed(details) is None
            or setting_route and setting_route[0].get('kind') != 'settings-change'):
        return setting_route
    override = _limit_override({'limit': 'native.invoke_prompt_max_bytes', **details}, context)
    for entry in setting_route:
        entry.setdefault('note', 'Or raise the project setting for every run (a committed settings change).')
    return override + setting_route


SETTING_REVIEWED = ('Or raise the project setting for every run: commit it to docs/devflow-settings.json, where it is '
                    'reviewed as an ordinary commit.')


def _limit_with_approval(default, *, shorten=False):
    """Task 27h (W7-F3, M4-F1; user decision: keep the spec): a brief or review-prompt limit refusal offers, with a run,
    the person's run-scoped limit-override approval and `run set-limit` first (as ``_prompt_over_limit``), then the
    committed settings change, which is reviewed as an ordinary commit. ``shorten``: the refused text includes the
    host's own task prompt, so it can be shortened instead. Without a run, the setting only."""
    def build(details, context):
        ctx = _Ctx(context)
        name = _limit_name(details, default)
        setting_route = _limit_setting(default)(details, context)
        for entry in setting_route:
            if entry.get('kind') == 'settings-change':
                entry['note'] = SETTING_REVIEWED
        if (ctx.run_id.startswith('<') or _needed(details) is None
                or setting_route and setting_route[0].get('kind') != 'settings-change'):
            entries = setting_route
        else:
            entries = _limit_override({**details, 'limit': name}, context) + setting_route
        measured, effective = details.get('measured'), details.get('effective')
        over = measured - effective if type(measured) is int and type(effective) is int and measured > effective else None
        why = f'The text is over {name}' + (f' by {over} bytes ({measured} > {effective})' if over else '') + '.'
        if shorten:
            why += (' The task prompt in the dispatch --input is the host\'s own text: shortening it'
                    + (f' by at least {over} bytes' if over else '') + ' and dispatching again needs no approval.')
            if [str(a) for a in (ctx.argv or [])][:2] == ['review', 'dispatch']:
                # Task 27i-3 (review M2): a reviewer's Task section is DevFlow's fixed brief.
                why += (' On a review dispatch, though, the Task section is DevFlow\'s fixed brief and a prompt is ignored, '
                        'so shortening it changes nothing: use the limit approval or setting below, or a smaller '
                        'context_max_bytes.')
        if entries:
            entries[0]['note'] = why + (' ' + entries[0]['note'] if entries[0].get('note') else '')
        return entries
    build.scope, build.ids, build.invariant = 'refusal', (), False
    return build


def _nested_sandbox(details, context):
    """Task 27f G4-a: the inline review input of a nested Codex reviewer is over its own budget. The person may approve
    a run-scoped review.reviewer_prompt_max_bytes (up to its hard bound), or the host runs the review unsandboxed."""
    ctx = _Ctx(context)
    name = 'review.reviewer_prompt_max_bytes'
    needed = _needed(details)
    unsandboxed = ('run the review from a host that is not itself inside a Codex sandbox on macOS, where the reviewer '
                   'reads the review input file itself')
    if needed is None or _hard_bound({**details, 'limit': name}, name, needed):
        # Review F10 (27f round 1): the oversized input is DevFlow's own package, which the host cannot shrink, and no
        # approval can pass the hard bound; the only action is a review host outside the nested sandbox.
        return [command(ctx.rerun(), {'environment': {'do': unsandboxed}},
                        note='The inline review input cannot fit within ' + name + ' even at its hard bound: ' + unsandboxed
                             + ', then dispatch again.')]
    entries = _limit_override({'limit': name, **details}, context)
    entries[-1]['note'] = 'Or ' + unsandboxed + '.'
    return entries


_nested_sandbox.scope, _nested_sandbox.ids, _nested_sandbox.invariant = 'review', ('limit', 'host'), False


def _limit_hard_bound(details, context):
    ctx = _Ctx(context)
    name = _limit_name(details) or 'unknown'
    return _reduce({**details, 'source': 'hard-bound'}, ctx, name)


# -- approvals and settings ---------------------------------------------------------------------------------------

SUPPLY = {
    'SUBJECT_INVALID': 'a subject {run_id: <this run>, limit: <registered limit name>, value: <integer>}',
    'KIND_OR_SUBJECT_INVALID': "a kind of 'limit-override' or 'amend-item' and a subject object",
    'ACTOR_MISSING': 'the approving human as a non-empty actor_id',
    'ACTOR_IS_REVIEWER': 'an actor_id of the user, who did not review this run (a reviewer cannot approve)',
}


def _approval(details, context, required):
    ctx = _Ctx(context)
    kind = details.get('approval_kind')
    decision = APPROVAL_DECISIONS.get(kind, 'limit-override-approval')
    extra = {}
    if not required:
        reason = details.get('reason') if isinstance(details.get('reason'), str) else ''
        extra['supply'] = SUPPLY.get(reason, 'an actor_id independent of the run and provenance '
                                             "{kind: 'user-message', ref} naming the user's message") + f' (refused: {reason or "unspecified"})'
    approval = {'schema': 'human-approval', 'kind': kind or 'limit-override', 'subject_hash': details.get('subject_hash', '')}
    if isinstance(details.get('subject'), dict):
        approval['subject'] = details['subject']
        approval['needs'] = ['actor_id', "provenance {kind: 'user-message', ref}"]
    if isinstance(details.get('ruling'), dict):  # task 27i-2 (IB5): the ruling text the subject's ruling_hash binds
        approval['ruling'] = details['ruling']
    return [human(decision, ['run', 'approve', '--root', ctx.root, '--run-id', ctx.run_id, '--input', '<approval.json>'],
                  inputs={'--input': approval},
                  then=ctx.rerun(), **extra)]


def _approval_required(details, context):
    return _approval(details, context, True)


def _approval_invalid(details, context):
    return _approval(details, context, False)


def _settings_invalid(details, context):
    ctx = _Ctx(context)
    field = details.get('field') if isinstance(details.get('field'), str) else ''
    from .limits import LIMITS
    note = f'Correct or remove `{field or "the file"}` so the file is {{"schema_version": 1, "limits": {{name: int}}, "review": {{...}}}}.'
    if field.startswith('limits.') and field[7:] in LIMITS:
        entry = setting(field, LIMITS[field[7:]].default, ctx.rerun(), note=note)
    elif field == 'review.require_different_model':
        entry = setting(field, False, ctx.rerun(), note=note)
    else:
        entry = setting('schema_version', 1, ctx.rerun(), note=note)
    return [entry]


def _settings_unavailable(details, context):
    ctx = _Ctx(context)
    return [command(['repo', 'register', '--root', ctx.root, '--repo-id', '<repo-id>', '--location', '<repository-path>',
                     '--operation-id', ctx.op('register-repo')],
                    {'--location': {'path': 'the repository checkout that holds docs/devflow-settings.json'}},
                    then=ctx.rerun(),
                    note='Restore or re-register the repository location, or make git runnable, then run `then` again.')]


# -- named non-policy refusals ------------------------------------------------------------------------------------

def _spec_approval(details, context):
    ctx = _Ctx(context)
    return [human('specification-approval',
                  ['spec', 'approve', '--root', ctx.root, '--confirm-hash', '<content-hash>', '--actor-id', '<approving-human>'],
                  inputs={'--confirm-hash': {'from': 'spec render or spec validate of the current specification'}},
                  then=ctx.rerun())]


def _plan_stale(details, context):
    ctx = _Ctx(context)
    if details.get('plan_kind') == 'iac':  # the infrastructure plan proof, not the work plan
        return [command(['build', 'verify-iac-plan', '--root', ctx.root, '--run-id', ctx.run_id, '--attempt-id', ctx.attempt_id,
                         '--plan-argv-json', '<plan-argv.json>', '--policy-argv-json', '<policy-argv.json>',
                         '--operation-id', ctx.op('iac-plan')],
                        {'--plan-argv-json': {'schema': 'argv', 'why': 'repeat the plan against the current repository'},
                         '--policy-argv-json': {'schema': 'argv'}})]
    validate = command(['plan', 'validate', '--root', ctx.root, '--file', '<plan.json>',
                        '--operation-id', ctx.op('plan')],
                       {'--file': {'schema': 'plan', 'against': 'the currently approved specification hash'}})
    if details.get('run_plan'):
        # The run's own plan is fixed at its start: validating a plan does not change it. Only a new run clears the
        # refusal, and the session then attaches to that run.
        return [validate,
                command(['run', 'start', '--root', ctx.root, '--run-id', '<new-run-id>', '--operation-id', ctx.op('new-run')],
                        {'--run-id': {'new': True, 'why': 'a run keeps the plan it started with'}}),
                command(['enforcement', 'observe-source', '--root', ctx.root, '--input', '<observe-source.json>',
                         '--operation-id', ctx.op('observe-source')],
                        {'--input': {'schema': 'observe-source', 'run_id': '<new-run-id>'}},
                        note='Run it from the project checkout; the contract binds the observed source.'),
                command(['review', 'contract', '--root', ctx.root, '--run-id', '<new-run-id>', '--input', '<contract.json>',
                         '--operation-id', ctx.op('contract')],
                        {'--input': {'schema': 'implementation-contract', 'item_id': ctx.item_id or '<item-id>'}},
                        note='The new run starts without an implementation contract; record one before it can brief.'),
                command(['host', 'detach', '--root', ctx.root, '--file', '<detach.json>', '--operation-id', ctx.op('detach')],
                        {'--file': {'schema': 'host-detach', 'binding_id': ctx.binding_id, 'revision': ctx.revision}}),
                command(['host', 'attach', '--root', ctx.root, '--file', '<attachment.json>', '--loaded-release', '<release>',
                         '--operation-id', ctx.op('attach')],
                        {'--file': {'schema': 'host-attachment', 'binding_id': '<new-binding-id>', 'run_id': '<new-run-id>'},
                         '--loaded-release': {'from': 'the installed release descriptor'}})]
    return [validate]


def _dispatch_rerun(fix, context, note):
    ctx = _Ctx(context)
    return [command(['review', 'dispatch', '--root', ctx.root, '--run-id', ctx.run_id, '--input', '<dispatch.json>',
                     '--operation-id', '<new-operation-id>'], {'--input': fix}, note=note)]


def _stale_binding(details, context):
    """A detached binding: reattach it, except a binding review dispatch derived itself (review I3), which is never
    host-attached: dispatch again under a new invocation_id, which derives a new binding."""
    if details.get('derived') is True:
        return _dispatch_rerun({'invocation_id': {'new': True, 'needs': 'a new invocation_id; DevFlow derives a new reviewer binding'}},
                               context, 'Dispatch again under a new invocation_id; never host attach a DevFlow-created reviewer.')
    return _attach_binding(details, context)


def _role_identity_conflict(details, context):
    """Task 27c F4: a reviewer binding whose actor is not the role's established one. Dispatch again by reviewer scope
    (no binding_id) under a new invocation_id: DevFlow derives a binding for the established actor. Never a host attach,
    and never the refused actor."""
    return _dispatch_rerun({'invocation_id': {'new': True, 'needs': 'a new invocation_id'},
                            'binding_id': {'omit': True, 'needs': 'the reviewer scope instead: role, package_hash, perspective, and item_id for an item'}},
                           context, 'Dispatch again by reviewer scope under a new invocation_id; DevFlow binds the reviewer actor this role '
                                    'and perspective already established in the run, so no hand-attached reviewer is needed.')


def _review_model_blocked(details, context):
    """A dispatch input that misses a reviewer scope field names it (review I3); other refusals keep the catalog recovery."""
    field = details.get('field')
    if isinstance(field, str) and field:
        return _dispatch_rerun({field: {'needs': 'the reviewer scope field ' + field + ', or an attached binding_id and revision'}},
                               context, 'Add ' + field + ' to the dispatch input, then dispatch again.')
    return recovery_catalog.CATALOG['REVIEW_MODEL_BLOCKED'](details, context)


def _attach_binding(details, context):
    ctx = _Ctx(context)
    return [command(['host', 'attach', '--root', ctx.root, '--file', '<attachment.json>', '--loaded-release', '<release>'],
                    {'--file': {'schema': 'host-attachment', 'binding_id': ctx.binding_id},
                     '--loaded-release': {'from': 'the installed release descriptor'}})]


def _test_integrity(details, context):
    ctx = _Ctx(context)
    if details.get('reason') == 'BEHAVIOR_RED_MISSING':
        # Task 27i (ruling IA2): a placeholder made a behavior pass at RED, so no GREEN can show that behavior was fixed.
        behaviors = ', '.join(str(b) for b in details.get('behaviors') or []) or 'some behaviors'
        targets = ', '.join(str(t) for t in details.get('targets') or []) or 'their targets'
        token = details.get('attempt_id') if isinstance(details.get('attempt_id'), str) else ctx.attempt_id
        argv = ['build', 'verify', '--root', ctx.root, '--run-id', ctx.run_id, '--attempt-id', token, '--phase', 'red',
                '--argv-json', '<test-argv.json>', '--test-path', '<test-path>', '--target-id', '<target-id>',
                '--operation-id', ctx.op('red', 'coverage')]
        return [command(argv, {'--argv-json': {'schema': 'verify-argv', 'item_id': ctx.item_id},
                               '--test-path': {'from': 'the approved item contract'},
                               '--target-id': {'from': 'the approved item contract'}},
                        note='Nothing was recorded: no target of ' + behaviors + ' (' + targets + ') failed by assertion in this '
                             'RED or in a retained RED whose test files and runner are unchanged. Fix the placeholder so each '
                             'behavior fails before the fix (stub-first), then record RED again before any GREEN. Never weaken '
                             'a test to make it fail.'),
                red_decision_entry(ctx, {**details, 'target_ids': details.get('targets')},
                                   'If no honest RED can show ' + behaviors + ', the person decides.',
                                   [str(b) for b in details.get('behaviors') or []])]
    if details.get('integrity') == 'locked-inputs':
        approve = ['build', 'test-change', 'approve', '--root', ctx.root, '--run-id', ctx.run_id, '--proposal-id', '<proposal-id>',
                   '--confirm-hash', '<confirm-hash>', '--actor-id', '<approving-human>']
        apply = ['build', 'test-change', 'apply', '--root', ctx.root, '--run-id', ctx.run_id, '--proposal-id', '<proposal-id>',
                 '--confirm-hash', '<confirm-hash>']
        return [command(['build', 'test-change', 'list', '--root', ctx.root, '--run-id', ctx.run_id], {},
                        note='Restore the locked input files and the retained RED baseline to their approved bytes; '
                             'no command restores files.'),
                command(['build', 'test-change', 'propose', '--root', ctx.root, '--run-id', ctx.run_id, '--item', ctx.item_id or '<item-id>',
                         '--patch-file', '<patch-file>', '--reason', '<reason>'],
                        {'--patch-file': {'from': 'the intended change to the locked inputs'}, '--reason': {'text': 'why they must change'}},
                        then=approve,
                        note='Only if the change is intended: propose it for approval instead of restoring.'),
                human('protected-change-approval', approve,
                      inputs={'--confirm-hash': {'from': 'build test-change list'},
                              '--actor-id': {'needs': 'the user who approves the exact proposal; an agent cannot approve its own test change'}},
                      then=apply, note='The user approves the exact proposal.'),
                command(apply, {'--confirm-hash': {'from': 'the approved proposal'}}, then=ctx.rerun(),
                        note='Apply the approved proposal, then run the refused command again.')]
    if details.get('integrity') in ('lineage-changed', 'lineage-untracked', 'lineage-target-not-passed'):
        return [_lineage_green(details, ctx)]
    if details.get('integrity') == 'contract-mismatch':
        return _reuse_red(details, ctx)
    if details.get('contract') == 'declaration':
        if isinstance(details.get('declared'), list) and details['declared']:
            return _declared_paths(details, context)
        return _declaration_missing(details, context)
    if details.get('contract') == 'authority':
        return _amend_item(details, context, 'Give the item requirement_ids from the approved specification, and plan against its '
                                              'approved spec_hash; capture then follows.')
    if isinstance(details.get('field'), str):
        # A proof binding differed from the approved execution contract: capture the proof again so it binds to it.
        base = ['--root', ctx.root, '--run-id', ctx.run_id, '--attempt-id', ctx.attempt_id, '--argv-json', '<test-argv.json>',
                '--test-path', '<test-path>', '--target-id', '<target-id>']
        inputs = {'--argv-json': {'schema': 'verify-argv', 'item_id': ctx.item_id},
                  '--test-path': {'from': 'the approved item contract'}, '--target-id': {'from': 'the approved item contract'}}
        return [command(['build', 'verify', *base, '--phase', 'red', '--operation-id', ctx.op('red', details['field'])], dict(inputs),
                        note=f"Proof binding field {details['field']} differed: capture the RED proof again."),
                command(['build', 'verify', *base, '--phase', 'green', '--red-proof-id', '<red-proof-id>', '--red-run-id', ctx.run_id,
                         '--operation-id', ctx.op('green', details['field'])],
                        {**inputs, '--red-proof-id': {'from': 'the retained RED proof of this item'}},
                        note=f"Proof binding field {details['field']} differed: capture the GREEN proof again against its RED proof.")]
    argv = ['build', 'verify', '--root', ctx.root, '--run-id', ctx.run_id, '--attempt-id', ctx.attempt_id,
            '--phase', 'red', '--argv-json', '<test-argv.json>', '--test-path', '<test-path>', '--target-id', '<target-id>',
            '--operation-id', ctx.op('red')]
    refused = details.get('lineage_refused')
    if details.get('requested_targets_passing') is True and isinstance(refused, str) and refused:
        # Task 27g (ruling BX2, amends N1): the requested targets already pass on the unchanged implementation, so no RED
        # of this attempt can fail honestly. The person decides; never a RED step.
        return [red_decision_entry(ctx, details,
                      'The reviewer-requested lineage does not apply: ' + refused + ' The GREEN capture shows every '
                           'requested target already passing on an implementation unchanged since the prior passed GREEN, so '
                           'no RED of this attempt can fail first. The person decides how to continue (for example redoing the '
                           'item in a new run whose regression test is proved RED before the fix, or stopping). Never remove '
                           'or change implementation to manufacture a RED.')]
    return [command(argv, {'--argv-json': {'schema': 'verify-argv', 'item_id': ctx.item_id},
                           '--test-path': {'from': 'the approved item contract'},
                           '--target-id': {'from': 'the approved item contract'}},
                    **({'note': ordinary_path_note(refused)} if isinstance(refused, str) and refused else {}))]


def _reuse_red(details, ctx):
    """Task 27c F3, ruling AL2: GREEN's contract differs from its RED's. A RED of committed code would be manufactured, so
    the recovery is the RED-reuse path: renew the item's test extension for this attempt when it has one, then GREEN with
    --red-proof-id of the RED proved under the same contract. Never a RED step."""
    reusable = details.get('reusable_red_ids')
    if isinstance(reusable, list) and not reusable:
        # Round 1 M3: no retained RED was proved under this contract. The honest next step is a fresh RED on source that
        # genuinely fails the changed test; never restore older code to make a test fail.
        argv = ['build', 'verify', '--root', ctx.root, '--run-id', ctx.run_id, '--attempt-id', ctx.attempt_id, '--phase', 'red',
                '--argv-json', '<test-argv.json>', '--test-path', '<test-path>', '--target-id', '<target-id>',
                '--operation-id', ctx.op('red', 'fresh')]
        return [command(argv, {'--argv-json': {'schema': 'verify-argv', 'item_id': ctx.item_id},
                               '--test-path': {'from': 'the current test contract'}, '--target-id': {'from': 'the current test contract'}},
                        note='No retained RED was proved under the current test contract. Record a fresh RED only on source '
                             'that genuinely fails the changed test (a behaviour the code still lacks). Never restore or revert '
                             'older code to make a test fail; if the code already meets the changed test, report it to the person.')]
    words = [str(a) for a in ctx.argv or []]
    if isinstance(reusable, list) and reusable and '--red-proof-id' not in words:
        words = []
    if words[:2] == ['build', 'verify'] and '--red-proof-id' in words[:-1]:
        green = words
    else:
        green = ['build', 'verify', '--root', ctx.root, '--run-id', ctx.run_id, '--attempt-id', ctx.attempt_id, '--phase', 'green',
                 '--argv-json', '<test-argv.json>', '--test-path', '<test-path>', '--target-id', '<target-id>',
                 '--red-proof-id', reusable[-1] if isinstance(reusable, list) and reusable else '<red-proof-id>',
                 '--red-run-id', ctx.run_id, '--operation-id', ctx.op('green', 'reuse')]
    inputs = {} if green is words else {'--argv-json': {'schema': 'verify-argv', 'item_id': ctx.item_id},
                                        '--test-path': {'from': 'the RED proof being reused'},
                                        '--target-id': {'from': 'the RED proof being reused'},
                                        '--red-proof-id': {'from': 'the retained RED proof of this item, proved under the same test contract'}}
    note = ('GREEN against the retained RED of this item. If its test contract really differs (other targets, inputs or '
            'extension content), no RED of committed code can replace it: report it instead of recording a RED.')
    return [_renew_extension(details, ctx, green,
                             'Only when the item has a test extension: record it again for this attempt with the same content.'),
            command(green, inputs, note=note)]


def ordinary_path_note(refused):
    """Review N1: a GREEN the reviewer-requested lineage no longer covers takes the ordinary path, named explicitly."""
    return ('The reviewer-requested lineage does not apply: ' + refused + ' Take the ordinary path: capture a RED of this '
            'attempt first, then GREEN against it.')


def _lineage_green(details, ctx):
    """Review N1 and ruling AP8: a lineage GREEN refused because the repository changed or holds untracked files is verified
    as GREEN again, for the same item and attempt, once the named files are dealt with; never with a RED."""
    paths = [str(p) for p in details.get('paths') or [] if isinstance(p, str)]
    attempt = details.get('attempt_id') if isinstance(details.get('attempt_id'), str) and details['attempt_id'] else ctx.attempt_id
    named = ', '.join(paths) or 'the changed files'
    targets = ', '.join(str(t) for t in details.get('targets') or [] if isinstance(t, str)) or 'the requested targets'
    note = ('Remove (or ignore) the untracked files that are not inputs of the reviewer-requested extension (' + named
            + '), or commit them, then verify GREEN again for this attempt. A committed file that is not an extension input '
              'counts as an implementation change, so that GREEN then needs a RED of this attempt.')
    if details.get('integrity') == 'lineage-target-not-passed':
        # The runner can exit 0 while a requested target was skipped or not run: a RED would only invite a manufactured failure.
        note = ('A reviewer-requested target did not pass on the current source (' + targets + '; for example it was skipped '
                'or not run). Make it run and pass, not skipped or failing, then verify GREEN again for this item and attempt. '
                'Do not record a RED.')
    if details.get('integrity') == 'lineage-changed':
        note = 'The repository changed since the lineage GREEN was recorded (' + named + '). ' + note
    words = [str(a) for a in ctx.argv or []]
    if words[:2] == ['build', 'verify'] and '--phase' in words[:-1] and words[words.index('--phase') + 1].lower() == 'green':
        return command(words, {}, note=note)  # the refused GREEN itself, run again
    argv = ['build', 'verify', '--root', ctx.root, '--run-id', ctx.run_id, '--attempt-id', attempt, '--phase', 'green',
            '--argv-json', '<test-argv.json>', '--test-path', '<test-path>', '--target-id', '<target-id>',
            '--operation-id', ctx.op('green', 'lineage')]
    return command(argv, {'--argv-json': {'schema': 'verify-argv', 'item_id': ctx.item_id},
                          '--test-path': {'from': 'the lineage GREEN of this attempt'},
                          '--target-id': {'from': 'the lineage GREEN of this attempt'}},
                   then=ctx.rerun(), note=note)


def _protected_change(details, context):
    ctx = _Ctx(context)
    return [command(['enforcement', 'propose-protected-change', '--root', ctx.root, '--input', '<proposal.json>',
                     '--operation-id', ctx.op('protected-propose')],
                    {'--input': {'schema': 'protected-change-proposal', 'run_id': ctx.run_id}}),
            command(['review', 'package', '--root', ctx.root, '--run-id', ctx.run_id, '--role', 'branch',
                     '--repositories-json', '<repositories.json>', '--operation-id', ctx.op('protected-package')], {},
                    note='Prepare the package an independent reviewer assesses the proposed protected change against.'),
            command(['review', 'record', '--root', ctx.root, '--run-id', ctx.run_id, '--package-hash', '<package-hash>',
                     '--actor-id', '<reviewer-actor-id>', '--invocation-ref', '<invocation-ref>', '--tool-available',
                     '--report-json', '<report.json>', '--operation-id', ctx.op('protected-review')],
                    {'--report-json': {'needs': ['protected_dispositions naming the proposed observation_hash with verdict pass',
                                                 'an actor other than the implementer']}}),
            human('protected-change-approval',
                  ['enforcement', 'approve-protected-change', '--root', ctx.root, '--input', '<approval.json>',
                   '--operation-id', ctx.op('protected-approve')],
                  inputs={'--input': {'schema': 'protected-change-approval', 'needs': ['exact proposal hash', 'user approval']}},
                  then=ctx.rerun())]


def _gate_runner(details, context):
    """AUT-11: re-record the run's own configuration with today's runners; gates whose runner and configuration are
    unchanged keep their proofs. `harden configure` is neither approval-gated nor guarded on enforced runs, so the
    agent runs this command itself."""
    run_id = details.get('run_id') if isinstance(details.get('run_id'), str) and details.get('run_id') else None
    version = details.get('state_version') if type(details.get('state_version')) is int else None
    ctx = _Ctx({**(context if isinstance(context, dict) else {}), **({'run_id': run_id} if run_id else {}),
                **({'state_version': version} if version is not None else {})})
    ids = details.get('gate_ids') if isinstance(details.get('gate_ids'), list) else []
    named = ', '.join(sorted(str(g) for g in ids))
    note = (f'The runner of gate {named} changed since harden configure recorded it. ' if named else
            'A gate runner changed since harden configure recorded it. ')
    return [command(['harden', 'configure', '--root', ctx.root, '--reuse-run-config', ctx.run_id,
                     '--actor-id', '<actor-id>', '--operation-id', ctx.op('harden-reconfigure')],
                    {'--actor-id': {'needs': ACTOR_NEEDS}},
                    note=note + 'This records the current runners and keeps the proofs of gates whose runner and '
                                'configuration are unchanged; only the changed gates need new proof.')]


def _run_ctx(details, context):
    run_id = details.get('run_id') if isinstance(details.get('run_id'), str) and details.get('run_id') else None
    return _Ctx({**(context if isinstance(context, dict) else {}), **({'run_id': run_id} if run_id else {})})


def _reuse_unavailable(details, context):
    ctx = _run_ctx(details, context)
    return [command(['harden', 'configure', '--root', ctx.root, '--input', '<harden-configure.json>',
                     '--operation-id', ctx.op('harden')],
                    {'--input': {'schema': 'harden-configure', 'run_id': ctx.run_id}},
                    then=['run', 'preflight', '--root', ctx.root, '--run-id', ctx.run_id],
                    note='This run has no recorded hardening configuration to reuse: record one.')]


def _actor_required(details, context):
    ctx = _run_ctx(details, context)
    return [command(['harden', 'configure', '--root', ctx.root, '--reuse-run-config', ctx.run_id, '--actor-id', '<actor-id>',
                     '--operation-id', ctx.op('harden-reconfigure')],
                    {'--actor-id': {'needs': ACTOR_NEEDS}},
                    note='Add your own actor id; the configuration journals it. No person needs to be asked.')]


def _review_authorization(details, context):
    ctx = _Ctx(context)
    if details.get('unclaimed_named') is True:
        # Review N1 (task 27d round 4): a schema-1 named proposal records no independence. The honest next step is a
        # current proposal, which compares the model with the implementer; never turning the setting off.
        run_id = str(details.get('run_id') or ctx.run_id)
        binding = ['--binding-id', str(details['binding_id'])] if details.get('binding_id') else []
        return [command(['review', 'model-proposal', '--root', ctx.root, '--run-id', run_id, *binding, '--input', '<selection.json>'],
                        {'--input': {'schema': 'review-named-selection', 'run_id': run_id}},
                        note='Propose the named model again with review model-proposal: the current proposal records '
                             'reviewer_independence against the implementer; then authorize that proposal.')]
    if details.get('setting') == 'review.require_different_model':
        # AUT-8 and the named path: the setting itself refused (one capable model, the implementer model named, or the
        # implementer model unknown). Review N1: turning the gate off is a person's call, never an agent's settings change.
        return [human('reviewer-authorization',
                      ['review', 'authorize-model', '--root', ctx.root, '--run-id', ctx.run_id, '--input', '<authorization.json>',
                       '--operation-id', ctx.op('authorize')],
                      inputs={'--input': {'schema': 'review-authorization', 'run_id': ctx.run_id}},
                      then=ctx.rerun(),
                      note='A person decides: make a second capable model available (or name one that differs from the '
                           'implementer) and propose it with review model-proposal, or change the project\'s '
                           'review.require_different_model setting themselves. The agent does not change the setting.')]
    if details.get('binding') == 'implementer-required':
        # The recovery command is the retry: --binding-id is supplied by the agent, never echoed from the refusal.
        return [command(['review', 'model-proposal', '--root', ctx.root, '--run-id', ctx.run_id, '--input', '<selection.json>'],
                        {'--input': {'schema': 'review-shipped-selection', 'run_id': ctx.run_id},
                         '--binding-id': {'needs': "the run's implementer binding id (see `host brief`)"}},
                        note='Add --binding-id with the run\'s implementer binding; the input is '
                             '{"mapping": "shipped", "roles": [...], "perspectives": [...]}.')]
    if details.get('binding') == 'named-model-required':
        return [command(['review', 'model-proposal', '--root', ctx.root, '--run-id', ctx.run_id, '--input', '<selection.json>'],
                        {'--input': {'schema': 'review-named-selection', 'run_id': ctx.run_id}},
                        note='No shipped reviewer fits: the implementer ran a named model that is not shipped. Propose a named '
                             'model with host, provider, model, profile deep-reasoning, effort high, roles and perspectives.')]
    if details.get('binding') == 'cross-harness-required':
        return [command(['run', 'status', '--root', ctx.root, '--run-id', ctx.run_id], {}, then=ctx.rerun(),
                        note='Cross-harness review needs a session already attached to this run on that host; attach one, '
                             'or leave `host` out of the selection to review on the implementer\'s host.')]
    if details.get('discovery') == 'unavailable':
        binding = str(details.get('binding_id') or ctx.binding_id)
        revision = str(details.get('revision') if type(details.get('revision')) is int else ctx.revision)
        return [command(['host', 'model-discover', '--root', ctx.root, '--binding-id', binding,
                         '--revision', revision, '--refresh'], {}, then=ctx.rerun(),
                        note='Host discovery lists no usable reviewer model; refresh it, then run `then` again.')]
    return [human('reviewer-authorization',
                  ['review', 'authorize-model', '--root', ctx.root, '--run-id', ctx.run_id, '--input', '<authorization.json>',
                   '--operation-id', ctx.op('authorize')],
                  inputs={'--input': {'schema': 'review-authorization', 'run_id': ctx.run_id}},
                  then=ctx.rerun())]


def _worker_backend(details, context):
    """A same-path update is re-pinned in place (AUT-11); any other change, and a same-version swap, needs a new run."""
    ctx = _Ctx(context)
    attempt = details.get('attempt') if isinstance(details.get('attempt'), dict) else None
    if details.get('repinnable') is True and attempt and attempt.get('attempt_id'):
        # A host is re-pinned between attempts, never inside one: `run retry` re-pins before it issues the new attempt.
        run_id = attempt.get('run_id') or ctx.run_id
        retry = ['run', 'retry', '--root', ctx.root, '--run-id', run_id] + (['--item', attempt['item_id']] if attempt.get('item_id') else [])
        return [command(['run', 'abandon', '--root', ctx.root, '--run-id', run_id, '--attempt-id', attempt['attempt_id']], {},
                        then=retry,
                        note='A host update is re-pinned between attempts, not inside one: abandon the active attempt, then retry; '
                             '`run retry` re-pins an updated host (same path, new version) before it issues the new attempt.')]
    if details.get('repinnable') is True and details.get('same_path') is True and details.get('version_same') is not True:
        previous = details.get('previous') if isinstance(details.get('previous'), dict) else {}
        current = details.get('current') if isinstance(details.get('current'), dict) else {}
        path = details.get('path') or current.get('path') or previous.get('path')

        def seen(pair):
            sha = pair.get('sha256')
            return f"{pair.get('version') or 'unknown version'} (sha256 {sha[:12] if isinstance(sha, str) else 'unknown'})"
        return [command(['host', 'backend-repin', '--root', ctx.root, '--binding-id', ctx.binding_id, '--revision', ctx.revision],
                        {}, then=ctx.rerun(),
                        note=f'Use this only if the host was genuinely updated: the host at {path} changed from {seen(previous)} to '
                             f'{seen(current)}. The command re-pins a different version at the same path and refuses a same-version '
                             'swap; it records both pairs for run inspect.')]
    return [command(['run', 'start', '--root', ctx.root, '--run-id', '<new-run-id>', '--operation-id', ctx.op('new-run')],
                    {'--run-id': {'new': True, 'why': 'the native host executable changed within this run'}})]


def _pin_superseded(details, context):
    """Another process re-pinned the host first: the same command re-reads the pin and answers unchanged or re-pins."""
    ctx = _Ctx(context)
    return [command(['host', 'backend-repin', '--root', ctx.root, '--binding-id', ctx.binding_id, '--revision', ctx.revision], {},
                    note='Another process changed the run\'s host pin first; this re-reads the current pin and answers '
                         '`unchanged` or re-pins what is still an update. Use `host status` for the binding\'s current revision.')]


def _action_blocked(details, context):
    """An action-policy denial: one entry per blocker ID it names (attach keeps the entries the decision already carries)."""
    policy = details.get('policy_decision') if isinstance(details.get('policy_decision'), dict) else {}
    ids = details.get('blocker_ids') if isinstance(details.get('blocker_ids'), list) else (policy.get('blocker_ids') or [])
    reasons = details.get('reason_codes') if isinstance(details.get('reason_codes'), list) else []
    entries = action_recovery([b for b in ids if isinstance(b, str)], [r for r in reasons if isinstance(r, str)], context)
    return entries or _run_status(details, context)


def _run_status(details, context):
    ctx = _Ctx(context)
    return [command(['run', 'status', '--root', ctx.root, '--run-id', ctx.run_id], {})]


# Task 27g item 12: the person's own enforcement decisions, whose malformed input is recovered by that decision again.
ENFORCEMENT_DECISIONS = {'configure-effects': 'effect-limits-approval', 'extend-effects': 'effect-limits-extension-approval',
                         'protect-inventory': 'protection-inventory-approval'}


def _invalid_event(details, context):
    """Task 27g item 12: INVALID_EVENT from an enforcement command is a malformed request ({run_id, record}), not a host
    event. A person's decision command is that decision again with the corrected input; other actions are rerun. Host
    events keep the catalog recovery."""
    ctx = _Ctx(context)
    words = [str(a) for a in ctx.argv] if ctx.argv else []
    if words[:1] != ['enforcement'] or len(words) < 2:
        return recovery_catalog.CATALOG['INVALID_EVENT'](details, context)
    action = words[1]
    shape = {'--input': {'shape': {'run_id': ctx.run_id, 'record': 'the ' + action + ' fields'},
                         'fix': 'put the action fields under record; keep run_id at the top level'}}
    note = ('The enforcement input is {run_id, record}: the ' + action + ' fields go under record. Correct the input file, '
            'then run the command again.')
    if action in ENFORCEMENT_DECISIONS:
        return [human(ENFORCEMENT_DECISIONS[action], words, inputs=shape, note=note + ' It records the person\'s decision.')]
    return [command(words, shape, note=note)]


def _attempt_token_invalid(details, context):
    """Task 27g: a settled item with no active attempt is verified again through `run reverify`, never by reading a null
    active attempt; a token of an item whose newer attempt is active names that attempt. Otherwise the catalog recovery."""
    ctx = _Ctx(context)
    words = [str(a) for a in ctx.argv] if ctx.argv else None
    item = details.get('item_id') if isinstance(details.get('item_id'), str) and details['item_id'] else None
    reverify = details.get('reverify_item')
    if isinstance(reverify, str) and reverify:
        then = None
        if words and '--attempt-id' in words[:-1]:
            then = list(words)
            then[then.index('--attempt-id') + 1] = '<attempt-id>'
        return [command(['run', 'reverify', '--root', ctx.root, '--run-id', ctx.run_id, '--item', reverify,
                         '--operation-id', ctx.op('reverify', reverify)], {}, then=then,
                        note=f'{reverify} has no active attempt and its last attempt is settled: `run reverify` issues a new '
                             'attempt; run the refused command again with that attempt id (`attempt_id` of the reverify result).')]
    active = details.get('active_attempt')
    if (isinstance(active, str) and active and item and details.get('active_item_id') == item and words
            and '--attempt-id' in words[:-1]):
        argv = list(words)
        argv[argv.index('--attempt-id') + 1] = active
        return [command(argv, {}, note=f'The token is an earlier attempt of {item}; its active attempt is {active}. Run the '
                                        'command again with it.')]
    return recovery_catalog.CATALOG['ATTEMPT_TOKEN_INVALID'](details, context)


def _attempt_active(details, context):
    """Task 27e M1-F2: a refusal that names the run's active attempt is cured by finishing that attempt (its GREEN, then
    `run result`), then running the refused command again. Nothing here discards it: the active attempt holds an issued
    item's work. A refusal that does not name it keeps the catalog recovery."""
    token = details.get('active_attempt')
    if not isinstance(token, str) or not token:
        return recovery_catalog.CATALOG['ATTEMPT_ACTIVE'](details, context)
    ctx = _Ctx(context)
    item = details.get('item_id') if isinstance(details.get('item_id'), str) and details['item_id'] else 'the active item'
    mode = ' ' + details['mode'] if isinstance(details.get('mode'), str) and details['mode'] else ''
    if details.get('command') == 'amend-item':
        # Task 27i (M5-F2): an amendment replaces the plan item, so it waits for no active attempt.
        return [command(['run', 'abandon', '--root', ctx.root, '--run-id', ctx.run_id, '--attempt-id', token,
                         '--operation-id', ctx.op('abandon', item)], {}, then=ctx.rerun(),
                        note=f'Attempt {token} of {item}{mode} is active; an item amendment needs none. Abandon it, then '
                             'amend again. Abandoning a reviewer-requested retry ends its lineage (the passed attempt must '
                             'stay the one before the active retry), and the amendment changes the item hash every RED '
                             'binds: a reviewer-requested test is declared with `build extend-tests` on the open retry '
                             'instead.')]
    result = ['run', 'result', '--root', ctx.root, '--run-id', ctx.run_id, '--attempt-id', token, '--result', '<result.json>',
              '--operation-id', ctx.op('result', item)]
    if details.get('command') == 'retry':  # a retry follows a recorded result: record this attempt's, then retry
        return [command(result, {'--result': {'needs': 'outcome failed or blocked (with what failed) if this attempt cannot '
                                                       'pass; passed with its GREEN proof id as verifier_proof_id if it did'}},
                        then=ctx.rerun(),
                        note=f'Attempt {token} of {item}{mode} is still active, and `run retry` issues a new attempt only '
                             'after the last one has a result. Record its result, then retry.')]
    green = ['build', 'verify', '--root', ctx.root, '--run-id', ctx.run_id, '--attempt-id', token, '--argv-json',
             '<test-argv.json>', '--test-path', '<test-path>', '--target-id', '<target-id>', '--phase', 'green',
             '--red-proof-id', '<red-proof-id>', '--red-run-id', ctx.run_id, '--operation-id', ctx.op('green', item)]
    return [command(green, {'--argv-json': {'schema': 'verify-argv'}, '--test-path': {'from': 'the approved item contract of ' + item},
                            '--target-id': {'from': 'the approved item contract of ' + item},
                            '--red-proof-id': {'from': 'the retained RED proof of ' + item}},
                    then=result,
                    note=f'Attempt {token} of {item}{mode} is still active, and a run has one active attempt. Finish it: '
                         'record its GREEN (or, if a worker is still running it, wait for the worker to finish). If it '
                         'cannot pass, skip GREEN and record a failed or blocked result. Work on one item at a time: '
                         'reverify, GREEN, result, then the next item.'),
            command(result, {'--result': {'needs': 'outcome passed with the GREEN proof id as verifier_proof_id; or '
                                                   'failed or blocked (with what failed) if the attempt cannot pass'}},
                    then=ctx.rerun(), note=f'Record the result of {item}, then run the refused command again.')]


_attempt_active.scope, _attempt_active.ids, _attempt_active.invariant = 'run', (), False  # the catalog entry's blocker ids
_attempt_token_invalid.scope, _attempt_token_invalid.ids, _attempt_token_invalid.invariant = 'run', (), False
_native_timeout.scope, _native_timeout.ids, _native_timeout.invariant = 'native', (), False
_invalid_event.scope, _invalid_event.ids, _invalid_event.invariant = 'host', (), False


def _repair_status(details, context):
    ctx = _Ctx(context)
    return [command(['repair', 'status', '--root', ctx.root, '--run-id', ctx.run_id], {})]


def _host_check(details, context):
    """The hook decision a mapped task is refused on, re-read from the journal (read-only)."""
    ctx = _Ctx(context)
    return [command(['host', 'check', '--root', ctx.root, '--binding-id', ctx.binding_id, '--task-id', ctx.task_id],
                    {})]


def _reattach(details, context):
    return _attach_binding(details, context)


def _governing_docs(details, context):
    if _limit_name(details):
        return _limit_setting()(details, context)
    ctx = _Ctx(context)
    return [command(ctx.rerun(), {'governing-documents': {'fix': 'the project manifest, organization identity or adopted document the message names'}},
                    note='Correct the governing documents (docs/devflow-governing.json and the documents it adopts), then run this command again.')]


# -- AUT-4 preflight ----------------------------------------------------------------------------------------------

def _amend_item(details, context, why):
    """Amend the item's plan entry (a run in progress) or fix the plan file and validate it again (before a run)."""
    ctx = _Ctx(context)
    item = details.get('item_id') if isinstance(details.get('item_id'), str) else ctx.item_id or '<item-id>'
    if ctx.run_id.startswith('<'):
        return [command(['plan', 'validate', '--root', ctx.root, '--file', '<plan.json>'],
                        {'--file': {'schema': 'plan', 'item_id': item, 'needs': why}}, note=why)]
    return [command(['run', 'amend-item', '--root', ctx.root, '--run-id', ctx.run_id, '--item-id', item,
                     '--replacement-json', '<replacement.json>', '--ruling-json', '<ruling.json>',
                     '--operation-id', ctx.op('preflight-amend', details.get('code') or item)],
                    {'--replacement-json': {'schema': 'work-item', 'item_id': item, 'needs': why},
                     '--ruling-json': {'schema': 'amend-ruling', 'needs': ['the current plan_hash and spec_hash',
                                                                           'actor_id, decision approve, why, cost_if_wrong']}},
                    note=why)]


def _extend_tests(details, context, why):
    """The test-only amendment: it records its actor and may declare the item's own missing test files and targets."""
    ctx = _Ctx(context)
    item = details.get('item_id') if isinstance(details.get('item_id'), str) else ctx.item_id or '<item-id>'
    return command(['build', 'extend-tests', '--root', ctx.root, '--run-id', ctx.run_id, '--item', item,
                    '--input', '<extension.json>', '--operation-id', ctx.op('extend-tests', item), '--actor-id', '<actor-id>'],
                   {'--input': {'schema': 'test-extension',
                                'needs': ['input_paths', 'target_ids', 'reason'],
                                'note': 'Only these keys (and requested_by_finding); the run and item come from --run-id and --item.'},
                    '--actor-id': {'needs': ACTOR_NEEDS}},
                   note=why + ' Needs an issued attempt for the item.')


def _declared_paths(details, context):
    """Task 27g: the item declares its inputs, but the verified --test-path set differs. Verify again with exactly the
    declared set; only if an extra file is meant to be an input, record it with `build extend-tests` first."""
    ctx = _Ctx(context)
    declared = [str(p) for p in details['declared']]
    undeclared = [str(p) for p in details.get('undeclared') or []]
    missing = [str(p) for p in details.get('missing') or []]
    words = [str(a) for a in ctx.argv] if ctx.argv else []
    if words[:2] == ['build', 'verify']:
        argv, skip = [], False
        for word in words:
            if skip:
                skip = False
                continue
            if word == '--test-path':
                skip = True
                continue
            argv.append(word)
    else:
        # Task 27g round 1: a concrete phase (the refusal's, else RED, where a declaration is first checked), never a
        # placeholder argparse refuses.
        phase = str(details.get('phase') or '').lower()
        argv = ['build', 'verify', '--root', ctx.root, '--run-id', ctx.run_id, '--attempt-id', ctx.attempt_id,
                '--phase', phase if phase in ('red', 'green') else 'red', '--argv-json', '<test-argv.json>',
                '--target-id', '<target-id>']
    tail = argv.index('--operation-id') if '--operation-id' in argv else len(argv)
    argv = argv[:tail] + [w for path in declared for w in ('--test-path', path)] + argv[tail:]
    differs = '; '.join(part for part in ('not declared: ' + ', '.join(undeclared) if undeclared else '',
                                          'declared but not passed: ' + ', '.join(missing) if missing else '') if part)
    entries = [command(argv, {'--argv-json': {'needs': 'the same argv, naming only the declared test files'}},
                       note='The --test-path set must equal the item\'s declared inputs (' + ', '.join(declared) + '); ' + differs
                            + '. Verify again with exactly the declared paths (and drop the others from --argv-json too).')]
    if undeclared:
        item = details.get('item_id') if isinstance(details.get('item_id'), str) else ctx.item_id or '<item-id>'
        entries.append(command(['build', 'extend-tests', '--root', ctx.root, '--run-id', ctx.run_id, '--item', item,
                                '--input', '<extension.json>', '--operation-id', ctx.op('extend-tests', item), '--actor-id', '<actor-id>'],
                               {'--input': {'schema': 'test-extension', 'input_paths': undeclared,
                                            'needs': ['target_ids', 'reason', 'the current extension\'s inputs and targets too']},
                                '--actor-id': {'needs': ACTOR_NEEDS}},
                               then=ctx.rerun() if words else None,
                               note='Only if ' + ', '.join(undeclared) + ' is meant to be a verification input: record it in a '
                                    'cumulative extension, then run the refused command again.'))
    return entries


def _declaration_missing(details, context):
    missing = details.get('missing') if isinstance(details.get('missing'), list) and details.get('missing') else \
        ['verification_inputs', 'verification_target_ids']
    why = 'Declare ' + ' and '.join(str(m) for m in missing) + ' (non-empty lists) on the item.'
    entries = _amend_item(details, context, why)
    if _Ctx(context).run_id.startswith('<'):
        return entries
    return [_extend_tests(details, context, 'A test-only gap: ' + why)] + entries


def _renew_extension(details, ctx, then, note):
    """Task 27c F3: record the item's test extension again for the current attempt, with the same content."""
    item = details.get('item_id') if isinstance(details.get('item_id'), str) else ctx.item_id or '<item-id>'
    given = details.get('extension') if isinstance(details.get('extension'), dict) else {}
    content = {key: given[key] for key in ('input_paths', 'target_ids', 'reason', 'requested_by_finding') if given.get(key)}
    return command(['build', 'extend-tests', '--root', ctx.root, '--run-id', ctx.run_id, '--item', item,
                    '--input', '<extension.json>', '--operation-id', ctx.op('extend-tests-renew', item), '--actor-id', '<actor-id>'],
                   {'--input': {'schema': 'test-extension', **content,
                                'needs': ['the same input_paths, target_ids, reason (and requested_by_finding) as the current extension']},
                    '--actor-id': {'needs': ACTOR_NEEDS}},
                   then=then, note=note)


def _verification_command_undeclared(details, context):
    return _amend_item({**details, 'code': 'command'}, context,
                       'Declare verification_command (argv naming each test path, env_allow, report_format json or junit) whose '
                       'runner emits devflow-test-report-v2 rows with failure_phase or JUnit assertion markers, so RED can prove '
                       'an assertion failure; or keep it and pass such a runner as --argv-json at RED.')


def _finding_index_blocked(details, context):
    """Round 2 R1: a non-acceptance review tried to dispose of an acceptance finding. Only a later acceptance review (on
    the current source) or the person decides it; other finding-index refusals keep the catalog recovery."""
    if details.get('review_role') and details.get('finding_id'):
        ctx = _Ctx(context)
        finding = str(details['finding_id'])
        # Ruling AT2 (round 3 S1): `run resolve-finding` is refused on every enforced run, so there the only recovery is a
        # later acceptance review on the current source; an unenforced run may also let the person resolve it.
        person = '' if details.get('enforced') is not False else ', or ask the person to decide it (`run resolve-finding`)'
        # Round 4 T1: the complete chain the acceptance report credits. The acceptance package lists the finding in
        # closure_required only once a fix is recorded on the current source, so propose-fix comes first unless one is.
        chain = []
        if details.get('correction_current') is not True:
            chain.append(command(['enforcement', 'propose-fix', '--root', ctx.root, '--input', '<propose-fix.json>',
                                  '--operation-id', ctx.op('acceptance-fix', finding)],
                                 {'--input': {'schema': 'correction-candidate', 'run_id': ctx.run_id,
                                              'record': {'finding_id': finding, 'source_identity': 'the run\'s current source_identity',
                                                         'proof_ids': 'the proofs of the fix', 'rationale': 'what the fix changed'}}},
                                 note='Finding ' + finding + ' came from acceptance: ' + str(details.get('rule')) + '. Record the '
                                      'fix on the current source, so the next acceptance package asks the reviewer to close it.'))
        chain += [
            command(['review', 'package', '--root', ctx.root, '--run-id', ctx.run_id, '--role', 'acceptance',
                     '--repositories-json', '<repositories.json>', '--operation-id', ctx.op('acceptance-package', finding)],
                    {'--repositories-json': {'from': 'the current repository heads'}},
                    note='Finding ' + finding + ' came from acceptance: ' + str(details.get('rule')) +
                         '. Prepare a new acceptance package on the current source' + person + '.'),
            command(['review', 'dispatch', '--root', ctx.root, '--run-id', ctx.run_id, '--input', '<dispatch.json>',
                     '--operation-id', ctx.op('acceptance-dispatch', finding)],
                    {'--input': {'schema': 'review-dispatch', 'role': 'acceptance', 'package_hash': 'the new acceptance package'}},
                    note='Dispatch the acceptance reviewer; its closure_dispositions or finding_dispositions dispose of ' + finding + '.'),
            command(['review', 'record', '--root', ctx.root, '--run-id', ctx.run_id, '--package-hash', '<package-hash>',
                     '--actor-id', '<reviewer-actor-id>', '--invocation-ref', '<invocation-ref>',
                     '--report-json', '<report.json>', '--operation-id', ctx.op('acceptance-record', finding)],
                    {'--report-json': {'schema': 'review-report', 'from': 'the acceptance reviewer\'s actual output, unchanged'},
                     '--package-hash': {'from': 'the new acceptance package'},
                     '--actor-id': {'from': 'the dispatch receipt'}, '--invocation-ref': {'from': 'the dispatch receipt'}},
                    note='Record the acceptance review exactly as the reviewer returned it.'),
            command(['enforcement', 'close-finding', '--root', ctx.root, '--input', '<close-finding.json>',
                     '--operation-id', ctx.op('acceptance-close', finding)],
                    {'--input': {'schema': 'finding-closure', 'run_id': ctx.run_id,
                                 'record': {'finding_id': finding, 'review_id': 'the recorded acceptance review'}}},
                    note='Close ' + finding + ' with the recorded acceptance review that resolved it. If that review rejected '
                         'or deferred it instead, its closing step is `enforcement finding-disposition` (record: review_id, '
                         'disposition_id, finding_id).')]
        return chain
    return recovery_catalog.CATALOG['FINDING_INDEX_BLOCKED'](details, context)


def _contract_targets(details, context, contract_argv, why):
    """Task 27e (rulings AV1/AV3, round 2): contract targets (neighbouring, or a behaviour's) that the item's own
    verification does not run. The honest paths, each ending with the contract recorded again:
    * add them to the item's own tests: `build extend-tests`, then RED and GREEN for the item's current attempt under
      the extension (its test contract changed), then the contract;
    * or take them out of the contract: a behaviour target that is not this item's goes; a neighbouring case this item
      cannot break is removed or recorded not applicable, with the files this item changes as evidence (a dependency's
      own tests stay that dependency's evidence)."""
    ctx = _Ctx(context)
    item = details.get('item_id') if isinstance(details.get('item_id'), str) and details['item_id'] else ctx.item_id
    who = item or 'the item'
    targets = [str(t) for t in details.get('target_ids') or [] if isinstance(t, str)]
    named = ', '.join(targets) or 'the targets the refusal names'
    sources = [s for s in details.get('sources') or [] if s in ('behavior', 'neighboring')] or ['neighboring']
    extend = _extend_tests({**details, 'item_id': item} if item else details, context,
                           'Add ' + named + ' (and the test file that defines them) to ' + who + "'s own tests, only if "
                           "this item's change can break that behaviour; then prove RED and GREEN under the extension "
                           'and record the contract again.')
    extend['inputs']['--input'] = {**extend['inputs']['--input'], 'target_ids': targets}
    verify = ['build', 'verify', '--root', ctx.root, '--run-id', ctx.run_id, '--attempt-id', '<attempt-id>',
              '--argv-json', '<test-argv.json>', '--test-path', '<test-path>', '--target-id', '<target-id>']
    red = verify + ['--phase', 'red', '--operation-id', ctx.op('red-extended', item)]
    green = verify + ['--phase', 'green', '--red-proof-id', '<red-proof-id>', '--red-run-id', ctx.run_id,
                      '--operation-id', ctx.op('green-extended', item)]
    proof_inputs = {'--attempt-id': {'from': 'run status active_attempt: the current attempt of ' + who},
                    '--argv-json': {'schema': 'verify-argv', 'needs': 'an argv that also names the extension test file'},
                    '--test-path': {'from': "the item's verification inputs plus the extension input paths"},
                    '--target-id': {'from': "the item's plan targets plus the extension targets"}}
    extend['then'] = red
    red_entry = command(red, proof_inputs, then=green,
                        note="The extension changes the item's test contract, so its GREEN needs a RED under the same "
                             'contract (build-work reference: a changed test or verifier requires new RED).')
    green_entry = command(green, {**proof_inputs, '--red-proof-id': {'from': 'the RED just recorded'}}, then=contract_argv,
                          note='GREEN for ' + who + "'s current attempt under the extension, then record the contract "
                               'again; a review package only takes proofs bound to the current extension.')
    fix = {'schema': 'implementation-contract', **({'item_id': item} if item else {})}
    if 'behavior' in sources:
        fix['remove'] = 'the behaviour target_ids ' + named + ': a behaviour names only targets of this item'
    if 'neighboring' in sources:
        fix['neighboring'] = 'remove the rows naming ' + named + " (keep any that name this item's own targets)"
        fix['neighboring_disposition'] = {'applicability': 'not-applicable', 'reason': 'why this item cannot break that behaviour',
                                          'evidence_refs': ['the files this item changes']}
    disposition = command(contract_argv, {'--input': fix},
                          note=why + ' If this item does not change that behaviour, take the targets out of the contract'
                               + (' (a behaviour names only its own item\'s targets)' if 'behavior' in sources else '')
                               + ('; a neighbouring case may instead be recorded not applicable with a reason and the files '
                                  "this item changes as evidence: a dependency's own tests stay that dependency's evidence"
                                  if 'neighboring' in sources else '')
                               + '. Never weaken a coverage rule to make a report pass.')
    return [extend, red_entry, green_entry, disposition]


def contract_target_advice(details, context, why):
    """Ruling AV1/AV3: the two honest fixes for neighbouring targets outside the item's own verifier, each ending in a
    renewed `review contract` (used by the record-time refusal and by the `review contract` receipt advisory)."""
    ctx = _Ctx(context)
    item = details.get('item_id') if isinstance(details.get('item_id'), str) and details['item_id'] else None
    renew = ['review', 'contract', '--root', ctx.root, '--run-id', ctx.run_id, '--input', '<contract.json>',
             '--operation-id', ctx.op('contract-renew', item)]
    return _contract_targets(details, context, renew, why)


def _contract_blocked(details, context):
    """Task 27e: the {run_id, record} envelope is cured by the same command with the bare record; other refusals keep
    the catalog."""
    ctx = _Ctx(context)
    if details.get('reason') == 'RED_EVIDENCE_DECISION_REQUIRED':
        # Task 27i (ruling IA2): folding a behavior no RED covers into another is the same decision as accepting it.
        behaviors = [str(b) for b in details.get('behavior_ids') or []]
        return [red_decision_entry(ctx, details, 'The contract folds ' + (', '.join(behaviors) or 'a behavior') + ' into another '
                                   'behavior, and no RED of the item shows its targets failing by assertion. Record the '
                                   'person\'s red-evidence decision (choice restructure) for each, then record the contract again.',
                                   behaviors)]
    if details.get('reason') == 'ENVELOPE_NOT_EXPECTED':
        if ctx.argv and _words_of(ctx.argv)[:2] == ['review', 'contract']:
            again = [str(a) for a in ctx.argv]
        else:
            again = ['review', 'contract', '--root', ctx.root, '--run-id', ctx.run_id, '--input', '<contract.json>',
                     '--operation-id', ctx.op('contract')]
        return [command(again, {'--input': {'schema': 'implementation-contract', 'remove': ['run_id', 'record'],
                                             'fix': 'the bare contract record: the value of record, unwrapped'}},
                        note='`review contract --input` takes the bare contract record (scope, source_identity, behaviors, '
                             '...); the CLI adds run_id.')]
    return recovery_catalog.CATALOG['IMPLEMENTATION_CONTRACT_BLOCKED'](details, context)


_contract_blocked.scope, _contract_blocked.ids, _contract_blocked.invariant = 'review', (), False  # the catalog entry's
# Task 27i (ruling IA2): the contract-merge refusal names its item, behaviors and targets.
_contract_blocked.ids = ('item_id', 'behavior_id', 'behavior_ids', 'target_ids')


def _words_of(argv):
    """The command words of ``argv`` after the parser's leading global options."""
    return [t for t in strip_global_options(argv) if not t.startswith('-')]


def _test_quality_blocked(details, context):
    """Task 27c F6: a report rule the test perspective broke names its field; other test-quality refusals keep the catalog.
    Task 27e M1-F1: a refusal the contract causes (its neighbouring targets) is cured by the contract, never a redispatch."""
    if details.get('reason') == 'CONTRACT_TARGET_UNVERIFIED':
        return contract_target_advice(details, context,
                                      'No reviewer report can pass: the contract names targets this item\'s own '
                                      'verification does not run. Renew the contract (then prepare and review a new '
                                      'package).')
    if details.get('reason') == 'RED_EVIDENCE_UNAVAILABLE':
        return _red_evidence_unavailable(details, context)
    if isinstance(details.get('field'), str) and details['field']:
        return recovery_catalog.report_field_redispatch(details, context)
    return recovery_catalog.CATALOG['TEST_QUALITY_BLOCKED'](details, context)


def _item_ineligible(details, context):
    """Task 27f side defect 2 (multi-item2 retry-W3-v2): a complete item takes no new attempt from `run next` or
    `run retry`; when later evidence must be renewed, it is reverified: observe the source, renew its review contract (any
    commit stales it), then `run reverify`. A blocked item keeps the catalog recovery."""
    ctx = _Ctx(context)
    item = details.get('item_id') if isinstance(details.get('item_id'), str) and details['item_id'] else None
    if details.get('status') != 'complete' or item is None:
        return recovery_catalog.CATALOG['ITEM_INELIGIBLE'](details, context)
    return [command(['enforcement', 'observe-source', '--root', ctx.root, '--input', '<observe-source.json>',
                     '--operation-id', ctx.op('observe-source', item)],
                    {'--input': {'schema': 'observe-source', 'run_id': ctx.run_id}},
                    note='Item ' + item + ' is already complete, so it takes no new attempt. To renew its evidence, '
                         'observe the current source first.'),
            command(['review', 'contract', '--root', ctx.root, '--run-id', ctx.run_id, '--input', '<contract.json>',
                     '--operation-id', ctx.op('contract-renew', item)],
                    {'--input': {'schema': 'implementation-contract', 'item_id': item}},
                    note="Renew the item's review contract on that source (any commit stales it)."),
            command(['run', 'reverify', '--root', ctx.root, '--run-id', ctx.run_id, '--item', item,
                     '--operation-id', ctx.op('reverify', item)], {},
                    note='Open a fresh attempt for the complete item (it becomes pending); then RED reuse or RED, GREEN '
                         'and `run result`.')]


_item_ineligible.scope, _item_ineligible.ids, _item_ineligible.invariant = 'run', ('run_id', 'item_id'), False


def _native_evidence_invalid(details, context):
    """Task 27i-2 (CX4, ruling IB6): a `review record` whose --invocation-ref is not its receipt's reference is cured by
    the same command with the receipt's reference. Any other case (a missing, ambiguous or corrupt receipt) is an internal
    invariant, read first."""
    ctx = _Ctx(context)
    argv = [a for a in (ctx.argv or []) if isinstance(a, str)]
    expected = details.get('expected_invocation_ref')
    if (details.get('reason') == 'invocation-ref-mismatch' and isinstance(expected, str) and expected
            and strip_global_options(argv)[:2] == ['review', 'record'] and '--invocation-ref' in argv[:-1]):
        again = list(argv)
        again[again.index('--invocation-ref') + 1] = expected
        return [command(again, {}, note='--invocation-ref names the receipt\'s reference (' + expected + '), not the '
                                        'invocation id: run the same record with it. The dispatch result prints it as '
                                        'invocation_ref.')]
    return recovery_catalog.CATALOG['NATIVE_MESSAGE_EVIDENCE_INVALID'](details, context)


_native_evidence_invalid.scope, _native_evidence_invalid.ids, _native_evidence_invalid.invariant = 'host', (), True


def _coverage_recovery(blocker, context):
    """Task 27j item 2 (W9-F2): a scope whose package and reports exist but whose coverage is not complete. Each open
    blocking finding is closed first; each perspective that needs a new report is dispatched again against the package
    (a code report of a whole-scope review must carry risk_confirmation as report_contract states)."""
    ctx = _Ctx(context)
    out = []
    reasons = [str(r) for r in blocker.get('reason_codes') or []]
    findings = [str(f) for f in blocker.get('blocking_findings') or []]
    if findings:
        out.append(command(['run', 'inspect', '--root', ctx.root, '--run-id', ctx.run_id],
                           note='Open blocking findings: ' + ', '.join(findings) + '. Correct each as its '
                                'requested_correction says, then review again.'))
    role = blocker.get('role') if blocker.get('role') in ('item', 'branch') else 'branch'
    for perspective in blocker.get('redispatch_perspectives') or []:
        why = ('the code report must carry risk_confirmation exactly as report_contract.risk_confirmation.code states'
               if perspective == 'code' and {'INDEPENDENT_BRANCH_RISK_CONFIRMATION_REQUIRED', 'RISK_CONFIRMATION_INVALID'} & set(reasons)
               else 'no passing, current report of this perspective counts')
        out.append(command(['review', 'dispatch', '--root', ctx.root, '--run-id', ctx.run_id, '--input', '<dispatch.json>',
                            '--operation-id', ctx.op('dispatch-' + str(perspective), blocker.get('item_id') or role)],
                           {'--input': {'schema': 'review-dispatch', 'role': role, 'package_hash': blocker.get('package_hash'),
                                        'perspective': perspective, **({'item_id': blocker['item_id']} if blocker.get('item_id') else {}),
                                        'needs': ['a new invocation_id']}},
                           note='The ' + role + ' package exists, but coverage is not complete (' + ', '.join(reasons)
                                + '): ' + why + '. Dispatch the ' + str(perspective) + ' perspective'
                                + (' again' if perspective in (blocker.get('recorded_perspectives') or []) else '')
                                + ' and record exactly the report it returns.'))
    if not out:
        out.append(command(['review', 'coverage', '--root', ctx.root, '--run-id', ctx.run_id, '--input', '<scope.json>'],
                           {'--input': {'role': role, **({'item_id': blocker['item_id']} if blocker.get('item_id') else {})}},
                           note='Coverage is not complete (' + ', '.join(reasons) + '); read the scope\'s coverage.'))
    return out


def _review_coverage_incomplete(details, context):
    return _coverage_recovery(details, context)


_review_coverage_incomplete.scope, _review_coverage_incomplete.ids, _review_coverage_incomplete.invariant = (
    'review', ('run_id', 'package_hash', 'reason_codes', 'blocker_ids'), False)


def _no_eligible_work(details, context):
    """Task 27i-2 (M5-F1, ruling IB3): every item is complete. Each blocking question is the person's answer; then the
    next review phase's package. An item waiting on a dependency keeps the catalog recovery."""
    if details.get('reason') != 'ITEMS_COMPLETE':
        return recovery_catalog.CATALOG['NO_ELIGIBLE_WORK'](details, context)
    ctx = _Ctx(context)
    from .prerequisite_recovery import question_answer
    out = [question_answer(ctx.root, ctx.run_id, str(q['id']), q.get('version'))
           for q in details.get('questions') or [] if isinstance(q, dict) and q.get('id')]
    if isinstance(details.get('coverage'), dict) and details['coverage'].get('package_hash'):
        return out + _coverage_recovery(details['coverage'], context)  # task 27j item 2: the actual blocker
    scope = details.get('next_scope') if isinstance(details.get('next_scope'), dict) else {'role': 'branch'}
    role = scope.get('role') if scope.get('role') in ('item', 'branch', 'acceptance') else 'branch'
    item = scope.get('item_id') if role == 'item' and isinstance(scope.get('item_id'), str) else None
    argv = (['review', 'package', '--root', ctx.root, '--run-id', ctx.run_id, '--role', role]
            + (['--item', item] if item else []) + ['--repositories-json', '<repositories.json>',
                                                     '--operation-id', ctx.op('package', item or role)])
    phase = details.get('next_phase') or role
    out.append(command(argv, {'--repositories-json': {'needs': 'the repositories file for the current heads'}},
                       note='Every work item is complete, so nothing is left to implement. The next phase is '
                            + str(phase).replace('-', ' ') + ': prepare its package, then dispatch each required '
                            'perspective' + (' once the pending question is answered.' if len(out) else '.')))
    return out


_no_eligible_work.scope, _no_eligible_work.ids, _no_eligible_work.invariant = 'run', ('run_id',), False


def _item_review_superseded(details, context):
    """Task 27f G1-a (ruling AX1, #16): a report on a superseded item package cannot count. Reopened: fix the findings in
    a new attempt, then review the new package from every required perspective. A new attempt or changed governing
    inputs: prepare the package again for the current state and dispatch each perspective against it."""
    ctx = _Ctx(context)
    item = details.get('item_id') if isinstance(details.get('item_id'), str) and details['item_id'] else ctx.item_id or '<item-id>'
    package = ['review', 'package', '--root', ctx.root, '--run-id', ctx.run_id, '--role', 'item', '--item', item,
               '--repositories-json', '<repositories.json>', '--operation-id', ctx.op('repackage', item)]
    dispatch = ['review', 'dispatch', '--root', ctx.root, '--run-id', ctx.run_id, '--input', '<dispatch.json>',
                '--operation-id', ctx.op('dispatch', item)]
    dispatch_inputs = {'--input': {'schema': 'review-dispatch', 'role': 'item', 'item_id': item,
                                   'package_hash': '<new-package-hash>', 'perspective': '<each required perspective>',
                                   'invocation_id': '<new invocation id>'}}
    if details.get('reason') == 'item-reopened':
        by = details.get('reopened_by_review_id')
        return [command(['run', 'retry', '--root', ctx.root, '--run-id', ctx.run_id, '--item', item,
                         '--operation-id', ctx.op('retry', item)], {},
                        note='The ' + (str(details.get('reopened_by_perspective')) + ' ' if details.get('reopened_by_perspective') else '')
                             + 'request-changes review' + (' ' + str(by) if by else '') + ' reopened ' + item
                             + ', so no other report on package ' + str(details.get('package_hash')) + ' can count; do not '
                             'dispatch or record more perspectives on it. Fix the findings in a new attempt: `run retry`, '
                             'RED, GREEN, `run result`, then `review package` and dispatch every required perspective '
                             'again against the new package.')]
    why = {'attempt-changed': 'The item has a newer attempt than the package reviews',
           'governing-changed': 'The governing inputs changed after the package was prepared (record any governing '
                                'reassessment the run asks for first)'}.get(details.get('reason'),
                                                                           'The item is not reviewable in its current state')
    return [command(package, {'--repositories-json': {'needs': 'the repositories file for the current heads'}},
                    note=why + ': prepare the package again for the current state.'),
            command(dispatch, dispatch_inputs, note='Dispatch each required perspective against the new package, then '
                                                    'record its report.')]


_item_review_superseded.scope, _item_review_superseded.ids, _item_review_superseded.invariant = (
    'review', ('run_id', 'item_id'), False)


def _review_input_paths(details, context):
    """Task 27f G1-b: the same `review package`, its --input-paths-json a placeholder whose input gives the expected
    ``{repo_id: [paths]}`` shape and the run's repository ids."""
    ctx = _Ctx(context)
    known = [str(k) for k in details.get('known_repository_ids') or []]
    item = details.get('item_id') if isinstance(details.get('item_id'), str) and details['item_id'] else ctx.item_id
    argv = [str(a) for a in ctx.argv] if ctx.argv and _words_of(ctx.argv)[:2] == ['review', 'package'] else [
        'review', 'package', '--root', ctx.root, '--run-id', ctx.run_id, '--role', 'item', '--item', item or '<item-id>',
        '--repositories-json', '<repositories.json>', '--input-paths-json', '<input-paths.json>',
        '--operation-id', ctx.op('package', item)]
    argv = [a for a in argv if not a.startswith('--input-paths-json=')]
    if '--input-paths-json' in argv[:-1]:
        argv[argv.index('--input-paths-json') + 1] = '<input-paths.json>'
    else:
        argv += ['--input-paths-json', '<input-paths.json>']
    if details.get('reason') == 'item-required' and '--item' not in argv:
        argv += ['--item', '<item-id>']
    if details.get('reason') == 'role-not-item' and '--role' in argv[:-1]:
        argv[argv.index('--role') + 1] = 'item'
    inputs = {'--input-paths-json': {'schema': 'review-input-paths', 'expected': {'<repo_id>': ['<path>', '...']},
                                     'known_repository_ids': known,
                                     'needs': 'a JSON object keyed by repository id, each value the list of paths'}}
    if details.get('reason') == 'item-required':
        inputs['--item'] = {'needs': 'the item this scoped review covers'}
    return [command(argv, inputs, note='--input-paths-json is a JSON object {repo_id: [paths]} for an item review; '
                                       'repository ids: ' + (', '.join(known) or 'see run status') + '.')]


_review_input_paths.scope, _review_input_paths.ids, _review_input_paths.invariant = 'review', ('run_id',), False


def _path_access(details, context):
    """Task 27f G1-c: the same command again once the named path is writable (as NATIVE_AUTH's host-authentication)."""
    ctx = _Ctx(context)
    path = details.get('path') if isinstance(details.get('path'), str) and details['path'] else 'the named path'
    cause = details.get('cause') if isinstance(details.get('cause'), str) else 'the operating system refused it'
    return [command(ctx.rerun(), {'environment': {'do': 'make ' + path + ' writable by this process (for example a '
                                                        'sandbox writable root), then run again'}},
                    note='DevFlow could not write ' + path + ' (' + cause + '). Nothing else is needed: fix access and run '
                         'the same command again.')]


_path_access.scope, _path_access.ids, _path_access.invariant = None, ('path',), False


def _finding_closure_blocked(details, context):
    """Task 27f G6: a fix proposal that cites a RED proof is proposed again with the item's current GREEN; every other
    closure refusal keeps the catalog."""
    if details.get('reason') != 'proof-not-eligible':
        return recovery_catalog.CATALOG['FINDING_CLOSURE_BLOCKED'](details, context)
    ctx = _Ctx(context)
    run_id = details.get('run_id') if isinstance(details.get('run_id'), str) and details['run_id'] else ctx.run_id
    eligible = [str(p) for p in details.get('eligible_proof_ids') or []]
    refused = [str(p) for p in details.get('proof_ids') or []]
    argv = [str(a) for a in ctx.argv] if ctx.argv and _words_of(ctx.argv)[:2] == ['enforcement', 'propose-fix'] else [
        'enforcement', 'propose-fix', '--root', ctx.root, '--input', '<propose-fix.json>',
        '--operation-id', ctx.op('propose-fix', details.get('finding_id'))]
    return [command(argv, {'--input': {'schema': 'propose-fix', 'run_id': run_id, 'proof_ids': eligible or ['<green-proof-id>'],
                                       'remove': refused,
                                       'needs': "the GREEN verifier proof of the item's current attempt as proof_ids"}},
                    note='Cite the GREEN that proves the fix' + (' (' + ', '.join(eligible) + ')' if eligible else
                                                                  " (record the item's GREEN first)")
                         + ', not the RED ' + ', '.join(refused) + ', then propose the fix again.')]


_finding_closure_blocked.scope, _finding_closure_blocked.ids, _finding_closure_blocked.invariant = (
    'enforcement', ('run_id', 'item_id', 'finding_id', 'proof_ids', 'eligible_proof_ids'), False)


def _oracle_review_required(details, context):
    """Task 27f G3: an oracle a reviewer can correct (it names its field) is cured by a redispatch naming the field and
    its expected value; every other oracle refusal keeps the catalog."""
    if isinstance(details.get('field'), str) and details['field']:
        # Task 27i-3 item 5: DevFlow states the expected value in its own correction note (correction_of), so the
        # recovery never hands the value to the host to relay.
        return recovery_catalog.report_field_redispatch(details, context)
    return recovery_catalog.CATALOG['ORACLE_REVIEW_REQUIRED'](details, context)


_oracle_review_required.scope, _oracle_review_required.ids, _oracle_review_required.invariant = 'review', (), False


HOST_HOME_BAN = ('Do not create, copy or edit a Codex home, auth.json or config.toml, and do not change CODEX_HOME: '
                 'DevFlow launches reviewers only in the host\'s own Codex home.')


def _host_environment(context, why):
    """Task 27h (ruling HA4): the person repairs the host's own Codex login or environment, then the refused command
    runs again under new operation and invocation ids."""
    ctx = _Ctx(context)
    return human('host-environment-decision', ['run', 'status', '--root', ctx.root, '--run-id', ctx.run_id],
                 then=_fresh_dispatch(ctx)[0],
                 note=why + ' The person repairs the host\'s own Codex login or environment (its network, its '
                            'login), then the dispatch runs again under new operation and invocation ids. ' + HOST_HOME_BAN)


def _fresh_dispatch(ctx):
    """The refused command again under a new operation ID, and (for `review dispatch`) the note that its --input needs
    a new invocation_id: the refused invocation is journaled."""
    argv = ctx.rerun()
    refused = argv[argv.index('--operation-id') + 1] if '--operation-id' in argv[:-1] else None
    if refused is not None:
        argv[argv.index('--operation-id') + 1] = ctx.op('rerun', refused)
    inputs = {'--input': {'needs': 'the same request with a new invocation_id (the refused one is journaled)'}} \
        if '--input' in argv[:-1] else {}
    return argv, inputs


def _native_unavailable(details, context):
    """Task 27f G4 (CX-F3), task 27h (rulings HA4, HA5): when the executable resolved and its app-server refused at the
    protocol, the cause is the host's environment, named from the server's own text, never "install the CLI". The
    recovery is one rerun under new operation and invocation ids (a protocol refusal can be transient), then the person's
    `host-environment-decision`; the third protocol refusal of the same review in a run offers the person's decision
    only. It never invites building or copying a Codex home or its credentials. Every other NATIVE_UNAVAILABLE keeps the
    catalog."""
    if details.get('phase') != 'protocol':
        return recovery_catalog.CATALOG['NATIVE_UNAVAILABLE'](details, context)
    ctx = _Ctx(context)
    server = str(details.get('server_error') or 'no message')[:500]
    why = 'The host CLI resolved and answered, then refused: ' + server + '.'
    if details.get('sandbox_network_disabled'):
        why += ' DevFlow runs with CODEX_SANDBOX_NETWORK_DISABLED set: the host needs its network.'
    count = details.get('protocol_refusals')
    if type(count) is int and count >= 3:
        return [_host_environment(context, why + f' This review was refused at the protocol {count} times in this run.')]
    argv, inputs = _fresh_dispatch(ctx)
    rerun = command(argv, {**inputs, 'environment': {'server_error': server, 'keep': 'the host\'s own environment, unchanged'}},
                    note=why + ' Run it once more under a new operation ID and a new invocation_id: a protocol refusal can be '
                               'transient. If it is refused again, the person decides (next entry). ' + HOST_HOME_BAN)
    return [rerun, _host_environment(context, why)]


def _native_home_changed(details, context):
    """Task 27h (ruling HA3): the effective Codex home is not the one pinned at host attach, or lies in the project, the
    control root, a registered repository or a temporary directory. Only the person repairs the host environment."""
    reason = details.get('reason')
    why = ('The Codex home for this launch (' + str(details.get('effective_home') or 'unknown') + ') '
           + ('differs from the home pinned at host attach (' + str(details.get('pinned_home')) + ')'
              if reason == 'changed' else 'lies inside the project, the control root or a registered repository'
              if reason == 'inside-protected-tree' else 'lies in a temporary directory') + '.')
    return [_host_environment(context, why + ' Run the dispatch from the host process that attached, with its own '
                                             'Codex home.')]


_native_home_changed.scope, _native_home_changed.ids, _native_home_changed.invariant = 'native', ('reason',), False


_native_unavailable.scope, _native_unavailable.ids, _native_unavailable.invariant = 'native', (), False  # the catalog entry's


def red_decision_entry(ctx, details, note, behaviors=None):
    """Task 27i (ruling IA2): the person's red-evidence decision, recorded with `run approve` (kind red-evidence-decision)
    for one named behavior. It stays a failing stop outside the AUT-10 list."""
    item = details.get('item_id') if isinstance(details.get('item_id'), str) and details['item_id'] else ctx.item_id or '<item-id>'
    behavior = details.get('behavior_id') if isinstance(details.get('behavior_id'), str) and details['behavior_id'] else (
        (behaviors or [None])[0] or '<behavior-id>')
    targets = [str(t) for t in details.get('target_ids') or [] if isinstance(t, str)] or ['<target-id>']
    subject = {'run_id': ctx.run_id, 'item_id': item, 'behavior_id': behavior, 'target_ids': targets,
               'choice': '<stop|new-run|restructure|accept-without-red>'}
    return human('red-evidence-decision', ['run', 'approve', '--root', ctx.root, '--run-id', ctx.run_id, '--input', '<approval.json>'],
                 inputs={'--input': {'schema': 'human-approval', 'kind': 'red-evidence-decision', 'subject': subject,
                                     'needs': ['the person\'s choice', 'actor_id', "provenance {kind: 'user-message', ref}"]}},
                 note=note + ' Record the person\'s choice with `run approve` (kind red-evidence-decision): stop, new-run, '
                             'restructure (fold the behavior into one with RED evidence) or accept-without-red (the test review '
                             'then cites it as red_exemption, disclosed as "accepted without RED"; the run still fails AUT-10).')


def _red_evidence_unavailable(details, context):
    """Task 27f G2 side defect 1, round 1 (review F2): no RED shows a behaviour's target failing. The refusal comes at the
    test review, after the attempt's GREEN, so the fix is already in the source: a new regression test passes there and
    can never fail first. The earlier RED no longer qualifies because a file it bound changed (restoring it is itself a
    modification, which retained-RED and reviewer-requested lineage both refuse). So there is no RED route in this state;
    option B (a DevFlow-run challenge) is deferred. No reviewer report can cure it either. The recovery says so and goes
    to the person; it never prescribes a RED that cannot fail, and never a redispatch."""
    ctx = _Ctx(context)
    item = details.get('item_id') if isinstance(details.get('item_id'), str) and details['item_id'] else ctx.item_id
    who = item or 'the item'
    targets = ', '.join(str(t) for t in details.get('target_ids') or [] if isinstance(t, str)) or 'the cited targets'
    refused = details.get('refused_reds') if isinstance(details.get('refused_reds'), dict) else {}
    why = ('There is no RED route in this state: no RED shows ' + targets + ' of ' + who + ' failing by assertion'
           + (' (refused: ' + '; '.join(str(k) + ': ' + str(v) for k, v in list(refused.items())[:4]) + ')' if refused else '')
           + ', the fix is already in the source (so a new test passes and cannot fail first), and an earlier RED counts '
             'only while every file it bound is unchanged. No reviewer report can supply this evidence. The person decides '
             'how to continue, for example redoing the item in a new run whose regression test is written in a new test '
             'file and proved RED before the fix, or stopping. Never remove implementation to manufacture a RED. For the '
             'next review-driven fix: put its regression test in a new test file (`build extend-tests`) before fixing.')
    behavior_targets = [str(t) for t in details.get('behavior_target_ids') or [] if isinstance(t, str)]
    proven = [str(t) for t in details.get('proven_target_ids') or [] if isinstance(t, str)]
    if behavior_targets and proven:
        # Task 27j item 5 (M6-F1): a decision applies only to a behavior with no RED-proven target, naming all of them, so
        # the unproven targets move into a behavior of their own first (the contract route), and the decision follows.
        unproven = [t for t in behavior_targets if t not in proven]
        behavior = details.get('behavior_id') or '<behavior-id>'
        note = ('Behavior ' + str(behavior) + ' mixes RED-proven targets (' + ', '.join(proven) + ') with unproven ones ('
                + ', '.join(unproven) + '), and a red-evidence decision applies only to a behavior none of whose targets a '
                'RED proves, naming all of them. First split the unproven targets into their own behavior: renew the '
                'implementation contract with `review contract` (the clarification route for the item\'s behaviors). '
                'The next package then asks the person to decide for the new behavior, with exactly those targets. ' + why)
        renew = command(['review', 'contract', '--root', ctx.root, '--run-id', ctx.run_id, '--input', '<contract.json>',
                         '--operation-id', ctx.op('contract-split', item)],
                        {'--input': {'schema': 'implementation-contract', 'fix': 'split the unproven targets of behavior '
                                     + str(behavior) + ' into a new behavior', 'behavior_id': behavior,
                                     'split_target_ids': unproven, 'keep_target_ids': proven}}, note=note)
        return [renew]  # the package guard then names the new behavior's decision, with its own targets
    if behavior_targets:
        details = {**details, 'target_ids': behavior_targets}  # the decision names every target of the behavior
    return [red_decision_entry(ctx, details, why)]


def _prior_attempt_not_passed(details, ctx):
    """Task 27i (M5-F2): a reviewer-requested test pairs with the RED of the attempt just before the active one, which must
    have passed its checks (verified, with a passing GREEN). Without an active retry, record the result and retry; when the
    attempt before the active one did not pass (an abandoned retry in between, say), the lineage has ended."""
    item = details.get('item_id') if isinstance(details.get('item_id'), str) else ctx.item_id or '<item-id>'
    retry = ['run', 'retry', '--root', ctx.root, '--run-id', ctx.run_id, '--item', item, '--operation-id', ctx.op('retry', item)]
    if not details.get('retry_active'):
        entries = []
        active = details.get('active_attempt')
        if isinstance(active, str) and active:
            entries.append(command(['run', 'result', '--root', ctx.root, '--run-id', ctx.run_id, '--attempt-id', active,
                                    '--result', '<result.json>', '--operation-id', ctx.op('result', item)],
                                   {'--result': {'needs': 'outcome passed with its GREEN proof id as verifier_proof_id'}},
                                   note=f'Attempt {active} is still active. Record its result first.'))
        entries.append(command(retry, {}, then=ctx.rerun(),
                               note='A reviewer-requested test belongs to a retry of the attempt that passed its checks. '
                                    'Retry ' + item + ' (after its passed attempt has a result), then declare the extension '
                                    'again on the new attempt.'))
        return entries
    prior = details.get('prior_attempt') or 'the attempt before the active one'
    status = ', '.join(str(v) for v in (details.get('prior_status'), details.get('prior_outcome')) if v) or 'not passed'
    return [command(ctx.rerun(), {'--input': {'schema': 'test-extension', 'remove': ['requested_by_finding']}},
                    note=f'The attempt before the active one ({prior}: {status}) did not pass its checks, so the '
                         'reviewer-requested lineage has ended (abandoning a reviewer-requested retry ends it). Declare the '
                         'test without requested_by_finding and prove it on this attempt with a RED that fails first; a '
                         'test that already passes needs the person\'s red-evidence decision.')]


def _extension_blocked(details, context):
    ctx = _Ctx(context)
    if details.get('reason') == 'EXTENSION_STALE':
        return [_renew_extension(details, ctx, ctx.rerun(),
                                 'The extension was recorded for an earlier attempt (after reverification, say). Record it again '
                                 'for this attempt with the same content, then run the refused command again: a RED proved under '
                                 'the same extension content stays reusable with --red-proof-id.')]
    if details.get('reason') == 'LOCKED_INPUTS_OMITTED':
        # Task 27g (ruling BX3): the extension is cumulative and explicit; print the merged input to send again.
        omitted = details.get('omitted') if isinstance(details.get('omitted'), dict) else {}
        named = ', '.join(str(p) for p in list(omitted.get('input_paths') or []) + list(omitted.get('target_ids') or [])) or 'the locked entries'
        return [_renew_extension(details, ctx, None,
                                 'The extension is cumulative: keep every input and target of the current extension (' + named
                                 + ' was left out) and add the new ones. Send this merged input; nothing was recorded.')]
    if details.get('reason') == 'INPUT_NOT_NEW':
        paths = [str(p) for p in details.get('paths') or [] if isinstance(p, str)]
        return [command(ctx.rerun(), {'--input': {'schema': 'test-extension', 'remove': paths,
                                                  'note': 'Keep the inputs carried from the current extension.'}},
                        note='A reviewer-requested test adds new test files; these already existed at the prior passed GREEN: '
                             + ', '.join(paths) + '. Remove them from input_paths (a test that changes an existing file '
                             'needs its own RED), keep the current extension\'s inputs, then run the command again.')]
    if details.get('reason') == 'PRIOR_ATTEMPT_NOT_PASSED':
        return _prior_attempt_not_passed(details, ctx)
    if details.get('reason') == 'UNEXPECTED_FIELDS':
        unexpected = [str(f) for f in details.get('unexpected_fields') or []]
        return [command(ctx.rerun(), {'--input': {'schema': 'test-extension', 'remove': unexpected,
                                                  'needs': ['input_paths', 'target_ids', 'reason'],
                                                  'note': 'Only input_paths, target_ids, reason and requested_by_finding.'}},
                        note='Remove ' + ', '.join(unexpected) + ' from the input file (the run and item come from --run-id '
                             'and --item), then run the command again.')]
    if details.get('reason') != 'ACTOR_MISSING':
        return [command(ctx.rerun(), {'--input': {'fix': 'declare only additive inputs, targets and their purpose, for the actual workflow run and item'}},
                        note='A test extension declares additive inputs and targets for an item of an actual run; correct the request.')]
    argv = [str(a) for a in ctx.argv] if ctx.argv else None
    if argv and 'extend-tests' in argv:
        return [command(argv + ['--actor-id', '<actor-id>'],
                        {'--actor-id': {'needs': ACTOR_NEEDS}},
                        note='Add --actor-id: the amendment journals who asked for it.')]
    return [_extend_tests(details, context, 'Name the actor who asks for this amendment.')]


def _verify_again(details, context, unbound):
    """Task 27d W4-F1: a `build verify` refusal is fixed by its own --argv-json, never by a plan amendment. The refused
    command again under a fresh operation ID (the refused one is journaled), its argv naming every unbound path."""
    ctx = _Ctx(context)
    item = details.get('item_id') if isinstance(details.get('item_id'), str) else ctx.item_id or '<item-id>'
    note = ('Name each declared test path as an argv token of --argv-json, or inside a declared runner configuration '
            'that is itself an argv token (under -m unittest or the shipped v2 runner, a package __init__.py is also bound '
            'by a positional module, target or .py path under it)' + (f' (unbound: {", ".join(str(p) for p in unbound)})' if unbound else '')
            + '. Keep every --test-path: the binding is not relaxed.')
    argv = list(ctx.argv) if ctx.argv and ctx.argv[:2] == ['build', 'verify'] else None
    old = None
    if argv and '--argv-json' in argv[:-1]:
        try:
            old = json.loads(argv[argv.index('--argv-json') + 1])
        except ValueError:
            old = None
    if isinstance(old, list) and old and all(isinstance(a, str) for a in old):
        argv[argv.index('--argv-json') + 1] = json.dumps(old + [str(p) for p in unbound if p not in old])
        # Review M7: the fresh ID carries the refused one, so a second refusal never offers the same journaled ID.
        refused = argv[argv.index('--operation-id') + 1] if '--operation-id' in argv[:-1] else None
        operation = ctx.op('verify-bound', refused or item)
        if refused is not None:
            argv[argv.index('--operation-id') + 1] = operation
        else:
            argv += ['--operation-id', operation]
        if '--phase' in argv[:-1] and argv[argv.index('--phase') + 1] == 'green':
            # A GREEN must use its RED's argv: the extended argv needs a new RED first, never a changed GREEN.
            argv[argv.index('--phase') + 1] = 'red'
            for flag in ('--red-proof-id', '--red-run-id'):
                while flag in argv[:-1]:
                    at = argv.index(flag)
                    del argv[at:at + 2]
            note += (' A GREEN must use the argv of its RED, so record a new RED with this argv first, then GREEN with '
                     'the same argv and that RED.')
        return command(argv, {'--argv-json': {'needs': 'the refused argv with each unbound path added',
                                              'unbound_test_paths': [str(p) for p in unbound]}}, note=note)
    return command(['build', 'verify', '--root', ctx.root, '--run-id', ctx.run_id, '--attempt-id', ctx.attempt_id,
                    '--phase', 'red', '--argv-json', '<argv.json>',
                    *[part for path in (unbound or ['<test-path>']) for part in ('--test-path', str(path))],
                    '--target-id', '<target-id>', '--operation-id', ctx.op('verify-bound', ctx.argv and ' '.join(ctx.argv) or item)],
                   {'--argv-json': {'needs': 'the runner argv naming every --test-path',
                                    'unbound_test_paths': [str(p) for p in unbound]},
                    '--phase': {'needs': 'the phase that was refused (red or green)'},
                    '--test-path': {'needs': 'every declared test path, as before'}}, note=note)


def _argv_unbound(details, context):
    unbound = details.get('unbound_test_paths') if isinstance(details.get('unbound_test_paths'), list) else []
    if details.get('source') == 'argv-json':
        return [_verify_again(details, context, unbound)]
    why = ('Name each declared test path as an argv token of verification_command.argv'
           + (f' (unbound: {", ".join(str(p) for p in unbound)})' if unbound else '')
           + '; under -m unittest or the shipped v2 runner a package __init__.py is also bound by a positional module, '
             'target or .py path under it. The declared argv '
             'is part of the approved plan, so only an item amendment changes it.')
    ctx = _Ctx(context)
    if details.get('source') == 'extend-tests' and details.get('requested_by_finding'):
        # Task 27i (M5-F2): a reviewer-requested extension's added files already bind as trailing argv tokens, so what is
        # unbound is one of the item's own inputs. An item amendment changes the item hash every RED binds, which ends
        # the reviewer-requested lineage, so it is never this recovery.
        retry = [str(a) for a in ctx.argv] if ctx.argv and ctx.argv[:2] == ['build', 'extend-tests'] else None
        if retry and '--operation-id' in retry[:-1]:
            retry[retry.index('--operation-id') + 1] = ctx.op('extend-tests-bound', details.get('item_id'))
        note = ('Name ' + (', '.join(str(p) for p in unbound) or 'the unbound paths') + ' inside a declared input that is '
                'already an argv token of verification_command.argv (for example its runner configuration), then declare '
                'the extension again. Do not amend the item: that changes the item hash the original RED binds and ends '
                'the reviewer-requested lineage.')
        if retry:
            return [command(retry, {'--input': {'unbound_test_paths': [str(p) for p in unbound]}}, note=note)]
        return [_extend_tests(details, context, note)]
    entries = _amend_item({**details, 'code': 'argv'}, context, why)
    if details.get('source') == 'extend-tests' and ctx.argv and ctx.argv[:2] == ['build', 'extend-tests']:
        # The declared argv is part of the approved plan, so only an item amendment changes it (a person approves it on
        # an enforced run). The agent's own step: name the path inside a declared input that is already an argv token
        # (a runner configuration, for example), then declare the same extension again.
        retry = [str(a) for a in ctx.argv]
        if '--operation-id' in retry[:-1]:
            retry[retry.index('--operation-id') + 1] = ctx.op('extend-tests-bound', details.get('item_id'))
        entries = [command(retry, {'--input': {'unbound_test_paths': [str(p) for p in unbound]}},
                           note='Name ' + ', '.join(str(p) for p in unbound) + ' inside a declared input that is already '
                                'an argv token of verification_command.argv (for example its runner configuration), '
                                'then declare the extension again. Otherwise the declared argv must change: amend the '
                                'item (next entry).')] + entries
    return entries


def _argv_outside_repository(details, context):
    """Task 27h (ruling HA1): a file the verify argv names lies outside the repository. Commit it into the project and
    name it by its repository path: in this --argv-json (a RED again when GREEN was refused), or in the declared
    verification_command by an item amendment."""
    paths = [str(p) for p in details.get('paths') or []] if isinstance(details.get('paths'), list) else []
    why = ('Commit ' + (', '.join(paths) if paths else 'the runner') + ' into the project repository (a reviewed commit), '
           'then name it by its repository-relative path. A file outside the repository cannot be bound or reviewed. '
           'Never point the argv at a copy outside the project.')
    if details.get('source') != 'argv-json':
        return _amend_item({**details, 'code': 'argv-outside'}, context,
                           why + ' The declared argv is part of the approved plan, so only an item amendment changes it.')
    ctx = _Ctx(context)
    item = details.get('item_id') if isinstance(details.get('item_id'), str) else ctx.item_id or '<item-id>'
    argv = list(ctx.argv) if ctx.argv and ctx.argv[:2] == ['build', 'verify'] else None
    if argv is None:
        argv = ['build', 'verify', '--root', ctx.root, '--run-id', ctx.run_id, '--attempt-id', ctx.attempt_id,
                '--phase', 'red', '--argv-json', '<argv.json>', '--test-path', '<test-path>', '--target-id', '<target-id>']
    else:
        if '--argv-json' in argv[:-1]:
            argv[argv.index('--argv-json') + 1] = '<argv.json>'
        if '--phase' in argv[:-1] and argv[argv.index('--phase') + 1] == 'green':
            argv[argv.index('--phase') + 1] = 'red'
            for flag in ('--red-proof-id', '--red-run-id'):
                while flag in argv[:-1]:
                    at = argv.index(flag)
                    del argv[at:at + 2]
            why += ' A GREEN must use the argv of its RED, so record a new RED with this argv first.'
    refused = argv[argv.index('--operation-id') + 1] if '--operation-id' in argv[:-1] else None
    operation = ctx.op('verify-in-repo', refused or item)
    if refused is not None:
        argv[argv.index('--operation-id') + 1] = operation
    else:
        argv += ['--operation-id', operation]
    return [command(argv, {'--argv-json': {'needs': 'the refused argv with each outside file replaced by its committed '
                                                    'repository-relative path', 'outside_paths': paths}}, note=why)]


def _package_again(details, context, why, role=None):
    """Task 27h (CX3-F4, W7-F2): prepare the review package again at the full current HEAD of each repository."""
    ctx = _Ctx(context)
    item = details.get('item_id') if isinstance(details.get('item_id'), str) else None
    role = role or (details.get('role') if details.get('role') in ('item', 'branch', 'acceptance')
                    else 'item' if item else 'branch')
    argv = ['review', 'package', '--root', ctx.root, '--run-id', ctx.run_id, '--role', role,
            *(['--item', item] if item else []), '--repositories-json', '<repositories.json>',
            '--operation-id', ctx.op('package-again', details.get('package_hash') or details.get('repo_id') or role)]
    return command(argv, {'--repositories-json': {
        'needs': 'each repository location, base and head as full commit ids (git rev-parse), head the current HEAD'}},
        note=why)


def _acceptance_not_ready(details, context):
    """Task 27j item 3 (CX5-F1): `run accept` before the gate reaches acceptance. Each open mandatory finding is closed
    first (read it, correct it, review again); each review scope whose coverage is not complete (stale after a later
    round, say) gets a new package and a review from every required perspective; then run accept again."""
    ctx = _Ctx(context)
    out = []
    findings = [str(f) for f in details.get('blocking_findings') or [] if isinstance(f, (str, int))]
    if findings:
        out.append(command(['run', 'inspect', '--root', ctx.root, '--run-id', ctx.run_id],
                           note='Open mandatory findings block acceptance: ' + ', '.join(findings) + '. Read each '
                                "finding's requested_correction, make that correction (a new attempt of the affected item "
                                'or `build extend-tests`), then review again: a finding closes only when a later review '
                                'disposes of it as resolved, or the person decides it.'))
    for scope in details.get('stale_reviews') or []:
        if not isinstance(scope, dict) or scope.get('role') not in ('item', 'branch'):
            continue
        reasons = ', '.join(str(r) for r in scope.get('reason_codes') or []) or 'coverage incomplete'
        out.append(_package_again(scope, context, 'The ' + scope['role'] + ' review'
                                  + (' of ' + str(scope['item_id']) if scope.get('item_id') else '') + ' is not current ('
                                  + reasons + '). Prepare its package again, dispatch every required perspective and '
                                  'record each report, then run accept again.', role=scope['role']))
    for item in details.get('unverified_items') or []:
        out.append(command(['run', 'reverify', '--root', ctx.root, '--run-id', ctx.run_id, '--item', str(item),
                            '--operation-id', ctx.op('reverify', str(item))],
                           note='Item ' + str(item) + ' has no current proof: reverify it (GREEN, then run result), one '
                                'item at a time.'))
    if not out:
        out.append(command(['run', 'status', '--root', ctx.root, '--run-id', ctx.run_id],
                           note='The gate is at ' + str(details.get('stage')) + ', not acceptance: finish that stage first.'))
    return out


_acceptance_not_ready.scope, _acceptance_not_ready.ids, _acceptance_not_ready.invariant = (
    'run', ('run_id', 'stage', 'blocking_findings', 'unverified_items'), False)


def _acceptance_review_required(details, context):
    return [_package_again(details, context, 'run accept binds a fresh, passing acceptance review of the package it names. '
                           'Prepare the acceptance package, dispatch and record its review, then run accept with that '
                           'package_hash.', role='acceptance')]


_acceptance_review_required.scope, _acceptance_review_required.ids, _acceptance_review_required.invariant = (
    'run', ('run_id', 'package_hash'), False)


def _acceptance_input_invalid(details, context):
    ctx = _Ctx(context)
    option = details.get('option') if details.get('option') in ('--report-json', '--repositories-json') else '--report-json'
    fix = {k: details[k] for k in ('field', 'requirement_ids', 'repo_ids', 'repo_id', 'head') if k in details}
    return [command(ctx.rerun(), {option: {'fix': 'as the refusal message names', **fix}},
                    note='Correct ' + option + ' as the refusal names, then run accept again.')]


_acceptance_input_invalid.scope, _acceptance_input_invalid.ids, _acceptance_input_invalid.invariant = (
    'run', ('run_id', 'field', 'repo_id'), False)


def _acceptance_repository_unreadable(details, context):
    """Task 27j round 1 (I3): git or a repository path failed while run accept read the reviewed repositories."""
    repos = ', '.join(str(r) for r in details.get('repo_ids') or []) or 'the reviewed repository'
    return [_package_again({}, context, 'run accept could not read ' + repos + ' (' + str(details.get('cause') or 'error')
                           + '). Repair the repository first: the checkout must exist at its recorded location, git must '
                           'run there, and no untracked path may leave it through a link. Then prepare the acceptance '
                           'package again, dispatch and record its review, and run accept with that package.',
                           role='acceptance')]


_acceptance_repository_unreadable.scope, _acceptance_repository_unreadable.ids, _acceptance_repository_unreadable.invariant = (
    'run', ('run_id', 'repo_ids'), False)


def _acceptance_package_stale(details, context):
    changed = [str(k) for k in details.get('changed') or []] if isinstance(details.get('changed'), list) else []
    return [_package_again(details, context, 'The acceptance package changed after it was prepared ('
                           + (', '.join(changed) or 'its inputs') + '). Prepare a new acceptance package, dispatch '
                           'and record its review, then run accept again with that package.', role='acceptance')]


def _review_head_not_verified(details, context):
    return [_package_again(details, context, 'The package was prepared with a head that is not the full current HEAD '
                           f'of {details.get("repo_id") or "the repository"}, so it can never be recorded against. '
                           'Prepare it again with full commit ids, then dispatch and record the review of that package.')]


def _review_revision_abbreviated(details, context):
    ctx = _Ctx(context)
    full = details.get('full') if isinstance(details.get('full'), str) else None
    why = (f"Give {details.get('repo_id')} {details.get('field')} as its full commit id"
           + (f' ({full})' if full else ' (git rev-parse --verify <rev>^{commit})') + ', then prepare the package again.')
    argv = ctx.rerun()
    return [command(argv, {'--repositories-json': {'fix': why, 'repo_id': details.get('repo_id'),
                                                   'field': details.get('field'), **({'full': full} if full else {})}},
                    note=why)]


def _review_repository_incomplete(details, context):
    ctx = _Ctx(context)
    missing = [str(k) for k in details.get('missing') or []] if isinstance(details.get('missing'), list) else []
    why = (f"Each repository in --repositories-json needs location, base and head (full commit ids); "
           f"{details.get('repo_id') or 'a repository'} lacks {', '.join(missing) or 'one of them'}.")
    return [command(ctx.rerun(), {'--repositories-json': {'fix': why, 'missing': missing}}, note=why)]


def _review_tool_unconfirmed(details, context):
    ctx = _Ctx(context)
    # Round 1 (minor 8): the attestation is never handed out in the argv; the reviewer's confirmation supplies it.
    return [command(ctx.rerun(), {'--tool-available': {'needs': 'add this flag only when the reviewer confirms it had its '
                                                                'independent review tooling'}},
                    note='Record the review again adding --tool-available, which attests that the reviewer had its '
                         'independent review tooling. Never add it for a reviewer that did not.')]


def _implementer_model_undeclared(details, context):
    """Task 27h (CX2-F2, ruling HB5): the implementer binding's host attach is refreshed with declared_model (the AU4
    route, added once), then the proposal is prepared again; or, only when the host cannot know its own model, the
    proposal is prepared with the explicit opt-out it then states."""
    ctx = _Ctx(context)
    binding = details.get('binding_id') if isinstance(details.get('binding_id'), str) else '<binding-id>'
    attach_entry = command(['host', 'attach', '--root', ctx.root, '--file', '<attachment.json>', '--loaded-release', '<release>',
                            '--operation-id', ctx.op('declare-model', binding)],
                           {'--file': {'schema': 'host-attachment', 'binding_id': binding, 'refresh': True,
                                       **({'revision': details['revision']} if type(details.get('revision')) is int else {}),
                                       'declared_model': "the implementer host's own model ID (it is labeled declared, "
                                                         'never observed, and cannot change later)'}},
                           then=ctx.rerun(),
                           note='Refresh the implementer attachment with declared_model, then prepare the proposal again.')
    argv = ctx.rerun()
    if argv[:2] == ['review', 'model-proposal'] and '--implementer-model-unknown' not in argv:
        argv = argv + ['--implementer-model-unknown']
    opt_out = command(argv, {'--implementer-model-unknown': {'needs': 'the host genuinely cannot know its own model'}},
                      note='Only when the host cannot know its own model: the proposal the person approves then says the '
                           'implementer model is unknown by the host\'s own statement.')
    return [attach_entry, opt_out]


def _proposal_not_issued(details, context):
    """Task 27h round 1 (HC1): prepare the proposal again; the person approves that one, then it is authorized."""
    ctx = _Ctx(context)
    return [command(['review', 'model-proposal', '--root', ctx.root, '--run-id', ctx.run_id, '--input', '<selection.json>'],
                    {'--input': {'schema': 'review-model-selection',
                                 'needs': 'the same selection (or shipped mapping input) as before, with --binding-id '
                                          "naming the run's active implementer binding"}},
                    note='Prepare the proposal again and show it, unchanged, to the person; record their approval of that '
                         'exact proposal with review authorize-model. Never edit a proposal\'s rationale or independence.')]


def _interpreter_forbidden(details, context):
    return _amend_item({**details, 'code': 'interpreter'}, context,
                       'Run a script or module instead of an inline interpreter in verification_command.argv, or list '
                       f'{details.get("interpreter") or "the interpreter"} in the hardening configuration interpreter_allow.')


def _env_allow_invalid(details, context):
    if details.get('reason') == 'missing':
        return _amend_item({**details, 'code': 'env'}, context,
                           'Add env_allow to verification_command (a list of environment variable names; [] for none).')
    return _amend_item({**details, 'code': 'env'}, context,
                       'Make verification_command.env_allow a list of distinct environment variable names and '
                       'report_format json or junit.')


def _gate_configure(note):
    def build(details, context):
        ctx = _Ctx(context)
        gate = details.get('gate_id') if isinstance(details.get('gate_id'), str) else '<gate-id>'
        return [command(['harden', 'configure', '--root', ctx.root, '--input', '<harden-configure.json>',
                         '--operation-id', ctx.op('harden', gate)],
                        {'--input': {'schema': 'harden-configure', 'run_id': ctx.run_id, 'gate_id': gate}},
                        then=['run', 'preflight', '--root', ctx.root, '--run-id', ctx.run_id], note=note)]
    return build


def _gate_reconfigure(details, context):
    """Preflight found a gate whose runner differs from the recorded one: record the run's own configuration again."""
    ctx = _Ctx(context)
    gate = details.get('gate_id') if isinstance(details.get('gate_id'), str) else None
    return [command(['harden', 'configure', '--root', ctx.root, '--reuse-run-config', ctx.run_id, '--actor-id', '<actor-id>',
                     '--operation-id', ctx.op('harden-reconfigure', gate)],
                    {'--actor-id': {'needs': ACTOR_NEEDS}},
                    then=['run', 'preflight', '--root', ctx.root, '--run-id', ctx.run_id],
                    note=(f'The runner of gate {gate} differs from the recorded one. ' if gate else '') +
                         'This records the current runners and keeps the proofs of gates whose runner and configuration are '
                         'unchanged; restore the configured runner instead if the change was not intended.')]


def _protected_uncommitted(details, context):
    ctx = _Ctx(context)
    paths = details.get('paths') if isinstance(details.get('paths'), list) else []
    named = ', '.join(str(p) for p in paths)
    if details.get('stage') == 'before-protection':
        return [command(['enforcement', 'protect-inventory', '--root', ctx.root, '--input', '<inventory.json>',
                         '--operation-id', ctx.op('protect-inventory')],
                        {'--input': {'schema': 'protect-inventory', 'run_id': ctx.run_id}},
                        note=f'Commit these paths with git ({named}), then run this command again.')]
    steps = _protected_change(details, context)  # the approval flow PROTECTED_CHANGE_BLOCKED uses, in its order
    again = ['run', 'preflight', '--root', ctx.root, '--run-id', ctx.run_id]
    for step, following in zip(steps, [s['argv'] for s in steps[1:]] + [again]):
        step['then'] = following
    steps[0]['note'] = ('Only if the change is intended, and only with this whole sequence: propose it, have it independently '
                        'reviewed, approve it, and only then commit it with git. A commit alone leaves it unapproved.')
    steps[-1]['note'] = 'Commit the approved change with git last, then run the preflight check again.'
    return [command(again, {}, note=f'Restore the protected paths to their committed content with git ({named}), '
                                    'then run this check again. This is the alternative to the sequence below.'), *steps]


def _runner_report(details, context):
    ctx = _Ctx(context)
    return [command(['run', 'preflight', '--root', ctx.root, '--run-id', ctx.run_id], {},
                    note='Make the runner emit devflow-test-report-v2 rows with failure_phase, or JUnit failures with a '
                         'shipped assertion marker (skills/build-work/GUIDE.md#runner-report-formats), then check again.')]


RECOVERY = {
    'ACTION_BLOCKED': _action_blocked,
    'SPEC_NOT_APPROVED': _spec_approval,
    'SPEC_APPROVAL_STALE': _spec_approval,
    'PLAN_STALE': _plan_stale,
    'CONTEXT_BUDGET_EXCEEDED': _limit_with_approval('context.brief_max_bytes'),
    'BINDING_DETACHED': _attach_binding,
    'HOOK_OUTPUT_OVERFLOW': _limit_setting('hook.wire_max_bytes'),
    'HOOK_INPUT_OVER_LIMIT': _limit_setting('claude_adapter.io_max_bytes'),
    'HOOK_OUTPUT_OVER_LIMIT': _limit_setting('claude_adapter.io_max_bytes'),
    'TEST_INTEGRITY_BLOCKED': _test_integrity,
    'PROTECTED_CHANGE_BLOCKED': _protected_change,
    'GATE_RUNNER_CHANGED': _gate_runner,
    'REVIEW_AUTHORIZATION_BLOCKED': _review_authorization,
    'WORKER_BACKEND_CHANGED': _worker_backend, 'BACKEND_PIN_SUPERSEDED': _pin_superseded,
    'TEST_EXTENSION_BLOCKED': _extension_blocked,
    'HUMAN_APPROVAL_REQUIRED': _approval_required,
    'HUMAN_APPROVAL_INVALID': _approval_invalid,
    'SETTINGS_INVALID': _settings_invalid,
    'SETTINGS_UNAVAILABLE': _settings_unavailable,
    'LIMIT_ABOVE_HARD_BOUND': _limit_hard_bound,
    'LIMIT_ABOVE_EFFECTIVE': _limit_override,
    'REVIEW_RECORD_LIMIT': _limit_override,
    'NATIVE_PROMPT_OVER_LIMIT': _prompt_over_limit, 'NATIVE_TIMEOUT': _native_timeout,
    'SPEC_PAIR_OVER_LIMIT': _limit_setting('repository.read_max_bytes'),
    'CONTEXT_SOURCE_OVER_LIMIT': _limit_setting('repository.read_max_bytes'),
    'INVALID_GOVERNING_DOCS': _governing_docs,
    'NATIVE_CONTEXT_OVERFLOW': _limit_with_approval('review.reviewer_prompt_max_bytes', shorten=True),
    # Task 27i-3: DevFlow's own fixed reviewer brief does not fit the setting; only the setting can change (never shorten).
    'REVIEWER_BRIEF_OVER_LIMIT': _limit_with_approval('review.reviewer_prompt_max_bytes'),
    'VERIFICATION_DECLARATION_MISSING': _declaration_missing, 'VERIFY_ARGV_UNBOUND': _argv_unbound,
    'VERIFY_ARGV_OUTSIDE_REPOSITORY': _argv_outside_repository, 'NATIVE_HOME_CHANGED': _native_home_changed,
    'ACCEPTANCE_PACKAGE_STALE': _acceptance_package_stale, 'ACCEPTANCE_NOT_READY': _acceptance_not_ready,
    'ACCEPTANCE_REVIEW_REQUIRED': _acceptance_review_required, 'ACCEPTANCE_INPUT_INVALID': _acceptance_input_invalid,
    'ACCEPTANCE_REPOSITORY_UNREADABLE': _acceptance_repository_unreadable, 'REVIEW_HEAD_NOT_VERIFIED': _review_head_not_verified,
    'REVIEW_REVISION_ABBREVIATED': _review_revision_abbreviated, 'REVIEW_REPOSITORY_INCOMPLETE': _review_repository_incomplete,
    'REVIEW_TOOL_UNCONFIRMED': _review_tool_unconfirmed, 'IMPLEMENTER_MODEL_UNDECLARED': _implementer_model_undeclared,
    'REVIEW_PROPOSAL_NOT_ISSUED': _proposal_not_issued,
    'VERIFY_INTERPRETER_FORBIDDEN': _interpreter_forbidden, 'ENV_ALLOW_INVALID': _env_allow_invalid,
    'REUSE_RUN_CONFIG_UNAVAILABLE': _reuse_unavailable, 'ACTOR_REQUIRED': _actor_required,
    'GATE_RUNNER_UNRESOLVED': _gate_configure('Make the gate command resolvable (install it, fix the repository path, PATH or env_allow), then record it.'),
    'GATE_RUNNER_HASH_DIFFERS': _gate_reconfigure,
    'PROTECTED_PATHS_UNCOMMITTED': _protected_uncommitted, 'RUNNER_REPORT_UNSTRUCTURED': _runner_report,
    # Host hook decisions that repair the attachment or name the run state to read.
    'CONTROL_ROOT_UNAVAILABLE': _reattach, 'NOT_ATTACHED': _reattach, 'ATTACHMENT_NOT_DISCOVERED': _reattach,
    'LOCATOR_MISSING': _reattach, 'LOCATOR_ROOT_MISMATCH': _reattach, 'LOCATOR_BINDING_MISMATCH': _reattach,
    'PROJECT_BINDING_MISMATCH': _reattach, 'TASK_MAPPING_UNAVAILABLE': _reattach, 'STALE_BINDING': _stale_binding,
    'REVIEW_MODEL_BLOCKED': _review_model_blocked,
    'REVIEWER_ROLE_IDENTITY_CONFLICT': _role_identity_conflict,
    'VERIFICATION_COMMAND_UNDECLARED': _verification_command_undeclared,
    'TEST_QUALITY_BLOCKED': _test_quality_blocked, 'IMPLEMENTATION_CONTRACT_BLOCKED': _contract_blocked,
    'FINDING_INDEX_BLOCKED': _finding_index_blocked,
    'RELEASE_MISMATCH': _reattach, 'RUN_UNAVAILABLE': _reattach,
    'REPAIR_LEASE_ACTIVE': _repair_status, 'ATTEMPT_ACTIVE': _attempt_active, 'ITEM_INELIGIBLE': _item_ineligible,
    'NO_ELIGIBLE_WORK': _no_eligible_work, 'REVIEW_COVERAGE_INCOMPLETE': _review_coverage_incomplete, 'NATIVE_MESSAGE_EVIDENCE_INVALID': _native_evidence_invalid,
    'ATTEMPT_TOKEN_INVALID': _attempt_token_invalid, 'INVALID_EVENT': _invalid_event,
    'NATIVE_UNAVAILABLE': _native_unavailable, 'NESTED_SANDBOX_UNAVAILABLE': _nested_sandbox,
    'ITEM_REVIEW_SUPERSEDED': _item_review_superseded, 'REVIEW_INPUT_PATHS_INVALID': _review_input_paths, 'FINDING_CLOSURE_BLOCKED': _finding_closure_blocked, 'ORACLE_REVIEW_REQUIRED': _oracle_review_required, 'PATH_ACCESS_DENIED': _path_access, 'PATH_UNAVAILABLE': _path_access,
    'ACTIVE_ATTEMPT': _run_status, 'TASK_ATTEMPT_STALE': _run_status, 'FINAL_PROOF_REQUIRED': _run_status,
    'VERIFIED_RESULT_REQUIRED': _run_status,
}

from . import recovery_catalog  # noqa: E402  (the catalog builds on the primitives above)

for _code, _builder in recovery_catalog.CATALOG.items():
    RECOVERY.setdefault(_code, _builder)
INTERNAL_INVARIANTS = frozenset(recovery_catalog.INTERNAL)
SCOPE_FIELDS = {'run': ('run_id',), 'proof': ('item_id', 'run_id'), 'repair': ('run_id',), 'review': ('run_id',),
                'enforcement': ('run_id',), 'pr': ('run_id',), 'host': ('binding_id',), 'native': ('binding_id',)}
BLOCKER_FIELDS = {code: tuple(getattr(builder, 'ids', ())) or SCOPE_FIELDS.get(getattr(builder, 'scope', None), ())
                  for code, builder in RECOVERY.items()}
BLOCKER_FIELDS.update({
    # blocker_ids: a refusal that names its gate (AL2, AL4); paths and attempt_id: the lineage refusals (review N1, AP8)
    'TEST_INTEGRITY_BLOCKED': ('field', 'item_id', 'blocker_ids', 'paths', 'attempt_id'),
    'PROTECTED_CHANGE_BLOCKED': ('changed_paths', 'observation_hash', 'protected_content_hash'),
    'GATE_RUNNER_CHANGED': ('gate_ids',),
    'REVIEW_AUTHORIZATION_BLOCKED': ('run_id',),
    'ADVERSARIAL_REVIEW_BLOCKED': ('package_hash', 'field', 'finding_id'), 'TEST_QUALITY_BLOCKED': ('field', 'item_id', 'run_id', 'target_ids', 'behavior_id', 'red_proof_id'),
    'EFFECT_BLOCKED': ('policy_hash',), 'FINDING_INDEX_BLOCKED': ('finding_id',), 'STALE_STATE': ('run_id', 'expected_config_hash'), 'EFFECT_POLICY_BLOCKED': ('policy_hash',),
    'REVIEW_PREPARATION_CHANGED': ('question_ids', 'changed', 'item_id'),
    'REVIEW_DISPATCH_BLOCKED': ('blocker_ids',),
    'HOOK_OUTPUT_OVERFLOW': ('limit',),
    'GATE_RUNNER_UNRESOLVED': ('gate_id',), 'GATE_RUNNER_HASH_DIFFERS': ('gate_id',),
    'PROTECTED_PATHS_UNCOMMITTED': ('paths',), 'VERIFY_ARGV_UNBOUND': ('unbound_test_paths',),
    'VERIFY_ARGV_OUTSIDE_REPOSITORY': ('paths',), 'ACCEPTANCE_PACKAGE_STALE': ('package_hash', 'changed'),
    'REVIEW_HEAD_NOT_VERIFIED': ('repo_id',), 'REVIEW_REVISION_ABBREVIATED': ('repo_id', 'field'),
    'REVIEW_REPOSITORY_INCOMPLETE': ('repo_id', 'missing'), 'REVIEW_TOOL_UNCONFIRMED': ('flag',),
    'IMPLEMENTER_MODEL_UNDECLARED': ('binding_id', 'host', 'run_id'), 'REVIEW_PROPOSAL_NOT_ISSUED': ('run_id', 'proposal_hash'),
    'VERIFICATION_DECLARATION_MISSING': ('item_id',), 'ENV_ALLOW_INVALID': ('item_id',),
    'VERIFY_INTERPRETER_FORBIDDEN': ('item_id',), 'REUSE_RUN_CONFIG_UNAVAILABLE': ('run_id',), 'ACTOR_REQUIRED': ('run_id',),
    'WORKER_BACKEND_CHANGED': ('host',), 'BACKEND_PIN_SUPERSEDED': ('host',),
    'TEST_EXTENSION_BLOCKED': ('item_id',), 'PROTECTION_INVENTORY_REQUIRED': ('repo_ids', 'repo_id'), 'STALE_BINDING': ('binding_id',), 'REVIEWER_ROLE_IDENTITY_CONFLICT': ('role', 'perspective'), 'REVIEW_MODEL_BLOCKED': ('field',), 'GATE_ENV_NOT_ALLOWED': ('names',), 'CONTEXT_SECTION_UNAVAILABLE': ('heading',),
    'CONTEXT_BUDGET_EXCEEDED': ('artifact_id',), 'DOCUMENT_APPROVAL_REQUIRED': ('repo_id', 'path'),
    'HOOK_REFERENCE_INVALID': ('field',), 'HUMAN_APPROVAL_INVALID': ('subject_hash',), 'HUMAN_APPROVAL_REQUIRED': ('subject_hash',),
    'ISSUE_POLICY_SELECTION_REQUIRED': ('operation_id', 'sequence'), 'SETTINGS_INVALID': ('field', 'path'),
})
BLOCKER_FIELD_PREFIX = {'gate_ids': 'gate-runner', 'gate_id': 'gate', 'changed_paths': 'protected-path', 'paths': 'path',
                        'observation_hash': 'observation', 'protected_content_hash': 'content', 'field': 'field',
                        'item_id': 'item', 'run_id': 'run', 'unbound_test_paths': 'test-path', 'host': 'host', 'limit': 'limit',
                        'names': 'env', 'heading': 'heading', 'artifact_id': 'artifact', 'repo_id': 'repository',
                        'operation_id': 'operation', 'sequence': 'sequence', 'subject_hash': 'subject', 'binding_id': 'binding',
                        'question_ids': 'question', 'changed': 'binding-changed',
                        'role': 'role', 'perspective': 'perspective', 'repo_ids': 'repository', 'target_ids': 'target'}

SCOPES = {'SPEC_NOT_APPROVED': 'spec', 'SPEC_APPROVAL_STALE': 'spec', 'PLAN_STALE': 'plan', 'BINDING_DETACHED': 'binding',
          'TEST_INTEGRITY_BLOCKED': 'test-integrity', 'PROTECTED_CHANGE_BLOCKED': 'protected-change',
          'GATE_RUNNER_CHANGED': 'gate-runner', 'REVIEW_AUTHORIZATION_BLOCKED': 'review-authorization',
          'WORKER_BACKEND_CHANGED': 'worker-backend', 'BACKEND_PIN_SUPERSEDED': 'worker-backend', 'SETTINGS_UNAVAILABLE': 'settings'}


def _scope_of(code):
    return SCOPES.get(code) or getattr(RECOVERY.get(code), 'scope', None) or 'refusal'


def _field_ids(code, details, context):
    ids = []
    for field in BLOCKER_FIELDS.get(code, ()):
        value = details.get(field)
        if value in (None, '', []):
            value = context.get(field) if isinstance(context, dict) else None
        values = value if isinstance(value, list) else [value]
        prefix = 'proof-field' if (code, field) == ('TEST_INTEGRITY_BLOCKED', 'field') else \
            BLOCKER_FIELD_PREFIX.get(field, field.replace('_', '-'))
        for item in sorted(values) if field == 'gate_ids' else values:
            if isinstance(item, (str, int)) and not isinstance(item, bool) and str(item):
                text = str(item)[:12] if field.endswith('_hash') else str(item)
                ids.append(f'{prefix}:{text}')
    return ids


def blocker_ids_for(code, details, context=None):
    """The specific blocker IDs: those the refusal already names, else derived from its BLOCKER_FIELDS, else from its details."""
    existing = details.get('blocker_ids')
    if isinstance(existing, list) and existing and all(isinstance(b, str) and b for b in existing):
        return list(existing)
    if isinstance(details.get('limit'), str) and details['limit']:
        return ['limit:' + details['limit']]
    if isinstance(details.get('approval_kind'), str) and details['approval_kind']:
        return [f"approval:{details['approval_kind']}:{str(details.get('subject_hash', ''))[:12] or 'unsubmitted'}"]
    if code == 'SETTINGS_INVALID':
        return ['setting:' + str(details.get('field') or details.get('path') or 'file')]
    ids = _field_ids(code, details, context)
    return ids or [f"{_scope_of(code)}:{code}"]


TOKEN = re.compile(r'^<[a-z0-9][a-z0-9._-]*>$')
PLACEHOLDER_SOURCES = {
    '<new-run-id>': 'a run id you choose that no run uses', '<repo-id>': 'the id to register the repository under',
    '<repository-path>': 'the absolute path of the repository checkout', '<repository>': 'the repository id or path the command names',
    '<plan.json>': 'the plan file you write (schema plan)', '<spec.json>': 'the specification file you write',
    '<package-hash>': 'package_hash printed by review package', '<reviewer-actor-id>': 'the actor id of the independent reviewer',
    '<invocation-ref>': 'the reviewer invocation reference recorded for the review', '<report.json>': 'the review report file you write',
    '<repositories.json>': 'the repositories file you write (repo ids and locations of the run)', '<proposal-id>': 'proposal_id from build test-change list',
    '<confirm-hash>': 'the exact hash printed by the previous step', '<approving-human>': 'the id of the person who approves',
    '<finding-id>': 'the id of the finding in run status', '<authorization.json>': 'the authorization file the person provides',
    '<task-id>': 'the actual host task id (host status lists mapped tasks)', '<session-id>': 'the actual host session id',
    '<original-operation-id>': 'the operation id the interrupted maintenance used', '<actor-id>': 'your own actor id',
    '<manifest.json>': 'the verified delivery manifest file', '<actual-result.json>': 'the actual delivery result file',
    '<stage>': 'the stage name the plan defines', '<release>': 'the installed release descriptor',
    '<attachment.json>': 'the host attachment file you write', '<attempt-id>': 'the active attempt id (run status)',
    '<test-argv.json>': 'the test command argv file', '<test-path>': 'the item test file path from its contract',
    '<target-id>': 'the target id from the item contract', '<red-proof-id>': 'the id of the retained RED proof',
    '<patch-file>': 'the patch file with the intended change', '<reason>': 'why the change is needed',
    '<session>': 'the standalone review session directory', '<review-id>': 'the review_id of the latest review (run status)',
    '<harden-configure.json>': 'the gate configuration file you write', '<delegation.json>': 'the delegation request file you write',
}


def declare(entries):
    """Every ``<placeholder>`` in an entry's argv or ``then`` is named in ``inputs`` with what to supply (context
    placeholders such as <root> are resolved by ``fill`` instead)."""
    for entry in entries:
        if not isinstance(entry, dict) or not isinstance(entry.get('inputs', {}), dict):
            continue
        inputs = entry.get('inputs') if isinstance(entry.get('inputs'), dict) else {}
        for key in ('argv', 'then'):
            row = entry.get(key)
            for index, token in enumerate(row if isinstance(row, list) else []):
                if not (isinstance(token, str) and TOKEN.match(token)) or token in PLACEHOLDERS:
                    continue
                flag = row[index - 1] if key == 'argv' and index and str(row[index - 1]).startswith('--') else None
                if token in inputs or (flag and flag in inputs):
                    continue
                inputs[flag or token] = {'needs': PLACEHOLDER_SOURCES.get(token, 'the value that replaces ' + token +
                                                                          ', from the refusal or the run state')}
                entry['inputs'] = inputs
    return entries


def recovery_for(code, details, context):
    builder = RECOVERY.get(code)
    if builder is None:
        return []
    try:
        return declare(builder(details if isinstance(details, dict) else {}, context if isinstance(context, dict) else {}))
    except Exception:  # pure data on a refusal path: a builder fault never replaces the refusal
        return []


def attach(code, details, context):
    """``details`` plus ``blocker_ids`` and ``recovery``. A code without a builder is returned unchanged."""
    details = details if isinstance(details, dict) else {}
    try:
        existing = details.get('recovery')
        if isinstance(existing, list) and existing and all(isinstance(e, dict) for e in existing):
            entries = fill(existing, context)  # a policy decision already built its own
            extra = {}
        else:
            entries = fill(cap(recovery_for(code, details, context), context), context)
            extra = {'recovery_hint': existing} if isinstance(existing, str) else {}
        if not entries:
            return dict(details)
        return {**details, **extra, 'blocker_ids': blocker_ids_for(code, details, context), 'recovery': entries}
    except Exception:
        return dict(details)


def decorate_blocked(decision, context):
    """``blocker_ids``, ``blockers`` and ``recovery`` on a blocked decision, built from its reason_code like a refusal's.
    A reason code without a builder (a free repair stop code) still names the read of the repair state."""
    try:
        code = decision.get('reason_code')
        if not isinstance(code, str) or not code:
            return decision
        if code not in RECOVERY:
            ctx = _Ctx(context)
            entries = fill(declare([command(['repair', 'status', '--root', ctx.root, '--run-id', ctx.run_id], {},
                                            note='Read why repair stopped (' + code + '), then decide with the user.')]), context)
            out = {**decision, 'blocker_ids': decision.get('blocker_ids') or ['repair-stop:' + code], 'recovery': entries}
        else:
            out = attach(code, decision, context)
        if 'blockers' not in out and out.get('blocker_ids'):
            out['blockers'] = list(out['blocker_ids'])
        return out
    except Exception:
        return decision


def hook_attach(code, details, context):
    """``attach`` for a hook decision: a code without a builder still names the read-only check that shows its state."""
    attached = attach(code, details, context)
    if attached.get('recovery'):
        return attached
    try:
        base = dict(details) if isinstance(details, dict) else {}
        blockers = base.get('blocker_ids')
        if not (isinstance(blockers, list) and blockers):
            blockers = [f"{_scope_of(code) if code in RECOVERY else 'hook'}:{code}"]
        return {**base, 'blocker_ids': blockers, 'recovery': fill(_host_check(base, context), context)}
    except Exception:
        return dict(details) if isinstance(details, dict) else {}


def render(entries):
    """One line per entry, for a person or the adapter's stderr."""
    lines = []
    for entry in entries or []:
        if isinstance(entry, str):  # a denial recorded before recovery entries were structured
            lines.append(entry)
            continue
        kind = entry.get('kind')
        if kind == 'command':
            line = 'Run: devflow ' + shlex.join(entry['argv'])
            if entry.get('inputs'):
                line += ' (write ' + ', '.join(f'{name} {_brief(value)}' for name, value in entry['inputs'].items()) + ')'
        elif kind == 'human-decision':
            line = f"Needs the human decision {entry['decision']}, then run: devflow " + shlex.join(entry['argv'])
            if entry.get('supply'):
                line += ' (supply ' + entry['supply'] + ')'
        elif kind == 'settings-change':
            line = (f"Set {entry['key']} to {entry['value']} in {entry['file']} and commit it, then run: devflow "
                    + shlex.join(entry['then']))
        else:
            continue
        if entry.get('note'):
            line += ' -- ' + entry['note']
        lines.append(line)
    return '\n'.join(lines)


def _brief(value):
    if isinstance(value, dict):
        return ', '.join(f'{k}={v}' for k, v in value.items() if isinstance(v, (str, int)))
    return str(value)


# -- action policy blockers ---------------------------------------------------------------------------------------

def native_reservation_recovery(effect_id: str, binding_id, revision, context) -> dict:
    """Task 27g round 1: a native-dispatch reservation moves only through host native events, so the action it blocks is
    cleared by `host model-reconcile` with the person's attestation that the worker and its children stopped (never
    `enforcement effect-transition`); then the refused command runs again."""
    ctx = _Ctx(context)
    given = {'schema': 'model-reconciliation', 'invocation_id': effect_id,
             'needs': ["worker_stop_confirmation {approved: true, actor_id, reason, provenance {kind: 'user-message', ref}} "
                       'from the person who checked the worker and its children stopped']}
    if isinstance(binding_id, str) and binding_id:
        given['binding_id'] = binding_id
    if type(revision) is int:
        given['revision'] = revision
    return human('worker-stop-attestation',
                 ['host', 'model-reconcile', '--root', ctx.root, '--operation-id', ctx.op('reconcile', effect_id),
                  '--file', '<reconcile.json>'],
                 inputs={'--file': given}, then=ctx.rerun(),
                 note=f'The native dispatch {effect_id} still holds its reservation. Only the person attests that its worker '
                      'stopped; record the reconciliation, then run the refused command again.')


def action_recovery(blocker_ids, reasons, context):
    """Recovery entries for an action-policy denial, one per blocker ID (placeholders are filled at the writer)."""
    ctx = _Ctx(context)
    out = []
    for blocker in blocker_ids:
        if blocker.startswith('contract:'):
            code = blocker[len('contract:'):]
            if code == 'FIX_RATIONALE_REQUIRED':
                out.append(command(['review', 'rationale', '--root', ctx.root, '--run-id', ctx.run_id, '--input', '<rationale.json>',
                                    '--operation-id', ctx.op('rationale', blocker)],
                                   {'--input': {'schema': 'fix-rationale', 'item_id': ctx.item_id}}))
            else:
                out.append(command(['review', 'contract', '--root', ctx.root, '--run-id', ctx.run_id, '--input', '<contract.json>',
                                    '--operation-id', ctx.op('contract', blocker)],
                                   {'--input': {'schema': 'implementation-contract', 'item_id': ctx.item_id or '<item-id>'}}))
        elif blocker.startswith('effect:tool:'):
            out.append(command(['enforcement', 'reconcile-tool', '--root', ctx.root, '--input', '<reconcile.json>',
                                '--operation-id', ctx.op('reconcile', blocker)],
                               {'--input': {'schema': 'tool-reconciliation', 'effect_id': blocker[len('effect:'):]}}))
        elif blocker.startswith('effect:'):
            out.append(command(['enforcement', 'effect-transition', '--root', ctx.root, '--input', '<transition.json>',
                                '--operation-id', ctx.op('effect', blocker)],
                               {'--input': {'schema': 'effect-transition', 'effect_id': blocker[len('effect:'):]}}))
        else:
            out.append(command(['enforcement', 'answer', '--root', ctx.root, '--input', '<answer.json>',
                                '--operation-id', ctx.op('answer', blocker)],
                               {'--input': {'schema': 'clarification-answer', 'question_id': blocker}}))
    for reason in reasons:
        if reason == 'UNSUPPORTED_POLICY':
            out.append(command(['run', 'start', '--root', ctx.root, '--run-id', '<new-run-id>', '--operation-id', ctx.op('new-run')],
                               {'--run-id': {'new': True, 'why': 'this run records a policy version this release cannot evaluate'}},
                               note='Start a new run under the policy this release evaluates; keep this one for audit.'))
        elif reason == 'UNSUPPORTED_ACTION':
            out.append(command(['version'], {}, note='This release does not know the requested action: use the release that issued it, '
                                                     'or upgrade DevFlow (compare the version printed here).'))
    return cap(out, context)
