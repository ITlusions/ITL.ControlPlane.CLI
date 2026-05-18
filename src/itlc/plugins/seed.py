"""
Seed plugin — wraps the seed CLI from itl-controlplane-sdk.

Provides:
    itlc seed all
    itlc seed tenants
    itlc seed locations
    itlc seed management-groups
    itlc seed subscriptions
    itlc seed policies

Environment:
    DATABASE_URL   PostgreSQL connection string
"""

import click

# ── sdk import (available only when itlc[seed] / itlc[all] is installed) ─────
from itl_controlplane_sdk.cli.seed import cli as _seed_cli


# ── seed group: re-export the sdk seed group as "seed" ───────────────────────

@click.group("seed")
@click.option(
    "--database-url",
    envvar="DATABASE_URL",
    default=None,
    help="PostgreSQL connection string (overrides DATABASE_URL env var)",
)
@click.option(
    "--tenant-id",
    default=None,
    help="Tenant ID to seed",
)
@click.pass_context
def seed(ctx: click.Context, database_url: str, tenant_id: str) -> None:
    """Seed ControlPlane database with initial data."""
    ctx.ensure_object(dict)
    if database_url:
        ctx.obj["database_url"] = database_url
    if tenant_id:
        ctx.obj["tenant_id"] = tenant_id


# Mount all sub-commands from the SDK seed group
for _cmd in _seed_cli.commands.values():
    seed.add_command(_cmd)
