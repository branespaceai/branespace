from __future__ import annotations

from collections.abc import Callable, Iterable
from contextlib import ExitStack
from pathlib import Path
from typing import Any, Protocol

from branespace.app.services.extensions.runtime import MountedPluginRuntime
from branespace.kernel.domain.domain_records.external_authority import (
    DOMAIN_RECORD_EXTERNAL_AUTHORITY_SCHEMA_VERSION,
    DomainRecordExternalAuthorityRequest,
)
from branespace.kernel.domain.domain_records.projections import (
    DomainRecordProjectionConflict,
)
from branespace.kernel.domain.extensions.domain_record_authorities import (
    DomainRecordAuthorityKind,
)
from branespace.kernel.domain.extensions.domain_records import DomainRecordValidationError
from branespace.kernel.domain.substrate.storage import CoreHistoryAdmission, CoreStorageUnavailable
from branespace.kernel.ports.substrate.branes import BraneReadError
from branespace.kernel.ports.substrate.events import EventReadError
from branespace.kernel.ports.substrate.relations import RelationReadError
from branespace.kernel.ports.substrate.secrets import SecretVault

from .authority import (
    DomainRecordAuthorityUnavailable,
    ResolvedDomainRecordAuthority,
    core_local_record_storage_scope,
    local_domain_record_authority_coordinate_digest,
    resolve_domain_record_authority,
)
from .catalog import (
    ActivatedDomainRecordType,
    DomainRecordCatalogUnavailable,
    list_activated_domain_record_types,
)
from .dtos import DomainRecordSemanticRow, DomainRecordSemanticSnapshot
from .external_authority import (
    ExternalDomainRecordInvocationResult,
    ExternalDomainRecordRouteInspection,
    inspect_external_domain_record_route,
    invoke_external_domain_record,
)
from .queries import (
    DomainRecordQueryUnavailable,
    _reference_target_brane_types_from_catalog,
)
from .semantic_authorities import (
    DomainRecordSemanticAuthorityError,
    DomainRecordSemanticAuthorityPartition,
    compose_domain_record_semantic_authorities,
)


def read_domain_record_semantic_snapshot(
    *,
    app_home: Path,
    plugin_source_roots: Iterable[Path],
    limit: int = 257,
    storage=None,
) -> DomainRecordSemanticSnapshot:
    try:
        with (
            core_local_record_storage_scope(app_home, storage) as storage,
            storage.snapshot() as session,
        ):
            activated = list_activated_domain_record_types(
                storage_session=session,
                app_home=app_home,
                plugin_source_roots=plugin_source_roots,
            )
            active_by_key = {
                (item.declaring_plugin_id, item.declaration.record_type_id): item
                for item in activated
                if resolve_domain_record_authority(
                    app_home=app_home, activated=item, storage_session=session
                ).is_core_local
            }
            store = session.domain_records
            rows = store.list_semantic_snapshot(limit=limit)
            corpus_revision, latest_event_sequence = store.corpus_revision()
            verified_rows = _verify_semantic_rows(
                session,
                rows,
                selected_by_key=active_by_key,
                active_by_key=active_by_key,
                principal=storage.principal,
            )
        projected: list[DomainRecordSemanticRow] = []
        for row, _declaration in verified_rows:
            projected.append(
                DomainRecordSemanticRow(
                    declaring_plugin_id=row.declaring_plugin_id,
                    record_type_id=row.record_type_id,
                    declaration_digest=row.declaration_digest,
                    record_id=row.record_id,
                    revision=row.revision,
                    current_version_brane_id=row.current_version_brane_id,
                    content_object_id=row.content_object_id,
                    label=row.label,
                    summary=row.summary,
                    semantic_text=row.semantic_text,
                    created_event_sequence=row.created_event_sequence,
                    changed_event_sequence=row.changed_event_sequence,
                    changed_at=row.changed_event_at,
                )
            )
    except DomainRecordQueryUnavailable:
        raise
    except (
        DomainRecordCatalogUnavailable,
        DomainRecordAuthorityUnavailable,
        DomainRecordValidationError,
        DomainRecordProjectionConflict,
        BraneReadError,
        RelationReadError,
        EventReadError,
    ) as exc:
        raise DomainRecordQueryUnavailable(
            "The domain-record semantic snapshot is unavailable."
        ) from exc
    return DomainRecordSemanticSnapshot(
        corpus_revision=corpus_revision,
        latest_event_sequence=latest_event_sequence,
        rows=tuple(projected),
    )


class _CatalogReader(Protocol):
    def __call__(
        self,
        *,
        app_home: Path,
        plugin_source_roots: Iterable[Path],
    ) -> tuple[ActivatedDomainRecordType, ...]: ...


