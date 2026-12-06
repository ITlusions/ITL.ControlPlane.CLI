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
import subprocess
import sys
from datetime import datetime
from typing import Optional

import click

from . import __version__, plugin_manager, webfinger
from .cluster_commands import cluster
from .core_commands import location, managementgroup, resourcegroup, subscription, tenant
from itl_controlplane_sdk.auth import client as auth_client
from .keycloak_client import KeycloakClient


def _git_config_email() -> Optional[str]:
    try:
        result = subprocess.run(
            ["git", "config", "user.email"], capture_output=True, text=True, timeout=2
        )
        return result.stdout.strip() or None
    except (OSError, subprocess.SubprocessError):
        return None


# Tried in order, first non-empty one wins. ITLC_IDENTIFIER is itlc-specific and always takes
# priority; the rest are pre-existing conventions this just reads, never ones itlc invents -
# EMAIL is the long-standing Unix shell convention, GIT_AUTHOR_EMAIL is git's own override (set
# in CI/scripted contexts where there's no git config file to read), git config user.email is
# what most developers already have set for commits.
_IDENTIFIER_SOURCES = (
    ("ITLC_IDENTIFIER env var", lambda: os.getenv("ITLC_IDENTIFIER")),
    ("git config user.email", _git_config_email),
    ("EMAIL env var", lambda: os.getenv("EMAIL")),
    ("GIT_AUTHOR_EMAIL env var", lambda: os.getenv("GIT_AUTHOR_EMAIL")),
)


def _auto_identifier() -> Optional[str]:
    """Best-effort identifier for WebFinger discovery - tries _IDENTIFIER_SOURCES in order,
    with no extra setup needed for anyone who already has git or a shell EMAIL var configured.
    Returns None (not raises) on any failure, same fail-safe contract as the rest of
    webfinger.py - the caller falls back to the hardcoded defaults exactly as if nothing here
    existed."""
    for _source_name, get in _IDENTIFIER_SOURCES:
        try:
            value = get()
        except Exception:
            value = None
        if value:
            return value
    return None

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


def _symbol(glyph: str, fallback: str, stream) -> str:
    """The glyph if the stream's encoding can print it, otherwise an ASCII fallback."""
    try:
        glyph.encode(stream.encoding or "ascii")
        return glyph
    except (UnicodeEncodeError, LookupError):
        return fallback


def print_success(msg: str) -> None:
    click.echo(f"{Colors.GREEN}{_symbol('✓', '+', sys.stdout)}{Colors.END} {msg}")


def print_error(msg: str) -> None:
    click.echo(f"{Colors.RED}{_symbol('✗', 'x', sys.stderr)}{Colors.END} {msg}", err=True)


def print_info(msg: str) -> None:
    click.echo(f"{Colors.CYAN}{_symbol('ℹ', 'i', sys.stdout)}{Colors.END} {msg}")


# ── Root group ────────────────────────────────────────────────────────────────

