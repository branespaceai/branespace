from __future__ import annotations

import math
import time
import uuid
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from branespace.app.services.agents.sessions import (
    AgentSessionUnavailable,
    read_agent_session_corpus_revision,
)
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
from branespace.app.services.relevance.spatial_neighborhoods.pagination import (
    SpatialSemanticPageCursorError,
    SpatialSemanticPageCursorExpired,
    SpatialSemanticPageCursorInvalid,
    SpatialSemanticPageCursorStale,
    SpatialSemanticPageCursorStore,
    SpatialSemanticPageSnapshot,
    SpatialSemanticProviderCoordinate,
)
from branespace.bootstrap.adapters.object_store.local.store import LocalObjectStore
from branespace.bootstrap.home.paths import resolve_home
from branespace.data_layer.sqlite.relevance.spatial_neighborhoods import (
    MAX_SPATIAL_SEMANTIC_FOCUS_PAGE_MESSAGE_ITEMS,
    MAX_SPATIAL_SEMANTIC_FOCUS_PAGE_TURNS,
    SpatialSemanticCandidateRecord,
    SpatialSemanticFocusPage,
    SpatialSemanticFocusPageCursor,
    SpatialSemanticFocusPageStoreError,
    SpatialSemanticFocusPageValidationError,
    read_spatial_semantic_focus_page,
)
from branespace.kernel.domain.agents.sessions.session_turns import (
    AgentSessionTurnValidationError,
    validate_uuid,
)
from branespace.kernel.domain.governance.commands import (
    LOCAL_CLI_COMMAND_ORIGIN,
    LOCAL_HTTP_COMMAND_ORIGIN,
)
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.spatial.semantic_neighborhood_rank import (
    MAX_SPATIAL_CONTENT_OBJECT_BYTES,
)
from branespace.kernel.domain.spatial.semantic_record_neighborhood_rank_v2 import (
    MAX_SPATIAL_RECORD_V2_CANDIDATE_ITEMS,
    MAX_SPATIAL_RECORD_V2_CANDIDATE_TEXT_BYTES,
    MAX_SPATIAL_RECORD_V2_FOCUS_BATCH_ITEMS,
    MAX_SPATIAL_RECORD_V2_FOCUS_BATCH_TEXT_BYTES,
    MAX_SPATIAL_RECORD_V2_FOCUS_TEXT_BYTES,
    MAX_SPATIAL_RECORD_V2_RESULTS,
    MAX_SPATIAL_RECORD_V2_TEXT_BYTES,
    SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_CALLER_PLUGIN_ID,
    SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_CAPABILITY_NAME,
    SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_CONTRACT_DIGEST,
    SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_CONTRACT_ID,
    SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_CONTRACT_STEWARD_PLUGIN_ID,
    SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_DEFAULT_PROVIDER_ID,
    SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_REQUEST_SCHEMA_ID,
    SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_SCHEMA_VERSION,
    SpatialSemanticRecordNeighborhoodRankV2ContractValidationError,
    SpatialSemanticRecordNeighborhoodRankV2Request,
    SpatialSemanticRecordNeighborhoodRankV2Response,
    spatial_semantic_record_neighborhood_focus_batch_digest,
    validate_semantic_record_rank_v2_response_for_request,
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
    SpatialSemanticRecord,
    SpatialSemanticRecordEdge,
    SpatialSemanticRecordNeighborhoodProvider,
)
from .dtos_v2 import (
    MAX_SPATIAL_SEMANTIC_RECORD_PAGE_SIZE,
    SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_V2_PROJECTION_SCHEMA_ID,
    SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_V2_PROJECTION_SCHEMA_VERSION,
    SpatialSemanticRecordNeighborhoodV2Query,
    SpatialSemanticRecordNeighborhoodV2Result,
)
from .queries import (
    SpatialSemanticRecordNeighborhoodConflict,
    SpatialSemanticRecordNeighborhoodNotFound,
    SpatialSemanticRecordNeighborhoodUnavailable,
    _inspect_durable_plugin_runtime_identity,
)

_ALLOWED_ORIGINS = frozenset((LOCAL_CLI_COMMAND_ORIGIN, LOCAL_HTTP_COMMAND_ORIGIN))
DEFAULT_SPATIAL_RECORD_V2_QUERY_DEADLINE_SECONDS = 7.0


class SpatialSemanticRecordNeighborhoodV2CursorExpired(SpatialSemanticRecordNeighborhoodConflict):
    pass


class SpatialSemanticRecordNeighborhoodV2CursorStale(SpatialSemanticRecordNeighborhoodConflict):
    pass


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


@dataclass(frozen=True, slots=True)
class _ValidatedPageItem:
    record: SpatialSemanticRecord
    edge: SpatialSemanticRecordEdge