class _AuthorityResolver(Protocol):
    def __call__(
        self,
        *,
        app_home: Path,
        activated: ActivatedDomainRecordType,
    ) -> ResolvedDomainRecordAuthority: ...


class _ExternalRouteInspector(Protocol):
    def __call__(self, **kwargs: Any) -> ExternalDomainRecordRouteInspection: ...


class _ExternalInvoker(Protocol):
    def __call__(self, **kwargs: Any) -> ExternalDomainRecordInvocationResult: ...


_LocalPartitionReader = Callable[..., DomainRecordSemanticAuthorityPartition]


def read_domain_record_semantic_authority_snapshot(
    *,
    app_home: Path,
    plugin_source_roots: Iterable[Path],
    mounted_runtime: MountedPluginRuntime | None,
    vault: SecretVault | None,
    expected_history: CoreHistoryAdmission | None = None,
    limit: int = 257,
    catalog_reader: _CatalogReader = list_activated_domain_record_types,
    authority_resolver: _AuthorityResolver = resolve_domain_record_authority,
    local_partition_reader: _LocalPartitionReader | None = None,
    external_route_inspector: _ExternalRouteInspector = (inspect_external_domain_record_route),
    external_invoker: _ExternalInvoker = invoke_external_domain_record,
) -> DomainRecordSemanticSnapshot:
    """Read and fairly merge current records from every selected authority."""

    if type(limit) is not int or not 1 <= limit <= 257:
        raise DomainRecordQueryUnavailable("The domain-record semantic snapshot is unavailable.")
    if isinstance(plugin_source_roots, str | bytes | Path):
        raise DomainRecordQueryUnavailable("The domain-record semantic snapshot is unavailable.")
    source_roots = tuple(Path(root) for root in plugin_source_roots)
    try:
        with ExitStack() as owners:
            storage = None
            if catalog_reader is list_activated_domain_record_types:
                storage = owners.enter_context(
                    core_local_record_storage_scope(
                        app_home, mounted_runtime=mounted_runtime, source_roots=source_roots
                    )
                )
            if expected_history is not None and (
                type(expected_history) is not CoreHistoryAdmission
                or storage is None
                or storage.history != expected_history
            ):
                raise CoreStorageUnavailable("Record snapshot history does not match the caller.")
            if storage is not None:
                with storage.snapshot() as session:
                    catalog = catalog_reader(
                        app_home=app_home, plugin_source_roots=source_roots, storage_session=session
                    )
            else:
                catalog = catalog_reader(app_home=app_home, plugin_source_roots=source_roots)
            groups = _group_catalog(catalog)
            partitions: list[DomainRecordSemanticAuthorityPartition] = []
            for plugin_id in sorted(groups):
                records = groups[plugin_id]
                _validate_group(records)
                if authority_resolver is resolve_domain_record_authority:
                    storage = storage or owners.enter_context(
                        core_local_record_storage_scope(
                            app_home,
                            mounted_runtime=mounted_runtime,
                            source_roots=source_roots,
                        )
                    )
                    with storage.snapshot() as session:
                        selected = authority_resolver(
                            app_home=app_home, activated=records[0], storage_session=session
                        )
                else:
                    selected = authority_resolver(app_home=app_home, activated=records[0])
                if selected.mode.kind is DomainRecordAuthorityKind.CORE_LOCAL:
                    if local_partition_reader is None:
                        storage = storage or owners.enter_context(
                            core_local_record_storage_scope(
                                app_home,
                                mounted_runtime=mounted_runtime,
                                source_roots=source_roots,
                            )
                        )
                    read_local = local_partition_reader or _read_local_partition
                    extra = (
                        {}
                        if local_partition_reader is not None
                        else {"storage": storage, "source_roots": source_roots}
                    )
                    partition = read_local(
                        **extra,
                        app_home=app_home,
                        catalog=catalog,
                        records=records,
                        selected=selected,
                        limit=limit,
                    )
                    partitions.append(partition)
                    continue
                if selected.mode.kind is not DomainRecordAuthorityKind.EXTERNAL_PROVIDER:
                    raise DomainRecordQueryUnavailable(
                        "The domain-record semantic snapshot is unavailable."
                    )
                if (
                    type(mounted_runtime) is not MountedPluginRuntime
                    or vault is None
                    or selected.settings_revision is None
                ):
                    raise DomainRecordQueryUnavailable(
                        "The domain-record semantic snapshot is unavailable."
                    )
                partitions.append(
                    _read_external_partition(
                        app_home=app_home,
                        plugin_source_roots=source_roots,
                        mounted_runtime=mounted_runtime,
                        vault=vault,
                        records=records,
                        selected=selected,
                        limit=limit,
                        route_inspector=external_route_inspector,
                        invoker=external_invoker,
                    )
                )
            return compose_domain_record_semantic_authorities(
                tuple(partitions),
                limit=limit,
            )
    except DomainRecordQueryUnavailable:
        raise
    except (
        DomainRecordAuthorityUnavailable,
        DomainRecordCatalogUnavailable,
        DomainRecordSemanticAuthorityError,
        DomainRecordValidationError,
        DomainRecordProjectionConflict,
        AttributeError,
        KeyError,
        TypeError,
        ValueError,
        OSError,
        CoreStorageUnavailable,
    ) as exc:
        raise DomainRecordQueryUnavailable(
            "The domain-record semantic snapshot is unavailable."
        ) from exc


