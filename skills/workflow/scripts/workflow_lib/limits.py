"""AUT-1: the single registry of every size, time and count limit, with its default and hard upper bound.

Projects change a default in the committed ``docs/devflow-settings.json`` (read from ``HEAD``, never the working
tree). A run-scoped override above the project value needs a recorded human approval. Limit checks run at the
command entry point and record the accepted value in the event payload; a journal reducer only stores it.
"""
import json
import subprocess
from dataclasses import dataclass
from pathlib import Path

from .store import WorkflowError
from .subprocess_env import minimal_env

SETTINGS_PATH = 'docs/devflow-settings.json'
SCHEMA_VERSION = 1


@dataclass(frozen=True)
class Limit:
    name: str
    default: int
    hard_max: int
    unit: str
    setting: str


def _limit(name, default, hard_max, unit):
    return Limit(name, default, hard_max, unit, name)


LIMITS = {limit.name: limit for limit in (
    _limit('context.brief_max_bytes', 65536, 1048576, 'bytes'),
    _limit('hook.wire_max_bytes', 8192, 8192, 'bytes'),
    _limit('hook.wire_reserve_bytes', 768, 4096, 'bytes'),
    _limit('claude_adapter.io_max_bytes', 65536, 1048576, 'bytes'),
    _limit('claude_adapter.helper_timeout_seconds', 8, 9, 'seconds'),
    _limit('hook.worker_deadline_seconds', 5, 7, 'seconds'),
    _limit('repository.read_max_bytes', 1048576, 33554432, 'bytes'),
    _limit('ingest.file_max_bytes', 1048576, 33554432, 'bytes'),
    _limit('review.record_max_bytes', 262144, 16777216, 'bytes'),
    _limit('context.artifact_max_bytes', 33554432, 268435456, 'bytes'),
    _limit('review.specialist_prompt_max_bytes', 20000, 262144, 'bytes'),
    _limit('review.reviewer_prompt_max_bytes', 262144, 524288, 'bytes'),
    _limit('review.invoke_timeout_seconds', 300, 3600, 'seconds'),
    _limit('build.verify_timeout_seconds', 900, 3600, 'seconds'),
    _limit('gate.timeout_seconds', 900, 1200, 'seconds'),
    _limit('sqlite.busy_timeout_ms', 1000, 60000, 'milliseconds'),
    _limit('native.invoke_prompt_max_bytes', 65536, 524288, 'bytes'),
    _limit('review.standalone_snapshot_max_bytes', 33554432, 268435456, 'bytes'),
    _limit('hook.worker_input_max_bytes', 262144, 1048576, 'bytes'),
)}


# The re-verification capture timeout before it followed build.verify_timeout_seconds. Only an execution recorded before the
# release stored no timeout; its retry replays with this value (the registry default is never used for it).
LEGACY_REVERIFY_TIMEOUT_SECONDS = 300


def _known(name):
    if name not in LIMITS:
        raise WorkflowError('LIMIT_UNKNOWN', f'{name!r} is not a registered limit.', {'limit': name})
    return LIMITS[name]


def validate_limit_value(name: str, value: int) -> int:
    limit = _known(name)
    if type(value) is not int or value < 1:
        raise WorkflowError('LIMIT_VALUE_INVALID', f'{name} must be a positive integer.', {'limit': name, 'value': value})
    if value > limit.hard_max:
        raise WorkflowError('LIMIT_ABOVE_HARD_BOUND', f'{name} cannot exceed its hard bound of {limit.hard_max} {limit.unit}.',
                            {'limit': name, 'value': value, 'hard_max': limit.hard_max})
    return value


def _invalid(field, message):
    return WorkflowError('SETTINGS_INVALID', f'{SETTINGS_PATH}: {message}', {'path': SETTINGS_PATH, 'field': field})