class SpatialSemanticRecordNeighborhoodV2Service:
    """Stream complete focus into one exact record provider and page its rank."""

    def __init__(
        self,
        *,
        app_home: Path,
        plugin_source_roots: Iterable[str | Path],
        runtime_loading_result: PluginRuntimeLoadingResult | MountedPluginRuntime | None = None,
        provider_invoker: Callable[..., CapabilityProviderInvocationResult] = (
            invoke_capability_provider
        ),
        provider_preflight_inspector: Callable[..., Any] = (
            inspect_capability_invocation_preflight
        ),
        provider_runtime_route_sealer: Callable[..., object] = (_seal_exact_provider_runtime_route),
        provider_runtime_route_revalidator: Callable[..., None] = (
            _revalidate_exact_provider_runtime_route
        ),
        provider_durable_lifecycle_inspector: Callable[..., Any] = (
            _inspect_durable_plugin_runtime_identity
        ),
        provider_invocation_lane: SpatialProviderInvocationLane | None = None,
        page_cursor_store: SpatialSemanticPageCursorStore | None = None,
        provider_deadline_seconds: float = DEFAULT_SPATIAL_PROVIDER_DEADLINE_SECONDS,
        query_deadline_seconds: float = DEFAULT_SPATIAL_RECORD_V2_QUERY_DEADLINE_SECONDS,
        clock: Callable[[], float] = time.monotonic,
        corpus_revision_reader: Callable[..., int] = read_agent_session_corpus_revision,
        focus_page_reader: Callable[..., SpatialSemanticFocusPage | None] = (
            read_spatial_semantic_focus_page
        ),
        record_snapshot_reader: Callable[..., DomainRecordSemanticSnapshot] | None = None,
        activated_record_catalog_reader: Callable[
            ..., tuple[ActivatedDomainRecordType, ...]
        ] = list_activated_domain_record_types,
        secret_vault: SecretVault | None = None,
    ) -> None:
        _validate_deadline(provider_deadline_seconds, "provider_deadline_seconds")
        _validate_deadline(query_deadline_seconds, "query_deadline_seconds")
        self._app_home = resolve_home(app_home)
        self._plugin_source_roots = tuple(Path(root) for root in plugin_source_roots)
        self._runtime_source = runtime_loading_result
        self._provider_invoker = provider_invoker
        self._provider_preflight_inspector = provider_preflight_inspector
        self._provider_runtime_route_sealer = provider_runtime_route_sealer
        self._provider_runtime_route_revalidator = provider_runtime_route_revalidator
        self._provider_durable_lifecycle_inspector = provider_durable_lifecycle_inspector
        self._provider_invocation_lane = provider_invocation_lane or SpatialProviderInvocationLane()
        self._page_cursor_store = page_cursor_store or SpatialSemanticPageCursorStore()
        self._provider_deadline_seconds = provider_deadline_seconds
        self._query_deadline_seconds = query_deadline_seconds
        self._clock = clock
        self._corpus_revision_reader = corpus_revision_reader
        self._focus_page_reader = focus_page_reader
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

    def paged_query(
        self,
        query: SpatialSemanticRecordNeighborhoodV2Query,
    ) -> SpatialSemanticRecordNeighborhoodV2Result:
        focus_session_id = _uuid(query.focus_session_id, "focus_session_id")
        focus_turn_id = (
            None if query.focus_turn_id is None else _uuid(query.focus_turn_id, "focus_turn_id")
        )
        if query.command_origin not in _ALLOWED_ORIGINS:
            raise SpatialSemanticRecordNeighborhoodConflict("command_origin is unsupported.")
        caller_coordinate = _caller_coordinate(query.caller_coordinate)
        if query.cursor is None:
            if (
                type(query.page_size) is not int
                or not 1 <= query.page_size <= MAX_SPATIAL_SEMANTIC_RECORD_PAGE_SIZE
            ):
                raise SpatialSemanticRecordNeighborhoodConflict(
                    "page_size must be between 1 and 24."
                )
            return self._initial_page(
                focus_session_id=focus_session_id,
                focus_turn_id=focus_turn_id,
                page_size=query.page_size,
                command_origin=query.command_origin,
                caller_coordinate=caller_coordinate,
            )
        if query.page_size is not None:
            raise SpatialSemanticRecordNeighborhoodConflict(
                "page_size must be omitted for a continuation cursor."
            )
        return self._continuation_page(
            focus_session_id=focus_session_id,
            focus_turn_id=focus_turn_id,
            cursor_token=query.cursor,
            command_origin=query.command_origin,
            caller_coordinate=caller_coordinate,
        )

    def _initial_page(
        self,
        *,
        focus_session_id: str,
        focus_turn_id: str | None,
        page_size: int,
        command_origin: str,
        caller_coordinate: str,
    ) -> SpatialSemanticRecordNeighborhoodV2Result:
        deadline = self._clock() + self._query_deadline_seconds
        revision = self._read_corpus_revision()
        first_page = self._read_focus_page(
            focus_session_id=focus_session_id,
            focus_turn_id=focus_turn_id,
            corpus_revision=revision,
            cursor=None,
            deadline=deadline,
        )
        if first_page is None:
            raise SpatialSemanticRecordNeighborhoodNotFound("focus session was not found.")
        if first_page.focus_archived:
            raise SpatialSemanticRecordNeighborhoodConflict("focus session is archived.")
        if focus_turn_id is not None and not first_page.records:
            raise SpatialSemanticRecordNeighborhoodNotFound(
                "focus turn was not found or is incomplete."
            )

        self._require_query_deadline(deadline)
        record_snapshot, catalog = self._read_record_inputs()
        self._require_query_deadline(deadline)
        record_watermark = _record_watermark(record_snapshot)
        record_items, candidate_truncated = _materialize_record_items(
            record_snapshot,
            catalog,
        )
        self._require_query_deadline(deadline)
        selection = self._select_provider(command_origin)
        self._require_query_deadline(deadline)
        if selection.state != "ready":
            return self._selection_failure(
                selection=selection,
                focus_session_id=focus_session_id,
                focus_turn_id=focus_turn_id,
                revision=revision,
                record_watermark=record_watermark,
                candidate_snapshot_truncated=candidate_truncated,
            )
        if not first_page.records:
            self._require_inputs_current(
                revision=revision,
                selection=selection,
                record_snapshot=record_snapshot,
                catalog=catalog,
                record_items=record_items,
                candidate_truncated=candidate_truncated,
                deadline=deadline,
            )
            return self._result(
                state="empty",
                reason_code="focus_has_no_completed_turns",
                reason="The focus session has no completed turns yet.",
                focus_session_id=focus_session_id,
                focus_turn_id=focus_turn_id,
                revision=revision,
                record_watermark=record_watermark,
                provider=selection.provider,
                candidate_snapshot_truncated=candidate_truncated,
            )
        if not record_items:
            self._require_inputs_current(
                revision=revision,
                selection=selection,
                record_snapshot=record_snapshot,
                catalog=catalog,
                record_items=record_items,
                candidate_truncated=candidate_truncated,
                deadline=deadline,
            )
            return self._result(
                state="empty",
                reason_code="no_active_domain_record_candidates",
                reason="No eligible active plugin domain records are available.",
                focus_session_id=focus_session_id,
                focus_turn_id=focus_turn_id,
                revision=revision,
                record_watermark=record_watermark,
                provider=selection.provider,
                candidate_snapshot_truncated=candidate_truncated,
            )

        snapshot_id = str(uuid.uuid4())
        provider_snapshot_id: str | None = None
        generation = 0
        try:
            open_request = self._request(
                {
                    "schema_id": (SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_REQUEST_SCHEMA_ID),
                    "schema_version": (SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_SCHEMA_VERSION),
                    "operation": "open",
                    "snapshot_id": snapshot_id,
                    "focus_session_id": focus_session_id,
                }
            )
            open_response = self._invoke(
                selection=selection,
                command_origin=command_origin,
                request=open_request,
                deadline=deadline,
            )
            provider_snapshot_id = str(open_response.payload["provider_snapshot_id"])
            generation = self._stream_focus(
                selection=selection,
                command_origin=command_origin,
                deadline=deadline,
                snapshot_id=snapshot_id,
                provider_snapshot_id=provider_snapshot_id,
                revision=revision,
                focus_session_id=focus_session_id,
                focus_turn_id=focus_turn_id,
                first_page=first_page,
            )
            if generation == 0:
                self._require_query_deadline(deadline)
                return self._result(
                    state="empty",
                    reason_code="focus_has_no_supported_text",
                    reason="The focus session has no eligible object-backed text messages.",
                    focus_session_id=focus_session_id,
                    focus_turn_id=focus_turn_id,
                    revision=revision,
                    record_watermark=record_watermark,
                    provider=selection.provider,
                    candidate_snapshot_truncated=candidate_truncated,
                )
            self._require_inputs_current(
                revision=revision,
                selection=selection,
                record_snapshot=record_snapshot,
                catalog=catalog,
                record_items=record_items,
                candidate_truncated=candidate_truncated,
                deadline=deadline,
            )

            rank_request = self._request(
                {
                    "schema_id": (SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_REQUEST_SCHEMA_ID),
                    "schema_version": (SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_SCHEMA_VERSION),
                    "operation": "rank",
                    "snapshot_id": snapshot_id,
                    "provider_snapshot_id": provider_snapshot_id,
                    "snapshot_generation": generation,
                    "max_results": MAX_SPATIAL_RECORD_V2_RESULTS,
                    "record_items": [item.provider_payload() for item in record_items],
                }
            )
            rank_response = self._invoke(
                selection=selection,
                command_origin=command_origin,
                request=rank_request,
                deadline=deadline,
                defer_rank_source_validation=True,
            )
            _validate_rank_envelope(rank_request, rank_response)
            claimed_sources = tuple(
                str(neighbor["source_message_id"]) for neighbor in rank_response.neighbors
            )
            validated_sources = self._validated_focus_sources(
                focus_session_id=focus_session_id,
                focus_turn_id=focus_turn_id,
                revision=revision,
                claimed_ids=claimed_sources,
                deadline=deadline,
            )
            try:
                validate_semantic_record_rank_v2_response_for_request(
                    rank_request,
                    rank_response,
                    focus_message_ids=validated_sources,
                )
            except SpatialSemanticRecordNeighborhoodRankV2ContractValidationError as exc:
                raise SpatialSemanticRecordNeighborhoodUnavailable(
                    "whole-conversation semantic-record provider response is invalid."
                ) from exc
            self._require_inputs_current(
                revision=revision,
                selection=selection,
                record_snapshot=record_snapshot,
                catalog=catalog,
                record_items=record_items,
                candidate_truncated=candidate_truncated,
                deadline=deadline,
            )

            rows_by_identity = {
                (item.row.record_type_id, item.row.record_id, item.row.revision): item.row
                for item in record_items
            }
            results = tuple(
                _page_item(
                    row=rows_by_identity[
                        (
                            str(neighbor["target_record_type_id"]),
                            str(neighbor["target_record_id"]),
                            int(neighbor["target_revision"]),
                        )
                    ],
                    source_message_id=str(neighbor["source_message_id"]),
                    rank=int(neighbor["rank"]),
                    score_micros=int(neighbor["score_micros"]),
                )
                for neighbor in rank_response.neighbors
            )
            return self._publish_first_page(
                results=results,
                page_size=page_size,
                focus_session_id=focus_session_id,
                focus_turn_id=focus_turn_id,
                revision=revision,
                record_watermark=record_watermark,
                selection=selection,
                candidate_snapshot_truncated=candidate_truncated,
                caller_coordinate=caller_coordinate,
                deadline=deadline,
            )
        finally:
            if provider_snapshot_id is not None:
                self._close_provider_snapshot(
                    selection=selection,
                    command_origin=command_origin,
                    deadline=deadline,
                    snapshot_id=snapshot_id,
                    provider_snapshot_id=provider_snapshot_id,
                    generation=generation,
                )

    def _continuation_page(
        self,
        *,
        focus_session_id: str,
        focus_turn_id: str | None,
        cursor_token: str,
        command_origin: str,
        caller_coordinate: str,
    ) -> SpatialSemanticRecordNeighborhoodV2Result:
        deadline = self._clock() + self._query_deadline_seconds
        revision = self._read_corpus_revision()
        self._require_query_deadline(deadline)
        record_snapshot, catalog = self._read_record_inputs()
        self._require_query_deadline(deadline)
        record_watermark = _record_watermark(record_snapshot)
        record_items, candidate_truncated = _materialize_record_items(
            record_snapshot,
            catalog,
        )
        self._require_query_deadline(deadline)
        selection = self._select_provider(command_origin)
        self._require_query_deadline(deadline)
        if selection.state != "ready":
            raise SpatialSemanticRecordNeighborhoodUnavailable(
                "semantic-record provider is unavailable."
            )
        try:
            cursor = self._page_cursor_store.resolve(
                cursor_token,
                caller_coordinate=caller_coordinate,
                lane="record",
                app_home=self._app_home,
                focus_session_id=focus_session_id,
                focus_turn_id=focus_turn_id,
                conversation_watermark=revision,
                candidate_watermark=record_watermark,
                provider_coordinate=_provider_coordinate(selection),
            )
        except SpatialSemanticPageCursorInvalid as exc:
            raise SpatialSemanticRecordNeighborhoodConflict(
                "semantic-record page cursor is invalid."
            ) from exc
        except SpatialSemanticPageCursorExpired as exc:
            raise SpatialSemanticRecordNeighborhoodV2CursorExpired(
                "semantic-record page cursor has expired."
            ) from exc
        except SpatialSemanticPageCursorStale as exc:
            raise SpatialSemanticRecordNeighborhoodV2CursorStale(
                "semantic-record page cursor is stale."
            ) from exc
        except SpatialSemanticPageCursorError as exc:
            raise SpatialSemanticRecordNeighborhoodUnavailable(
                "semantic-record page cursor is unavailable."
            ) from exc

        if candidate_truncated is not cursor.snapshot.candidate_snapshot_truncated:
            self._page_cursor_store.close(cursor)
            raise SpatialSemanticRecordNeighborhoodV2CursorStale(
                "semantic-record candidate snapshot is stale."
            )

        try:
            items = tuple(_page_item_from_payload(payload) for payload in cursor.page)
        except KeyError, TypeError, ValueError:
            self._page_cursor_store.close(cursor)
            raise SpatialSemanticRecordNeighborhoodV2CursorExpired(
                "semantic-record page snapshot is unavailable."
            ) from None
        if not items:
            self._page_cursor_store.close(cursor)
            raise SpatialSemanticRecordNeighborhoodV2CursorExpired(
                "semantic-record page snapshot is exhausted."
            )
        current_rows = {
            (item.row.record_type_id, item.row.record_id, item.row.revision): item.row
            for item in record_items
        }
        if any(
            current_rows.get(
                (item.record.record_type_id, item.record.record_id, item.record.revision)
            )
            is None
            or _public_record(
                current_rows[
                    (
                        item.record.record_type_id,
                        item.record.record_id,
                        item.record.revision,
                    )
                ]
            )
            != item.record
            for item in items
        ):
            self._page_cursor_store.close(cursor)
            raise SpatialSemanticRecordNeighborhoodV2CursorStale(
                "semantic-record page targets are stale."
            )
        self._validated_focus_sources(
            focus_session_id=focus_session_id,
            focus_turn_id=focus_turn_id,
            revision=revision,
            claimed_ids=tuple(item.edge.source_brane_id for item in items),
            deadline=deadline,
        )
        self._require_inputs_current(
            revision=revision,
            selection=selection,
            record_snapshot=record_snapshot,
            catalog=catalog,
            record_items=record_items,
            candidate_truncated=candidate_truncated,
            deadline=deadline,
        )
        self._require_query_deadline(deadline)
        try:
            next_cursor = self._page_cursor_store.next_cursor(cursor)
        except SpatialSemanticPageCursorExpired as exc:
            raise SpatialSemanticRecordNeighborhoodV2CursorExpired(
                "semantic-record page cursor has expired."
            ) from exc
        except SpatialSemanticPageCursorError as exc:
            raise SpatialSemanticRecordNeighborhoodUnavailable(
                "semantic-record page cursor is unavailable."
            ) from exc
        return self._result_from_items(
            items=items,
            focus_session_id=focus_session_id,
            focus_turn_id=focus_turn_id,
            revision=revision,
            record_watermark=record_watermark,
            provider=selection.provider,
            candidate_snapshot_truncated=cursor.snapshot.candidate_snapshot_truncated,
            next_cursor=next_cursor,
        )

    def _stream_focus(
        self,
        *,
        selection: _ProviderSelection,
        command_origin: str,
        deadline: float,
        snapshot_id: str,
        provider_snapshot_id: str,
        revision: int,
        focus_session_id: str,
        focus_turn_id: str | None,
        first_page: SpatialSemanticFocusPage,
    ) -> int:
        generation = 0
        pending: tuple[_FocusItem, ...] | None = None
        batch: list[_FocusItem] = []
        batch_bytes = 0
        page: SpatialSemanticFocusPage | None = first_page
        while page is not None:
            self._require_query_current(revision, selection, deadline=deadline)
            materialized = _materialize_focus_page(self._app_home, page.records)
            self._require_query_deadline(deadline)
            for item in materialized:
                item_bytes = len(item.text.encode("utf-8"))
                if batch and (
                    len(batch) >= MAX_SPATIAL_RECORD_V2_FOCUS_BATCH_ITEMS
                    or batch_bytes + item_bytes > MAX_SPATIAL_RECORD_V2_FOCUS_BATCH_TEXT_BYTES
                ):
                    if pending is not None:
                        generation = self._append_focus(
                            selection=selection,
                            command_origin=command_origin,
                            deadline=deadline,
                            snapshot_id=snapshot_id,
                            provider_snapshot_id=provider_snapshot_id,
                            generation=generation,
                            items=pending,
                            final=False,
                        )
                    pending = tuple(batch)
                    batch = []
                    batch_bytes = 0
                batch.append(item)
                batch_bytes += item_bytes
            if page.next_cursor is None:
                page = None
            else:
                page = self._read_focus_page(
                    focus_session_id=focus_session_id,
                    focus_turn_id=focus_turn_id,
                    corpus_revision=revision,
                    cursor=page.next_cursor,
                    deadline=deadline,
                )
                if page is None or page.focus_archived:
                    raise SpatialSemanticRecordNeighborhoodUnavailable(
                        "whole-conversation focus changed during semantic-record ranking."
                    )
        if batch:
            if pending is not None:
                generation = self._append_focus(
                    selection=selection,
                    command_origin=command_origin,
                    deadline=deadline,
                    snapshot_id=snapshot_id,
                    provider_snapshot_id=provider_snapshot_id,
                    generation=generation,
                    items=pending,
                    final=False,
                )
            pending = tuple(batch)
        self._require_query_deadline(deadline)
        if pending is None:
            return 0
        return self._append_focus(
            selection=selection,
            command_origin=command_origin,
            deadline=deadline,
            snapshot_id=snapshot_id,
            provider_snapshot_id=provider_snapshot_id,
            generation=generation,
            items=pending,
            final=True,
        )

    def _append_focus(
        self,
        *,
        selection: _ProviderSelection,
        command_origin: str,
        deadline: float,
        snapshot_id: str,
        provider_snapshot_id: str,
        generation: int,
        items: tuple[_FocusItem, ...],
        final: bool,
    ) -> int:
        ordinal = generation + 1
        focus_payload = [item.provider_payload() for item in items]
        request = self._request(
            {
                "schema_id": (SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_REQUEST_SCHEMA_ID),
                "schema_version": (SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_SCHEMA_VERSION),
                "operation": "append_focus",
                "snapshot_id": snapshot_id,
                "provider_snapshot_id": provider_snapshot_id,
                "snapshot_generation": generation,
                "ordinal": ordinal,
                "batch_digest": spatial_semantic_record_neighborhood_focus_batch_digest(
                    snapshot_id=snapshot_id,
                    snapshot_generation=generation,
                    ordinal=ordinal,
                    focus_items=focus_payload,
                    final=final,
                ),
                "focus_items": focus_payload,
                "final": final,
            }
        )
        response = self._invoke(
            selection=selection,
            command_origin=command_origin,
            request=request,
            deadline=deadline,
        )
        return int(response.payload["snapshot_generation"])

    def _invoke(
        self,
        *,
        selection: _ProviderSelection,
        command_origin: str,
        request: SpatialSemanticRecordNeighborhoodRankV2Request,
        deadline: float,
        defer_rank_source_validation: bool = False,
    ) -> SpatialSemanticRecordNeighborhoodRankV2Response:
        remaining = deadline - self._clock()
        if remaining <= 0:
            raise SpatialSemanticRecordNeighborhoodUnavailable(
                "whole-conversation semantic-record query exceeded its bounded deadline."
            )
        deadline_result = self._provider_invocation_lane.invoke(
            lambda: self._invoke_selected_provider(
                selection=selection,
                command_origin=command_origin,
                payload=request.payload,
            ),
            deadline_seconds=min(self._provider_deadline_seconds, remaining),
        )
        if deadline_result.state != "completed":
            raise SpatialSemanticRecordNeighborhoodUnavailable(
                "whole-conversation semantic-record provider invocation is unavailable."
            )
        invocation = deadline_result.invocation
        if type(invocation) is not CapabilityProviderInvocationResult:
            raise SpatialSemanticRecordNeighborhoodUnavailable(
                "whole-conversation semantic-record provider invocation is unavailable."
            )
        envelope = invocation.response_envelope
        provider = selection.provider
        if (
            provider is None
            or invocation.invocation_state != "succeeded"
            or envelope is None
            or getattr(envelope, "provider_id", None) != provider.provider_id
            or getattr(envelope, "provider_plugin_id", None) != provider.provider_plugin_id
            or getattr(envelope, "capability_name", None) != provider.capability_name
        ):
            raise SpatialSemanticRecordNeighborhoodUnavailable(
                "whole-conversation semantic-record provider response is unavailable."
            )
        try:
            response = SpatialSemanticRecordNeighborhoodRankV2Response.from_payload(envelope.data)
            if not defer_rank_source_validation:
                validate_semantic_record_rank_v2_response_for_request(request, response)
        except SpatialSemanticRecordNeighborhoodRankV2ContractValidationError as exc:
            raise SpatialSemanticRecordNeighborhoodUnavailable(
                "whole-conversation semantic-record provider response is invalid."
            ) from exc
        if not self._provider_runtime_route_is_current(selection):
            raise SpatialSemanticRecordNeighborhoodUnavailable(
                "whole-conversation semantic-record provider runtime drifted."
            )
        return response

    def _validated_focus_sources(
        self,
        *,
        focus_session_id: str,
        focus_turn_id: str | None,
        revision: int,
        claimed_ids: tuple[str, ...],
        deadline: float,
    ) -> tuple[str, ...]:
        remaining = set(claimed_ids)
        found: set[str] = set()
        cursor: SpatialSemanticFocusPageCursor | None = None
        while remaining:
            self._require_query_deadline(deadline)
            self._require_revision(revision)
            page = self._read_focus_page(
                focus_session_id=focus_session_id,
                focus_turn_id=focus_turn_id,
                corpus_revision=revision,
                cursor=cursor,
                deadline=deadline,
            )
            if page is None or page.focus_archived:
                break
            materialized = _materialize_focus_page(self._app_home, page.records)
            self._require_query_deadline(deadline)
            for item in materialized:
                if item.source_message_id in remaining:
                    remaining.remove(item.source_message_id)
                    found.add(item.source_message_id)
            cursor = page.next_cursor
            if cursor is None:
                break
        self._require_query_deadline(deadline)
        self._require_revision(revision)
        if remaining:
            raise SpatialSemanticRecordNeighborhoodUnavailable(
                "semantic-record provider returned an unknown focus source."
            )
        return tuple(sorted(found))

    def _publish_first_page(
        self,
        *,
        results: tuple[_ValidatedPageItem, ...],
        page_size: int,
        focus_session_id: str,
        focus_turn_id: str | None,
        revision: int,
        record_watermark: str,
        selection: _ProviderSelection,
        candidate_snapshot_truncated: bool,
        caller_coordinate: str,
        deadline: float,
    ) -> SpatialSemanticRecordNeighborhoodV2Result:
        self._require_query_deadline(deadline)
        if not results:
            return self._result(
                state="empty",
                reason_code="no_semantic_record_neighbors",
                reason="The local provider found no related domain records.",
                focus_session_id=focus_session_id,
                focus_turn_id=focus_turn_id,
                revision=revision,
                record_watermark=record_watermark,
                provider=selection.provider,
                candidate_snapshot_truncated=candidate_snapshot_truncated,
            )
        snapshot = SpatialSemanticPageSnapshot(
            lane="record",
            app_home=self._app_home,
            focus_session_id=focus_session_id,
            focus_turn_id=focus_turn_id,
            conversation_watermark=revision,
            candidate_watermark=record_watermark,
            provider_coordinate=_provider_coordinate(selection),
            page_size=page_size,
            candidate_snapshot_truncated=candidate_snapshot_truncated,
            results=tuple(_page_item_payload(item) for item in results),
        )
        try:
            self._require_query_deadline(deadline)
            next_cursor = self._page_cursor_store.retain(
                snapshot,
                caller_coordinate=caller_coordinate,
            )
        except (SpatialSemanticPageCursorError, ValueError) as exc:
            raise SpatialSemanticRecordNeighborhoodUnavailable(
                "semantic-record page snapshot is unavailable."
            ) from exc
        return self._result_from_items(
            items=results[:page_size],
            focus_session_id=focus_session_id,
            focus_turn_id=focus_turn_id,
            revision=revision,
            record_watermark=record_watermark,
            provider=selection.provider,
            candidate_snapshot_truncated=candidate_snapshot_truncated,
            next_cursor=next_cursor,
        )

    def _result_from_items(
        self,
        *,
        items: tuple[_ValidatedPageItem, ...],
        focus_session_id: str,
        focus_turn_id: str | None,
        revision: int,
        record_watermark: str,
        provider: SpatialSemanticRecordNeighborhoodProvider | None,
        candidate_snapshot_truncated: bool,
        next_cursor: str | None,
    ) -> SpatialSemanticRecordNeighborhoodV2Result:
        return self._result(
            state="ready",
            reason_code=None,
            reason=None,
            focus_session_id=focus_session_id,
            focus_turn_id=focus_turn_id,
            revision=revision,
            record_watermark=record_watermark,
            provider=provider,
            candidate_snapshot_truncated=candidate_snapshot_truncated,
            next_cursor=next_cursor,
            records=tuple(item.record for item in items),
            edges=tuple(item.edge for item in items),
        )

    def _selection_failure(
        self,
        *,
        selection: _ProviderSelection,
        focus_session_id: str,
        focus_turn_id: str | None,
        revision: int,
        record_watermark: str,
        candidate_snapshot_truncated: bool,
    ) -> SpatialSemanticRecordNeighborhoodV2Result:
        denied = selection.state == "denied"
        return self._result(
            state="denied" if denied else "unavailable",
            reason_code="provider_admission_denied" if denied else "provider_unavailable",
            reason=(
                "Core did not admit the exact semantic-record provider."
                if denied
                else "The exact semantic-record provider is unavailable."
            ),
            focus_session_id=focus_session_id,
            focus_turn_id=focus_turn_id,
            revision=revision,
            record_watermark=record_watermark,
            provider=selection.provider,
            candidate_snapshot_truncated=candidate_snapshot_truncated,
        )

    def _result(
        self,
        *,
        state: str,
        reason_code: str | None,
        reason: str | None,
        focus_session_id: str,
        focus_turn_id: str | None,
        revision: int,
        record_watermark: str,
        provider: SpatialSemanticRecordNeighborhoodProvider | None,
        candidate_snapshot_truncated: bool,
        next_cursor: str | None = None,
        records: tuple[SpatialSemanticRecord, ...] = (),
        edges: tuple[SpatialSemanticRecordEdge, ...] = (),
    ) -> SpatialSemanticRecordNeighborhoodV2Result:
        return SpatialSemanticRecordNeighborhoodV2Result(
            schema_id=SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_V2_PROJECTION_SCHEMA_ID,
            schema_version=(SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_V2_PROJECTION_SCHEMA_VERSION),
            state=state,
            reason_code=reason_code,
            reason=reason,
            focus_session_id=focus_session_id,
            focus_turn_id=focus_turn_id,
            conversation_watermark=revision,
            domain_record_corpus_watermark=record_watermark,
            provider=provider
            or SpatialSemanticRecordNeighborhoodProvider(
                provider_id=(SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_DEFAULT_PROVIDER_ID),
                provider_plugin_id=None,
                capability_name=(SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_CAPABILITY_NAME),
            ),
            candidate_snapshot_truncated=candidate_snapshot_truncated,
            next_cursor=next_cursor,
            records=records,
            edges=edges,
        )

    def _read_record_inputs(
        self,
    ) -> tuple[DomainRecordSemanticSnapshot, tuple[ActivatedDomainRecordType, ...]]:
        try:
            return (
                self._record_snapshot_reader(
                    app_home=self._app_home,
                    plugin_source_roots=self._plugin_source_roots,
                    limit=MAX_SPATIAL_RECORD_V2_CANDIDATE_ITEMS + 1,
                ),
                self._activated_record_catalog_reader(
                    app_home=self._app_home,
                    plugin_source_roots=self._plugin_source_roots,
                ),
            )
        except (DomainRecordQueryUnavailable, DomainRecordCatalogUnavailable) as exc:
            raise SpatialSemanticRecordNeighborhoodUnavailable(
                "semantic domain-record facts could not be read."
            ) from exc

    def _read_focus_page(
        self,
        *,
        focus_session_id: str,
        focus_turn_id: str | None,
        corpus_revision: int,
        cursor: SpatialSemanticFocusPageCursor | None,
        deadline: float,
    ) -> SpatialSemanticFocusPage | None:
        self._require_query_deadline(deadline)
        if cursor is not None:
            try:
                if type(cursor) is not SpatialSemanticFocusPageCursor:
                    raise SpatialSemanticFocusPageValidationError("focus page cursor is invalid.")
                cursor._require_binding(
                    focus_session_id=focus_session_id,
                    focus_turn_id=focus_turn_id,
                    corpus_revision=corpus_revision,
                )
            except SpatialSemanticFocusPageValidationError as exc:
                self._require_query_deadline(deadline)
                raise SpatialSemanticRecordNeighborhoodUnavailable(
                    "whole-conversation focus facts are unavailable."
                ) from exc
        try:
            page = self._focus_page_reader(
                app_home=self._app_home,
                focus_session_id=focus_session_id,
                focus_turn_id=focus_turn_id,
                corpus_revision=corpus_revision,
                cursor=cursor,
            )
        except (
            SpatialSemanticFocusPageStoreError,
            SpatialSemanticFocusPageValidationError,
            AgentSessionTurnValidationError,
        ) as exc:
            self._require_query_deadline(deadline)
            raise SpatialSemanticRecordNeighborhoodUnavailable(
                "whole-conversation focus facts are unavailable."
            ) from exc
        self._require_query_deadline(deadline)
        try:
            _validate_focus_page(
                page,
                focus_session_id=focus_session_id,
                focus_turn_id=focus_turn_id,
                corpus_revision=corpus_revision,
                cursor=cursor,
            )
        except (
            AgentSessionTurnValidationError,
            ObjectIdValidationError,
            SpatialSemanticFocusPageValidationError,
            TypeError,
            UnicodeError,
            ValueError,
        ) as exc:
            self._require_query_deadline(deadline)
            raise SpatialSemanticRecordNeighborhoodUnavailable(
                "whole-conversation focus facts are unavailable."
            ) from exc
        self._require_query_deadline(deadline)
        return page

    def _require_inputs_current(
        self,
        *,
        revision: int,
        selection: _ProviderSelection,
        record_snapshot: DomainRecordSemanticSnapshot,
        catalog: tuple[ActivatedDomainRecordType, ...],
        record_items: tuple[_RecordItem, ...],
        candidate_truncated: bool,
        deadline: float,
    ) -> None:
        self._require_query_current(revision, selection, deadline=deadline)
        self._require_query_deadline(deadline)
        current_snapshot, current_catalog = self._read_record_inputs()
        self._require_query_deadline(deadline)
        current_items, current_truncated = _materialize_record_items(
            current_snapshot,
            current_catalog,
        )
        self._require_query_deadline(deadline)
        if (
            current_snapshot != record_snapshot
            or current_catalog != catalog
            or current_items != record_items
            or current_truncated is not candidate_truncated
        ):
            raise SpatialSemanticRecordNeighborhoodUnavailable(
                "domain-record corpus changed during semantic ranking."
            )
        self._require_query_current(revision, selection, deadline=deadline)

    def _require_query_current(
        self,
        revision: int,
        selection: _ProviderSelection,
        *,
        deadline: float,
    ) -> None:
        self._require_query_deadline(deadline)
        self._require_revision(revision)
        if not self._provider_runtime_route_is_current(selection):
            raise SpatialSemanticRecordNeighborhoodUnavailable(
                "semantic-record provider runtime changed during ranking."
            )
        self._require_query_deadline(deadline)

    def _require_query_deadline(self, deadline: float) -> None:
        if self._clock() >= deadline:
            raise SpatialSemanticRecordNeighborhoodUnavailable(
                "whole-conversation semantic-record query exceeded its bounded deadline."
            )

    def _require_revision(self, revision: int) -> None:
        if self._read_corpus_revision() != revision:
            raise SpatialSemanticRecordNeighborhoodUnavailable(
                "conversation corpus changed during semantic-record ranking."
            )

    def _read_corpus_revision(self) -> int:
        try:
            return self._corpus_revision_reader(app_home=self._app_home)
        except (AgentSessionUnavailable, OSError, ValueError) as exc:
            raise SpatialSemanticRecordNeighborhoodUnavailable(
                "conversation corpus revision is unavailable."
            ) from exc

    def _select_provider(self, command_origin: str) -> _ProviderSelection:
        try:
            supplied_runtime_snapshot = self._current_runtime_snapshot()
            preflight = self._provider_preflight_inspector(
                home=self._app_home,
                caller_plugin_id=(SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_CALLER_PLUGIN_ID),
                capability_name=(SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_CAPABILITY_NAME),
                command_origin=command_origin,
                provider_id=(SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_DEFAULT_PROVIDER_ID),
                plugin_source_roots=self._plugin_source_roots,
                runtime_loading_result=supplied_runtime_snapshot,
            )
        except Exception:
            return _ProviderSelection(state="unavailable")
        if type(preflight) is not CapabilityInvocationPreflightInspectionResult:
            return _ProviderSelection(state="unavailable")
        provider = (
            SpatialSemanticRecordNeighborhoodProvider(
                provider_id=preflight.selected_provider_id,
                provider_plugin_id=preflight.selected_provider_plugin_id,
                capability_name=preflight.selected_capability_name,
            )
            if (
                preflight.selected_provider_id
                == SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_DEFAULT_PROVIDER_ID
                and preflight.selected_provider_plugin_id
                == SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_CALLER_PLUGIN_ID
                and preflight.selected_capability_name
                == SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_CAPABILITY_NAME
            )
            else None
        )
        if (
            preflight.preflight_state == "ready"
            and preflight.command_allowed is True
            and preflight.caller_plugin_id
            == SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_CALLER_PLUGIN_ID
            and preflight.capability_name
            == SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_CAPABILITY_NAME
            and preflight.requested_provider_id
            == SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_DEFAULT_PROVIDER_ID
            and preflight.permission_allowed is True
            and preflight.caller_active is True
            and preflight.caller_declares_capability is True
            and preflight.selected_provider_handler_registered is True
            and preflight.handler_ready is True
            and preflight.selected_risk_class == RiskClass.LOW.value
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
                        SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_CONTRACT_STEWARD_PLUGIN_ID
                    ),
                    contract_id=SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_CONTRACT_ID,
                    contract_digest=(SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_CONTRACT_DIGEST),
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

    def _invoke_selected_provider(
        self,
        *,
        selection: _ProviderSelection,
        command_origin: str,
        payload: Mapping[str, Any],
    ) -> CapabilityProviderInvocationResult:
        if not self._provider_runtime_route_is_current(selection):
            raise SpatialSemanticRecordNeighborhoodUnavailable(
                "exact semantic-record provider route changed."
            )
        return self._provider_invoker(
            home=self._app_home,
            caller_plugin_id=(SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_CALLER_PLUGIN_ID),
            capability_name=(SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_CAPABILITY_NAME),
            command_origin=command_origin,
            payload=payload,
            provider_id=(SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_DEFAULT_PROVIDER_ID),
            plugin_source_roots=self._plugin_source_roots,
            runtime_loading_result=selection.runtime_snapshot,
        )

    def _provider_runtime_route_is_current(self, selection: _ProviderSelection) -> bool:
        runtime_snapshot = selection.runtime_snapshot
        provider = selection.provider
        if (
            selection.state != "ready"
            or type(runtime_snapshot) is not PluginRuntimeLoadingResult
            or selection.runtime_route is None
            or provider is None
            or type(provider.provider_plugin_id) is not str
        ):
            return False
        try:
            current = self._current_runtime_snapshot()
            if current is not None:
                if current is not runtime_snapshot:
                    return False
                runtime_snapshot = current
            self._provider_runtime_route_revalidator(
                runtime_snapshot=runtime_snapshot,
                seal=selection.runtime_route,
            )
            durable_identity = self._provider_durable_lifecycle_inspector(
                app_home=self._app_home,
                plugin_id=provider.provider_plugin_id,
            )
            loaded = tuple(
                identity
                for identity in runtime_snapshot.activated_manifest_digests
                if type(identity) is ActivatedPluginManifestDigest
                and identity.plugin_id == provider.provider_plugin_id
            )
            return len(loaded) == 1 and durable_identity == loaded[0]
        except Exception:
            return False

    def _current_runtime_snapshot(self) -> PluginRuntimeLoadingResult | None:
        if self._runtime_source is None:
            return None
        return current_runtime_loading_result(self._runtime_source)

    def _request(
        self,
        payload: Mapping[str, Any],
    ) -> SpatialSemanticRecordNeighborhoodRankV2Request:
        try:
            return SpatialSemanticRecordNeighborhoodRankV2Request(payload)
        except SpatialSemanticRecordNeighborhoodRankV2ContractValidationError as exc:
            raise SpatialSemanticRecordNeighborhoodUnavailable(
                "whole-conversation semantic-record request is unavailable."
            ) from exc

    def _close_provider_snapshot(
        self,
        *,
        selection: _ProviderSelection,
        command_origin: str,
        deadline: float,
        snapshot_id: str,
        provider_snapshot_id: str,
        generation: int,
    ) -> None:
        if self._clock() >= deadline or not self._provider_runtime_route_is_current(selection):
            return
        try:
            request = self._request(
                {
                    "schema_id": (SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_REQUEST_SCHEMA_ID),
                    "schema_version": (SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_SCHEMA_VERSION),
                    "operation": "close",
                    "snapshot_id": snapshot_id,
                    "provider_snapshot_id": provider_snapshot_id,
                    "snapshot_generation": generation,
                }
            )
            self._invoke(
                selection=selection,
                command_origin=command_origin,
                request=request,
                deadline=deadline,
            )
        except SpatialSemanticRecordNeighborhoodUnavailable:
            return


