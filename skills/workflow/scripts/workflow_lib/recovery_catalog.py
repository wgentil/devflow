"""AUT-9: the recovery catalog. One builder per refusal code that has no hand-written builder in ``recovery``.

Pure data, like ``recovery``: nothing here reads settings, a repository or the journal, and a builder never raises. A
builder is made from a few families:

* ``fix``   the refused command is run again with its input file corrected (``inputs`` names what to correct), so a
            recovery is never the same command unchanged;
* ``arg``   the refused command is run again with one missing or wrong argument supplied;
* ``steps`` another command first (it creates, reads or reconciles what the refusal found missing), then ``then``;
* ``ask``   a named human decision (every kind is in ``recovery.DECISIONS``), then the command that records it.

Argument templates use ``$root``, ``$run_id``, ``$item_id``, ``$binding_id``, ``$revision``, ``$attempt_id``,
``$session`` and ``$op:<prefix>`` (a distinct operation ID), filled from the refused command's context. ``{name}`` in a
note is filled from the refusal's details. Codes whose recovery is only a read of the control root are the
``INTERNAL_INVARIANTS`` of ``recovery``: they signal a store or code defect, not a state the agent can repair by input.
"""
import re

from .recovery import ACTOR_NEEDS, DECISIONS, _Ctx, command, human

TOKENS = {'$root': 'root', '$run_id': 'run_id', '$binding_id': 'binding_id', '$revision': 'revision',
          '$attempt_id': 'attempt_id', '$task_id': 'task_id', '$session_id': 'session_id', '$project_dir': 'project_dir',
          '$session': 'session'}
RERUN, NEW_RUN = 'rerun', 'new-run'  # what follows a step: the refused command again, or it for the new run
FLAG = re.compile(r'^--[a-z][a-z-]*$')
INPUT_FLAGS = ('--input', '--file', '--request-file', '--manifest-file', '--patch-file', '--direction-file',
               '--actual-result-file', '--config', '--catalog', '--profiles', '--overrides', '--budgets', '--options')

STATUS = ['run', 'status', '--root', '$root', '--run-id', '$run_id']
INSPECT = ['run', 'inspect', '--root', '$root', '--run-id', '$run_id']
VERIFY = ['state', 'verify', '--root', '$root']
START = ['run', 'start', '--root', '$root', '--run-id', '<new-run-id>', '--operation-id', '$op:new-run']
REGISTER = ['repo', 'register', '--root', '$root', '--repo-id', '<repo-id>', '--location', '<repository-path>',
            '--operation-id', '$op:register-repo']
VALIDATE_PLAN = ['plan', 'validate', '--root', '$root', '--file', '<plan.json>', '--operation-id', '$op:plan']
STORE_SPEC = ['spec', 'store', '--root', '$root', '--file', '<spec.json>', '--operation-id', '$op:spec']
HOST_STATUS = ['host', 'status', '--root', '$root', '--host', 'claude', '--session-id', '<session-id>']  # claude or codex: the session's host
LOOK_HOST = ['host', 'check', '--root', '$root', '--binding-id', '$binding_id', '--task-id', '$task_id']
RESUME = ['state', 'compact', '--root', '$root', '--resume', '--operation-id', '<original-operation-id>',
          '--actor-id', '<actor-id>']
DRY_RUN = ['state', 'compact', '--root', '$root', '--dry-run']
GC_PLAN = ['state', 'gc', '--root', '$root', '--dry-run']
CONTEXT_RESOLVE = ['context', 'resolve', '--root', '$root']
LIST_TESTS = ['build', 'test-change', 'list', '--root', '$root', '--run-id', '$run_id']
ACTOR = {'needs': ACTOR_NEEDS}

CATALOG = {}
INTERNAL = set()


def invalid_arguments(details, context):
    """``--actor-id`` belongs to ``harden configure --reuse-run-config`` only; any other refusal names the arguments to correct."""
    ctx = _Ctx(context)
    argv = [a for a in (ctx.argv or []) if isinstance(a, str)]
    if argv[:1] == ['harden'] and '--actor-id' in argv and argv.index('--actor-id') + 1 < len(argv):
        at = argv.index('--actor-id')
        rest = argv[:at] + argv[at + 2:]
        if argv[:2] == ['harden', 'configure']:
            inputs = {'--actor-id': {'remove': 'with --input the actor is named inside the input file'},
                      '--input': {'needs': 'an actor_id field: your own actor id; do not ask a person for it'}}
            note = 'harden configure takes --actor-id only with --reuse-run-config; with --input put actor_id in the input file.'
        else:
            inputs = {'--actor-id': {'remove': 'a gate run records no actor'}}
            note = 'Only harden configure --reuse-run-config takes --actor-id.'
        return [command(rest, inputs, note=note)]
    return [command(ctx.rerun(), {'arguments': {'fix': 'the arguments this command refused (the message names them)'}},
                    note='Correct the arguments the message names, then run the command again.')]


invalid_arguments.scope, invalid_arguments.ids, invalid_arguments.invariant = None, (), False


def _safe(text, details):
    class Missing(dict):
        def __missing__(self, key):
            return '{' + key + '}'
    try:
        return str(text).format_map(Missing({k: v for k, v in details.items() if isinstance(v, (str, int))}))
    except Exception:
        return str(text)


def _expand(template, ctx):
    out = []
    for token in template:
        if token.startswith('$op:'):
            out.append(ctx.op(token[4:]))
        elif token == '$item_id':
            out.append(ctx.item_id or '<item-id>')
        elif token in TOKENS:
            out.append(getattr(ctx, TOKENS[token]))
        elif token.startswith('$'):  # never emitted as written: an unknown name becomes a placeholder the entry declares
            out.append('<' + token[1:].replace('_', '-') + '>')
        else:
            out.append(token)
    return [str(t) for t in out]


def _rerun(ctx):
    return ctx.rerun()


def step(template, inputs=None, note=None, *, then):
    """``then`` is explicit: RERUN only after a step that changes what the refusal depends on, NEW_RUN after a new run
    (the refused command for the new run), None after a read, or the argv of the next different command."""
    return ('command', template, inputs or {}, note, then)


def rerun(inputs, note=None):
    return ('rerun', None, inputs, note, None)


def ask(decision, template, inputs=None, note=None, *, then):
    assert decision in DECISIONS, decision
    return ('human', template, inputs or {}, note, then, decision)


def _subst(value, details, ctx):
    """Fill ``{detail}`` and ``$context`` tokens anywhere in a declared input."""
    if isinstance(value, dict):
        return {k: _subst(v, details, ctx) for k, v in value.items()}
    if isinstance(value, list):
        return [_subst(v, details, ctx) for v in value]
    if isinstance(value, str):
        value = _safe(value, details)
        if value.startswith('$'):
            return _expand([value], ctx)[0]
    return value


def _build(spec, details, ctx):
    kind, template, inputs, note, then = spec[:5]
    inputs = {k: _subst(v, details, ctx) for k, v in inputs.items()}
    note = _safe(note, details) if note else None
    extra = {'note': note} if note else {}
    if then is None:
        follow = None
    elif then == RERUN:
        follow = ctx.rerun()
    elif then == NEW_RUN:  # never the old run id: the refused command for the run just started
        given = [str(a) for a in (ctx.argv or [])]
        follow = None
        if '--run-id' in given and given.index('--run-id') + 1 < len(given):
            at = given.index('--run-id') + 1
            follow = given[:at] + ['<new-run-id>'] + given[at + 1:]
            inputs = {**inputs, '<new-run-id>': {'from': 'the run id given to run start above'}}
    else:
        follow = _expand(then, ctx)
    if kind == 'rerun':
        return command(ctx.rerun(), inputs, **extra)
    argv = _expand(template, ctx)
    if kind == 'human':
        entry = human(spec[5], argv, inputs=inputs, **extra)
        if follow is not None:
            entry['then'] = follow
        return entry
    entry = command(argv, inputs, **extra)
    if follow is not None and follow != argv:
        entry['then'] = follow
    return entry


def steps(*specs, scope=None, ids=(), invariant=False):
    def build(details, context):
        ctx = _Ctx(context)
        return [_build(spec, details, ctx) for spec in specs]
    build.scope, build.ids, build.invariant = scope, tuple(ids), invariant
    return build


def fix(hint, *, scope=None, ids=(), also=()):
    """The refused command again, with the input file (or the arguments) it named corrected as ``hint`` says."""
    def build(details, context):
        ctx = _Ctx(context)
        argv = [a for a in (ctx.argv or []) if isinstance(a, str)]
        flags = [a for a in argv if FLAG.match(a) and (a in INPUT_FLAGS or a.endswith('-json') or a.endswith('-file'))]
        inputs = {flag: {'fix': _safe(hint, details)} for flag in flags} or {'arguments': {'fix': _safe(hint, details)}}
        out = [command(ctx.rerun(), inputs, note=_safe(hint, details))]
        out.extend(_build(spec, details, ctx) for spec in also)
        return out
    build.scope, build.ids, build.invariant = scope, tuple(ids), False
    return build


def arg(flag, value, hint, *, scope=None, ids=()):
    """The refused command again with ``flag`` supplied (added when absent, named in ``inputs`` when present but wrong)."""
    def build(details, context):
        ctx = _Ctx(context)
        argv = [a for a in (ctx.argv or []) if isinstance(a, str)]
        shown = ctx.op(value[4:]) if value.startswith('$op:') else _expand([value], ctx)[0]
        if argv and flag not in argv:
            argv = argv + [flag, shown]
        elif not argv:
            argv = ctx.rerun()
        return [command(argv, {flag: {'needs': _safe(hint, details)}}, note=_safe(hint, details))]
    build.scope, build.ids, build.invariant = scope, tuple(ids), False
    return build


def args(pairs, hint, *, scope=None, ids=()):
    """``arg`` for several flags: each absent flag is added with its value, each is named in ``inputs``."""
    def build(details, context):
        ctx = _Ctx(context)
        argv = [a for a in (ctx.argv or []) if isinstance(a, str)] or ctx.rerun()
        for flag, value in pairs.items():
            if flag not in argv:
                argv = argv + [flag, ctx.op(value[4:]) if value.startswith('$op:') else _expand([value], ctx)[0]]
        return [command(argv, {flag: {'needs': _safe(hint, details)} for flag in pairs}, note=_safe(hint, details))]
    build.scope, build.ids, build.invariant = scope, tuple(ids), False
    return build


def corrupt(note, scope=None):
    """An internal invariant: the control root or the code is wrong, so the recovery is to read it, not to retry."""
    return steps(step(VERIFY, {}, note + ' Read-only: it reports which record or object is damaged.', then=None),
                 step(INSPECT, {}, note='If the run is the subject, inspect it for the same record.', then=None),
                 scope=scope, invariant=True)


def register(mapping, scope=None):
    for code, builder in mapping.items():
        if builder.scope is None:
            builder.scope = scope or 'refusal'
        CATALOG[code] = builder
        if builder.invariant:
            INTERNAL.add(code)


# -- commands and arguments --------------------------------------------------------------------------------------------
register({
    'CONTROL_ROOT_REQUIRED': arg('--root', '$root', 'the control root directory (outside the project checkout)'),
    'OPERATION_ID_REQUIRED': arg('--operation-id', '$op:retry', 'a new unique operation ID; a retry of the same change reuses it'),
    'INVALID_ARGUMENTS': invalid_arguments,
    'INVALID_INPUT': fix('Correct the input this command refused (the message names the missing field).'),
    'INVALID_CONTEXT': fix('Use one context mode: repository documents, or slice inputs with a root, not both.'),
    'INVALID_PAGE_SIZE': fix('Use a page size between 1 and 1000.'),
    'STATE_VERSION_CONFLICT': steps(step(STATUS, {}, 'Another writer advanced the state. Read the current version, then retry.', then=None),
                                    rerun({'--expected-version': {'from': 'the current state_version of run status'}}),
                                    scope='state'),
    'OPERATION_CONFLICT': steps(rerun({'--operation-id': {'needs': 'a new operation ID: this one already recorded a different request'}},
                                      'An operation ID names exactly one request; a changed request needs a new ID.'),
                                scope='operation'),
    'STALE_STATE': steps(step(STATUS, {}, 'The state moved after it was read. Read it again, then retry with the current version.', then=None),
                         rerun({'--expected-version': {'from': 'the current state_version of run status'}}), scope='state'),
    'QUESTION_VERSION_CONFLICT': steps(step(STATUS, {}, 'Read the pending question and its current version.', then=None),
                                       rerun({'--input': {'needs': 'the exact current question version'}}), scope='clarification'),
    'CONTRACT_VERSION_CONFLICT': steps(rerun({'--input': {'from': 'the exact current implementation contract (review contract)'},
                                              '--expected-version': {'from': 'run status state_version'}},
                                             'Renew from the exact current contract.'), scope='contract'),
}, scope='input')

VERIFY_BASE = ['build', 'verify', '--root', '$root', '--run-id', '$run_id', '--attempt-id', '$attempt_id',
               '--argv-json', '<test-argv.json>', '--test-path', '<test-path>', '--target-id', '<target-id>']
VERIFY_INPUTS = {'--argv-json': {'schema': 'verify-argv'}, '--test-path': {'from': 'the approved item contract'},
                 '--target-id': {'from': 'the approved item contract'}}
RED = step(VERIFY_BASE + ['--phase', 'red', '--operation-id', '$op:red'], VERIFY_INPUTS, 'Capture the RED proof.', then='rerun')
GREEN = step(VERIFY_BASE + ['--phase', 'green', '--red-proof-id', '<red-proof-id>', '--red-run-id', '$run_id',
                            '--operation-id', '$op:green'],
             {**VERIFY_INPUTS, '--red-proof-id': {'from': 'the retained RED proof of this item'}},
             'Capture the GREEN proof against its RED proof.', then='rerun')
RECORD_REVIEW = ['review', 'record', '--root', '$root', '--run-id', '$run_id', '--package-hash', '<package-hash>',
                 '--actor-id', '<reviewer-actor-id>', '--invocation-ref', '<invocation-ref>',
                 '--report-json', '<report.json>', '--operation-id', '$op:review-record']
PACKAGE = ['review', 'package', '--root', '$root', '--run-id', '$run_id', '--role', 'branch',
           '--repositories-json', '<repositories.json>', '--operation-id', '$op:package']
ATTACH = ['host', 'attach', '--root', '$root', '--file', '<attachment.json>', '--loaded-release', '<release>']

