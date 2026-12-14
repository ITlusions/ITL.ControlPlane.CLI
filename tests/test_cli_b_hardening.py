"""Hardening checks: https API URL, --yes never verifies on its own, WebFinger host binding,
exit codes, NO_COLOR, stderr-only status lines, git credential host check and plugin pinning."""

import io
from unittest.mock import patch

import click
import pytest
import requests
from click.testing import CliRunner

from itlc import __main__ as cli_main
from itlc import controlplane_client, core_commands, git_credential, plugin_manager, ui, webfinger
from itlc.exit_codes import (
    EXIT_AUTH,
    EXIT_FAILURE,
    EXIT_NETWORK,
    EXIT_NOT_FOUND,
    EXIT_USAGE,
)
from itlc.integrity import pem_certificate_sha256

PEM_BODY = "-----BEGIN CERTIFICATE-----\nFAKE\n-----END CERTIFICATE-----\n"


class _Resp:
    def __init__(self, status=200, text="", payload=None, url="https://itlusions.nl/root.pem"):
        self.status_code = status
        self.text = text
        self._payload = payload or {}
        self.url = url

    def json(self):
        return self._payload

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(f"HTTP {self.status_code}")


@pytest.fixture
def webfinger_on(monkeypatch):
    monkeypatch.setenv(webfinger.ENABLED_ENV, "true")
    monkeypatch.delenv(webfinger.ALLOWED_HOSTS_ENV, raising=False)


# ---- (a) https enforcement on the default API URL --------------------------------------------

def test_default_api_url_is_https(monkeypatch):
    monkeypatch.delenv("CONTROLPLANE_API_URL", raising=False)
    monkeypatch.delenv(controlplane_client.INSECURE_LOCAL_ENV, raising=False)
    assert controlplane_client.DEFAULT_API_URL.startswith("https://")
    assert controlplane_client.ControlPlaneClient().base_url.startswith("https://")


def test_plain_http_api_url_is_refused(monkeypatch):
    monkeypatch.delenv(controlplane_client.INSECURE_LOCAL_ENV, raising=False)
    with pytest.raises(ValueError, match="https"):
        controlplane_client.ControlPlaneClient(base_url="http://api.example.com")


def test_http_localhost_needs_the_explicit_local_flag(monkeypatch):
    monkeypatch.delenv(controlplane_client.INSECURE_LOCAL_ENV, raising=False)
    with pytest.raises(ValueError):
        controlplane_client.ControlPlaneClient(base_url="http://localhost:8081")
    monkeypatch.setenv(controlplane_client.INSECURE_LOCAL_ENV, "1")
    client = controlplane_client.ControlPlaneClient(base_url="http://localhost:8081/")
    assert client.base_url == "http://localhost:8081"


def test_insecure_local_flag_never_allows_a_remote_http_host(monkeypatch):
    monkeypatch.setenv(controlplane_client.INSECURE_LOCAL_ENV, "1")
    with pytest.raises(ValueError):
        controlplane_client.ControlPlaneClient(base_url="http://api.example.com")


def test_command_client_refuses_plain_http_gateway_as_usage_error(monkeypatch):
    monkeypatch.delenv(controlplane_client.INSECURE_LOCAL_ENV, raising=False)
    with pytest.raises(click.UsageError, match="https"):
        core_commands.get_client("http://api.example.com", None)


# ---- (#7) --yes never marks a CA verified on its own ----------------------------------------

def test_yes_alone_is_refused_and_fetches_nothing(tmp_path, webfinger_on):
    with patch("itlc.webfinger.discover_ca_certs") as mock_discover, \
            patch("requests.get") as mock_get:
        result = CliRunner().invoke(
            cli_main.cli, ["trust", "fetch-ca", "--out-dir", str(tmp_path), "--yes"]
        )
    assert result.exit_code == EXIT_USAGE
    assert "--expect-sha256" in result.output
    mock_discover.assert_not_called()
    mock_get.assert_not_called()
    assert not (tmp_path / "current.pem").exists()


def test_yes_saves_only_the_pinned_certificate(tmp_path, webfinger_on):
    fingerprint = pem_certificate_sha256(PEM_BODY)
    discovered = {
        "current": "https://itlusions.nl/root.pem",
        "offline-root": "https://itlusions.nl/offline.pem",
    }
    with patch("itlc.webfinger.discover_ca_certs", return_value=discovered), \
            patch("requests.get", return_value=_Resp(200, text=PEM_BODY)):
        result = CliRunner().invoke(
            cli_main.cli,
            ["trust", "fetch-ca", "--out-dir", str(tmp_path), "--yes",
             "--expect-sha256", f"current={fingerprint}"],
        )
    assert result.exit_code == 0, result.output
    assert (tmp_path / "current.pem").exists()
    assert not (tmp_path / "offline-root.pem").exists()
    record = (tmp_path / "current.trust.json").read_text()
    assert '"verified_by": "expected-fingerprint"' in record


# ---- (#7) WebFinger host binding ------------------------------------------------------------

def _links_for(host):
    return [
        {"rel": "https://itlusions.nl/rel/ca-cert", "href": f"https://{host}/root.pem"},
    ]


