from __future__ import annotations

import time
import uuid
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any

from branespace.app.services.agents.sessions import (
    AgentSessionUnavailable,
)
from branespace.app.services.extensions.domain_records import (
    ActivatedDomainRecordType,
    list_activated_domain_record_types,
)
from branespace.app.services.extensions.domain_records.dtos import (
    DomainRecordSemanticSnapshot,
)
from branespace.app.services.extensions.domain_records.semantic_snapshots import (
    read_domain_record_semantic_authority_snapshot,
)
from branespace.app.services.extensions.runtime import (
    MountedPluginRuntime,
    PluginRuntimeLoadingResult,
)
from branespace.app.services.extensions.runtime.loading.queries import (
    _revalidate_exact_provider_runtime_route,
    _seal_exact_provider_runtime_route,
)
from branespace.app.services.governance.capabilities.invocation_preflights import (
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
from branespace.app.services.relevance.spatial_neighborhoods.candidates import (
    SpatialCandidateAccess,
)
from branespace.app.services.relevance.spatial_neighborhoods.pagination import (
    SpatialSemanticPageCursorError,
    SpatialSemanticPageCursorExpired,
    SpatialSemanticPageCursorInvalid,
    SpatialSemanticPageCursorStale,
    SpatialSemanticPageCursorStore,
    SpatialSemanticPageSnapshot,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.agents.sessions.session_turns import (
    AgentSessionTurnValidationError,
)
from branespace.kernel.domain.governance.commands import (
    LOCAL_CLI_COMMAND_ORIGIN,
    LOCAL_HTTP_COMMAND_ORIGIN,
)
from branespace.kernel.domain.spatial.semantic_record_neighborhood_rank_v2 import (
    MAX_SPATIAL_RECORD_V2_CANDIDATE_ITEMS,
    MAX_SPATIAL_RECORD_V2_FOCUS_BATCH_ITEMS,
    MAX_SPATIAL_RECORD_V2_FOCUS_BATCH_TEXT_BYTES,
    MAX_SPATIAL_RECORD_V2_RESULTS,
    SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_REQUEST_SCHEMA_ID,
    SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_SCHEMA_VERSION,
    SpatialSemanticRecordNeighborhoodRankV2ContractValidationError,
    spatial_semantic_record_neighborhood_focus_batch_digest,
    validate_semantic_record_rank_v2_response_for_request,
)
from branespace.kernel.domain.substrate.objects import (
    ObjectIdValidationError,
)
from branespace.kernel.ports.relevance.spatial_candidates import (
    SpatialSemanticCandidateStoreError,
    SpatialSemanticFocusPage,
    SpatialSemanticFocusPageCursor,
    SpatialSemanticFocusPageStoreError,
    SpatialSemanticFocusPageValidationError,
)
from branespace.kernel.ports.substrate.secrets import SecretVault

from .dtos_v2 import (
    MAX_SPATIAL_SEMANTIC_RECORD_PAGE_SIZE,
    SpatialSemanticRecordNeighborhoodV2Query,
    SpatialSemanticRecordNeighborhoodV2Result,
)
from .page_projection_v2 import (
    _caller_coordinate,
    _FocusItem,
    _materialize_focus_page,
    _materialize_record_items,
    _page_item,
    _page_item_from_payload,
    _page_item_payload,
    _public_record,
    _record_watermark,
    _RecordItem,
    _result,
    _result_from_items,
    _selection_failure,
    _uuid,
    _validate_deadline,
    _validate_focus_page,
    _validate_rank_envelope,
    _ValidatedPageItem,
)
from .provider_v2 import (
    SpatialRecordRankProvider,
    _provider_coordinate,
    _ProviderSelection,
    build_rank_request,
)
from .queries import (
    SpatialSemanticRecordNeighborhoodConflict,
    SpatialSemanticRecordNeighborhoodNotFound,
    SpatialSemanticRecordNeighborhoodUnavailable,
)
from .query_inputs import (
    SpatialSemanticRecordNeighborhoodV2CursorExpired,
    SpatialSemanticRecordNeighborhoodV2CursorStale,
    read_record_inputs,
)

_ALLOWED_ORIGINS = frozenset((LOCAL_CLI_COMMAND_ORIGIN, LOCAL_HTTP_COMMAND_ORIGIN))
DEFAULT_SPATIAL_RECORD_V2_QUERY_DEADLINE_SECONDS = 7.0


class SpatialSemanticRecordNeighborhoodV2Service:
    """Stream complete focus into one exact record provider and page its rank."""

    def __init__(
        self,
        *,
        app_home: Path,
        storage_provider,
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
        provider_durable_lifecycle_inspector: Callable[..., Any] | None = None,
        provider_invocation_lane: SpatialProviderInvocationLane | None = None,
        page_cursor_store: SpatialSemanticPageCursorStore | None = None,
        provider_deadline_seconds: float = DEFAULT_SPATIAL_PROVIDER_DEADLINE_SECONDS,
        query_deadline_seconds: float = DEFAULT_SPATIAL_RECORD_V2_QUERY_DEADLINE_SECONDS,
        clock: Callable[[], float] = time.monotonic,
        corpus_revision_reader: Callable[..., int] | None = None,
        focus_page_reader: Callable[..., SpatialSemanticFocusPage | None] | None = None,
        record_snapshot_reader: Callable[..., DomainRecordSemanticSnapshot] | None = None,
        activated_record_catalog_reader: Callable[
            ..., tuple[ActivatedDomainRecordType, ...]
        ] = list_activated_domain_record_types,
        secret_vault: SecretVault | None = None,
    ) -> None:
        _validate_deadline(provider_deadline_seconds, "provider_deadline_seconds")
        _validate_deadline(query_deadline_seconds, "query_deadline_seconds")
        self._app_home = resolve_home(app_home)
        self._storage = SpatialCandidateAccess.for_runtime(
            self._app_home, storage_provider, runtime_loading_result
        )
        self._plugin_source_roots = tuple(Path(root) for root in plugin_source_roots)
        self._provider = SpatialRecordRankProvider(
            app_home=self._app_home,
            plugin_source_roots=self._plugin_source_roots,
            runtime_loading_result=runtime_loading_result,
            provider_invoker=provider_invoker,
            provider_preflight_inspector=provider_preflight_inspector,
            provider_runtime_route_sealer=provider_runtime_route_sealer,
            provider_runtime_route_revalidator=provider_runtime_route_revalidator,
            provider_durable_lifecycle_inspector=provider_durable_lifecycle_inspector
            or self._storage.lifecycle_identity,
            provider_invocation_lane=provider_invocation_lane or SpatialProviderInvocationLane(),
            provider_deadline_seconds=provider_deadline_seconds,
            clock=clock,
        )
        self._page_cursor_store = page_cursor_store or SpatialSemanticPageCursorStore()
        self._query_deadline_seconds = query_deadline_seconds
        self._clock = clock
        self._corpus_revision_reader = corpus_revision_reader or self._storage.revision
        self._focus_page_reader = focus_page_reader or self._storage.read_focus_page
        self._record_snapshot_reader = record_snapshot_reader or (
            lambda **kwargs: read_domain_record_semantic_authority_snapshot(
                **kwargs,
                mounted_runtime=(
                    runtime_loading_result
                    if type(runtime_loading_result) is MountedPluginRuntime
                    else None
                ),
                vault=secret_vault,
            )
        )
        self._activated_record_catalog_reader = activated_record_catalog_reader

    def paged_query(
        self, query: SpatialSemanticRecordNeighborhoodV2Query
    ) -> SpatialSemanticRecordNeighborhoodV2Result:
        try:
            result = self._paged_query(query)
            self._storage.require_disclosure(focus_session_id=query.focus_session_id)
            return result
        except SpatialSemanticCandidateStoreError as exc:
            raise SpatialSemanticRecordNeighborhoodUnavailable(
                "Spatial source authority is unavailable."
            ) from exc

    def _paged_query(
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
        selection = self._provider.select(command_origin)
        self._require_query_deadline(deadline)
        if selection.state != "ready":
            return _selection_failure(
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
            return _result(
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
            return _result(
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
            open_request = build_rank_request(
                {
                    "schema_id": (SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_REQUEST_SCHEMA_ID),
                    "schema_version": (SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_SCHEMA_VERSION),
                    "operation": "open",
                    "snapshot_id": snapshot_id,
                    "focus_session_id": focus_session_id,
                }
            )
            open_response = self._provider.invoke(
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
                return _result(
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

            rank_request = build_rank_request(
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
            rank_response = self._provider.invoke(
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
                self._provider.close_snapshot(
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
        selection = self._provider.select(command_origin)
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
        return _result_from_items(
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
        request = build_rank_request(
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
        response = self._provider.invoke(
            selection=selection,
            command_origin=command_origin,
            request=request,
            deadline=deadline,
        )
        return int(response.payload["snapshot_generation"])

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
            return _result(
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
        return _result_from_items(
            items=results[:page_size],
            focus_session_id=focus_session_id,
            focus_turn_id=focus_turn_id,
            revision=revision,
            record_watermark=record_watermark,
            provider=selection.provider,
            candidate_snapshot_truncated=candidate_snapshot_truncated,
            next_cursor=next_cursor,
        )

    def _read_record_inputs(
        self,
    ) -> tuple[DomainRecordSemanticSnapshot, tuple[ActivatedDomainRecordType, ...]]:
        return read_record_inputs(
            app_home=self._app_home,
            plugin_source_roots=self._plugin_source_roots,
            snapshot_reader=self._record_snapshot_reader,
            catalog_reader=self._activated_record_catalog_reader,
            limit=MAX_SPATIAL_RECORD_V2_CANDIDATE_ITEMS + 1,
        )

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
            SpatialSemanticCandidateStoreError,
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
        if not self._provider.is_current(selection):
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
        except (
            SpatialSemanticCandidateStoreError,
            AgentSessionUnavailable,
            OSError,
            ValueError,
        ) as exc:
            raise SpatialSemanticRecordNeighborhoodUnavailable(
                "conversation corpus revision is unavailable."
            ) from exc