# -- runs, attempts and plans ------------------------------------------------------------------------------------------
register({
    'RUN_NOT_FOUND': steps(step(START, {'--run-id': {'new': True, 'why': 'no run with this id exists'}},
                                'Start the run, or correct --run-id to the id of an existing run.', then='new-run'),
                           rerun({'--run-id': {'needs': 'the id of an existing run (run start printed it)'}})),
    'RUN_NOT_ACTIVE': steps(step(START, {'--run-id': {'new': True}}, 'A run that has ended takes no changes; start a new run.', then='new-run')),
    'RUN_ALREADY_EXISTS': steps(step(STATUS, {}, 'The run exists; continue it instead of starting it again.', then=None),
                                rerun({'--run-id': {'needs': 'a run id that is not in use'}})),
    'INVALID_RUN_ID': steps(rerun({'--run-id': {'needs': 'a non-empty run id'}})),
    'CONTEXT_NOT_RESOLVED': steps(step(CONTEXT_RESOLVE, {}, 'Resolve the changed context first.', then='rerun')),
    'PLAN_NOT_FOUND': steps(step(VALIDATE_PLAN, {'--file': {'schema': 'plan'}}, 'Validate and store a plan first.', then='rerun')),
    'PLAN_NOT_VALIDATED': steps(step(VALIDATE_PLAN, {'--file': {'schema': 'plan', 'against': 'the approved specification'}},
                                     'The run needs the plan that is currently stored and validated.', then='rerun')),
    'SPEC_NOT_FOUND': steps(step(STORE_SPEC, {'--file': {'schema': 'specification'}}, 'Store the specification before approving it.', then='rerun')),
    'SPEC_REPO_REQUIRED': steps(rerun({'--repo-id': {'needs': 'a registered repository id'},
                                       '--path': {'needs': 'the relative .json path of the specification in it'}},
                                      'Repository storage needs both --repo-id and --path.')),
    'REPO_NOT_FOUND': steps(step(REGISTER, {'--location': {'path': 'the repository checkout'}},
                                 'Register the repository before using it.', then='rerun')),
    'REPOSITORY_NOT_REGISTERED': steps(step(REGISTER, {'--location': {'path': 'the repository checkout'}},
                                            'The active work item names no registered repository: register it.', then='rerun')),
    'GOVERNING_REASSESSMENT_REQUIRED': steps(rerun({'--governing-reassessment': {'needs': 'the plan and verification impact of the changed governing inputs'}},
                                                   'Assess how the changed governing inputs affect the plan and its verification.')),
    'INVALID_COMPLETED_IDS': fix('completed must be a JSON array of work-item ids from the plan.'),
    'ITEM_INELIGIBLE': steps(step(STATUS, {}, 'Read which work items are eligible and which attempt is active.', then=None),
                             rerun({'--item': {'needs': 'an eligible work item id'}})),
    'WORK_ITEM_NOT_FOUND': steps(step(STATUS, {}, 'Read the plan\'s work item ids.', then=None),
                                 rerun({'--item': {'needs': 'a work item id of the stored plan'}})),
    'NO_ELIGIBLE_WORK': steps(step(STATUS, {}, 'No item is eligible: finish or abandon the active attempt, or complete dependencies.', then=None)),
    'NO_PREVIOUS_ATTEMPT': steps(step(['run', 'next', '--root', '$root', '--run-id', '$run_id', '--item', '$item_id',
                                       '--operation-id', '$op:next'], {}, 'Issue the first attempt for the item; retry follows a prior attempt.', then='rerun')),
    'ATTEMPT_ACTIVE': steps(step(['run', 'abandon', '--root', '$root', '--run-id', '$run_id', '--attempt-id', '$attempt_id',
                                  '--operation-id', '$op:abandon'], {'--attempt-id': {'from': 'run status active_attempt'}},
                                 'Abandon the active attempt first.', then='rerun')),
    'STALE_ATTEMPT': steps(step(STATUS, {}, 'The attempt token is from an earlier state version: read the current attempt.', then=None),
                           rerun({'--attempt-id': {'from': 'run status active_attempt'}})),
    'ATTEMPT_TOKEN_INVALID': steps(step(STATUS, {}, 'The authorization needs the active attempt: read its id.', then=None),
                                   rerun({'--attempt-id': {'from': 'run status active_attempt'}})),
    'INVALID_RESULT': fix('result requires an outcome string (passed, failed or blocked).'),
    'VERIFIER_PROOF_REQUIRED': steps(GREEN, rerun({'--result': {'needs': 'outcome passed with the GREEN proof id as verifier_proof_id'}})),
    'VERIFIER_PROOF_UNAVAILABLE': steps(GREEN, rerun({'--result': {'needs': 'a verifier_proof_id the control root registered'}})),
    'VERIFIER_PROOF_MISMATCH': steps(GREEN, rerun({'--result': {'needs': 'the verifier_proof_id of this attempt\'s passing proof'}})),
    'VERIFICATION_STALE': steps(step(['run', 'reverify', '--root', '$root', '--run-id', '$run_id', '--item', '$item_id',
                                      '--operation-id', '$op:reverify'], {}, 'Declared inputs changed after GREEN: verify the item again.', then='rerun')),
    'VERIFICATION_PROOF_MISMATCH': steps(rerun({'--attempt-id': {'needs': 'an active attempt of a code work item; code test evidence applies to code items only'}})),
    # Round 2 R2: the same honest next step as the contract-mismatch recovery (recovery._reuse_red).
    'RED_REUSE_MISMATCH': steps(step(VERIFY_BASE + ['--phase', 'red', '--operation-id', '$op:red'], VERIFY_INPUTS,
                                     'The named RED does not match the current test contract. Record a fresh RED only on '
                                     'source that genuinely fails the changed tests (a behaviour the code still lacks). '
                                     'Never restore or revert older code to make a test fail; if the code already meets the '
                                     'changed tests, report it to the person.', then='rerun'),
                                rerun({'--red-proof-id': {'needs': 'omit it unless the phase is green'}})),
    'REVERIFICATION_UNSUPPORTED': steps(step(['run', 'next', '--root', '$root', '--run-id', '$run_id', '--item', '$item_id',
                                              '--operation-id', '$op:next'], {}, 'This item cannot be reverified: work it again from a new attempt.', then='rerun')),
}, scope='run')

# -- plans and specifications --------------------------------------------------------------------------------------------
register({code: fix(hint) for code, hint in {
    'INVALID_PLAN': 'The plan must be an object with stage and work_items.',
    'INVALID_PLAN_STAGE': 'The plan stage must be an object with the stage name and required slices.',
    'INVALID_WORK_ITEM': 'Every work item needs a non-empty id and a kind.',
    'DUPLICATE_WORK_ITEM_ID': 'Give each work item a distinct id.',
    'INVALID_WORK_ITEM_KIND': 'Use a supported work item kind.',
    'INVALID_REQUIREMENT_REFERENCE': 'Name existing requirement ids of the approved specification on every work item.',
    'DUPLICATE_REQUIREMENT_REFERENCE': 'List each requirement once per work item.',
    'INVALID_WORK_ITEM_CRITERIA': 'Give each work item typed acceptance criteria.',
    'KIND_CRITERIA_MISMATCH': 'Use only the criteria kinds the work item kind allows.',
    'INVALID_DEPENDENCIES': 'dependencies must be a list of work item ids.',
    'DUPLICATE_DEPENDENCY': 'List each dependency once.',
    'DEPENDENCY_CYCLE': 'Remove the dependency cycle between work items.',
    'MISSING_DEPENDENCY': 'Depend only on work item ids that exist in the plan.',
    'UNCOVERED_REQUIREMENT': 'Assign every requirement of the approved specification to a work item.',
    'STALE_PLAN_SPEC': 'Set the plan spec_hash to the approved specification hash (spec render prints it).',
}.items()}, scope='plan')
register({code: fix(hint) for code, hint in {
    'INVALID_SPEC_MODE': 'mode must be new, extend, or migrate.',
    'INVALID_REQUIREMENTS': 'requirements must be a list of requirement objects.',
    'INVALID_REQUIREMENT': 'Each requirement must be an object.',
    'INVALID_REQUIREMENT_ID': 'Give each requirement a non-empty id.',
    'DUPLICATE_REQUIREMENT_ID': 'Give each requirement a distinct id.',
    'INVALID_REQUIREMENT_TITLE': 'Make each requirement title a non-empty single line.',
    'INVALID_ACCEPTANCE_CRITERIA': 'Give each requirement acceptance criteria.',
    'INVALID_PROVENANCE': 'Mark each requirement authored, derived or assumed.',
    'MISSING_DERIVED_CITATION': 'Give each derived requirement a citation with path, commit and line range.',
    'INVALID_GAPS': 'gaps must be a list.',
    'INVALID_SPEC_DIAGRAM': 'Give each diagram a title and Mermaid source without code fences.',
    'SPEC_DIAGRAM_REQUIRED': 'Add a Mermaid diagram to the specification before approving it from a repository.',
    'SPEC_PAIR_MISMATCH': 'Render the Markdown from the JSON (spec render) so the two files agree.',
    'SPEC_PAIR_MISSING': 'Write both specification files: the .json and the rendered .md.',
    'SPEC_PAIR_UNREADABLE': 'Make both specification files readable, regular files.',
    'SPEC_PAIR_INVALID': 'Correct the specification JSON so spec validate accepts it.',
    'SPEC_PATH_ESCAPE': 'Use a relative .json path inside the repository.',
    'SPEC_PATH_IGNORED': 'Choose a specification path git does not ignore.',
    'SPEC_REPO_INVALID': 'Use a registered repository that is a Git working tree.',
    'LEGACY_SPEC_REQUIRED': 'Supply the legacy journal specification content to migrate.',
    'SPEC_TARGET_EXISTS': 'Choose target paths that do not exist; migration never overwrites.',
}.items()}, scope='spec')

# -- build verify, evidence and test changes -------------------------------------------------------------------------------
register({
    'INVALID_EVIDENCE_REQUEST': fix('--phase must be red or green; --argv-json, --timeout, --test-path and --target-id must be valid and non-empty.'),
    'UNSUPPORTED_TEST_REPORT': fix('Run a test command that emits devflow-test-report-v2 rows or JUnit (skills/build-work/GUIDE.md#runner-report-formats).'),
    'INVALID_TEST_REPORT': fix('The report must list unique test ids with supported outcomes.'),
    'TEST_FILE_NOT_FOUND': fix('--test-path must name a test file that exists in the item repository.'),
    'INVALID_REPOSITORY_PATH': fix('Keep every untracked path inside the repository.'),
    'REPOSITORY_FINGERPRINT_FAILED': steps(step(['state', 'verify', '--root', '$root'], {}, 'The repository could not be fingerprinted. Check that git runs there and the checkout is readable, then verify again.', then=None),
                                           rerun({'repository': {'fix': 'a readable git checkout registered for this run'}})),
    'VERIFY_RUNNER_CHANGED': steps(RED, rerun({'--argv-json': {'needs': 'the same runner executable and the same bytes of every file the argv names as the RED proof, or capture RED again with this argv'}},
                                              'The runner or a file the argv names (a manifest or runner configuration, say) changed since the RED proof. Commit such a change before capturing RED, then capture RED again with this argv.')),
    'PROTECTION_CHANGED_DURING_VERIFICATION': steps(rerun({'--operation-id': {'needs': 'a new operation ID: the protected context changed while the tests ran, so the proof is captured again'}})),
    'SOURCE_BINDING_STALE': steps(step(['enforcement', 'observe-source', '--root', '$root', '--input', '<observe-source.json>', '--operation-id', '$op:observe-source'],
                                       {'--input': {'schema': 'observe-source', 'run_id': '$run_id'}},
                                       'The source changed after it was bound: observe it again before this action.', then='rerun')),
    'TEST_CHANGE_NOT_FOUND': steps(step(LIST_TESTS, {}, 'List the proposals of this run.', then=None),
                                   rerun({'--proposal-id': {'from': 'build test-change list'}})),
    'EXPLICIT_CONFIRMATION_REQUIRED': steps(step(LIST_TESTS, {}, 'List the proposals and their hashes.', then=None),
                                            rerun({'--confirm-hash': {'from': 'the exact hash of the approved proposal'}})),
    'TEST_CHANGE_NOT_APPROVED': steps(
        ask('protected-change-approval', ['build', 'test-change', 'approve', '--root', '$root', '--run-id', '$run_id',
                                          '--proposal-id', '<proposal-id>', '--confirm-hash', '<confirm-hash>', '--actor-id', '<approving-human>'],
            {'--confirm-hash': {'from': 'build test-change list'}, '--actor-id': {'needs': 'the user who approves; an agent cannot approve its own test change'}},
            'The user approves the exact proposal.',
            then=['build', 'test-change', 'apply', '--root', '$root', '--run-id', '$run_id', '--proposal-id', '<proposal-id>', '--confirm-hash', '<confirm-hash>']),
        step(['build', 'test-change', 'apply', '--root', '$root', '--run-id', '$run_id', '--proposal-id', '<proposal-id>', '--confirm-hash', '<confirm-hash>'],
             {'--confirm-hash': {'from': 'the approved proposal'}}, 'Apply the approved proposal.', then='rerun')),
    'AUTHORIZATION_SCOPE_MISMATCH': steps(step(['build', 'authorize-apply', '--root', '$root', '--run-id', '$run_id', '--attempt-id', '$attempt_id',
                                                '--apply-argv-json', '<apply-argv.json>', '--policy-argv-json', '<policy-argv.json>',
                                                '--plan-proof-id', '<plan-proof-id>', '--actor-id', '<authorizing-human>'],
                                               {'--apply-argv-json': {'schema': 'argv', 'why': 'the exact apply command'},
                                                '--actor-id': {'needs': 'the user who authorizes this exact apply'}},
                                               'Record an authorization that matches the exact apply scope.', then='rerun')),
    'INVALID_AUTHORIZATION': fix('An authorization needs an actor and the apply and policy command arrays.'),
    'PLAN_PROOF_REQUIRED': steps(step(['build', 'verify-iac-plan', '--root', '$root', '--run-id', '$run_id', '--attempt-id', '$attempt_id',
                                       '--plan-argv-json', '<plan-argv.json>', '--policy-argv-json', '<policy-argv.json>', '--operation-id', '$op:iac-plan'],
                                      {'--plan-argv-json': {'schema': 'argv'}, '--policy-argv-json': {'schema': 'argv'}},
                                      'Capture the plan proof of the active attempt, then authorize against it.', then='rerun')),
    'BASELINE_REQUIRED': steps(step(['build', 'verify-eval-set', '--root', '$root', '--run-id', '$run_id', '--attempt-id', '$attempt_id',
                                     '--eval-argv-json', '<eval-argv.json>', '--phase', 'baseline', '--pass-rate-threshold', '0.9',
                                     '--operation-id', '$op:eval-baseline'],
                                    {'--eval-argv-json': {'schema': 'argv'}}, 'Record the baseline evaluation first.', then='rerun')),
    'INVALID_TEST_INPUT': fix('Keep every verification input inside the repository and name each one.'),
    'TEST_QUALITY_BLOCKED': steps(step(LIST_TESTS, {}, 'List the test-quality challenges and proposals of this run.', then=None),
                                  rerun({'--input': {'fix': 'the test the challenge found weak'}})),
    'DIGEST_BUDGET_INVALID': fix('The failure digest budget must be at least 1024 bytes.'),
    'DIGEST_OUTPUT_OVERFLOW': fix('Raise the digest output budget; the mandatory failure metadata does not fit.'),
}, scope='proof')

# -- enforcement, findings and effects -------------------------------------------------------------------------------------
ENF = lambda name, schema, why, **kw: step(['enforcement', name, '--root', '$root', '--input', '<%s.json>' % name,
                                            '--operation-id', '$op:' + name], {'--input': {'schema': schema, **kw}}, why, then='rerun')
_RECORD_AGAIN = step(RECORD_REVIEW, {'--report-json': {'schema': 'review-report', 'needs': ['the adversarial assessment the policy requires']}}, 'Record the adversarial review again.', then='rerun')
_REDISPATCH = step(['review', 'dispatch', '--root', '$root', '--run-id', '$run_id', '--input', '<dispatch.json>', '--operation-id', '$op:redispatch'],
                   {'--input': {'schema': 'review-dispatch', 'perspective': '{perspective}', 'package_hash': '{package_hash}'}},
                   'The recorded report is not the reviewer\'s actual output (a fence is tolerated, nothing else). Dispatch the {perspective} '
                   'perspective again and record exactly the report it returns, unchanged.', then=RECORD_REVIEW)

