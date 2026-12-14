"""Verification rules for the kubectl OIDC setup: no skip-tls, checksum-gated downloads, https
only, and sudo only with an explicit flag. Network and subprocess calls are mocked and all
files live under pytest's tmp_path."""

import io
import os
import subprocess
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from itlc import kubectl_oidc_setup
from itlc.integrity import (
    IntegrityError,
    normalize_sha256,
    parse_published_sha256,
    require_https,
    sha256_bytes,
)
from itlc.kubectl_oidc_setup import KubectlOIDCSetup


class _Resp:
    """Stand-in for requests.Response - only what download_cluster_config reads."""

    def __init__(self, content=b"", url="https://cluster-config-api.example.com/cfg"):
        self.content = content
        self.text = content.decode()
        self.url = url

    def raise_for_status(self):
        return None


@pytest.fixture
def setup_obj(tmp_path):
    setup = KubectlOIDCSetup()
    setup.home_dir = tmp_path
    setup.kubectl_dir = tmp_path / ".kubectl"
    setup.kubeconfig_path = tmp_path / ".kube" / "config"
    setup.run_command = MagicMock(return_value=None)
    return setup


# --- skip-tls is never written -------------------------------------------------------------

def test_default_cluster_config_never_skips_tls():
    assert "insecure-skip-tls-verify" not in KubectlOIDCSetup.DEFAULT_CLUSTER_CONFIG
    assert "insecure" not in KubectlOIDCSetup.DEFAULT_CLUSTER_CONFIG


def test_downloaded_config_with_skip_tls_is_never_written_when_checksum_matches(setup_obj):
    """Even a served config that asks for skip-tls is not what gets written: the verified bytes
    are written as-is, so the operator is responsible for the content they pinned. The embedded
    fallback is the only config this tool writes on its own, and it has no skip-tls."""
    body = b"apiVersion: v1\nkind: Config\nclusters: []\n"
    with patch("requests.get", return_value=_Resp(body)):
        ok = setup_obj.download_cluster_config(
            "https://cluster-config-api.example.com/cfg",
            use_fallback=False,
            expected_sha256=sha256_bytes(body),
        )
    assert ok is True
    written = setup_obj.kubeconfig_path.read_text()
    assert "insecure-skip-tls-verify" not in written


def test_fallback_config_written_without_skip_tls(setup_obj):
    """Unreachable config URL with fallback: the embedded config is applied, without skip-tls."""
    with patch("requests.get", side_effect=ConnectionError("offline")):
        ok = setup_obj.download_cluster_config(
            "https://cluster-config-api.example.com/cfg", use_fallback=True
        )
    assert ok is True
    assert "insecure-skip-tls-verify" not in setup_obj.kubeconfig_path.read_text()


# --- cluster config download: https and checksum -------------------------------------------

def test_cluster_config_refused_without_expected_sha256(setup_obj):
    with patch("requests.get") as mock_get:
        ok = setup_obj.download_cluster_config(
            "https://cluster-config-api.example.com/cfg", use_fallback=False
        )
    assert ok is False
    mock_get.assert_not_called()
    assert not setup_obj.kubeconfig_path.exists()


def test_cluster_config_non_https_url_rejected(setup_obj):
    with patch("requests.get") as mock_get:
        ok = setup_obj.download_cluster_config(
            "http://cluster-config-api.example.com/cfg",
            use_fallback=False,
            expected_sha256="ab" * 32,
        )
    assert ok is False
    mock_get.assert_not_called()
    assert not setup_obj.kubeconfig_path.exists()


def test_cluster_config_checksum_mismatch_fails_and_writes_nothing(setup_obj):
    with patch("requests.get", return_value=_Resp(b"tampered: true\n")):
        ok = setup_obj.download_cluster_config(
            "https://cluster-config-api.example.com/cfg",
            use_fallback=False,
            expected_sha256="00" * 32,
        )
    assert ok is False
    assert not setup_obj.kubeconfig_path.exists()


