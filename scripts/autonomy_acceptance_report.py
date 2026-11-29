#!/usr/bin/env python3
"""Write the AUT-10 autonomy acceptance evidence for one run: every stop with its class and code, the human approvals per
item, the defects and the verdict. Exits 0 when the run passes and 1 when it does not."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'skills/workflow/scripts'))
from workflow_lib.stop_taxonomy import acceptance_report  # noqa: E402


def _limits(value: str) -> dict:
    """The per-item approval limits: inline JSON, or the path of a JSON file."""
    text = Path(value).read_text(encoding='utf-8') if not value.lstrip().startswith('{') and Path(value).is_file() else value
    limits = json.loads(text)
    if not isinstance(limits, dict) or any(type(count) is not int or count < 0 for count in limits.values()):
        raise argparse.ArgumentTypeError('approval limits are a JSON object of item id to a non-negative integer')
    return limits


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', required=True, help='the control root that holds offload.jsonl and stops.jsonl')
    parser.add_argument('--run-id', required=True)
    parser.add_argument('--approval-limits', required=True, type=_limits,
                        help="JSON object item id -> allowed human approvals ('*' for any other item, '(run)' for run-level)")
    parser.add_argument('--output', required=True, help='where the JSON report is written')
    args = parser.parse_args(argv)
    report = acceptance_report(Path(args.root), args.run_id, approval_limits=args.approval_limits)
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, indent=2, sort_keys=True, ensure_ascii=False) + '\n', encoding='utf-8')
    print(json.dumps({'passed': report['passed'], 'stops': len(report['stops']), 'defects': len(report['defects']),
                      'human_approvals_per_item': report['human_approvals_per_item']}, sort_keys=True))
    return 0 if report['passed'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
