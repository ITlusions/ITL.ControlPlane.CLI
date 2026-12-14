"""Shared terminal output for itlc: colors, status lines and glyphs.

Status lines go to stderr, so stdout stays clean for '-o json' and '$(itlc ...)' capture.
Colors are dropped when NO_COLOR is set to a non-empty value (https://no-color.org).
"""
import os
import sys
from typing import NoReturn

import click

from .exit_codes import EXIT_FAILURE


class _ColorCodes(type):
    """Looks up ANSI codes at access time, so NO_COLOR set after import is honoured too."""

    _CODES = {
        "GREEN": "\033[92m",
        "YELLOW": "\033[93m",
        "RED": "\033[91m",
        "BLUE": "\033[94m",
        "CYAN": "\033[96m",
        "WHITE": "\033[97m",
        "BOLD": "\033[1m",
        "END": "\033[0m",
    }

    def __getattr__(cls, name):
        if name not in _ColorCodes._CODES:
            raise AttributeError(name)
        return "" if no_color() else _ColorCodes._CODES[name]


class Colors(metaclass=_ColorCodes):
    """ANSI codes (GREEN, YELLOW, RED, BLUE, CYAN, WHITE, BOLD, END). Empty when NO_COLOR is set."""

def no_color() -> bool:
    return bool(os.getenv("NO_COLOR"))


def paint(code: str, text: str) -> str:
    """Wrap text in an ANSI code, or return it unchanged when NO_COLOR is set."""
    if no_color():
        return text
    return f"{code}{text}{Colors.END}"


def symbol(glyph: str, fallback: str, stream) -> str:
    """The glyph if the stream's encoding can print it, otherwise an ASCII fallback."""
    try:
        glyph.encode(stream.encoding or "ascii")
        return glyph
    except (UnicodeEncodeError, LookupError):
        return fallback


def eprint(msg: str) -> None:
    """Plain diagnostic line on stderr - for library code that must not touch stdout."""
    click.echo(msg, err=True)


def print_success(msg: str) -> None:
    mark = paint(Colors.GREEN, symbol("OK:", "+", sys.stderr))
    click.echo(f"{mark} {msg}", err=True)


def print_error(msg: str) -> None:
    mark = paint(Colors.RED, symbol("FAIL:", "x", sys.stderr))
    click.echo(f"{mark} {msg}", err=True)


def print_info(msg: str) -> None:
    mark = paint(Colors.CYAN, symbol("INFO:", "i", sys.stderr))
    click.echo(f"{mark} {msg}", err=True)


def fail(msg: str, code: int = EXIT_FAILURE) -> NoReturn:
    """Print an error to stderr and exit with a documented code (see exit_codes.py)."""
    print_error(msg)
    sys.exit(code)
