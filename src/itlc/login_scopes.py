"""itlc's own CLI-specific view of `itl_controlplane_sdk.auth`'s `REGISTRY` - one Keycloak
client + cached-context file per scope, so logging in for one purpose never clobbers another's
cached token/refresh_token. `itlc login` defaults to DEFAULT_SCOPE; `--scope <name>` picks a
different one (bare resource name, dotted "resource.action", or a resource_id UUID - all three
resolve the same way `az account get-access-token --resource <id-or-name>` does), `--scope all`
logs into every scope in one go.

This module only adds itlc's own concerns (a per-scope context file path, a human-readable
description) on top of the SDK's `Action`/`Resource`/`REGISTRY` - it does not redefine the
client_id/request_scope mapping, which lives in `itl_controlplane_sdk.auth` so that something
other than itlc (a future web dashboard, a standalone script, code in another language) can
look up the same data without pulling in this CLI's own click/device-flow/token-cache stack.
"""
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Optional, Tuple

from itl_controlplane_sdk.auth import REGISTRY, Action

CONTEXT_DIR = Path.home() / ".itl"


@dataclass(frozen=True)
class LoginAction:
    """itlc's own view of one resource.action - the SDK's `Action` (client_id, request_scope)
    plus this CLI's own per-scope context file and description. `client_id`/`request_scope`
    are exposed as properties delegating to the wrapped `Action`, not duplicated here, so
    there's exactly one place (the SDK) that owns what Keycloak client/scope a resource.action
    actually uses.
    """

    action: Action
    context_file: Optional[Path]
    description: str

    @property
    def client_id(self) -> str:
        return self.action.client_id

    @property
    def request_scope(self) -> Optional[str]:
        return self.action.request_scope


# itlc-only fields (context_file, description) for each resource.action - keyed the same way
# as itl_controlplane_sdk.auth.REGISTRY, composed with its Action objects in resolve_scope()/
# all_scopes() below rather than redefining client_id/request_scope here.
_CLI_FIELDS: Dict[str, Dict[str, Dict[str, object]]] = {
    "controlplane": {
        "admin": {
            "context_file": None,
            "description": "ITL Control Plane API",
        },
    },
    "git": {
        "push": {
            "context_file": CONTEXT_DIR / "git-context.json",
            "description": "git push access to git.itlusions.com (no Personal Access Token)",
        },
        "pull": {
            "context_file": CONTEXT_DIR / "git-pull-context.json",
            "description": (
                "git clone/pull (read-only) access to git.itlusions.com (no Personal Access Token)"
            ),
        },
    },
    "packages": {
        "read": {
            "context_file": CONTEXT_DIR / "packages-context.json",
            "description": (
                "pip install / docker pull / helm pull access to git.itlusions.com's package "
                "registry (no Personal Access Token) - install the 'packages-auth' itlc plugin "
                "so pip picks this up automatically"
            ),
        },
        "write": {
            "context_file": CONTEXT_DIR / "packages-write-context.json",
            "description": (
                "pypi publish / docker push / helm push access to git.itlusions.com's package "
                "registry (no Personal Access Token)"
            ),
        },
    },
}

DEFAULT_SCOPE = "controlplane"


class UnknownScopeError(ValueError):
    """Raised by resolve_scope with a message already formatted for print_error()."""


def _login_action(resource_name: str, action: Action) -> LoginAction:
    fields = _CLI_FIELDS[resource_name][action.name]
    return LoginAction(
        action=action, context_file=fields["context_file"], description=fields["description"]
    )


def resolve_scope(name: str) -> Tuple[str, str, LoginAction]:
    """Resolve a scope identifier - bare resource ("git"), dotted "resource.action"
    ("git.push"), or a resource_id UUID - into (full_name, resource_name, LoginAction).
    full_name is always the dotted form, even for a bare/UUID identifier, so downstream code
    (login/whoami/logout's per-resource post-processing) can key off `resource_name` without
    re-parsing.
    """
    try:
        full_name, resource_name, action = REGISTRY.resolve(name)
    except KeyError as exc:
        raise UnknownScopeError(str(exc)) from exc
    return full_name, resource_name, _login_action(resource_name, action)


def all_scopes() -> list:
    """Every (full_name, resource_name, LoginAction) across every resource and action - what
    `--scope all` expands to."""
    return [
        (f"{resource.name}.{action.name}", resource.name, _login_action(resource.name, action))
        for resource in REGISTRY
        for action in resource.actions.values()
    ]


def get_cached_access_token(keycloak_url: str, realm: str, scope: LoginAction) -> Optional[str]:
    """az-cli-style `get-access-token --resource <id>`: return a usable access token for an
    ALREADY-LOGGED-IN scope, from its own cached session - never prompts, never needs a fresh
    client-secret.

    Returns None if there's no cached session at all (caller should tell the user to run
    `itlc login --scope <name>` first) - never silently returns a token that was never issued.
    Attempts a refresh if a refresh_token is cached; if the flow that produced this session has
    no refresh_token at all (confirmed this session: client_credentials grants return
    refresh_expires_in: 0, and some DIRECT_GRANT/DEVICE flows may not issue one either,
    depending on realm config), falls back to the existing cached access_token as-is - it may
    already be expired, in which case the caller's own request fails with a clean 401/403
    rather than this function guessing; it does not decode/inspect the token to pre-check
    expiry itself.
    """
    from .interactive_auth import InteractiveAuth

    auth = InteractiveAuth(
        keycloak_url, realm, client_id=scope.client_id, context_file=scope.context_file
    )
    context = auth.get_context()
    if not context or not context.get("access_token"):
        return None

    refreshed = auth.refresh_token()
    if refreshed:
        return refreshed.get("access_token")
    return context.get("access_token")