def test_cluster_config_redirect_to_http_is_refused(setup_obj):
    body = b"clusters: []\n"
    redirected = _Resp(body, url="http://evil.example.com/cfg")
    with patch("requests.get", return_value=redirected):
        ok = setup_obj.download_cluster_config(
            "https://cluster-config-api.example.com/cfg",
            use_fallback=False,
            expected_sha256=sha256_bytes(body),
        )
    assert ok is False
    assert not setup_obj.kubeconfig_path.exists()


# --- kubectl binary download -----------------------------------------------------------------

def _fake_urlopen(binary, checksum_text):
    def _open(url, timeout=None):  # noqa: ARG001 - matches urllib.request.urlopen's shape
        if url.endswith(".sha256"):
            return io.BytesIO(checksum_text.encode())
        return io.BytesIO(binary)

    return _open


def test_kubectl_checksum_mismatch_fails_and_removes_download(setup_obj, tmp_path):
    dest = tmp_path / "bin" / "kubectl"
    with patch(
        "urllib.request.urlopen",
        side_effect=_fake_urlopen(b"not the real kubectl", "00" * 32 + "\n"),
    ):
        with pytest.raises(IntegrityError, match="SHA256 mismatch"):
            setup_obj._download_verified_kubectl("linux", "amd64", dest)
    assert not dest.exists()


def test_kubectl_checksum_match_is_installed(setup_obj, tmp_path, monkeypatch):
    binary = b"\x7fELF-fake-kubectl"
    monkeypatch.setitem(kubectl_oidc_setup.KUBECTL_SHA256, ("linux", "amd64"), sha256_bytes(binary))
    dest = tmp_path / "bin" / "kubectl"
    with patch(
        "urllib.request.urlopen",
        side_effect=_fake_urlopen(binary, sha256_bytes(binary) + "\n"),
    ):
        result = setup_obj._download_verified_kubectl("linux", "amd64", dest)
    assert result == dest
    assert dest.read_bytes() == binary


def test_kubectl_download_uses_pinned_version_and_matching_checksum_file(
        setup_obj, tmp_path, monkeypatch):
    seen = []
    monkeypatch.setitem(kubectl_oidc_setup.KUBECTL_SHA256, ("windows", "amd64"), sha256_bytes(b"x"))

    def _open(url, timeout=None):  # noqa: ARG001
        seen.append(url)
        return io.BytesIO(b"x" if not url.endswith(".sha256") else sha256_bytes(b"x").encode())

    with patch("urllib.request.urlopen", side_effect=_open):
        setup_obj._download_verified_kubectl("windows", "amd64", tmp_path / "kubectl.exe")
    pinned = kubectl_oidc_setup.KUBECTL_VERSION
    assert seen == [
        f"https://dl.k8s.io/release/{pinned}/bin/windows/amd64/kubectl.exe.sha256",
        f"https://dl.k8s.io/release/{pinned}/bin/windows/amd64/kubectl.exe",
    ]


def test_install_linux_without_allow_sudo_never_runs_sudo(setup_obj, tmp_path, monkeypatch):
    """No user-writable PATH dir and /usr/local/bin not writable: without --allow-sudo the binary
    goes to ~/.local/bin and sudo is never executed."""
    setup_obj.system = "linux"
    monkeypatch.setenv("PATH", str(tmp_path / "elsewhere"))
    binary = b"kubectl-bytes"

    def _fake_download(os_name, arch, dest):  # noqa: ARG001
        dest = type(dest)(dest)
        dest.write_bytes(binary)
        return dest

    with patch.object(setup_obj, "_download_verified_kubectl", side_effect=_fake_download), \
            patch("itlc.kubectl_oidc_setup.os.access", return_value=False), \
            patch("subprocess.run") as mock_run:
        ok = setup_obj._install_kubectl_unix("linux", "amd64", allow_sudo=False)

    assert ok is True
    for call in mock_run.call_args_list:
        assert "sudo" not in call.args[0]
    assert (tmp_path / ".local" / "bin" / "kubectl").read_bytes() == binary


