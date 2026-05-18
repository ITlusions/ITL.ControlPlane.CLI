#!/usr/bin/env python3
"""
ITL Control Plane CLI — unified management tool.

Usage:
    itlc login
    itlc whoami
    itlc tenant create my-tenant
    itlc arm deploy create --template-file template.json
    itlc policy generate --template talos-security
    itlc seed all
"""
import base64
import json
import os
import sys
from datetime import datetime
from pathlib import Path

import click

from . import __version__
from .keycloak_client import KeycloakClient
from .token_cache import token_cache
from .interactive_auth import InteractiveAuth
from .clusters import ClustersManager, OIDC_CONTEXTS
from .cluster_commands import cluster
from .core_commands import tenant, subscription, resourcegroup, location, managementgroup

# ── ASCII banner ──────────────────────────────────────────────────────────────

ASCII_BANNER = r"""
  _____ _______ _       ______ _      _____ 
 |_   _|__   __| |     / ____/| |    |_   _|
   | |    | |  | |    | |     | |      | |  
   | |    | |  | |    | |     | |      | |  
  _| |_   | |  | |____| |____ | |____ _| |_ 
 |_____|  |_|  |______|\_____/|______|_____|

    ITL Control Plane CLI  v{version}
"""


class Colors:
    GREEN = "\033[92m"
    YELLOW = "\033[93m"
    RED = "\033[91m"
    CYAN = "\033[96m"
    BOLD = "\033[1m"
    END = "\033[0m"


def print_banner() -> None:
    click.echo(f"{Colors.CYAN}{ASCII_BANNER.format(version=__version__)}{Colors.END}")


def print_success(msg: str) -> None:
    click.echo(f"{Colors.GREEN}✓{Colors.END} {msg}")


def print_error(msg: str) -> None:
    click.echo(f"{Colors.RED}✗{Colors.END} {msg}", err=True)


def print_info(msg: str) -> None:
    click.echo(f"{Colors.CYAN}ℹ{Colors.END} {msg}")


# ── Root group ────────────────────────────────────────────────────────────────

@click.group(invoke_without_command=True)
@click.pass_context
@click.version_option(version=__version__, prog_name="itlc")
def cli(ctx: click.Context) -> None:
    """
    ITL Control Plane CLI — Unified Management Tool

    \b
    Authentication:
        login            Interactive OIDC login (browser)
        get-token        Get service account token
        whoami           Show current auth status
        inspect          Inspect / decode a JWT
        introspect       Validate token via Keycloak introspection
        realm            Manage realms / tenants

    \b
    Cluster Management:
        cluster          Register and manage Kubernetes clusters
        configure        Configure OIDC and kubeconfig

    \b
    Core Resources:
        tenant           Manage tenants
        subscription     Manage subscriptions
        resourcegroup    Manage resource groups
        location         List locations
        managementgroup  Manage management groups

    \b
    ARM Templates  [requires: itlc[arm]]:
        arm              Deploy or convert ARM templates

    \b
    Policy  [requires: itlc[policy]]:
        policy           Generate and deploy governance policies

    \b
    Database  [requires: itlc[seed]]:
        seed             Seed ControlPlane database

    \b
    Environment Variables:
        KEYCLOAK_URL              Keycloak server URL
        KEYCLOAK_REALM            Keycloak realm
        KEYCLOAK_CLIENT_ID        Service account client ID
        KEYCLOAK_CLIENT_SECRET    Service account client secret
        CONTROLPLANE_API_URL      API Gateway URL
        CONTROLPLANE_TOKEN        Authentication token
    """
    if ctx.invoked_subcommand is None:
        print_banner()
        click.echo(ctx.get_help())


# ── Auth commands ─────────────────────────────────────────────────────────────

