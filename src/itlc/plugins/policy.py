"""
Policy plugin — wraps itl-policy-builder CLI.

Provides:
    itlc policy generate --template talos-security
    itlc policy deploy   --file policy.yaml
    itlc policy validate --file policy.yaml
    itlc policy compliance
"""

import click

# ── sdk import (available only when itlc[policy] / itlc[all] is installed) ───
from itl_policy_builder.cli.main import cli as _policy_cli


# ── policy group: re-export the itl-policy-builder group as "policy" ─────────

@click.group("policy")
def policy() -> None:
    """Governance policy generation and deployment."""


# Mount all sub-commands from the policy builder's root group
for _cmd in _policy_cli.commands.values():
    policy.add_command(_cmd)
