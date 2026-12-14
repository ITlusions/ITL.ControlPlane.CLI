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
from itl_controlplane_sdk.auth import client as auth_client

from . import __version__, plugin_manager, webfinger
from .cluster_commands import cluster
from .controlplane_client import INSECURE_LOCAL_ENV
from .core_commands import location, managementgroup, resourcegroup, subscription, tenant
from .credential_input import (
    client_secret_file_option,
    client_secret_stdin_option,
    read_client_secret,
    read_stdin_token,
    token_stdin_option,
)
from .exit_codes import EXIT_CODE_HELP, EXIT_FAILURE, EXIT_NETWORK, EXIT_NOT_FOUND, EXIT_USAGE
from .keycloak_client import KeycloakClient
from .login_scopes import command_help as _login_command_help
from .ui import Colors, fail, paint, print_error, print_info, print_success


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


def print_banner() -> None:
    click.echo(paint(Colors.CYAN, ASCII_BANNER.format(version=__version__)))


# ── Root group ────────────────────────────────────────────────────────────────

@click.group(invoke_without_command=True, epilog=EXIT_CODE_HELP)
@click.option(
    "--insecure-local",
    is_flag=True,
    help="Allow an http:// API URL, but only for a loopback host (localhost, 127.0.0.1, ::1). "
    "For local development only.",
)
@click.pass_context
@click.version_option(version=__version__, prog_name="itlc")
def cli(ctx: click.Context, insecure_local: bool) -> None:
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
    Environment Variables (non-secret settings only):
        KEYCLOAK_URL              Keycloak server URL
        KEYCLOAK_REALM            Keycloak realm
        KEYCLOAK_CLIENT_ID        Service account client ID
        CONTROLPLANE_API_URL      API Gateway URL

    \b
    Secrets are never read from arguments or environment variables. Access tokens come from
    'itlc login'; client secrets come from --client-secret-stdin, --client-secret-file, or a
    hidden prompt in a terminal.
    """
    if insecure_local:
        os.environ[INSECURE_LOCAL_ENV] = "1"
    if ctx.invoked_subcommand is None:
        print_banner()
        click.echo(ctx.get_help())


# ── Auth commands ─────────────────────────────────────────────────────────────

@cli.command("get-token")
@click.option("--client-id", help="Service account client ID")
@client_secret_stdin_option
@client_secret_file_option
@click.option(
    "--resource", "resource_name",
    help="az-cli-style: pull a token from an already-logged-in 'itlc login --scope <resource>' "
    "session, by resource name ('packages.write') or its stable resource_id UUID - no "
    "client secret needed. Cannot be combined with --client-id or the client-secret options.",
)
@click.option("--output", "-o", type=click.Choice(["json", "token", "table"]), default="token")
@click.option("--realm", help="Keycloak realm")
@click.option("--keycloak-url", help="Keycloak URL")
def get_token(client_id, client_secret_stdin, client_secret_file, resource_name, output, realm,
              keycloak_url):
    """Get access token for a service account, or (--resource) from an existing login session."""
    if resource_name:
        if client_id or client_secret_stdin or client_secret_file:
            print_error("--resource cannot be combined with --client-id or the client-secret "
                        "options - they're two different ways of calling this command.")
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
            # Partial token values are not printed: a token fragment is still a credential.
            print_success(f"Token for '{resolved_name}' (from existing session)")
            click.echo("Use --output token or --output json to get the value.")
        return

    try:
        client = KeycloakClient(keycloak_url, realm)
        client_id = client_id or os.getenv("KEYCLOAK_CLIENT_ID")
        client_secret = read_client_secret(client_secret_stdin, client_secret_file)
        if not client_secret:
            creds = client.get_credentials_from_env()
            if creds:
                client_id = client_id or creds["client_id"]
                client_secret = creds["client_secret"]
        if not client_id or not client_secret:
            print_error("No client credentials provided")
            print_info("Pass --client-id and one of --client-secret-stdin, --client-secret-file, "
                        "or run in a terminal to be prompted for the secret.")
            sys.exit(1)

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
            click.echo("Use --output token or --output json to get the value.")
    except Exception as exc:
        print_error(str(exc))
        sys.exit(1)


@cli.command()
@token_stdin_option
@click.option("--decode", is_flag=True, help="Decode the JWT header and payload (unverified)")
def inspect(token_stdin, decode):
    """Inspect a JWT token piped on stdin (--token-stdin).

    --decode does not verify the signature; its output is labelled unverified. Use
    'itlc introspect' to ask Keycloak whether a token is active.
    """
    try:
        token = read_stdin_token(token_stdin)
        if decode:
            parts = token.split(".")
            if len(parts) != 3:
                print_error("Invalid JWT token format")
                sys.exit(1)
            header = json.loads(base64.urlsafe_b64decode(parts[0] + "=="))
            payload = json.loads(base64.urlsafe_b64decode(parts[1] + "=="))
            print_info("UNVERIFIED: decoded only; the signature was not checked.")
            click.echo(f"\n{Colors.BOLD}JWT Header (unverified):{Colors.END}")
            click.echo(json.dumps(header, indent=2))
            click.echo(f"\n{Colors.BOLD}JWT Payload (unverified):{Colors.END}")
            click.echo(json.dumps(payload, indent=2))
            if "exp" in payload:
                exp_time = datetime.fromtimestamp(payload["exp"])
                now = datetime.now()
                if exp_time > now:
                    print_success(f"\nToken expires in (unverified claim): {exp_time - now}")
                else:
                    print_error(f"\nToken expired (unverified claim): {exp_time}")
        else:
            click.echo(f"Token length: {len(token)} characters")
            click.echo(f"Token prefix: {token[:20]}...")
    except Exception as exc:
        print_error(str(exc))
        sys.exit(1)


@cli.command()
@token_stdin_option
@click.option("--client-id", help="Client ID for introspection")
@client_secret_stdin_option
@client_secret_file_option
@click.option("--realm", help="Keycloak realm")
@click.option("--keycloak-url", help="Keycloak URL")
def introspect(
    token_stdin, client_id, client_secret_stdin, client_secret_file, realm, keycloak_url
):
    """Introspect a token using Keycloak's introspection endpoint.

    The token is piped on stdin (--token-stdin) so it stays out of the process argument list.
    Stdin cannot carry both the token and the secret: use --client-secret-file or the prompt
    for the secret.
    """
    try:
        if token_stdin and client_secret_stdin:
            raise click.UsageError(
                "--token-stdin and --client-secret-stdin both read stdin; "
                "use --client-secret-file or the prompt for the secret."
            )
        token = read_stdin_token(token_stdin)
        client = KeycloakClient(keycloak_url, realm)
        client_id = client_id or os.getenv("KEYCLOAK_CLIENT_ID")
        client_secret = read_client_secret(client_secret_stdin, client_secret_file)
        if not client_secret:
            creds = client.get_credentials_from_env()
            if creds:
                client_id = client_id or creds["client_id"]
                client_secret = creds["client_secret"]
        if not client_id or not client_secret:
            print_error("Client ID and client secret required")
            print_info("Pass --client-id and one of --client-secret-stdin, --client-secret-file, "
                        "or run in a terminal to be prompted for the secret.")
            sys.exit(1)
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
    click.echo("Client Secret:  not stored (supply with --client-secret-stdin, "
               "--client-secret-file, or a prompt)")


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


@cli.command(help=_login_command_help())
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
    help="What to log into - see --help for the full, always-current list of resources, or "
    "'all' to log into every one of them.",
)
def login(realm, keycloak_url, identifier, device, scope_name):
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
                    issuer = f"{discovered[0]}/realms/{discovered[1]}"
                    print_info(f"WebFinger: discovered issuer for {identifier} -> {issuer}")

        keycloak_url = (
            keycloak_url
            or (discovered[0] if discovered else None)
            or os.getenv("KEYCLOAK_URL", "https://sts.itlusions.com")
        )
        realm = (
            realm
            or (discovered[1] if discovered else None)
            or os.getenv("KEYCLOAK_REALM", "itlusions")
        )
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
        name, _, _ = _resolve_scopes(scope_name)[0]
        info = auth_client.identity(name)
        if not info:
            target = scope_name or "controlplane"
            print_info(f"Not logged in to '{target}'. Run 'itlc login' first.")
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
@click.option(
    "--cluster-config-sha256",
    default=None,
    help="Published SHA256 of the cluster config. Required to apply a downloaded cluster config; "
    "without it the embedded fallback config is used.",
)
@click.option(
    "--allow-sudo",
    is_flag=True,
    help="Allow sudo to install kubectl into /usr/local/bin when no user-writable directory "
    "is on PATH. Off by default.",
)
def configure_oidc(python_only, cluster_name, server, no_test, cluster_config_sha256, allow_sudo):
    """Setup OIDC authentication contexts for kubectl."""
    try:
        from .kubectl_oidc_setup import KubectlOIDCSetup
        setup = KubectlOIDCSetup()
        ok = setup.run_setup(
            cluster_context=cluster_name,
            test_auth=not no_test,
            download_config=not setup.kubeconfig_path.exists(),
            python_only=python_only,
            cluster_config_sha256=cluster_config_sha256,
            allow_sudo=allow_sudo,
        )
    except Exception as exc:
        fail(str(exc), EXIT_FAILURE)
    if not ok:
        fail("OIDC configuration failed", EXIT_FAILURE)


# ── trust group ───────────────────────────────────────────────────────────────

@cli.group()
def trust():
    """CA-certificate trust discovery via WebFinger - see ITLC_WEBFINGER_ENABLED."""


TRUST_CA_LABELS = ("current", "offline-root", "offline-subroot-chain")


def _trust_record_path(pem_path):
    """Sidecar JSON next to a fetched <label>.pem: source URL, SHA256 fingerprint, and how the
    fingerprint was verified. install-ca only trusts a .pem that has a record marked verified."""
    return pem_path.with_suffix(".trust.json")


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
@click.option(
    "--expect-sha256",
    "expect_sha256",
    multiple=True,
    metavar="LABEL=FINGERPRINT",
    help="Expected SHA256 fingerprint of one certificate, e.g. current=AB:CD:... (repeatable). "
    "A certificate whose fingerprint matches is saved as verified without a prompt; a mismatch "
    "is never saved.",
)
@click.option(
    "--allow-host",
    "allow_hosts",
    multiple=True,
    metavar="HOST",
    help="Extra host the certificate links may point to, besides the identifier's own domain "
    "and its subdomains (repeatable). Also read from ITLC_WEBFINGER_ALLOWED_HOSTS.",
)
@click.option(
    "--yes",
    "-y",
    is_flag=True,
    help="Skip the prompt. Only valid with --expect-sha256: a certificate without a pinned "
    "fingerprint is then not saved. Alone, --yes is refused.",
)
def trust_fetch_ca(identifier, out_dir, expect_sha256, allow_hosts, yes):
    """Fetch this org's published CA certificate(s) via WebFinger and save them locally.

    \b
    Requires ITLC_WEBFINGER_ENABLED=true (see 'itlc realm show'/docs/authentication/
    WEBFINGER_DISCOVERY.md) - same opt-in flag issuer discovery already uses. Up to three
    certs can come back: "current" (today's actual trust anchor - use this one unless told
    otherwise), "offline-root" and "offline-subroot-chain" (a new chain published ahead of an
    upcoming rotation - informational until that cutover happens, not yet the active trust
    anchor).

    \b
    Certificate links must be https and must point to the identifier's own domain (or an
    --allow-host). Each certificate is saved as verified only if it matches --expect-sha256
    for its label, or you confirm its fingerprint at the prompt. --yes alone never verifies
    anything. Unverified certificates are not saved, so 'itlc trust install-ca' cannot
    install them.

    \b
    Exit codes: 0 saved, 2 usage (--yes without a pinned fingerprint, or discovery disabled),
    3 no certificate published, 5 network error, 1 other refusal or mismatch.
    """
    import json
    from datetime import datetime, timezone
    from pathlib import Path

    import requests

    from .integrity import (
        IntegrityError,
        format_fingerprint,
        normalize_sha256,
        pem_certificate_sha256,
        require_https,
    )

    if not webfinger.is_enabled():
        fail(f"WebFinger discovery is disabled - set {webfinger.ENABLED_ENV}=true first.",
             EXIT_USAGE)

    expected_by_label = {}
    for item in expect_sha256:
        label, sep, digest = item.partition("=")
        label = label.strip()
        if not sep or label not in TRUST_CA_LABELS:
            fail(f"--expect-sha256 must be LABEL=FINGERPRINT with LABEL one of "
                 f"{', '.join(TRUST_CA_LABELS)}; got {item!r}.", EXIT_USAGE)
        try:
            expected_by_label[label] = normalize_sha256(digest)
        except IntegrityError as exc:
            fail(f"--expect-sha256 {label}: {exc}", EXIT_USAGE)

    if yes and not expected_by_label:
        fail("--yes needs --expect-sha256 LABEL=FINGERPRINT. Without a pinned fingerprint "
             "nothing is marked verified.", EXIT_USAGE)

    certs = webfinger.discover_ca_certs(identifier, list(allow_hosts) or None)
    if not certs:
        fail(f"No CA certificates discovered for {identifier!r}.", EXIT_NOT_FOUND)

    target_dir = Path(out_dir) if out_dir else Path.home() / ".itl" / "trust"
    target_dir.mkdir(parents=True, exist_ok=True)

    saved = 0
    failed = 0
    network_failed = False
    for label in expected_by_label:
        if label not in certs:
            print_error(f"{label}: pinned with --expect-sha256 but not published for "
                        f"{identifier!r} - not saved.")
            failed += 1
    for label, href in certs.items():
        try:
            require_https(href)
        except IntegrityError as exc:
            print_error(f"{label}: {exc} - not saved.")
            failed += 1
            continue
        try:
            response = requests.get(href, timeout=webfinger.REQUEST_TIMEOUT_SECONDS)
            response.raise_for_status()
            require_https(response.url)
            fingerprint = pem_certificate_sha256(response.text)
        except (requests.RequestException, IntegrityError) as exc:
            print_error(f"{label}: failed to fetch a valid certificate from {href}: {exc}")
            failed += 1
            network_failed = network_failed or isinstance(exc, requests.RequestException)
            continue

        print_info(f"{label}: SHA256 fingerprint {format_fingerprint(fingerprint)}")
        expected = expected_by_label.get(label)
        if expected is not None:
            if expected != fingerprint:
                print_error(
                    f"{label}: fingerprint does not match --expect-sha256 "
                    f"({format_fingerprint(expected)}) - not saved."
                )
                failed += 1
                continue
            verified_by = "expected-fingerprint"
        else:
            if yes:
                # --yes never verifies on its own: an unpinned label is skipped, not trusted.
                print_info(f"{label}: no --expect-sha256 for it - not saved.")
                continue
            accepted = click.confirm(
                f"Trust {label} with fingerprint {format_fingerprint(fingerprint)}?",
                default=False,
            )
            if not accepted:
                print_info(f"{label}: not confirmed - not saved.")
                continue
            verified_by = "user-confirmed"

        pem_path = target_dir / f"{label}.pem"
        pem_path.write_text(response.text)
        record = {
            "label": label,
            "source_url": href,
            "sha256": fingerprint,
            "verified": True,
            "verified_by": verified_by,
            "fetched_at": datetime.now(timezone.utc).isoformat(),
        }
        _trust_record_path(pem_path).write_text(json.dumps(record, indent=2) + "\n")
        note = (
            " (active trust anchor today)" if label == "current" else " (upcoming, not yet active)"
        )
        print_success(f"{label}{note} -> {pem_path} [verified: {verified_by}]")
        saved += 1

    if saved == 0 or failed:
        code = EXIT_NETWORK if network_failed else EXIT_FAILURE
        if not saved:
            fail("No CA certificate was saved as verified.", code)
        fail(f"{failed} certificate(s) were not saved.", code)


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
    import json
    from pathlib import Path

    from .integrity import IntegrityError, format_fingerprint, pem_certificate_sha256

    source_dir = Path(cert_dir) if cert_dir else Path.home() / ".itl" / "trust"
    pem_path = source_dir / f"{label}.pem"
    if not pem_path.is_file():
        fail(
            f"{pem_path} not found - run 'itlc trust fetch-ca' first "
            f"(add --out-dir {source_dir} if you fetched elsewhere).",
            EXIT_NOT_FOUND,
        )

    # Refuse anything not fetched with a verified fingerprint, and anything changed since.
    record_path = _trust_record_path(pem_path)
    try:
        record = json.loads(record_path.read_text())
    except (OSError, ValueError):
        fail(
            f"No verified fetch record for {pem_path} - refusing to install. Run "
            "'itlc trust fetch-ca' and confirm the fingerprint (or pass --expect-sha256).",
        )
    if record.get("verified") is not True or not record.get("sha256"):
        fail(f"{pem_path} was not verified at fetch time - refusing to install.")
    try:
        actual = pem_certificate_sha256(pem_path.read_text())
    except (OSError, IntegrityError) as exc:
        fail(f"{pem_path} is not a readable certificate: {exc}")
    if actual != record["sha256"]:
        fail(
            f"{pem_path} does not match its verified fingerprint (file changed after fetch?) - "
            "refusing to install. Run 'itlc trust fetch-ca' again."
        )

    anchor_note = "the active trust anchor used for TLS today" if label == "current" else (
        "an UPCOMING root, not yet the active trust anchor - installing it now trusts it ahead "
        "of its real cutover"
    )
    print_info(f"About to install '{label}' ({pem_path}) - {anchor_note}.")
    print_info(f"SHA256 fingerprint: {format_fingerprint(actual)} "
               f"(verified: {record.get('verified_by', 'unknown')})")
    print_info("This adds it to this machine's SYSTEM-WIDE trust store, for every application.")
    if not yes:
        click.confirm("Continue?", abort=True)

    success, message = webfinger.install_ca_cert(pem_path)
    if not success:
        fail(message)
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
    click.echo(f"\n{paint(Colors.BOLD, 'Loaded plugins:')}\n")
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
            status = paint(Colors.GREEN, "installed") if installed else "not installed"
            click.echo(f"{name} {version} ({status}): {description}")
    except Exception as exc:
        print_error(str(exc))
        sys.exit(1)


@plugins.command("install")
@click.argument("name")
@click.option(
    "--source", type=click.Choice(["git", "release", "registry"]), default="git",
    help="git: source tree at --ref. release: wheel from a GitHub release at --ref (a tag). "
    "registry: package from a PyPI-compatible index (--registry-url).",
)
@click.option(
    "--index", default=None, help="Plugin index: git URL or local directory with metadata.json"
)
@click.option(
    "--ref", default=None,
    help="Pinned ref: a release tag (v1.2.3) for --source git or release; a full commit SHA "
    "is also accepted for git. Required for both, branch names are refused.",
)
@click.option(
    "--registry-url", default=lambda: os.environ.get(plugin_manager.REGISTRY_ENV),
    help="Package index URL, for --source registry"
)
def plugins_install(name, source, index, ref, registry_url):
    """Install a plugin by name, from the index's git repo, a GitHub release, or a registry."""
    if source in ("git", "release") and not ref:
        fail(f"--ref is required for --source {source}: pass a release tag such as v1.2.3"
             + (" or a full commit SHA." if source == "git" else "."), EXIT_USAGE)
    sources = {
        "git": lambda: plugin_manager.GitSource(ref),
        "release": lambda: plugin_manager.ReleaseSource(ref),
        "registry": lambda: plugin_manager.RegistrySource(registry_url),
    }
    try:
        code = plugin_manager.install(
            index or plugin_manager.default_index(), name, sources[source](), source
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
