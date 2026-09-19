from __future__ import annotations

import math
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, Protocol

from branespace.app.services.extensions.domain_records import (
    ActivatedDomainRecordType,
    DomainRecordCatalogUnavailable,
    list_activated_domain_record_types,
)
from branespace.app.services.extensions.domain_records.dtos import (
    DomainRecordSemanticRow,
    DomainRecordSemanticSnapshot,
)
from branespace.app.services.extensions.domain_records.queries import DomainRecordQueryUnavailable
from branespace.app.services.extensions.domain_records.semantic_authorities import (
    EMPTY_DOMAIN_RECORD_CORPUS_WATERMARK,
)
from branespace.app.services.extensions.domain_records.semantic_snapshots import (
    read_domain_record_semantic_authority_snapshot,
)
from branespace.app.services.extensions.management.lifecycle.queries import (
    activation_statuses_for_home,
    lifecycle_records_for_home,
)
from branespace.app.services.extensions.runtime import (
    MountedPluginRuntime,
    PluginRuntimeLoadingResult,
    current_runtime_loading_result,
)
from branespace.app.services.extensions.runtime.loading.dtos import ActivatedPluginManifestDigest
from branespace.app.services.extensions.runtime.loading.queries import (
    _revalidate_exact_provider_runtime_route,
    _seal_exact_provider_runtime_route,
)
from branespace.app.services.governance.capabilities.invocation_preflights import (
    CapabilityInvocationPreflightInspectionResult,
    inspect_capability_invocation_preflight,
)
from branespace.app.services.governance.capabilities.invocations import invoke_capability_provider
from branespace.app.services.governance.capabilities.invocations.dtos import (
    CapabilityProviderInvocationResult,
)
from branespace.app.services.relevance.spatial_neighborhoods import (
    DEFAULT_SPATIAL_PROVIDER_DEADLINE_SECONDS,
    SpatialProviderInvocationLane,
)
from branespace.bootstrap.adapters.object_store.local.store import LocalObjectStore
from branespace.bootstrap.home.paths import resolve_home
from branespace.data_layer.sqlite.relevance.spatial_neighborhoods import (
    SpatialSemanticCandidateRecord,
    SpatialSemanticCandidateSnapshot,
    SpatialSemanticCandidateStoreError,
    read_spatial_semantic_candidate_snapshot,
)
from branespace.kernel.domain.agents.sessions.session_turns import (
    AgentSessionTurnValidationError,
    validate_uuid,
)
from branespace.kernel.domain.extensions.plugins import PluginLifecycleState
from branespace.kernel.domain.governance.commands import (
    LOCAL_CLI_COMMAND_ORIGIN,
    LOCAL_HTTP_COMMAND_ORIGIN,
)
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.spatial.semantic_neighborhood_rank import (
    MAX_SPATIAL_CONTENT_OBJECT_BYTES,
    MAX_SPATIAL_FOCUS_TURNS,
)
from branespace.kernel.domain.spatial.semantic_record_neighborhood_rank import (
    MAX_SPATIAL_RECORD_CANDIDATE_ITEMS,
    MAX_SPATIAL_RECORD_CANDIDATE_TEXT_BYTES,
    MAX_SPATIAL_RECORD_FOCUS_ITEMS,
    MAX_SPATIAL_RECORD_FOCUS_TEXT_BYTES,
    MAX_SPATIAL_RECORD_NEIGHBORS,
    MAX_SPATIAL_RECORD_TEXT_BYTES,
    SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_CALLER_PLUGIN_ID,
    SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_CAPABILITY_NAME,
    SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_CONTRACT_DIGEST,
    SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_CONTRACT_ID,
    SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_CONTRACT_STEWARD_PLUGIN_ID,
    SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_DEFAULT_PROVIDER_ID,
    SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_REQUEST_SCHEMA_ID,
    SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_SCHEMA_VERSION,
    SpatialSemanticRecordNeighborhoodContractValidationError,
    SpatialSemanticRecordNeighborhoodRankRequest,
    SpatialSemanticRecordNeighborhoodRankResponse,
    validate_semantic_record_rank_response_for_request,
)
from branespace.kernel.domain.substrate.message_content import (
    MessageContentValidationError,
    message_content_payload_from_bytes,
)
from branespace.kernel.domain.substrate.objects import (
    ObjectId,
    ObjectIdValidationError,
    ObjectNotFoundError,
    ObjectStoreIntegrityError,
)
from branespace.kernel.ports.substrate.secrets import SecretVault

