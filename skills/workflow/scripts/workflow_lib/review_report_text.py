"""The report text of an actual reviewer output: raw JSON, or JSON inside exactly one outer code fence (AUT-8)."""
import re

_FENCE = re.compile(r'\A```(?:json)?[ \t]*\r?\n(.*)\r?\n```\Z', re.DOTALL)


def report_text(output):
    """``output`` with exactly one outer ```json (or bare ```) fence removed. Prose before or after the fence, a second
    fence or any other wrapper is left as it is, so it fails to parse and stays a mismatch."""
    if not isinstance(output, str):
        return output
    match = _FENCE.match(output.strip())
    return match.group(1) if match else output


def receipt_report(root, run: dict, invocation_id) -> dict:
    """Task 27d W4-F3: the reviewer's report, read by DevFlow from the dispatch receipt's own output_ref.

    The blob must be the exact content-addressed object the receipt names. Exactly one outer code fence is removed: the
    rule the seal applied at dispatch (AUT-8), so prose or a second fence stays unparseable. The host never handles the
    bytes, and the report is still compared with the seal when it is recorded."""
    import json
    from .native_runtime import _message_blob
    from .store import WorkflowError
    receipt = (run.get('model_receipts') or {}).get(invocation_id) if isinstance(invocation_id, str) else None
    scope = receipt.get('scope') if isinstance(receipt, dict) and isinstance(receipt.get('scope'), dict) else {}

    def refuse(message, reason):
        raise WorkflowError('ADVERSARIAL_REVIEW_BLOCKED', message, {
            'reason': reason,
            **{key: scope[key] for key in ('perspective', 'package_hash') if scope.get(key)}})
    if not isinstance(invocation_id, str) or not invocation_id:
        refuse('--report-from-receipt needs --model-invocation-id naming the dispatch receipt.', 'RECEIPT_REQUIRED')
    if not isinstance(receipt, dict) or not receipt.get('output_ref'):
        refuse(f'Receipt {invocation_id} holds no reviewer output to record.', 'RECEIPT_REQUIRED')
    text = _message_blob(root, receipt['output_ref']).decode('utf-8', 'replace')
    try:
        report = json.loads(report_text(text))
    except ValueError:
        report = None
    if isinstance(report, dict) and isinstance(report.get('review'), dict):
        report = report['review']  # review M3 (task 27d): the same envelope unwrap the seal functions apply
    if not isinstance(report, dict):
        refuse(f'The output of receipt {invocation_id} is not one JSON report (raw, or inside exactly one code fence).',
               'OUTPUT_NOT_REPORT')
    return report