def _validated(document):
    if not isinstance(document, dict):
        raise _invalid('', 'the settings file must be a JSON object')
    for key in document:
        if key not in {'schema_version', 'limits', 'review'}:
            raise _invalid(key, f'unknown setting {key!r}')
    if document.get('schema_version') != SCHEMA_VERSION:
        raise _invalid('schema_version', f'schema_version must be {SCHEMA_VERSION}')
    limits = document.get('limits', {})
    if not isinstance(limits, dict):
        raise _invalid('limits', 'limits must be an object')
    for name, value in limits.items():
        field = f'limits.{name}'
        if name not in LIMITS:
            raise _invalid(field, f'{name!r} is not a registered limit')
        if type(value) is not int or value < 1:
            raise _invalid(field, 'the value must be a positive integer')
        try:
            validate_limit_value(name, value)
        except WorkflowError as exc:
            exc.details.update({'path': SETTINGS_PATH, 'field': field})
            raise
    review = document.get('review', {})
    if not isinstance(review, dict):
        raise _invalid('review', 'review must be an object')
    for key, value in review.items():
        if key != 'require_different_model' or type(value) is not bool:
            raise _invalid(f'review.{key}', 'only review.require_different_model (a boolean) is allowed')
    return document


def _unavailable(reason):
    return {'unavailable': True, 'reason': reason}


def _git(repo, *args, runner=None):
    return (runner or subprocess.run)(['git', *args], cwd=repo, capture_output=True, env=minimal_env())


def project_settings_at(directory: Path, *, runner=None) -> dict:
    """Settings of the repository that contains ``directory``; none readable means ``unavailable``.

    ``runner`` replaces ``subprocess.run`` for the git calls, for a caller that owns its own process wrapper."""
    top = repository_top(directory, runner=runner)
    if isinstance(top, str):
        return _unavailable(top)
    return load_project_settings(top, runner=runner)


def repository_top(directory: Path, *, runner=None):
    """The repository root containing ``directory``, or the reason (a string) it cannot be found."""
    directory = Path(directory)
    if not directory.is_dir():
        return 'the repository location is not a readable directory'
    try:
        top = _git(directory, 'rev-parse', '--show-toplevel', runner=runner)
    except OSError as exc:
        return f'git could not run ({exc.__class__.__name__})'
    if top.returncode != 0 or not top.stdout.strip():
        return 'the directory is not inside a Git repository'
    return Path(top.stdout.decode('utf-8', 'replace').strip())


def load_project_settings(repo: Path, *, runner=None) -> dict:
    """The settings committed at HEAD. A working-tree copy that differs is ignored and reported as ``uncommitted``.

    A repository or git that cannot be read returns ``{'unavailable': True, 'reason': ...}``; a path that is simply
    not in HEAD means no project settings (``{}``)."""
    repo = Path(repo)
    if not repo.is_dir():
        return _unavailable('the repository location is not a readable directory')
    try:
        listing = _git(repo, 'ls-tree', '--name-only', 'HEAD', '--', SETTINGS_PATH, runner=runner)
        if listing.returncode != 0:
            return _unavailable('git cannot read HEAD in the repository (not a repository or no commit)')
        working_exists = (repo / SETTINGS_PATH).is_file()
        if not listing.stdout.strip():
            return {'uncommitted': True} if working_exists else {}
        blob = _git(repo, 'cat-file', 'blob', f'HEAD:{SETTINGS_PATH}', runner=runner)
        if blob.returncode != 0:
            return _unavailable('git cannot read the committed settings file')
        # git applies its line-ending filters, so core.autocrlf checkouts are not reported as edits.
        differs = _git(repo, 'diff', '--quiet', 'HEAD', '--', SETTINGS_PATH, runner=runner).returncode != 0
    except OSError as exc:
        return _unavailable(f'git could not run ({exc.__class__.__name__})')
    try:
        document = json.loads(blob.stdout.decode('utf-8'))
    except (UnicodeDecodeError, ValueError) as exc:
        raise _invalid('', f'the committed file is not valid JSON ({exc})') from exc
    settings = dict(_validated(document))
    if differs:
        settings['uncommitted'] = True
    return settings


