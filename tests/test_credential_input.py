"""Credentials reach itlc through stdin, a file, the login session, or a hidden prompt.

Nothing here touches a real keyring (see conftest.py), a real Keycloak, or a real API gateway.
"""

import base64
import json

import click
from click.testing import CliRunner
from itl_controlplane_sdk.auth import client as auth_client

from itlc import __main__ as cli_main
from itlc import credential_input
from itlc.controlplane_client import ControlPlaneClient
from itlc.keycloak_client import KeycloakClient

SECRET = "s3cret-value-never-echo"
ACCESS_TOKEN = "eyJhbGciOi.session.token"


@click.command()
@credential_input.controlplane_token_option
def _probe_token(token):
    click.echo(f"GOT_TOKEN={token}")


@click.command()
@credential_input.client_secret_stdin_option
@credential_input.client_secret_file_option
def _probe_secret(client_secret_stdin, client_secret_file):
    secret = credential_input.read_client_secret(client_secret_stdin, client_secret_file)
    click.echo(f"GOT_SECRET={secret}")


def _walk(command):
    yield command
    for sub in getattr(command, "commands", {}).values():
        yield from _walk(sub)


# ── Control Plane token ──────────────────────────────────────────────────────

def test_token_comes_from_login_session_by_default(monkeypatch):
    monkeypatch.setattr(auth_client, "access_token", lambda scope: ACCESS_TOKEN)
    result = CliRunner().invoke(_probe_token, [])
    assert result.exit_code == 0
    assert f"GOT_TOKEN={ACCESS_TOKEN}" in result.output


def test_token_stdin_supplies_token(monkeypatch):
    monkeypatch.setattr(auth_client, "access_token", lambda scope: ACCESS_TOKEN)
    result = CliRunner().invoke(_probe_token, ["--token-stdin"], input="scripted.token\n")
    assert result.exit_code == 0
    assert "GOT_TOKEN=scripted.token" in result.output
    assert ACCESS_TOKEN not in result.output


def test_missing_session_fails_with_guidance_and_no_token(monkeypatch):
    monkeypatch.setattr(auth_client, "access_token", lambda scope: None)
    result = CliRunner().invoke(_probe_token, [])
    assert result.exit_code == 1
    assert "itlc login" in result.output
    assert "--token-stdin" in result.output


def test_empty_token_stdin_is_rejected():
    result = CliRunner().invoke(_probe_token, ["--token-stdin"], input="   \n")
    assert result.exit_code != 0
    assert "Nothing was received on stdin" in result.output


def test_token_argument_flag_is_rejected():
    result = CliRunner().invoke(_probe_token, ["--token", "argv-token"])
    assert result.exit_code == 2
    assert "No such option" in result.output


def test_no_command_takes_a_token_or_secret_from_argv_or_environment():
    """Negative check across the whole CLI tree: no --token, --client-secret or secret envvars."""
    offenders = []
    for command in _walk(cli_main.cli):
        for param in command.params:
            if not isinstance(param, click.Option):
                continue
            if "--token" in param.opts or "--client-secret" in param.opts:
                offenders.append(f"{command.name}: {param.opts}")
            envvar = str(param.envvar or "").upper()
            if "TOKEN" in envvar or "SECRET" in envvar:
                offenders.append(f"{command.name}: envvar {param.envvar}")
    assert offenders == []


def test_token_stdin_is_offered_on_resource_commands():
    tenant_list = cli_main.cli.commands["tenant"].commands["list"]
    assert any("--token-stdin" in p.opts for p in tenant_list.params)


def test_controlplane_client_ignores_token_environment_variable(monkeypatch):
    monkeypatch.setenv("CONTROLPLANE_TOKEN", "env-token-must-be-ignored")
    client = ControlPlaneClient(base_url="https://gateway.invalid")
    assert client.access_token is None
    assert "Authorization" not in client.headers


# ── Client secret sources ────────────────────────────────────────────────────

