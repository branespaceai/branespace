"""Provider ports and bounded record inputs for semantic-record neighborhood queries."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, Protocol

from branespace.app.services.extensions.domain_records import (
    ActivatedDomainRecordType,
    DomainRecordCatalogUnavailable,
)
from branespace.app.services.extensions.domain_records.dtos import (
    DomainRecordSemanticRow,
    DomainRecordSemanticSnapshot,
)
from branespace.app.services.extensions.domain_records.queries import DomainRecordQueryUnavailable
from branespace.app.services.extensions.runtime import (
    PluginRuntimeLoadingResult,
)
from branespace.app.services.extensions.runtime.loading.dtos import ActivatedPluginManifestDigest
from branespace.app.services.governance.capabilities.invocation_preflights import (
    CapabilityInvocationPreflightInspectionResult,
)
from branespace.app.services.governance.capabilities.invocations.dtos import (
    CapabilityProviderInvocationResult,
)
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.spatial.semantic_record_neighborhood_rank import (
    MAX_SPATIAL_RECORD_CANDIDATE_ITEMS,
    MAX_SPATIAL_RECORD_CANDIDATE_TEXT_BYTES,
    MAX_SPATIAL_RECORD_TEXT_BYTES,
)
from branespace.kernel.ports.relevance.spatial_candidates import (
    SpatialSemanticCandidateSnapshot,
)

from .dtos import (
    SpatialSemanticRecord,
    SpatialSemanticRecordNeighborhoodProvider,
)


class SpatialSemanticRecordNeighborhoodError(RuntimeError):
    """Base error for the transport-neutral semantic-record query."""


class SpatialSemanticRecordNeighborhoodNotFound(SpatialSemanticRecordNeighborhoodError):
    pass


class SpatialSemanticRecordNeighborhoodConflict(SpatialSemanticRecordNeighborhoodError):
    pass


class SpatialSemanticRecordNeighborhoodUnavailable(SpatialSemanticRecordNeighborhoodError):
    pass


class SpatialSemanticRecordNeighborhoodV2CursorExpired(SpatialSemanticRecordNeighborhoodConflict):
    pass


class SpatialSemanticRecordNeighborhoodV2CursorStale(SpatialSemanticRecordNeighborhoodConflict):
    pass


class _ProviderInvoker(Protocol):
    def __call__(
        self,
        *,
        home: Path | None,
        caller_plugin_id: str,
        capability_name: str,
        command_origin: str,
        payload: Any,
        provider_id: str | None = None,
        plugin_source_roots: Iterable[Path] = (),
        runtime_loading_result: Any | None = None,
    ) -> CapabilityProviderInvocationResult: ...


class _ProviderPreflightInspector(Protocol):
    def __call__(
        self,
        *,
        home: Path | None,
        caller_plugin_id: str,
        capability_name: str,
        command_origin: str,
        provider_id: str | None = None,
        plugin_source_roots: Iterable[Path] = (),
        runtime_loading_result: Any | None = None,
    ) -> CapabilityInvocationPreflightInspectionResult: ...


class _ProviderRuntimeRouteSealer(Protocol):
    def __call__(
        self,
        *,
        runtime_snapshot: PluginRuntimeLoadingResult,
        provider_id: str,
        provider_plugin_id: str,
        capability_name: str,
        risk_class: RiskClass,
        contract_steward_plugin_id: str,
        contract_id: str,
        contract_digest: str,
        require_context: bool,
    ) -> object: ...


class _ProviderRuntimeRouteRevalidator(Protocol):
    def __call__(
        self,
        *,
        runtime_snapshot: PluginRuntimeLoadingResult,
        seal: object,
    ) -> None: ...


class _ProviderDurableLifecycleInspector(Protocol):
    def __call__(
        self,
        *,
        app_home: Path,
        plugin_id: str,
    ) -> ActivatedPluginManifestDigest | None: ...


class _FocusSnapshotReader(Protocol):
    def __call__(
        self,
        *,
        app_home: Path,
        focus_session_id: str,
        focus_turn_id: str | None,
    ) -> SpatialSemanticCandidateSnapshot | None: ...


class _RecordSnapshotReader(Protocol):
    def __call__(
        self,
        *,
        app_home: Path,
        plugin_source_roots: Iterable[Path],
        limit: int = 257,
    ) -> DomainRecordSemanticSnapshot: ...


class _ActivatedRecordCatalogReader(Protocol):
    def __call__(
        self,
        *,
        app_home: Path,
        plugin_source_roots: Iterable[Path],
    ) -> tuple[ActivatedDomainRecordType, ...]: ...


@dataclass(frozen=True, slots=True)
class _ProviderSelection:
    state: Literal["ready", "denied", "unavailable"]
    provider: SpatialSemanticRecordNeighborhoodProvider | None = None
    runtime_snapshot: PluginRuntimeLoadingResult | None = None
    runtime_route: object | None = None


@dataclass(frozen=True, slots=True)
class _RecordItem:
    row: DomainRecordSemanticRow

    def provider_payload(self) -> Mapping[str, Any]:
        return {
            "record_type_id": self.row.record_type_id,
            "record_id": self.row.record_id,
            "revision": self.row.revision,
            "text": self.row.semantic_text,
        }


def _materialize_records(
    snapshot: DomainRecordSemanticSnapshot,
    catalog: tuple[ActivatedDomainRecordType, ...],
) -> tuple[tuple[_RecordItem, ...], bool]:
    declarations = {
        (
            item.declaring_plugin_id,
            item.declaration.record_type_id,
            item.declaration_digest,
        ): item
        for item in catalog
    }
    items: list[_RecordItem] = []
    aggregate = 0
    truncated = snapshot.truncated or len(snapshot.rows) > MAX_SPATIAL_RECORD_CANDIDATE_ITEMS
    for row in snapshot.rows[:MAX_SPATIAL_RECORD_CANDIDATE_ITEMS]:
        declaration = declarations.get(
            (row.declaring_plugin_id, row.record_type_id, row.declaration_digest)
        )
        if declaration is None or not _valid_semantic_text(row.semantic_text):
            truncated = True
            continue
        item_bytes = len(row.semantic_text.encode("utf-8"))
        if aggregate + item_bytes > MAX_SPATIAL_RECORD_CANDIDATE_TEXT_BYTES:
            truncated = True
            break
        items.append(_RecordItem(row=row))
        aggregate += item_bytes
    return tuple(items), truncated


def _valid_semantic_text(value: str) -> bool:
    if type(value) is not str or not value:
        return False
    try:
        return len(value.encode("utf-8", errors="strict")) <= MAX_SPATIAL_RECORD_TEXT_BYTES
    except UnicodeEncodeError:
        return False


def _public_record(row: DomainRecordSemanticRow) -> SpatialSemanticRecord:
    return SpatialSemanticRecord(
        record_type_id=row.record_type_id,
        record_id=row.record_id,
        revision=row.revision,
        version_brane_id=row.current_version_brane_id,
        label=_bounded_scalars(row.label, maximum=160),
        summary=_bounded_scalars(row.summary, maximum=512),
        updated_at=row.changed_at,
        source_event_sequence=row.changed_event_sequence,
    )


def _bounded_scalars(value: str, *, maximum: int) -> str:
    if len(value) <= maximum:
        return value
    return value[: maximum - 1].rstrip() + "…"


def read_record_inputs(*, app_home, plugin_source_roots, snapshot_reader, catalog_reader, limit):
    """Read both domain-owned record inputs with the same source coordinates."""
    try:
        return (
            snapshot_reader(
                app_home=app_home, plugin_source_roots=plugin_source_roots, limit=limit
            ),
            catalog_reader(app_home=app_home, plugin_source_roots=plugin_source_roots),
        )
    except (DomainRecordQueryUnavailable, DomainRecordCatalogUnavailable) as exc:
        raise SpatialSemanticRecordNeighborhoodUnavailable(
            "semantic domain-record facts could not be read."
        ) from exc
