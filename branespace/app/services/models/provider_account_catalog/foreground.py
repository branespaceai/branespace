from __future__ import annotations

import asyncio
from collections.abc import Iterable
from pathlib import Path

from branespace.app.services.extensions.runtime import load_and_mount_plugin_runtime

from .dtos import ModelProviderAccountCatalogResult
from .queries import list_model_provider_account_catalog_from_mounted_runtime


def list_model_provider_account_catalog_from_local_operator(
    *,
    home: Path | None,
    plugin_source_roots: Iterable[Path],
    provider_id: str,
    max_models: int,
    storage_provider=None,
    native_stats_repository=None,
) -> ModelProviderAccountCatalogResult:
    source_roots = _snapshot_source_roots(plugin_source_roots)
    mounted_runtime = load_and_mount_plugin_runtime(
        home=home,
        plugin_source_roots=source_roots,
        storage_provider=storage_provider,
        native_stats_repository=native_stats_repository,
    )
    try:
        asyncio.run(mounted_runtime.start())
        return list_model_provider_account_catalog_from_mounted_runtime(
            home=home,
            plugin_source_roots=source_roots,
            mounted_runtime=mounted_runtime,
            provider_id=provider_id,
            max_models=max_models,
        )
    finally:
        asyncio.run(mounted_runtime.stop())


def _snapshot_source_roots(source_roots: Iterable[Path]) -> tuple[Path, ...]:
    if isinstance(source_roots, str | bytes | Path):
        raise ValueError("Plugin source roots are unavailable.")
    try:
        return tuple(Path(root).expanduser() for root in source_roots)
    except Exception:
        raise ValueError("Plugin source roots are unavailable.") from None