def settings_for(data: dict, *, runner=None) -> dict:
    """Settings from the specification pair's repository, else none."""
    pair = data.get('spec_pair')
    repo_id = pair.get('repo_id') if isinstance(pair, dict) else None
    if not repo_id:
        return {}
    location = (data.get('repositories') or {}).get(repo_id, {}).get('location')
    if not isinstance(location, str) or not location:
        return _unavailable(f'repository {repo_id!r} has no registered location')
    return load_project_settings(Path(location), runner=runner)


def effective_limit(name: str, *, settings: dict | None = None, run: dict | None = None) -> dict:
    limit = _known(name)
    override = ((run or {}).get('limit_overrides') or {}).get(name)
    project = ((settings or {}).get('limits') or {}).get(name)
    if override is not None:
        value, source = override, 'run-override'
    elif project is not None:
        value, source = project, 'project'
    else:
        value, source = limit.default, 'default'
    return {'name': name, 'value': value, 'source': source, 'setting': limit.setting}


# Where a registered limit's project or override value does not apply. Everything else applies everywhere.
APPLIES = {
    'sqlite.busy_timeout_ms': 'default-only',
    'review.record_max_bytes': 'run overrides only at replay (journal reducers never read settings)',
    'context.artifact_max_bytes': 'host hook artifacts only; other stores use the default',
}

# A limit whose status ``value`` is the one in effect at replay (default plus run overrides). A committed project value
# is shown apart as ``project_value``, with these sites as ``project_value_applies``.
REPLAY_ONLY = {
    'review.record_max_bytes': 'execute_challenge and session dispatch',
}


def effective_limits(settings: dict | None, run: dict | None) -> dict:
    """Every limit's effective entry for status, with ``applies`` saying where the value really takes effect.

    A default-only limit reports the default; a project or override value it ignores is shown as ``project_value_ignored``
    (and ``run_override_ignored``) instead of as the value in effect."""
    result = {}
    for name in LIMITS:
        entry = effective_limit(name, settings=settings, run=run)
        applies = APPLIES.get(name, 'everywhere')
        entry['applies'] = applies
        if applies == 'default-only':
            ignored = entry
            entry = {**effective_limit(name), 'applies': applies}
            if ignored['source'] == 'project':
                entry['project_value_ignored'] = ignored['value']
            elif ignored['source'] == 'run-override':
                entry['run_override_ignored'] = ignored['value']
                project = ((settings or {}).get('limits') or {}).get(name)
                if project is not None:
                    entry['project_value_ignored'] = project
        if name in REPLAY_ONLY:
            project = ((settings or {}).get('limits') or {}).get(name)
            entry = {**effective_limit(name, run=run), 'applies': applies}
            if project is not None:
                entry['project_value'] = project
                entry['project_value_applies'] = REPLAY_ONLY[name]
        result[name] = entry
    return result


def limit_error(code: str, name: str, measured: int, effective: dict, message: str) -> WorkflowError:
    return WorkflowError(code, message, {'limit': name, 'measured': measured, 'effective': effective['value'],
                                         'source': effective['source'], 'setting': effective['setting']})


def hook_settings(data: dict | None, *, runner=None) -> tuple[dict, str | None]:
    """Project settings for a hook, which never blocks on them.

    Any failure (a malformed committed file, git that cannot run or is too slow) returns no settings, so the
    defaults and run overrides apply, plus an advisory that names the settings file and the field."""
    try:
        return (settings_for(data, runner=runner) if isinstance(data, dict) else {}), None
    except WorkflowError as exc:
        field = exc.details.get('field')
        where = f' (field {field})' if field else ''
        return {}, f'{SETTINGS_PATH} is ignored: {exc.message}{where}; defaults and run overrides apply.'
    except (OSError, subprocess.SubprocessError) as exc:
        return {}, f'{SETTINGS_PATH} could not be read ({exc.__class__.__name__}); defaults and run overrides apply.'