@cli.command("get-token")
@click.option("--client-id", help="Service account client ID")
@click.option("--client-secret", help="Service account client secret")
@click.option("--output", "-o", type=click.Choice(["json", "token", "table"]), default="token")
@click.option("--realm", help="Keycloak realm")
@click.option("--keycloak-url", help="Keycloak URL")
@click.option("--no-cache", is_flag=True, help="Skip cache, always get fresh token")
def get_token(client_id, client_secret, output, realm, keycloak_url, no_cache):
    """Get access token for a service account."""
    try:
        client = KeycloakClient(keycloak_url, realm)
        if not client_id or not client_secret:
            creds = client.get_credentials_from_env()
            if not creds:
                print_error("No credentials provided")
                print_info("Set KEYCLOAK_CLIENT_ID and KEYCLOAK_CLIENT_SECRET")
                sys.exit(1)
            client_id = creds["client_id"]
            client_secret = creds["client_secret"]

        if not no_cache:
            cached = token_cache.get_token(client_id)
            if cached:
                if output == "token":
                    click.echo(cached["access_token"])
                elif output == "json":
                    click.echo(json.dumps(cached, indent=2))
                elif output == "table":
                    print_info("Using cached token")
                    click.echo(f"Client ID: {client_id}")
                    click.echo(f"Expires: {cached.get('expires_at')}")
                return

        token_data = client.get_access_token(client_id, client_secret)
        if not token_data:
            print_error("Failed to get access token")
            sys.exit(1)
        token_cache.save_token(client_id, token_data)
        access_token = token_data["access_token"]

        if output == "token":
            click.echo(access_token)
        elif output == "json":
            click.echo(json.dumps(token_data, indent=2))
        elif output == "table":
            print_success("Access token acquired")
            click.echo(f"Client ID: {client_id}")
            click.echo(f"Expires In: {token_data.get('expires_in', 'unknown')}s")
            click.echo(f"Token: {access_token[:30]}...{access_token[-20:]}")
    except Exception as exc:
        print_error(str(exc))
        sys.exit(1)


@cli.command()
@click.argument("token")
@click.option("--decode", is_flag=True, help="Decode JWT payload")
def inspect(token, decode):
    """Inspect a JWT token."""
    try:
        if decode:
            parts = token.split(".")
            if len(parts) != 3:
                print_error("Invalid JWT token format")
                sys.exit(1)
            header = json.loads(base64.urlsafe_b64decode(parts[0] + "=="))
            payload = json.loads(base64.urlsafe_b64decode(parts[1] + "=="))
            click.echo(f"\n{Colors.BOLD}JWT Header:{Colors.END}")
            click.echo(json.dumps(header, indent=2))
            click.echo(f"\n{Colors.BOLD}JWT Payload:{Colors.END}")
            click.echo(json.dumps(payload, indent=2))
            if "exp" in payload:
                exp_time = datetime.fromtimestamp(payload["exp"])
                now = datetime.now()
                if exp_time > now:
                    print_success(f"\nToken expires in: {exp_time - now}")
                else:
                    print_error(f"\nToken expired: {exp_time}")
        else:
            click.echo(f"Token length: {len(token)} characters")
            click.echo(f"Token prefix: {token[:20]}...")
    except Exception as exc:
        print_error(str(exc))
        sys.exit(1)


@cli.command()
@click.argument("token")
@click.option("--client-id", help="Client ID for introspection")
@click.option("--client-secret", help="Client secret for introspection")
@click.option("--realm", help="Keycloak realm")
@click.option("--keycloak-url", help="Keycloak URL")
def introspect(token, client_id, client_secret, realm, keycloak_url):
    """Introspect a token using Keycloak's introspection endpoint."""
    try:
        client = KeycloakClient(keycloak_url, realm)
        if not client_id or not client_secret:
            creds = client.get_credentials_from_env()
            if not creds:
                print_error("--client-id and --client-secret required")
                sys.exit(1)
            client_id = creds["client_id"]
            client_secret = creds["client_secret"]
        result = client.introspect_token(token, client_id, client_secret)
        if not result:
            print_error("Token introspection failed")
            sys.exit(1)
        click.echo(json.dumps(result, indent=2))
        if result.get("active"):
            print_success("Token is active")
        else:
            print_error("Token is not active")
    except Exception as exc:
        print_error(str(exc))
        sys.exit(1)