# Task 27h round 1 (minor 9): an acceptance review has no perspective.
_REDISPATCH_ACCEPTANCE = step(['review', 'dispatch', '--root', '$root', '--run-id', '$run_id', '--input', '<dispatch.json>', '--operation-id', '$op:redispatch'],
                              {'--input': {'schema': 'review-dispatch', 'role': 'acceptance', 'package_hash': '{package_hash}'}},
                              'The recorded report is not the reviewer\'s actual output (a fence is tolerated, nothing else). Dispatch '
                              'the acceptance review again and record exactly the report it returns, unchanged.', then=RECORD_REVIEW)


_FIELD_REDISPATCH = step(['review', 'dispatch', '--root', '$root', '--run-id', '$run_id', '--input', '<dispatch.json>', '--operation-id', '$op:redispatch'],
                         {'--input': {'schema': 'review-dispatch', 'perspective': '{perspective}', 'package_hash': '{package_hash}',
                                      'fix': '{field}: {rule}',
                                      'correction_of': '<the model invocation id of the refused report>',
                                      'needs': ['a new invocation_id']}},
                         'The {perspective} report breaks the rule for {field} ({rule}). The recorded report must be the '
                         'reviewer\'s actual output, so dispatch the perspective again under a new invocation_id with '
                         'correction_of naming the refused report\'s invocation: DevFlow revalidates that report and adds its '
                         'own correction note to the reviewer\'s brief. Record exactly the report it returns.', then=RECORD_REVIEW)


# Task 27j item 7: a refusal that names a field but no expected value (TEST_QUALITY_BLOCKED, ADVERSARIAL_REVIEW_BLOCKED) is
# never a mechanical field: correction_note refuses it NOT_MECHANICAL, so its redispatch names no correction_of.
_PLAIN_FIELD_REDISPATCH = step(['review', 'dispatch', '--root', '$root', '--run-id', '$run_id', '--input', '<dispatch.json>',
                                '--operation-id', '$op:redispatch'],
                               {'--input': {'schema': 'review-dispatch', 'perspective': '{perspective}',
                                            'package_hash': '{package_hash}', 'fix': '{field}: {rule}',
                                            'needs': ['a new invocation_id']}},
                               'The {perspective} report breaks the rule for {field} ({rule}). The recorded report must be the '
                               'reviewer\'s actual output, so dispatch the perspective again under a new invocation_id. '
                               'No DevFlow correction note applies (this refusal states no expected value); the package\'s '
                               'report_contract states the rule. Record exactly the report it returns.',
                               then=RECORD_REVIEW)


def report_field_redispatch(details, context):
    """Task 27c F6: a test-perspective report that breaks a named rule is cured by a new dispatch naming the field.
    Task 27i-3 item 5: the dispatch names the refused report's invocation (``correction_of``, from the refused command's
    --model-invocation-id when it has one); DevFlow states the correction, so no expected value is relayed. Task 27j item
    7: only a refusal that states the expected value is a mechanical field; any other gets a plain redispatch."""
    ctx = _Ctx(context)
    if 'expected' not in details:
        return [_build(_PLAIN_FIELD_REDISPATCH, {'perspective': 'test', 'package_hash': '<package-hash>', **details}, ctx)]
    entries = [_build(_FIELD_REDISPATCH, {'perspective': 'test', 'package_hash': '<package-hash>', **details}, ctx)]
    argv = [a for a in (ctx.argv or []) if isinstance(a, str)]
    if '--model-invocation-id' in argv[:-1]:
        refused = argv[argv.index('--model-invocation-id') + 1]
        for entry in entries:
            entry['inputs']['--input'] = {**entry['inputs']['--input'], 'correction_of': refused}
    return entries


def adversarial_blocked(details, context):
    """A report that differs from the actual output is cured by dispatching that perspective again, not by recording it again."""
    ctx = _Ctx(context)
    if isinstance(details.get('field'), str) and details['field']:
        return report_field_redispatch(details, context)
    # Task 27d W4-F3: a receipt whose output is no report (prose, a second fence) is cured the same way.
    redispatch = details.get('reason') in ('REPORT_DIFFERS_FROM_OUTPUT', 'OUTPUT_NOT_REPORT')
    shape = (_REDISPATCH if details.get('perspective') else _REDISPATCH_ACCEPTANCE) if redispatch else _RECORD_AGAIN
    entry = _build(shape, details, ctx)
    if redispatch and isinstance(details.get('invocation_id'), str) and details['invocation_id']:
        # Task 27f G5: a dispatch that returned no report; its invocation id is journaled, so the redispatch needs a new one.
        entry['inputs']['--input'] = {**entry['inputs']['--input'],
                                      'invocation_id': '<a new invocation_id, not ' + details['invocation_id'] + '>'}
    return [entry]


adversarial_blocked.scope, adversarial_blocked.ids, adversarial_blocked.invariant = None, (), False


def report_invalid(details, context):
    """D8: the same `review record`, its package, reviewer and invocation filled from the refused command, with the report
    JSON corrected as the failing field expects. The refused JSON is never echoed back: the report is named by placeholder."""
    ctx = _Ctx(context)
    argv = [a for a in (ctx.argv or []) if isinstance(a, str)]
    blockers = [str(b) for b in details.get('reviewer_blockers') or [] if isinstance(b, str)]
    if '--report-from-receipt' in argv or blockers:
        # Task 27f G4 (codex1 W1-code-1): a report DevFlow read from the receipt is the reviewer's own bytes, so the host
        # never writes it; the cure is a new dispatch, with the reviewer's stated blocker as the cause to fix first.
        entry = _build(_REDISPATCH, {'perspective': details.get('perspective') or 'the same', **details,
                                     'package_hash': details.get('package_hash') or '<package-hash>'}, ctx)
        entry['note'] = (('The reviewer did not review: ' + '; '.join(blockers)[:600] + '. Fix that cause (for example '
                          'give the reviewer read access to the review input), then dispatch again under a new '
                          'invocation_id and record exactly the report it returns.') if blockers else
                         'The receipt holds the reviewer\'s own report, which does not meet the report contract; dispatch '
                         'the perspective again under a new invocation_id and record exactly the report it returns.')
        if not blockers and details.get('field') and 'expected' in details and '--model-invocation-id' in argv[:-1]:
            # Task 27i-3 (review M4a): name the refused report, so DevFlow states the correction in the brief.
            entry['inputs']['--input'] = {**entry['inputs']['--input'],
                                          'correction_of': argv[argv.index('--model-invocation-id') + 1]}
            entry['note'] += (' Name the refused report\'s invocation in correction_of: DevFlow revalidates it and adds '
                              'its own correction note to the reviewer\'s brief.')
        entry['then'] = ['review', 'record', '--root', ctx.root, '--run-id', ctx.run_id, '--package-hash',
                         str(details.get('package_hash') or '<package-hash>'), '--actor-id', '<reviewer-actor-id>',
                         '--invocation-ref', '<invocation-ref>', '--report-from-receipt', '--model-invocation-id',
                         '<new-invocation-id>', '--operation-id', ctx.op('review-record-receipt')]
        return [entry]
    if '--report-json' in argv[:-1]:
        at = argv.index('--report-json')
        argv = argv[:at] + argv[at + 2:]
    elif any(a.startswith('--report-json=') for a in argv):  # the --flag=value spelling: never echo the JSON either
        argv = [a for a in argv if not a.startswith('--report-json=')]
    elif argv[:2] != ['review', 'record']:
        argv = [_expand([t], ctx)[0] for t in RECORD_REVIEW[:-4]]
    fields = details.get('fields') if isinstance(details.get('fields'), list) else [details.get('field')]
    fix = {'schema': 'review-report', 'fields': [f for f in fields if isinstance(f, str)], 'expected': details.get('expected')}
    if isinstance(details.get('package_hash'), str):
        fix['package_hash'] = details['package_hash']
    names = ', '.join(fix['fields']) or 'the field the message names'
    return [command(argv + ['--report-json', '<report.json>'], {'--report-json': fix},
                    note=f'Correct {names} in the review report as expected, then record it again.')]


report_invalid.scope, report_invalid.ids, report_invalid.invariant = 'review', (), False


def _dispatch_again(why):
    """A terminal reviewer invocation (its receipt replays as is) is cured by dispatching that perspective again under a
    new invocation id: the fence re-dispatch shape (E1). Without a perspective the refused command runs again."""
    again = step(['review', 'dispatch', '--root', '$root', '--run-id', '$run_id', '--input', '<dispatch.json>', '--operation-id', '$op:redispatch'],
                 {'--input': {'schema': 'review-dispatch', 'perspective': '{perspective}', 'package_hash': '{package_hash}',
                              'needs': ['a new invocation_id: the refused one is terminal and replays its block']}},
                 why + ' Dispatch the {perspective} perspective again under a new invocation_id and record exactly the report it returns.',
                 then=RECORD_REVIEW)
    plain = rerun({'--input': {'needs': 'a new invocation_id: the refused one is terminal and replays its block'}}, why)

    def build(details, context):
        scope = details.get('scope') if isinstance(details.get('scope'), dict) else {}
        named = {**details, **{k: details.get(k) or scope.get(k) for k in ('perspective', 'package_hash') if details.get(k) or scope.get(k)}}
        return [_build(again if named.get('perspective') else plain, named, _Ctx(context))]
    build.scope, build.ids, build.invariant = 'review-dispatch', (), False
    return build


_MODEL_OVERRIDE = ['host', 'model-override', '--root', '$root', '--file', '<override.json>', '--operation-id', '$op:override']
register({
    'UNENCODABLE_FINAL_ANSWER': _dispatch_again('The reviewer\'s final answer was not valid UTF-8: that invocation is terminal and '
                                                'unsealed, and its output is never parsed.'),
    'NATIVE_EXECUTION_INTERRUPTED': _dispatch_again('The invocation was interrupted after it started and is recorded as terminal.'),
    'NO_PERMITTED_MODEL': steps(step(_MODEL_OVERRIDE, {'--file': {'schema': 'model-override', 'needs': ['model restrictions that permit at least one model for this stage']}},
                                     'The run\'s model restrictions permit no model for this stage: permit one.', then='rerun')),
    'PIN_UNAVAILABLE': steps(step(['host', 'model-discover', '--root', '$root', '--binding-id', '$binding_id', '--revision', '$revision', '--refresh'], {},
                                  'The pinned model is not a validated, available model at this effort for the host: refresh discovery.', then=None),
                             step(_MODEL_OVERRIDE, {'--file': {'schema': 'model-override', 'needs': ['a pin the host lists and the policy validates, or no pin']}},
                                  'Pin another model, or remove the pin.', then='rerun')),
    'BUDGET_INVALID': steps(step(_MODEL_OVERRIDE, {'--file': {'schema': 'model-override', 'needs': ['max_cost as a finite, non-negative number']}},
                                 'The cost cap is not a finite, non-negative number: correct it.', then='rerun')),
    'COST_UNKNOWN': steps(step(_MODEL_OVERRIDE, {'--file': {'schema': 'model-override', 'needs': ['a price_version with a rate for the model and estimated_tokens, or no max_cost']}},
                               'A cost cap needs a recorded price and token estimate for the model: supply them, or drop the cap.', then='rerun')),
    'ADVISORY_NO_VALIDATED_MAPPING': steps(ask('reviewer-authorization', ['review', 'authorize-model', '--root', '$root', '--run-id', '$run_id',
                                                                           '--input', '<authorization.json>', '--operation-id', '$op:authorize'],
                                               {'--input': {'schema': 'review-authorization', 'run_id': '$run_id'}},
                                               'This release has no validated reviewer mapping for the host: a person authorizes the exact model.', then='rerun')),
}, scope='review-dispatch')


def preparation_changed(details, context):
    """Sibling reports for a changed preparation stay refused: answer what is pending, prepare again, dispatch each perspective."""
    ctx = _Ctx(context)
    role = details.get('role') if details.get('role') in ('item', 'branch', 'acceptance') else 'item'
    out = []
    for question in details.get('question_ids') or []:
        out.append(_build(ask('reviewer-question-answer', ['enforcement', 'answer', '--root', '$root', '--input', '<answer.json>',
                                                          '--operation-id', '$op:answer-' + str(question)],
                              {'--input': {'schema': 'clarification-answer', 'run_id': '$run_id', 'id': str(question),
                                           'needs': 'the person\'s answer and their user-message provenance'}},
                              f'Question {question} is pending: only the person answers it.', then=None), details, ctx))
    package = ['review', 'package', '--root', '$root', '--run-id', '$run_id', '--role', role] + (
        ['--item', str(details['item_id'])] if details.get('item_id') else []) + [
        '--repositories-json', '<repositories.json>', '--operation-id', '$op:repackage']
    out.append(_build(step(package, {'--repositories-json': {'needs': 'the repositories file for the current heads'}},
                          'Prepare the package again: the changed ' + (', '.join(details.get('changed') or []) or 'bindings') +
                          ' invalidated the one these reports were written for.', then=None), details, ctx))
    for perspective in (details.get('perspectives') or [None])[:6]:
        label = f'the {perspective} perspective' if perspective else 'each required perspective'
        out.append(_build(step(['review', 'dispatch', '--root', '$root', '--run-id', '$run_id', '--input', '<dispatch.json>',
                               '--operation-id', '$op:dispatch-' + str(perspective or 'review')],
                              {'--input': {'schema': 'review-dispatch', 'perspective': perspective, 'package_hash': '<new-package-hash>'}},
                              f'Dispatch {label} against the new package, then record its report.', then=None), details, ctx))
    return out


preparation_changed.scope, preparation_changed.ids, preparation_changed.invariant = None, (), False
EFFECT_LIMITS = ['enforcement', 'configure-effects', '--root', '$root', '--input', '<effect-limits.json>',
                 '--operation-id', '$op:configure-effects']
EFFECT_LIMITS_INPUT = {'--input': {'schema': 'configure-effects', 'run_id': '$run_id',
                                   'needs': 'max_attempts, max_estimated_cost, max_elapsed_ms (finite) and the person\'s '
                                            'authorization {approved: true, actor_id, reason}'}}
EXTEND_EFFECTS = ['enforcement', 'extend-effects', '--root', '$root', '--input', '<effect-extension.json>',
                  '--operation-id', '$op:extend-effects']
# Task 27c round 1 I1: an exhausted limit is raised only by the person, through an exact monotonic extension.
_EFFECT_EXTENSION = ask('effect-limits-extension-approval', EXTEND_EFFECTS,
                        {'--input': {'schema': 'effect-policy-extension', 'run_id': '$run_id', 'previous_policy_hash': '{policy_hash}',
                                     'needs': 'the new policy (every limit at least its current value) and the person\'s '
                                              'authorization {approved: true, actor_id, reason, provenance {kind: user-message, ref}}'}},
                        'An effect limit of this run is used up. Raising it is the person\'s decision: they approve an exact '
                        'monotonic extension of the current policy, after active workers are reconciled. Do not choose limits for them.',
                        then='rerun')
_EFFECT_STATE = ENF('effect-transition', 'effect-transition', 'Move the blocking effect reservation to a recorded state.')
_EFFECT_LIMITS = ask('effect-limits-approval', EFFECT_LIMITS, EFFECT_LIMITS_INPUT,
                     'The run has no finite effect limits. Configuring them is a per-run human approval: the person '
                     'sets max_attempts, cost and elapsed time. Do not choose limits for them.', then='rerun')


