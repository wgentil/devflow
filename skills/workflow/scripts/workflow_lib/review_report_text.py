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
