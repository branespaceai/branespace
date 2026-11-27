from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Protocol


class PluginViewEndpointInvalid(ValueError):
    pass


class PluginViewEndpointNotFound(LookupError):
    pass


class PluginViewEndpointUnavailable(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class PluginViewTypeCatalogProjection:
    view_types: tuple[Mapping[str, Any], ...]


@dataclass(frozen=True, slots=True)
class PluginViewAssetProjection:
    declaring_plugin_id: str
    plugin_version: str
    view_type_id: str
    declaration_digest: str
    manifest_digest: str
    activation_lifecycle_revision: int
    runtime_artifact_revision: str
    asset_role: str
    path: str
    size_bytes: int
    content_digest: str
    bytes_base64: str
    resource_id: str | None = None


class PluginViewEndpoint(Protocol):
    def list_file_previews(
        self, *, conversation_id: str, turn_ids: list[str]
    ) -> Mapping[str, Any]: ...

    def read_file_preview(
        self,
        *,
        conversation_id: str,
        turn_id: str,
        version_id: str,
        sha256: str,
        view: Mapping[str, Any],
    ) -> bytes: ...

    def list_tool_results(self, *, conversation_id: str) -> Mapping[str, Any]: ...

    def read_tool_result(
        self,
        *,
        conversation_id: str,
        result_id: str,
        source_binding_digest: str,
        view: Mapping[str, Any],
        include_record_labels: bool = False,
    ) -> Mapping[str, Any]: ...

    def invoke_operation(
        self,
        *,
        coordinate: Mapping[str, Any],
        operation_id: str,
        payload: Mapping[str, Any],
        authority_scope: str,
        action_id: str,
    ) -> Mapping[str, Any]: ...

    def list_view_types(self) -> PluginViewTypeCatalogProjection: ...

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
    ) -> PluginViewAssetProjection: ...
