from __future__ import annotations

import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch, sentinel

import branespace.app.services.relevance.spatial_neighborhoods.foreground as foreground
from branespace.app.services.relevance.spatial_neighborhoods import (
    SpatialSemanticNeighborhoodQuery,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN

APP_HOME = Path("/tmp/spatial-semantic-neighborhood-foreground-home")
SOURCE_ROOT = Path("/tmp/spatial-semantic-neighborhood-foreground-plugins")
FOCUS_SESSION_ID = "bba74cb5-8104-4732-a9d0-63fd624b88b2"


class SpatialSemanticNeighborhoodForegroundTests(unittest.TestCase):
    def test_query_starts_one_runtime_passes_loading_result_and_always_stops(self) -> None:
        runtime = _Runtime()
        query = _query()
        with (
            patch.object(
                foreground,
                "load_and_mount_plugin_runtime",
                return_value=runtime,
            ) as loader,
            patch.object(foreground, "SpatialSemanticNeighborhoodService") as service,
        ):
            service.return_value.query.return_value = sentinel.result

            result = foreground.query_spatial_semantic_neighborhood_from_local_operator(
                home=APP_HOME,
                plugin_source_roots=(SOURCE_ROOT,),
                query=query,
            )

        self.assertIs(result, sentinel.result)
        self.assertEqual((runtime.start_count, runtime.stop_count), (1, 1))
        loader.assert_called_once_with(
            home=APP_HOME.resolve(),
            plugin_source_roots=(SOURCE_ROOT,),
        )
        service.assert_called_once_with(
            app_home=APP_HOME.resolve(),
            plugin_source_roots=(SOURCE_ROOT,),
            runtime_loading_result=sentinel.loading_result,
        )
        service.return_value.query.assert_called_once_with(query)

    def test_relative_source_root_uses_equivalent_absolute_lifecycle_coordinate(
        self,
    ) -> None:
        source_root = Path("plugins")
        resolved_root = source_root.resolve()
        absolute_manifest = str(resolved_root / "example" / "plugin.json")
        with (
            patch.object(
                foreground,
                "lifecycle_records_for_home",
                return_value=(
                    (SimpleNamespace(manifest_path=absolute_manifest),),
                    None,
                ),
            ),
            patch.object(
                foreground,
                "discover_source_plugins",
                side_effect=lambda roots: _discovery_for(
                    roots,
                    raw_manifest="plugins/example/plugin.json",
                    absolute_manifest=absolute_manifest,
                ),
            ),
        ):
            aligned = foreground._lifecycle_aligned_source_roots(
                app_home=APP_HOME,
                source_roots=(source_root,),
            )

        self.assertEqual(aligned, (resolved_root,))

    def test_relative_lifecycle_coordinate_is_preserved(self) -> None:
        source_root = Path("plugins")
        relative_manifest = "plugins/example/plugin.json"
        with (
            patch.object(
                foreground,
                "lifecycle_records_for_home",
                return_value=(
                    (SimpleNamespace(manifest_path=relative_manifest),),
                    None,
                ),
            ),
            patch.object(
                foreground,
                "discover_source_plugins",
                side_effect=lambda roots: _discovery_for(
                    roots,
                    raw_manifest=relative_manifest,
                    absolute_manifest=str(source_root.resolve() / "example" / "plugin.json"),
                ),
            ),
        ):
            aligned = foreground._lifecycle_aligned_source_roots(
                app_home=APP_HOME,
                source_roots=(source_root,),
            )

        self.assertEqual(aligned, (source_root,))

    def test_query_failure_still_stops_started_runtime(self) -> None:
        runtime = _Runtime()
        with (
            patch.object(
                foreground,
                "load_and_mount_plugin_runtime",
                return_value=runtime,
            ),
            patch.object(
                foreground,
                "SpatialSemanticNeighborhoodService",
                side_effect=RuntimeError("private failure"),
            ),
            self.assertRaisesRegex(RuntimeError, "private failure"),
        ):
            foreground.query_spatial_semantic_neighborhood_from_local_operator(
                home=APP_HOME,
                plugin_source_roots=(SOURCE_ROOT,),
                query=_query(),
            )

        self.assertEqual((runtime.start_count, runtime.stop_count), (1, 1))


class _Runtime:
    loading_result = sentinel.loading_result

    def __init__(self) -> None:
        self.start_count = 0
        self.stop_count = 0

    async def start(self) -> None:
        self.start_count += 1

    async def stop(self) -> None:
        self.stop_count += 1


def _discovery_for(
    roots: object,
    *,
    raw_manifest: str,
    absolute_manifest: str,
) -> SimpleNamespace:
    (root,) = tuple(roots)
    manifest_path = absolute_manifest if Path(root).is_absolute() else raw_manifest
    return SimpleNamespace(
        records=(SimpleNamespace(manifest_path=manifest_path),),
    )


def _query() -> SpatialSemanticNeighborhoodQuery:
    return SpatialSemanticNeighborhoodQuery(
        focus_session_id=FOCUS_SESSION_ID,
        focus_turn_id=None,
        max_neighbors=4,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
    )


if __name__ == "__main__":
    unittest.main()
