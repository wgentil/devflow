#!/usr/bin/env python3
"""One bounded JSON request for an internal portable lifecycle hook."""
import json
import sys

from workflow_lib.document_units import canonical
from workflow_lib.lifecycle_hooks import execute_hook
from workflow_lib.limits import LIMITS, limit_error
from workflow_lib.store import WorkflowError


INPUT_LIMIT = 'hook.worker_input_max_bytes'


def _over_input_limit(measured, cap, source):
    effective = {'value': cap, 'source': source, 'setting': LIMITS[INPUT_LIMIT].setting}
    return limit_error('HOOK_INPUT_UNAVAILABLE', INPUT_LIMIT, measured, effective,
                       f'The hook request is {measured} bytes; {INPUT_LIMIT} is {cap} bytes.')


def _input_cap(value):
    """The cap the parent resolved for this request (it holds the settings; the worker reads none), else the default."""
    limit = LIMITS[INPUT_LIMIT]
    cap = value.get('input_max_bytes') if isinstance(value, dict) else None
    source = value.get('input_source') if isinstance(value, dict) else None
    if type(cap) is not int or not 1 <= cap <= limit.hard_max:
        return limit.default, 'default'
    return cap, source if isinstance(source, str) else 'argument'


def main():
    try:
        hard = LIMITS[INPUT_LIMIT].hard_max
        raw = sys.stdin.buffer.readline(hard + 1)
        if len(raw) > hard:
            raise _over_input_limit(len(raw), hard, 'hard-bound')
        if not raw.endswith(b'\n'):
            raise ValueError('hook request exceeds bound')
        value = json.loads(raw)
        cap, source = _input_cap(value)
        if len(raw) > cap:
            raise _over_input_limit(len(raw), cap, source)
        from workflow_lib.storage_pins import reserve
        with reserve(value['request']['root'],'context-worker'):
            result = execute_hook(value['name'], value['request'], max_bytes=value['max_bytes'],
                                   deadline_seconds=value['deadline_seconds'],
                                   reserve_bytes=value.get('reserve_bytes', LIMITS['hook.wire_reserve_bytes'].default))
    except WorkflowError as exc:
        result = {'status': 'block', 'reason_code': exc.code, 'details': exc.details}
    except (ValueError, TypeError, KeyError, OSError, ImportError):
        result = {'status': 'block', 'reason_code': 'HOOK_INPUT_UNAVAILABLE'}
    sys.stdout.buffer.write(canonical(result) + b'\n')
    sys.stdout.buffer.flush()


if __name__ == '__main__':
    main()