def effect_blocked(details, context):
    """Missing effect limits are a human configuration (configure-effects); an active worker on the same exclusive scope
    is waited for (task 27c F7); any other block is a reservation state."""
    ctx = _Ctx(context)
    if details.get('reason') == 'EFFECT_LIMIT_EXHAUSTED':
        return [_build(_EFFECT_EXTENSION, {'policy_hash': '<current-policy-hash>', **details}, ctx)]
    if details.get('reason') == 'SCOPE_ACTIVE':
        return [_build(step(STATUS, {}, 'Another worker holds this exclusive scope (perspectives of one package share it): '
                            'wait until it finishes, or follow its dispatch; never move the reservation of a live worker.', then=None),
                       details, ctx),
                _build(rerun({}, 'Then dispatch again; perspectives of one package run one at a time.'), details, ctx)]
    return [_build(_EFFECT_LIMITS if details.get('reason') == 'EFFECT_LIMITS_MISSING' else _EFFECT_STATE, details, ctx)]


effect_blocked.scope, effect_blocked.ids, effect_blocked.invariant = None, (), False
register({
    'ENFORCEMENT_REQUIRED': steps(ENF('adopt', 'enforcement-adoption', 'Adopt the current enforcement contract first.', run_id='$run_id')),
    'ENFORCEMENT_AUTHORIZATION_REQUIRED': steps(ENF('adopt', 'enforcement-adoption', 'The adoption input carries the user\'s approval of the exact current run version.', run_id='$run_id')),
    'ENFORCEMENT_ALREADY_SELECTED': steps(rerun({'--input': {'fix': 'an explicit migration; adoption never downgrades an enforced run'}})),
    'SCOPE_TERMINAL': steps(step(START, {'--run-id': {'new': True}}, 'A terminal scope takes no new contract: start a new run.', then='new-run')),
    'WORKER_ACTIVE': steps(ENF('reconcile-tool', 'tool-reconciliation', 'Reconcile active or uncertain effect reservations before adoption.')),
    'ENFORCEMENT_TRANSITION_REQUIRED': steps(ENF('effect-transition', 'effect-transition', 'Context edits may revoke resolution, never assert it: record the transition.')),
    'REVIEW_POLICY_BLOCKED': steps(ENF('adopt', 'enforcement-adoption', 'The selected review policy needs shared enforcement: adopt it.', run_id='$run_id')),
    'INVALID_ACTION_CONTEXT': fix('Give the action an object scope and an object context.'),
    'ACTION_CONTEXT_LIMIT': fix('Scope the action context below 256 KiB.'),
    'INVALID_ENFORCEMENT_EVENT': fix('Use a supported enforcement action.'),
    'REPAIR_AUTHORIZATION_REQUIRED': steps(step(['review', 'authorize-model', '--root', '$root', '--run-id', '$run_id', '--input', '<authorization.json>', '--operation-id', '$op:authorize'],
                                                {'--input': {'schema': 'review-authorization'}}, 'A review-only session cannot propose agent repairs; authorize the repair from the run.', then='rerun')),
    'SOURCE_OBSERVATION_REQUIRED': steps(ENF('observe-source', 'observe-source', 'Observe the source the reservation binds.', run_id='$run_id')),
    'SESSION_CONTRACT_REQUIRED': steps(step(['enforcement', 'session-init', '--session', '$session', '--input', '<contract.json>'],
                                            {'--input': {'schema': 'session-contract'}}, 'A standalone review needs its contract first.', then='rerun')),
    'SESSION_CONTRACT_BLOCKED': steps(step(['enforcement', 'session-init', '--session', '$session', '--input', '<replacement.json>'],
                                           {'--input': {'schema': 'session-contract', 'needs': 'an explicit replacement request'}}, 'A replacement contract needs an explicit request.', then='rerun')),
    'PROTECTION_INVENTORY_BLOCKED': steps(ask(
        'protection-inventory-approval', ['enforcement', 'protect-inventory', '--root', '$root', '--input', '<inventory.json>',
                                          '--operation-id', '$op:protect-inventory'],
        {'--input': {'schema': 'protect-inventory', 'run_id': '$run_id',
                     'needs': 'the person\'s exact authorization: {approved: true, actor_id, reason, inventory_hash, governing_digest}'}},
        'The exact governing inventory needs the person\'s authorization; an agent cannot give it.', then='rerun')),
    # Task 27c F1c: declaring the inventory is the person's authorization, so this is the same human decision as BLOCKED.
    'PROTECTION_INVENTORY_REQUIRED': steps(ask(
        'protection-inventory-approval', ['enforcement', 'protect-inventory', '--root', '$root', '--input', '<inventory.json>',
                                          '--operation-id', '$op:protect-inventory'],
        {'--input': {'schema': 'protect-inventory', 'run_id': '$run_id',
                     'needs': 'for each repository without one: repo_id, the protected paths and the person\'s exact authorization '
                              '{approved: true, actor_id, reason, inventory_hash, governing_digest}'}},
        'Each repository of an enforced run needs a protected inventory the person authorizes; an agent cannot give it.', then='rerun')),
    'EFFECT_POLICY_BLOCKED': steps(_EFFECT_EXTENSION),
    'TRANSPORT_RECEIPT_REQUIRED': steps(step(['host', 'model-reconcile', '--root', '$root', '--operation-id', '$op:reconcile', '--file', '<reconcile.json>'],
                                             {'--file': {'schema': 'model-reconciliation'}}, 'A bound worker completion is recorded by its transport adapter, not by a generic event.', then='rerun')),
    'FINDING_CLOSURE_BLOCKED': steps(step(['build', 'verify', '--root', '$root', '--run-id', '$run_id', '--attempt-id', '$attempt_id', '--argv-json', '<test-argv.json>',
                                           '--test-path', '<test-path>', '--target-id', '<target-id>', '--phase', 'green', '--red-proof-id', '<red-proof-id>', '--red-run-id', '$run_id', '--operation-id', '$op:renew-proof'],
                                          VERIFY_INPUTS, 'A protected verification context changed: renew the code proof, then close the finding.', then='rerun')),
    'INDEPENDENT_CLOSURE_REQUIRED': steps(ENF('close-finding', 'finding-closure', 'Close the finding with current proof and an independent disposition.')),
    'FINDING_IMPORT_BLOCKED': fix('--source-root must be an absolute path naming the bound source control root.'),
    'FINDING_IMPORT_SOURCE_UNAVAILABLE': fix('--source-root must be a readable, quiescent store-v2 control root.'),
    'FINDING_IMPORT_DUPLICATE': steps(step(['enforcement', 'finding-disposition', '--root', '$root', '--input', '<disposition.json>', '--operation-id', '$op:finding-disposition'],
                                           {'--input': {'schema': 'finding-disposition'}}, 'The finding is already imported: record its disposition instead.', then='rerun')),
    'FINDING_IMPORT_HASH_MISMATCH': fix('The imported finding hash must match the source finding; export it again.'),
    'FINDING_IMPORT_SEVERITY_MISMATCH': fix('The imported severity must match the source finding.'),
    'FINDING_IMPORT_SOURCE_HEAD_CHANGED': steps(rerun({'--source-root': {'needs': 'the same source, imported again at its new head'}})),
    'FINDING_IMPORT_SOURCE_NOT_OPEN': fix('Import only a finding that is open in the source.'),
    'FINDING_INDEX_BLOCKED': steps(step(VERIFY, {}, 'The finding index does not agree with its records.', then=None), rerun({'--input': {'fix': 'the finding reference'}})),
    'WAIVER_INDEPENDENCE_REQUIRED': steps(ask('waiver-independence', ['run', 'waive-finding', '--root', '$root', '--run-id', '$run_id', '--finding-id', '<finding-id>', '--authorization-json', '<authorization.json>', '--operation-id', '$op:waive'],
                                              {'--authorization-json': {'needs': ['an actor_id independent of the run and not a reviewer or implementer']}}, 'A user decision must come from an actor independent of the run.', then='rerun')),
    'WAIVER_PROVENANCE_REQUIRED': steps(ask('waiver-provenance', ['run', 'waive-finding', '--root', '$root', '--run-id', '$run_id', '--finding-id', '<finding-id>', '--authorization-json', '<authorization.json>', '--operation-id', '$op:waive'],
                                            {'--authorization-json': {'needs': ["provenance {kind: 'user-message', ref} naming the user's message"]}}, 'A user decision needs provenance naming the user\'s message.', then='rerun')),
    'WAIVER_SEVERITY_FORBIDDEN': steps(ask('waiver-severity', ['run', 'resolve-finding', '--root', '$root', '--run-id', '$run_id', '--finding-id', '<finding-id>', '--actor-id', '<actor-id>', '--why', '<why>', '--evidence-refs-json', '<evidence-refs.json>', '--operation-id', '$op:resolve'],
                                         {'--actor-id': ACTOR, '--evidence-refs-json': {'from': 'the fix evidence'}}, 'A critical or important finding cannot be waived under review policy v1: fix it and resolve it with evidence.', then='rerun')),
    'CLARIFICATION_LIMIT': steps(step(['enforcement', 'answer', '--root', '$root', '--input', '<answer.json>', '--operation-id', '$op:answer'], {'--input': {'schema': 'clarification-answer'}},
                                      'Answer or scope pending questions before adding more.', then='rerun')),
    'INVALID_QUESTION': fix('A question needs an id, text and the current source and specification binding.'),
    'INVALID_QUESTION_SCOPE': fix('Scope the question to known work item ids, or to unknown.'),
    'INVALID_USER_ANSWER': fix('Record the actual user answer to the exact pending question version.'),
    'INVALID_CLARIFICATION': fix('Use only bounded, finite clarification fields; authority and history cannot be supplied.'),
}, scope='enforcement')

