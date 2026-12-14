"""kubelogin downloads are gated on a pinned SHA256: no pinned digest, a mismatch, or a non-https
URL means nothing is downloaded-and-installed. Network calls are mocked; files live in tmp_path."""

import io
import zipfile
from unittest.mock import patch

import pytest

from itlc import kubectl_oidc_setup
from itlc.integrity import IntegrityError, sha256_bytes
from itlc.kubectl_oidc_setup import KUBELOGIN_VERSION, KubectlOIDCSetup

LINUX_ASSET = "kubelogin_linux_amd64.zip"
LINUX_URL = f"https://github.com/int128/kubelogin/releases/download/{KUBELOGIN_VERSION}/{LINUX_ASSET}"


def _zip_bytes(member_name, member_bytes):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr(member_name, member_bytes)
    return buffer.getvalue()


@pytest.fixture
def linux_setup(tmp_path):
    setup = KubectlOIDCSetup(kubelogin_sha256={})
    setup.system = "linux"
    setup.arch = "x86_64"
    setup.plugins_dir = tmp_path / "plugins"
    return setup


def _fake_urlopen(payload):
    def _open(url, timeout=None):  # noqa: ARG001 - matches urllib.request.urlopen's shape
        return io.BytesIO(payload)

    return _open


def test_module_table_is_empty_until_filled_from_upstream():
    """No digest is invented: the shipped table has no entries, so nothing installs by default."""
    assert kubectl_oidc_setup.KUBELOGIN_SHA256 == {}


def test_missing_pinned_checksum_refuses_download(linux_setup):
    with patch("urllib.request.urlopen") as mock_open:
        with pytest.raises(IntegrityError, match="no pinned SHA256"):
            linux_setup._download_and_extract_zip(LINUX_URL, "kubelogin", "kubectl-oidc_login")
    mock_open.assert_not_called()
    assert not (linux_setup.plugins_dir / "kubectl-oidc_login").exists()


def test_manual_install_without_checksum_fails_closed(linux_setup):
    with patch("urllib.request.urlopen") as mock_open:
        assert linux_setup._install_kubelogin_manual() is False
    mock_open.assert_not_called()
    assert not (linux_setup.plugins_dir / "kubectl-oidc_login").exists()


def test_checksum_mismatch_refuses_install_and_removes_download(tmp_path):
    archive = _zip_bytes("kubelogin", b"\x7fELF-fake")
    setup = KubectlOIDCSetup(kubelogin_sha256={LINUX_ASSET: "00" * 32})
    setup.plugins_dir = tmp_path / "plugins"
    with patch("urllib.request.urlopen", side_effect=_fake_urlopen(archive)):
        with pytest.raises(IntegrityError, match="SHA256 mismatch"):
            setup._download_and_extract_zip(LINUX_URL, "kubelogin", "kubectl-oidc_login")
    assert not (setup.plugins_dir / "kubelogin").exists()
    assert not (setup.plugins_dir / "kubectl-oidc_login").exists()


def test_checksum_mismatch_manual_install_returns_false(tmp_path):
    archive = _zip_bytes("kubelogin", b"tampered")
    setup = KubectlOIDCSetup(kubelogin_sha256={LINUX_ASSET: "ab" * 32})
    setup.system = "linux"
    setup.arch = "x86_64"
    setup.plugins_dir = tmp_path / "plugins"
    with patch("urllib.request.urlopen", side_effect=_fake_urlopen(archive)):
        assert setup._install_kubelogin_manual() is False
    assert not (setup.plugins_dir / "kubectl-oidc_login").exists()


def test_checksum_match_installs_binary(tmp_path):
    binary = b"\x7fELF-kubelogin"
    archive = _zip_bytes("kubelogin", binary)
    setup = KubectlOIDCSetup(kubelogin_sha256={LINUX_ASSET: sha256_bytes(archive)})
    setup.system = "linux"
    setup.arch = "x86_64"
    setup.plugins_dir = tmp_path / "plugins"
    with patch("urllib.request.urlopen", side_effect=_fake_urlopen(archive)):
        assert setup._install_kubelogin_manual() is True
    assert (setup.plugins_dir / "kubectl-oidc_login").read_bytes() == binary


def test_archive_is_verified_before_extraction(tmp_path):
    """A digest mismatch must stop before zip extraction runs."""
    archive = _zip_bytes("kubelogin", b"bytes")
    setup = KubectlOIDCSetup(kubelogin_sha256={LINUX_ASSET: "00" * 32})
    setup.plugins_dir = tmp_path / "plugins"
    with patch("urllib.request.urlopen", side_effect=_fake_urlopen(archive)), \
            patch("zipfile.ZipFile") as mock_zip:
        with pytest.raises(IntegrityError):
            setup._download_and_extract_zip(LINUX_URL, "kubelogin", "kubectl-oidc_login")
    mock_zip.assert_not_called()


def test_non_https_kubelogin_url_is_refused(tmp_path):
    setup = KubectlOIDCSetup(kubelogin_sha256={LINUX_ASSET: "ab" * 32})
    setup.plugins_dir = tmp_path / "plugins"
    with patch("urllib.request.urlopen") as mock_open:
        with pytest.raises(IntegrityError, match="non-https"):
            setup._download_and_extract_zip(
                "http://example.com/" + LINUX_ASSET, "kubelogin", "kubectl-oidc_login"
            )
    mock_open.assert_not_called()


def test_invalid_pinned_digest_is_refused(tmp_path):
    setup = KubectlOIDCSetup(kubelogin_sha256={LINUX_ASSET: "not-a-digest"})
    setup.plugins_dir = tmp_path / "plugins"
    with patch("urllib.request.urlopen") as mock_open:
        with pytest.raises(IntegrityError):
            setup._download_and_extract_zip(LINUX_URL, "kubelogin", "kubectl-oidc_login")
    mock_open.assert_not_called()