def _validate_focus_page(
    page: object,
    *,
    focus_session_id: str,
    focus_turn_id: str | None,
    corpus_revision: int,
    cursor: SpatialSemanticFocusPageCursor | None,
) -> None:
    if page is None:
        return
    if (
        type(page) is not SpatialSemanticFocusPage
        or page.focus_session_id != focus_session_id
        or page.focus_turn_id != focus_turn_id
        or page.corpus_revision != corpus_revision
        or type(page.focus_archived) is not bool
        or not _optional_bounded_text(page.focus_title, maximum_bytes=64 * 1024)
        or type(page.records) is not tuple
        or len(page.records) > MAX_SPATIAL_SEMANTIC_FOCUS_PAGE_TURNS
        or page.message_item_count > MAX_SPATIAL_SEMANTIC_FOCUS_PAGE_MESSAGE_ITEMS
    ):
        raise ValueError("focus page is invalid.")
    if page.focus_archived and (page.records or page.next_cursor is not None):
        raise ValueError("archived focus page is invalid.")
    if focus_turn_id is not None and (
        cursor is not None or len(page.records) > 1 or page.next_cursor is not None
    ):
        raise ValueError("exact-turn focus page is invalid.")
    if not page.records and page.next_cursor is not None:
        raise ValueError("empty focus page is invalid.")

    coordinates: list[tuple[int, str]] = []
    message_ids: set[str] = set()
    completed_sequences: set[int] = set()
    session_updated_at: str | None = None
    for record in page.records:
        if type(record) is not SpatialSemanticCandidateRecord:
            raise TypeError("focus page record is invalid.")
        if (
            record.session_id != focus_session_id
            or record.session_title != page.focus_title
            or (focus_turn_id is not None and record.turn_id != focus_turn_id)
        ):
            raise ValueError("focus page record binding is invalid.")
        for field_name, identity in (
            ("session_id", record.session_id),
            ("turn_id", record.turn_id),
            ("submitted_message_id", record.submitted_message_id),
            ("output_message_id", record.output_message_id),
        ):
            validate_uuid(field_name, identity)
        if record.submitted_message_id == record.output_message_id:
            raise ValueError("focus page message identities overlap.")
        if record.submitted_message_id in message_ids or record.output_message_id in message_ids:
            raise ValueError("focus page message identity is duplicated.")
        message_ids.update((record.submitted_message_id, record.output_message_id))
        ObjectId(record.submitted_content_object_id)
        ObjectId(record.output_content_object_id)
        if not all(
            _required_bounded_text(value, maximum_bytes=2_048)
            for value in (
                record.session_updated_at,
                record.submitted_at,
                record.output_at,
            )
        ):
            raise ValueError("focus page timestamp is invalid.")
        if session_updated_at is None:
            session_updated_at = record.session_updated_at
        elif record.session_updated_at != session_updated_at:
            raise ValueError("focus page session timestamp is inconsistent.")
        if (
            type(record.accepted_event_sequence) is not int
            or type(record.completed_event_sequence) is not int
            or not 1 <= record.accepted_event_sequence < (1 << 63)
            or not record.accepted_event_sequence <= record.completed_event_sequence < (1 << 63)
            or record.completed_event_sequence in completed_sequences
        ):
            raise ValueError("focus page event sequence is invalid.")
        completed_sequences.add(record.completed_event_sequence)
        coordinates.append((record.accepted_event_sequence, record.turn_id))

    if coordinates != sorted(coordinates, reverse=True) or len(set(coordinates)) != len(
        coordinates
    ):
        raise ValueError("focus page record order is invalid.")
    if cursor is not None and any(
        coordinate >= cursor._sql_coordinate() for coordinate in coordinates
    ):
        raise ValueError("focus page record is outside its keyset window.")
    next_cursor = page.next_cursor
    if next_cursor is not None:
        if (
            type(next_cursor) is not SpatialSemanticFocusPageCursor
            or len(page.records) != MAX_SPATIAL_SEMANTIC_FOCUS_PAGE_TURNS
        ):
            raise ValueError("focus page continuation is invalid.")
        next_cursor._require_binding(
            focus_session_id=focus_session_id,
            focus_turn_id=focus_turn_id,
            corpus_revision=corpus_revision,
        )
        if next_cursor._sql_coordinate() != coordinates[-1]:
            raise ValueError("focus page continuation coordinate is invalid.")


