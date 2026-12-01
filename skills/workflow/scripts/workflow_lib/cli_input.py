"""Explicit boundary for JSON supplied on the command line.

Every CLI JSON argument value and input file named on the command line is read and parsed
here, so a failure to read, decode or parse it is identified by where it happened rather
than by its exception type: Python's json parser raises a plain ``ValueError`` (not
``JSONDecodeError``) for an integer longer than the interpreter's digit limit.
"""
from __future__ import annotations

import json
import os
import stat
from pathlib import Path


class CliInputError(ValueError):
    """A CLI JSON argument or input file could not be read, decoded or parsed.

    ``str()`` is the original failure's message and ``__cause__`` the original exception. A failure reading an input
    file also carries the ``path`` as given and a ``reason`` (``missing``, ``not-a-file``, ``unreadable``,
    ``not-utf-8`` or ``not-json``), from which ``input_file_refusal`` names the option and the recovery (AUT-9).
    """
    path = None
    reason = None


def cli_json(text: str):
    """Parse a JSON value given directly as a command-line argument."""
    try:
        return json.loads(text)
    except ValueError as exc:
        raise CliInputError(str(exc)) from exc


def cli_json_file(path):
    """Read a UTF-8 JSON input file named on the command line and parse it."""
    try:
        if not stat.S_ISREG(os.stat(path).st_mode):  # a named pipe or device would block or never end
            raise OSError('not a regular file: ' + str(path))
        return json.loads(Path(path).read_text(encoding='utf-8'))
    except (OSError, ValueError) as exc:
        error = CliInputError(str(exc))
        error.path, error.reason = str(path), _reason(exc)
        raise error from exc


def _reason(exc):
    if isinstance(exc, (FileNotFoundError, NotADirectoryError)):
        return 'missing'
    if isinstance(exc, IsADirectoryError) or str(exc).startswith('not a regular file: '):
        return 'not-a-file'
    if isinstance(exc, OSError):
        return 'unreadable'
    return 'not-utf-8' if isinstance(exc, UnicodeDecodeError) else 'not-json'


REASONS = {'missing': 'no file exists at that path', 'not-a-file': 'it is not a regular file',
           'unreadable': 'the file cannot be read', 'not-utf-8': 'the file is not valid UTF-8',
           'not-json': 'the file is not valid JSON'}
EXPECTS = 'the path of a readable UTF-8 JSON file'
RELEASE_EXPECTS = ('the path of a JSON file holding the installed release descriptor, which `run.py version` prints '
                   '(not a release hash or version string)')


def _option_of(argv, value):
    """The option the caller spelled before ``value``: ``--name value`` or ``--name=value``."""
    for index, token in enumerate(argv):
        if not isinstance(token, str) or not token.startswith('--'):
            continue
        if token.endswith('=' + value) and len(token) > len(value) + 1:
            return token[:-len(value) - 1]
        if index + 1 < len(argv) and argv[index + 1] == value:
            return token
    return None


def input_file_refusal(exc, argv):
    """``(message, details)`` of the INVALID_INPUT refusal for an unreadable input file: the option, the value, what
    the option expects, blocker identifiers and the recovery entries (AUT-9). Pure data."""
    from .recovery import command
    given = [str(a) for a in argv]
    option = _option_of(given, exc.path)
    label = option or 'an input file'
    expects = RELEASE_EXPECTS if option == '--loaded-release' else EXPECTS
    message = (f"{label} {exc.path!r}: {REASONS[exc.reason]}. {label} expects {expects}. ({exc})")
    details = {'option': option, 'value': exc.path, 'reason': exc.reason, 'expects': expects}
    if option is None:
        details['recovery'] = [command(given, {'arguments': {'fix': expects}},
                                       note='Name a readable UTF-8 JSON file for the input that failed.')]
    elif option == '--loaded-release':
        again = [('release.json' if (i > 0 and given[i - 1] == option) else a) for i, a in enumerate(given)]
        again = [('--loaded-release=release.json' if a.startswith('--loaded-release=') else a) for a in again]
        details['recovery'] = [
            command(['version'], {}, note='Write the installed release descriptor to a file with `run.py version > '
                    'release.json`, then pass that file (not a release hash) as --loaded-release.', then=again),
            command(again, {option: {'from': 'the file written by `run.py version > release.json`'}},
                    note='Run the refused command again with the descriptor file.')]
    else:
        details['recovery'] = [command(given, {option: {'needs': expects}},
                                       note=f'Name a readable UTF-8 JSON file as {option}.')]
    details['blocker_ids'] = ['input-file:' + (option or 'unnamed')]
    return message, details