def test_client_secret_from_stdin():
    result = CliRunner().invoke(_probe_secret, ["--client-secret-stdin"], input=f"{SECRET}\n")
    assert result.exit_code == 0
    assert f"GOT_SECRET={SECRET}" in result.output


def test_client_secret_from_file(tmp_path):
    secret_file = tmp_path / "secret.txt"
    secret_file.write_text(f"  {SECRET}  \n", encoding="utf-8")
    result = CliRunner().invoke(_probe_secret, ["--client-secret-file", str(secret_file)])
    assert result.exit_code == 0
    assert f"GOT_SECRET={SECRET}" in result.output


def test_client_secret_file_missing_reports_path_only(tmp_path):
    missing = tmp_path / "absent.txt"
    result = CliRunner().invoke(_probe_secret, ["--client-secret-file", str(missing)])
    assert result.exit_code == 2
    assert "absent.txt" in result.output
    assert SECRET not in result.output


def test_client_secret_file_empty_is_rejected(tmp_path):
    empty = tmp_path / "empty.txt"
    empty.write_text("\n", encoding="utf-8")
    result = CliRunner().invoke(_probe_secret, ["--client-secret-file", str(empty)])
    assert result.exit_code == 2
    assert "empty" in result.output


def test_stdin_and_file_together_are_rejected(tmp_path):
    secret_file = tmp_path / "secret.txt"
    secret_file.write_text(SECRET, encoding="utf-8")
    result = CliRunner().invoke(
        _probe_secret,
        ["--client-secret-stdin", "--client-secret-file", str(secret_file)],
        input=SECRET,
    )
    assert result.exit_code == 2
    assert "Use only one of" in result.output


def test_client_secret_prompt_is_hidden_when_stdin_is_a_terminal(monkeypatch):
    asked = {}

    def fake_prompt(text, **kwargs):
        asked.update(kwargs, text=text)
        return SECRET

    monkeypatch.setattr(credential_input, "_stdin_is_terminal", lambda: True)
    monkeypatch.setattr(credential_input.click, "prompt", fake_prompt)
    assert credential_input.read_client_secret(False, None) == SECRET
    assert asked.get("hide_input") is True


def test_no_secret_source_without_terminal_returns_none(monkeypatch):
    monkeypatch.setattr(credential_input, "_stdin_is_terminal", lambda: False)
    assert credential_input.read_client_secret(False, None) is None


def test_client_secret_argument_is_rejected():
    result = CliRunner().invoke(_probe_secret, ["--client-secret", SECRET])
    assert result.exit_code == 2
    assert "No such option" in result.output


def test_get_token_rejects_client_secret_argument():
    result = CliRunner().invoke(
        cli_main.cli, ["get-token", "--client-id", "svc", "--client-secret", SECRET]
    )
    assert result.exit_code == 2
    assert "No such option" in result.output
    assert SECRET not in result.output


def test_introspect_rejects_client_secret_argument():
    result = CliRunner().invoke(
        cli_main.cli, ["introspect", "a.b.c", "--client-id", "svc", "--client-secret", SECRET]
    )
    assert result.exit_code == 2
    assert SECRET not in result.output


def test_get_token_uses_stdin_secret_and_never_prints_it(monkeypatch):
    seen = {}

    def fake_get_access_token(self, client_id, client_secret):
        seen["client_id"] = client_id
        seen["client_secret"] = client_secret
        return {"access_token": ACCESS_TOKEN, "expires_in": 300}

    monkeypatch.setattr(KeycloakClient, "get_access_token", fake_get_access_token)
    monkeypatch.setattr(KeycloakClient, "get_credentials_from_env", lambda self: None)
    result = CliRunner().invoke(
        cli_main.cli,
        ["get-token", "--client-id", "svc", "--client-secret-stdin", "--output", "json"],
        input=f"{SECRET}\n",
    )
    assert result.exit_code == 0
    assert seen == {"client_id": "svc", "client_secret": SECRET}
    assert SECRET not in result.output