def _read_local_partition(
    *,
    app_home: Path,
    catalog: tuple[ActivatedDomainRecordType, ...],
    records: tuple[ActivatedDomainRecordType, ...],
    selected: ResolvedDomainRecordAuthority,
    limit: int,
    storage=None,
    source_roots=(),
) -> DomainRecordSemanticAuthorityPartition:
    plugin_id = records[0].declaring_plugin_id
    active_by_key = {
        (item.declaring_plugin_id, item.declaration.record_type_id): item for item in catalog
    }
    selected_by_key = {
        (item.declaring_plugin_id, item.declaration.record_type_id): item for item in records
    }
    verified: list[tuple[Any, ActivatedDomainRecordType]] = []
    with (
        core_local_record_storage_scope(app_home, storage) as storage,
        storage.snapshot() as session,
    ):
        current = tuple(
            item
            for item in list_activated_domain_record_types(
                app_home=app_home,
                plugin_source_roots=source_roots,
                storage_session=session,
            )
            if item.declaring_plugin_id == plugin_id
        )
        authority = resolve_domain_record_authority(
            app_home=app_home, activated=records[0], storage_session=session
        )
        if current != records or authority != selected or not authority.is_core_local:
            raise DomainRecordQueryUnavailable("The private record authority changed.")
        store = session.domain_records
        rows = store.list_semantic_snapshot_for_plugin(
            declaring_plugin_id=plugin_id,
            declaration_identities=tuple(
                (item.declaration.record_type_id, item.declaration_digest) for item in records
            ),
            limit=limit,
        )
        local_store_revision, latest_event_sequence = store.corpus_revision()
        verified = _verify_semantic_rows(
            session,
            rows,
            selected_by_key=selected_by_key,
            active_by_key=active_by_key,
            principal=storage.principal,
        )
    coordinate = local_domain_record_authority_coordinate_digest(records, selected=selected)
    return DomainRecordSemanticAuthorityPartition(
        authority_id=_authority_id(plugin_id, selected.mode.id),
        authority_coordinate_digest=coordinate,
        # The local projection's durable counter starts at zero. The mixed
        # authority protocol requires a positive monotonic corpus revision, so
        # its exact semantic encoding is the stored counter plus one.
        corpus_revision=local_store_revision + 1,
        latest_local_event_sequence=latest_event_sequence,
        rows=tuple(
            DomainRecordSemanticRow(
                declaring_plugin_id=row.declaring_plugin_id,
                record_type_id=row.record_type_id,
                declaration_digest=row.declaration_digest,
                record_id=row.record_id,
                revision=row.revision,
                current_version_brane_id=row.current_version_brane_id,
                content_object_id=row.content_object_id,
                label=row.label,
                summary=row.summary,
                semantic_text=row.semantic_text,
                created_event_sequence=row.created_event_sequence,
                changed_event_sequence=row.changed_event_sequence,
                changed_at=row.changed_event_at,
                authority_coordinate_digest=coordinate,
            )
            for row, _declaration in verified
        ),
        truncated=len(rows) == limit,
    )