def _materialize_focus_page(
    app_home: Path,
    records: tuple[SpatialSemanticCandidateRecord, ...],
) -> tuple[_FocusItem, ...]:
    objects = LocalObjectStore(root=app_home / "objects")
    items: list[_FocusItem] = []
    for record in records:
        for message_id, content_object_id in (
            (record.submitted_message_id, record.submitted_content_object_id),
            (record.output_message_id, record.output_content_object_id),
        ):
            try:
                text = _read_text(objects, content_object_id)
                encoded = text.encode("utf-8", errors="strict")
            except (
                OSError,
                ObjectIdValidationError,
                ObjectNotFoundError,
                ObjectStoreIntegrityError,
                MessageContentValidationError,
                UnicodeError,
                ValueError,
            ):
                continue
            if not text or len(encoded) > MAX_SPATIAL_RECORD_V2_FOCUS_TEXT_BYTES:
                continue
            items.append(_FocusItem(source_message_id=message_id, text=text))
    return tuple(items)


def _optional_bounded_text(value: object, *, maximum_bytes: int) -> bool:
    if value is None:
        return True
    return _bounded_text(value, maximum_bytes=maximum_bytes, allow_empty=True)


def _required_bounded_text(value: object, *, maximum_bytes: int) -> bool:
    return _bounded_text(value, maximum_bytes=maximum_bytes, allow_empty=False)


