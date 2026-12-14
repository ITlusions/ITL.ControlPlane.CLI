"""Behavior of itlc.webfinger's CA-certificate discovery (discover_ca_certs) and the
'itlc trust fetch-ca' command - OIDC issuer discovery (discover_issuer) already had no test
file before this one; mirroring these tests' shape if that's added later is intentional."""

from unittest.mock import patch

import pytest
from click.testing import CliRunner

from itlc import __main__ as cli_main
from itlc import webfinger
from itlc.exit_codes import EXIT_FAILURE, EXIT_NOT_FOUND, EXIT_USAGE


class _Resp:
    """A stand-in requests.Response - only what webfinger.py and the fetch-ca command read."""

    def __init__(self, status_code=200, json_data=None, text="", url="https://example.com/ca.pem"):
        self.status_code = status_code
        self._json_data = json_data or {}
        self.text = text
        self.url = url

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
    with patch(
        "itlc.webfinger.requests.get", return_value=_Resp(200, {"links": links})
    ) as mock_get:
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
    assert result.exit_code == EXIT_USAGE
    assert "disabled" in result.output.lower()


PEM_BODY = "-----BEGIN CERTIFICATE-----\nFAKE\n-----END CERTIFICATE-----\n"


def _write_verified_ca(directory, label="current"):
    """Writes <label>.pem plus a verified fetch record, the way 'trust fetch-ca' leaves them."""
    import json

    from itlc.integrity import pem_certificate_sha256

    pem = directory / f"{label}.pem"
    pem.write_text(PEM_BODY)
    record = {
        "label": label,
        "source_url": "https://itlusions.nl/.well-known/itl-root-ca.pem",
        "sha256": pem_certificate_sha256(PEM_BODY),
        "verified": True,
        "verified_by": "expected-fingerprint",
    }
    pem.with_suffix(".trust.json").write_text(json.dumps(record))
    return pem


def test_fetch_ca_command_saves_each_discovered_cert(tmp_path):
    """Each discovered cert is written to <out-dir>/<label>.pem when its fingerprint matches."""
    from itlc.integrity import pem_certificate_sha256

    discovered = {"current": "https://itlusions.nl/.well-known/itl-root-ca.pem"}
    fingerprint = pem_certificate_sha256(PEM_BODY)
    with patch("itlc.webfinger.discover_ca_certs", return_value=discovered):
        with patch("requests.get", return_value=_Resp(200, text=PEM_BODY)):
            result = CliRunner().invoke(
                cli_main.cli,
                ["trust", "fetch-ca", "--out-dir", str(tmp_path),
                 "--expect-sha256", f"current={fingerprint}"],
            )
    assert result.exit_code == 0
    saved = tmp_path / "current.pem"
    assert saved.exists()
    assert saved.read_text() == PEM_BODY
    assert "active trust anchor today" in result.output
    assert (tmp_path / "current.trust.json").exists()


def test_fetch_ca_rejects_non_https_href(tmp_path):
    """A WebFinger href over plain http is never downloaded or saved."""
    discovered = {"current": "http://itlusions.nl/root.pem"}
    with patch("itlc.webfinger.discover_ca_certs", return_value=discovered):
        with patch("requests.get") as mock_get:
            result = CliRunner().invoke(
                cli_main.cli,
                ["trust", "fetch-ca", "--out-dir", str(tmp_path), "--yes",
                 "--expect-sha256", "current=" + "00" * 32],
            )
    mock_get.assert_not_called()
    assert result.exit_code == EXIT_FAILURE
    assert "non-https" in result.output
    assert not (tmp_path / "current.pem").exists()


def test_fetch_ca_fingerprint_mismatch_is_not_saved(tmp_path):
    """A certificate whose fingerprint differs from --expect-sha256 is never saved."""
    discovered = {"current": "https://itlusions.nl/root.pem"}
    wrong = "00" * 32
    with patch("itlc.webfinger.discover_ca_certs", return_value=discovered):
        with patch("requests.get", return_value=_Resp(200, text=PEM_BODY)):
            result = CliRunner().invoke(
                cli_main.cli,
                ["trust", "fetch-ca", "--out-dir", str(tmp_path),
                 "--expect-sha256", f"current={wrong}"],
            )
    assert result.exit_code == 1
    assert "does not match" in result.output
    assert not (tmp_path / "current.pem").exists()


def test_fetch_ca_unconfirmed_fingerprint_is_not_saved(tmp_path):
    """With no expected fingerprint, a declined confirmation prompt saves nothing."""
    discovered = {"current": "https://itlusions.nl/root.pem"}
    with patch("itlc.webfinger.discover_ca_certs", return_value=discovered):
        with patch("requests.get", return_value=_Resp(200, text=PEM_BODY)):
            result = CliRunner().invoke(
                cli_main.cli,
                ["trust", "fetch-ca", "--out-dir", str(tmp_path)],
                input="n\n",
            )
    assert result.exit_code == 1
    assert "SHA256 fingerprint" in result.output
    assert not (tmp_path / "current.pem").exists()


