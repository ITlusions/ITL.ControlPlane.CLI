"""
List, install and load itlc plugins - from an index (git repo or local checkout) or a package
registry, discovered at runtime via the `itlc.plugins` (and `itlc.hooks`) entry-point groups.

A plugin is an independently-versioned Python package with its own pyproject.toml declaring an
entry point; itlc itself has no built-in knowledge of any specific plugin name. GitSource and
RegistrySource are concrete itl_controlplane_sdk.plugin.PluginSource implementations - installing
from a git repo/local checkout, or from a package registry, respectively.
"""

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from importlib.metadata import PackageNotFoundError, entry_points
from importlib.metadata import version as distribution_version
from pathlib import Path
from typing import Optional

from itl_controlplane_sdk.models import PluginEntry, PluginIndex
from itl_controlplane_sdk.plugin import PluginSource

DEFAULT_INDEX = "https://github.com/ITlusions/ITL.ControlPlane.CLI.Plugins.git"
INDEX_ENV = "ITLC_PLUGIN_INDEX"
REGISTRY_ENV = "ITLC_REGISTRY_URL"
PLUGIN_GROUP = "itlc.plugins"
HOOK_GROUP = "itlc.hooks"
METADATA_FILE = "metadata.json"


def default_index() -> str:
    return os.environ.get(INDEX_ENV, DEFAULT_INDEX)


def _read_index(root: Path) -> PluginIndex:
    path = root / METADATA_FILE
    if not path.is_file():
        raise RuntimeError(f"{METADATA_FILE} not found in {root}")
    index = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(index.get("plugins"), list):
        raise RuntimeError(f"{METADATA_FILE} has no plugins list")
    return index


# A pinned ref is a release tag (v1.2.3) or a full commit SHA. Branch names such as "main" move,
# so they are refused: a plugin install must always resolve to the same code.
_PINNED_TAG = re.compile(r"^v\d+\.\d+\.\d+[0-9A-Za-z.+-]*$")
_COMMIT_SHA = re.compile(r"^[0-9a-f]{40}$")


def validate_pinned_ref(ref: str) -> str:
    if _PINNED_TAG.match(ref or "") or _COMMIT_SHA.match(ref or ""):
        return ref
    raise RuntimeError(
        f"plugin ref {ref!r} is not pinned - use a release tag such as v1.2.3 or a full "
        "40-character commit SHA, not a branch name"
    )


def _git_clone(source: str, checkout: str, ref: Optional[str]) -> None:
    """Clone `source` into `checkout`. The '--' stops git reading the URL as an option, and a
    pinned ref is checked out so the index comes from that exact revision."""
    if ref and _COMMIT_SHA.match(ref):
        subprocess.run(["git", "clone", "--quiet", "--", source, checkout], check=True)
        subprocess.run(["git", "-C", checkout, "checkout", "--quiet", ref], check=True)
        return
    command = ["git", "clone", "--depth", "1", "--quiet"]
    if ref:
        command += ["--branch", ref]
    subprocess.run([*command, "--", source, checkout], check=True)


def _fetch_index(source: str, ref: Optional[str] = None) -> PluginIndex:
    """Return the parsed metadata.json from a local directory or a git repository URL."""
    local = Path(source)
    if local.is_dir():
        return _read_index(local)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as checkout:
        _git_clone(source, checkout, ref)
        return _read_index(Path(checkout))


def load_index(source: str, ref: Optional[str] = None) -> PluginIndex:
    return _fetch_index(source, ref)


def find_plugin(index: PluginIndex, name: str) -> PluginEntry:
    for entry in index["plugins"]:
        if entry.get("name") == name:
            return entry
    raise RuntimeError(f"no plugin named {name!r} in the index; run 'itlc plugins available'")


def is_installed(distribution: str) -> bool:
    try:
        distribution_version(distribution)
    except PackageNotFoundError:
        return False
    return True


def list_available(index_source: str) -> list:
    """Returns [(name, version, installed, description), ...] for every plugin in the index."""
    index = load_index(index_source)
    return [
        (
            entry["name"],
            entry.get("version", "?"),
            is_installed(entry["distribution"]),
            entry.get("description", ""),
        )
        for entry in index["plugins"]
    ]


