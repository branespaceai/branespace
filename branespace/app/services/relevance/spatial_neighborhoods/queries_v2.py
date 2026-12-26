from __future__ import annotations

import time
import uuid
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any

from branespace.app.services.agents.sessions import (
    AgentSessionUnavailable,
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
from branespace.app.services.relevance.spatial_neighborhoods.candidates import (
    SpatialCandidateAccess,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.agents.sessions.session_turns import (
    AgentSessionTurnValidationError,
)
from branespace.kernel.domain.governance.commands import (
    LOCAL_CLI_COMMAND_ORIGIN,
    LOCAL_HTTP_COMMAND_ORIGIN,
)
from branespace.kernel.domain.spatial.semantic_neighborhood_rank import (
    MAX_SPATIAL_CANDIDATE_ITEMS,
    MAX_SPATIAL_CANDIDATE_TEXT_BYTES,
    MAX_SPATIAL_CANDIDATE_TURNS,
)
from branespace.kernel.domain.spatial.semantic_neighborhood_rank_v2 import (
    MAX_SPATIAL_V2_CONTENT_OBJECT_BYTES,
    MAX_SPATIAL_V2_FOCUS_BATCH_ITEMS,
    MAX_SPATIAL_V2_RESULTS,
    SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_CAPABILITY_NAME,
    SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_REQUEST_SCHEMA_ID,
    SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_SCHEMA_VERSION,
    SpatialSemanticNeighborhoodRankV2ContractValidationError,
    spatial_semantic_neighborhood_focus_batch_digest,
    validate_rank_v2_response_for_request,
)
from branespace.kernel.ports.relevance.spatial_candidates import (
    SpatialSemanticCandidateStoreError,
    SpatialSemanticFocusPage,
    SpatialSemanticFocusPageCursor,
    SpatialSemanticFocusPageStoreError,
    SpatialSemanticFocusPageValidationError,
)

from .dtos import (
    SpatialSemanticNeighborhoodProvider,
)
from .dtos_v2 import (
    MAX_SPATIAL_SEMANTIC_PAGE_SIZE,
    SpatialSemanticNeighborhoodV2Query,
    SpatialSemanticNeighborhoodV2Result,
)
from .page_projection_v2 import (
    _caller_coordinate,
    _focus_batches,
    _materialize_records,
    _MaterializedMessage,
    _page_item,
    _page_item_from_payload,
    _page_item_payload,
    _result,
    _result_from_items,
    _selection_failure,
    _validate_focus_page,
    _validate_focus_page_cursor,
    _validate_rank_response_envelope,
    _ValidatedPageItem,
)
from .pagination import (
    SpatialSemanticPageCursor,
    SpatialSemanticPageCursorError,
    SpatialSemanticPageCursorExpired,
    SpatialSemanticPageCursorInvalid,
    SpatialSemanticPageCursorStale,
    SpatialSemanticPageCursorStore,
    SpatialSemanticPageSnapshot,
)
from .provider_invocation import _validate_deadline
from .provider_v2 import (
    SpatialMessageRankProvider,
    _provider_coordinate,
    _ProviderSelection,
    build_rank_request,
)
from .queries import (
    DEFAULT_SPATIAL_PROVIDER_DEADLINE_SECONDS,
    SpatialProviderInvocationLane,
    SpatialSemanticNeighborhoodConflict,
    SpatialSemanticNeighborhoodNotFound,
    SpatialSemanticNeighborhoodUnavailable,
    _uuid,
)

_ALLOWED_ORIGINS = frozenset((LOCAL_CLI_COMMAND_ORIGIN, LOCAL_HTTP_COMMAND_ORIGIN))
DEFAULT_SPATIAL_V2_QUERY_DEADLINE_SECONDS = 7.0


class SpatialSemanticNeighborhoodV2CursorExpired(SpatialSemanticNeighborhoodConflict):
    pass


class SpatialSemanticNeighborhoodV2CursorStale(SpatialSemanticNeighborhoodConflict):
    pass


class SpatialSemanticNeighborhoodV2Service:
    """Stream complete focus into one exact provider and page its bounded rank."""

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
        query_deadline_seconds: float = DEFAULT_SPATIAL_V2_QUERY_DEADLINE_SECONDS,
        clock: Callable[[], float] = time.monotonic,
        corpus_revision_reader: Callable[..., int] | None = None,
        focus_page_reader: Callable[..., SpatialSemanticFocusPage | None] | None = None,
    ) -> None:
        _validate_deadline(provider_deadline_seconds, "provider_deadline_seconds")
        _validate_deadline(query_deadline_seconds, "query_deadline_seconds")
        self._app_home = resolve_home(app_home)
        self._storage = SpatialCandidateAccess.for_runtime(
            self._app_home, storage_provider, runtime_loading_result
        )
        self._plugin_source_roots = tuple(Path(root) for root in plugin_source_roots)
        self._provider = SpatialMessageRankProvider(
            storage_provider=self._storage.provider,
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

    def paged_query(
        self, query: SpatialSemanticNeighborhoodV2Query
    ) -> SpatialSemanticNeighborhoodV2Result:
        try:
            result = self._paged_query(query)
            self._storage.require_disclosure(result.nodes, focus_session_id=query.focus_session_id)
            return result
        except SpatialSemanticCandidateStoreError as exc:
            raise SpatialSemanticNeighborhoodUnavailable(
                "Spatial source authority is unavailable."
            ) from exc

    def _paged_query(
        self,
        query: SpatialSemanticNeighborhoodV2Query,
    ) -> SpatialSemanticNeighborhoodV2Result:
        focus_session_id = _uuid(query.focus_session_id, "focus_session_id")
        focus_turn_id = (
            None if query.focus_turn_id is None else _uuid(query.focus_turn_id, "focus_turn_id")
        )
        if query.command_origin not in _ALLOWED_ORIGINS:
            raise SpatialSemanticNeighborhoodConflict("command_origin is unsupported.")
        caller_coordinate = _caller_coordinate(query.caller_coordinate)
        if query.cursor is None:
            if (
                type(query.page_size) is not int
                or not 1 <= query.page_size <= MAX_SPATIAL_SEMANTIC_PAGE_SIZE
            ):
                raise SpatialSemanticNeighborhoodConflict("page_size must be between 1 and 24.")
            return self._initial_page(
                focus_session_id=focus_session_id,
                focus_turn_id=focus_turn_id,
                page_size=query.page_size,
                command_origin=query.command_origin,
                caller_coordinate=caller_coordinate,
            )
        if query.page_size is not None:
            raise SpatialSemanticNeighborhoodConflict(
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
    ) -> SpatialSemanticNeighborhoodV2Result:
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
            raise SpatialSemanticNeighborhoodNotFound("focus session was not found.")
        if first_page.focus_archived:
            raise SpatialSemanticNeighborhoodConflict("focus session is archived.")
        if focus_turn_id is not None and not first_page.records:
            raise SpatialSemanticNeighborhoodNotFound("focus turn was not found or is incomplete.")

        selection = self._provider.select(command_origin)
        self._require_query_deadline(deadline)
        if selection.state != "ready":
            return _selection_failure(
                selection=selection,
                focus_session_id=focus_session_id,
                focus_turn_id=focus_turn_id,
                revision=revision,
            )
        if not first_page.records:
            self._require_query_current(revision, selection, deadline=deadline)
            return _result(
                state="empty",
                reason_code="focus_has_no_completed_turns",
                reason="The focus session has no completed turns yet.",
                focus_session_id=focus_session_id,
                focus_turn_id=focus_turn_id,
                revision=revision,
                provider=selection.provider,
                candidate_snapshot_truncated=False,
            )

        snapshot_id = str(uuid.uuid4())
        provider_snapshot_id: str | None = None
        generation = 0
        try:
            open_request = build_rank_request(
                {
                    "schema_id": SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_REQUEST_SCHEMA_ID,
                    "schema_version": SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_SCHEMA_VERSION,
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

            pending: tuple[_MaterializedMessage, ...] | None = None
            page: SpatialSemanticFocusPage | None = first_page
            while page is not None:
                self._require_query_current(revision, selection, deadline=deadline)
                materialized, _excluded = _materialize_records(
                    access=self._storage,
                    records=page.records,
                    is_focus=True,
                    maximum_items=MAX_SPATIAL_V2_FOCUS_BATCH_ITEMS,
                    maximum_text_bytes=(
                        MAX_SPATIAL_V2_FOCUS_BATCH_ITEMS * MAX_SPATIAL_V2_CONTENT_OBJECT_BYTES
                    ),
                )
                self._require_query_deadline(deadline)
                batches = _focus_batches(materialized)
                self._require_query_deadline(deadline)
                for batch in batches:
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
                    pending = batch
                next_cursor = page.next_cursor
                if next_cursor is None:
                    page = None
                else:
                    page = self._read_focus_page(
                        focus_session_id=focus_session_id,
                        focus_turn_id=focus_turn_id,
                        corpus_revision=revision,
                        cursor=next_cursor,
                        deadline=deadline,
                    )
                    if page is None or page.focus_archived:
                        raise SpatialSemanticNeighborhoodUnavailable(
                            "whole-conversation focus changed during semantic ranking."
                        )
            if pending is None:
                raise SpatialSemanticNeighborhoodUnavailable(
                    "completed focus content is unavailable."
                )
            generation = self._append_focus(
                selection=selection,
                command_origin=command_origin,
                deadline=deadline,
                snapshot_id=snapshot_id,
                provider_snapshot_id=provider_snapshot_id,
                generation=generation,
                items=pending,
                final=True,
            )
            self._require_query_current(revision, selection, deadline=deadline)

            self._require_query_deadline(deadline)
            candidate_snapshot = self._storage.read_for_home(
                app_home=self._app_home,
                focus_session_id=focus_session_id,
                focus_turn_id=focus_turn_id,
            )
            self._require_query_deadline(deadline)
            if candidate_snapshot is None or candidate_snapshot.focus_archived:
                raise SpatialSemanticNeighborhoodUnavailable(
                    "semantic candidate facts changed during ranking."
                )
            candidate_items, candidate_excluded = _materialize_records(
                access=self._storage,
                records=candidate_snapshot.candidate_records,
                is_focus=False,
                maximum_items=MAX_SPATIAL_CANDIDATE_ITEMS,
                maximum_text_bytes=MAX_SPATIAL_CANDIDATE_TEXT_BYTES,
            )
            self._require_query_deadline(deadline)
            candidate_snapshot_truncated = (
                candidate_excluded
                or len(candidate_snapshot.candidate_records) == MAX_SPATIAL_CANDIDATE_TURNS
            )
            self._require_query_current(revision, selection, deadline=deadline)

            rank_request = build_rank_request(
                {
                    "schema_id": SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_REQUEST_SCHEMA_ID,
                    "schema_version": SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_SCHEMA_VERSION,
                    "operation": "rank",
                    "snapshot_id": snapshot_id,
                    "provider_snapshot_id": provider_snapshot_id,
                    "snapshot_generation": generation,
                    "max_results": MAX_SPATIAL_V2_RESULTS,
                    "candidate_items": [item.provider_payload() for item in candidate_items],
                }
            )
            rank_response = self._provider.invoke(
                selection=selection,
                command_origin=command_origin,
                request=rank_request,
                deadline=deadline,
            )
            _validate_rank_response_envelope(rank_request, rank_response)
            # The exact source identities are verified through a second bounded
            # keyset pass before the response is correlated to the rank request.
            source_ids = tuple(
                str(neighbor["source_message_id"]) for neighbor in rank_response.neighbors
            )
            validated_sources = self._validated_source_items(
                focus_session_id=focus_session_id,
                focus_turn_id=focus_turn_id,
                revision=revision,
                claimed_ids=source_ids,
                deadline=deadline,
            )
            try:
                validate_rank_v2_response_for_request(
                    rank_request,
                    rank_response,
                    focus_message_ids=tuple(validated_sources),
                )
            except SpatialSemanticNeighborhoodRankV2ContractValidationError as exc:
                raise SpatialSemanticNeighborhoodUnavailable(
                    "whole-conversation semantic provider response is invalid."
                ) from exc
            self._require_query_current(revision, selection, deadline=deadline)

            candidate_by_id = {item.message_id: item for item in candidate_items}
            results = tuple(
                _page_item(
                    source=validated_sources[str(neighbor["source_message_id"])],
                    target=candidate_by_id[str(neighbor["target_message_id"])],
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
                selection=selection,
                candidate_snapshot_truncated=candidate_snapshot_truncated,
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
    ) -> SpatialSemanticNeighborhoodV2Result:
        deadline = self._clock() + self._query_deadline_seconds
        revision = self._read_corpus_revision()
        self._require_query_deadline(deadline)
        selection = self._provider.select(command_origin)
        self._require_query_deadline(deadline)
        if selection.state != "ready":
            raise SpatialSemanticNeighborhoodUnavailable(
                "semantic-neighborhood provider is unavailable."
            )
        provider_coordinate = _provider_coordinate(selection)
        try:
            cursor = self._page_cursor_store.resolve(
                cursor_token,
                caller_coordinate=caller_coordinate,
                lane="message",
                app_home=self._app_home,
                focus_session_id=focus_session_id,
                focus_turn_id=focus_turn_id,
                conversation_watermark=revision,
                candidate_watermark=str(revision),
                provider_coordinate=provider_coordinate,
            )
        except SpatialSemanticPageCursorInvalid as exc:
            raise SpatialSemanticNeighborhoodConflict("semantic page cursor is invalid.") from exc
        except SpatialSemanticPageCursorExpired as exc:
            raise SpatialSemanticNeighborhoodV2CursorExpired(
                "semantic page cursor has expired."
            ) from exc
        except SpatialSemanticPageCursorStale as exc:
            raise SpatialSemanticNeighborhoodV2CursorStale(
                "semantic page cursor is stale."
            ) from exc
        except SpatialSemanticPageCursorError as exc:
            raise SpatialSemanticNeighborhoodUnavailable(
                "semantic page cursor is unavailable."
            ) from exc
        self._require_query_current(revision, selection, deadline=deadline)
        return self._page_from_snapshot(cursor, deadline=deadline)

    def _append_focus(
        self,
        *,
        selection: _ProviderSelection,
        command_origin: str,
        deadline: float,
        snapshot_id: str,
        provider_snapshot_id: str,
        generation: int,
        items: tuple[_MaterializedMessage, ...],
        final: bool,
    ) -> int:
        ordinal = generation + 1
        focus_payload = [item.provider_payload() for item in items]
        digest = spatial_semantic_neighborhood_focus_batch_digest(
            snapshot_id=snapshot_id,
            snapshot_generation=generation,
            ordinal=ordinal,
            focus_items=focus_payload,
            final=final,
        )
        request = build_rank_request(
            {
                "schema_id": SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_REQUEST_SCHEMA_ID,
                "schema_version": SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_SCHEMA_VERSION,
                "operation": "append_focus",
                "snapshot_id": snapshot_id,
                "provider_snapshot_id": provider_snapshot_id,
                "snapshot_generation": generation,
                "ordinal": ordinal,
                "batch_digest": digest,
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

    def _validated_source_items(
        self,
        *,
        focus_session_id: str,
        focus_turn_id: str | None,
        revision: int,
        claimed_ids: tuple[str, ...],
        deadline: float,
    ) -> dict[str, _MaterializedMessage]:
        remaining = set(claimed_ids)
        found: dict[str, _MaterializedMessage] = {}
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
            for record in page.records:
                candidate_ids = {
                    record.submitted_message_id,
                    record.output_message_id,
                }
                if not remaining.intersection(candidate_ids):
                    continue
                items, _excluded = _materialize_records(
                    access=self._storage,
                    records=(record,),
                    is_focus=True,
                    maximum_items=2,
                    maximum_text_bytes=64 * 1024,
                )
                self._require_query_deadline(deadline)
                for item in items:
                    if item.message_id in remaining:
                        found[item.message_id] = item
                        remaining.remove(item.message_id)
            cursor = page.next_cursor
            if cursor is None:
                break
        self._require_query_deadline(deadline)
        self._require_revision(revision)
        if remaining or set(found) != set(claimed_ids):
            raise SpatialSemanticNeighborhoodUnavailable(
                "semantic provider returned an unknown focus source."
            )
        return found

    def _publish_first_page(
        self,
        *,
        results: tuple[_ValidatedPageItem, ...],
        page_size: int,
        focus_session_id: str,
        focus_turn_id: str | None,
        revision: int,
        selection: _ProviderSelection,
        candidate_snapshot_truncated: bool,
        caller_coordinate: str,
        deadline: float,
    ) -> SpatialSemanticNeighborhoodV2Result:
        self._require_query_deadline(deadline)
        if not results:
            return _result(
                state="empty",
                reason_code="no_semantic_neighbors",
                reason="The local provider found no related cross-session messages.",
                focus_session_id=focus_session_id,
                focus_turn_id=focus_turn_id,
                revision=revision,
                provider=selection.provider,
                candidate_snapshot_truncated=candidate_snapshot_truncated,
            )
        snapshot = SpatialSemanticPageSnapshot(
            lane="message",
            app_home=self._app_home,
            focus_session_id=focus_session_id,
            focus_turn_id=focus_turn_id,
            conversation_watermark=revision,
            candidate_watermark=str(revision),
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
            raise SpatialSemanticNeighborhoodUnavailable(
                "semantic page snapshot is unavailable."
            ) from exc
        return _result_from_items(
            items=results[:page_size],
            focus_session_id=focus_session_id,
            focus_turn_id=focus_turn_id,
            revision=revision,
            provider=selection.provider,
            candidate_snapshot_truncated=candidate_snapshot_truncated,
            next_cursor=next_cursor,
        )

    def _page_from_snapshot(
        self,
        cursor: SpatialSemanticPageCursor,
        *,
        deadline: float,
    ) -> SpatialSemanticNeighborhoodV2Result:
        self._require_query_deadline(deadline)
        snapshot = cursor.snapshot
        try:
            items = tuple(_page_item_from_payload(item) for item in cursor.page)
        except ValueError as exc:
            self._page_cursor_store.close(cursor)
            raise SpatialSemanticNeighborhoodV2CursorExpired(
                "semantic page snapshot is unavailable."
            ) from exc
        self._require_query_deadline(deadline)
        try:
            next_cursor = self._page_cursor_store.next_cursor(cursor)
        except SpatialSemanticPageCursorExpired as exc:
            raise SpatialSemanticNeighborhoodV2CursorExpired(
                "semantic page cursor has expired."
            ) from exc
        except SpatialSemanticPageCursorInvalid as exc:
            raise SpatialSemanticNeighborhoodConflict("semantic page cursor is invalid.") from exc
        except SpatialSemanticPageCursorError as exc:
            raise SpatialSemanticNeighborhoodUnavailable(
                "semantic page snapshot is unavailable."
            ) from exc
        provider = SpatialSemanticNeighborhoodProvider(
            provider_id=snapshot.provider_coordinate.provider_id,
            provider_plugin_id=snapshot.provider_coordinate.provider_plugin_id,
            capability_name=SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_CAPABILITY_NAME,
        )
        return _result_from_items(
            items=items,
            focus_session_id=snapshot.focus_session_id,
            focus_turn_id=snapshot.focus_turn_id,
            revision=snapshot.conversation_watermark,
            provider=provider,
            candidate_snapshot_truncated=snapshot.candidate_snapshot_truncated,
            next_cursor=next_cursor,
        )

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
            raise SpatialSemanticNeighborhoodUnavailable(
                "semantic-neighborhood provider runtime changed during ranking."
            )
        self._require_query_deadline(deadline)

    def _require_query_deadline(self, deadline: float) -> None:
        if self._clock() >= deadline:
            raise SpatialSemanticNeighborhoodUnavailable(
                "whole-conversation semantic query exceeded its bounded deadline."
            )

    def _require_revision(self, revision: int) -> None:
        if self._read_corpus_revision() != revision:
            raise SpatialSemanticNeighborhoodUnavailable(
                "conversation corpus changed during semantic ranking."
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
            raise SpatialSemanticNeighborhoodUnavailable(
                "conversation corpus revision is unavailable."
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
        try:
            _validate_focus_page_cursor(
                cursor,
                focus_session_id=focus_session_id,
                focus_turn_id=focus_turn_id,
                corpus_revision=corpus_revision,
            )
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
            raise SpatialSemanticNeighborhoodUnavailable(
                "whole-conversation focus facts are unavailable."
            ) from exc
        self._require_query_deadline(deadline)
        try:
            _validate_focus_page(
                page,
                requested_focus_session_id=focus_session_id,
                requested_focus_turn_id=focus_turn_id,
                requested_corpus_revision=corpus_revision,
                requested_cursor=cursor,
            )
        except (
            SpatialSemanticFocusPageValidationError,
            AgentSessionTurnValidationError,
        ) as exc:
            self._require_query_deadline(deadline)
            raise SpatialSemanticNeighborhoodUnavailable(
                "whole-conversation focus facts are unavailable."
            ) from exc
        self._require_query_deadline(deadline)
        return page


__all__ = (
    "DEFAULT_SPATIAL_V2_QUERY_DEADLINE_SECONDS",
    "SpatialSemanticNeighborhoodV2CursorExpired",
    "SpatialSemanticNeighborhoodV2CursorStale",
    "SpatialSemanticNeighborhoodV2Service",
)
