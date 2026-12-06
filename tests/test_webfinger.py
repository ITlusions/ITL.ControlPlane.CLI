"""Behavior of itlc.webfinger's CA-certificate discovery (discover_ca_certs) and the
'itlc trust fetch-ca' command - OIDC issuer discovery (discover_issuer) already had no test
file before this one; mirroring these tests' shape if that's added later is intentional."""

from unittest.mock import patch

import pytest
from click.testing import CliRunner

from itlc import __main__ as cli_main
from itlc import webfinger


class _Resp:
    """A stand-in requests.Response - only what webfinger.py and the fetch-ca command read."""

    def __init__(self, status_code=200, json_data=None, text=""):
        self.status_code = status_code
        self._json_data = json_data or {}
        self.text = text

    def json(self):
        return self._json_data

    def raise_for_status(self):
        if self.status_code >= 400:
            raise __import__("requests").HTTPError(f"{self.status_code}")


@pytest.fixture(autouse=True)
def _enabled(monkeypatch):
    """Every test in this file assumes discovery is turned on - matches how a real caller
    would need ITLC_WEBFINGER_ENABLED=true for any of this to do anything at all."""
    monkeypatch.setenv(webfinger.ENABLED_ENV, "true")


def test_discover_ca_certs_returns_none_when_disabled(monkeypatch):
    """Fails safe: no env var set at all means no lookup is even attempted."""
    monkeypatch.delenv(webfinger.ENABLED_ENV, raising=False)
    assert webfinger.discover_ca_certs("user@itlusions.nl") is None


def test_discover_ca_certs_returns_none_without_at_sign():
    """An identifier that isn't an acct-shaped string is rejected before any network call."""
    assert webfinger.discover_ca_certs("not-an-identifier") is None


def test_discover_ca_certs_maps_known_rels_to_labels():
    """All three published rels come back labeled, from one HTTP request (rel=None)."""
    links = [
        {"rel": "https://itlusions.nl/rel/ca-cert", "href": "https://itlusions.nl/.well-known/itl-root-ca.pem"},
        {"rel": "https://itlusions.nl/rel/ca-cert-offline-root", "href": "https://itlusions.nl/.well-known/itl-offline-root-ca.pem"},
        {"rel": "https://itlusions.nl/rel/ca-cert-offline-subroot-chain", "href": "https://itlusions.nl/.well-known/itl-offline-subroot-chain.pem"},
        {"rel": "http://openid.net/specs/connect/1.0/issuer", "href": "https://sts.itlusions.com/realms/itlusions"},
    ]
    with patch("itlc.webfinger.requests.get", return_value=_Resp(200, {"links": links})) as mock_get:
        certs = webfinger.discover_ca_certs("user@itlusions.nl")
    assert certs == {
        "current": "https://itlusions.nl/.well-known/itl-root-ca.pem",
        "offline-root": "https://itlusions.nl/.well-known/itl-offline-root-ca.pem",
        "offline-subroot-chain": "https://itlusions.nl/.well-known/itl-offline-subroot-chain.pem",
    }
    # Confirms the OIDC-issuer rel filter was dropped for this call (one request, no &rel=).
    requested_url = mock_get.call_args[0][0]
    assert "rel=" not in requested_url


def test_discover_ca_certs_partial_publication_omits_missing_labels():
    """An org that only publishes "current" doesn't get phantom entries for the other two."""
    links = [{"rel": "https://itlusions.nl/rel/ca-cert", "href": "https://example.com/root.pem"}]
    with patch("itlc.webfinger.requests.get", return_value=_Resp(200, {"links": links})):
        certs = webfinger.discover_ca_certs("user@example.com")
    assert certs == {"current": "https://example.com/root.pem"}


def test_discover_ca_certs_returns_none_on_http_error():
    """A non-200 response is treated as "nothing discovered", not an exception."""
    with patch("itlc.webfinger.requests.get", return_value=_Resp(404)):
        with patch.object(webfinger, "_dnssec_validated_txt_host", return_value=None):
            assert webfinger.discover_ca_certs("user@example.com") is None


def test_discover_ca_certs_never_raises_on_network_exception():
    """A raised requests exception still returns None, exactly like discover_issuer's contract."""
    import requests

    with patch("itlc.webfinger.requests.get", side_effect=requests.ConnectionError("boom")):
        with patch.object(webfinger, "_dnssec_validated_txt_host", return_value=None):
            assert webfinger.discover_ca_certs("user@example.com") is None


def test_fetch_ca_command_fails_clearly_when_disabled(monkeypatch):
    """The CLI command reports plainly instead of silently doing nothing."""
    monkeypatch.delenv(webfinger.ENABLED_ENV, raising=False)
    result = CliRunner().invoke(cli_main.cli, ["trust", "fetch-ca"])
    assert result.exit_code == 1
    assert "disabled" in result.output.lower()