def resolve_brief_budget(max_bytes: int | None, *, data: dict | None = None, run: dict | None = None) -> int:
    """The byte budget for one brief: an explicit value, else the effective ``context.brief_max_bytes``.

    Settings that cannot be read, or are invalid, fall back to the default and the run's overrides here: hooks and
    other internal paths never refuse a brief for that. A command entry point validates an explicit value with
    ``explicit_brief_budget`` and refuses invalid settings itself."""
    if max_bytes is not None:
        return max_bytes
    settings, _ = hook_settings(data)
    return effective_limit('context.brief_max_bytes', settings=settings, run=run)['value']


def explicit_brief_budget(max_bytes: int | None, *, data: dict | None = None, run: dict | None = None,
                          lenient: bool = False) -> int:
    """Command entry point: validate an explicit budget, or resolve the effective one.

    An explicit value must be within the hard bound and no larger than the effective limit; a larger one needs a
    project setting or an approved run override (``run set-limit``)."""
    name = 'context.brief_max_bytes'
    settings = hook_settings(data)[0] if lenient else settings_for(data) if isinstance(data, dict) else {}
    effective = effective_limit(name, settings=settings, run=run)
    if max_bytes is None:
        return effective['value']
    validate_limit_value(name, max_bytes)
    if max_bytes > effective['value']:
        error = limit_error('LIMIT_ABOVE_EFFECTIVE', name, max_bytes, effective,
                            f'{name} is {effective["value"]} {LIMITS[name].unit}; {max_bytes} needs a project setting or an approved override.')
        error.details['recovery'] = f'run set-limit --limit {name} --value {max_bytes}'
        raise error
    return max_bytes


def request_brief_budget(value: int | None, *, data: dict | None = None, run: dict | None = None) -> int:
    """A request's ``context_max_bytes``, checked like an explicit ``--max-bytes``.

    Unreadable or invalid settings leave the defaults (a hook never blocks on settings); a reviewer authorization
    does not raise the limit."""
    return explicit_brief_budget(value, data=data, run=run, lenient=True)


def brief_limit_fields(max_bytes: int, measured: int, *, data: dict | None = None, run: dict | None = None) -> dict:
    """The limit_error fields for a brief refused at ``max_bytes``.

    The source is the one that supplies ``max_bytes`` today; a value that matches none of them was passed explicitly
    (``argument``). Settings that cannot be read leave the default and the run's overrides."""
    try:
        settings = settings_for(data) if isinstance(data, dict) else {}
    except WorkflowError:
        settings = {}
    effective = effective_limit('context.brief_max_bytes', settings=settings, run=run)
    if effective['value'] != max_bytes:
        effective = {**effective, 'value': max_bytes, 'source': 'argument'}
    return limit_error('CONTEXT_BUDGET_EXCEEDED', 'context.brief_max_bytes', measured, effective, '').details


# The gate timeout's fixed shape bound. The journal reducer checks only this, never a setting, so an old
# ``domain.harden.configure`` event replays to the same state whatever the committed settings say.
GATE_TIMEOUT_SHAPE_MAX = 1200


def settings_at(directory: Path, *, lenient: bool = False, runner=None) -> dict:
    """Settings of the repository containing ``directory``, for a site that holds that repository.

    A command path refuses a malformed committed file (SETTINGS_INVALID); with ``lenient`` (any site a hook can
    reach) it never blocks and the defaults apply. Unavailable or uncommitted settings always mean the defaults."""
    try:
        return project_settings_at(directory, runner=runner)
    except WorkflowError:
        if not lenient:
            raise
    except (OSError, subprocess.SubprocessError):
        pass
    return {}


def limit_at(name: str, directory: Path, *, run: dict | None = None, lenient: bool = False) -> dict:
    """The effective limit for a site that holds the repository at ``directory``."""
    return effective_limit(name, settings=settings_at(directory, lenient=lenient), run=run)


def effective_value(name: str, *, data: dict | None = None, run: dict | None = None, lenient: bool = True) -> dict:
    """The effective limit for a site that holds the control state ``data`` (the spec pair's repository)."""
    settings = hook_settings(data)[0] if lenient else settings_for(data) if isinstance(data, dict) else {}
    return effective_limit(name, settings=settings, run=run)


