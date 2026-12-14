"""Setup tokens never go on argv and are never printed. kubectl is mocked; the token travels in a
temporary kubeconfig (mode 600) that is removed after use. Files live under tmp_path."""

import json
import os
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

from itlc import server_onboarding
from itlc.server_onboarding import (
    apply_cluster_setup,
    apply_cluster_setup_from_file,
    display_setup_instructions,
    save_token_locally,
)

TOKEN = "setup-secret-token-7f3a9c"
CURRENT_CONFIG = {
    "clusters": [{"name": "dev-cluster", "cluster": {"server": "https://10.0.0.1:6443"}}],
    "contexts": [{"name": "dev-cluster", "context": {"cluster": "dev-cluster", "user": "admin"}}],
}


class _FakeKubectl:
    """Stands in for subprocess.run: answers `kubectl config view` and records the apply call."""

    def __init__(self, apply_returncode=0):
        self.apply_returncode = apply_returncode
        self.calls = []
        self.kubeconfig_path = None
        self.kubeconfig_text = None
        self.kubeconfig_mode = None

    def __call__(self, args, **kwargs):  # noqa: ARG002
        self.calls.append(list(args))
        if "view" in args:
            stdout = json.dumps(CURRENT_CONFIG)
            return subprocess.CompletedProcess(args, 0, stdout=stdout, stderr="")
        kubeconfig_arg = next(a for a in args if a.startswith("--kubeconfig="))
        self.kubeconfig_path = Path(kubeconfig_arg.split("=", 1)[1])
        self.kubeconfig_text = self.kubeconfig_path.read_text()
        if os.name != "nt":
            self.kubeconfig_mode = self.kubeconfig_path.stat().st_mode & 0o777
        return subprocess.CompletedProcess(args, self.apply_returncode, stdout="", stderr="")


def test_apply_never_puts_token_on_argv(capsys):
    fake = _FakeKubectl()
    with patch("itlc.server_onboarding.subprocess.run", side_effect=fake):
        assert apply_cluster_setup(TOKEN) is True

    for call in fake.calls:
        assert all(TOKEN not in arg for arg in call), call
        assert not any(arg.startswith("--token") for arg in call), call
    out, err = capsys.readouterr()
    assert TOKEN not in out and TOKEN not in err


def test_token_travels_in_temporary_kubeconfig_only():
    fake = _FakeKubectl()
    with patch("itlc.server_onboarding.subprocess.run", side_effect=fake):
        apply_cluster_setup(TOKEN)

    config = json.loads(fake.kubeconfig_text)
    assert config["users"][0]["user"]["token"] == TOKEN
    assert config["current-context"] == config["contexts"][0]["name"]
    assert config["clusters"][0]["cluster"]["server"] == "https://10.0.0.1:6443"
    # Only the setup user is kept, not the admin entry from the current kubeconfig.
    assert [u["name"] for u in config["users"]] == [server_onboarding.SETUP_KUBECONFIG_USER]


@pytest.mark.skipif(os.name == "nt", reason="POSIX file modes only")
def test_temporary_kubeconfig_is_mode_600():
    fake = _FakeKubectl()
    with patch("itlc.server_onboarding.subprocess.run", side_effect=fake):
        apply_cluster_setup(TOKEN)
    assert fake.kubeconfig_mode == 0o600


def test_temporary_kubeconfig_removed_after_apply():
    fake = _FakeKubectl()
    with patch("itlc.server_onboarding.subprocess.run", side_effect=fake):
        apply_cluster_setup(TOKEN)
    assert fake.kubeconfig_path is not None
    assert not fake.kubeconfig_path.exists()
    assert not fake.kubeconfig_path.parent.exists()


def test_temporary_kubeconfig_removed_when_apply_fails():
    fake = _FakeKubectl(apply_returncode=1)
    with patch("itlc.server_onboarding.subprocess.run", side_effect=fake):
        assert apply_cluster_setup(TOKEN) is False
    assert not fake.kubeconfig_path.exists()


def test_empty_token_is_refused_without_running_kubectl():
    with patch("itlc.server_onboarding.subprocess.run") as mock_run:
        assert apply_cluster_setup("") is False
    mock_run.assert_not_called()


def test_apply_from_file_reads_token_and_stays_argv_free(tmp_path, capsys):
    token_file = tmp_path / "cluster.token"
    token_file.write_text(TOKEN + "\n")
    fake = _FakeKubectl()
    with patch("itlc.server_onboarding.subprocess.run", side_effect=fake):
        assert apply_cluster_setup_from_file(token_file) is True
    assert json.loads(fake.kubeconfig_text)["users"][0]["user"]["token"] == TOKEN
    for call in fake.calls:
        assert all(TOKEN not in arg for arg in call)
    out, err = capsys.readouterr()
    assert TOKEN not in out and TOKEN not in err


@pytest.mark.parametrize("location", ["local", "remote", "terraform"])
def test_setup_instructions_never_print_token(location, tmp_path, capsys):
    token_file = tmp_path / "cluster.token"
    display_setup_instructions(location, token_file, "dev-cluster")
    out, err = capsys.readouterr()
    assert TOKEN not in out and TOKEN not in err
    assert str(token_file) in out
    assert "--token=" not in out


def test_setup_instructions_read_token_from_file_command(tmp_path, capsys):
    token_file = tmp_path / "cluster.token"
    display_setup_instructions("local", token_file, "dev-cluster")
    out, _ = capsys.readouterr()
    assert "python -m itlc.server_onboarding apply --token-file" in out


def test_save_token_locally_writes_private_file(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    token_file = save_token_locally(TOKEN, "dev-cluster")
    assert token_file.read_text() == TOKEN
    if os.name != "nt":
        assert token_file.stat().st_mode & 0o777 == 0o600


def test_cli_apply_reads_token_from_file_not_argv(tmp_path, capsys):
    token_file = tmp_path / "cluster.token"
    token_file.write_text(TOKEN)
    fake = _FakeKubectl()
    with patch("itlc.server_onboarding.subprocess.run", side_effect=fake):
        code = server_onboarding.main(["apply", "--token-file", str(token_file)])
    assert code == 0
    for call in fake.calls:
        assert all(TOKEN not in arg for arg in call)
    out, err = capsys.readouterr()
    assert TOKEN not in out and TOKEN not in err


def test_cli_apply_with_stdin_token(monkeypatch, capsys):
    monkeypatch.setattr(sys, "stdin", type("S", (), {"read": lambda self: TOKEN + "\n"})())
    fake = _FakeKubectl()
    with patch("itlc.server_onboarding.subprocess.run", side_effect=fake):
        assert server_onboarding.main(["apply", "--token-stdin"]) == 0
    assert json.loads(fake.kubeconfig_text)["users"][0]["user"]["token"] == TOKEN
    out, err = capsys.readouterr()
    assert TOKEN not in out and TOKEN not in err
