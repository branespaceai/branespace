"""The native app's explicit, inert starter-plugin source catalog."""

from pathlib import Path

from branespace.app.runtime.plugins.sources import discover_source_plugins
from branespace.app.services.onboarding.provider_catalog import (
    onboarding_foundations,
    starter_onboarding_providers,
)

from . import inputs
from .files import DesktopServiceError

CATALOG_DIRECTORY = "plugins"


def starter_plugin_ids() -> frozenset[str]:
    """Select the bundled foundations and providers, including the current host provider."""
    return frozenset(
        item.plugin_id for item in (*onboarding_foundations(), *starter_onboarding_providers())
    )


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