@click.group(invoke_without_command=True)
@click.pass_context
@click.version_option(version=__version__, prog_name="itlc")
def cli(ctx: click.Context) -> None:
    """
    ITL Control Plane CLI — Unified Management Tool

    \b
    Authentication:
        login            Interactive OIDC login (browser) - add --scope git for git push access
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
    Git (git.itlusions.com):
        login --scope git             Log in for git push access - no Personal Access Token
        git credential                (used internally by git itself, not run by hand)

    \b
    Core Resources:
        tenant           Manage tenants
        subscription     Manage subscriptions
        resourcegroup    Manage resource groups
        location         List locations
        managementgroup  Manage management groups

    \b
    Plugins (arm, policy, seed, ...):
        plugins available   List plugins and install status
        plugins install     Install a plugin, e.g. 'itlc plugins install arm'
        plugins list        List loaded plugins
        See https://git.itlusions.com/ITlusions/ITL.ControlPlane.CLI.Plugins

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
@click.option(
    "--resource", "resource_name",
    help="az-cli-style: pull a token from an already-logged-in 'itlc login --scope <resource>' "
    "session, by resource name ('packages.write') or its stable resource_id UUID - no "
    "client-secret needed. Mutually exclusive with --client-id/--client-secret.",
)
@click.option("--output", "-o", type=click.Choice(["json", "token", "table"]), default="token")
@click.option("--realm", help="Keycloak realm")
@click.option("--keycloak-url", help="Keycloak URL")
def get_token(client_id, client_secret, resource_name, output, realm, keycloak_url):
    """Get access token for a service account, or (--resource) from an existing login session."""
    if resource_name:
        if client_id or client_secret:
            print_error("--resource cannot be combined with --client-id/--client-secret - "
                        "they're two different ways of calling this command.")
            sys.exit(1)
        from .login_scopes import UnknownScopeError, resolve_scope
        try:
            resolved_name, _, scope = resolve_scope(resource_name)
        except UnknownScopeError as exc:
            print_error(str(exc))
            sys.exit(1)
        access_token = auth_client.access_token(resolved_name)
        if not access_token:
            print_error(
                f"Not logged in to '{resolved_name}'. "
                f"Run 'itlc login --scope {resolved_name}' first."
            )
            sys.exit(1)
        if output == "token":
            click.echo(access_token)
        elif output == "json":
            click.echo(
                json.dumps({"access_token": access_token, "resource": resolved_name}, indent=2)
            )
        elif output == "table":
            print_success(f"Token for '{resolved_name}' (from existing session)")
            click.echo(f"Token: {access_token[:30]}...{access_token[-20:]}")
        return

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

        token_data = client.get_access_token(client_id, client_secret)
        if not token_data:
            print_error("Failed to get access token")
            sys.exit(1)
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


@cli.command()
def config():
    """Show current configuration."""
    click.echo(f"\n{Colors.BOLD}ITL CLI Configuration:{Colors.END}\n")
    keycloak_url_display = os.getenv('KEYCLOAK_URL', 'https://sts.itlusions.com (default)')
    click.echo(f"Keycloak URL:   {keycloak_url_display}")
    click.echo(f"Keycloak Realm: {os.getenv('KEYCLOAK_REALM', 'itlusions (default)')}")
    client_id_display = os.getenv('KEYCLOAK_CLIENT_ID') or os.getenv('ITL_CLIENT_ID', 'Not set')
    click.echo(f"Client ID:      {client_id_display}")
    has_client_secret = os.getenv('KEYCLOAK_CLIENT_SECRET') or os.getenv('ITL_CLIENT_SECRET')
    click.echo(f"Client Secret:  {'***' if has_client_secret else 'Not set'}")


def _resolve_scopes(scope_name: Optional[str]) -> list:
    """Returns a list of (full_name, resource, LoginScope) - full_name is always the dotted
    "resource.action" form, even for a bare shorthand like "git" or the implicit default."""
    from .login_scopes import DEFAULT_SCOPE, UnknownScopeError, all_scopes, resolve_scope
    if scope_name == "all":
        return all_scopes()
    try:
        return [resolve_scope(scope_name or DEFAULT_SCOPE)]
    except UnknownScopeError as exc:
        print_error(str(exc))
        sys.exit(1)


@cli.command()
@click.option("--realm", help="Realm to login to")
@click.option("--keycloak-url", help="Keycloak URL")
@click.option(
    "--identifier", default=None,
    help="Email-like identifier (user@org.com) for WebFinger issuer discovery - only used if "
    "ITLC_WEBFINGER_ENABLED is set and --realm/--keycloak-url aren't. Auto-detected from "
    "ITLC_IDENTIFIER or `git config user.email` when not given, so this never needs typing on "
    "a machine that already has git configured.",
)
@click.option("--device", is_flag=True, help="Use device code login (no local browser needed)")
@click.option(
    "--scope", "scope_name", default=None,
    help="What to log into: 'controlplane' (default), 'git' (git push, no PAT), "
    "'packages' (pip install, no PAT), or 'all'.",
)
def login(realm, keycloak_url, identifier, device, scope_name):
    """Interactive login with browser (Azure CLI-style), or device code with --device.

    \b
    Scopes (--scope):
        controlplane   ITL Control Plane API (default)
        git            git push access to git.itlusions.com - no Personal Access Token
        packages       pip install from git.itlusions.com's package registry (no PAT)
        all            log into every scope, one after another

    Each bare name above is shorthand for that resource's default action ("git" means
    "git.push", "packages" means "packages.read") - the dotted resource.action form works too
    and is how a resource with more than one action (none exist yet) would be addressed.
    """
    try:
        # Explicit --realm/--keycloak-url always win. Otherwise, when WebFinger discovery is
        # enabled, try it with whatever identifier we have (given or auto-detected) before
        # falling through to the same hardcoded/env defaults as before - a disabled flag, a
        # missing identifier, or a failed lookup all land here exactly like today.
        discovered = None
        if not realm and not keycloak_url and webfinger.is_enabled():
            identifier = identifier or _auto_identifier()
            if identifier:
                discovered = webfinger.discover_keycloak_url_and_realm(identifier)
                if discovered:
                    print_info(f"WebFinger: discovered issuer for {identifier} -> {discovered[0]}/realms/{discovered[1]}")

        keycloak_url = keycloak_url or (discovered[0] if discovered else None) or os.getenv("KEYCLOAK_URL", "https://sts.itlusions.com")
        realm = realm or (discovered[1] if discovered else None) or os.getenv("KEYCLOAK_REALM", "itlusions")
        scopes = _resolve_scopes(scope_name)

        token_responses = {}
        for name, resource, scope in scopes:
            print_info(f"Logging in: {scope.description}")
            auth_client.login(name, keycloak_url, realm, mode="device" if device else "browser")
            token_responses[resource] = auth_client.access_token(name)
            print_success(f"Logged in: {scope.description}")

        if any(resource == "git" for _, resource, _ in scopes):
            from .git_credential import FORGEJO_HOST
            print_info(
                f'Run once: git config --global credential.https://{FORGEJO_HOST}.helper '
                f'"!itlc git credential"'
            )
        if any(resource == "packages" for _, resource, _ in scopes):
            PACKAGE_HOST = "git.itlusions.com"
            # The pip keyring backend (itlc-packages) lives in itl_controlplane_sdk.auth -
            # itlc already hard-depends on itl-controlplane-sdk[auth], so it's always present,
            # no separate plugin install step needed (this used to check for a now-removed
            # "packages-auth" plugin - see ITL.ControlPlane.CLI.Plugins' own history for why).
            print_info(
                f"pip install from {PACKAGE_HOST} just works now, no --index-url needed "
                "(keyring supplies a fresh short-lived token per install)"
            )
        print_info("Use 'itlc whoami' to see user info")
    except Exception as exc:
        print_error(str(exc))
        sys.exit(1)


@cli.command()
@click.option(
    "--scope", "scope_name", default=None, help="Which login to inspect (default: controlplane)."
)
def whoami(scope_name):
    """Show current user information."""
    try:
        keycloak_url = os.getenv("KEYCLOAK_URL", "https://sts.itlusions.com")
        realm = os.getenv("KEYCLOAK_REALM", "itlusions")
        name, _, _ = _resolve_scopes(scope_name)[0]
        info = auth_client.identity(name)
        if not info:
            print_info(f"Not logged in to '{scope_name or 'controlplane'}'. Run 'itlc login' first.")
            sys.exit(1)
        click.echo(f"\n{Colors.BOLD}User Information:{Colors.END}\n")
        click.echo(f"Username: {info['username']}")
        click.echo(f"Subject:  {info['subject']}")
        click.echo(f"Issuer:   {info['issuer']}")
    except Exception as exc:
        print_error(str(exc))
        sys.exit(1)


@cli.command("list-resources")
@click.option("--output", "-o", type=click.Choice(["json", "table"]), default="table")
def list_resources_cmd(output):
    """List every itlc-login resource with its stable resource_id, az-cli-style - the
    enumeration companion to 'get-token --resource <name-or-uuid>' and 'login --scope <name>'."""
    from itl_controlplane_sdk.auth import REGISTRY
    resources = REGISTRY.list_resources()
    if output == "json":
        click.echo(json.dumps([
            {"name": r.name, "resource_id": r.resource_id, "default_action": r.default_action,
             "actions": list(r.actions)}
            for r in resources
        ], indent=2))
        return
    click.echo(f"{'NAME':<14}{'RESOURCE_ID':<38}{'DEFAULT':<10}ACTIONS")
    for r in resources:
        click.echo(f"{r.name:<14}{r.resource_id:<38}{r.default_action:<10}{', '.join(r.actions)}")


@cli.command()
@click.option(
    "--scope", "scope_name", default=None,
    help="Which login to clear: a name, or 'all' (default: controlplane)."
)
def logout(scope_name):
    """Logout and clear authentication context."""
    try:
        keycloak_url = os.getenv("KEYCLOAK_URL", "https://sts.itlusions.com")
        realm = os.getenv("KEYCLOAK_REALM", "itlusions")
        for name, _, scope in _resolve_scopes(scope_name):
            if auth_client.logout(name):
                print_success(f"Logged out: {scope.description}")
            else:
                print_info(f"Not logged in: {scope.description}")
    except Exception as exc:
        print_error(str(exc))
        sys.exit(1)


# ── realm group ───────────────────────────────────────────────────────────────

@cli.group()
def realm():
    """Manage Keycloak realm/tenant configuration."""


@realm.command("show")
def realm_show():
    """Show the issuer of the current login."""
    name, _, _ = _resolve_scopes(None)[0]
    info = auth_client.identity(name)
    if not info:
        print_info("Not logged in. Run 'itlc login' first.")
        return
    click.echo(f"Issuer: {info['issuer']}")


# ── git group (Forgejo push access via short-lived Keycloak tokens) ────────────
#
# Logging in is unified under `itlc login --scope git` (and `itlc whoami`/`logout --scope
# git`) - this group only holds `credential`, the one subcommand git itself needs to invoke
# automatically as a credential helper.

@cli.group()
def git():
    """Git credential helper for git.itlusions.com - no Personal Access Token.

    \b
    One-time setup:
        itlc login --scope git           Browser login (or --device for headless)
        git config --global credential.https://git.itlusions.com.helper "!itlc git credential"

    After that, `git push`/`git pull` against git.itlusions.com just works - git calls
    this helper itself and gets a fresh short-lived token each time, automatically
    refreshed, never stored as a long-lived credential.
    """


@git.command("credential", context_settings={"ignore_unknown_options": True})
@click.argument("operation")
@click.option("--realm", help="Realm")
@click.option("--keycloak-url", help="Keycloak URL")
def git_credential_cmd(operation, realm, keycloak_url):
    """Git credential-helper protocol implementation - not meant to be run by hand.

    Registered via:
        git config --global credential.https://git.itlusions.com.helper "!itlc git credential"
    """
    from . import git_credential
    keycloak_url = keycloak_url or os.getenv("KEYCLOAK_URL", "https://sts.itlusions.com")
    realm = realm or os.getenv("KEYCLOAK_REALM", "itlusions")
    git_credential.credential_helper(keycloak_url, realm, operation)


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
        setup = KubectlOIDCSetup()
        ok = setup.run_setup(
            cluster_context=cluster_name,
            test_auth=not no_test,
            download_config=not setup.kubeconfig_path.exists(),
            python_only=python_only,
        )
    except Exception as exc:
        print_error(str(exc))
        sys.exit(1)
    if not ok:
        print_error("OIDC configuration failed")
        sys.exit(1)


# ── trust group ───────────────────────────────────────────────────────────────

@cli.group()
def trust():
    """CA-certificate trust discovery via WebFinger - see ITLC_WEBFINGER_ENABLED."""


@trust.command("fetch-ca")
@click.option(
    "--identifier",
    default="itlc@itlusions.nl",
    show_default=True,
    help="Identifier to discover CA certs for - only the domain part matters.",
)
@click.option(
    "--out-dir",
    default=None,
    help="Where to save the fetched .pem files (default: ~/.itl/trust/).",
)
def trust_fetch_ca(identifier, out_dir):
    """Fetch this org's published CA certificate(s) via WebFinger and save them locally.

    \b
    Requires ITLC_WEBFINGER_ENABLED=true (see 'itlc realm show'/docs/authentication/
    WEBFINGER_DISCOVERY.md) - same opt-in flag issuer discovery already uses. Up to three
    certs can come back: "current" (today's actual trust anchor - use this one unless told
    otherwise), "offline-root" and "offline-subroot-chain" (a new chain published ahead of an
    upcoming rotation - informational until that cutover happens, not yet the active trust
    anchor).
    """
    import requests
    from pathlib import Path

    if not webfinger.is_enabled():
        print_error(f"WebFinger discovery is disabled - set {webfinger.ENABLED_ENV}=true first.")
        sys.exit(1)

    certs = webfinger.discover_ca_certs(identifier)
    if not certs:
        print_error(f"No CA certificates discovered for {identifier!r}.")
        sys.exit(1)

    target_dir = Path(out_dir) if out_dir else Path.home() / ".itl" / "trust"
    target_dir.mkdir(parents=True, exist_ok=True)

    for label, href in certs.items():
        try:
            response = requests.get(href, timeout=webfinger.REQUEST_TIMEOUT_SECONDS)
            response.raise_for_status()
        except requests.RequestException as exc:
            print_error(f"{label}: failed to download {href}: {exc}")
            continue
        dest = target_dir / f"{label}.pem"
        dest.write_text(response.text)
        note = " (active trust anchor today)" if label == "current" else " (upcoming, not yet active)"
        print_success(f"{label}{note} -> {dest}")


@trust.command("install-ca")
@click.option(
    "--label",
    default="current",
    show_default=True,
    type=click.Choice(["current", "offline-root", "offline-subroot-chain"]),
    help="Which already-fetched cert to install. Only 'current' (today's actual active trust "
    "anchor) is the default - installing an 'offline-*' one trusts it ahead of its real "
    "cutover, which is a deliberate separate choice, not something that happens automatically "
    "alongside 'current'.",
)
@click.option(
    "--cert-dir",
    default=None,
    help="Directory holding the fetched .pem files (default: ~/.itl/trust/, same as "
    "'itlc trust fetch-ca' writes to).",
)
@click.option("--yes", "-y", is_flag=True, help="Skip the confirmation prompt.")
def trust_install_ca(label, cert_dir, yes):
    """Install an already-fetched CA certificate into this machine's OS trust store.

    \b
    This grants SYSTEM-WIDE trust: anything signed under the installed certificate is trusted
    for TLS on this machine afterward, for every application, not just itlc. Only do this for
    a root you've actually verified - e.g. against https://itlusions.nl/trust-certificates or
    an independently-confirmed fingerprint - never because a WebFinger lookup merely claims it.

    Run 'itlc trust fetch-ca' first if you haven't already; this command only installs a
    cert that's already been downloaded, it never fetches on its own.
    """
    from pathlib import Path

    source_dir = Path(cert_dir) if cert_dir else Path.home() / ".itl" / "trust"
    pem_path = source_dir / f"{label}.pem"
    if not pem_path.is_file():
        print_error(
            f"{pem_path} not found - run 'itlc trust fetch-ca' first "
            f"(add --out-dir {source_dir} if you fetched elsewhere)."
        )
        sys.exit(1)

    anchor_note = "the active trust anchor used for TLS today" if label == "current" else (
        "an UPCOMING root, not yet the active trust anchor - installing it now trusts it ahead "
        "of its real cutover"
    )
    print_info(f"About to install '{label}' ({pem_path}) - {anchor_note}.")
    print_info("This adds it to this machine's SYSTEM-WIDE trust store, for every application.")
    if not yes:
        click.confirm("Continue?", abort=True)

    success, message = webfinger.install_ca_cert(pem_path)
    if not success:
        print_error(message)
        sys.exit(1)
    print_success(message)


# ── Wire core command groups ──────────────────────────────────────────────────

cli.add_command(cluster)
cli.add_command(tenant)
cli.add_command(subscription)
cli.add_command(resourcegroup)
cli.add_command(location)
cli.add_command(managementgroup)


# ── plugins group ───────────────────────────────────────────────────────────
#
# itlc has no built-in knowledge of any specific plugin (arm/policy/seed/anything else) - each
# is an independently-versioned package in https://git.itlusions.com/ITlusions/ITL.ControlPlane.CLI.Plugins,
# discovered purely via the "itlc.plugins" entry point once installed. See plugin_manager.py.

@cli.group()
def plugins():
    """Manage itlc plugins (arm, policy, seed, ...) - see the ITL.ControlPlane.CLI.Plugins repo."""


@plugins.command("list")
def plugins_list():
    """List plugins currently loaded (installed and importable)."""
    loaded = plugin_manager.list_loaded()
    if not loaded:
        print_info("No plugins installed. Run 'itlc plugins available' to see what's offered.")
        return
    click.echo(f"\n{Colors.BOLD}Loaded plugins:{Colors.END}\n")
    for name, entry_point in sorted(loaded):
        click.echo(f"{name:<15} {entry_point}")


@plugins.command("available")
@click.option(
    "--index", default=None, help="Plugin index: git URL or local directory with metadata.json"
)
def plugins_available(index):
    """List plugins in the index, with install status."""
    try:
        plugin_index = index or plugin_manager.default_index()
        for name, version, installed, description in plugin_manager.list_available(plugin_index):
            status = f"{Colors.GREEN}installed{Colors.END}" if installed else "not installed"
            click.echo(f"{name} {version} ({status}): {description}")
    except Exception as exc:
        print_error(str(exc))
        sys.exit(1)


@plugins.command("install")
@click.argument("name")
@click.option("--source", type=click.Choice(["git", "registry"]), default="git")
@click.option(
    "--index", default=None, help="Plugin index: git URL or local directory with metadata.json"
)
@click.option("--ref", default="main", help="git ref, for --source git")
@click.option(
    "--registry-url", default=lambda: os.environ.get(plugin_manager.REGISTRY_ENV),
    help="Package index URL, for --source registry"
)
def plugins_install(name, source, index, ref, registry_url):
    """Install a plugin by name, from the index's git repo or a package registry."""
    sources = {
        "git": plugin_manager.GitSource(ref),
        "registry": plugin_manager.RegistrySource(registry_url),
    }
    try:
        code = plugin_manager.install(
            index or plugin_manager.default_index(), name, sources[source], source
        )
    except Exception as exc:
        print_error(str(exc))
        sys.exit(1)
    if code != 0:
        sys.exit(code)
    print_success(
        f"Installed '{name}' - run 'itlc plugins list' to confirm, 'itlc {name} --help' to use it"
    )


# ── Load installed plugins into the CLI ──────────────────────────────────────

plugin_manager.load_installed_plugins(cli)


if __name__ == "__main__":
    cli()
