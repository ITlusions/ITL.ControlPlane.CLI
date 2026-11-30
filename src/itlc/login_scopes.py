"""
Registry of what `itlc login` can log into - one Keycloak client + cached-context file per
scope, so logging in for one purpose never clobbers another's cached token/refresh_token.
`itlc login` defaults to DEFAULT_SCOPE; `--scope <name>` picks a different one, `--scope all`
logs into every scope in one go.

Scope names are `resource.action` (e.g. "git.push", "packages.read") - az-cli-style, so a new
action can be added under an existing resource later without a naming collision or a breaking
rename. A bare resource name (`--scope git`) is shorthand for that resource's default action
(`git.push`) and keeps working unchanged - every resource has exactly one action today, so the
bare form is what every existing command/doc already uses.

This is currently a naming/resolution layer only, not yet a client-consolidation one: today
each action still gets its own Keycloak client + Forgejo Authorized Integration, keyed on a
fixed `claim-eq azp=<client_id>` match - one client's token carries the same claims on every
request under the *current* setup, so it can't yet serve two different Forgejo identities or
scopes depending on what the caller asked for. Grouping actions under a resource here is about
discoverability (`git.push` reads better than an undocumented flat `git`), not (yet) about
needing fewer Keycloak clients.

That said, real client consolidation IS possible and has been live-verified (see
`ITL.Forgejo`'s `docs/1-ci-integrations/1.2-security.md`, "`--claim-eq` is generic") and is now
the default pattern for new resources going forward (same doc, "Going forward"): Forgejo's
`--claim-eq` accepts any claim name, not just `azp`, so one Keycloak client with N optional
client-scopes (each adding its own custom claim via a protocol mapper, requested with
`&scope=<name>` at token time) can back N Authorized Integrations instead of needing N clients.
`packages.read` has been migrated to it - its `LoginScope.request_scope` names the optional
Keycloak client-scope `login()`/`device_login()` request alongside `openid profile email`.
`git.push` and `controlplane.admin` haven't been migrated (their `request_scope` is `None`,
meaning "request nothing extra" - today's original behavior); `ciIntegrations`/the
`CIIntegration` CRD are the deliberately-untouched legacy shape (real CI pipelines already
depend on those exact client IDs/secrets as configured GitHub secrets - a separate migration
decision, not covered here).

The resource -> Keycloak client_id mapping itself lives in `itl_controlplane_sdk.auth`
(`RESOURCE_CLIENTS`) - pure data, no CLI dependencies - so anything other than `itlc` can look
up "which Keycloak client serves packages-read access" without pulling in this CLI's own
click/device-flow/token-cache stack. This module layers itlc's own CLI-specific fields
(context_file, description) on top of that shared data.
"""
from pathlib import Path
from typing import Dict, NamedTuple, Optional, Tuple

from itl_controlplane_sdk.auth import RESOURCE_CLIENTS

CONTEXT_DIR = Path.home() / ".itl"


class LoginScope(NamedTuple):
    client_id: str
    # None = InteractiveAuth's own default (~/.itl/context.json)
    context_file: Optional[Path]
    description: str
    # Keycloak optional client-scope to request alongside "openid profile email" at token time
    # (see itl_controlplane_sdk.auth.scopes.ScopeAction) - None means "request nothing extra",
    # i.e. this action hasn't been migrated to the single-client/optional-client-scope pattern.
    request_scope: Optional[str] = None


class LoginResource(NamedTuple):
    default_action: str
    actions: Dict[str, LoginScope]


# CLI-specific fields (context_file, description) for each resource.action - keyed the same
# way as itl_controlplane_sdk.auth.RESOURCE_CLIENTS, so RESOURCES below is built by composing
# the SDK's client_id data with this CLI-only data, not by redefining the client_id mapping here.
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
            "description": "git clone/pull (read-only) access to git.itlusions.com (no Personal Access Token)",
        },
    },
    "packages": {
        "read": {
            "context_file": CONTEXT_DIR / "packages-context.json",
            "description": "pip install / docker pull / helm pull access to git.itlusions.com's package "
            "registry (no Personal Access Token) - install the 'packages-auth' itlc plugin so pip "
            "picks this up automatically",
        },
        "write": {
            "context_file": CONTEXT_DIR / "packages-write-context.json",
            "description": "pypi publish / docker push / helm push access to git.itlusions.com's package "
            "registry (no Personal Access Token)",
        },
    },
}

