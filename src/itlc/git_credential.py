"""
Git credential helper for Forgejo (git.itlusions.com), backed by short-lived Keycloak tokens.

No Personal Access Token is ever created or stored - `itlc login --scope git` mints a token
via the browser (PKCE) or device-code flow against the "forgejo" Keycloak client (the one
Forgejo's own SSO login already uses - DIRECT_GRANT/DEVICE flows were added alongside its
existing STANDARD browser flow specifically for this). Forgejo trusts the resulting token for
git operations via a server-side Authorized Integration scoped to write:repository, issued
per-user by an ITlusions admin (not something this CLI can create for itself).

Once logged in, wiring it into git as a credential helper makes `git push`/`git pull` against
git.itlusions.com need no further action - git calls `itlc git credential get` itself, which
transparently refreshes the cached token if it's close to expiring.

    git config --global credential.https://git.itlusions.com.helper "!itlc git credential"
"""
import sys
from typing import Optional

from itl_controlplane_sdk.auth import client as auth_client

from .exit_codes import EXIT_AUTH

FORGEJO_HOST = "git.itlusions.com"
GIT_SCOPE = "git.push"


def read_request_attributes(stream) -> dict:
    """Parse git's credential request (key=value lines, ended by a blank line) from `stream`."""
    attributes = {}
    for line in stream:
        line = line.rstrip("\r\n")
        if not line:
            break
        key, separator, value = line.partition("=")
        if separator:
            attributes[key] = value
    return attributes


def status(keycloak_url: str, realm: str) -> Optional[dict]:
    """Identity of the current git login, if any."""
    return auth_client.identity(GIT_SCOPE)


def logout(keycloak_url: str, realm: str) -> None:
    auth_client.logout(GIT_SCOPE)


def _get_fresh_access_token(keycloak_url: str, realm: str) -> Optional[str]:
    """A valid git access token; the SDK session refreshes it when it is near expiry."""
    return auth_client.access_token(GIT_SCOPE)


def credential_helper(keycloak_url: str, realm: str, operation: str) -> None:
    """
    Implements git's credential-helper protocol (https://git-scm.com/docs/git-credential) for
    the `get` operation only - `store`/`erase` are no-ops, since there's nothing to store: the
    only thing held on disk is the itlc git-login context (refresh_token), not the short-lived
    access token itself for long.
    """
    if operation != "get":
        return

    # Only answer for the one host this helper is for. Any other host gets no output, so git
    # moves on to its next helper and this token is never sent elsewhere.
    attributes = read_request_attributes(sys.stdin)
    if attributes.get("protocol") != "https" or attributes.get("host") != FORGEJO_HOST:
        return

    token = _get_fresh_access_token(keycloak_url, realm)
    if not token:
        print(
            "itlc git credential: not logged in - run 'itlc login --scope git' first",
            file=sys.stderr,
        )
        sys.exit(EXIT_AUTH)

    # Forgejo's git-smart-HTTP accepts any non-empty username alongside a bearer-style token
    # in the password field for this flow; the literal value is irrelevant to the Authorized
    # Integration, which identifies the user from the token's own claims, not from this field.
    print("username=itlc-git-login")
    print(f"password={token}")