def test_fetch_ca_command_saves_each_discovered_cert(tmp_path):
    """Each discovered cert is written to <out-dir>/<label>.pem with its content."""
    discovered = {"current": "https://itlusions.nl/.well-known/itl-root-ca.pem"}
    pem_body = "-----BEGIN CERTIFICATE-----\nFAKE\n-----END CERTIFICATE-----\n"
    with patch("itlc.webfinger.discover_ca_certs", return_value=discovered):
        with patch("requests.get", return_value=_Resp(200, text=pem_body)):
            result = CliRunner().invoke(
                cli_main.cli,
                ["trust", "fetch-ca", "--out-dir", str(tmp_path)],
            )
    assert result.exit_code == 0
    saved = tmp_path / "current.pem"
    assert saved.exists()
    assert saved.read_text() == pem_body
    assert "active trust anchor today" in result.output


def test_fetch_ca_command_fails_clearly_when_nothing_discovered():
    """No certs found for the identifier is reported, not a silent no-op success."""
    with patch("itlc.webfinger.discover_ca_certs", return_value=None):
        result = CliRunner().invoke(cli_main.cli, ["trust", "fetch-ca"])
    assert result.exit_code == 1
    assert "No CA certificates discovered" in result.output


class _CompletedProcess:
    """Stand-in for subprocess.run's result - only what install_ca_cert reads."""

    def __init__(self, returncode=0, stdout="", stderr=""):
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr


def test_install_ca_cert_missing_file_fails_without_touching_subprocess(tmp_path):
    missing = tmp_path / "current.pem"
    with patch("itlc.webfinger.subprocess.run") as mock_run:
        success, message = webfinger.install_ca_cert(missing)
    assert success is False
    assert "does not exist" in message
    mock_run.assert_not_called()


def test_install_ca_cert_linux_debian_path(tmp_path, monkeypatch):
    pem = tmp_path / "current.pem"
    pem.write_text("FAKE")
    monkeypatch.setattr(webfinger.platform, "system", lambda: "Linux")
    monkeypatch.setattr(webfinger.shutil, "which", lambda name: "/usr/sbin/update-ca-certificates" if name == "update-ca-certificates" else None)
    with patch("itlc.webfinger.subprocess.run", return_value=_CompletedProcess(0)) as mock_run:
        success, message = webfinger.install_ca_cert(pem)
    assert success is True
    assert "update-ca-certificates" in message
    assert mock_run.call_count == 2
    assert mock_run.call_args_list[0].args[0][:2] == ["sudo", "cp"]
    assert mock_run.call_args_list[1].args[0] == ["sudo", "update-ca-certificates"]


def test_install_ca_cert_linux_rhel_fallback_when_debian_tool_absent(tmp_path, monkeypatch):
    pem = tmp_path / "current.pem"
    pem.write_text("FAKE")
    monkeypatch.setattr(webfinger.platform, "system", lambda: "Linux")
    monkeypatch.setattr(webfinger.shutil, "which", lambda name: "/usr/bin/update-ca-trust" if name == "update-ca-trust" else None)
    with patch("itlc.webfinger.subprocess.run", return_value=_CompletedProcess(0)) as mock_run:
        success, message = webfinger.install_ca_cert(pem)
    assert success is True
    assert mock_run.call_args_list[1].args[0] == ["sudo", "update-ca-trust"]


def test_install_ca_cert_linux_no_tool_found_fails_clearly(tmp_path, monkeypatch):
    pem = tmp_path / "current.pem"
    pem.write_text("FAKE")
    monkeypatch.setattr(webfinger.platform, "system", lambda: "Linux")
    monkeypatch.setattr(webfinger.shutil, "which", lambda name: None)
    with patch("itlc.webfinger.subprocess.run") as mock_run:
        success, message = webfinger.install_ca_cert(pem)
    assert success is False
    assert "update-ca-certificates" in message and "update-ca-trust" in message
    mock_run.assert_not_called()


def test_install_ca_cert_linux_sudo_failure_surfaces_stderr(tmp_path, monkeypatch):
    pem = tmp_path / "current.pem"
    pem.write_text("FAKE")
    monkeypatch.setattr(webfinger.platform, "system", lambda: "Linux")
    monkeypatch.setattr(webfinger.shutil, "which", lambda name: "/usr/sbin/update-ca-certificates" if name == "update-ca-certificates" else None)
    with patch("itlc.webfinger.subprocess.run", return_value=_CompletedProcess(1, stderr="no sudo rights")):
        success, message = webfinger.install_ca_cert(pem)
    assert success is False
    assert "no sudo rights" in message