# -- hosts, native workers and hook decisions ------------------------------------------------------------------------------
BRIEF = ['host', 'brief', '--root', '$root', '--binding-id', '$binding_id', '--revision', '$revision']
register({
    'BINDING_REQUIRED': steps(step(ATTACH, {'--file': {'schema': 'host-attachment', 'binding_id': '$binding_id'}, '--loaded-release': {'from': 'the installed release descriptor'}},
                                   'Attach the session to the run so the binding is known.', then='rerun')),
    'SOURCE_RELEASE_UNKNOWN': fix('The source attachment must record its installed package root.'),
    'RELEASE_CHANGED': steps(step(['host', 'handoff-prepare', '--root', '$root', '--file', '<handoff.json>', '--operation-id', '$op:handoff'],
                                  {'--file': {'schema': 'host-handoff'}}, 'The package changed while it was transferred; the source still owns the binding. Prepare the handoff again.', then='rerun')),
    'HOST_CONFLICT': steps(step(HOST_STATUS, {'--host': {'needs': 'claude or codex: the host of this session'}}, 'Read the session\'s current binding and revision.', then=None), rerun({'--file': {'fix': 'the host event for the current binding revision'}})),
    'INVALID_EVENT': fix('Correct the host event: supported kind, known host and role, and the current binding revision.', scope='host'),
    'INVALID_HOST': fix('Name a supported host (claude or codex) and the actual session id.'),
    'LOCATOR_INVALID': steps(step(ATTACH, {'--file': {'schema': 'host-attachment', 'binding_id': '$binding_id'}, '--loaded-release': {'from': 'the installed release descriptor'}},
                                  'Repair the attachment locator from the journal by attaching again.', then='rerun')),
    'GOAL_AUTHORIZATION_REQUIRED': steps(step(['host', 'goal-bind', '--root', '$root', '--file', '<goal.json>', '--operation-id', '$op:goal-bind'],
                                              {'--file': {'schema': 'host-goal', 'needs': ['the user\'s authorization of the goal']}}, 'Bind the goal with the user\'s authorization.', then='rerun')),
    'GOAL_CONTRACT_STALE': steps(step(['host', 'goal-status', '--root', '$root', '--binding-id', '$binding_id'], {}, 'Read the goal contract the run now holds.', then=None),
                                 rerun({'--file': {'fix': 'the goal bound to the current contract'}})),
    'LEGACY_ADOPTION_REQUIRED': steps(step(['host', 'legacy-adopt', '--root', '$root', '--file', '<adoption.json>', '--loaded-release', '<release>', '--operation-id', '$op:legacy-adopt'],
                                           {'--file': {'schema': 'host-legacy-adoption'}, '--loaded-release': {'from': 'the installed release descriptor'}}, 'Adopt the legacy binding first.', then='rerun')),
    'MODEL_POLICY_BLOCKED': steps(step(['host', 'profile-resolve', '--root', '$root', '--binding-id', '$binding_id', '--revision', '$revision', '--stage', '<stage>'], {},
                                       'Read which model the policy allows for this stage.', then=None),
                                  step(['host', 'model-override', '--root', '$root', '--file', '<override.json>', '--operation-id', '$op:override'],
                                       {'--file': {'schema': 'model-override', 'needs': ['an allowed model for the stage']}}, 'Or record an allowed model override.', then='rerun')),
    'MODEL_REPLACEMENT_REQUIRED': steps(step(['host', 'model-override', '--root', '$root', '--file', '<override.json>', '--operation-id', '$op:override'],
                                             {'--file': {'schema': 'model-override', 'needs': ['the replacement model and why']}}, 'The recorded model is no longer available: name its replacement.', then='rerun')),
    'DECLARED_EVIDENCE_REQUIRED': steps(step(['review', 'model-authorizations', '--root', '$root', '--run-id', '$run_id'], {}, 'Read the reviewer authorizations and what they declare.', then=None),
                                        step(['review', 'model-proposal', '--root', '$root', '--run-id', '$run_id', '--input', '<selection.json>'], {'--input': {'schema': 'review-shipped-selection', 'run_id': '$run_id'}},
                                             'Propose a reviewer whose effort the host declares.', then='rerun')),
    'STRICT_UNOBSERVABLE': steps(step(['host', 'model-discover', '--root', '$root', '--binding-id', '$binding_id', '--revision', '$revision', '--refresh'], {},
                                      'Strict mode needs observable effort: refresh host discovery, or use advisory mode in the model policy.', then='rerun')),
    'EFFECTIVE_CONFIGURATION_UNOBSERVABLE': steps(step(['host', 'model-discover', '--root', '$root', '--binding-id', '$binding_id', '--revision', '$revision', '--refresh'], {},
                                                       'The host\'s effective configuration cannot be observed: refresh discovery, then run again.', then='rerun')),
    'NO_VALIDATED_PERMITTED_MODEL': steps(step(['host', 'model-discover', '--root', '$root', '--binding-id', '$binding_id', '--revision', '$revision', '--refresh'], {},
                                               'No discovered model is both permitted and validated: refresh discovery.', then='rerun')),
    'NATIVE_INPUT_REQUIRED': fix('The delegation request must be an object with the fields its stage needs.'),
    'NATIVE_MESSAGE_EVIDENCE_INVALID': corrupt('Native message evidence is missing, corrupt or substituted.'),
    'NATIVE_CONTEXT_BUDGET_INVALID': fix('context_max_bytes must be a positive integer.'),
    'NATIVE_PATH_INVALID': steps(step(['host', 'delegation-prepare', '--root', '$root', '--file', '<delegation.json>'], {'--file': {'schema': 'delegation-request'}},
                                      'Prepare an interactive path with delegation-prepare.', then='rerun')),
    'NATIVE_INVOCATION_REQUIRED': steps(step(LOOK_HOST, {}, 'This binding needs a running invocation: read the task state, then start the invocation.', then=None)),
    'NATIVE_STOP_CONFIRMATION_REQUIRED': steps(step(['host', 'model-reconcile', '--root', '$root', '--operation-id', '$op:reconcile', '--file', '<reconcile.json>'],
                                                    {'--file': {'schema': 'model-reconciliation', 'needs': ['confirmation that the native process and its children were inspected and stopped']}},
                                                    'Inspect and stop the native process and its children, then record the reconciliation.', then='rerun')),
    'NATIVE_TASK_SCOPE': steps(step(['host', 'task-bind', '--root', '$root', '--file', '<task-binding.json>', '--operation-id', '$op:task-bind'],
                                    {'--file': {'schema': 'host-task-binding', 'needs': ['scope implementation, review or acceptance']}}, 'Only implementation, review and acceptance map a native host task.', then='rerun')),
    'NATIVE_INVOCATION_ACTIVE': steps(step(LOOK_HOST, {}, 'The worker is still running. Wait for it, or reconcile it if it stopped.', then=None),
                                      step(['host', 'model-reconcile', '--root', '$root', '--operation-id', '$op:reconcile', '--file', '<reconcile.json>'],
                                           {'--file': {'schema': 'model-reconciliation'}}, 'Reconcile a stopped worker.', then='rerun')),
    'INTERACTIVE_RECONCILE_REQUIRED': steps(step(['host', 'model-reconcile', '--root', '$root', '--operation-id', '$op:reconcile', '--file', '<reconcile.json>'],
                                                 {'--file': {'schema': 'model-reconciliation'}}, 'Reconcile the stopped interactive worker before routing again.', then='rerun')),
    'INTERACTIVE_PATH_INVALID': fix('Name the interactive execution path the stage uses.'),
    'NATIVE_ACCESS_DENIED': steps(rerun({'--file': {'fix': 'a request for implementation work only; write access is restricted to authorized implementation'}})),
    'PROFILE_UNAVAILABLE': steps(rerun({'--stage': {'needs': 'a known stage name'}})),
    'CONTEXT_PRELOAD_REJECTED': fix('Drop the preloads: the full task view already owns the required skills.'),
    'CONTEXT_PRELOAD_INVALID': fix('Preloads must be a list of known skill names.'),
    'ESCALATION_CONFLICT': steps(rerun({'--file': {'fix': 'name the last stopped lineage invocation in the retry'}})),
    'ESCALATION_UNAVAILABLE': steps(step(LOOK_HOST, {}, 'No escalation applies to this task; read its routing state.', then=None)),
    'ESCALATION_PREDECESSOR_MISMATCH': steps(rerun({'--file': {'fix': 'the escalation must name its recorded predecessor invocation'}})),
    'ROUTING_CONFIGURATION_CHANGED': steps(step(BRIEF, {}, 'The routing configuration changed after it was read: read the current brief.', then=None),
                                           rerun({'--file': {'fix': 'the request against the current routing configuration'}})),
    'ROUTING_ESCALATION_CONTROLS': fix('Name the escalation controls the routing profile requires.'),
    'ROUTING_EVALUATION_INVALID': fix('Give a case object and a result object.'),
    'ROUTING_EVIDENCE_INVALID': fix('Routing evidence must match the immutable task and invocation scope.'),
    'TASK_FACTS_INVALID': fix('Task facts must be bounded, valid and match the current scope.'),
    'TASK_DETERMINISTIC_MISMATCH': fix('Only existing deterministic helper stages may bypass a model.'),
    'NATIVE_ORPHAN_RECONCILED': steps(step(LOOK_HOST, {}, 'A stopped worker was reconciled; read the task state, then continue.', then=None)),
    'TOOL_RECONCILED': steps(step(LOOK_HOST, {}, 'The tool was reconciled; read the task state, then continue.', then=None)),
    'HOOK_INPUT_INVALID': steps(step(LOOK_HOST, {}, 'Name a known hook event and the selected control root.', then=None), scope='hook'),
    'HOOK_INTERNAL_ERROR': steps(step(LOOK_HOST, {}, 'The helper failed inside a hook; the read-only check shows the same task state.', then=None), scope='hook'),
    'HOOK_OUTPUT_INVALID': steps(step(LOOK_HOST, {}, 'The hook output was invalid; the read-only check shows the same task state.', then=None), scope='hook'),
    'HOOK_DEADLINE_EXCEEDED': steps(step(BRIEF + ['--max-bytes', '16384'], {}, 'Compose the brief outside the hook deadline.', then=None), scope='hook'),
    'HOOK_INPUT_UNAVAILABLE': steps(step(LOOK_HOST, {}, 'The hook input could not be read; the read-only check shows the same task state.', then=None), scope='hook'),
    'HOOK_REFERENCE_INVALID': steps(step(BRIEF, {}, 'A hook reference was invalid; compose the brief directly.', then=None), scope='hook'),
    # Completion decisions of a mapped host task.
    'INVOCATION_SCOPE_MISMATCH': steps(step(BRIEF, {}, 'The invocation receipt does not match the task\'s binding, stage, role and work scope: read the task\'s scope.', then=None),
                                       step(['host', 'task-bind', '--root', '$root', '--file', '<task-binding.json>', '--operation-id', '$op:task-bind'],
                                            {'--file': {'schema': 'host-task-binding', 'needs': ['the binding, stage and role of the invocation']}}, 'Bind the task to the scope its invocation ran in.', then='rerun')),
    'INVOCATION_INTERRUPTED': steps(step(['host', 'model-reconcile', '--root', '$root', '--operation-id', '$op:reconcile', '--file', '<reconcile.json>'],
                                         {'--file': {'schema': 'model-reconciliation'}}, 'The invocation was interrupted: reconcile it, then run the stage again.', then='rerun')),
    'REVIEW_PACKAGE_STALE': steps(step(PACKAGE, {'--role': {'needs': 'item, branch or acceptance: the role of the stale package'}, '--repositories-json': {'schema': 'repositories'}}, 'The review package no longer matches the plan, policy or proofs: prepare a new one.', then=RECORD_REVIEW),
                                  step(RECORD_REVIEW, {'--report-json': {'schema': 'review-report'}}, 'Record the independent review of the new package.', then='rerun')),
    'REVIEWER_NOT_INDEPENDENT': steps(step(ATTACH, {'--file': {'schema': 'host-attachment', 'needs': ['an actor_id that never implemented in this run']}, '--loaded-release': {'from': 'the installed release descriptor'}},
                                           'The reviewer acted as implementer: attach an independent reviewer session.', then='rerun')),
    'ASSESSMENT_INPUTS_INVALID': steps(step(RECORD_REVIEW, {'--report-json': {'schema': 'review-report', 'needs': ['assessments covering every input the package binds']}},
                                            'The recorded assessment does not cover the package inputs: record it again.', then='rerun')),
    'ASSESSMENT_REQUIRED': steps(step(RECORD_REVIEW, {'--report-json': {'schema': 'review-report'}}, 'Record the independent assessment of the package.', then='rerun')),
    'TERMINAL_DELIVERY_REQUIRED': steps(step(['delivery', 'prepare', '--root', '$root', '--run-id', '$run_id', '--repositories-json', '<repositories.json>', '--outcome', 'pull-request'],
                                             {'--repositories-json': {'schema': 'repositories'}, '--outcome': {'needs': 'local-merge, pull-request or retained-branch'}}, 'Prepare the delivery manifest.',
                                             then=['delivery', 'verify', '--root', '$root', '--run-id', '$run_id', '--manifest-file', '<manifest.json>', '--confirm-hash', '<confirm-hash>', '--repositories-json', '<repositories.json>']),
                                         step(['delivery', 'verify', '--root', '$root', '--run-id', '$run_id', '--manifest-file', '<manifest.json>', '--confirm-hash', '<confirm-hash>', '--repositories-json', '<repositories.json>'],
                                              {'--confirm-hash': {'from': 'delivery prepare'}}, 'Verify the manifest.',
                                              then=['delivery', 'record', '--root', '$root', '--run-id', '$run_id', '--manifest-file', '<manifest.json>', '--actual-result-file', '<actual-result.json>', '--operation-id', '$op:delivery']),
                                         step(['delivery', 'record', '--root', '$root', '--run-id', '$run_id', '--manifest-file', '<manifest.json>', '--actual-result-file', '<actual-result.json>', '--operation-id', '$op:delivery'],
                                              {'--actual-result-file': {'from': 'the actual delivery result'}}, 'Record the delivery.', then='rerun')),
}, scope='host')

# -- reviews, sessions, effects and tools ---------------------------------------------------------------------------------
SESSION_STATUS = ['review', 'status', '--session', '$session']
RECONCILE_TOOL = ENF('reconcile-tool', 'tool-reconciliation', 'Reconcile the uncertain tool; never launch it again.')
register({
    'REVIEW_DRIVER_BLOCKED': steps(step(STATUS, {}, 'Read the stage and host instruction the driver returned.', then=None), rerun({'--input': {'fix': 'a scoped object request for the current stage'}})),
    'REVIEW_DRIVER_HANDOFF': steps(step(STATUS, {}, 'Follow the workflow stage and host instruction the helper returned; no missing command exists.', then=None)),
    'REVIEW_SUMMARY_BLOCKED': steps(rerun({'--session': {'needs': 'a standalone review session, or --root with --run-id of an actual run'}})),
    'REVIEW_MODEL_BLOCKED': steps(rerun({'--input': {'fix': 'the review request run must equal the --run-id of this command'}})),
    # Task 27i-3 item 5: refused before any effect, so the same request without (or with a corrected) correction_of reruns.
    'REVIEW_CORRECTION_UNAVAILABLE': steps(rerun({'--input': {'fix': 'remove correction_of, or name the invocation_id of '
                                                                     'this perspective\'s refused report on this package'}},
                                                 'correction_of must name the receipt of a report from this perspective on this '
                                                 'package that review record refused on a mechanical field.')),
    'PR_REJECTED': steps(step(START, {'--run-id': {'new': True}}, 'A human rejected this PR delivery: start a fresh run.', then='new-run')),
    'PR_GOVERNING_INPUTS_STALE': steps(step(START, {'--run-id': {'new': True}}, 'The approved specification or governing inputs changed: start a new run from them.', then='new-run')),
    'RUN_GOVERNING_INPUTS_STALE': steps(step(START, {'--run-id': {'new': True}}, 'This run uses prior governing inputs: keep it for audit and start a new run.', then='new-run')),
    'REVIEW_PREREQUISITES_REQUIRED': steps(step(['review', 'prerequisites', '--root', '$root', '--run-id', '$run_id', '--input', '<prerequisites.json>', '--operation-id', '$op:prerequisites'],
                                                {'--input': {'schema': 'review-prerequisites', 'run_id': '$run_id'}}, 'Record the review prerequisites first.', then='rerun')),
    'SPECIALIST_CONTROLS_REQUIRED': steps(step(['review', 'dispatch', '--root', '$root', '--run-id', '$run_id', '--input', '<dispatch.json>', '--operation-id', '$op:dispatch', '--expected-version', '1'],
                                               {'--input': {'schema': 'review-dispatch', 'needs': ['the specialist controls the profile requires']}, '--expected-version': {'from': 'run status state_version'}}, 'Dispatch the specialist with its required controls.', then='rerun')),
    'REVIEW_RECORD_INVALID': fix('Review facts must be finite and structured: package hash, actor, invocation and report.'),
    'DECLARED_EFFORT_INSUFFICIENT': steps(step(['review', 'model-proposal', '--root', '$root', '--run-id', '$run_id', '--input', '<selection.json>'],
                                               {'--input': {'schema': 'review-shipped-selection', 'needs': ['a reviewer whose declared effort meets the review policy']}}, 'Choose a reviewer whose declared effort meets the review policy.', then='rerun')),
    'ORCHESTRATION_BLOCKED': steps(step(STATUS, {}, 'Read the orchestration state and its next action.', then=None), rerun({'--input': {'fix': 'a known orchestration transition'}})),
    'IMPLEMENTATION_CONTRACT_BLOCKED': steps(step(['review', 'contract', '--root', '$root', '--run-id', '$run_id', '--input', '<contract.json>', '--operation-id', '$op:contract'],
                                                  {'--input': {'schema': 'implementation-contract', 'item_id': '$item_id'}}, 'Record the implementation contract the refusal names.', then='rerun')),
    'ADVERSARIAL_REVIEW_BLOCKED': adversarial_blocked,
    'REVIEW_REPORT_INVALID': report_invalid,
    'ORACLE_REVIEW_REQUIRED': steps(step(RECORD_REVIEW, {'--report-json': {'schema': 'review-report', 'needs': ['the oracle (independent) review of the verification contract']}}, 'Record the oracle review.', then='rerun')),
    'PROTECTION_RECEIPT_REQUIRED': steps(ENF('protect-inventory', 'protect-inventory', 'Record the protection receipts for the declared inventory.', run_id='$run_id')),
    'STANDALONE_REVIEW_BLOCKED': steps(step(SESSION_STATUS, {}, 'Read the standalone review session.', then=None)),
    'SESSION_EVIDENCE_BLOCKED': steps(step(SESSION_STATUS, {}, 'Read the session evidence state.', then=None)),
    'SESSION_MODEL_BLOCKED': steps(step(SESSION_STATUS, {}, 'Read the session model state.', then=None)),
    'SESSION_REPAIR_BLOCKED': steps(step(SESSION_STATUS, {}, 'Read the session repair state.', then=None)),
    'SESSION_MODEL_UNCERTAIN': steps(step(['enforcement', 'session-reconcile', '--session', '$session', '--operation-id', '$op:session-reconcile', '--input', '<reconcile.json>'],
                                          {'--input': {'schema': 'session-reconciliation'}}, 'Observe and reconcile the original stopped worker; never relaunch it.', then='rerun')),
    'MODEL_SUBSTITUTED': steps(step(SESSION_STATUS, {}, 'The configured model, effort or provider differs from the one recorded: read the session.', then=None),
                               rerun({'--input': {'fix': 'the model, effort and provider the session recorded'}})),
    'EXECUTION_UNCERTAIN': steps(step(['enforcement', 'session-reconcile', '--session', '$session', '--operation-id', '$op:session-reconcile', '--input', '<reconcile.json>'],
                                      {'--input': {'schema': 'session-reconciliation'}}, 'Execution is already reserved: inspect and reconcile it; never rerun.', then='rerun')),
    'INVALID_SESSION_EVENT': fix('Use a supported session evidence event.'),
    'SESSION_SIZE_LIMIT': fix('Keep the session manifest within its bounded storage contract.'),
    'SESSION_UNAVAILABLE': steps(step(['review', 'start', '--session', '$session', '--repository', '<repository>', '--input', '<contract.json>'],
                                      {'--input': {'schema': 'session-contract'}}, 'An existing regular session database is required: start the session.', then='rerun')),
    'INVALID_SESSION': fix('Initialize only the scope and the contract; evidence, claims and approvals are recorded later.'),
    'SESSION_INSIDE_SCOPE': steps(rerun({'--session': {'needs': 'a session path outside every reviewed repository'}})),
    'SESSION_JSON_INVALID': fix('Session records take finite JSON values.'),
    'SESSION_EXISTS': steps(step(SESSION_STATUS, {}, 'The session exists: read it instead of starting it again.', then=None)),
    'INVALID_OPERATION_ID': steps(rerun({'--operation-id': {'needs': 'a bounded operation id (letters, digits, dot, dash, colon)'}})),
    'EFFECT_BLOCKED': effect_blocked,
    'REVIEW_DISPATCH_BLOCKED': steps(step(STATUS, {}, 'Dispatch is blocked ({reason_code}) and no recovery is registered for that block: read the run and report it.', then=None)),
    'REVIEW_PREPARATION_CHANGED': preparation_changed,
    'EFFECT_LIMITS_MISSING': steps(_EFFECT_LIMITS),
    'EFFECT_ALREADY_CLAIMED': steps(RECONCILE_TOOL),
    'PRICE_UNKNOWN': fix('Give a known finite reservation cost before dispatch.'),
    'WORKER_RECONCILIATION_REQUIRED': steps(ENF('reconcile-tool', 'tool-reconciliation', 'Reconcile the stopped or uncertain worker.')),
    'REPOSITORY_BINDING_CHANGED': steps(step(REGISTER, {'--location': {'path': 'the repository location this run is bound to'}}, 'The registered location differs from the bound run: register the bound location again, or start a new run.', then='rerun')),
    'TOOL_EXECUTION_ACTIVE': steps(RECONCILE_TOOL),
    'TOOL_EXECUTION_REQUIRED': steps(ENF('claim', 'execution-claim', 'Record the execution, source and protection claim before the tool runs.')),
    'INVALID_TOOL_EXECUTION': fix('A tool execution needs a bound coordinator and source.'),
    'AUTHORIZATION_USED': steps(RECONCILE_TOOL),
    'EXECUTION_OWNER_MISMATCH': steps(RECONCILE_TOOL),
    'EXECUTION_INTERRUPTED': steps(rerun({'--operation-id': {'needs': 'a new operation ID: the interrupted execution is kept, and fresh evidence needs a new one'}})),
    'PIN_OWNER_ACTIVE': steps(step(['state', 'pins', '--root', '$root'], {}, 'A reservation still has a live OS owner: stop or reconcile that worker first.', then=None),
                              step(['state', 'pins', '--root', '$root', '--reconcile', '--operation-id', '$op:pins', '--actor-id', '<actor-id>'], {'--actor-id': ACTOR}, 'Reconcile once the owner has stopped.', then='rerun')),
    'PROPOSAL_VERSION_REQUIRED': steps(step(['enforcement', 'propose-protected-change', '--root', '$root', '--input', '<proposal.json>', '--operation-id', '$op:protected-propose'],
                                            {'--input': {'schema': 'protected-change-proposal', 'proposal_version': 2, 'run_id': '$run_id'}}, 'New protected-change proposals carry proposal_version 2.', then='rerun')),
}, scope='review')