def test_foreign_ca_hrefs_are_dropped(webfinger_on):
    foreign = _Resp(200, payload={"links": _links_for("evil.test")})
    with patch("requests.get", return_value=foreign), \
            patch.object(webfinger, "_dnssec_validated_txt_host", return_value=None):
        assert webfinger.discover_ca_certs("user@example.com") is None


def test_ca_hrefs_on_the_identifier_domain_are_kept(webfinger_on):
    links = _links_for("pki.example.com")
    with patch("requests.get", return_value=_Resp(200, payload={"links": links})):
        certs = webfinger.discover_ca_certs("user@example.com")
    assert certs == {"current": "https://pki.example.com/root.pem"}


def test_explicit_allow_list_admits_a_named_foreign_host(webfinger_on):
    links = _links_for("pki.partner.test")
    with patch("requests.get", return_value=_Resp(200, payload={"links": links})):
        certs = webfinger.discover_ca_certs("user@example.com", allowed_hosts=["partner.test"])
    assert certs == {"current": "https://pki.partner.test/root.pem"}


def test_foreign_issuer_is_rejected(webfinger_on):
    links = [{"rel": webfinger.OIDC_ISSUER_REL, "href": "https://sts.evil.test/realms/x"}]
    with patch("requests.get", return_value=_Resp(200, payload={"links": links})):
        assert webfinger.discover_issuer("user@example.com") is None


def test_builtin_keycloak_host_accepted_without_configuration(webfinger_on):
    links = [{"rel": webfinger.OIDC_ISSUER_REL, "href": "https://sts.itlusions.com/realms/x"}]
    with patch("requests.get", return_value=_Resp(200, payload={"links": links})):
        assert webfinger.discover_issuer("itlc@itlusions.nl") == "https://sts.itlusions.com/realms/x"


def test_foreign_issuer_refused_unless_allow_listed(webfinger_on):
    links = [{"rel": webfinger.OIDC_ISSUER_REL, "href": "https://idp.example.org/realms/x"}]
    with patch("requests.get", return_value=_Resp(200, payload={"links": links})):
        assert webfinger.discover_issuer("itlc@itlusions.nl") is None
    with patch("requests.get", return_value=_Resp(200, payload={"links": links})):
        assert webfinger.discover_issuer(
            "itlc@itlusions.nl", allowed_hosts=["idp.example.org"]
        ) == "https://idp.example.org/realms/x"


def test_env_allow_list_is_used_when_caller_passes_none(webfinger_on, monkeypatch):
    monkeypatch.setenv(webfinger.ALLOWED_HOSTS_ENV, "sts.itlusions.com")
    links = [{"rel": webfinger.OIDC_ISSUER_REL, "href": "https://sts.itlusions.com/realms/x"}]
    with patch("requests.get", return_value=_Resp(200, payload={"links": links})):
        assert webfinger.discover_issuer("itlc@itlusions.nl") == "https://sts.itlusions.com/realms/x"


def test_dnssec_txt_fallback_to_a_foreign_host_is_refused(webfinger_on):
    calls = []

    def fake_get(url, *args, **kwargs):
        calls.append(url)
        return _Resp(200, payload={"links": []})

    with patch.object(webfinger, "_dnssec_validated_txt_host", return_value="evil.test"), \
            patch("requests.get", side_effect=fake_get):
        assert webfinger.discover_issuer("user@example.com") is None
    assert not any("evil.test" in url for url in calls)


def test_dnssec_txt_fallback_within_the_domain_is_followed(webfinger_on):
    links = [{"rel": webfinger.OIDC_ISSUER_REL, "href": "https://sts.example.com/realms/x"}]
    fallback = patch.object(
        webfinger, "_dnssec_validated_txt_host", return_value="discovery.example.com"
    )
    with fallback, patch("requests.get", return_value=_Resp(200, payload={"links": links})):
        assert webfinger.discover_issuer("user@example.com") == "https://sts.example.com/realms/x"


# ---- (b) exit codes ---------------------------------------------------------------------------

def test_exit_codes_are_distinct():
    codes = [EXIT_FAILURE, EXIT_USAGE, EXIT_NOT_FOUND, EXIT_AUTH, EXIT_NETWORK]
    assert len(set(codes)) == len(codes)


def test_bad_option_value_is_a_usage_error(tmp_path, webfinger_on):
    result = CliRunner().invoke(
        cli_main.cli,
        ["trust", "fetch-ca", "--out-dir", str(tmp_path), "--expect-sha256", "nolabel"],
    )
    assert result.exit_code == EXIT_USAGE


def test_nothing_discovered_is_not_found(webfinger_on):
    with patch("itlc.webfinger.discover_ca_certs", return_value=None):
        result = CliRunner().invoke(cli_main.cli, ["trust", "fetch-ca"])
    assert result.exit_code == EXIT_NOT_FOUND


