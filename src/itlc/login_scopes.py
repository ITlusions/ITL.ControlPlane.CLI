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
from typing import Dict, Optional, Tuple

from itl_controlplane_sdk.auth import REGISTRY, Action


@dataclass(frozen=True)
class LoginAction:
    """itlc's own view of one resource.action - the SDK's `Action` (client_id, request_scope)
    plus this CLI's own per-scope context file and description. `client_id`/`request_scope`
    are exposed as properties delegating to the wrapped `Action`, not duplicated here, so
    there's exactly one place (the SDK) that owns what Keycloak client/scope a resource.action
    actually uses.
    """

    action: Action
    description: str

    @property
    def client_id(self) -> str:
        return self.action.client_id

    @property
    def request_scope(self) -> Optional[str]:
        return self.action.request_scope


# itlc-only fields (description) for each resource.action - keyed the same way
# as itl_controlplane_sdk.auth.REGISTRY, composed with its Action objects in resolve_scope()/
# all_scopes() below rather than redefining client_id/request_scope here.
_CLI_FIELDS: Dict[str, Dict[str, Dict[str, object]]] = {
    "controlplane": {
        "admin": {
            "description": "ITL Control Plane API",
        },
    },
    "kubernetes": {
        "access": {
            "description": "kubectl/OIDC access to ITL-managed Kubernetes clusters "
            "(used by `itlc configure`)",
        },
    },
    "git": {
        "push": {
            "description": "git push access to git.itlusions.com (no Personal Access Token)",
        },
        "pull": {
            "description": (
                "git clone/pull (read-only) access to git.itlusions.com (no Personal Access Token)"
            ),
        },
    },
    "packages": {
        "read": {
            "description": (
                "pip install / docker pull / helm pull access to git.itlusions.com's package "
                "registry (no Personal Access Token) - picked up automatically by pip's own "
                "keyring integration, no separate plugin install needed"
            ),
        },
        "write": {
            "description": (
                "pypi publish / docker push / helm push access to git.itlusions.com's package "
                "registry (no Personal Access Token)"
            ),
        },
    },
    "pulumi": {
        "read": {
            "description": (
                "Read access to the central Pulumi IaC repository's stacks (list/preview/config/"
                "outputs) - used by the itlc-iac plugin"
            ),
        },
        "write": {
            "description": (
                "Deploy access to non-prod Pulumi stacks (pulumi up/destroy) - used by the "
                "itlc-iac plugin"
            ),
        },
        "admin": {
            "description": (
                "Prod-stack writes and Pulumi state-backend/credential administration - "
                "approval-gated, not requestable directly by an end-user session"
            ),
        },
    },
}

DEFAULT_SCOPE = "controlplane"


class UnknownScopeError(ValueError):
    """Raised by resolve_scope with a message already formatted for print_error()."""


def _login_action(resource_name: str, action: Action) -> LoginAction:
    try:
        fields = _CLI_FIELDS[resource_name][action.name]
    except KeyError as exc:
        raise KeyError(
            f"auth.REGISTRY has {resource_name}.{action.name} but login_scopes._CLI_FIELDS "
            f"has no entry for it - add one (this is what command_help() crashing at import "
            f"time is telling you)"
        ) from exc
    return LoginAction(
        action=action, description=fields["description"]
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


def command_help() -> str:
    """Build `itlc login --help`'s full text from `REGISTRY`/`_CLI_FIELDS` directly, one line
    per resource (using its default action's description) - so adding a resource to the
    REGISTRY (as happened for `pulumi`, and was missed for `kubernetes` before this function
    existed - both only ever showed up in `--scope all`, never in this list) can't silently
    leave this help text out of date again. `multi_action_resources` lists every resource with
    more than one action, for the final paragraph about the dotted resource.action form -
    computed, not hand-asserted, for the same reason.
    """
    lines = ["\b", "Scopes (--scope):"]
    width = max(len(resource.name) for resource in REGISTRY) + 1
    for resource in REGISTRY:
        _, _, action = resolve_scope(resource.name)
        lines.append(f"    {resource.name:<{width}} {action.description}")
    lines.append(f"    {'all':<{width}} log into every scope, one after another")
    multi_action_resources = [resource.name for resource in REGISTRY if len(resource.actions) > 1]
    example = next(iter(multi_action_resources), "git.push")
    if "." not in example:
        example = f"{example}.{REGISTRY.resource(example).default_action}"
    default_name = multi_action_resources[0] if multi_action_resources else "git"
    return (
        "Interactive login with browser (Azure CLI-style), or device code with --device.\n\n"
        + "\n".join(lines)
        + "\n\nEach bare name above is shorthand for that resource's default action "
        f'("{default_name}" means "{example}") - the dotted '
        "resource.action form works too, and is how a resource with more than one action "
        f"({', '.join(multi_action_resources)}) is addressed for any action other than the default."
    )