@cli.command("clear-cache")
@click.option("--all", "all_cache", is_flag=True, help="Clear all cached tokens")
def clear_cache(all_cache):
    """Clear token cache."""
    try:
        if all_cache:
            token_cache.clear_all()
            print_success("All cached tokens cleared")
        else:
            print_info("Use --all to clear all cached tokens")
    except Exception as exc:
        print_error(str(exc))
        sys.exit(1)


@cli.command()
def config():
    """Show current configuration."""
    click.echo(f"\n{Colors.BOLD}ITL CLI Configuration:{Colors.END}\n")
    click.echo(f"Keycloak URL:   {os.getenv('KEYCLOAK_URL', 'https://sts.itlusions.com (default)')}")
    click.echo(f"Keycloak Realm: {os.getenv('KEYCLOAK_REALM', 'itlusions (default)')}")
    click.echo(f"Client ID:      {os.getenv('KEYCLOAK_CLIENT_ID') or os.getenv('ITL_CLIENT_ID', 'Not set')}")
    click.echo(f"Client Secret:  {'***' if (os.getenv('KEYCLOAK_CLIENT_SECRET') or os.getenv('ITL_CLIENT_SECRET')) else 'Not set'}")
    cache_dir = token_cache.cache_dir
    click.echo(f"\nCache Directory: {cache_dir}")
    if cache_dir.exists():
        cached = token_cache.list_cached()
        click.echo(f"Cached Tokens:   {len(cached)}")


@cli.command("cache-list")
def cache_list():
    """List all cached tokens."""
    try:
        cached_tokens = token_cache.list_cached()
        if not cached_tokens:
            print_info("No cached tokens")
            return
        click.echo(f"\n{Colors.BOLD}Cached Tokens:{Colors.END}\n")
        click.echo(f"{'CLIENT ID':<40} {'CACHED AT':<25} {'EXPIRES AT':<25}")
        click.echo("-" * 90)
        for t in cached_tokens:
            click.echo(f"{t['client_id']:<40} {t['cached_at']:<25} {t['expires_at']:<25}")
        print_success(f"Found {len(cached_tokens)} cached tokens")
    except Exception as exc:
        print_error(str(exc))
        sys.exit(1)


@cli.command()
@click.option("--realm", help="Realm to login to")
@click.option("--keycloak-url", help="Keycloak URL")
def login(realm, keycloak_url):
    """Interactive login with browser (Azure CLI-style)."""
    try:
        keycloak_url = keycloak_url or os.getenv("KEYCLOAK_URL", "https://sts.itlusions.com")
        realm = realm or os.getenv("KEYCLOAK_REALM", "itlusions")
        auth = InteractiveAuth(keycloak_url, realm)
        token_response = auth.login(realm)
        if token_response:
            print_success("Authentication successful!")
            print_info(f"Realm: {realm}")
            print_info("Use 'itlc whoami' to see user info")
        else:
            print_error("Authentication failed")
            sys.exit(1)
    except Exception as exc:
        print_error(str(exc))
        sys.exit(1)


@cli.command()
def whoami():
    """Show current user information."""
    try:
        keycloak_url = os.getenv("KEYCLOAK_URL", "https://sts.itlusions.com")
        realm = os.getenv("KEYCLOAK_REALM", "itlusions")
        auth = InteractiveAuth(keycloak_url, realm)
        context = auth.get_context()
        if not context:
            print_info("Not logged in. Run 'itlc login' first.")
            sys.exit(1)
        id_token = context.get("id_token")
        if id_token:
            parts = id_token.split(".")
            if len(parts) >= 2:
                payload = json.loads(base64.urlsafe_b64decode(parts[1] + "=="))
                click.echo(f"\n{Colors.BOLD}User Information:{Colors.END}\n")
                click.echo(f"Username: {payload.get('preferred_username', 'N/A')}")
                click.echo(f"Email:    {payload.get('email', 'N/A')}")
                click.echo(f"Name:     {payload.get('name', 'N/A')}")
                click.echo(f"Realm:    {context.get('realm')}")
        else:
            print_info("No user information available")
    except Exception as exc:
        print_error(str(exc))
        sys.exit(1)


