from __future__ import annotations

import base64
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

from branespace.app.services.extensions.runtime import MountedPluginRuntime
from branespace.app.services.extensions.views.catalog import (
    PluginViewAssetNotFound,
    PluginViewCatalogUnavailable,
    activated_plugin_view_type_value,
    list_activated_plugin_view_types,
    read_activated_plugin_view_asset,
)
from branespace.app.services.extensions.views.file_previews import FilePreviewService
from branespace.app.services.extensions.views.operations import PluginViewOperationService
from branespace.app.services.extensions.views.tool_results import ToolViewResultService
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageProvider
from branespace.surfaces.http.features.extensions.plugin_views.contracts import (
    PluginViewAssetProjection,
    PluginViewEndpointNotFound,
    PluginViewEndpointUnavailable,
    PluginViewTypeCatalogProjection,
)


class AppPluginViewEndpoint:
    def __init__(
        self,
        *,
        app_home: Path,
        plugin_source_roots: Iterable[Path],
        mounted_runtime: MountedPluginRuntime | None = None,
        storage_provider: ConversationStorageProvider,
    ) -> None:
        self._app_home = Path(app_home)
        self._storage_provider = storage_provider
        self._plugin_source_roots = tuple(Path(root) for root in plugin_source_roots)
        self._file_previews = FilePreviewService(
            home=self._app_home,
            source_roots=self._plugin_source_roots,
            mounted_runtime=mounted_runtime,
            storage_provider=storage_provider,
        )
        self._tool_results = ToolViewResultService(
            home=self._app_home,
            source_roots=self._plugin_source_roots,
            mounted_runtime=mounted_runtime,
            storage_provider=storage_provider,
        )
        self._operations = (
            None
            if mounted_runtime is None
            else PluginViewOperationService(
                app_home=self._app_home,
                plugin_source_roots=self._plugin_source_roots,
                storage_provider=self._storage_provider,
                mounted_runtime=mounted_runtime,
            )
        )

    def list_tool_results(self, *, conversation_id):
        try:
            return self._tool_results.list(conversation_id=conversation_id)
        except Exception:
            raise PluginViewEndpointUnavailable("Tool-result views are unavailable.") from None

    def read_tool_result(
        self,
        *,
        conversation_id,
        result_id,
        source_binding_digest,
        view,
        include_record_labels=False,
    ):
        try:
            return self._tool_results.read(
                conversation_id=conversation_id,
                result_id=result_id,
                source_binding_digest=source_binding_digest,
                view=view,
                include_record_labels=include_record_labels,
            )
        except Exception:
            raise PluginViewEndpointUnavailable(
                "This tool-result view is no longer available."
            ) from None

    def invoke_operation(
        self,
        *,
        coordinate: Mapping[str, Any],
        operation_id: str,
        payload: Mapping[str, Any],
        authority_scope: str,
        action_id: str,
    ) -> Mapping[str, Any]:
        if self._operations is None:
            raise PluginViewEndpointUnavailable
        return self._operations.invoke(
            coordinate=coordinate,
            operation_id=operation_id,
            payload=payload,
            authority_scope=authority_scope,
            action_id=action_id,
        )

    def list_file_previews(self, **request):
        try:
            return self._file_previews.offers(**request)
        except Exception as exc:
            raise PluginViewEndpointUnavailable("File previews are unavailable.") from exc

    def read_file_preview(self, **request):
        try:
            return self._file_previews.read(**request)
        except Exception as exc:
            raise PluginViewEndpointUnavailable("File preview is unavailable.") from exc

    def list_view_types(self) -> PluginViewTypeCatalogProjection:
        try:
            views = list_activated_plugin_view_types(
                app_home=self._app_home,
                plugin_source_roots=self._plugin_source_roots,
                storage_provider=self._storage_provider,
            )
        except PluginViewCatalogUnavailable as exc:
            raise PluginViewEndpointUnavailable(str(exc)) from None
        return PluginViewTypeCatalogProjection(
            view_types=tuple(activated_plugin_view_type_value(view) for view in views)
        )

    def read_asset(
        self,
        *,
        declaring_plugin_id: str,
        plugin_version: str,
        view_type_id: str,
        declaration_digest: str,
        manifest_digest: str,
        activation_lifecycle_revision: int,
        runtime_artifact_revision: str,
        asset_role: str,
        path: str,
        size_bytes: int,
        content_digest: str,
        resource_id: str | None = None,
    ) -> PluginViewAssetProjection:
        try:
            result = read_activated_plugin_view_asset(
                app_home=self._app_home,
                plugin_source_roots=self._plugin_source_roots,
                storage_provider=self._storage_provider,
                declaring_plugin_id=declaring_plugin_id,
                plugin_version=plugin_version,
                view_type_id=view_type_id,
                declaration_digest=declaration_digest,
                manifest_digest=manifest_digest,
                activation_lifecycle_revision=activation_lifecycle_revision,
                runtime_artifact_revision=runtime_artifact_revision,
                asset_role=asset_role,
                path=path,
                size_bytes=size_bytes,
                content_digest=content_digest,
                resource_id=resource_id,
            )
        except PluginViewAssetNotFound as exc:
            raise PluginViewEndpointNotFound(str(exc)) from None
        except PluginViewCatalogUnavailable as exc:
            raise PluginViewEndpointUnavailable(str(exc)) from None
        return PluginViewAssetProjection(
            declaring_plugin_id=result.view.declaring_plugin_id,
            plugin_version=result.view.plugin_version,
            view_type_id=result.view.view_type_id,
            declaration_digest=result.view.declaration_digest,
            manifest_digest=result.view.manifest_digest,
            activation_lifecycle_revision=result.view.activation_lifecycle_revision,
            runtime_artifact_revision=result.view.runtime_artifact_revision,
            asset_role=result.asset.role,
            path=result.asset.path,
            size_bytes=result.asset.size_bytes,
            content_digest=result.asset.content_digest,
            bytes_base64=base64.b64encode(result.content).decode("ascii"),
            resource_id=result.asset.resource_id,
        )
