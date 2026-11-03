from __future__ import annotations

import asyncio
from collections.abc import Iterable
from contextlib import suppress
from pathlib import Path

from branespace.app.runtime.plugins.sources import discover_source_plugins
from branespace.app.runtime.storage.selection import selected_storage_scope
from branespace.app.services.extensions.management.lifecycle.queries import (
    configuration_facts_for_session,
)
from branespace.app.services.extensions.runtime import load_and_mount_plugin_runtime
from branespace.bootstrap.home.paths import resolve_home

from .dtos import SpatialSemanticNeighborhoodQuery, SpatialSemanticNeighborhoodResult
from .queries import SpatialSemanticNeighborhoodService


def query_spatial_semantic_neighborhood_from_local_operator(
    *,
    home: Path | None,
    plugin_source_roots: Iterable[Path],
    query: SpatialSemanticNeighborhoodQuery,
    selected_storage=None,
) -> SpatialSemanticNeighborhoodResult:
    """Run one local query against a started, lifecycle-admitted runtime generation."""

    app_home = resolve_home(home)
    with selected_storage_scope(app_home, selected_storage) as selected:
        storage_provider = selected.conversation_storage()
        statistics = None
        with suppress(Exception):
            statistics = selected.native_statistics_repository()
        with storage_provider.session(readonly=True) as session, session.read_snapshot():
            lifecycle_records, _ = configuration_facts_for_session(session)
        source_roots = _lifecycle_aligned_source_roots(
            lifecycle_records=lifecycle_records,
            source_roots=_snapshot_source_roots(plugin_source_roots),
        )
        mounted_runtime = load_and_mount_plugin_runtime(
            home=app_home,
            plugin_source_roots=source_roots,
            storage_provider=storage_provider,
            native_stats_repository=statistics,
            memory_native_vector_layouts=selected.memory_native_vector_layouts(),
        )
        try:
            asyncio.run(mounted_runtime.start())
            return SpatialSemanticNeighborhoodService(
                app_home=app_home,
                plugin_source_roots=source_roots,
                runtime_loading_result=mounted_runtime.loading_result,
                storage_provider=storage_provider,
            ).query(query)
        finally:
            asyncio.run(mounted_runtime.stop())


def _snapshot_source_roots(source_roots: Iterable[Path]) -> tuple[Path, ...]:
    if isinstance(source_roots, str | bytes | Path):
        raise ValueError("Plugin source roots are unavailable.")
    try:
        return tuple(Path(root).expanduser() for root in source_roots)
    except Exception:
        raise ValueError("Plugin source roots are unavailable.") from None


def _lifecycle_aligned_source_roots(
    *,
    lifecycle_records,
    source_roots: tuple[Path, ...],
) -> tuple[Path, ...]:
    """Use the equivalent explicit root spelling that matches durable lifecycle identity."""

    if not lifecycle_records:
        return source_roots
    lifecycle_manifest_paths = frozenset(record.manifest_path for record in lifecycle_records)
    aligned_roots: list[Path] = []
    for root in source_roots:
        try:
            resolved_root = root.resolve()
        except OSError:
            aligned_roots.append(root)
            continue
        if resolved_root == root:
            aligned_roots.append(root)
            continue

        raw_matches = _lifecycle_manifest_match_count(
            source_root=root,
            lifecycle_manifest_paths=lifecycle_manifest_paths,
        )
        resolved_matches = _lifecycle_manifest_match_count(
            source_root=resolved_root,
            lifecycle_manifest_paths=lifecycle_manifest_paths,
        )
        aligned_roots.append(resolved_root if resolved_matches > raw_matches else root)
    return tuple(aligned_roots)


def _lifecycle_manifest_match_count(
    *,
    source_root: Path,
    lifecycle_manifest_paths: frozenset[str],
) -> int:
    discovery = discover_source_plugins((source_root,))
    return sum(record.manifest_path in lifecycle_manifest_paths for record in discovery.records)


__all__ = ("query_spatial_semantic_neighborhood_from_local_operator",)