def _read_external_partition(
    *,
    app_home: Path,
    plugin_source_roots: tuple[Path, ...],
    mounted_runtime: MountedPluginRuntime,
    vault: SecretVault,
    records: tuple[ActivatedDomainRecordType, ...],
    selected: ResolvedDomainRecordAuthority,
    limit: int,
    route_inspector: _ExternalRouteInspector,
    invoker: _ExternalInvoker,
) -> DomainRecordSemanticAuthorityPartition:
    plugin_id = records[0].declaring_plugin_id
    inspection = route_inspector(
        app_home=app_home,
        plugin_source_roots=plugin_source_roots,
        mounted_runtime=mounted_runtime,
        declaring_plugin_id=plugin_id,
        authority_mode_id=selected.mode.id,
        settings_revision=selected.settings_revision,
        vault=vault,
    )
    if not inspection.ready or inspection.scope is None:
        raise DomainRecordQueryUnavailable("The domain-record semantic snapshot is unavailable.")
    coordinate = inspection.scope.digest
    request = DomainRecordExternalAuthorityRequest.from_payload(
        {
            "schema_version": DOMAIN_RECORD_EXTERNAL_AUTHORITY_SCHEMA_VERSION,
            "operation": "semantic_snapshot",
            "limit": limit,
        }
    )
    result = invoker(
        app_home=app_home,
        plugin_source_roots=plugin_source_roots,
        mounted_runtime=mounted_runtime,
        declaring_plugin_id=plugin_id,
        authority_mode_id=selected.mode.id,
        request=request,
        vault=vault,
    )
    if (
        result.invocation_state != "succeeded"
        or result.response is None
        or result.authority_scope_digest != coordinate
    ):
        raise DomainRecordQueryUnavailable("The domain-record semantic snapshot is unavailable.")
    return _external_partition_from_result(
        records=records,
        selected=selected,
        result=result,
        coordinate=coordinate,
    )


def _external_partition_from_result(
    *,
    records: tuple[ActivatedDomainRecordType, ...],
    selected: ResolvedDomainRecordAuthority,
    result: ExternalDomainRecordInvocationResult,
    coordinate: str,
) -> DomainRecordSemanticAuthorityPartition:
    response = result.response
    if response is None or response.operation != "semantic_snapshot":
        raise DomainRecordQueryUnavailable("The domain-record semantic snapshot is unavailable.")
    payload = response.payload
    raw_records = tuple(payload["records"])
    projections = {
        (item.record_type_id, item.declaration_digest, item.record_id): item
        for item in result.projections
    }
    if len(projections) != len(result.projections) or len(projections) != len(raw_records):
        raise DomainRecordQueryUnavailable("The domain-record semantic snapshot is unavailable.")
    declarations = {
        (item.declaration.record_type_id, item.declaration_digest): item for item in records
    }
    rows: list[DomainRecordSemanticRow] = []
    for raw in raw_records:
        identity = (
            raw["record_type_id"],
            raw["declaration_digest"],
            raw["record_id"],
        )
        projection = projections.get(identity)
        declaration = declarations.get(identity[:2])
        if (
            projection is None
            or declaration is None
            or projection.lifecycle_state != "active"
            or projection.document is None
            or projection.label is None
            or projection.summary is None
            or projection.semantic_text is None
            or projection.revision != raw["revision"]
            or projection.version_brane_id != raw["version_brane_id"]
            or projection.content_digest != raw["content_digest"]
            or projection.created_sequence != raw["created_sequence"]
            or projection.created_at != raw["created_at"]
            or projection.changed_sequence != raw["changed_sequence"]
            or projection.changed_at != raw["changed_at"]
        ):
            raise DomainRecordQueryUnavailable(
                "The domain-record semantic snapshot is unavailable."
            )
        rows.append(
            DomainRecordSemanticRow(
                declaring_plugin_id=records[0].declaring_plugin_id,
                record_type_id=raw["record_type_id"],
                declaration_digest=raw["declaration_digest"],
                record_id=raw["record_id"],
                revision=raw["revision"],
                current_version_brane_id=raw["version_brane_id"],
                content_object_id=raw["content_digest"],
                label=projection.label,
                summary=projection.summary,
                semantic_text=projection.semantic_text,
                created_event_sequence=raw["created_sequence"],
                changed_event_sequence=raw["changed_sequence"],
                changed_at=raw["changed_at"],
                authority_coordinate_digest=coordinate,
            )
        )
    return DomainRecordSemanticAuthorityPartition(
        authority_id=_authority_id(records[0].declaring_plugin_id, selected.mode.id),
        authority_coordinate_digest=coordinate,
        corpus_revision=payload["corpus_revision"],
        latest_local_event_sequence=0,
        rows=tuple(rows),
        truncated=payload["truncated"],
    )


def _group_catalog(
    catalog: tuple[ActivatedDomainRecordType, ...],
) -> dict[str, tuple[ActivatedDomainRecordType, ...]]:
    grouped: dict[str, list[ActivatedDomainRecordType]] = {}
    for item in catalog:
        grouped.setdefault(item.declaring_plugin_id, []).append(item)
    return {
        plugin_id: tuple(sorted(items, key=lambda item: item.declaration.record_type_id))
        for plugin_id, items in grouped.items()
    }


