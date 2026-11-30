"""
A keyring backend so `pip install` against git.itlusions.com's package registry needs no
`--index-url`/embedded-token boilerplate, once `itlc login --scope packages` has been run once.

pip calls into whatever keyring backend is installed (https://pypi.org/project/keyring/,
entry-point group `keyring.backends`) per-request, not a static stored value - so unlike a
pasted `PIP_INDEX_URL`, this mints a fresh short-lived Keycloak token on every `pip install`,
transparently refreshing via the cached refresh_token from `itlc login --scope packages` the
same way `itlc git credential` already does for `git push` (see git_credential.py - this
module mirrors its `_get_fresh_access_token` logic exactly, same client, same context-file
caching, just a different Keycloak client/scope).

Setup, once:
    pip install "itlc[keyring]"
    itlc login --scope packages
Then `pip install <package> --index-url https://git.itlusions.com/api/packages/ITlusions/pypi/simple/`
(or set that as pip's default index-url in pip.conf) needs no credentials in the URL at all -
keyring supplies them live.
"""
import os
from typing import Optional

from .login_scopes import SCOPES

_SCOPE = SCOPES["packages"]
PACKAGE_HOST = "git.itlusions.com"


def _keycloak_url_realm():
    return (
        os.getenv("KEYCLOAK_URL", "https://sts.itlusions.com"),
        os.getenv("KEYCLOAK_REALM", "itlusions"),
    )


def _get_fresh_access_token() -> Optional[str]:
    # Mirrors git_credential.py's _get_fresh_access_token exactly - same reasoning (always
    # attempt a refresh rather than trusting a stale expires_in; the refresh_token grant has no
    # separate per-token expiry check available here), different client_id/context_file (the
    # "packages" scope in login_scopes.py, not "git").
    from .interactive_auth import InteractiveAuth

    keycloak_url, realm = _keycloak_url_realm()
    auth = InteractiveAuth(keycloak_url, realm, client_id=_SCOPE.client_id, context_file=_SCOPE.context_file)
    context = auth.get_context()
    if not context or not context.get("access_token"):
        return None

    refreshed = auth.refresh_token()
    if refreshed:
        return refreshed.get("access_token")
    return context.get("access_token")


class ItlcPackagesKeyring:
    """
    keyring.backend.KeyringBackend subclass, registered via the `keyring.backends` entry point
    (see pyproject.toml's `[project.entry-points."keyring.backends"]`) - keyring discovers and
    instantiates it automatically, no manual `keyring.set_keyring()` call needed, as long as
    `itlc[keyring]` is installed in the same environment pip runs in.

    Only handles the one host this is for (git.itlusions.com's package API) - returns None for
    every other `service`, so keyring falls through to its normal OS-keychain backend for
    anything else rather than this one claiming every credential lookup in the environment.
    """

    # Lower than keyring's own OS-backend priorities (typically 5-9) would make OS keychains win
    # when both could answer - deliberately high (9.9) since this is the only backend that can
    # ever actually answer for this one specific host, and should win outright when it can.
    priority = 9.9

    def get_credential(self, service, username):
        if PACKAGE_HOST not in service:
            return None
        token = _get_fresh_access_token()
        if not token:
            return None
        # Forgejo's package-download auth path accepts a Keycloak JWT as the Basic-auth
        # password with any username (confirmed live against the real instance this session -
        # different from the upload path, which only accepts a Bearer header) - the literal
        # username value is irrelevant, same as git_credential.py's own "itlc-git-login".
        from keyring.credentials import SimpleCredential

        return SimpleCredential("itlc-packages-login", token)

    def get_password(self, service, username):
        cred = self.get_credential(service, username)
        return cred.password if cred else None

    def set_password(self, service, username, password):
        raise NotImplementedError("read-only: use 'itlc login --scope packages' to authenticate")

    def delete_password(self, service, username):
        raise NotImplementedError("read-only: use 'itlc logout --scope packages' to clear it")