# -- context, documents and governing inputs -------------------------------------------------------------------------------
register({
    'BRIEF_BUDGET_EXCEEDED': steps(rerun({'--max-bytes': {'needs': 'at least {required_bytes} bytes: the mandatory brief content does not fit the budget'}})),
    'INVALID_BRIEF_BUDGET': arg('--max-bytes', '65536', 'a positive integer byte budget'),
    'CONTEXT_REQUIRED_SOURCE_MISSING': steps(step(CONTEXT_RESOLVE, {'--overrides': {'needs': 'the required source registered again'}}, 'A required source is no longer registered: resolve the context with it.', then='rerun')),
    'CONTEXT_SOURCE_CHANGED': steps(rerun({'sources': {'settle': 'stop editing the sources while the context is assembled'}}, 'A source changed while the context was assembled; assemble it again.')),
    'CONTEXT_SOURCE_INVALID': fix('A source must be a visible file inside its registered repository.'),
    'CONTEXT_ARTIFACT_INVALID': fix('Name a valid content-addressed artifact id (context-artifact inspect --id).'),
    'CONTEXT_ARTIFACT_UNAVAILABLE': steps(step(VERIFY, {}, 'The context artifact is missing or corrupt: verify the control root.', then=None), step(CONTEXT_RESOLVE, {}, 'Assemble the context again to rebuild it.', then='rerun')),
    'CONTEXT_ARTIFACT_OVERFLOW': fix('Select a smaller context artifact; this one exceeds its read bound.'),
    'CONTEXT_CACHE_INVALID': fix('Keep the context cache inside the selected control root.'),
    'CONTEXT_ACCOUNTING_INVALID': steps(step(CONTEXT_RESOLVE, {}, 'Telemetry accounting did not converge; resolve the context again.', then='rerun')),
    'CONTEXT_CHECKPOINT_INVALID': fix('Keep the checkpoint directory inside the selected control root.'),
    'CONTEXT_OPTIONS_INVALID': fix('Do not combine --since-checkpoint with --full-context or reference output.'),
    'CONTEXT_DELTA_INVALID': steps(rerun({'--since-checkpoint': {'omit': 'the delta cannot rebuild its document view; ask for the full context'}})),
    'CONTEXT_PREPARATION_STALE': steps(rerun({'--operation-id': {'needs': 'a new operation ID; the journal advanced after the context was prepared'}}, 'Rebuild the current context before retrying.')),
    'CONTEXT_PREPARATION_INVALID': fix('The preparation directory must be a regular directory, not a symlink, inside the control root.'),
    'CONTEXT_PREPARATION_OVERFLOW': fix('Prepare a smaller context; the preparation exceeds its bound.'),
    'CONTEXT_PARENT_INPUT_OVERFLOW': fix('Pass a smaller parent input; this one exceeds its bound.'),
    'CONTEXT_SCOPE_CHANGED': steps(rerun({'scope': {'needs': 'the scope the context was prepared for; prepare it again after a scope change'}})),
    'CONTEXT_STAGE_UNAVAILABLE': fix('Name a stage the plan defines.'),
    'CONTEXT_FIXTURE_INVALID': fix('Use a supported fixture policy.'),
    'CONTEXT_SPEC_MISSING': steps(step(STORE_SPEC, {'--file': {'schema': 'specification'}}, 'The task view needs the current validated specification.', then='rerun')),
    'CONTEXT_TASK_MISSING': steps(step(STATUS, {}, 'The selected task is absent from the plan: read the plan\'s items.', then=None), rerun({'--item': {'needs': 'a work item id of the plan'}})),
    'CONTEXT_REQUIREMENT_MISSING': steps(step(VALIDATE_PLAN, {'--file': {'schema': 'plan', 'needs': 'requirement ids that exist in the specification'}}, 'The task references requirements the specification lacks.', then='rerun')),
    'CONTEXT_GOVERNING_INCOMPLETE': steps(step(CONTEXT_RESOLVE, {}, 'The applicable governing receipt cannot be projected completely: resolve the governing context again.', then='rerun')),
    'CONTEXT_OPTIONAL_OVERFLOW': steps(rerun({'--max-bytes': {'needs': 'a larger budget, or leave the optional document out'}})),
    'CONTEXT_SELECTOR_INVALID': fix('A Markdown selection needs an exact heading path.'),
    'CONTEXT_SECTION_UNAVAILABLE': fix('The heading {heading} is missing or ambiguous: name an existing, unique heading.'),
    'CONTEXT_POINTER_UNAVAILABLE': fix('The JSON Pointer resolves to nothing: name an existing pointer.'),
    'CONTEXT_DEPENDENCY_UNSUPPORTED': fix('Dynamic or recursive references need a whole-document dependency; select the whole document.'),
    'CONTEXT_DEPENDENCY_UNREGISTERED': steps(step(CONTEXT_RESOLVE, {'--overrides': {'needs': 'the referenced source registered'}}, 'Register the referenced source, then resolve again.', then='rerun')),
    'CONTEXT_SELECTOR_UNSUPPORTED': fix('Use a selector the source type supports.'),
    'DOCUMENTATION_POLICY_INVALID': fix('Correct the documentation policy file.'),
    'REPO_LOCATION_INVALID': steps(rerun({'--location': {'needs': 'an absolute path'}})),
    'INVALID_REPO_ID': steps(rerun({'--repo-id': {'needs': 'a non-empty repository id'}})),
    'REPO_LOCATION_NOT_FOUND': steps(rerun({'--location': {'needs': 'a directory that exists'}})),
    'REPOSITORY_IN_USE': steps(step(STATUS, {}, 'An active run references the repository: finish or discard that run first.', then=None),
                               step(['run', 'discard', '--root', '$root', '--run-id', '$run_id', '--reason', '<reason>', '--actor-id', '<actor-id>', '--operation-id', '$op:discard'],
                                    {'--actor-id': ACTOR, '--reason': {'text': 'why the run is discarded'}}, 'Discard the run if it is abandoned.', then='rerun')),
    'INVALID_DOCUMENT_PROPOSAL': fix('Name at least one document path in --paths.'),
    'DOCUMENT_APPROVAL_REQUIRED': steps(ask('document-approval', ['document', 'approve', '--root', '$root', '--proposal-hash', '<proposal-hash>', '--actor-id', '<approving-human>'],
                                            {'--proposal-hash': {'from': 'document propose'}, '--actor-id': {'needs': 'the user who approves the exact proposal'}}, 'The user approves the exact proposal.', then='rerun')),
    'DOCUMENT_PROPOSAL_STALE': steps(step(['document', 'propose', '--root', '$root', '--repo-id', '<repo-id>', '--paths', '<paths>'], {}, 'Review a new exact diff before approval.', then='rerun')),
    'GOVERNING_INPUT_DRIFT': steps(step(CONTEXT_RESOLVE, {}, 'The governing manifest was removed: resolve the context again, then propose the documents.', then='rerun')),
    'GOVERNING_SOURCE_UNAVAILABLE': steps(step(REGISTER, {'--location': {'path': 'the organization checkout'}}, 'Register the organization checkout.', then='rerun')),
    'GOVERNING_BASELINE_UNAVAILABLE': steps(step(CONTEXT_RESOLVE, {}, 'The accepted before-image is unavailable: do not approve an empty replacement; restore the baseline, then resolve again.', then='rerun')),
    'GOVERNING_SOURCE_STALE': steps(step(REGISTER, {'--location': {'path': 'an organization checkout at the source HEAD'}}, 'Select an up-to-date organization checkout.', then='rerun')),
    'GOVERNING_RULE_SEALED': fix('An organization rule cannot be overridden; remove the override.'),
    'INVALID_GROUND_INTERVIEW': steps(step(['setup', 'ground-check', '--project-dir', '$project_dir'], {}, 'Check the ground interview state.', then=None), rerun({'--input': {'fix': 'the ground interview answers'}})),
    'INVALID_ORG_URL': fix('Give a Git URL for the organization repository.'),
    'INVALID_SETUP_CHOICE': steps(rerun({'--choice': {'needs': 'one of project-only, attach-org or create-org'}})),
    'AMBIGUOUS_ORG_SOURCE': steps(step(['setup', 'inspect', '--project-dir', '$project_dir'], {}, 'Read the registered organization repositories.', then=None), rerun({'--choice': {'needs': 'one registered owning organization repository'}})),
    'ORG_LOCATION_REQUIRED': fix('Name the organization and an explicit absolute target directory.'),
    'ORG_LOCATION_INVALID': fix('Choose a new directory outside the project.'),
    'ORG_INIT_FAILED': steps(step(['setup', 'inspect', '--project-dir', '$project_dir'], {}, 'Git initialization failed: check that git runs and the directory is writable.', then=None), rerun({'--choice': {'fix': 'a writable target directory'}})),
    'PROJECT_REQUIRED': steps(step(['setup', 'inspect', '--project-dir', '$project_dir'], {}, 'Open a Git project and run DevFlow there; initialize Git first if needed.', then=None)),
    'PROJECT_MISMATCH': steps(rerun({'--project-dir': {'needs': 'the repository the working directory belongs to'}})),
    'PROJECT_RELOCATION_REQUIRED': steps(step(REGISTER, {'--location': {'path': 'the new repository location'}}, 'Existing project records need an explicit relocation; no default is chosen.', then='rerun')),
    'AMBIGUOUS_PROJECT': steps(step(['setup', 'inspect', '--project-dir', '$project_dir'], {}, 'Several repository identities refer to this project: select one.', then=None), rerun({'--project-dir': {'needs': 'the project directory of one identity'}})),
    'RUNTIME_UNAVAILABLE': steps(step(['version'], {}, 'DevFlow needs an existing Python 3.11+ runtime: install it and put it on PATH, then check the version.', then=None)),
    'INSTALLED_ROOT_READ_ONLY': steps(rerun({'--root': {'needs': 'a control root outside the installed package'}})),
    'INVALID_GATE_ENV': fix('Gate environment values must be one JSON object of strings.'),
    'GATE_ENV_NOT_ALLOWED': steps(step(['harden', 'configure', '--root', '$root', '--input', '<harden-configure.json>', '--operation-id', '$op:harden-env'],
                                       {'--input': {'schema': 'harden-configure', 'run_id': '$run_id', 'needs': 'the variable names added to env_allow'}}, 'The gate environment names variables that are not on env_allow: allow them, or stop supplying them.', then='rerun')),
    'INVALID_INTERPRETER_ALLOW': fix('interpreter_allow must list distinct entries from the supported inline interpreters.'),
    'INVALID_GATE_TIMEOUT': fix('timeout_seconds must be an integer within the gate timeout range.'),
    'INVALID_GATE_ENV_ALLOW': steps(step(['run', 'amend-item', '--root', '$root', '--run-id', '$run_id', '--item-id', '$item_id', '--replacement-json', '<replacement.json>', '--ruling-json', '<ruling.json>', '--operation-id', '$op:env-allow'],
                                         {'--replacement-json': {'schema': 'work-item', 'needs': 'env_allow: a list of variable names, [] for none'}, '--ruling-json': {'schema': 'amend-ruling'}}, 'Declare env_allow on verification_command.', then='rerun')),
    'GATE_NOT_CONFIGURED': steps(step(['harden', 'configure', '--root', '$root', '--input', '<harden-configure.json>', '--operation-id', '$op:harden'],
                                      {'--input': {'schema': 'harden-configure', 'run_id': '$run_id'}}, 'Record the gate configuration before running it.', then='rerun')),
    'GATE_COMMAND_NOOP': fix('A gate command must check something; true, : and exit 0 do not.'),
    'JUNIT_MARKERS_INVALID': fix('Use a supported assertion-marker definition for JUnit failures.'),
    'LIMIT_UNKNOWN': steps(rerun({'--limit': {'needs': 'a registered limit name (the refusal names the unknown one)'}})),
    'LIMIT_VALUE_INVALID': steps(rerun({'--value': {'needs': 'a positive integer'}})),
    'HOST_UNSUPPORTED': fix('Name a supported destination host: codex or claude.'),
}, scope='context')

# -- native worker failures ----------------------------------------------------------------------------------------------
DISCOVER = ['host', 'model-discover', '--root', '$root', '--binding-id', '$binding_id', '--revision', '$revision', '--refresh']
OVERRIDE = step(['host', 'model-override', '--root', '$root', '--file', '<override.json>', '--operation-id', '$op:override'],
                {'--file': {'schema': 'model-override', 'needs': ['another model the host lists and the policy permits']}},
                'Or run the stage on another permitted model.', then='rerun')
