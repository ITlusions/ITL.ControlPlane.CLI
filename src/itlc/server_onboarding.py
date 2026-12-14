#!/usr/bin/env python3
"""
Server Onboarding Module for ITL CLI

Handles automatic cluster registration and server setup with ITL STS platform.

The setup token is never placed on a command line and is never printed. It is handed to kubectl
through a temporary kubeconfig (mode 600, in a private temp dir, removed after use), or it is read
from a file or stdin by the `python -m itlc.server_onboarding apply` entry point.
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator, Optional

import requests

SETUP_MANIFEST_URL = "https://auth.itlusions.com/setup"
SETUP_KUBECONFIG_USER = "itl-setup-token"


class ServerOnboardingClient:
    """Client for server onboarding operations"""

    def __init__(self, api_url: str = "https://auth.itlusions.com", token: Optional[str] = None):
        """Initialize server onboarding client"""
        self.api_url = api_url
        self.token = token
        self.session = requests.Session()
        if token:
            self.session.headers.update({'Authorization': f'Bearer {token}'})

    def generate_setup_token(
        self, cluster_name: str, environment: str = 'development'
    ) -> Optional[str]:
        """Generate a setup token for cluster registration"""
        try:
            response = self.session.post(
                f"{self.api_url}/api/server-setup/generate-token",
                json={
                    "cluster_name": cluster_name,
                    "environment": environment
                },
                timeout=10
            )

            if response.status_code == 200:
                data = response.json()
                return data.get('token')
            else:
                return None
        except Exception:
            return None

    def validate_setup_token(self, token: str) -> bool:
        """Validate a setup token"""
        try:
            response = self.session.post(
                f"{self.api_url}/api/server-setup/validate-token",
                json={"token": token},
                timeout=10
            )
            return response.status_code == 200
        except Exception:
            return False

    def register_cluster(
        self, cluster_name: str, token: str, environment: str = 'development'
    ) -> bool:
        """Register cluster with setup token"""
        try:
            response = self.session.post(
                f"{self.api_url}/api/server-setup/register",
                json={
                    "cluster_name": cluster_name,
                    "token": token,
                    "environment": environment
                },
                timeout=30
            )
            return response.status_code in [200, 201]
        except Exception:
            return False


def check_kubectl_installed() -> bool:
    """Check if kubectl is installed"""
    try:
        result = subprocess.run(
            ['kubectl', 'version', '--client'],
            capture_output=True,
            timeout=5
        )
        return result.returncode == 0
    except Exception:
        return False


def write_private_file(path: Path, content: str) -> None:
    """Write `content` to `path` created with mode 600 (no window where it is world-readable)."""
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(content)


@contextmanager
def _token_kubeconfig(token: str, context: Optional[str] = None) -> Iterator[Path]:
    """Yield the path of a temporary kubeconfig that authenticates with `token`.

    The cluster and context come from the current kubeconfig (`kubectl config view --minify
    --raw`, no secrets on argv). Only the cluster entry is kept; the user entry is replaced by the
    setup token. The file is mode 600 in a private temp dir, and both are removed on exit.
    """
    view_command = ['kubectl', 'config', 'view', '--minify', '--raw', '-o', 'json']
    if context:
        view_command.append(f'--context={context}')
    view = subprocess.run(view_command, capture_output=True, text=True, timeout=30)
    if view.returncode != 0:
        raise RuntimeError("could not read the current kubeconfig context")
    current = json.loads(view.stdout or "{}")
    clusters = current.get("clusters") or []
    contexts = current.get("contexts") or []
    if not clusters or not contexts:
        raise RuntimeError("no cluster found in the current kubeconfig context")

    context_name = contexts[0].get("name", "itl-setup")
    config = {
        "apiVersion": "v1",
        "kind": "Config",
        "clusters": clusters,
        "users": [{"name": SETUP_KUBECONFIG_USER, "user": {"token": token}}],
        "contexts": [{
            "name": context_name,
            "context": {"cluster": contexts[0]["context"]["cluster"],
                        "user": SETUP_KUBECONFIG_USER},
        }],
        "current-context": context_name,
    }

    temp_dir = Path(tempfile.mkdtemp(prefix="itl-setup-"))
    try:
        kubeconfig = temp_dir / "kubeconfig"
        # kubectl reads JSON kubeconfigs, so no YAML writer is needed.
        write_private_file(kubeconfig, json.dumps(config))
        yield kubeconfig
    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)


def apply_cluster_setup(token: str, context: Optional[str] = None) -> bool:
    """Apply cluster setup using kubectl. The token never appears on the kubectl command line."""
    if not token:
        return False
    try:
        with _token_kubeconfig(token, context) as kubeconfig:
            result = subprocess.run(
                ['kubectl', f'--kubeconfig={kubeconfig}', 'apply', '-f', SETUP_MANIFEST_URL],
                capture_output=True,
                text=True,
                timeout=60
            )
        return result.returncode == 0
    except Exception:
        return False


def apply_cluster_setup_from_file(token_file: Path, context: Optional[str] = None) -> bool:
    """Read the setup token from `token_file` and apply the cluster setup."""
    token = Path(token_file).read_text(encoding="utf-8").strip()
    return apply_cluster_setup(token, context)


def _apply_command(token_file_hint: str, cluster_name: str) -> str:
    """The command the operator runs on the machine that holds the token file."""
    return (
        f"python -m itlc.server_onboarding apply --token-file {token_file_hint} "
        f"--context {cluster_name}"
    )


def display_setup_instructions(location: str, token_file: Path, cluster_name: str) -> None:
    """Display setup instructions based on execution location.

    The token itself is never printed. The instructions point at the token file (mode 600) and
    the command reads the token from that file.
    """
    token_file_str = str(token_file)
    if location == 'local':
        click_echo("Run this command on your local machine:")
        click_echo(f"  {_apply_command(token_file_str, cluster_name)}\n")
        click_echo("The setup token is read from the file and is not shown here.\n")

    elif location == 'remote':
        click_echo("Run these commands on your remote server setup:")
        click_echo("  1. scp ~/.kube/config user@remote-server:~/kubeconfig")
        click_echo(f"  2. scp {token_file_str} user@remote-server:~/itl-setup-token")
        click_echo("  3. ssh user@remote-server")
        click_echo("  4. chmod 600 ~/itl-setup-token")
        click_echo(
            "  5. KUBECONFIG=~/kubeconfig "
            f"{_apply_command('~/itl-setup-token', cluster_name)}"
        )
        click_echo("  6. rm ~/itl-setup-token\n")

    elif location == 'terraform':
        click_echo("Add this to your Terraform configuration. Do not put the token itself in the "
                   "configuration or in its state; the command reads it from the token file:")
        tf_code = f'''
resource "null_resource" "itl_setup" {{
  provisioner "local-exec" {{
    command = "{_apply_command(token_file_str, cluster_name)}"
  }}
  depends_on = [kubernetes_cluster.my_cluster]
}}
'''
        click_echo(tf_code)


def save_token_locally(token: str, cluster_name: str) -> Path:
    """Save token to a local file (mode 600) for the setup commands to read"""
    config_dir = Path.home() / '.itl' / 'onboarding'
    config_dir.mkdir(parents=True, exist_ok=True)

    token_file = config_dir / f'{cluster_name}.token'
    write_private_file(token_file, token)

    return token_file


def click_echo(msg: str) -> None:
    """Echo message (compatible with click when available)"""
    try:
        import click
        click.echo(msg)
    except ImportError:
        print(msg)


def _read_token(args: argparse.Namespace) -> str:
    if args.token_stdin:
        return sys.stdin.read().strip()
    return Path(args.token_file).read_text(encoding="utf-8").strip()


def main(argv: Optional[list] = None) -> int:
    """Entry point: `python -m itlc.server_onboarding apply --token-file PATH [--context NAME]`."""
    parser = argparse.ArgumentParser(prog="python -m itlc.server_onboarding")
    commands = parser.add_subparsers(dest="command", required=True)
    apply_parser = commands.add_parser("apply", help="apply the cluster setup manifest")
    source = apply_parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--token-file", help="file containing the setup token")
    source.add_argument("--token-stdin", action="store_true", help="read the token from stdin")
    apply_parser.add_argument("--context", default=None, help="kubeconfig context to use")
    args = parser.parse_args(argv)

    token = _read_token(args)
    if not token:
        click_echo("No setup token provided.")
        return 1
    ok = apply_cluster_setup(token, args.context)
    click_echo("Cluster setup applied." if ok else "Cluster setup failed.")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
