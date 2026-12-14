"""How itlc receives credentials without putting them on the command line or in the environment.

Access tokens for the Control Plane come from the keyring-backed login session by default.
Scripts that cannot use that session pass a token on stdin with --token-stdin.

Client secrets are never accepted as an argument or read from an environment variable. They come
from stdin (--client-secret-stdin), from a file (--client-secret-file), or from a hidden prompt
when stdin is a terminal.

Nothing in this module prints a secret or a token, including in error messages.
"""

import functools
import sys
from pathlib import Path
from typing import Callable, Optional

import click
from itl_controlplane_sdk.auth import client as auth_client

from .login_scopes import DEFAULT_SCOPE

TOKEN_STDIN_FLAG = "--token-stdin"
CLIENT_SECRET_STDIN_FLAG = "--client-secret-stdin"
CLIENT_SECRET_FILE_FLAG = "--client-secret-file"


def _stdin_is_terminal() -> bool:
    return sys.stdin is not None and sys.stdin.isatty()


def _read_stdin_value(flag: str) -> str:
    if sys.stdin is None or _stdin_is_terminal():
        raise click.UsageError(f"{flag} needs the value piped on stdin, not typed in a terminal.")
    value = sys.stdin.read().strip()
    if not value:
        raise click.UsageError(f"Nothing was received on stdin for {flag}.")
    return value


def _read_file_value(path: str, flag: str) -> str:
    try:
        value = Path(path).read_text(encoding="utf-8").strip()
    except OSError as exc:
        # Report the path and the OS reason only; the file contents are never included.
        raise click.UsageError(f"Cannot read {flag} file '{path}': {exc.strerror}.") from None
    if not value:
        raise click.UsageError(f"The file given to {flag} is empty.")
    return value


def read_stdin_token(token_stdin: bool) -> str:
    """Token for commands that take a token (inspect, introspect). Stdin is the only source."""
    if not token_stdin:
        raise click.UsageError(
            f"Pipe the token on stdin and pass {TOKEN_STDIN_FLAG}. "
            "A token cannot be given as an argument."
        )
    return _read_stdin_value(TOKEN_STDIN_FLAG)


def token_stdin_option(func: Callable) -> Callable:
    """Add the required-in-practice --token-stdin flag for commands that take a token."""
    return click.option(
        TOKEN_STDIN_FLAG,
        "token_stdin",
        is_flag=True,
        help="Read the token from stdin. Required: a token is never accepted as an argument.",
    )(func)


def resolve_controlplane_token(token_stdin: bool) -> str:
    """The access token for Control Plane calls: stdin if requested, else the login session."""
    if token_stdin:
        return _read_stdin_value(TOKEN_STDIN_FLAG)
    token = auth_client.access_token(DEFAULT_SCOPE)
    if not token:
        raise click.ClickException(
            f"Not logged in. Run 'itlc login' first, or pipe a token with {TOKEN_STDIN_FLAG}."
        )
    return token


def controlplane_token_option(func: Callable) -> Callable:
    """Add --token-stdin to a command and pass the resolved token as the `token` keyword.

    The token is taken from the keyring-backed login session unless --token-stdin is given.
    There is deliberately no --token option and no environment variable for it.
    """

    @functools.wraps(func)
    def wrapper(*args, token_stdin: bool = False, **kwargs):
        kwargs["token"] = resolve_controlplane_token(token_stdin)
        return func(*args, **kwargs)

    return click.option(
        TOKEN_STDIN_FLAG,
        "token_stdin",
        is_flag=True,
        help="Read the access token from stdin instead of the login session (for scripts).",
    )(wrapper)


def client_secret_file_option(func: Callable) -> Callable:
    """Add --client-secret-file (the file contents are the secret, outer whitespace stripped)."""
    return click.option(
        CLIENT_SECRET_FILE_FLAG,
        "client_secret_file",
        type=click.Path(dir_okay=False),
        help="Read the client secret from this file.",
    )(func)


def client_secret_stdin_option(func: Callable) -> Callable:
    """Add --client-secret-stdin (the secret is read from stdin)."""
    return click.option(
        CLIENT_SECRET_STDIN_FLAG,
        "client_secret_stdin",
        is_flag=True,
        help="Read the client secret from stdin.",
    )(func)


def read_client_secret(from_stdin: bool, secret_file: Optional[str]) -> Optional[str]:
    """Return the client secret from the chosen source, or None when no source was chosen.

    With no flag and an interactive terminal, the user is prompted with hidden input. With no
    flag and no terminal, None is returned so the caller can fall back or report the problem.
    """
    if from_stdin and secret_file:
        raise click.UsageError(
            f"Use only one of {CLIENT_SECRET_STDIN_FLAG} and {CLIENT_SECRET_FILE_FLAG}."
        )
    if from_stdin:
        return _read_stdin_value(CLIENT_SECRET_STDIN_FLAG)
    if secret_file:
        return _read_file_value(secret_file, CLIENT_SECRET_FILE_FLAG)
    if _stdin_is_terminal():
        return click.prompt("Client secret", hide_input=True, err=True)
    return None