register({
    'NATIVE_UNAVAILABLE': steps(step(DISCOVER, {}, 'The host or model is not available: install the host CLI with the npm or native installer (or put a real executable on PATH, outside the control root and every registered repository), refresh discovery, then run again.', then='rerun'), OVERRIDE),
    'NATIVE_AUTH': steps(rerun({'host-authentication': {'do': 'sign in to the host CLI outside DevFlow (its own login command)'}}, 'The host refused the credentials: sign in again, then run this command again.'), OVERRIDE),
    'NATIVE_QUOTA': steps(rerun({'host-quota': {'do': 'restore the host account\'s quota or credit balance'}}, 'The host account is out of quota or credit.'), OVERRIDE),
    'NATIVE_RATE_LIMIT': steps(rerun({'host-rate-limit': {'do': 'wait until the host\'s rate limit window passes'}}, 'The host rate-limited the request.'), OVERRIDE),
    'NATIVE_CONTEXT': steps(rerun({'--max-bytes': {'needs': 'a smaller context budget; the request exceeded the model\'s context window'}})),
    'NATIVE_NETWORK': steps(rerun({'network': {'do': 'restore the connection to the host service'}},
                                  'The host could not reach its service. If the host reported a timeout of its own and the '
                                  'connection is fine, the service may be slow: DevFlow\'s own deadline is NATIVE_TIMEOUT, and '
                                  'a longer review.invoke_timeout_seconds needs the person\'s run-scoped approval.')),
    'NATIVE_RETIRED': steps(OVERRIDE, step(DISCOVER, {}, 'The model was retired: refresh discovery to see what replaces it.', then='rerun')),
}, scope='native')

# -- storage and maintenance ---------------------------------------------------------------------------------------------
register({
    'CORRUPT_STATE': corrupt('A journal record cannot be read as recorded; this is a store defect, not an input.'),
    'CORRUPT_STORAGE': corrupt('A stored namespace has an invalid shape.'),
    'CORRUPT_DEPENDENCY_INDEX': corrupt('The dependency catalog is missing or stale.'),
    'UNDECLARED_STORAGE_SCOPE': corrupt('A partial scope tried to replace a namespace shape.'),
    'STORAGE_LAYOUT_INVALID': corrupt('The selected v2 layout is missing or invalid.'),
    'INVALID_STORED_RECORD': corrupt('A physical record holds an unrecognized node.'),
    'INVALID_RUN_ARCHIVE': corrupt('A terminal run archive is malformed.'),
    'INVALID_PACKAGE': corrupt('A review package body does not match its logical hash.'),
    'SESSION_CORRUPT': corrupt('A session manifest is missing or oversized.'),
    'STORAGE_OBJECT_INVALID': corrupt('Stored immutable content is invalid.'),
    'INVALID_RAW_EVENT': corrupt('A raw event identity differs from the committed history.'),
    'GC_GRAPH_INVALID': corrupt('Complete history verification failed, so no deletion is authorized.'),
    'STORAGE_VERIFY_FAILED': corrupt('Control verification failed.'),
    'MAINTENANCE_AUDIT_INVALID': corrupt('A maintenance audit is invalid; preserve it.'),
    'MAINTENANCE_METADATA_INVALID': corrupt('Maintenance metadata is invalid; preserve it.'),
    'MAINTENANCE_RECEIPT_INVALID': corrupt('A completed maintenance receipt is invalid.'),
    'STORAGE_OBJECT_CORRUPT': steps(step(VERIFY + ['--full'], {}, 'Published content collided or failed its checksum; originals were kept. Verify every object first.', then=None),
                                    step(RESUME, {'--actor-id': ACTOR, '--operation-id': {'from': 'the original operation ID'}}, 'Resume maintenance only after the root verifies.', then=None)),
    'ARCHIVE_NOT_TERMINAL': steps(step(STATUS, {}, 'Only a terminal run with no active work can be archived: finish or abandon the work first.', then=None)),
    'BACKUP_PATH_INVALID': fix('--output must not contain or replace the control root.'),
    'BACKUP_OUTPUT_EXISTS': fix('--output belongs to another backup request: use a new path.'),
    'BACKUP_SOURCE_INVALID': steps(step(VERIFY, {}, 'The backup source holds a non-regular file: find it, remove it, then back up again.', then=None), rerun({'--output': {'fix': 'the backup once the source holds regular files only'}})),
    'BACKUP_INVALID': steps(step(VERIFY + ['--full'], {}, 'The backup failed its verification: verify the source, then back up to a new path.', then=None), rerun({'--output': {'needs': 'a new path'}})),
    'CONTROL_BUSY': steps(rerun({'--root': {'settle': 'wait until no writer holds uncheckpointed writes in the control root'}})),
    'CONTROL_ROOT_TRACKED': steps(rerun({'--root': {'fix': 'a control root outside git tracking: untrack its files with git rm --cached, or choose another root'}})),
    'CONTROL_ROOT_UNVERIFIED': steps(rerun({'--root': {'fix': 'a control root git can verify: make git run in the project and keep the root outside it'}})),
    'STORAGE_PATH_INVALID': fix('Keep every storage path inside the selected control root.'),
    'UNSUPPORTED_STORAGE_FORMAT': steps(step(['version'], {}, 'The control layout is newer than this helper: upgrade DevFlow, then run again.', then=None)),
    'UNSUPPORTED_STORAGE_SCHEMA': steps(step(['version'], {}, 'The database differs from the schema this helper supports: use the DevFlow release that wrote it.', then=None), step(VERIFY, {}, 'Verify the root.', then=None)),
    'UNSUPPORTED_SCHEMA': steps(step(['version'], {}, 'An event uses a schema newer than this helper: upgrade DevFlow, then run again.', then=None)),
    'SQLITE_UNAVAILABLE': steps(step(['version'], {}, 'Storage v2 needs a Python with the standard-library sqlite3 module: use one, then run again.', then=None)),
    'LEGACY_MIGRATION_REQUIRED': steps(step(DRY_RUN, {}, 'Existing events need a verified migration: inspect the plan first.', then=None)),
    'GC_V2_REQUIRED': steps(step(DRY_RUN, {}, 'Compact or migrate the root to v2 first.', then=None)),
    'MAINTENANCE_IDENTITY_REQUIRED': args({'--operation-id': '$op:maintenance', '--actor-id': '<actor-id>'},
                                          'Explicit --operation-id and --actor-id: the maintenance audit records them; --actor-id is your own actor id, do not ask a person'),
    'MAINTENANCE_PLAN_REQUIRED': steps(step(DRY_RUN, {}, 'Inspect the dry run and read its plan hash.', then=None), rerun({'--plan-hash': {'from': 'the exact plan_hash of the dry run'}})),
    'INVALID_MAINTENANCE_PLAN': steps(step(DRY_RUN, {}, 'The plan hash must be the exact content-bound hash of a current plan.', then=None), rerun({'--plan-hash': {'from': 'the exact plan_hash of the dry run'}})),
    'STALE_MAINTENANCE_PLAN': steps(step(GC_PLAN, {}, 'The root, head, pins or candidates changed: plan again.', then=None), rerun({'--plan-hash': {'from': 'the exact plan_hash of the new plan'}})),
    'STALE_MAINTENANCE_SOURCE': steps(step(DRY_RUN, {}, 'The backup differs from the approved source head: plan again.', then=None), rerun({'--plan-hash': {'from': 'the exact plan_hash of the new plan'}})),
    'MAINTENANCE_BLOCKED': steps(step(GC_PLAN + ['--details'], {}, 'Read the blockers with their reasons.', then=None), rerun({'--root': {'settle': 'resolve each reported blocker'}})),
    'MAINTENANCE_RECOVERY_REQUIRED': steps(step(RESUME, {'--actor-id': ACTOR, '--operation-id': {'from': 'the original compact operation ID'}}, 'Resume with the original compact operation ID and actor.', then='rerun')),
    'MAINTENANCE_IO_FAILED': steps(step(RESUME, {'--actor-id': ACTOR, '--operation-id': {'from': 'the original operation ID'}}, 'The storage operation was interrupted; originals and intent were kept: resume it.', then='rerun')),
    'MAINTENANCE_VERIFICATION_FAILED': steps(step(VERIFY + ['--full'], {}, 'Read what failed verification.', then=None), step(RESUME, {'--actor-id': ACTOR, '--operation-id': {'from': 'the original operation ID'}}, 'Resume once the root verifies.', then='rerun')),
    'STALE_INITIALIZATION_SOURCE': steps(step(VERIFY + ['--full'], {}, 'A legacy writer committed after initialization began: verify both histories, preserve them, then decide.', then=None),
                                         step(RESUME, {'--actor-id': ACTOR, '--operation-id': {'from': 'the original operation ID'}}, 'Resume initialization only after that.', then='rerun')),
    'NO_MAINTENANCE_INTENT': steps(step(DRY_RUN, {}, 'There is nothing to resume: plan a new compaction.', then=None)),
    'INSUFFICIENT_STORAGE': steps(rerun({'--root': {'free': 'disk space for verified staging and a backup; originals were kept'}})),
    'MAINTENANCE_AUDIT_LIMIT': steps(step(VERIFY, {}, 'The audit exceeds its record limit: read it, then archive it per the maintenance guide.', then=None)),
    'STORAGE_OBJECT_UNAVAILABLE': steps(step(VERIFY + ['--full'], {}, 'Required immutable content is unavailable: verify the store before deleting anything.', then=None)),
    'STORAGE_OBJECT_LIMIT': steps(step(GC_PLAN, {}, 'The logical record exceeds a fixed materialization bound that no setting raises: list the retained data that can be released.', then=None),
                                  rerun({'run-record': {'reduce': 'split or shrink the record below the fixed materialization bound, or release retained data first'}})),
    'STORAGE_RECORD_LIMIT': steps(step(GC_PLAN, {}, 'The archive detail exceeds a fixed materialization bound that no setting raises; the original record is kept. List the retained data that can be released.', then=None),
                                  rerun({'run-record': {'reduce': 'split or shrink the archived record below the fixed materialization bound'}})),
    'INVALID_STORAGE_PIN': fix('A reservation kind must be non-empty, bounded metadata.'),
    'EVENT_NOT_FOUND': fix('Name an event sequence that exists (read the journal range first).'),
    'INVALID_EVENT_SEQUENCE': fix('Choose a positive global event sequence.'),
    'INVALID_EVENT_ARCHIVE': fix('Use a supported exact event locator kind.'),
    'INVALID_CHECKPOINT': fix('Use a supported recovery checkpoint kind.'),
}, scope='storage')

# -- pull requests and GitHub ----------------------------------------------------------------------------------------------
PR_REQUEST = {'--request-file': {'schema': 'pr-setup-request', 'needs': ['owner', 'repo', 'base', 'bypass_actors']}}
PR_INSPECT = step(['pr', 'inspect', '--request-file', '<setup-request.json>'], PR_REQUEST, 'Read the live ruleset the request describes.', then=None)
PR_SETUP = step(['pr', 'setup', '--request-file', '<setup-request.json>', '--root', '$root', '--operation-id', '$op:pr-setup'], PR_REQUEST,
                'Configure and verify the PR policy (a new operation ID for each attempt).', then='rerun')
PR_PUBLISH = ['pr', 'publish', '--root', '$root', '--run-id', '$run_id', '--review-id', '<review-id>', '--operation-id', '$op:pr-publish']
PR_PACKAGE = ['review', 'pr-package', '--root', '$root', '--run-id', '$run_id', '--repository', '<repository>', '--operation-id', '$op:pr-package']
register({
    'GITHUB_CLI_MISSING': steps(step(['pr', 'inspect', '--request-file', '<setup-request.json>'], PR_REQUEST, 'Install the GitHub CLI (gh), sign in with it, and put it on PATH; this command then reads the live ruleset.', then=None)),
    'GITHUB_REQUEST_INVALID': fix('Use a supported GitHub API method and a path under /repos.'),
    'GITHUB_RESPONSE_INVALID': steps(PR_INSPECT, rerun({'github': {'check': 'the API response must be a JSON object or array; check gh authentication and the repository access'}})),
    'GITHUB_WRITE_UNCERTAIN': steps(PR_INSPECT, step(['pr', 'refresh', '--root', '$root', '--run-id', '$run_id', '--manifest-file', '<manifest.json>', '--operation-id', '$op:pr-refresh'],
                                                     {'--manifest-file': {'from': 'the verified delivery manifest'}}, 'Read what GitHub holds before any write is repeated.', then='rerun')),
    'PR_REQUEST_INVALID': fix('The request file must contain a JSON object.'),
    'PR_SETUP_REQUEST_INVALID': fix('The setup request needs owner, repo, base and bypass_actors.'),
    'PR_REPOSITORY_INVALID': fix('Give the GitHub owner and repository names.'),
    'PR_BASE_INVALID': fix('Give a valid target branch name as base.'),
    'PR_BYPASS_ACTOR_INVALID': fix('Choose at least one trusted direct-push bypass actor of a supported kind.'),
    'PR_SETUP_REQUIRED': steps(PR_INSPECT, step(['pr', 'setup', '--request-file', '<setup-request.json>', '--root', '$root', '--operation-id', '$op:pr-setup'], PR_REQUEST, 'Verified PR setup is required first.', then='rerun')),
    'PR_SETUP_STALE': steps(PR_INSPECT, PR_SETUP),
    'PR_SETUP_FAILED': steps(PR_SETUP, rerun({'--request-file': {'fix': 'the inputs the failed setup named'}, '--operation-id': {'needs': 'a new operation ID'}})),
    'PR_SETUP_UNCERTAIN': steps(PR_INSPECT, step(['pr', 'setup', '--request-file', '<setup-request.json>', '--root', '$root', '--operation-id', '$op:pr-setup'], PR_REQUEST, 'Verify the policy with the same operation ID; never repeat an uncertain write blindly.', then='rerun')),
    'PR_RULESET_LIST_INCOMPLETE': steps(PR_INSPECT, PR_SETUP),
    'PR_RULESET_CONFLICT': steps(PR_INSPECT, rerun({'--request-file': {'fix': 'remove the duplicate DevFlow rulesets on GitHub so exactly one exists'}})),
    'PR_RULESET_UNVERIFIED': steps(PR_INSPECT, PR_SETUP),
    'PR_OPEN_FAILED': steps(rerun({'--request-file': {'fix': 'the PR request the failed open named'}, '--operation-id': {'needs': 'a new operation ID'}})),
    'PR_MANIFEST_INVALID': steps(step(['delivery', 'prepare', '--root', '$root', '--run-id', '$run_id', '--repositories-json', '<repositories.json>', '--outcome', 'pull-request'],
                                      {'--repositories-json': {'schema': 'repositories'}, '--outcome': {'needs': 'local-merge, pull-request or retained-branch'}}, 'Prepare and verify the delivery manifest, then give its file.', then=None),
                                 rerun({'--manifest-file': {'fix': 'a verified delivery manifest JSON file'}})),
    'PR_NOT_OPEN': steps(step(['pr', 'open', '--root', '$root', '--run-id', '$run_id', '--manifest-file', '<manifest.json>', '--request-file', '<pr-request.json>', '--operation-id', '$op:pr-open'],
                              {'--manifest-file': {'from': 'delivery verify'}, '--request-file': {'schema': 'pr-request', 'needs': ['setup_operation_id']}}, 'Open the PR first.', then='rerun')),
    'PR_IDENTITY_STALE': steps(step(['pr', 'refresh', '--root', '$root', '--run-id', '$run_id', '--manifest-file', '<manifest.json>', '--operation-id', '$op:pr-refresh'],
                                    {'--manifest-file': {'from': 'the verified delivery manifest'}}, 'The hosted PR identity or target changed: refresh the delivery against it.', then='rerun')),
    'PR_IDENTITY_AMBIGUOUS': steps(PR_INSPECT, rerun({'github': {'check': 'the PR lookup was incomplete or ambiguous; remove the duplicate PRs on GitHub, then look up again'}})),
    'PR_HEAD_STALE': steps(step(['pr', 'sync', '--root', '$root', '--run-id', '$run_id', '--operation-id', '$op:pr-sync'], {}, 'The PR is not open on the verified target and head: sync it.', then='rerun')),
    'PR_SYNC_NOT_NEEDED': steps(step(PR_PUBLISH, {'--review-id': {'from': 'the latest PR review (run status)'}}, 'The hosted head and base did not change: publish the review.', then='rerun')),
    'PR_SYNC_UNAVAILABLE': steps(step(STATUS, {}, 'Sync needs an active pending PR outside rework.', then=None)),
    'PR_REVIEW_REQUIRED': steps(step(PR_PACKAGE, {}, 'Prepare the PR package an independent reviewer assesses.', then=RECORD_REVIEW), step(RECORD_REVIEW, {'--report-json': {'schema': 'review-report'}}, 'Record the PR review.', then='rerun')),
    'PR_REVIEW_STALE': steps(step(PR_PACKAGE, {}, 'The package or the local head changed: prepare a new PR package.', then=RECORD_REVIEW), step(RECORD_REVIEW, {'--report-json': {'schema': 'review-report'}}, 'Record the review of the new package.', then='rerun')),
    'PR_PACKAGE_ENVELOPE_REQUIRED': steps(step(PR_PACKAGE, {}, 'This package predates the hosted-text envelope: prepare it again.', then='rerun')),
    'PR_STATUS_REQUIRED': steps(step(PR_PUBLISH, {'--review-id': {'from': 'the latest PR review (run status)'}}, 'Publish the review to confirm the PR status first.', then='rerun')),
    'PR_STATUS_STALE': steps(step(PR_PUBLISH, {'--review-id': {'from': 'the latest PR review (run status)'}}, 'The required status is not the confirmed current success: publish again.', then='rerun')),
    'PR_STATUS_UNVERIFIED': steps(PR_INSPECT, step(PR_PUBLISH, {'--review-id': {'from': 'the latest PR review'}}, 'The GitHub status history is invalid: read it, then publish again.', then='rerun')),
    'PR_OUTCOME_UNCERTAIN': steps(PR_INSPECT, step(['pr', 'open', '--root', '$root', '--run-id', '$run_id', '--manifest-file', '<manifest.json>', '--request-file', '<pr-request.json>', '--operation-id', '<same-operation-id>'],
                                                   {'--operation-id': {'from': 'the same operation ID as the uncertain open; it reconciles instead of opening twice'}}, 'No matching PR was found: reconcile with the same operation ID.', then='rerun')),
}, scope='pr')

