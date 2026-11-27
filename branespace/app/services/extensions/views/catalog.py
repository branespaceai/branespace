from __future__ import annotations

import json
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from branespace.app.runtime.plugins.artifacts import (
    PluginRuntimeArtifactError,
    snapshot_plugin_runtime_artifact_stage,
)
from branespace.app.runtime.plugins.sources import (
    discover_activation_manifest_candidates,
    discover_source_plugins,
)
from branespace.app.services.extensions.runtime.loading.storage import selected_runtime_facts
from branespace.app.services.extensions.views.assets import (
    PluginViewAssetValidationError,
    VerifiedPluginViewAsset,
    validate_plugin_view_artifact_snapshot,
)
from branespace.kernel.domain.extensions.domain_records import (
    domain_record_declaration_digest,
)
from branespace.kernel.domain.extensions.plugin_views import (
    MAX_ACTIVATED_PLUGIN_VIEW_TYPES,
    MAX_PLUGIN_VIEW_TYPE_CATALOG_BYTES,
    PluginViewAgentAccess,
    PluginViewFileSubject,
    PluginViewOperationDeclaration,
    PluginViewToolResultAccessDeclaration,
    PluginViewTypeDeclaration,
    ViewTypeValidationError,
    tool_result_access_manifest_value,
    view_operation_manifest_value,
    view_type_declaration_digest,
)
from branespace.kernel.domain.extensions.runtime_artifacts import (
    RuntimeArtifactValidationError,
)
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.extensions.configuration import PluginConfigurationStorageError
from branespace.kernel.ports.extensions.runtime_storage import PluginRuntimeStorageProvider
from branespace.kernel.services.extensions.plugins.activated_contracts import (
    ActivatedPluginManifest,
    currently_activated_plugin_manifests,
)

MAX_PLUGIN_VIEW_PLUGIN_NAME_BYTES = 128
MAX_PLUGIN_VIEW_PLUGIN_VERSION_BYTES = 128


class PluginViewCatalogUnavailable(RuntimeError):
    """Raised when the current activated view coordinate cannot be proven."""


class PluginViewAssetNotFound(LookupError):
    pass