def test_fetch_ca_command_fails_clearly_when_nothing_discovered():
    """No certs found for the identifier is reported, not a silent no-op success."""
    with patch("itlc.webfinger.discover_ca_certs", return_value=None):
        result = CliRunner().invoke(cli_main.cli, ["trust", "fetch-ca"])
    assert result.exit_code == EXIT_NOT_FOUND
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
    found = {"update-ca-certificates": "/usr/sbin/update-ca-certificates"}
    monkeypatch.setattr(webfinger.shutil, "which", found.get)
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
    found = {"update-ca-trust": "/usr/bin/update-ca-trust"}
    monkeypatch.setattr(webfinger.shutil, "which", found.get)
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
    found = {"update-ca-certificates": "/usr/sbin/update-ca-certificates"}
    monkeypatch.setattr(webfinger.shutil, "which", found.get)
    with patch(
        "itlc.webfinger.subprocess.run",
        return_value=_CompletedProcess(1, stderr="no sudo rights"),
    ):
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
    assert result.exit_code == EXIT_NOT_FOUND
    assert "not found" in result.output
    assert "fetch-ca" in result.output


def test_install_ca_command_prompts_without_yes_flag(tmp_path):
    _write_verified_ca(tmp_path)
    with patch("itlc.webfinger.install_ca_cert") as mock_install:
        result = CliRunner().invoke(
            cli_main.cli, ["trust", "install-ca", "--cert-dir", str(tmp_path)], input="n\n"
        )
    assert result.exit_code != 0
    mock_install.assert_not_called()


def test_install_ca_command_skips_prompt_with_yes_and_reports_success(tmp_path):
    pem = _write_verified_ca(tmp_path)
    with patch("itlc.webfinger.install_ca_cert", return_value=(True, "Installed.")) as mock_install:
        result = CliRunner().invoke(
            cli_main.cli, ["trust", "install-ca", "--cert-dir", str(tmp_path), "--yes"]
        )
    assert result.exit_code == 0
    assert "Installed." in result.output
    mock_install.assert_called_once_with(pem)


def test_install_ca_command_offline_label_is_not_the_default(tmp_path):
    """Only 'current' is installed without an explicit --label - confirms the opt-in design."""
    _write_verified_ca(tmp_path)
    with patch("itlc.webfinger.install_ca_cert", return_value=(True, "Installed.")) as mock_install:
        CliRunner().invoke(
            cli_main.cli, ["trust", "install-ca", "--cert-dir", str(tmp_path), "--yes"]
        )
    mock_install.assert_called_once_with(tmp_path / "current.pem")


def test_install_ca_command_surfaces_failure_and_exits_nonzero(tmp_path):
    _write_verified_ca(tmp_path)
    with patch("itlc.webfinger.install_ca_cert", return_value=(False, "sudo failed: nope")):
        result = CliRunner().invoke(
            cli_main.cli, ["trust", "install-ca", "--cert-dir", str(tmp_path), "--yes"]
        )
    assert result.exit_code == 1
    assert "sudo failed: nope" in result.output


def test_install_ca_refuses_cert_without_fetch_record(tmp_path):
    """A .pem with no verified fetch record (e.g. dropped in by hand) is never installed."""
    (tmp_path / "current.pem").write_text(PEM_BODY)
    with patch("itlc.webfinger.install_ca_cert") as mock_install:
        result = CliRunner().invoke(
            cli_main.cli, ["trust", "install-ca", "--cert-dir", str(tmp_path), "--yes"]
        )
    assert result.exit_code == 1
    assert "refusing to install" in result.output
    mock_install.assert_not_called()


def test_install_ca_refuses_record_not_marked_verified(tmp_path):
    pem = _write_verified_ca(tmp_path)
    record_path = pem.with_suffix(".trust.json")
    record_path.write_text(record_path.read_text().replace('"verified": true', '"verified": false'))
    with patch("itlc.webfinger.install_ca_cert") as mock_install:
        result = CliRunner().invoke(
            cli_main.cli, ["trust", "install-ca", "--cert-dir", str(tmp_path), "--yes"]
        )
    assert result.exit_code == 1
    mock_install.assert_not_called()


def test_install_ca_blocks_when_fingerprint_does_not_match_record(tmp_path):
    """A .pem replaced after fetch-ca (fingerprint no longer matches the record) is refused."""
    _write_verified_ca(tmp_path)
    other = PEM_BODY.replace("FAKE", "OTHR")
    (tmp_path / "current.pem").write_text(other)
    with patch("itlc.webfinger.install_ca_cert") as mock_install:
        result = CliRunner().invoke(
            cli_main.cli, ["trust", "install-ca", "--cert-dir", str(tmp_path), "--yes"]
        )
    assert result.exit_code == 1
    assert "does not match its verified fingerprint" in result.output
    mock_install.assert_not_called()
