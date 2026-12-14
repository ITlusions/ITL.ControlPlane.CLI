"""ReleaseSource: plugin wheels from GitHub release assets, pinned by tag and sha256."""

import pytest

from itlc import plugin_manager

DIGEST = "a" * 64
ENTRY = {
    "name": "argocd",
    "distribution": "spot-cli-argocd",
    "path": "plugins/argocd",
    "release": {
        "repository": "ITlusions/ITL.ControlPlane.CLI.Plugins",
        "asset": "spot_cli_argocd-1.2.3-py3-none-any.whl",
        "sha256": DIGEST,
    },
}


def test_requirement_points_at_the_pinned_release_asset_with_its_digest():
    source = plugin_manager.ReleaseSource("v1.2.3")
    requirement, extra = source.requirement({}, ENTRY)
    assert requirement == (
        "spot-cli-argocd @ https://github.com/ITlusions/ITL.ControlPlane.CLI.Plugins/"
        f"releases/download/v1.2.3/spot_cli_argocd-1.2.3-py3-none-any.whl#sha256={DIGEST}"
    )
    assert extra == []


@pytest.mark.parametrize("tag", ["main", "", None, "v1.2", "1.2.3", "../v1.2.3"])
def test_branch_names_and_malformed_tags_are_refused(tag):
    with pytest.raises(ValueError):
        plugin_manager.ReleaseSource(tag)


def test_entry_without_release_metadata_is_refused():
    entry = {"name": "argocd", "distribution": "spot-cli-argocd", "path": "plugins/argocd"}
    with pytest.raises(RuntimeError, match="no release metadata"):
        plugin_manager.ReleaseSource("v1.2.3").requirement({}, entry)


def test_asset_with_a_path_separator_is_refused():
    entry = {**ENTRY, "release": {**ENTRY["release"], "asset": "../evil.whl"}}
    with pytest.raises(RuntimeError, match="invalid release entry"):
        plugin_manager.ReleaseSource("v1.2.3").requirement({}, entry)


@pytest.mark.parametrize("digest", ["", "abc", "G" * 64, "A" * 64])
def test_malformed_digest_is_refused(digest):
    entry = {**ENTRY, "release": {**ENTRY["release"], "sha256": digest}}
    with pytest.raises(RuntimeError, match="invalid release entry"):
        plugin_manager.ReleaseSource("v1.2.3").requirement({}, entry)