def test_network_failure_fetching_a_certificate_is_a_network_exit(tmp_path, webfinger_on):
    discovered = {"current": "https://itlusions.nl/root.pem"}
    with patch("itlc.webfinger.discover_ca_certs", return_value=discovered), \
            patch("requests.get", side_effect=requests.ConnectionError("down")):
        result = CliRunner().invoke(
            cli_main.cli,
            ["trust", "fetch-ca", "--out-dir", str(tmp_path),
             "--expect-sha256", "current=" + "00" * 32],
        )
    assert result.exit_code == EXIT_NETWORK


def test_install_ca_missing_file_is_not_found(tmp_path):
    result = CliRunner().invoke(
        cli_main.cli, ["trust", "install-ca", "--cert-dir", str(tmp_path), "--yes"]
    )
    assert result.exit_code == EXIT_NOT_FOUND


def test_git_credential_without_login_is_an_auth_exit(monkeypatch):
    monkeypatch.setattr(git_credential, "_get_fresh_access_token", lambda *a: None)
    monkeypatch.setattr("sys.stdin", io.StringIO(
        "protocol=https\nhost=git.itlusions.com\n\n"))
    with pytest.raises(SystemExit) as excinfo:
        git_credential.credential_helper("https://sts.example.com", "realm", "get")
    assert excinfo.value.code == EXIT_AUTH


# ---- (d) NO_COLOR and stderr-only status lines ----------------------------------------------

def test_paint_keeps_ansi_codes_by_default(monkeypatch):
    monkeypatch.delenv("NO_COLOR", raising=False)
    assert ui.paint(ui.Colors.RED, "x") == f"{ui.Colors.RED}x{ui.Colors.END}"


def test_no_color_strips_ansi_codes(monkeypatch):
    monkeypatch.setenv("NO_COLOR", "1")
    assert ui.paint(ui.Colors.RED, "x") == "x"


def test_empty_no_color_does_not_disable_colors(monkeypatch):
    monkeypatch.setenv("NO_COLOR", "")
    assert ui.paint(ui.Colors.RED, "x") != "x"


def test_status_lines_go_to_stderr_not_stdout(capsys, monkeypatch):
    monkeypatch.setenv("NO_COLOR", "1")
    ui.print_success("done")
    ui.print_info("note")
    ui.print_error("boom")
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "done" in captured.err and "note" in captured.err and "boom" in captured.err


def test_fail_exits_with_the_given_code(capsys):
    with pytest.raises(SystemExit) as excinfo:
        ui.fail("nope", EXIT_NOT_FOUND)
    assert excinfo.value.code == EXIT_NOT_FOUND
    assert "nope" in capsys.readouterr().err


# ---- (g) git credential helper checks the host git sends -------------------------------------

def _run_helper(monkeypatch, request_text, token="tok-123"):
    monkeypatch.setattr(git_credential, "_get_fresh_access_token", lambda *a: token)
    monkeypatch.setattr("sys.stdin", io.StringIO(request_text))
    out = io.StringIO()
    monkeypatch.setattr("sys.stdout", out)
    git_credential.credential_helper("https://sts.example.com", "realm", "get")
    return out.getvalue()


def test_credential_helper_answers_for_the_forgejo_host(monkeypatch):
    output = _run_helper(monkeypatch, "protocol=https\nhost=git.itlusions.com\n\n")
    assert "password=tok-123" in output


def test_credential_helper_stays_silent_for_another_host(monkeypatch):
    output = _run_helper(monkeypatch, "protocol=https\nhost=github.com\n\n")
    assert output == ""


def test_credential_helper_refuses_a_request_with_no_host(monkeypatch):
    output = _run_helper(monkeypatch, "protocol=https\n\n")
    assert output == ""


def test_credential_helper_refuses_plain_http(monkeypatch):
    output = _run_helper(monkeypatch, "protocol=http\nhost=git.itlusions.com\n\n")
    assert output == ""


# ---- (h) plugin install pins the ref and guards the URL --------------------------------------

@pytest.mark.parametrize("ref", ["main", "develop", "feature/x"])
def test_branch_names_are_not_accepted_as_plugin_refs(ref):
    with pytest.raises(RuntimeError, match="not pinned"):
        plugin_manager.validate_pinned_ref(ref)


def test_release_tags_and_commit_shas_are_accepted():
    assert plugin_manager.validate_pinned_ref("v1.2.3") == "v1.2.3"
    assert plugin_manager.validate_pinned_ref("a" * 40) == "a" * 40


def test_git_source_rejects_an_unpinned_ref():
    with pytest.raises(RuntimeError):
        plugin_manager.GitSource("main")


def test_clone_passes_double_dash_before_the_url(monkeypatch, tmp_path):
    calls = []
    monkeypatch.setattr(plugin_manager.subprocess, "run", lambda cmd, **kw: calls.append(cmd))
    plugin_manager._git_clone("https://example.test/index.git", str(tmp_path), "v1.2.3")
    command = calls[0]
    assert command[command.index("--") + 1] == "https://example.test/index.git"
    assert command[command.index("--branch") + 1] == "v1.2.3"


def test_plugin_install_requires_ref_for_git_source():
    result = CliRunner().invoke(cli_main.cli, ["plugins", "install", "arm"])
    assert result.exit_code == EXIT_USAGE
    assert "--ref is required" in result.output