# -- improvement, issues, stats, repair and the rest --------------------------------------------------------------------------
register({
    'CANDIDATE_REQUIRED': fix('Give the candidate artifact hash.'),
    'CASE_SET_EMPTY': fix('Give the approved case set (case-approve first).'),
    'CASE_SET_MISMATCH': fix('Baseline and candidate must use the same case hashes and scoring version.'),
    'CASE_NOT_APPROVED': steps(step(['improve', 'case-approve', '--root', '$root', '--input', '<case-approval.json>', '--operation-id', '$op:case-approve'],
                                    {'--input': {'schema': 'improvement-case-approval', 'needs': ['the case ids and the user who approves them']}}, 'Approve the cases first.', then='rerun')),
    'INVALID_CASE': fix('A case needs an executable argv.'),
    'INVALID_FEEDBACK': fix('Feedback needs a known improvement owner.'),
    'TRACE_OPT_IN_REQUIRED': steps(step(['improve', 'trace-enable', '--root', '$root', '--run-id', '$run_id', '--actor-id', '<opting-in-user>', '--operation-id', '$op:trace-enable'],
                                        {'--actor-id': {'needs': 'the user who opts this run into improvement traces; an agent does not opt in for them'}}, 'This run has not opted into improvement traces.', then='rerun')),
    'TRACE_INPUT_REQUIRED': fix('The trace needs --root and the run_id option.'),
    'REPORT_NOT_FOUND': fix('Name a frozen report that exists (produce it first).'),
    'PILOT_SCOPE_INVALID': steps(step(REGISTER, {'--location': {'path': 'the repository checkout'}}, 'The pilot needs a registered repository and a current item attempt.', then=None), rerun({'--input': {'fix': 'a registered repository and the current item attempt'}})),
    'PROBE_SCOPE_INVALID': fix('The probe must belong to the attached repository and run.'),
    'ISSUE_POLICY_SELECTION_REQUIRED': fix('Name an explicit per-run replay recovery choice for this unstamped issue build.'),
    'ISSUE_RUN_CONTRACT_INVALID': fix('New issue starts need the current policy: use its current run contract.'),
    'ISSUE_RECOVERY_INVALID': fix('The recovery file must be valid JSON for the recorded replay.'),
    'ISSUE_RECOVERY_OPERATOR_REQUIRED': fix('Name the operator who owns this recovery.'),
    'ISSUE_RECOVERY_STALE': fix('Recovery refers to an earlier state: prepare it again against the current replay.'),
    'REPAIR_VERIFICATION_FAILED': steps(step(['repair', 'status', '--root', '$root', '--run-id', '$run_id'], {}, 'The repair verification failed: read the repair cycle, then correct and run it again.', then=None)),
    'INVALID_REPAIR_COST': steps(rerun({'--estimated-cost': {'needs': 'a known non-negative estimate'}})),
    'INVALID_PROTECTION_INVENTORY': fix('Declare repository-relative protected paths.'),
    'PROTECTED_PATH_ESCAPE': fix('A protected path must stay inside the repository.'),
    'PROTECTION_OBSERVATION_FAILED': steps(step(['state', 'verify', '--root', '$root'], {}, 'git could not observe the protected paths: check that git runs in the repository.', then=None), rerun({'--input': {'fix': 'protected paths git can read'}})),
    'INGEST_FILE_TOO_LARGE': fix('Exclude or split the file that exceeds the ingest size limit.'),
    'INGEST_IGNORE_CHECK_FAILED': steps(rerun({'--repo-json': {'fix': 'a repository where git check-ignore runs'}})),
    'SOURCE_CHANGED': steps(rerun({'repository': {'settle': 'no writer may change the repository while it is indexed'}})),
}, scope='misc')


# -- repair, goal and model-validation decisions that stop the agent ---------------------------------------------------------
REPAIR_STATUS = ['repair', 'status', '--root', '$root', '--run-id', '$run_id']
REPAIR_NEXT = ['repair', 'next', '--root', '$root', '--run-id', '$run_id', '--operation-id', '$op:repair-next']
REPAIR_CONFIGURE = ['repair', 'configure', '--root', '$root', '--run-id', '$run_id', '--input', '<repair-policy.json>',
                    '--operation-id', '$op:repair-configure']
APPROVE = ['run', 'approve', '--root', '$root', '--run-id', '$run_id', '--input', '<approval.json>']


def _repair_limit(name):
    """A repair limit is a genuine human stop. The run's repair policy is frozen once repair has started and no approval
    raises a repair limit, so the person finishes by hand in this run or starts a new run that configures its own."""
    return steps(
        ask('repair-limit-reached', STATUS,
            {'--run-id': {'from': 'this run; read what repair left unfinished'}},
            'The repair ' + name + ' limit is reached. The run\'s repair policy is frozen once repair has started, so this run '
            'cannot raise it. The person either finishes the fix by hand in this run (run next or run retry for the item), or '
            'starts a new run whose repair configure sets the limits they choose (the two commands below).', then=None),
        step(START, {'--run-id': {'new': True, 'why': 'a new run takes its own repair policy'}},
             'Path two, first command: start the new run.', then=NEW_RUN_CONFIGURE),
        step(NEW_RUN_CONFIGURE, {'--input': {'schema': 'repair-policy', 'needs': ['the limits the person chooses']}},
             'Path two, second command: set the limits on the new run.', then=None), scope='repair')


NEW_RUN_CONFIGURE = ['repair', 'configure', '--root', '$root', '--run-id', '<new-run-id>', '--input', '<repair-policy.json>',
                     '--operation-id', '$op:repair-configure']


register({
    'AWAITING_STAGE': steps(step(STATUS, {}, 'Repair has nothing to do until the stage this run waits on is finished.', then=None)),
    'ALL_CHECKS_PASS': steps(step(['delivery', 'prepare', '--root', '$root', '--run-id', '$run_id', '--repositories-json', '<repositories.json>', '--outcome', 'local-merge'],
                                  {'--outcome': {'needs': 'local-merge, pull-request or retained-branch'}}, 'Every check passes: deliver.', then=None)),
    'REPAIR_DISABLED': steps(step(REPAIR_CONFIGURE, {'--input': {'schema': 'repair-policy', 'needs': ['enabled true', 'max_attempts', 'max_elapsed_ms', 'max_estimated_cost']}},
                                  'Turn repair on in the run\'s policy.', then=REPAIR_NEXT)),
    'HUMAN_DECISION': steps(ask('amend-item-approval', APPROVE,
                                {'--input': {'schema': 'human-approval', 'kind': 'amend-item', 'needs': ['actor_id', "provenance {kind: 'user-message', ref}"]}},
                                'A material change needs a person\'s decision.', then=REPAIR_NEXT)),
    'EXTERNAL_FINDING_HUMAN_DECISION': steps(ask('external-finding-decision',
                                                 ['enforcement', 'finding-disposition', '--root', '$root', '--input', '<disposition.json>', '--operation-id', '$op:finding-disposition'],
                                                 {'--input': {'schema': 'finding-disposition', 'needs': ['the person\'s decision on each external finding']}},
                                                 'An external finding needs a person\'s decision.', then=REPAIR_NEXT)),
    'ATTEMPT_LIMIT': _repair_limit('attempts'),
    'TIME_LIMIT': _repair_limit('elapsed time'),
    'SPEND_LIMIT': _repair_limit('estimated cost'),
    'NO_PROGRESS': steps(step(REPAIR_STATUS, {}, 'The same failures repeated: change the approach or the failing input before repairing again.', then=None)),
    'IMPLEMENTER_UNAVAILABLE': steps(step(ATTACH, {'--file': {'schema': 'host-attachment', 'needs': ['role implementer', 'the run\'s implementer actor']}, '--loaded-release': {'from': 'the installed release descriptor'}},
                                          'Attach the run\'s implementer session.', then=REPAIR_NEXT)),
    'VERIFICATION_UNAVAILABLE': steps(step(['harden', 'configure', '--root', '$root', '--input', '<harden-configure.json>', '--operation-id', '$op:harden'],
                                           {'--input': {'schema': 'harden-configure', 'run_id': '$run_id', 'needs': ['a gate that verifies the failing items']}},
                                           'Configure a gate that can verify the failures.', then=REPAIR_NEXT)),
    'MANUAL_VERIFICATION_REQUIRED': steps(step(['harden', 'configure', '--root', '$root', '--input', '<harden-configure.json>', '--operation-id', '$op:harden'],
                                               {'--input': {'schema': 'harden-configure', 'run_id': '$run_id', 'needs': ['a gate for the failing scope']}},
                                               'No gate covers this scope: configure one.', then=REPAIR_NEXT)),
    'REPAIR_ALREADY_CLAIMED': steps(step(REPAIR_STATUS, {}, 'This operation id already claimed its cycle; it replays and never launches again. Use a new --operation-id for a new cycle.', then=None)),
    'ATTEMPT_SCOPE_MISMATCH': steps(step(['run', 'abandon', '--root', '$root', '--run-id', '$run_id', '--attempt-id', '$attempt_id', '--operation-id', '$op:abandon'],
                                         {'--attempt-id': {'from': 'run status active_attempt'}}, 'The active attempt is outside the repair scope: abandon it.', then=REPAIR_NEXT)),
    'MODEL_UNAVAILABLE': steps(step(DISCOVER, {}, 'No permitted model is available for the worker: refresh discovery.', then=RERUN)),
    'MODEL_INELIGIBLE': steps(step(DISCOVER, {}, 'The model is not eligible for this stage: refresh discovery, or choose another.', then=RERUN), OVERRIDE),
    'WORKER_UNAVAILABLE': steps(step(DISCOVER, {}, 'The worker could not be resolved: refresh discovery.', then=RERUN)),
    'ORCHESTRATION_RUN_REQUIRED': steps(step(['repair', 'run', '--root', '$root', '--run-id', '$run_id', '--input', '<request.json>', '--operation-id', '$op:repair-run', '--max-actions', '8'],
                                             {'--input': {'schema': 'repair-run-request'}}, 'Use the bounded repair run driver; repair next is one-shot.', then=None)),
    'REPAIR_OR_BUDGET_BLOCKED': steps(step(REPAIR_STATUS, {}, 'Repair or budget limits stop a handoff: read them, then decide with the user.', then=None)),
    'USER_PAUSED': steps(step(['host', 'goal-status', '--root', '$root', '--binding-id', '$binding_id'], {}, 'The user paused the goal: wait for them to resume it.', then=None)),
    'CAPABILITY_UNAVAILABLE': steps(step(DISCOVER, {}, 'The destination host lacks a needed capability: refresh discovery.', then=None)),
    'SESSION_MODEL_INCOMPLETE': steps(step(SESSION_STATUS, {}, 'Read which model facts the session lacks.', then=None), rerun({'--input': {'fix': 'the missing model, effort and provider facts'}})),
    'SPECIALIST_NOT_DISPATCHED': steps(step(['review', 'dispatch', '--root', '$root', '--run-id', '$run_id', '--input', '<dispatch.json>', '--operation-id', '$op:dispatch', '--expected-version', '1'],
                                            {'--input': {'schema': 'review-dispatch'}, '--expected-version': {'from': 'run status state_version'}}, 'Dispatch the specialist first.', then=RERUN)),
}, scope='repair')

register({code: fix(hint) for code, hint in {
    'CASE_EVIDENCE_INVALID': 'Give case evidence that matches the approved cases.',
    'REPORT_HASH_INVALID': 'The report hash must match the report content.',
    'SCORE_MISMATCH': 'The recorded score must equal the score recomputed from the cases.',
    'THRESHOLD_FAILED': 'The candidate did not meet the pass-rate threshold: improve it and evaluate again.',
    'VALIDATION_POLICY_INVALID': 'Correct the model validation policy.',
}.items()}, scope='improve')

register({
    'GITHUB_AUTH_REQUIRED': steps(rerun({'github': {'do': 'sign in with the GitHub CLI (gh auth login) for the account that owns the repository'}}, 'GitHub refused the credentials.')),
    'GITHUB_PERMISSION_DENIED': steps(rerun({'github': {'do': 'use an account or token with the repository permission this command needs'}}, 'GitHub denied the permission.')),
    'GITHUB_NOT_FOUND': fix('GitHub found no such repository, pull request or ruleset: correct the owner, repo or number.'),
    'GITHUB_UNAVAILABLE': steps(rerun({'github': {'do': 'wait until GitHub is reachable again'}}, 'GitHub could not be reached; an uncertain write is verified before it is repeated.')),
    'GROUND_INTERVIEW_REQUIRED': steps(step(['setup', 'ground-check', '--project-dir', '$project_dir'], {}, 'Read the topics the material ground interview still needs.', then=None),
                                       rerun({'docs/devflow-ground-interview.json': {'fix': 'record the user\'s decision on every missing topic'}})),
    'GROUND_INTERVIEW_INCOMPLETE': steps(step(['setup', 'ground-check', '--project-dir', '$project_dir'], {}, 'Read the unresolved topics.', then=None),
                                         rerun({'docs/devflow-ground-interview.json': {'fix': 'resolve each listed topic with the user\'s decision'}})),
}, scope='misc')
