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
)}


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
        validate_limit_value(name, value)
    review = document.get('review', {})
    if not isinstance(review, dict):
        raise _invalid('review', 'review must be an object')
    for key, value in review.items():
        if key != 'require_different_model' or type(value) is not bool:
            raise _invalid(f'review.{key}', 'only review.require_different_model (a boolean) is allowed')
    return document


def load_project_settings(repo: Path) -> dict:
    """The settings committed at HEAD. A working-tree copy that differs is ignored and reported as ``uncommitted``."""
    repo = Path(repo)
    result = subprocess.run(['git', 'cat-file', 'blob', f'HEAD:{SETTINGS_PATH}'], cwd=repo, capture_output=True,
                            env=minimal_env())
    committed = result.stdout if result.returncode == 0 else None
    try:
        working = (repo / SETTINGS_PATH).read_bytes()
    except OSError:
        working = None
    differs = working != committed
    if committed is None:
        return {'uncommitted': True} if differs else {}
    try:
        document = json.loads(committed.decode('utf-8'))
    except (UnicodeDecodeError, ValueError) as exc:
        raise _invalid('', f'the committed file is not valid JSON ({exc})') from exc
    settings = dict(_validated(document))
    if differs:
        settings['uncommitted'] = True
    return settings


def settings_for(data: dict) -> dict:
    """Settings from the specification pair's repository, else none."""
    pair = data.get('spec_pair')
    repo_id = pair.get('repo_id') if isinstance(pair, dict) else None
    location = (data.get('repositories') or {}).get(repo_id, {}).get('location') if repo_id else None
    return load_project_settings(Path(location)) if isinstance(location, str) and location else {}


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


def effective_limits(settings: dict | None, run: dict | None) -> dict:
    return {name: effective_limit(name, settings=settings, run=run) for name in LIMITS}


def limit_error(code: str, name: str, measured: int, effective: dict, message: str) -> WorkflowError:
    return WorkflowError(code, message, {'limit': name, 'measured': measured, 'effective': effective['value'],
                                         'source': effective['source'], 'setting': effective['setting']})
