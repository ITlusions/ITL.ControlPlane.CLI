"""
List, install and load itlc plugins - from an index (git repo or local checkout) or a package
registry, discovered at runtime via the `itlc.plugins` (and `itlc.hooks`) entry-point groups.

Same pattern as spot-cli's plugin system (see spotinfo-cli-plugins / spot_cli.plugin_manager) -
a plugin is an independently-versioned Python package with its own pyproject.toml declaring an
entry point; itlc itself has no built-in knowledge of any specific plugin name. GitSource and
RegistrySource mirror spot-cli's exactly, as concrete itl_controlplane_sdk.plugin.PluginSource
implementations.
"""

import json
import os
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


def _fetch_index(source: str) -> PluginIndex:
    """Return the parsed metadata.json from a local directory or a git repository URL."""
    local = Path(source)
    if local.is_dir():
        return _read_index(local)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as checkout:
        subprocess.run(["git", "clone", "--depth", "1", "--quiet", source, checkout], check=True)
        return _read_index(Path(checkout))


def load_index(source: str) -> PluginIndex:
    return _fetch_index(source)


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
    involved. Mirrors spot_cli.plugin_manager.GitSource exactly."""

    def __init__(self, ref: str):
        self.ref = ref

    def requirement(self, index: PluginIndex, entry: PluginEntry) -> tuple[str, list[str]]:
        url = f"git+{index['repository']}@{self.ref}#subdirectory={entry['path']}"
        return f"{entry['distribution']} @ {url}", []


class RegistrySource(PluginSource):
    """Install a plugin's published package from a (optionally custom) package registry.
    Mirrors spot_cli.plugin_manager.RegistrySource exactly."""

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
    index = load_index(index_source)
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
