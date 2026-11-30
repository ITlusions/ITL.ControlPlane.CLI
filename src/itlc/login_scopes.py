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

This is purely a naming/resolution layer, not a client-consolidation one: each action still
needs its own Keycloak client + Forgejo Authorized Integration, because an Authorized
Integration is a fixed (client azp -> Forgejo identity + scope) mapping - one client's token
carries the same claims on every request, so it cannot serve two different Forgejo identities
or scopes depending on what the caller asked for. Grouping actions under a resource here is
about discoverability (`git.push` reads better than an undocumented flat `git`), not about
needing fewer Keycloak clients - adding `git.pull` later would still mean a second client.
"""
from pathlib import Path
from typing import Dict, NamedTuple, Optional, Tuple

CONTEXT_DIR = Path.home() / ".itl"


class LoginScope(NamedTuple):
    client_id: str
    # None = InteractiveAuth's own default (~/.itl/context.json)
    context_file: Optional[Path]
    description: str


class LoginResource(NamedTuple):
    default_action: str
    actions: Dict[str, LoginScope]


RESOURCES: Dict[str, LoginResource] = {
    "controlplane": LoginResource(
        default_action="admin",
        actions={
            "admin": LoginScope(
                client_id="itl-cli",
                context_file=None,
                description="ITL Control Plane API",
            ),
        },
    ),
    "git": LoginResource(
        default_action="push",
        actions={
            "push": LoginScope(
                client_id="forgejo",
                context_file=CONTEXT_DIR / "git-context.json",
                description="git push access to git.itlusions.com (no Personal Access Token)",
            ),
        },
    ),
    "packages": LoginResource(
        default_action="read",
        actions={
            "read": LoginScope(
                client_id="forgejo-packages-read",
                context_file=CONTEXT_DIR / "packages-context.json",
                description="pip install access to git.itlusions.com's package registry (no Personal Access Token) - "
                "install the 'packages-auth' itlc plugin so pip picks this up automatically",
            ),
        },
    ),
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