def test_install_ca_cert_macos(tmp_path, monkeypatch):
    pem = tmp_path / "current.pem"
    pem.write_text("FAKE")
    monkeypatch.setattr(webfinger.platform, "system", lambda: "Darwin")
    with patch("itlc.webfinger.subprocess.run", return_value=_CompletedProcess(0)) as mock_run:
        success, message = webfinger.install_ca_cert(pem)
    assert success is True
    cmd = mock_run.call_args.args[0]
    assert cmd[:3] == ["sudo", "security", "add-trusted-cert"]
    assert str(pem) == cmd[-1]


def test_install_ca_cert_windows_not_elevated_fails_without_subprocess(tmp_path, monkeypatch):
    pem = tmp_path / "current.pem"
    pem.write_text("FAKE")
    monkeypatch.setattr(webfinger.platform, "system", lambda: "Windows")
    with patch.object(webfinger, "_is_windows_elevated", return_value=False):
        with patch("itlc.webfinger.subprocess.run") as mock_run:
            success, message = webfinger.install_ca_cert(pem)
    assert success is False
    assert "elevated" in message.lower() or "administrator" in message.lower()
    mock_run.assert_not_called()


def test_install_ca_cert_windows_elevated_runs_certutil(tmp_path, monkeypatch):
    pem = tmp_path / "current.pem"
    pem.write_text("FAKE")
    monkeypatch.setattr(webfinger.platform, "system", lambda: "Windows")
    with patch.object(webfinger, "_is_windows_elevated", return_value=True):
        with patch("itlc.webfinger.subprocess.run", return_value=_CompletedProcess(0)) as mock_run:
            success, message = webfinger.install_ca_cert(pem)
    assert success is True
    assert mock_run.call_args.args[0] == ["certutil", "-addstore", "-f", "ROOT", str(pem)]


def test_install_ca_cert_unsupported_platform(tmp_path, monkeypatch):
    pem = tmp_path / "current.pem"
    pem.write_text("FAKE")
    monkeypatch.setattr(webfinger.platform, "system", lambda: "Plan9")
    with patch("itlc.webfinger.subprocess.run") as mock_run:
        success, message = webfinger.install_ca_cert(pem)
    assert success is False
    assert "Plan9" in message
    mock_run.assert_not_called()


def test_install_ca_command_fails_when_cert_not_fetched(tmp_path):
    result = CliRunner().invoke(
        cli_main.cli, ["trust", "install-ca", "--cert-dir", str(tmp_path), "--yes"]
    )
    assert result.exit_code == 1
    assert "not found" in result.output
    assert "fetch-ca" in result.output


def test_install_ca_command_prompts_without_yes_flag(tmp_path):
    pem = tmp_path / "current.pem"
    pem.write_text("FAKE")
    with patch("itlc.webfinger.install_ca_cert") as mock_install:
        result = CliRunner().invoke(
            cli_main.cli, ["trust", "install-ca", "--cert-dir", str(tmp_path)], input="n\n"
        )
    assert result.exit_code != 0
    mock_install.assert_not_called()


def test_install_ca_command_skips_prompt_with_yes_and_reports_success(tmp_path):
    pem = tmp_path / "current.pem"
    pem.write_text("FAKE")
    with patch("itlc.webfinger.install_ca_cert", return_value=(True, "Installed.")) as mock_install:
        result = CliRunner().invoke(
            cli_main.cli, ["trust", "install-ca", "--cert-dir", str(tmp_path), "--yes"]
        )
    assert result.exit_code == 0
    assert "Installed." in result.output
    mock_install.assert_called_once_with(pem)


def test_install_ca_command_offline_label_is_not_the_default(tmp_path):
    """Only 'current' is installed without an explicit --label - confirms the opt-in design."""
    (tmp_path / "current.pem").write_text("FAKE")
    with patch("itlc.webfinger.install_ca_cert", return_value=(True, "Installed.")) as mock_install:
        CliRunner().invoke(cli_main.cli, ["trust", "install-ca", "--cert-dir", str(tmp_path), "--yes"])
    mock_install.assert_called_once_with(tmp_path / "current.pem")


def test_install_ca_command_surfaces_failure_and_exits_nonzero(tmp_path):
    pem = tmp_path / "current.pem"
    pem.write_text("FAKE")
    with patch("itlc.webfinger.install_ca_cert", return_value=(False, "sudo failed: nope")):
        result = CliRunner().invoke(
            cli_main.cli, ["trust", "install-ca", "--cert-dir", str(tmp_path), "--yes"]
        )
    assert result.exit_code == 1
    assert "sudo failed: nope" in result.output