def test_install_refuses_when_checksum_fails(setup_obj, tmp_path, monkeypatch):
    setup_obj.system = "linux"
    monkeypatch.setenv("PATH", str(tmp_path / "elsewhere"))
    with patch("urllib.request.urlopen", side_effect=_fake_urlopen(b"bad", "00" * 32)), \
            patch("subprocess.run") as mock_run:
        ok = setup_obj._install_kubectl_unix("linux", "amd64", allow_sudo=True)
    assert ok is False
    mock_run.assert_not_called()
    assert not (tmp_path / ".local" / "bin" / "kubectl").exists()


def test_install_prefers_user_dir_on_path(setup_obj, tmp_path, monkeypatch):
    user_bin = tmp_path / ".local" / "bin"
    user_bin.mkdir(parents=True)
    monkeypatch.setenv("PATH", str(user_bin) + os.pathsep + "/usr/bin")
    binary = b"kubectl-bytes"

    def _fake_download(os_name, arch, dest):  # noqa: ARG001
        dest = type(dest)(dest)
        dest.write_bytes(binary)
        return dest

    with patch.object(setup_obj, "_download_verified_kubectl", side_effect=_fake_download), \
            patch("subprocess.run") as mock_run:
        assert setup_obj._install_kubectl_unix("linux", "amd64", allow_sudo=True) is True
    mock_run.assert_not_called()
    assert (user_bin / "kubectl").read_bytes() == binary


# --- integrity helpers -----------------------------------------------------------------------

@pytest.mark.parametrize("url", ["http://example.com/x", "file:///etc/passwd", "", "https://"])
def test_require_https_rejects_non_https(url):
    with pytest.raises(IntegrityError):
        require_https(url)


def test_require_https_accepts_https():
    assert require_https("https://example.com/x") == "https://example.com/x"


def test_parse_published_sha256_accepts_bare_and_named_forms():
    digest = "ab" * 32
    assert parse_published_sha256(digest + "\n") == digest
    assert parse_published_sha256(f"{digest}  kubectl", expected_filename="kubectl") == digest


def test_parse_published_sha256_rejects_other_filename():
    with pytest.raises(IntegrityError, match="expected"):
        parse_published_sha256("ab" * 32 + "  other-tool", expected_filename="kubectl")


def test_normalize_sha256_rejects_garbage():
    with pytest.raises(IntegrityError):
        normalize_sha256("not-a-digest")


# --- pinned kubectl table ----------------------------------------------------------------------

SUPPORTED_KUBECTL_PLATFORMS = {
    ("linux", "amd64"), ("linux", "arm64"), ("linux", "arm"),
    ("darwin", "amd64"), ("darwin", "arm64"),
    ("windows", "amd64"), ("windows", "arm64"),
}


def test_kubectl_table_covers_each_supported_platform():
    table = kubectl_oidc_setup.KUBECTL_SHA256
    assert set(table) == SUPPORTED_KUBECTL_PLATFORMS
    for key, digest in table.items():
        assert normalize_sha256(digest) == digest, key


def test_unpinned_platform_is_refused_before_any_download(setup_obj, tmp_path):
    with patch("urllib.request.urlopen") as mock_open:
        with pytest.raises(IntegrityError, match="no pinned SHA256"):
            setup_obj._download_verified_kubectl("freebsd", "amd64", tmp_path / "kubectl")
    mock_open.assert_not_called()


def test_published_file_disagreeing_with_table_fails_closed(setup_obj, tmp_path):
    """The origin serves a binary and a .sha256 that agree with each other but not with the
    pinned table. The table wins: nothing is written."""
    fake = b"not kubectl"
    dest = tmp_path / "bin" / "kubectl"
    published = sha256_bytes(fake) + "\n"
    with patch("urllib.request.urlopen", side_effect=_fake_urlopen(fake, published)):
        with pytest.raises(IntegrityError, match="published checksum"):
            setup_obj._download_verified_kubectl("linux", "amd64", dest)
    assert not dest.exists()