class _PluginViewProjectionInvalid(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class PluginViewAssetCoordinate:
    role: str
    path: str
    size_bytes: int
    content_digest: str
    resource_id: str | None = None


@dataclass(frozen=True, slots=True)
class PluginViewRecordAccessCoordinate:
    record_type_id: str
    declaration_digest: str
    operations: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class PluginViewSubjectAccessCoordinate:
    kind: str
    record_type_id: str
    declaration_digest: str


@dataclass(frozen=True, slots=True)
class ActivatedPluginViewType:
    declaring_plugin_id: str
    plugin_name: str
    plugin_version: str
    view_type_id: str
    title: str
    description: str
    declaration_digest: str
    manifest_digest: str
    activation_lifecycle_revision: int
    runtime_artifact_revision: str
    assets: tuple[PluginViewAssetCoordinate, ...]
    record_access: tuple[PluginViewRecordAccessCoordinate, ...]
    bridge_version: int = 1
    placement: str = "workspace"
    operation_access: tuple[PluginViewOperationDeclaration, ...] = ()
    subject_access: tuple[PluginViewSubjectAccessCoordinate | PluginViewFileSubject, ...] = ()
    tool_result_access: PluginViewToolResultAccessDeclaration | None = None
    file_access: tuple[str, ...] = ()
    worker_access: bool = False
    agent_access: PluginViewAgentAccess | None = None


@dataclass(frozen=True, slots=True)
class PluginViewAssetReadResult:
    view: ActivatedPluginViewType
    asset: PluginViewAssetCoordinate
    content: bytes


def list_activated_plugin_view_types(
    *,
    app_home: Path,
    plugin_source_roots: Iterable[Path],
    storage_provider: PluginRuntimeStorageProvider,
    expected_history=None,
) -> tuple[ActivatedPluginViewType, ...]:
    lifecycle_records, activation_statuses, _ = _view_runtime_facts(
        storage_provider, expected_history
    )
    return project_activated_plugin_view_types(
        app_home=app_home,
        plugin_source_roots=plugin_source_roots,
        lifecycle_records=lifecycle_records,
        activation_statuses=activation_statuses,
    )


def project_activated_plugin_view_types(
    *, app_home, plugin_source_roots, lifecycle_records, activation_statuses, bridge_version=None
) -> tuple[ActivatedPluginViewType, ...]:
    """Verify view assets against supplied runtime facts without opening storage."""
    source_roots = tuple(Path(root) for root in plugin_source_roots)
    discovery = discover_source_plugins(source_roots)
    activated = currently_activated_plugin_manifests(
        lifecycle_records=lifecycle_records,
        activation_candidates=discover_activation_manifest_candidates(discovery),
        activation_statuses=activation_statuses,
    )
    records: list[ActivatedPluginViewType] = []
    for plugin in activated:
        declarations = plugin.manifest.view_types
        if bridge_version is not None:
            declarations = tuple(
                view for view in declarations if view.bridge_version == bridge_version
            )
        if not declarations:
            continue
        status = activation_statuses.get(plugin.plugin_id)
        if status is None or status.event_sequence < 1 or plugin.runtime_artifact_revision is None:
            continue
        try:
            snapshot = snapshot_plugin_runtime_artifact_stage(
                app_home=app_home,
                plugin_id=plugin.plugin_id,
                runtime_artifact_revision=plugin.runtime_artifact_revision,
            )
            verified_assets = validate_plugin_view_artifact_snapshot(
                manifest=plugin.manifest,
                snapshot=snapshot,
            )
            plugin_records = tuple(
                _activated_view(
                    plugin,
                    declaration=declaration,
                    activation_lifecycle_revision=status.event_sequence,
                    verified_assets=verified_assets,
                )
                for declaration in declarations
            )
        except (
            PluginRuntimeArtifactError,
            PluginViewAssetValidationError,
            RuntimeArtifactValidationError,
            ViewTypeValidationError,
            _PluginViewProjectionInvalid,
            OSError,
        ):
            # One invalid installed release cannot grant a view and cannot disable
            # unrelated exact activated releases.
            continue
        records.extend(plugin_records)
        if len(records) > MAX_ACTIVATED_PLUGIN_VIEW_TYPES:
            raise PluginViewCatalogUnavailable("Activated plugin view catalog exceeds its bound.")
    ordered = tuple(sorted(records, key=lambda item: (item.declaring_plugin_id, item.view_type_id)))
    encoded_catalog = json.dumps(
        {
            "schema_version": 1,
            "view_types": [activated_plugin_view_type_value(item) for item in ordered],
        },
        allow_nan=False,
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")
    if len(encoded_catalog) > MAX_PLUGIN_VIEW_TYPE_CATALOG_BYTES:
        raise PluginViewCatalogUnavailable("Activated plugin view catalog exceeds its byte bound.")
    return ordered


def resolve_activated_plugin_view_type(
    *,
    app_home: Path,
    plugin_source_roots: Iterable[Path],
    storage_provider: PluginRuntimeStorageProvider,
    expected_history=None,
    declaring_plugin_id: str,
    plugin_version: str,
    view_type_id: str,
    declaration_digest: str,
    manifest_digest: str,
    activation_lifecycle_revision: int,
    runtime_artifact_revision: str,
) -> ActivatedPluginViewType:
    matches = tuple(
        item
        for item in list_activated_plugin_view_types(
            app_home=app_home,
            plugin_source_roots=plugin_source_roots,
            storage_provider=storage_provider,
            expected_history=expected_history,
        )
        if item.declaring_plugin_id == declaring_plugin_id
        and item.plugin_version == plugin_version
        and item.view_type_id == view_type_id
        and item.declaration_digest == declaration_digest
        and item.manifest_digest == manifest_digest
        and item.activation_lifecycle_revision == activation_lifecycle_revision
        and item.runtime_artifact_revision == runtime_artifact_revision
    )
    if len(matches) != 1:
        raise PluginViewCatalogUnavailable(
            "The exact activated plugin view declaration is unavailable."
        )
    return matches[0]


def read_activated_plugin_view_asset(
    *,
    app_home: Path,
    plugin_source_roots: Iterable[Path],
    storage_provider: PluginRuntimeStorageProvider,
    expected_history=None,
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
) -> PluginViewAssetReadResult:
    _, _, expected_history = _view_runtime_facts(storage_provider, expected_history)
    source_roots = tuple(Path(root) for root in plugin_source_roots)
    coordinate = {
        "declaring_plugin_id": declaring_plugin_id,
        "plugin_version": plugin_version,
        "view_type_id": view_type_id,
        "declaration_digest": declaration_digest,
        "manifest_digest": manifest_digest,
        "activation_lifecycle_revision": activation_lifecycle_revision,
        "runtime_artifact_revision": runtime_artifact_revision,
    }
    view = resolve_activated_plugin_view_type(
        app_home=app_home,
        plugin_source_roots=source_roots,
        storage_provider=storage_provider,
        expected_history=expected_history,
        **coordinate,
    )
    expected = next(
        (
            asset
            for asset in view.assets
            if asset.role == asset_role
            and asset.resource_id == resource_id
            and asset.path == path
            and asset.size_bytes == size_bytes
            and asset.content_digest == content_digest
        ),
        None,
    )
    if expected is None:
        raise PluginViewAssetNotFound("Plugin view asset coordinate was not declared.")
    try:
        snapshot = snapshot_plugin_runtime_artifact_stage(
            app_home=app_home,
            plugin_id=declaring_plugin_id,
            runtime_artifact_revision=runtime_artifact_revision,
        )
        verified = validate_plugin_view_artifact_snapshot(
            manifest=_activated_manifest_for_view(
                app_home=app_home,
                plugin_source_roots=source_roots,
                storage_provider=storage_provider,
                expected_history=expected_history,
                view=view,
            ).manifest,
            snapshot=snapshot,
        )[(view_type_id, asset_role, resource_id)]
    except KeyError as exc:
        raise PluginViewAssetNotFound("Plugin view asset coordinate was not declared.") from exc
    except (
        PluginRuntimeArtifactError,
        PluginViewAssetValidationError,
        RuntimeArtifactValidationError,
        OSError,
    ) as exc:
        raise PluginViewCatalogUnavailable("Plugin view asset is unavailable.") from exc
    if _asset_coordinate(verified) != expected:
        raise PluginViewCatalogUnavailable("Plugin view asset is no longer current.")
    # Fence disablement, activation, manifest, declaration, and runtime drift
    # again after the exact bounded bytes have been captured.
    current = resolve_activated_plugin_view_type(
        app_home=app_home,
        plugin_source_roots=source_roots,
        storage_provider=storage_provider,
        expected_history=expected_history,
        **coordinate,
    )
    if current != view:
        raise PluginViewCatalogUnavailable("Plugin view coordinate changed during read.")
    return PluginViewAssetReadResult(view=current, asset=expected, content=verified.content)


def _activated_view(
    plugin: ActivatedPluginManifest,
    *,
    declaration: PluginViewTypeDeclaration,
    activation_lifecycle_revision: int,
    verified_assets: dict[tuple[str, str, str | None], VerifiedPluginViewAsset],
) -> ActivatedPluginViewType:
    if plugin.runtime_artifact_revision is None:
        raise PluginViewCatalogUnavailable(
            "Activated plugin view has no runtime artifact revision."
        )
    declarations_by_id = {item.record_type_id: item for item in plugin.manifest.domain_record_types}
    assets = [_asset_coordinate(verified_assets[(declaration.view_type_id, "script", None)])]
    if declaration.style_path is not None:
        assets.append(_asset_coordinate(verified_assets[(declaration.view_type_id, "style", None)]))
    assets.extend(
        _asset_coordinate(verified_assets[(declaration.view_type_id, item.kind, item.resource_id)])
        for item in declaration.resources
    )
    return ActivatedPluginViewType(
        declaring_plugin_id=plugin.plugin_id,
        plugin_name=_bounded_projection_text(
            "plugin name",
            plugin.name,
            maximum_utf8_bytes=MAX_PLUGIN_VIEW_PLUGIN_NAME_BYTES,
        ),
        plugin_version=_bounded_projection_text(
            "plugin version",
            plugin.version,
            maximum_utf8_bytes=MAX_PLUGIN_VIEW_PLUGIN_VERSION_BYTES,
        ),
        view_type_id=declaration.view_type_id,
        title=declaration.title,
        description=declaration.description,
        declaration_digest=view_type_declaration_digest(plugin.plugin_id, declaration),
        manifest_digest=plugin.manifest_digest,
        activation_lifecycle_revision=activation_lifecycle_revision,
        runtime_artifact_revision=plugin.runtime_artifact_revision,
        assets=tuple(assets),
        bridge_version=declaration.bridge_version,
        placement=declaration.placement,
        operation_access=declaration.operation_access,
        tool_result_access=declaration.tool_result_access,
        file_access=declaration.file_access,
        worker_access=declaration.worker_access,
        agent_access=declaration.agent_access,
        subject_access=tuple(
            access
            if isinstance(access, PluginViewFileSubject)
            else PluginViewSubjectAccessCoordinate(
                kind=access.kind,
                record_type_id=access.record_type_id,
                declaration_digest=domain_record_declaration_digest(
                    plugin.plugin_id,
                    declarations_by_id[access.record_type_id],
                ),
            )
            for access in declaration.subject_access
        ),
        record_access=tuple(
            PluginViewRecordAccessCoordinate(
                record_type_id=access.record_type_id,
                declaration_digest=domain_record_declaration_digest(
                    plugin.plugin_id,
                    declarations_by_id[access.record_type_id],
                ),
                operations=tuple(operation.value for operation in access.operations),
            )
            for access in declaration.record_access
        ),
    )


def activated_plugin_view_type_value(view: ActivatedPluginViewType) -> dict[str, object]:
    return {
        **(
            {"subject_access": [view.subject_access[0].manifest_value()]}
            if view.bridge_version == 7
            else {}
        ),
        **(
            {"file_access": list(view.file_access), "worker_access": view.worker_access}
            if view.bridge_version in (5, 6)
            else {}
        ),
        **(
            {"tool_result_access": tool_result_access_manifest_value(view.tool_result_access)}
            if view.bridge_version == 4
            else {}
        ),
        **(
            {
                "bridge_version": view.bridge_version,
                "placement": view.placement,
                "operation_access": [
                    view_operation_manifest_value(item) for item in view.operation_access
                ],
            }
            if view.bridge_version >= 2
            else {}
        ),
        **(
            {
                "subject_access": [
                    {
                        "kind": access.kind,
                        "record_type_id": access.record_type_id,
                        "declaration_digest": access.declaration_digest,
                    }
                    for access in view.subject_access
                ],
            }
            if view.bridge_version == 3
            else {}
        ),
        **({"agent_access": view.agent_access.manifest_value()} if view.agent_access else {}),
        "declaring_plugin_id": view.declaring_plugin_id,
        "plugin_name": view.plugin_name,
        "plugin_version": view.plugin_version,
        "view_type_id": view.view_type_id,
        "title": view.title,
        "description": view.description,
        "declaration_digest": view.declaration_digest,
        "manifest_digest": view.manifest_digest,
        "activation_lifecycle_revision": view.activation_lifecycle_revision,
        "runtime_artifact_revision": view.runtime_artifact_revision,
        "assets": [
            {
                "role": asset.role,
                "path": asset.path,
                "size_bytes": asset.size_bytes,
                "content_digest": asset.content_digest,
                **({"resource_id": asset.resource_id} if asset.resource_id is not None else {}),
            }
            for asset in view.assets
        ],
        "record_access": [
            {
                "record_type_id": access.record_type_id,
                "declaration_digest": access.declaration_digest,
                "operations": list(access.operations),
            }
            for access in view.record_access
        ],
    }


def _asset_coordinate(asset: VerifiedPluginViewAsset) -> PluginViewAssetCoordinate:
    return PluginViewAssetCoordinate(
        role=asset.role,
        path=asset.path,
        size_bytes=asset.size_bytes,
        content_digest=asset.content_digest,
        resource_id=asset.resource_id,
    )


def _activated_manifest_for_view(
    *,
    app_home: Path,
    plugin_source_roots: Iterable[Path],
    storage_provider: PluginRuntimeStorageProvider,
    expected_history=None,
    view: ActivatedPluginViewType,
) -> ActivatedPluginManifest:
    discovery = discover_source_plugins(tuple(Path(root) for root in plugin_source_roots))
    lifecycle_records, statuses, _ = _view_runtime_facts(storage_provider, expected_history)
    matches = tuple(
        plugin
        for plugin in currently_activated_plugin_manifests(
            lifecycle_records=lifecycle_records,
            activation_candidates=discover_activation_manifest_candidates(discovery),
            activation_statuses=statuses,
        )
        if plugin.plugin_id == view.declaring_plugin_id
        and plugin.version == view.plugin_version
        and plugin.manifest_digest == view.manifest_digest
        and plugin.runtime_artifact_revision == view.runtime_artifact_revision
    )
    if len(matches) != 1:
        raise PluginViewCatalogUnavailable("Plugin view currentness is unavailable.")
    return matches[0]


def _bounded_projection_text(
    field_name: str,
    value: object,
    *,
    maximum_utf8_bytes: int,
) -> str:
    if type(value) is not str or not value or value != value.strip():
        raise _PluginViewProjectionInvalid(f"Plugin view {field_name} is invalid for projection.")
    try:
        encoded = value.encode("utf-8", errors="strict")
    except UnicodeEncodeError as exc:
        raise _PluginViewProjectionInvalid(
            f"Plugin view {field_name} is invalid for projection."
        ) from exc
    if (
        len(encoded) > maximum_utf8_bytes
        or unicodedata.normalize("NFC", value) != value
        or any(not character.isprintable() for character in value)
    ):
        raise _PluginViewProjectionInvalid(f"Plugin view {field_name} is invalid for projection.")
    return value


def _view_runtime_facts(storage_provider, expected_history):
    try:
        _, records, statuses, history = selected_runtime_facts(
            storage_provider,
            expected_history=expected_history,
        )
        if expected_history is not None and history != expected_history:
            raise PluginViewCatalogUnavailable("Plugin view history changed.")
        return records, statuses, history
    except CoreStorageUnavailable, PluginConfigurationStorageError:
        raise PluginViewCatalogUnavailable("Plugin view currentness is unavailable.") from None
