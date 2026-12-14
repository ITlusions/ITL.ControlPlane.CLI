"""Behavior of the itlc auth commands and the console symbols."""

import pytest
from click.testing import CliRunner

from itlc import __main__ as cli_main
from itlc.ui import symbol


class _Stream:
    """A stand-in output stream that only exposes an encoding."""

    def __init__(self, encoding):
        self.encoding = encoding


def test_symbol_falls_back_to_ascii_on_a_legacy_console():
    """A glyph the console encoding cannot print is replaced by its ASCII fallback."""
    assert symbol("\u2713", "+", _Stream("cp1252")) == "+"


def test_symbol_keeps_glyph_on_a_unicode_console():
    """A glyph the console encoding can print is kept as-is."""
    assert symbol("\u2713", "+", _Stream("utf-8")) == "\u2713"


def test_whoami_without_login_exits_with_failure():
    """whoami tells the user to log in and exits non-zero when there is no session."""
    result = CliRunner().invoke(cli_main.cli, ["whoami"])
    assert result.exit_code == 4  # EXIT_AUTH
    assert "Not logged in" in result.output


def test_logout_without_session_says_so_instead_of_claiming_success():
    """logout reports 'Not logged in' when no session existed, not 'Logged out'."""
    result = CliRunner().invoke(cli_main.cli, ["logout", "--scope", "packages"])
    assert result.exit_code == 0
    assert "Not logged in" in result.output
    assert "Logged out" not in result.output


@pytest.mark.parametrize("command", ["clear-cache", "cache-list", "realm"])
def test_removed_commands_are_gone(command):
    """clear-cache and cache-list are gone; realm keeps only show."""
    result = CliRunner().invoke(cli_main.cli, [command, "--help"])
    if command == "realm":
        assert (
            "show" in result.output and "discover" not in result.output
            and "set" not in result.output
        )
    else:
        assert result.exit_code != 0
