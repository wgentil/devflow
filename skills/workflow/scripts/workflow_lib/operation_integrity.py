"""Journal-only review replay conflicts. Generic storage retry semantics stay intact."""
from .store import WorkflowError


REVIEW_OPERATIONS = frozenset({'review.recorded', 'review.package.prepared'})


def review_operation(event):
    """Integrity scope only; this selector never requests live evidence."""
    return isinstance(event, dict) and event.get('kind') in REVIEW_OPERATIONS


def verify_review_replay(previous, event, operation_id):
    if review_operation(previous) or review_operation(event):
        verify_operation(previous, event=event, operation_id=operation_id)


def verify_operation(previous, *, run_id=None, kind=None, package_hash=None, operation_id=None, event=None):
    payload = previous.get('payload', {})
    request = payload.get('request', payload)
    actual_run = request.get('run_id') or request.get('run', {}).get('id')
    record = request.get('review', request.get('record', request))
    actual_package = record.get('package_hash') or request.get('package', {}).get('package_hash')
    if ((run_id is not None and actual_run != run_id)
            or kind is not None and previous.get('kind') != kind
            or package_hash is not None and actual_package != package_hash
            or operation_id is not None and previous.get('operation_id') != operation_id
            or event is not None and (previous.get('kind') != event.get('kind') or payload != event.get('payload'))):
        raise WorkflowError('OPERATION_CONFLICT', 'Stored operation belongs to different run/action/package/operation inputs.')