def _bounded_text(value: object, *, maximum_bytes: int, allow_empty: bool) -> bool:
    if type(value) is not str or (not allow_empty and not value):
        return False
    try:
        encoded = value.encode("utf-8", errors="strict")
    except UnicodeEncodeError:
        return False
    return b"\x00" not in encoded and len(encoded) <= maximum_bytes


def _materialize_record_items(
    snapshot: DomainRecordSemanticSnapshot,
    catalog: tuple[ActivatedDomainRecordType, ...],
) -> tuple[tuple[_RecordItem, ...], bool]:
    declarations = {
        (
            item.declaring_plugin_id,
            item.declaration.record_type_id,
            item.declaration_digest,
        )
        for item in catalog
    }
    items: list[_RecordItem] = []
    aggregate = 0
    truncated = snapshot.truncated or len(snapshot.rows) > MAX_SPATIAL_RECORD_V2_CANDIDATE_ITEMS
    for row in snapshot.rows[:MAX_SPATIAL_RECORD_V2_CANDIDATE_ITEMS]:
        if (
            row.declaring_plugin_id,
            row.record_type_id,
            row.declaration_digest,
        ) not in declarations:
            truncated = True
            continue
        try:
            encoded = row.semantic_text.encode("utf-8", errors="strict")
        except UnicodeEncodeError:
            truncated = True
            continue
        if not encoded or b"\x00" in encoded or len(encoded) > MAX_SPATIAL_RECORD_V2_TEXT_BYTES:
            truncated = True
            continue
        if aggregate + len(encoded) > MAX_SPATIAL_RECORD_V2_CANDIDATE_TEXT_BYTES:
            truncated = True
            break
        items.append(_RecordItem(row=row))
        aggregate += len(encoded)
    return tuple(items), truncated