from .dtos import (
    SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_PROJECTION_SCHEMA_ID,
    SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_PROJECTION_SCHEMA_VERSION,
    SpatialSemanticRecord,
    SpatialSemanticRecordEdge,
    SpatialSemanticRecordNeighborhoodProvider,
    SpatialSemanticRecordNeighborhoodQuery,
    SpatialSemanticRecordNeighborhoodResult,
)

_ALLOWED_ORIGINS = frozenset((LOCAL_CLI_COMMAND_ORIGIN, LOCAL_HTTP_COMMAND_ORIGIN))


class SpatialSemanticRecordNeighborhoodError(RuntimeError):
    """Base error for the transport-neutral semantic-record query."""


class SpatialSemanticRecordNeighborhoodNotFound(SpatialSemanticRecordNeighborhoodError):
    pass


class SpatialSemanticRecordNeighborhoodConflict(SpatialSemanticRecordNeighborhoodError):
    pass


class SpatialSemanticRecordNeighborhoodUnavailable(SpatialSemanticRecordNeighborhoodError):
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
class _FocusItem:
    source_message_id: str
    text: str

    def provider_payload(self) -> Mapping[str, Any]:
        return {"source_message_id": self.source_message_id, "text": self.text}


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


def _inspect_durable_plugin_runtime_identity(
    *,
    app_home: Path,
    plugin_id: str,
) -> ActivatedPluginManifestDigest | None:
    lifecycle_records, lifecycle_error = lifecycle_records_for_home(app_home)
    activation_statuses, activation_error = activation_statuses_for_home(app_home)
    if lifecycle_error is not None or activation_error is not None:
        return None
    records = tuple(record for record in lifecycle_records if record.plugin_id == plugin_id)
    if len(records) != 1:
        return None
    record = records[0]
    status = activation_statuses.get(plugin_id)
    if (
        record.state is not PluginLifecycleState.ENABLED
        or status is None
        or not status.activated
        or status.version != record.version
    ):
        return None
    try:
        return ActivatedPluginManifestDigest(
            plugin_id=plugin_id,
            manifest_digest=status.manifest_digest,
            runtime_artifact_revision=status.runtime_artifact_revision,
        )
    except TypeError, ValueError:
        return None


