"""Private ADR-123 access to one exact mounted plugin-runtime host."""

from __future__ import annotations

from pathlib import Path

from branespace.app.services.extensions.runtime import (
    MountedPluginRuntime,
    PluginRuntimeLoadingResult,
)

__all__: tuple[str, ...] = ()


def _sequential_exact_host_loading_result(
    *,
    mounted_runtime: MountedPluginRuntime,
    app_home: Path,
    source_roots: tuple[Path, ...],
) -> PluginRuntimeLoadingResult | None:
    """Return only the loading result held by the exact ADR-123 host."""

    if type(mounted_runtime) is not MountedPluginRuntime:
        return None
    return mounted_runtime.loading_result_for_host(
        app_home=app_home,
        source_roots=source_roots,
    )


def _sequential_runtime_has_ordinary_provider_handler(
    *,
    loading_result: PluginRuntimeLoadingResult,
    provider_id: str,
    provider_plugin_id: str,
) -> bool:
    """Detect the ordinary handler path forbidden to an ADR-123 worker facet."""

    if (
        type(loading_result) is not PluginRuntimeLoadingResult
        or type(provider_id) is not str
        or not provider_id
        or type(provider_plugin_id) is not str
        or not provider_plugin_id
    ):
        return True
    return any(
        handler.provider_id == provider_id and handler.provider_plugin_id == provider_plugin_id
        for handler in loading_result.provider_handlers
    )