def _record_watermark(snapshot: DomainRecordSemanticSnapshot) -> str:
    return snapshot.corpus_watermark or EMPTY_DOMAIN_RECORD_CORPUS_WATERMARK


def _read_text(objects: LocalObjectStore, content_object_id: str) -> str:
    content = objects.get_bounded(
        ObjectId(content_object_id),
        max_bytes=MAX_SPATIAL_CONTENT_OBJECT_BYTES,
    )
    if content is None:
        raise ValueError("message content exceeds the closed object bound.")
    payload = message_content_payload_from_bytes(content)
    return "\n\n".join(block["text"] for block in payload["blocks"])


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


def _page_item(
    *,
    row: DomainRecordSemanticRow,
    source_message_id: str,
    rank: int,
    score_micros: int,
) -> _ValidatedPageItem:
    return _ValidatedPageItem(
        record=_public_record(row),
        edge=SpatialSemanticRecordEdge(
            source_brane_id=source_message_id,
            target_record_type_id=row.record_type_id,
            target_record_id=row.record_id,
            target_revision=row.revision,
            kind="semantic_similarity",
            score=score_micros / 1_000_000,
            rank=rank,
        ),
    )


def _page_item_payload(item: _ValidatedPageItem) -> Mapping[str, object]:
    return {
        "record": {
            "record_type_id": item.record.record_type_id,
            "record_id": item.record.record_id,
            "revision": item.record.revision,
            "version_brane_id": item.record.version_brane_id,
            "label": item.record.label,
            "summary": item.record.summary,
            "updated_at": item.record.updated_at,
            "source_event_sequence": item.record.source_event_sequence,
        },
        "edge": {
            "source_brane_id": item.edge.source_brane_id,
            "target_record_type_id": item.edge.target_record_type_id,
            "target_record_id": item.edge.target_record_id,
            "target_revision": item.edge.target_revision,
            "kind": item.edge.kind,
            "score": item.edge.score,
            "rank": item.edge.rank,
        },
    }