@cli.command()
def logout():
    """Logout and clear authentication context."""
    try:
        keycloak_url = os.getenv("KEYCLOAK_URL", "https://sts.itlusions.com")
        realm = os.getenv("KEYCLOAK_REALM", "itlusions")
        auth = InteractiveAuth(keycloak_url, realm)
        auth.clear_context()
        print_success("Logged out successfully")
    except Exception as exc:
        print_error(str(exc))
        sys.exit(1)


# ── realm group ───────────────────────────────────────────────────────────────

@cli.group()
def realm():
    """Manage Keycloak realm/tenant configuration."""


@realm.command("list")
def realm_list():
    """List realms where you are authenticated."""
    try:
        keycloak_url = os.getenv("KEYCLOAK_URL", "https://sts.itlusions.com")
        realm_name = os.getenv("KEYCLOAK_REALM", "itlusions")
        auth = InteractiveAuth(keycloak_url, realm_name)
        realms = auth.list_realms()
        if realms:
            click.echo(f"\n{Colors.BOLD}Authenticated Realms:{Colors.END}\n")
            context = auth.get_context()
            for r in realms:
                is_current = context and context.get("realm") == r
                marker = f"{Colors.GREEN}*{Colors.END} " if is_current else "  "
                click.echo(f"{marker}{r}")
        else:
            print_info("Not authenticated. Run 'itlc login' first.")
    except Exception as exc:
        print_error(str(exc))
        sys.exit(1)


@realm.command("discover")
@click.option("--server", help="Keycloak server URL")
def realm_discover(server):
    """Discover available realms on Keycloak server."""
    try:
        keycloak_url = server or os.getenv("KEYCLOAK_URL", "https://sts.itlusions.com")
        current_realm = os.getenv("KEYCLOAK_REALM", "itlusions")
        auth = InteractiveAuth(keycloak_url, current_realm)
        discovered = auth.discover_realms(keycloak_url)
        if discovered:
            click.echo(f"\n{Colors.BOLD}Discovered Realms on {keycloak_url}:{Colors.END}\n")
            context = auth.get_context()
            current_realm_name = context.get("realm") if context else None
            for realm_info in discovered:
                name = realm_info["name"]
                is_current = name == current_realm_name
                marker = f"{Colors.GREEN}* {Colors.END}" if is_current else "  "
                suffix = f" {Colors.GREEN}(authenticated){Colors.END}" if is_current else ""
                click.echo(f"{marker}{name}{suffix}")
            print_info(f"Found {len(discovered)} realm(s)")
        else:
            print_info(f"No realms discovered on {keycloak_url}")
    except Exception as exc:
        print_error(str(exc))
        sys.exit(1)


@realm.command("set")
@click.argument("realm_name")
def realm_set(realm_name):
    """Set default realm/tenant."""
    try:
        keycloak_url = os.getenv("KEYCLOAK_URL", "https://sts.itlusions.com")
        current_realm = os.getenv("KEYCLOAK_REALM", "itlusions")
        auth = InteractiveAuth(keycloak_url, current_realm)
        if auth.set_realm(realm_name):
            print_success(f"Default realm set to: {realm_name}")
        else:
            sys.exit(1)
    except Exception as exc:
        print_error(str(exc))
        sys.exit(1)


@realm.command("show")
def realm_show():
    """Show current realm/tenant."""
    try:
        keycloak_url = os.getenv("KEYCLOAK_URL", "https://sts.itlusions.com")
        current_realm = os.getenv("KEYCLOAK_REALM", "itlusions")
        auth = InteractiveAuth(keycloak_url, current_realm)
        context = auth.get_context()
        if context:
            click.echo(f"\n{Colors.BOLD}Current Realm:{Colors.END}\n")
            click.echo(f"Realm:        {context.get('realm')}")
            click.echo(f"Keycloak URL: {context.get('keycloak_url')}")
        else:
            print_info("Not logged in. Run 'itlc login' first.")
    except Exception as exc:
        print_error(str(exc))
        sys.exit(1)