def list_loaded() -> list:
    """Returns [(name, entry_point_value), ...] for every itlc.plugins entry point actually
    importable right now - this is what itlc itself loads into the CLI at startup."""
    return [(ep.name, ep.value) for ep in entry_points(group=PLUGIN_GROUP)]


class GitSource(PluginSource):
    """Install a plugin straight from the index's own git repository - no package registry
    involved."""

    def __init__(self, ref: str):
        self.ref = validate_pinned_ref(ref)

    def requirement(self, index: PluginIndex, entry: PluginEntry) -> tuple[str, list[str]]:
        url = f"git+{index['repository']}@{self.ref}#subdirectory={entry['path']}"
        return f"{entry['distribution']} @ {url}", []


class ReleaseSource(PluginSource):
    """Install a plugin's wheel from a GitHub release asset. The index entry names the repository
    and the asset, and pins its sha256; pip refuses the file if the digest does not match. The
    release tag is the only thing the user chooses, and it must be a release tag, not a branch."""

    def __init__(self, release_tag: str):
        if not _PINNED_TAG.match(release_tag or ""):
            raise ValueError(
                f"release tag {release_tag!r} is not a release tag - use a tag such as v1.2.3"
            )
        self.release_tag = release_tag

    def requirement(self, index: PluginIndex, entry: PluginEntry) -> tuple[str, list[str]]:
        release = entry.get("release")
        if not release:
            raise RuntimeError(
                f"plugin '{entry['name']}' has no release metadata in the index; "
                "use --source git or --source registry"
            )
        repository, asset, digest = release["repository"], release["asset"], release["sha256"]
        if "/" in asset or not re.fullmatch(r"[0-9a-f]{64}", digest):
            raise RuntimeError(f"plugin '{entry['name']}' has an invalid release entry")
        url = (
            f"https://github.com/{repository}/releases/download/{self.release_tag}/{asset}"
            f"#sha256={digest}"
        )
        return f"{entry['distribution']} @ {url}", []


class RegistrySource(PluginSource):
    """Install a plugin's published package from a (optionally custom) package registry."""

    def __init__(self, registry_url: Optional[str]):
        self.registry_url = registry_url

    def requirement(self, index: PluginIndex, entry: PluginEntry) -> tuple[str, list[str]]:
        package = entry.get("registry", {}).get("package") or entry["distribution"]
        return package, (["--index-url", self.registry_url] if self.registry_url else [])


def _pip_install(arguments: list) -> int:
    result = subprocess.run(
        [sys.executable, "-m", "pip", "--version"], capture_output=True, check=False
    )
    has_pip = result.returncode == 0
    if has_pip:
        command = [sys.executable, "-m", "pip", "install", *arguments]
    elif shutil.which("uv"):
        command = ["uv", "pip", "install", "--python", sys.executable, *arguments]
    else:
        raise RuntimeError("neither pip nor uv is available in this environment")
    return subprocess.run(command, check=False).returncode


def install(index_source: str, name: str, source: PluginSource, source_name: str) -> int:
    index = load_index(index_source, getattr(source, "ref", None))
    entry = find_plugin(index, name)
    requirement, extra = source.requirement(index, entry)
    print(f"installing {entry['distribution']} from {source_name}", file=sys.stderr)
    return _pip_install([requirement, *extra])


def load_installed_plugins(cli_group) -> None:
    """Registers every installed itlc.plugins entry point as a subcommand of `cli_group`.
    A plugin that fails to import (missing optional dependency, broken install) is skipped
    with a warning rather than crashing the whole CLI."""
    for ep in entry_points(group=PLUGIN_GROUP):
        try:
            command = ep.load()
        except Exception as exc:  # noqa: BLE001 - a broken plugin must not break the whole CLI
            print(
                f"Warning: plugin '{ep.name}' failed to load ({exc}) - run 'itlc plugins list'",
                file=sys.stderr,
            )
            continue
        cli_group.add_command(command, name=ep.name)
