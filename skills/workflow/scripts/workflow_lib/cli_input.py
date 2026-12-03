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

    ``str()`` is the original failure's message and ``__cause__`` the original exception. It also carries ``value`` (the
    path or inline text as given), ``inline`` and a ``reason`` (``missing``, ``not-a-file``, ``unreadable``,
    ``not-utf-8`` or ``not-json``), from which ``input_refusal`` names the option and the recovery (AUT-9).
    """
    value = None
    inline = False
    reason = None

    @property
    def path(self):  # the input file as given, or None for inline text
        return None if self.inline else self.value


# The argparse destinations whose value is read through this boundary. A source test keeps them equal to the call sites.
JSON_FILE_DESTS = frozenset({'input', 'file', 'loaded_release', 'config', 'manifest_file', 'actual_result_file', 'catalog',
                             'profiles', 'profile_json', 'repo_json', 'choice', 'overrides', 'budgets', 'org', 'project'})
JSON_INLINE_DESTS = frozenset({'completed', 'result', 'ruling_json', 'repositories_json', 'authorization_json',
                               'evidence_refs_json', 'policy_argv_json', 'env_allow_json', 'eval_argv_json', 'argv_json',
                               'prior_findings_json', 'input_paths_json', 'report_json', 'provenance_json',
                               'changed_inputs_json', 'options', 'plan_argv_json', 'apply_argv_json', 'replacement_json'})


def cli_json(text: str):
    """Parse a JSON value given directly as a command-line argument."""
    try:
        return json.loads(text)
    except ValueError as exc:
        error = CliInputError(str(exc))
        error.value, error.inline, error.reason = text if isinstance(text, str) else str(text), True, 'not-json'
        raise error from exc


def cli_json_file(path):
    """Read a UTF-8 JSON input file named on the command line and parse it.

    A missing path, a directory, unreadable bytes or invalid content is refused; anything else that opens is read, so a
    named pipe or ``<(...)`` keeps working."""
    try:
        return json.loads(Path(path).read_text(encoding='utf-8'))
    except (OSError, ValueError) as exc:
        error = CliInputError(str(exc))
        error.value, error.reason = str(path), _reason(exc, path)
        raise error from exc


def _reason(exc, path=None):
    if isinstance(exc, (FileNotFoundError, NotADirectoryError)):
        return 'missing'
    if isinstance(exc, IsADirectoryError):
        return 'not-a-file'
    if isinstance(exc, OSError):
        # Windows raises PermissionError (errno 13), not IsADirectoryError, when a directory is opened as a file.
        return 'not-a-file' if path is not None and Path(path).is_dir() else 'unreadable'
    return 'not-utf-8' if isinstance(exc, UnicodeDecodeError) else 'not-json'


REASONS = {'missing': 'no file exists at that path', 'not-a-file': 'it is a directory, not a file',
           'unreadable': 'the file cannot be read', 'not-utf-8': 'the file is not valid UTF-8',
           'not-json': 'the content is not valid JSON'}
EXPECTS = 'the path of a readable UTF-8 JSON file'
INLINE_EXPECTS = 'one JSON value written inline'
RELEASE_EXPECTS = ('the path of a JSON file holding the release descriptor captured when the skill instructions were '
                   'loaded (`run.py version` prints it); not a release hash or version string')
SHOWN = 80


def option_of(parser, parsed, exc):
    """The flag argparse bound to the failing value: the registered destination whose parsed value is that value.

    Matching the destination, not the text in argv, keeps ``--root abc --loaded-release abc`` from blaming ``--root``."""
    wanted = JSON_INLINE_DESTS if exc.inline else JSON_FILE_DESTS
    found = {}

    def walk(current):
        for action in getattr(current, '_actions', []):
            if action.option_strings and action.dest in wanted:
                found.setdefault(action.dest, action.option_strings[0])
            for sub in (action.choices.values() if isinstance(getattr(action, 'choices', None), dict) else ()):
                walk(sub)
    try:
        walk(parser)
    except Exception:
        return None
    for dest, flag in sorted(found.items()):
        if parsed is not None and getattr(parsed, dest, None) == exc.value:
            return flag
    return None


def input_refusal(exc, argv, option):
    """``(message, details)`` of the INVALID_INPUT refusal for an unreadable input file or malformed inline JSON: the option,
    the value, what the option expects, blocker identifiers and the recovery entries (AUT-9). Pure data."""
    from .recovery import command
    given = [str(a) for a in argv]
    label = option or ('an inline JSON argument' if exc.inline else 'an input file')
    expects = INLINE_EXPECTS if exc.inline else RELEASE_EXPECTS if option == '--loaded-release' else EXPECTS
    # Inline text is never echoed (it can hold an authorization or provenance); only its size is named.
    shown = f'<{len(exc.value)} characters of inline JSON>' if exc.inline else (
        exc.value if len(exc.value) <= SHOWN else exc.value[:SHOWN] + '...')
    reason = 'it is not valid JSON' if exc.inline else REASONS[exc.reason]
    # The path is shown exactly as given, in single quotes: repr would double each Windows backslash.
    message = f"{label} '{shown}': {reason}. {label} expects {expects}. ({'JSON parse error' if exc.inline else exc})"
    details = {'option': option, 'value': shown, 'reason': exc.reason, 'expects': expects}
    if exc.inline:
        from .stop_taxonomy import safe_argv
        again = _replace_value(safe_argv(given), option, '<json-value>') if option else safe_argv(given)
        details['recovery'] = [command(again, {option or 'arguments': {'needs': expects}},
                                       note=f'Write {option or "the inline JSON argument"} as one valid JSON value, then run this again.')]
        receipt = _receipt_route(given, option, exc.value)
        if receipt is not None:
            details['recovery'] = [receipt]
    elif option is None:
        details['recovery'] = [command(given, {'arguments': {'fix': expects}}, note='Correct the input that failed.')]
    elif option == '--loaded-release':
        again = _replace_value(given, option, 'release.json')
        details['recovery'] = [
            command(['version'], {}, note='Pass the release descriptor captured when the skill instructions were loaded '
                    '(`run.py version`, saved to a file). Only if none was captured, write one now with `run.py version > '
                    'release.json`; that reflects the current install, so the loaded-versus-installed check then compares '
                    'the install with itself.', then=again),
            command(again, {option: {'from': 'the descriptor file captured at session start, else `run.py version > release.json`'}},
                    note='Run the refused command again with the descriptor file.')]
    else:
        details['recovery'] = [command(given, {option: {'needs': expects}}, note=f'Correct {option}.')]
    details['blocker_ids'] = ['input:' + (option or 'unnamed')]
    return message, details


def _receipt_route(given, option, value):
    """Task 27d W4-F3: a `review record --report-json` holding a fenced report is recorded from the dispatch receipt
    instead (`--report-from-receipt`), so the host never edits reviewer output. None for any other refusal."""
    from .recovery import command
    from .review_report_text import report_text
    if option != '--report-json' or given[:2] != ['review', 'record'] or report_text(value) == value:
        return None
    try:
        json.loads(report_text(value))
    except ValueError:
        return None
    from .stop_taxonomy import safe_argv
    argv, skip = [], False
    for token in safe_argv(given):
        if skip:
            skip = False
        elif token == option:
            skip = True
        elif not token.startswith(option + '='):
            argv.append(token)
    argv.append('--report-from-receipt')
    if '--model-invocation-id' not in argv[:-1] and not any(t.startswith('--model-invocation-id=') for t in argv):
        argv += ['--model-invocation-id', '<model-invocation-id>']
    return command(argv, {'--model-invocation-id': {'needs': 'the dispatch receipt whose output this report is'}},
                   note='The report is fenced reviewer output. Never edit reviewer output: record it from its dispatch receipt, '
                        'which removes exactly one fence the way the seal did.')


def _replace_value(given, option, replacement):
    out, replace_next = [], False
    for token in given:
        if replace_next:
            out.append(replacement)
            replace_next = False
        elif token == option:
            out.append(token)
            replace_next = True
        elif token.startswith(option + '='):
            out.append(option + '=' + replacement)
        else:
            out.append(token)
    return out