def _validate_group(records: tuple[ActivatedDomainRecordType, ...]) -> None:
    if not records:
        raise DomainRecordCatalogUnavailable(
            "Activated domain-record declarations are unavailable."
        )
    anchor = records[0]
    identities = {
        (
            item.declaring_plugin_id,
            item.plugin_version,
            item.manifest_digest,
            item.runtime_artifact_revision,
            item.authority,
            item.authority_digest,
        )
        for item in records
    }
    if (
        len(identities) != 1
        or type(anchor.plugin_version) is not str
        or not anchor.plugin_version
        or type(anchor.manifest_digest) is not str
        or not anchor.manifest_digest
    ):
        raise DomainRecordCatalogUnavailable(
            "Activated domain-record declarations are unavailable."
        )


def _authority_id(plugin_id: str, mode_id: str) -> str:
    return f"{plugin_id}/{mode_id}"


__all__ = ("read_domain_record_semantic_authority_snapshot",)


def _read_relevance_sources_in_snapshot(
    session, *, app_home, source_roots, records, selectors, principal
):
    """Read selected Core record material in the caller's one private snapshot."""
    from collections import defaultdict

    from .authority import require_expected_local_domain_record_authority
    from .dtos import DomainRecordRelevanceSource
    from .queries import _read_verified_record_set

    catalog = list_activated_domain_record_types(
        app_home=app_home, plugin_source_roots=source_roots, storage_session=session
    )
    current = {
        (item.declaring_plugin_id, item.declaration.record_type_id): item for item in catalog
    }
    expected = {
        (item.declaring_plugin_id, item.declaration.record_type_id): item for item in records
    }
    if any(current.get(key) != item for key, item in expected.items()):
        raise DomainRecordQueryUnavailable("The record material declarations changed.")
    for plugin_id in dict.fromkeys(value[0] for value in selectors):
        require_expected_local_domain_record_authority(
            app_home=app_home,
            plugin_source_roots=source_roots,
            declaring_plugin_id=plugin_id,
            expected_authority=None,
            storage_session=session,
        )
    found = {}
    grouped = defaultdict(list)
    for offset in range(0, len(selectors), 100):
        wanted = selectors[offset : offset + 100]
        for coordinate, row in zip(wanted, session.domain_records.get_many(wanted), strict=True):
            found[coordinate] = None
            if row is not None:
                if (row.declaring_plugin_id, row.record_type_id, row.record_id) != coordinate:
                    raise DomainRecordQueryUnavailable("The record material selector changed.")
                grouped[coordinate[:2]].append(row)
    corpus, _ = session.domain_records.corpus_revision()
    for key, rows in grouped.items():
        activated = expected.get(key)
        if activated is None:
            raise DomainRecordQueryUnavailable("The record material selector is undeclared.")
        for row, document in _read_verified_record_set(
            session,
            tuple(rows),
            activated=activated,
            principal=principal,
            reference_target_types=_reference_target_brane_types_from_catalog(
                activated=activated,
                active_by_key=current,
            ),
        ):
            found[(row.declaring_plugin_id, row.record_type_id, row.record_id)] = (
                DomainRecordRelevanceSource(
                    declaring_plugin_id=row.declaring_plugin_id,
                    record_type_id=row.record_type_id,
                    declaration_digest=row.declaration_digest,
                    record_id=row.record_id,
                    revision=row.revision,
                    current_version_brane_id=row.current_version_brane_id,
                    lifecycle_state=row.lifecycle_state.value,
                    document=document if row.lifecycle_state.value == "active" else None,
                    corpus_revision=corpus,
                    changed_event_sequence=row.changed_event_sequence,
                )
            )
    return found, corpus


def _verify_semantic_rows(session, rows, *, selected_by_key, active_by_key, principal):
    """Group complete canonical validation without changing global selection or order."""
    from collections import defaultdict

    from .queries import _read_verified_record_set

    verified, grouped = [], defaultdict(list)
    for row in rows:
        declaration = selected_by_key.get((row.declaring_plugin_id, row.record_type_id))
        if declaration is None or row.declaration_digest != declaration.declaration_digest:
            continue
        verified.append((row, declaration))
        grouped[(row.declaring_plugin_id, row.record_type_id)].append(row)
    for key, group in grouped.items():
        declaration = selected_by_key[key]
        _read_verified_record_set(
            session,
            tuple(group),
            activated=declaration,
            principal=principal,
            reference_target_types=_reference_target_brane_types_from_catalog(
                activated=declaration,
                active_by_key=active_by_key,
            ),
        )
    return tuple(verified)