# ── configure group ───────────────────────────────────────────────────────────

@cli.group()
def configure():
    """Configure OIDC and Kubernetes integration."""


@configure.command(name="oidc")
@click.option("--python-only", is_flag=True, help="Setup Python OIDC only")
@click.option("--cluster-name", help="Kubernetes cluster context name")
@click.option("--server", help="Kubernetes API server URL")
@click.option("--no-test", is_flag=True, help="Skip authentication test")
def configure_oidc(python_only, cluster_name, server, no_test):
    """Setup OIDC authentication contexts for kubectl."""
    try:
        from .kubectl_oidc_setup import KubectlOIDCSetup
        print_info("Setting up OIDC authentication for kubectl...")
        setup = KubectlOIDCSetup()
        kubeconfig_path = Path.home() / ".kube" / "config"
        if not kubeconfig_path.exists():
            kubeconfig_path.parent.mkdir(parents=True, exist_ok=True)
            kubeconfig_path.write_text(setup.DEFAULT_CLUSTER_CONFIG)
            print_success("Created kubeconfig with OIDC contexts")
        else:
            print_info("Kubeconfig exists — merge OIDC contexts manually if needed")
        print_success("OIDC authentication configured!")
        contexts = [("itl-python", "Python OIDC", "Direct")]
        if not python_only:
            contexts.append(("itl", "Binary OIDC (kubelogin)", "Direct"))
        for ctx_name, desc, access in contexts:
            click.echo(f"  {Colors.CYAN}{ctx_name:<25}{Colors.END} {desc:<30} ({access})")
    except Exception as exc:
        print_error(str(exc))
        sys.exit(1)


# ── Wire core command groups ──────────────────────────────────────────────────

cli.add_command(cluster)
cli.add_command(tenant)
cli.add_command(subscription)
cli.add_command(resourcegroup)
cli.add_command(location)
cli.add_command(managementgroup)


# ── Optional plugins ──────────────────────────────────────────────────────────

def _add_missing_plugin_stub(group_name: str, package: str, reason: str) -> None:
    """Register a placeholder group that prints an install hint."""

    @click.group(name=group_name, invoke_without_command=True)
    @click.pass_context
    def _stub(ctx: click.Context) -> None:
        click.echo(
            f"{Colors.YELLOW}⚠{Colors.END}  '{group_name}' requires '{package}'.\n"
            f"   Install with:  pip install itlc[{group_name}]\n"
            f"   Reason: {reason}",
            err=True,
        )
        sys.exit(1)

    cli.add_command(_stub)


def _register_arm_plugin() -> None:
    """arm — ARM template deployment and conversion (itl-controlplane-sdk)."""
    try:
        from itlc.plugins.arm import arm
        cli.add_command(arm)
    except ImportError as exc:
        _add_missing_plugin_stub("arm", "itlc[arm]", str(exc))


def _register_policy_plugin() -> None:
    """policy — governance policy generation and deployment (itl-policy-builder)."""
    try:
        from itlc.plugins.policy import policy
        cli.add_command(policy)
    except ImportError as exc:
        _add_missing_plugin_stub("policy", "itlc[policy]", str(exc))


def _register_seed_plugin() -> None:
    """seed — database seeding (itl-controlplane-sdk)."""
    try:
        from itlc.plugins.seed import seed
        cli.add_command(seed)
    except ImportError as exc:
        _add_missing_plugin_stub("seed", "itlc[seed]", str(exc))


# ── Wire optional plugins ─────────────────────────────────────────────────────

_register_arm_plugin()
_register_policy_plugin()
_register_seed_plugin()


if __name__ == "__main__":
    cli()