def _page_item_from_payload(payload: Mapping[str, object]) -> _ValidatedPageItem:
    if set(payload) != {"record", "edge"}:
        raise ValueError("semantic-record page item is invalid.")
    record_payload = payload["record"]
    edge_payload = payload["edge"]
    if not isinstance(record_payload, Mapping) or not isinstance(edge_payload, Mapping):
        raise ValueError("semantic-record page item is invalid.")
    if set(record_payload) != {
        "record_type_id",
        "record_id",
        "revision",
        "version_brane_id",
        "label",
        "summary",
        "updated_at",
        "source_event_sequence",
    } or set(edge_payload) != {
        "source_brane_id",
        "target_record_type_id",
        "target_record_id",
        "target_revision",
        "kind",
        "score",
        "rank",
    }:
        raise ValueError("semantic-record page item is invalid.")
    record = SpatialSemanticRecord(
        record_type_id=_required_text(record_payload["record_type_id"]),
        record_id=_required_text(record_payload["record_id"]),
        revision=_positive_int(record_payload["revision"]),
        version_brane_id=_required_text(record_payload["version_brane_id"]),
        label=_required_text(record_payload["label"]),
        summary=_text(record_payload["summary"]),
        updated_at=_required_text(record_payload["updated_at"]),
        source_event_sequence=_positive_int(record_payload["source_event_sequence"]),
    )
    score = edge_payload["score"]
    if (
        isinstance(score, bool)
        or not isinstance(score, int | float)
        or not math.isfinite(score)
        or not 0 <= score <= 1
    ):
        raise ValueError("semantic-record page score is invalid.")
    edge = SpatialSemanticRecordEdge(
        source_brane_id=_required_text(edge_payload["source_brane_id"]),
        target_record_type_id=_required_text(edge_payload["target_record_type_id"]),
        target_record_id=_required_text(edge_payload["target_record_id"]),
        target_revision=_positive_int(edge_payload["target_revision"]),
        kind=_required_text(edge_payload["kind"]),
        score=float(score),
        rank=_positive_int(edge_payload["rank"]),
    )
    if (
        edge.kind != "semantic_similarity"
        or edge.target_record_type_id != record.record_type_id
        or edge.target_record_id != record.record_id
        or edge.target_revision != record.revision
    ):
        raise ValueError("semantic-record page edge is invalid.")
    return _ValidatedPageItem(record=record, edge=edge)


