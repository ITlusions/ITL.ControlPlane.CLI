"""Typed errors map to documented exit codes; get-token never prints token text; NO_COLOR."""

import pytest
import requests
from click.testing import CliRunner

from itlc import __main__ as cli_main
from itlc import kubectl_oidc_setup
from itlc.controlplane_client import ControlPlaneClient
from itlc.errors import ApiError, AuthError, NetworkError, NotFoundError, check_response
from itlc.exit_codes import EXIT_AUTH, EXIT_FAILURE, EXIT_NETWORK, EXIT_NOT_FOUND
from itlc.keycloak_client import KeycloakClient

API_ARGS = ["tenant", "get", "acme", "--api-url", "https://api.example.test", "--token-stdin"]


class _FakeResponse:
    def __init__(self, status_code, text="", payload=None):
        self.status_code = status_code
        self.text = text
        self._payload = payload

    def json(self):
        return self._payload


@pytest.mark.parametrize(
    ("error", "exit_code"),
    [
        (NotFoundError("Tenant 'acme' not found"), EXIT_NOT_FOUND),
        (AuthError("Could not get tenant: HTTP 401"), EXIT_AUTH),
        (NetworkError("Cannot reach the API"), EXIT_NETWORK),
        (ApiError("Could not get tenant: HTTP 500"), EXIT_FAILURE),
    ],
)
def test_typed_error_from_client_becomes_exit_code(monkeypatch, error, exit_code):
    def _raise(self, tenant_id):
        raise error

    monkeypatch.setattr(ControlPlaneClient, "get_tenant", _raise)
    result = CliRunner().invoke(cli_main.cli, API_ARGS, input="scripted.token")
    assert result.exit_code == exit_code
    assert str(error) in result.output


def test_http_statuses_map_to_typed_errors():
    with pytest.raises(AuthError):
        check_response(_FakeResponse(401), "get tenant")
    with pytest.raises(AuthError):
        check_response(_FakeResponse(403), "get tenant")
    with pytest.raises(NotFoundError, match="Tenant 'acme' not found"):
        check_response(_FakeResponse(404), "get tenant", not_found="Tenant 'acme' not found")
    with pytest.raises(ApiError) as excinfo:
        check_response(_FakeResponse(500, text="boom"), "get tenant")
    assert excinfo.value.status_code == 500
    assert excinfo.value.exit_code == EXIT_FAILURE


def test_connection_failure_in_client_raises_network_error(monkeypatch):
    def _refused(*_args, **_kwargs):
        raise requests.exceptions.ConnectionError("connection refused")

    monkeypatch.setattr(requests, "request", _refused)
    client = ControlPlaneClient(base_url="https://api.example.test", access_token="t")
    with pytest.raises(NetworkError):
        client.list_tenants()


def test_timeout_in_client_raises_network_error(monkeypatch):
    def _timeout(*_args, **_kwargs):
        raise requests.exceptions.Timeout("timed out")

    monkeypatch.setattr(requests, "request", _timeout)
    client = ControlPlaneClient(base_url="https://api.example.test", access_token="t")
    with pytest.raises(NetworkError):
        client.get_tenant("acme")


def test_keycloak_unreachable_exits_with_network_code(monkeypatch):
    def _refused(*_args, **_kwargs):
        raise requests.exceptions.ConnectionError("no route")

    monkeypatch.setattr(requests, "post", _refused)
    monkeypatch.setattr(KeycloakClient, "get_credentials_from_env", lambda self: None)
    result = CliRunner().invoke(
        cli_main.cli,
        ["get-token", "--client-id", "svc", "--client-secret-stdin", "-o", "json"],
        input="s3cret",
    )
    assert result.exit_code == EXIT_NETWORK


def test_keycloak_rejected_credentials_exit_with_auth_code(monkeypatch):
    monkeypatch.setattr(
        requests, "post", lambda *_a, **_k: _FakeResponse(401, text="invalid_client")
    )
    monkeypatch.setattr(KeycloakClient, "get_credentials_from_env", lambda self: None)
    result = CliRunner().invoke(
        cli_main.cli,
        ["get-token", "--client-id", "svc", "--client-secret-stdin"],
        input="wrong",
    )
    assert result.exit_code == EXIT_AUTH


def test_get_token_table_output_contains_no_token_text(monkeypatch):
    token = "eyJhbGciOiJSUzI1NiJ9.SECRETPAYLOAD.signature-value"
    monkeypatch.setattr(KeycloakClient, "get_credentials_from_env", lambda self: None)
    monkeypatch.setattr(
        KeycloakClient,
        "get_access_token",
        lambda self, client_id, client_secret: {"access_token": token, "expires_in": 300},
    )
    result = CliRunner().invoke(
        cli_main.cli,
        ["get-token", "--client-id", "svc", "--client-secret-stdin", "-o", "table"],
        input="s3cret",
    )
    assert result.exit_code == 0
    assert token not in result.output
    assert "SECRETPAYLOAD" not in result.output
    assert token[:12] not in result.output
    assert "Expires In: 300s" in result.output


def test_no_color_removes_ansi_from_kubectl_setup_output(monkeypatch, capsys):
    setup = object.__new__(kubectl_oidc_setup.KubectlOIDCSetup)

    monkeypatch.setenv("NO_COLOR", "1")
    setup.print_header()
    plain = capsys.readouterr().out
    assert "\x1b[" not in plain
    assert "ITlusions Kubernetes OIDC Setup Tool" in plain

    monkeypatch.delenv("NO_COLOR")
    setup.print_header()
    coloured = capsys.readouterr().out
    assert "\x1b[" in coloured


def test_kubectl_setup_uses_shared_colors_class():
    from itlc.ui import Colors

    assert kubectl_oidc_setup.Colors is Colors
