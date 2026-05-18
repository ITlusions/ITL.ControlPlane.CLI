"""
ARM plugin — wraps ITLARMDeployment and ARMConverter from itl-controlplane-sdk.

Provides:
    itlc arm deploy create --name foo --template-file tmpl.json
    itlc arm deploy delete --name foo --template-file tmpl.json
    itlc arm convert <template.json>
"""

import json
import sys
from pathlib import Path
from typing import Any, Dict, Optional

import click

# ── sdk imports (available only when itlc[arm] / itlc[all] is installed) ─────
from itl_controlplane_sdk.pulumi.arm_converter import ARMConverter
from itl_controlplane_sdk.pulumi.arm_deployment import ITLARMDeployment


# ── arm group ────────────────────────────────────────────────────────────────

@click.group()
def arm() -> None:
    """ARM template deployment and conversion."""


# ── arm deploy ────────────────────────────────────────────────────────────────

@arm.group("deploy")
def deploy() -> None:
    """Deploy ARM templates to the ITL ControlPlane."""


@deploy.command("create")
@click.option("--name", "-n", required=True, help="Deployment name")
@click.option(
    "--template-file", "-f", required=True,
    type=click.Path(exists=True, dir_okay=False),
    help="Path to ARM template JSON file",
)
@click.option(
    "--parameters", "-p", default=None,
    help="Parameters: @file.json or inline JSON",
)
@click.option("--subscription-id", default="", help="Subscription ID")
@click.option(
    "--endpoint", envvar="CONTROLPLANE_API_URL", default="",
    help="ITL ControlPlane API endpoint",
)
@click.option("--dry-run", is_flag=True, default=False, help="Validate without deploying")
def deploy_create(
    name: str,
    template_file: str,
    parameters: Optional[str],
    subscription_id: str,
    endpoint: str,
    dry_run: bool,
) -> None:
    """Deploy a new ARM template."""
    deployment = ITLARMDeployment(
        endpoint=endpoint or None,
        subscription_id=subscription_id,
        dry_run=dry_run,
    )
    template: Dict[str, Any] = json.loads(Path(template_file).read_text(encoding="utf-8"))
    params: Dict[str, Any] = {}
    if parameters:
        params = (
            json.loads(Path(parameters[1:]).read_text(encoding="utf-8"))
            if parameters.startswith("@")
            else json.loads(parameters)
        )
    result = deployment.create(name, template, params, subscription_id)
    click.echo(result.summary())


@deploy.command("delete")
@click.option("--name", "-n", required=True, help="Deployment name")
@click.option(
    "--template-file", "-f", required=True,
    type=click.Path(exists=True, dir_okay=False),
    help="Path to ARM template JSON file",
)
@click.option("--subscription-id", default="", help="Subscription ID")
@click.option(
    "--endpoint", envvar="CONTROLPLANE_API_URL", default="",
    help="ITL ControlPlane API endpoint",
)
@click.option("--dry-run", is_flag=True, default=False, help="Validate without deleting")
def deploy_delete(
    name: str,
    template_file: str,
    subscription_id: str,
    endpoint: str,
    dry_run: bool,
) -> None:
    """Delete resources defined in an ARM template."""
    deployment = ITLARMDeployment(
        endpoint=endpoint or None,
        subscription_id=subscription_id,
        dry_run=dry_run,
    )
    template: Dict[str, Any] = json.loads(Path(template_file).read_text(encoding="utf-8"))
    result = deployment.delete(name, template, {}, subscription_id)
    click.echo(result.summary())


# ── arm convert ───────────────────────────────────────────────────────────────

@arm.command("convert")
@click.argument("template", type=click.Path(exists=True, dir_okay=False))
@click.option("--subscription-id", default="", help="Azure subscription ID to embed")
@click.option(
    "--no-itl", is_flag=True, default=False,
    help="Disable ITL ControlPlane registration",
)
@click.option(
    "--no-azure", is_flag=True, default=False,
    help="Disable Azure provisioning (ITL-only)",
)
@click.option(
    "--output", "-o", default="-",
    help="Output file path (default: stdout)",
)
def convert(
    template: str,
    subscription_id: str,
    no_itl: bool,
    no_azure: bool,
    output: str,
) -> None:
    """Convert an ARM template to a Pulumi ITL DSL __main__.py."""
    converter = ARMConverter(azure_enabled=not no_azure, itl_enabled=not no_itl)
    code = converter.convert_file(template, subscription_id=subscription_id)
    if output == "-":
        click.echo(code)
    else:
        Path(output).write_text(code, encoding="utf-8")
        click.echo(f"Written to {output}", err=True)