def _validate_rank_envelope(
    request: SpatialSemanticRecordNeighborhoodRankV2Request,
    response: SpatialSemanticRecordNeighborhoodRankV2Response,
) -> None:
    try:
        if (
            response.operation != "rank"
            or response.payload["snapshot_id"] != request.payload["snapshot_id"]
            or response.payload["provider_snapshot_id"] != request.payload["provider_snapshot_id"]
            or response.payload["snapshot_generation"] != request.payload["snapshot_generation"]
            or len(response.neighbors) > request.payload["max_results"]
        ):
            raise SpatialSemanticRecordNeighborhoodRankV2ContractValidationError(
                "rank response does not match the exact request."
            )
        records = {
            (item["record_type_id"], item["record_id"]): item["revision"]
            for item in request.record_items
        }
        for neighbor in response.neighbors:
            target = (
                neighbor["target_record_type_id"],
                neighbor["target_record_id"],
            )
            if target not in records or records[target] != neighbor["target_revision"]:
                raise SpatialSemanticRecordNeighborhoodRankV2ContractValidationError(
                    "rank response target is outside the exact record snapshot."
                )
    except SpatialSemanticRecordNeighborhoodRankV2ContractValidationError as exc:
        raise SpatialSemanticRecordNeighborhoodUnavailable(
            "whole-conversation semantic-record provider response is invalid."
        ) from exc


def _provider_coordinate(selection: _ProviderSelection) -> SpatialSemanticProviderCoordinate:
    provider = selection.provider
    runtime = selection.runtime_snapshot
    if provider is None or type(provider.provider_plugin_id) is not str or runtime is None:
        raise SpatialSemanticRecordNeighborhoodUnavailable(
            "semantic-record provider coordinate is unavailable."
        )
    activations = tuple(
        identity
        for identity in runtime.activated_manifest_digests
        if identity.plugin_id == provider.provider_plugin_id
    )
    if len(activations) != 1 or type(activations[0].runtime_artifact_revision) is not str:
        raise SpatialSemanticRecordNeighborhoodUnavailable(
            "semantic-record provider coordinate is unavailable."
        )
    return SpatialSemanticProviderCoordinate(
        provider_id=provider.provider_id,
        provider_plugin_id=provider.provider_plugin_id,
        plugin_manifest_digest=activations[0].manifest_digest,
        runtime_artifact_revision=activations[0].runtime_artifact_revision,
        contract_id=SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_CONTRACT_ID,
        contract_digest=SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_CONTRACT_DIGEST,
    )


def _bounded_scalars(value: str, *, maximum: int) -> str:
    if len(value) <= maximum:
        return value
    return value[: maximum - 1].rstrip() + "…"


def _required_text(value: object) -> str:
    if type(value) is not str or not value:
        raise ValueError("semantic-record page text is invalid.")
    return value


def _text(value: object) -> str:
    if type(value) is not str:
        raise ValueError("semantic-record page text is invalid.")
    return value


def _positive_int(value: object) -> int:
    if type(value) is not int or value < 1:
        raise ValueError("semantic-record page integer is invalid.")
    return value


def _validate_deadline(value: float, field_name: str) -> None:
    if (
        isinstance(value, bool)
        or not isinstance(value, int | float)
        or not math.isfinite(value)
        or value <= 0
    ):
        raise ValueError(f"{field_name} must be a finite positive number.")


def _uuid(value: str, field_name: str) -> str:
    try:
        return validate_uuid(field_name, value)
    except AgentSessionTurnValidationError as exc:
        raise SpatialSemanticRecordNeighborhoodConflict(f"{field_name} is invalid.") from exc


def _caller_coordinate(value: object) -> str:
    if type(value) is not str or not value or value != value.strip():
        raise SpatialSemanticRecordNeighborhoodConflict("caller_coordinate is invalid.")
    try:
        encoded = value.encode("utf-8", errors="strict")
    except UnicodeEncodeError as exc:
        raise SpatialSemanticRecordNeighborhoodConflict("caller_coordinate is invalid.") from exc
    if b"\x00" in encoded or len(encoded) > 2_048:
        raise SpatialSemanticRecordNeighborhoodConflict("caller_coordinate is invalid.")
    return value


__all__ = (
    "DEFAULT_SPATIAL_RECORD_V2_QUERY_DEADLINE_SECONDS",
    "SpatialSemanticRecordNeighborhoodV2CursorExpired",
    "SpatialSemanticRecordNeighborhoodV2CursorStale",
    "SpatialSemanticRecordNeighborhoodV2Service",
)
