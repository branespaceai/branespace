"""The native app's explicit, inert starter-plugin source catalog."""

import json
import sys
from functools import lru_cache
from pathlib import Path

from branespace.app.runtime.plugins.sources import discover_source_plugins
from branespace.app.services.onboarding.provider_catalog import (
    onboarding_foundations,
    starter_onboarding_providers,
)
from branespace.kernel.domain.tools.remote.operations import CATALOG_CALLER_PLUGIN_ID

from . import inputs
from .files import DesktopServiceError

CATALOG_DIRECTORY = "plugins"


def starter_plugin_ids() -> frozenset[str]:
    """Bundle the catalog caller for explicit activation outside first-run setup."""
    onboarding = frozenset(
        item.plugin_id for item in (*onboarding_foundations(), *starter_onboarding_providers())
    )
    return onboarding | {CATALOG_CALLER_PLUGIN_ID}


def catalog_roots(resources: Path) -> tuple[Path, ...]:
    """Check source availability without installation, imports or activation.

    These are trusted local bundle sources, not authenticated registry downloads.
    Normal plugin admission still owns runtime bytes, permissions and activation.
    """
    root = resources / CATALOG_DIRECTORY
    try:
        inputs.catalog_tree(root)
        for group in ("stewards", "runtimes"):
            inputs.directory(root / group)
    except (DesktopServiceError, OSError) as error:
        raise DesktopServiceError("app_plugin_catalog_unavailable") from error
    discovery = discover_source_plugins((root,))
    if (
        discovery.errors
        or discovery.conflicts
        or {record.manifest.id for record in discovery.records} != starter_plugin_ids()
    ):
        raise DesktopServiceError("app_plugin_catalog_unavailable")
    return (root,)


def packaged_catalog_path() -> Path:
    """Return a location hint only. The path alone never establishes provenance."""
    from .selection import runtime_path

    return runtime_path(sys.prefix).parent / CATALOG_DIRECTORY


def _inventory_directories(root: Path, lock: dict) -> frozenset[Path]:
    from branespace.app.runtime.web_shell.installed_core import capture_release_file

    # Release verification bound the inventory. Check the same bytes when reopening
    # it for the paths, and bind actual manifests rather than trusting path names.
    captured = capture_release_file(root.parent / "starter-plugins.json", role="Starter inventory")
    if captured.sha256 != lock["artifacts"]["starter_inventory"]["sha256"]:
        return frozenset()
    inventory = json.loads(captured.contents)
    if set(inventory["plugins"]) != starter_plugin_ids():
        return frozenset()
    directories = set()
    for plugin_id, entry in inventory["plugins"].items():
        relative = entry["catalog_path"]
        if relative not in (f"stewards/{plugin_id}", f"runtimes/{plugin_id}"):
            return frozenset()
        directory = root / relative
        manifest = capture_release_file(directory / "plugin.json", role="Starter manifest")
        claim = inventory["files"][f"{CATALOG_DIRECTORY}/{relative}/plugin.json"]
        if manifest.sha256 != claim["sha256"]:
            return frozenset()
        directories.add(directory)
    return frozenset(directories)


def _verified_directories(root: Path, home: Path | None) -> frozenset[Path]:
    from branespace.app.runtime.web_shell import installed_core, release_custody
    from branespace.bootstrap.home import installed_runtime

    from . import application, selection

    try:
        # Discovery needs no home. app_spec only tests the control address length
        # for that argument, so use the drive anchor without consulting user state.
        spec = application.app_spec(root.parent, home if home is not None else Path(root.anchor))
        if home is not None:
            metadata = installed_runtime.load_installed_runtime_metadata(home)
            if metadata is None:
                return frozenset()
            # Core can start before foreground registration or while re-pairing.
            # A saved choice constrains identity but cannot supply the catalog.
            paths = selection.paths_for(home)
            try:
                saved = selection.load(paths)
            except FileNotFoundError:
                saved = None
            if saved is not None and saved != selection.DesktopSelection(
                spec, metadata.installation_id, selection.runtime_path(sys.executable)
            ):
                return frozenset()

        release = release_custody.verify_web_shell_release(
            **{key: getattr(spec, key) for key in application.RELEASE_FILES},
            expected_compatibility_record_sha256=spec.expected_compatibility_record_sha256,
        )
        # Only desktop release verification also binds the runtime and starter inventory.
        lock = json.loads(release.compatibility_lock.contents)
        if lock.get("schema_id") != installed_core.DESKTOP_RELEASE_INPUTS_SCHEMA_ID:
            return frozenset()
        return _inventory_directories(root, lock)
    except (
        DesktopServiceError,
        installed_core.WebShellReleaseError,
        installed_runtime.InstalledRuntimeMetadataError,
        OSError,
        RecursionError,
        KeyError,
        TypeError,
        ValueError,
    ):
        return frozenset()


@lru_cache(maxsize=1)
def _discovery_directories(root: Path) -> frozenset[Path]:
    return _verified_directories(root, None)


def verified_starter_directories() -> frozenset[Path]:
    """Inert discovery metadata only. Never authorize installation from this cache."""
    if Path(sys.prefix).name != "runtime":
        return frozenset()
    return _discovery_directories(packaged_catalog_path())


def verified_starter_catalog(home: Path) -> Path | None:
    """Recheck the running desktop and this installation for each replacement."""
    if Path(sys.prefix).name != "runtime" or not isinstance(home, Path) or not home.is_absolute():
        return None
    root = packaged_catalog_path()
    return root if _verified_directories(root, home) else None