class SpatialSemanticRecordNeighborhoodService:
    """Build a bounded, current-only domain-record spatial projection."""

    def __init__(
        self,
        *,
        app_home: Path,
        plugin_source_roots: Iterable[str | Path],
        runtime_loading_result: PluginRuntimeLoadingResult | MountedPluginRuntime | None = None,
        provider_invoker: _ProviderInvoker = invoke_capability_provider,
        provider_preflight_inspector: _ProviderPreflightInspector = (
            inspect_capability_invocation_preflight
        ),
        provider_runtime_route_sealer: _ProviderRuntimeRouteSealer = (
            _seal_exact_provider_runtime_route
        ),
        provider_runtime_route_revalidator: _ProviderRuntimeRouteRevalidator = (
            _revalidate_exact_provider_runtime_route
        ),
        provider_durable_lifecycle_inspector: _ProviderDurableLifecycleInspector = (
            _inspect_durable_plugin_runtime_identity
        ),
        provider_invocation_lane: SpatialProviderInvocationLane | None = None,
        provider_deadline_seconds: float = DEFAULT_SPATIAL_PROVIDER_DEADLINE_SECONDS,
        focus_snapshot_reader: _FocusSnapshotReader = (read_spatial_semantic_candidate_snapshot),
        record_snapshot_reader: _RecordSnapshotReader | None = None,
        activated_record_catalog_reader: _ActivatedRecordCatalogReader = (
            list_activated_domain_record_types
        ),
        secret_vault: SecretVault | None = None,
    ) -> None:
        _validate_deadline(provider_deadline_seconds)
        self._app_home = resolve_home(app_home)
        self._plugin_source_roots = tuple(Path(root) for root in plugin_source_roots)
        self._runtime_source = runtime_loading_result
        self._provider_invoker = provider_invoker
        self._provider_preflight_inspector = provider_preflight_inspector
        self._provider_runtime_route_sealer = provider_runtime_route_sealer
        self._provider_runtime_route_revalidator = provider_runtime_route_revalidator
        self._provider_durable_lifecycle_inspector = provider_durable_lifecycle_inspector
        self._provider_invocation_lane = provider_invocation_lane or SpatialProviderInvocationLane()
        self._provider_deadline_seconds = provider_deadline_seconds
        self._focus_snapshot_reader = focus_snapshot_reader
        self._record_snapshot_reader = record_snapshot_reader or (
            lambda **kwargs: read_domain_record_semantic_authority_snapshot(
                **kwargs,
                mounted_runtime=(
                    self._runtime_source
                    if type(self._runtime_source) is MountedPluginRuntime
                    else None
                ),
                vault=secret_vault,
            )
        )
        self._activated_record_catalog_reader = activated_record_catalog_reader

    def query(
        self,
        query: SpatialSemanticRecordNeighborhoodQuery,
    ) -> SpatialSemanticRecordNeighborhoodResult:
        focus_session_id = _uuid(query.focus_session_id, "focus_session_id")
        focus_turn_id = (
            None if query.focus_turn_id is None else _uuid(query.focus_turn_id, "focus_turn_id")
        )
        if query.command_origin not in _ALLOWED_ORIGINS:
            raise SpatialSemanticRecordNeighborhoodConflict("command_origin is unsupported.")
        if (
            type(query.max_neighbors) is not int
            or not 1 <= query.max_neighbors <= MAX_SPATIAL_RECORD_NEIGHBORS
        ):
            raise SpatialSemanticRecordNeighborhoodConflict(
                "max_neighbors must be between 1 and 24."
            )

        focus_snapshot = self._read_focus_snapshot(
            focus_session_id=focus_session_id,
            focus_turn_id=focus_turn_id,
        )
        if focus_snapshot.focus_archived:
            raise SpatialSemanticRecordNeighborhoodConflict("focus session is archived.")
        if focus_turn_id is not None and not focus_snapshot.focus_records:
            raise SpatialSemanticRecordNeighborhoodNotFound(
                "focus turn was not found or is incomplete."
            )
        focus_items, focus_truncated = self._materialize_focus(focus_snapshot.focus_records)
        conversation_watermark = _conversation_watermark(focus_snapshot)
        if focus_snapshot.focus_records and not focus_items:
            return self._result(
                state="unavailable",
                reason_code="focus_content_unavailable",
                reason="Completed focus content is unavailable to the bounded local projection.",
                focus_session_id=focus_session_id,
                focus_turn_id=focus_turn_id,
                conversation_watermark=conversation_watermark,
                domain_record_corpus_watermark=EMPTY_DOMAIN_RECORD_CORPUS_WATERMARK,
                truncated=True,
            )

        record_snapshot, catalog = self._read_record_inputs()
        record_corpus_watermark = (
            record_snapshot.corpus_watermark or EMPTY_DOMAIN_RECORD_CORPUS_WATERMARK
        )
        record_items, record_truncated = _materialize_records(record_snapshot, catalog)
        truncated = (
            focus_truncated
            or record_truncated
            or len(focus_snapshot.focus_records) == MAX_SPATIAL_FOCUS_TURNS
        )
        selection = self._select_provider(query.command_origin)
        if selection.state != "ready":
            return self._provider_selection_failure(
                selection=selection,
                focus_session_id=focus_session_id,
                focus_turn_id=focus_turn_id,
                conversation_watermark=conversation_watermark,
                domain_record_corpus_watermark=record_corpus_watermark,
                truncated=truncated,
            )
        if not self._inputs_are_current(
            focus_snapshot=focus_snapshot,
            focus_items=focus_items,
            focus_truncated=focus_truncated,
            record_snapshot=record_snapshot,
            catalog=catalog,
            record_items=record_items,
            record_truncated=record_truncated,
            focus_session_id=focus_session_id,
            focus_turn_id=focus_turn_id,
        ):
            return self._drift_result(
                reason_code="canonical_input_drifted",
                reason="Canonical conversation or domain-record content changed during ranking.",
                focus_session_id=focus_session_id,
                focus_turn_id=focus_turn_id,
                conversation_watermark=conversation_watermark,
                domain_record_corpus_watermark=record_corpus_watermark,
                provider=selection.provider,
            )
        if not self._provider_runtime_route_is_current(selection):
            return self._drift_result(
                reason_code="provider_runtime_drifted",
                reason="The exact semantic-record provider runtime changed during ranking.",
                focus_session_id=focus_session_id,
                focus_turn_id=focus_turn_id,
                conversation_watermark=conversation_watermark,
                domain_record_corpus_watermark=record_corpus_watermark,
                provider=selection.provider,
            )
        if not focus_items or not record_items:
            return self._result(
                state="empty",
                reason_code=(
                    "focus_has_no_completed_turns"
                    if not focus_items
                    else "no_active_domain_record_candidates"
                ),
                reason=(
                    "The focus session has no completed turns yet."
                    if not focus_items
                    else "No eligible active plugin domain records are available."
                ),
                focus_session_id=focus_session_id,
                focus_turn_id=focus_turn_id,
                conversation_watermark=conversation_watermark,
                domain_record_corpus_watermark=record_corpus_watermark,
                truncated=truncated,
                provider=selection.provider,
            )

        request_payload: dict[str, Any] = {
            "schema_id": SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_REQUEST_SCHEMA_ID,
            "schema_version": SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_SCHEMA_VERSION,
            "focus_session_id": focus_session_id,
            "max_neighbors": query.max_neighbors,
            "focus_items": [item.provider_payload() for item in focus_items],
            "record_items": [item.provider_payload() for item in record_items],
        }
        if focus_turn_id is not None:
            request_payload["focus_turn_id"] = focus_turn_id
        request = SpatialSemanticRecordNeighborhoodRankRequest(request_payload)
        deadline_result = self._provider_invocation_lane.invoke(
            lambda: self._invoke_selected_provider(
                selection=selection,
                command_origin=query.command_origin,
                payload=request.payload,
            ),
            deadline_seconds=self._provider_deadline_seconds,
        )
        if deadline_result.state != "completed":
            code, reason = _deadline_failure(deadline_result.state)
            return self._result(
                state="unavailable",
                reason_code=code,
                reason=reason,
                focus_session_id=focus_session_id,
                focus_turn_id=focus_turn_id,
                conversation_watermark=conversation_watermark,
                domain_record_corpus_watermark=record_corpus_watermark,
                truncated=truncated,
                provider=selection.provider,
            )
        invocation = deadline_result.invocation
        if type(invocation) is not CapabilityProviderInvocationResult:
            return self._provider_invocation_failure(
                invocation_state="unavailable",
                focus_session_id=focus_session_id,
                focus_turn_id=focus_turn_id,
                conversation_watermark=conversation_watermark,
                domain_record_corpus_watermark=record_corpus_watermark,
                truncated=truncated,
                provider=selection.provider,
            )
        if not self._provider_runtime_route_is_current(selection):
            return self._drift_result(
                reason_code="provider_runtime_drifted",
                reason="The exact semantic-record provider runtime changed during ranking.",
                focus_session_id=focus_session_id,
                focus_turn_id=focus_turn_id,
                conversation_watermark=conversation_watermark,
                domain_record_corpus_watermark=record_corpus_watermark,
                provider=selection.provider,
            )
        provider = selection.provider
        response_envelope = invocation.response_envelope
        claimed_plugin_id = (
            getattr(response_envelope, "provider_plugin_id", None)
            if response_envelope is not None
            else None
        )
        if (
            provider is None
            or invocation.invocation_state != "succeeded"
            or response_envelope is None
        ):
            return self._provider_invocation_failure(
                invocation_state=invocation.invocation_state,
                focus_session_id=focus_session_id,
                focus_turn_id=focus_turn_id,
                conversation_watermark=conversation_watermark,
                domain_record_corpus_watermark=record_corpus_watermark,
                truncated=truncated,
                provider=provider,
            )
        if claimed_plugin_id != provider.provider_plugin_id:
            return self._result(
                state="unavailable",
                reason_code="provider_provenance_invalid",
                reason="The semantic-record provider response provenance is unavailable.",
                focus_session_id=focus_session_id,
                focus_turn_id=focus_turn_id,
                conversation_watermark=conversation_watermark,
                domain_record_corpus_watermark=record_corpus_watermark,
                truncated=truncated,
                provider=provider,
            )
        try:
            response = SpatialSemanticRecordNeighborhoodRankResponse.from_payload(
                response_envelope.data
            )
            validate_semantic_record_rank_response_for_request(request, response)
        except SpatialSemanticRecordNeighborhoodContractValidationError:
            return self._result(
                state="unavailable",
                reason_code="provider_response_invalid",
                reason="The semantic-record provider returned an invalid bounded response.",
                focus_session_id=focus_session_id,
                focus_turn_id=focus_turn_id,
                conversation_watermark=conversation_watermark,
                domain_record_corpus_watermark=record_corpus_watermark,
                truncated=truncated,
                provider=provider,
            )
        if not self._inputs_are_current(
            focus_snapshot=focus_snapshot,
            focus_items=focus_items,
            focus_truncated=focus_truncated,
            record_snapshot=record_snapshot,
            catalog=catalog,
            record_items=record_items,
            record_truncated=record_truncated,
            focus_session_id=focus_session_id,
            focus_turn_id=focus_turn_id,
        ):
            return self._drift_result(
                reason_code="canonical_input_drifted",
                reason="Canonical conversation or domain-record content changed during ranking.",
                focus_session_id=focus_session_id,
                focus_turn_id=focus_turn_id,
                conversation_watermark=conversation_watermark,
                domain_record_corpus_watermark=record_corpus_watermark,
                provider=provider,
            )

        ranked = sorted(
            response.neighbors,
            key=lambda neighbor: (
                -neighbor["score_micros"],
                neighbor["target_record_type_id"],
                neighbor["target_record_id"],
                neighbor["source_message_id"],
            ),
        )[: query.max_neighbors]
        rows_by_identity = {
            (item.row.record_type_id, item.row.record_id, item.row.revision): item.row
            for item in record_items
        }
        edges = tuple(
            SpatialSemanticRecordEdge(
                source_brane_id=neighbor["source_message_id"],
                target_record_type_id=neighbor["target_record_type_id"],
                target_record_id=neighbor["target_record_id"],
                target_revision=neighbor["target_revision"],
                kind="semantic_similarity",
                score=neighbor["score_micros"] / 1_000_000,
                rank=rank,
            )
            for rank, neighbor in enumerate(ranked, start=1)
        )
        selected_identities = {
            (
                edge.target_record_type_id,
                edge.target_record_id,
                edge.target_revision,
            )
            for edge in edges
        }
        records = tuple(
            _public_record(rows_by_identity[identity]) for identity in sorted(selected_identities)
        )
        return self._result(
            state="ready" if edges else "empty",
            reason_code=None if edges else "no_semantic_record_neighbors",
            reason=None if edges else "The local provider found no related domain records.",
            focus_session_id=focus_session_id,
            focus_turn_id=focus_turn_id,
            conversation_watermark=conversation_watermark,
            domain_record_corpus_watermark=record_corpus_watermark,
            truncated=truncated or len(response.neighbors) == query.max_neighbors,
            provider=provider,
            records=records,
            edges=edges,
        )

    def _read_focus_snapshot(
        self,
        *,
        focus_session_id: str,
        focus_turn_id: str | None,
    ) -> SpatialSemanticCandidateSnapshot:
        try:
            snapshot = self._focus_snapshot_reader(
                app_home=self._app_home,
                focus_session_id=focus_session_id,
                focus_turn_id=focus_turn_id,
            )
        except (SpatialSemanticCandidateStoreError, AgentSessionTurnValidationError) as exc:
            raise SpatialSemanticRecordNeighborhoodUnavailable(
                "semantic focus facts could not be read."
            ) from exc
        if snapshot is None:
            raise SpatialSemanticRecordNeighborhoodNotFound("focus session was not found.")
        return snapshot

    def _read_record_inputs(
        self,
    ) -> tuple[
        DomainRecordSemanticSnapshot,
        tuple[ActivatedDomainRecordType, ...],
    ]:
        try:
            return (
                self._record_snapshot_reader(
                    app_home=self._app_home,
                    plugin_source_roots=self._plugin_source_roots,
                    limit=MAX_SPATIAL_RECORD_CANDIDATE_ITEMS + 1,
                ),
                self._activated_record_catalog_reader(
                    app_home=self._app_home,
                    plugin_source_roots=self._plugin_source_roots,
                ),
            )
        except (
            DomainRecordQueryUnavailable,
            DomainRecordCatalogUnavailable,
        ) as exc:
            raise SpatialSemanticRecordNeighborhoodUnavailable(
                "semantic domain-record facts could not be read."
            ) from exc

    def _materialize_focus(
        self,
        records: tuple[SpatialSemanticCandidateRecord, ...],
    ) -> tuple[tuple[_FocusItem, ...], bool]:
        objects = LocalObjectStore(root=self._app_home / "objects")
        items: list[_FocusItem] = []
        aggregate = 0
        truncated = False
        for record in records:
            try:
                pair = (
                    _FocusItem(
                        source_message_id=record.submitted_message_id,
                        text=_read_text(objects, record.submitted_content_object_id),
                    ),
                    _FocusItem(
                        source_message_id=record.output_message_id,
                        text=_read_text(objects, record.output_content_object_id),
                    ),
                )
            except (
                OSError,
                ObjectIdValidationError,
                ObjectNotFoundError,
                ObjectStoreIntegrityError,
                MessageContentValidationError,
                UnicodeError,
                ValueError,
            ):
                truncated = True
                continue
            pair_bytes = sum(len(item.text.encode("utf-8")) for item in pair)
            if (
                len(items) + len(pair) > MAX_SPATIAL_RECORD_FOCUS_ITEMS
                or aggregate + pair_bytes > MAX_SPATIAL_RECORD_FOCUS_TEXT_BYTES
            ):
                truncated = True
                break
            items.extend(pair)
            aggregate += pair_bytes
        return tuple(items), truncated

    def _inputs_are_current(
        self,
        *,
        focus_snapshot: SpatialSemanticCandidateSnapshot,
        focus_items: tuple[_FocusItem, ...],
        focus_truncated: bool,
        record_snapshot: DomainRecordSemanticSnapshot,
        catalog: tuple[ActivatedDomainRecordType, ...],
        record_items: tuple[_RecordItem, ...],
        record_truncated: bool,
        focus_session_id: str,
        focus_turn_id: str | None,
    ) -> bool:
        try:
            current_focus = self._read_focus_snapshot(
                focus_session_id=focus_session_id,
                focus_turn_id=focus_turn_id,
            )
            current_focus_items, current_focus_truncated = self._materialize_focus(
                current_focus.focus_records
            )
            current_records, current_catalog = self._read_record_inputs()
            current_record_items, current_record_truncated = _materialize_records(
                current_records,
                current_catalog,
            )
        except SpatialSemanticRecordNeighborhoodError:
            return False
        return (
            not current_focus.focus_archived
            and current_focus.focus_title == focus_snapshot.focus_title
            and current_focus.focus_records == focus_snapshot.focus_records
            and current_focus_items == focus_items
            and current_focus_truncated is focus_truncated
            and current_records == record_snapshot
            and current_catalog == catalog
            and current_record_items == record_items
            and current_record_truncated is record_truncated
        )

    def _select_provider(self, command_origin: str) -> _ProviderSelection:
        try:
            supplied_runtime_snapshot = self._current_runtime_snapshot()
            preflight = self._provider_preflight_inspector(
                home=self._app_home,
                caller_plugin_id=(SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_CALLER_PLUGIN_ID),
                capability_name=(SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_CAPABILITY_NAME),
                command_origin=command_origin,
                provider_id=(SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_DEFAULT_PROVIDER_ID),
                plugin_source_roots=self._plugin_source_roots,
                runtime_loading_result=supplied_runtime_snapshot,
            )
        except Exception:
            return _ProviderSelection(state="unavailable")
        if type(preflight) is not CapabilityInvocationPreflightInspectionResult:
            return _ProviderSelection(state="unavailable")
        provider_plugin_id = preflight.selected_provider_plugin_id
        provider = (
            SpatialSemanticRecordNeighborhoodProvider(
                provider_id=preflight.selected_provider_id,
                provider_plugin_id=provider_plugin_id,
                capability_name=preflight.selected_capability_name,
            )
            if (
                preflight.selected_provider_id
                == SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_DEFAULT_PROVIDER_ID
                and provider_plugin_id == SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_CALLER_PLUGIN_ID
                and preflight.selected_capability_name
                == SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_CAPABILITY_NAME
            )
            else None
        )
        if (
            preflight.preflight_state == "ready"
            and preflight.command_allowed is True
            and preflight.caller_plugin_id
            == SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_CALLER_PLUGIN_ID
            and preflight.capability_name
            == SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_CAPABILITY_NAME
            and preflight.requested_provider_id
            == SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_DEFAULT_PROVIDER_ID
            and preflight.permission_allowed is True
            and preflight.selected_risk_class == RiskClass.LOW.value
            and preflight.caller_active is True
            and preflight.caller_declares_capability is True
            and preflight.selected_provider_handler_registered is True
            and preflight.handler_ready is True
            and provider is not None
        ):
            runtime_snapshot = preflight.runtime_loading_result
            if type(runtime_snapshot) is not PluginRuntimeLoadingResult or (
                supplied_runtime_snapshot is not None
                and runtime_snapshot is not supplied_runtime_snapshot
            ):
                return _ProviderSelection(state="unavailable", provider=provider)
            try:
                runtime_route = self._provider_runtime_route_sealer(
                    runtime_snapshot=runtime_snapshot,
                    provider_id=provider.provider_id,
                    provider_plugin_id=provider.provider_plugin_id,
                    capability_name=provider.capability_name,
                    risk_class=RiskClass.LOW,
                    contract_steward_plugin_id=(
                        SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_CONTRACT_STEWARD_PLUGIN_ID
                    ),
                    contract_id=SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_CONTRACT_ID,
                    contract_digest=(SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_CONTRACT_DIGEST),
                    require_context=False,
                )
                self._provider_runtime_route_revalidator(
                    runtime_snapshot=runtime_snapshot,
                    seal=runtime_route,
                )
            except Exception:
                return _ProviderSelection(state="unavailable", provider=provider)
            return _ProviderSelection(
                state="ready",
                provider=provider,
                runtime_snapshot=runtime_snapshot,
                runtime_route=runtime_route,
            )
        if preflight.preflight_state in {"command_denied", "admission_denied"}:
            return _ProviderSelection(state="denied", provider=provider)
        return _ProviderSelection(state="unavailable", provider=provider)

    def _current_runtime_snapshot(self) -> PluginRuntimeLoadingResult | None:
        if self._runtime_source is None:
            return None
        return current_runtime_loading_result(self._runtime_source)

    def _invoke_selected_provider(
        self,
        *,
        selection: _ProviderSelection,
        command_origin: str,
        payload: Mapping[str, Any],
    ) -> CapabilityProviderInvocationResult:
        if (
            not self._provider_runtime_route_is_current(selection)
            or selection.runtime_snapshot is None
        ):
            raise SpatialSemanticRecordNeighborhoodUnavailable(
                "exact provider runtime route changed before invocation."
            )
        return self._provider_invoker(
            home=self._app_home,
            caller_plugin_id=SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_CALLER_PLUGIN_ID,
            capability_name=SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_CAPABILITY_NAME,
            command_origin=command_origin,
            payload=payload,
            provider_id=SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_DEFAULT_PROVIDER_ID,
            plugin_source_roots=self._plugin_source_roots,
            runtime_loading_result=selection.runtime_snapshot,
        )

    def _provider_runtime_route_is_current(self, selection: _ProviderSelection) -> bool:
        runtime_snapshot = selection.runtime_snapshot
        if (
            selection.state != "ready"
            or type(runtime_snapshot) is not PluginRuntimeLoadingResult
            or selection.runtime_route is None
            or selection.provider is None
        ):
            return False
        try:
            current_runtime_snapshot = self._current_runtime_snapshot()
            if current_runtime_snapshot is not None:
                if current_runtime_snapshot is not runtime_snapshot:
                    return False
                runtime_snapshot = current_runtime_snapshot
            self._provider_runtime_route_revalidator(
                runtime_snapshot=runtime_snapshot,
                seal=selection.runtime_route,
            )
            provider_plugin_id = selection.provider.provider_plugin_id
            if type(provider_plugin_id) is not str:
                return False
            durable_identity = self._provider_durable_lifecycle_inspector(
                app_home=self._app_home,
                plugin_id=provider_plugin_id,
            )
            loaded_identities = tuple(
                identity
                for identity in runtime_snapshot.activated_manifest_digests
                if type(identity) is ActivatedPluginManifestDigest
                and identity.plugin_id == provider_plugin_id
            )
            if len(loaded_identities) != 1 or durable_identity != loaded_identities[0]:
                return False
        except Exception:
            return False
        return True

    def _provider_selection_failure(
        self,
        *,
        selection: _ProviderSelection,
        focus_session_id: str,
        focus_turn_id: str | None,
        conversation_watermark: int,
        domain_record_corpus_watermark: str,
        truncated: bool,
    ) -> SpatialSemanticRecordNeighborhoodResult:
        denied = selection.state == "denied"
        return self._result(
            state="denied" if denied else "unavailable",
            reason_code="provider_admission_denied" if denied else "provider_unavailable",
            reason=(
                "Core did not admit the exact local semantic-record provider."
                if denied
                else "The exact local semantic-record provider is unavailable."
            ),
            focus_session_id=focus_session_id,
            focus_turn_id=focus_turn_id,
            conversation_watermark=conversation_watermark,
            domain_record_corpus_watermark=domain_record_corpus_watermark,
            truncated=truncated,
            provider=selection.provider,
        )

    def _provider_invocation_failure(
        self,
        *,
        invocation_state: str,
        focus_session_id: str,
        focus_turn_id: str | None,
        conversation_watermark: int,
        domain_record_corpus_watermark: str,
        truncated: bool,
        provider: SpatialSemanticRecordNeighborhoodProvider | None,
    ) -> SpatialSemanticRecordNeighborhoodResult:
        denied = invocation_state in {
            "command_denied",
            "admission_denied",
            "permission_denied",
        }
        return self._result(
            state="denied" if denied else "unavailable",
            reason_code=f"provider_{invocation_state}",
            reason=(
                "Core did not admit the exact local semantic-record provider."
                if denied
                else "The exact local semantic-record provider is unavailable."
            ),
            focus_session_id=focus_session_id,
            focus_turn_id=focus_turn_id,
            conversation_watermark=conversation_watermark,
            domain_record_corpus_watermark=domain_record_corpus_watermark,
            truncated=truncated,
            provider=provider,
        )

    def _drift_result(
        self,
        *,
        reason_code: str,
        reason: str,
        focus_session_id: str,
        focus_turn_id: str | None,
        conversation_watermark: int,
        domain_record_corpus_watermark: str,
        provider: SpatialSemanticRecordNeighborhoodProvider | None,
    ) -> SpatialSemanticRecordNeighborhoodResult:
        return self._result(
            state="unavailable",
            reason_code=reason_code,
            reason=reason,
            focus_session_id=focus_session_id,
            focus_turn_id=focus_turn_id,
            conversation_watermark=conversation_watermark,
            domain_record_corpus_watermark=domain_record_corpus_watermark,
            truncated=True,
            provider=provider,
        )

    def _result(
        self,
        *,
        state: str,
        reason_code: str | None,
        reason: str | None,
        focus_session_id: str,
        focus_turn_id: str | None,
        conversation_watermark: int,
        domain_record_corpus_watermark: str,
        truncated: bool,
        provider: SpatialSemanticRecordNeighborhoodProvider | None = None,
        records: tuple[SpatialSemanticRecord, ...] = (),
        edges: tuple[SpatialSemanticRecordEdge, ...] = (),
    ) -> SpatialSemanticRecordNeighborhoodResult:
        return SpatialSemanticRecordNeighborhoodResult(
            schema_id=SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_PROJECTION_SCHEMA_ID,
            schema_version=(SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_PROJECTION_SCHEMA_VERSION),
            state=state,
            reason_code=reason_code,
            reason=reason,
            focus_session_id=focus_session_id,
            focus_turn_id=focus_turn_id,
            conversation_watermark=conversation_watermark,
            domain_record_corpus_watermark=domain_record_corpus_watermark,
            provider=provider
            or SpatialSemanticRecordNeighborhoodProvider(
                provider_id=(SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_DEFAULT_PROVIDER_ID),
                provider_plugin_id=None,
                capability_name=(SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_CAPABILITY_NAME),
            ),
            truncated=truncated,
            records=records,
            edges=edges,
        )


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