RESOURCES: Dict[str, LoginResource] = {
    resource_name: LoginResource(
        default_action=resource["default_action"],
        actions={
            action_name: LoginScope(
                client_id=action["client_id"],
                context_file=_CLI_FIELDS[resource_name][action_name]["context_file"],
                description=_CLI_FIELDS[resource_name][action_name]["description"],
                request_scope=action.get("request_scope"),
            )
            for action_name, action in resource["actions"].items()
        },
    )
    for resource_name, resource in RESOURCE_CLIENTS.items()
}

DEFAULT_SCOPE = "controlplane"

# Backward-compat for anything still importing the old flat shape directly (e.g.
# git_credential.py below, and the separate itlc-packages-auth plugin package, which isn't
# part of this refactor's own commit) - each bare resource name maps to its default action's
# LoginScope, same value `resolve_scope("<name>")` would have returned before dotted scopes
# existed. New code should prefer `resolve_scope`/`RESOURCES` instead.
SCOPES: Dict[str, LoginScope] = {
    name: resource.actions[resource.default_action] for name, resource in RESOURCES.items()
}


class UnknownScopeError(ValueError):
    """Raised by resolve_scope with a message already formatted for print_error()."""


def resolve_scope(name: str) -> Tuple[str, str, LoginScope]:
    """Resolve a scope name - bare resource ("git") or dotted resource.action ("git.push") -
    into (full_name, resource, LoginScope). full_name is always the dotted form, even when the
    caller passed the bare shorthand, so downstream code (the login/whoami/logout commands'
    per-resource post-processing) can key off `resource` without re-parsing.
    """
    if "." in name:
        resource, _, action = name.partition(".")
        if resource not in RESOURCES:
            raise UnknownScopeError(
                f"Unknown scope '{name}'. No resource '{resource}'. Choices: {', '.join(RESOURCES)}, all"
            )
        actions = RESOURCES[resource].actions
        if action not in actions:
            raise UnknownScopeError(
                f"Unknown scope '{name}'. '{resource}' has no action '{action}'. "
                f"Choices: {', '.join(f'{resource}.{a}' for a in actions)}"
            )
        return f"{resource}.{action}", resource, actions[action]

    if name not in RESOURCES:
        raise UnknownScopeError(f"Unknown scope '{name}'. Choices: {', '.join(RESOURCES)}, all")
    resource = RESOURCES[name]
    return f"{name}.{resource.default_action}", name, resource.actions[resource.default_action]


def all_scopes() -> list:
    """Every (full_name, resource, LoginScope) across every resource and action - what
    `--scope all` expands to."""
    return [
        (f"{resource_name}.{action_name}", resource_name, scope)
        for resource_name, resource in RESOURCES.items()
        for action_name, scope in resource.actions.items()
    ]


def get_cached_access_token(keycloak_url: str, realm: str, scope: LoginScope) -> Optional[str]:
    """az-cli-style `get-access-token --resource <id>`: return a usable access token for an
    ALREADY-LOGGED-IN scope, from its own cached session - never prompts, never needs a fresh
    client-secret. Generalizes git_credential.py's own `_get_fresh_access_token()` (which stays
    as-is, hardcoded to the git scope, rather than being refactored to call this - this is new,
    additive logic, not a replacement) to any scope.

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

    auth = InteractiveAuth(keycloak_url, realm, client_id=scope.client_id, context_file=scope.context_file)
    context = auth.get_context()
    if not context or not context.get("access_token"):
        return None

    refreshed = auth.refresh_token()
    if refreshed:
        return refreshed.get("access_token")
    return context.get("access_token")
