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

from .interactive_auth import InteractiveAuth
from .login_scopes import resolve_scope

FORGEJO_HOST = "git.itlusions.com"
_, _, _SCOPE = resolve_scope("git.push")


def _auth(keycloak_url: str, realm: str) -> InteractiveAuth:
    return InteractiveAuth(
        keycloak_url, realm, client_id=_SCOPE.client_id, context_file=_SCOPE.context_file
    )


def status(keycloak_url: str, realm: str) -> Optional[dict]:
    """Current cached git-login context, if any (does not check expiry)."""
    return _auth(keycloak_url, realm).get_context()


def logout(keycloak_url: str, realm: str) -> None:
    _auth(keycloak_url, realm).clear_context()


def _get_fresh_access_token(keycloak_url: str, realm: str) -> Optional[str]:
    """
    Returns a valid access token for git, refreshing via the refresh_token if the cached one
    looks close to expiring - mirrors TokenCache's 5-minute buffer, but keyed to this
    client_id's own context file (refresh_token grant has no separate per-token expiry check
    available here, so this always attempts a refresh rather than trusting a stale expires_in).
    """
    auth = _auth(keycloak_url, realm)
    context = auth.get_context()
    if not context or not context.get("access_token"):
        return None

    refreshed = auth.refresh_token()
    if refreshed:
        return refreshed.get("access_token")

    # Refresh failed (refresh_token itself expired, or none was issued) - fall back to
    # whatever's cached; git will get a clean 401 if it's actually expired, at which point
    # `itlc git login` is the fix.
    return context.get("access_token")


def credential_helper(keycloak_url: str, realm: str, operation: str) -> None:
    """
    Implements git's credential-helper protocol (https://git-scm.com/docs/git-credential) for
    the `get` operation only - `store`/`erase` are no-ops, since there's nothing to store: the
    only thing held on disk is the itlc git-login context (refresh_token), not the short-lived
    access token itself for long.
    """
    if operation != "get":
        return

    # Read and discard git's request attributes (protocol=.../host=...) from stdin - not
    # needed here since this helper is only ever registered for one specific host.
    for line in sys.stdin:
        if not line.strip():
            break

    token = _get_fresh_access_token(keycloak_url, realm)
    if not token:
        print(
            "itlc git credential: not logged in - run 'itlc login --scope git' first",
            file=sys.stderr,
        )
        sys.exit(1)

    # Forgejo's git-smart-HTTP accepts any non-empty username alongside a bearer-style token
    # in the password field for this flow; the literal value is irrelevant to the Authorized
    # Integration, which identifies the user from the token's own claims, not from this field.
    print("username=itlc-git-login")
    print(f"password={token}")