def _read_text(objects: LocalObjectStore, content_object_id: str) -> str:
    content = objects.get_bounded(
        ObjectId(content_object_id),
        max_bytes=MAX_SPATIAL_CONTENT_OBJECT_BYTES,
    )
    if content is None:
        raise ValueError("message content exceeds the closed object bound.")
    payload = message_content_payload_from_bytes(content)
    return "\n\n".join(block["text"] for block in payload["blocks"])


def _conversation_watermark(snapshot: SpatialSemanticCandidateSnapshot) -> int:
    return max(
        (record.completed_event_sequence for record in snapshot.focus_records),
        default=0,
    )


def _deadline_failure(state: str) -> tuple[str, str]:
    if state == "timed_out":
        return (
            "provider_deadline_exceeded",
            "The local semantic-record provider exceeded its bounded deadline.",
        )
    if state == "busy":
        return (
            "provider_invocation_in_flight",
            "A prior local semantic-record provider attempt is still settling.",
        )
    return (
        "provider_invocation_unavailable",
        "The local semantic-record provider could not be invoked.",
    )


def _validate_deadline(value: float) -> None:
    if (
        isinstance(value, bool)
        or not isinstance(value, int | float)
        or not math.isfinite(value)
        or value <= 0
    ):
        raise ValueError("deadline_seconds must be a finite positive number.")


def _uuid(value: str, field_name: str) -> str:
    try:
        return validate_uuid(field_name, value)
    except AgentSessionTurnValidationError as exc:
        raise SpatialSemanticRecordNeighborhoodConflict(f"{field_name} is invalid.") from exc


__all__ = (
    "SpatialSemanticRecordNeighborhoodConflict",
    "SpatialSemanticRecordNeighborhoodError",
    "SpatialSemanticRecordNeighborhoodNotFound",
    "SpatialSemanticRecordNeighborhoodService",
    "SpatialSemanticRecordNeighborhoodUnavailable",
)