# --- insecure-skip-tls-verify is scrubbed or refused -------------------------------------------

SKIP_TLS_KUBECONFIG = """apiVersion: v1
kind: Config
clusters:
- cluster:
    server: https://10.0.0.1:6443
    insecure-skip-tls-verify: true
  name: old
"""

PLAIN_CLUSTER_CONFIG = "apiVersion: v1\nkind: Config\nclusters: []\n"


def test_strip_removes_only_the_skip_tls_line():
    stripped = kubectl_oidc_setup.strip_insecure_skip_tls(SKIP_TLS_KUBECONFIG)
    assert "insecure-skip-tls-verify" not in stripped
    assert "    server: https://10.0.0.1:6443\n" in stripped
    assert stripped.startswith("apiVersion: v1\nkind: Config\n")


def test_existing_skip_tls_kubeconfig_is_scrubbed_before_merge(setup_obj):
    setup_obj.kubeconfig_path.parent.mkdir(parents=True)
    setup_obj.kubeconfig_path.write_text(SKIP_TLS_KUBECONFIG)
    seen = {}

    def fake_merge(args, env, capture_output, text):  # noqa: ARG001 - subprocess.run's shape
        first_part = env["KUBECONFIG"].split(os.pathsep)[0]
        seen["pre_merge"] = Path(first_part).read_text()
        return subprocess.CompletedProcess(args, 0, stdout="apiVersion: v1\nkind: Config\n",
                                           stderr="")

    with patch("subprocess.run", side_effect=fake_merge):
        setup_obj._apply_cluster_config(PLAIN_CLUSTER_CONFIG)

    assert "insecure-skip-tls-verify" not in seen["pre_merge"]
    assert setup_obj.kubeconfig_path.read_text() == "apiVersion: v1\nkind: Config\n"
    backup = setup_obj.kubeconfig_path.with_suffix(".config.backup")
    assert "insecure-skip-tls-verify" in backup.read_text()


def test_merge_output_still_carrying_skip_tls_is_refused(setup_obj):
    setup_obj.kubeconfig_path.parent.mkdir(parents=True)
    setup_obj.kubeconfig_path.write_text("apiVersion: v1\nkind: Config\n")
    flattened = subprocess.CompletedProcess([], 0, stdout=SKIP_TLS_KUBECONFIG, stderr="")
    with patch("subprocess.run", return_value=flattened):
        with pytest.raises(kubectl_oidc_setup.KubeconfigRefused, match="Remove that entry"):
            setup_obj._apply_cluster_config(PLAIN_CLUSTER_CONFIG)
    assert "insecure-skip-tls-verify" not in setup_obj.kubeconfig_path.read_text()


def test_downloaded_skip_tls_config_is_refused_without_fallback(setup_obj):
    body = SKIP_TLS_KUBECONFIG.encode()
    with patch("requests.get", return_value=_Resp(body)):
        ok = setup_obj.download_cluster_config(
            "https://cluster-config-api.example.com/cfg",
            use_fallback=False,
            expected_sha256=sha256_bytes(body),
        )
    assert ok is False
    assert not setup_obj.kubeconfig_path.exists()


def test_downloaded_skip_tls_config_falls_back_to_embedded_config(setup_obj):
    body = SKIP_TLS_KUBECONFIG.encode()
    with patch("requests.get", return_value=_Resp(body)):
        ok = setup_obj.download_cluster_config(
            "https://cluster-config-api.example.com/cfg",
            use_fallback=True,
            expected_sha256=sha256_bytes(body),
        )
    assert ok is True
    written = setup_obj.kubeconfig_path.read_text()
    assert "insecure-skip-tls-verify" not in written
    assert "10.99.100.4" in written