def bound_error(code: str, name: str, measured, effective: dict, message: str) -> WorkflowError:
    """A refusal of a value above the limit's fixed hard bound, with the limit fields and the bound."""
    error = limit_error(code, name, measured, effective, message)
    error.details['hard_max'] = LIMITS[name].hard_max
    return error


def invoke_timeout(request: dict, *, data: dict | None = None, run: dict | None = None, code: str = 'NATIVE_TIMEOUT_INVALID',
                   settings: dict | None = None):
    """The reviewer invoke timeout of a request: its ``timeout_seconds``, else the effective default.

    An explicit value stays valid from 1 second up to the limit's hard bound (the default is not a ceiling)."""
    name = 'review.invoke_timeout_seconds'
    if settings is None:
        settings = hook_settings(data)[0]
    effective = effective_limit(name, settings=settings, run=run)
    if 'timeout_seconds' not in request:
        return effective['value']
    value = request['timeout_seconds']
    hard = LIMITS[name].hard_max
    if type(value) not in (int, float) or not 1 <= value <= hard:
        raise bound_error(code, name, value, effective, f'Native timeout must be between 1 and {hard} seconds.')
    return value


def reverification_timeout(value, *, settings: dict | None = None, run: dict | None = None):
    """The timeout of a build verification or a re-verification capture.

    Absent means the effective ``build.verify_timeout_seconds``. An explicit value must be within the hard bound and
    no larger than the effective limit; a larger one needs a project setting or an approved run override. A value
    that is not a positive integer is left for the verifier's own refusal."""
    name = 'build.verify_timeout_seconds'
    effective = effective_limit(name, settings=settings, run=run)
    if value is None:
        return effective['value']
    if type(value) not in (int, float) or value < 1 or value != value:
        return value
    if type(value) is int:
        validate_limit_value(name, value)
    elif value > LIMITS[name].hard_max:
        raise WorkflowError('LIMIT_ABOVE_HARD_BOUND', f'{name} cannot exceed its hard bound of {LIMITS[name].hard_max} {LIMITS[name].unit}.',
                            {'limit': name, 'value': value, 'hard_max': LIMITS[name].hard_max})
    if value > effective['value']:
        error = limit_error('LIMIT_ABOVE_EFFECTIVE', name, value, effective,
                            f'{name} is {effective["value"]} {LIMITS[name].unit}; {value} needs a project setting or an approved override.')
        error.details['recovery'] = f'run set-limit --limit {name} --value {value}'
        raise error
    return value


def build_verify_timeout(value: int | None, *, data: dict | None = None, run: dict | None = None) -> int | None:
    """Command entry point: the ``--timeout`` of a build verification (see ``reverification_timeout``)."""
    return reverification_timeout(value, settings=settings_for(data) if isinstance(data, dict) else {}, run=run)


def native_prompt_check(measured: int, *, settings: dict | None = None, run: dict | None = None) -> None:
    """Refuse a delegation prompt larger than the effective ``native.invoke_prompt_max_bytes``."""
    name = 'native.invoke_prompt_max_bytes'
    effective = effective_limit(name, settings=settings, run=run)
    if measured > effective['value']:
        raise limit_error('NATIVE_PROMPT_OVER_LIMIT', name, measured, effective,
                          f'The prompt is {measured} bytes; {name} is {effective["value"]} bytes. '
                          f'Shorten it or raise {effective["setting"]} in {SETTINGS_PATH}.')


def specialist_prompt_check(measured: int, *, settings: dict | None = None, run: dict | None = None,
                            code: str = 'REVIEW_PROMPT_OVER_LIMIT') -> None:
    """Refuse a specialist prompt larger than the effective ``review.specialist_prompt_max_bytes``."""
    name = 'review.specialist_prompt_max_bytes'
    effective = effective_limit(name, settings=settings, run=run)
    if measured > effective['value']:
        raise limit_error(code, name, measured, effective, 'Known specialist prompt exceeds budget; use bound artifacts.')
