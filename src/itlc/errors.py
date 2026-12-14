"""Typed errors raised by the API clients.

Clients raise these instead of printing and returning None. Commands let them propagate, and the
root group turns each one into its exit code (see exit_codes.py) with ui.fail.
"""
from .exit_codes import EXIT_AUTH, EXIT_FAILURE, EXIT_NETWORK, EXIT_NOT_FOUND

MAX_BODY_CHARS = 500


class ItlcError(Exception):
    """Base class. The message is shown to the user; exit_code is the process exit status."""

    exit_code = EXIT_FAILURE


class ApiError(ItlcError):
    """The service answered with an error status that no more specific class covers (exit 1)."""

    def __init__(self, message: str, status_code: int = None):
        super().__init__(message)
        self.status_code = status_code


class AuthError(ItlcError):
    """Not logged in, or the token was rejected (HTTP 401 or 403)."""

    exit_code = EXIT_AUTH


class NotFoundError(ItlcError):
    """The requested resource does not exist (HTTP 404)."""

    exit_code = EXIT_NOT_FOUND


class NetworkError(ItlcError):
    """The service could not be reached: connection refused, DNS failure or timeout."""

    exit_code = EXIT_NETWORK


def check_response(response, action: str, not_found: str = None, conflict: str = None):
    """Return the response if its status is 2xx, otherwise raise the matching typed error.

    action: short phrase for the message, e.g. "create tenant".
    not_found: message to use for HTTP 404 instead of the generic one.
    conflict: message to use for HTTP 409 (already exists) instead of the generic one.
    """
    status = response.status_code
    if 200 <= status < 300:
        return response
    body = (response.text or "").strip()[:MAX_BODY_CHARS]
    if status == 404 and not_found:
        raise NotFoundError(not_found)
    if status == 409 and conflict:
        raise ApiError(conflict, status)
    if status in (401, 403):
        raise AuthError(f"Could not {action}: HTTP {status} (not logged in, or token rejected)")
    if status == 404:
        raise NotFoundError(f"Could not {action}: HTTP 404 not found")
    raise ApiError(f"Could not {action}: HTTP {status} {body}".rstrip(), status)
