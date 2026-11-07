#!/usr/bin/env python3
"""Fail CI on pyflakes undefined names and parse errors; development-only tool."""
import sys
from pyflakes import api, messages
from pyflakes.reporter import Reporter


class UndefinedNameReporter(Reporter):
    def __init__(self):
        super().__init__(sys.stdout, sys.stderr)
        self.errors = 0

    def flake(self, message):
        if isinstance(message, (messages.UndefinedName, messages.UndefinedLocal)):
            self.errors += 1
            super().flake(message)

    def syntaxError(self, *args):
        self.errors += 1
        super().syntaxError(*args)

    def unexpectedError(self, *args):
        self.errors += 1
        super().unexpectedError(*args)


def main():
    reporter = UndefinedNameReporter()
    api.checkRecursive(sys.argv[1:] or ['skills', 'scripts', 'tests'], reporter)
    return int(reporter.errors > 0)


if __name__ == '__main__':
    raise SystemExit(main())