def test_get_token_ignores_client_secret_environment_variable(monkeypatch):
    monkeypatch.setenv("KEYCLOAK_CLIENT_SECRET", "env-secret-must-be-ignored")
    monkeypatch.setenv("ITL_CLIENT_SECRET", "env-secret-must-be-ignored")
    monkeypatch.setattr(KeycloakClient, "get_credentials_from_env", lambda self: None)
    called = []
    monkeypatch.setattr(
        KeycloakClient, "get_access_token",
        lambda self, client_id, client_secret: called.append(client_secret),
    )
    result = CliRunner().invoke(cli_main.cli, ["get-token", "--client-id", "svc"], input="")
    assert result.exit_code == 2
    assert called == []
    assert "env-secret-must-be-ignored" not in result.output


def _jwt(payload: dict) -> str:
    def enc(obj):
        return base64.urlsafe_b64encode(json.dumps(obj).encode()).decode().rstrip("=")

    return f"{enc({'alg': 'none'})}.{enc(payload)}.sig"


# ── Token argument for inspect and introspect ────────────────────────────────

def test_inspect_rejects_token_argument():
    result = CliRunner().invoke(cli_main.cli, ["inspect", "a.b.c", "--decode"])
    assert result.exit_code == 2
    assert "unexpected extra argument" in result.output


def test_introspect_rejects_token_argument():
    result = CliRunner().invoke(
        cli_main.cli, ["introspect", "a.b.c", "--client-id", "svc", "--client-secret-file", "x"]
    )
    assert result.exit_code == 2
    assert "unexpected extra argument" in result.output


def test_dash_is_no_longer_a_token_argument():
    result = CliRunner().invoke(cli_main.cli, ["inspect", "-"], input="a.b.c\n")
    assert result.exit_code == 2


def test_inspect_without_token_stdin_refuses_to_run():
    result = CliRunner().invoke(cli_main.cli, ["inspect", "--decode"], input=_jwt({"sub": "x"}))
    assert result.exit_code == 2
    assert "--token-stdin" in result.output


def test_inspect_decode_reads_stdin_and_labels_output_unverified():
    token = _jwt({"sub": "user-1", "exp": 4102444800})
    result = CliRunner().invoke(
        cli_main.cli, ["inspect", "--token-stdin", "--decode"], input=token + "\n"
    )
    assert result.exit_code == 0
    assert "JWT Header (unverified)" in result.output
    assert "JWT Payload (unverified)" in result.output
    assert "signature was not checked" in result.output
    assert '"sub": "user-1"' in result.output


def test_introspect_takes_token_from_stdin_and_secret_from_file(monkeypatch, tmp_path):
    seen = {}

    def fake_introspect(self, token, client_id, client_secret):
        seen.update(token=token, client_id=client_id, client_secret=client_secret)
        return {"active": True}

    secret_file = tmp_path / "secret.txt"
    secret_file.write_text(SECRET, encoding="utf-8")
    monkeypatch.setattr(KeycloakClient, "introspect_token", fake_introspect)
    monkeypatch.setattr(KeycloakClient, "get_credentials_from_env", lambda self: None)
    result = CliRunner().invoke(
        cli_main.cli,
        ["introspect", "--token-stdin", "--client-id", "svc",
         "--client-secret-file", str(secret_file)],
        input="scripted.token\n",
    )
    assert result.exit_code == 0
    assert seen == {"token": "scripted.token", "client_id": "svc", "client_secret": SECRET}


def test_introspect_refuses_token_and_secret_both_on_stdin():
    result = CliRunner().invoke(
        cli_main.cli,
        ["introspect", "--token-stdin", "--client-id", "svc", "--client-secret-stdin"],
        input="scripted.token\n",
    )
    assert result.exit_code == 2
    assert "both read stdin" in result.output
