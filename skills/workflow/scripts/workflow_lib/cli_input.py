"""Explicit boundary for JSON supplied on the command line.

Every CLI JSON argument value and input file named on the command line is read and parsed
here, so a failure to read, decode or parse it is identified by where it happened rather
than by its exception type: Python's json parser raises a plain ``ValueError`` (not
``JSONDecodeError``) for an integer longer than the interpreter's digit limit.
"""
from __future__ import annotations

import json
from pathlib import Path


class CliInputError(ValueError):
    """A CLI JSON argument or input file could not be read, decoded or parsed.

    ``str()`` is the original failure's message and ``__cause__`` the original exception.
    """


def cli_json(text: str):
    """Parse a JSON value given directly as a command-line argument."""
    try:
        return json.loads(text)
    except ValueError as exc:
        raise CliInputError(str(exc)) from exc


def cli_json_file(path):
    """Read a UTF-8 JSON input file named on the command line and parse it."""
    try:
        return json.loads(Path(path).read_text(encoding='utf-8'))
    except (OSError, ValueError) as exc:
        raise CliInputError(str(exc)) from exc
