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
from branespace.bootstrap.adapters.object_store.local.store import LocalObjectStore
from branespace.bootstrap.home.paths import resolve_home
from branespace.data_layer.sqlite.relevance.spatial_neighborhoods import (
    MAX_SPATIAL_SEMANTIC_FOCUS_PAGE_MESSAGE_ITEMS,
    MAX_SPATIAL_SEMANTIC_FOCUS_PAGE_TURNS,
    SpatialSemanticCandidateRecord,
    SpatialSemanticCandidateStoreError,
    SpatialSemanticFocusPage,
    SpatialSemanticFocusPageCursor,
    SpatialSemanticFocusPageStoreError,
    SpatialSemanticFocusPageValidationError,
    read_spatial_semantic_candidate_snapshot,
    read_spatial_semantic_focus_page,
)
from branespace.kernel.domain.agents.sessions.session_turns import (
    AgentSessionTurnValidationError,
    validate_session_title,
    validate_timestamp,
    validate_uuid,
)
from branespace.kernel.domain.governance.commands import (
    LOCAL_CLI_COMMAND_ORIGIN,
    LOCAL_HTTP_COMMAND_ORIGIN,
)
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.spatial.semantic_neighborhood_rank import (
    MAX_SPATIAL_CANDIDATE_ITEMS,
    MAX_SPATIAL_CANDIDATE_TEXT_BYTES,
    MAX_SPATIAL_CANDIDATE_TURNS,
    MAX_SPATIAL_PREVIEW_CHARACTERS,
)
from branespace.kernel.domain.spatial.semantic_neighborhood_rank_v2 import (
    MAX_SPATIAL_V2_CONTENT_OBJECT_BYTES,
    MAX_SPATIAL_V2_FOCUS_BATCH_ITEMS,
    MAX_SPATIAL_V2_FOCUS_BATCH_TEXT_BYTES,
    MAX_SPATIAL_V2_RESULTS,
    SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_CALLER_PLUGIN_ID,
    SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_CAPABILITY_NAME,
    SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_CONTRACT_DIGEST,
    SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_CONTRACT_ID,
    SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_CONTRACT_STEWARD_PLUGIN_ID,
    SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_DEFAULT_PROVIDER_ID,
    SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_REQUEST_SCHEMA_ID,
    SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_SCHEMA_VERSION,
    SpatialSemanticNeighborhoodRankV2ContractValidationError,
    SpatialSemanticNeighborhoodRankV2Request,
    SpatialSemanticNeighborhoodRankV2Response,
    spatial_semantic_neighborhood_focus_batch_digest,
    validate_rank_v2_response_for_request,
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

from .dtos import (
    SpatialSemanticNeighborhoodEdge,
    SpatialSemanticNeighborhoodNode,
    SpatialSemanticNeighborhoodProvider,
)
from .dtos_v2 import (
    MAX_SPATIAL_SEMANTIC_PAGE_SIZE,
    SPATIAL_SEMANTIC_NEIGHBORHOOD_V2_PROJECTION_SCHEMA_ID,
    SPATIAL_SEMANTIC_NEIGHBORHOOD_V2_PROJECTION_SCHEMA_VERSION,
    SpatialSemanticNeighborhoodV2Query,
    SpatialSemanticNeighborhoodV2Result,
)
from .pagination import (
    SpatialSemanticPageCursor,
    SpatialSemanticPageCursorError,
    SpatialSemanticPageCursorExpired,
    SpatialSemanticPageCursorInvalid,
    SpatialSemanticPageCursorStale,
    SpatialSemanticPageCursorStore,
    SpatialSemanticPageSnapshot,
    SpatialSemanticProviderCoordinate,
)
from .queries import (
    DEFAULT_SPATIAL_PROVIDER_DEADLINE_SECONDS,
    SpatialProviderInvocationLane,
    SpatialSemanticNeighborhoodConflict,
    SpatialSemanticNeighborhoodNotFound,
    SpatialSemanticNeighborhoodUnavailable,
    _inspect_durable_plugin_runtime_identity,
)

_ALLOWED_ORIGINS = frozenset((LOCAL_CLI_COMMAND_ORIGIN, LOCAL_HTTP_COMMAND_ORIGIN))
DEFAULT_SPATIAL_V2_QUERY_DEADLINE_SECONDS = 7.0
_MAX_CALLER_COORDINATE_BYTES = 2_048


class SpatialSemanticNeighborhoodV2CursorExpired(SpatialSemanticNeighborhoodConflict):
    pass


class SpatialSemanticNeighborhoodV2CursorStale(SpatialSemanticNeighborhoodConflict):
    pass


@dataclass(frozen=True, slots=True)
class _ProviderSelection:
    state: Literal["ready", "denied", "unavailable"]
    provider: SpatialSemanticNeighborhoodProvider | None = None
    runtime_snapshot: PluginRuntimeLoadingResult | None = None
    runtime_route: object | None = None


@dataclass(frozen=True, slots=True)
class _MaterializedMessage:
    message_id: str
    session_id: str
    turn_id: str
    role: str
    text: str
    created_at: str
    event_sequence: int
    session_title: str | None
    is_focus: bool

    def provider_payload(self) -> Mapping[str, Any]:
        return {
            "message_id": self.message_id,
            "session_id": self.session_id,
            "text": self.text,
        }


@dataclass(frozen=True, slots=True)
class _ValidatedPageItem:
    source: SpatialSemanticNeighborhoodNode
    target: SpatialSemanticNeighborhoodNode
    edge: SpatialSemanticNeighborhoodEdge


class SpatialSemanticNeighborhoodV2Service:
    """Stream complete focus into one exact provider and page its bounded rank."""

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
        query_deadline_seconds: float = DEFAULT_SPATIAL_V2_QUERY_DEADLINE_SECONDS,
        clock: Callable[[], float] = time.monotonic,
        corpus_revision_reader: Callable[..., int] = read_agent_session_corpus_revision,
        focus_page_reader: Callable[..., SpatialSemanticFocusPage | None] = (
            read_spatial_semantic_focus_page
        ),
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

    def paged_query(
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

        selection = self._select_provider(command_origin)
        self._require_query_deadline(deadline)
        if selection.state != "ready":
            return self._selection_failure(
                selection=selection,
                focus_session_id=focus_session_id,
                focus_turn_id=focus_turn_id,
                revision=revision,
            )
        if not first_page.records:
            self._require_query_current(revision, selection, deadline=deadline)
            return self._result(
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
            open_request = self._request(
                {
                    "schema_id": SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_REQUEST_SCHEMA_ID,
                    "schema_version": SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_SCHEMA_VERSION,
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

            pending: tuple[_MaterializedMessage, ...] | None = None
            page: SpatialSemanticFocusPage | None = first_page
            while page is not None:
                self._require_query_current(revision, selection, deadline=deadline)
                materialized, _excluded = _materialize_records(
                    app_home=self._app_home,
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
            candidate_snapshot = _read_candidate_snapshot(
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
                app_home=self._app_home,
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

            rank_request = self._request(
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
            rank_response = self._invoke(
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
    ) -> SpatialSemanticNeighborhoodV2Result:
        deadline = self._clock() + self._query_deadline_seconds
        revision = self._read_corpus_revision()
        self._require_query_deadline(deadline)
        selection = self._select_provider(command_origin)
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
        request = self._request(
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
        request: SpatialSemanticNeighborhoodRankV2Request,
        deadline: float,
    ) -> SpatialSemanticNeighborhoodRankV2Response:
        remaining = deadline - self._clock()
        if remaining <= 0:
            raise SpatialSemanticNeighborhoodUnavailable(
                "whole-conversation semantic query exceeded its bounded deadline."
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
            raise SpatialSemanticNeighborhoodUnavailable(
                "whole-conversation semantic provider invocation is unavailable."
            )
        invocation = deadline_result.invocation
        if type(invocation) is not CapabilityProviderInvocationResult:
            raise SpatialSemanticNeighborhoodUnavailable(
                "whole-conversation semantic provider invocation is unavailable."
            )
        provider = selection.provider
        envelope = invocation.response_envelope
        if (
            provider is None
            or invocation.invocation_state != "succeeded"
            or envelope is None
            or getattr(envelope, "provider_id", None) != provider.provider_id
            or getattr(envelope, "provider_plugin_id", None) != provider.provider_plugin_id
            or getattr(envelope, "capability_name", None) != provider.capability_name
        ):
            raise SpatialSemanticNeighborhoodUnavailable(
                "whole-conversation semantic provider response is unavailable."
            )
        try:
            response = SpatialSemanticNeighborhoodRankV2Response.from_payload(envelope.data)
            if request.operation != "rank":
                validate_rank_v2_response_for_request(
                    request,
                    response,
                )
        except SpatialSemanticNeighborhoodRankV2ContractValidationError as exc:
            raise SpatialSemanticNeighborhoodUnavailable(
                "whole-conversation semantic provider response is invalid."
            ) from exc
        if not self._provider_runtime_route_is_current(selection):
            raise SpatialSemanticNeighborhoodUnavailable(
                "whole-conversation semantic provider runtime drifted."
            )
        return response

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
                    app_home=self._app_home,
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
            return self._result(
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
        return self._result_from_items(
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
        return self._result_from_items(
            items=items,
            focus_session_id=snapshot.focus_session_id,
            focus_turn_id=snapshot.focus_turn_id,
            revision=snapshot.conversation_watermark,
            provider=provider,
            candidate_snapshot_truncated=snapshot.candidate_snapshot_truncated,
            next_cursor=next_cursor,
        )

    def _result_from_items(
        self,
        *,
        items: tuple[_ValidatedPageItem, ...],
        focus_session_id: str,
        focus_turn_id: str | None,
        revision: int,
        provider: SpatialSemanticNeighborhoodProvider | None,
        candidate_snapshot_truncated: bool,
        next_cursor: str | None,
    ) -> SpatialSemanticNeighborhoodV2Result:
        node_by_id: dict[str, SpatialSemanticNeighborhoodNode] = {}
        for item in items:
            node_by_id[item.source.brane_id] = item.source
            node_by_id[item.target.brane_id] = item.target
        return self._result(
            state="ready",
            reason_code=None,
            reason=None,
            focus_session_id=focus_session_id,
            focus_turn_id=focus_turn_id,
            revision=revision,
            provider=provider,
            candidate_snapshot_truncated=candidate_snapshot_truncated,
            next_cursor=next_cursor,
            nodes=tuple(sorted(node_by_id.values(), key=lambda node: node.brane_id)),
            edges=tuple(item.edge for item in items),
        )

    def _selection_failure(
        self,
        *,
        selection: _ProviderSelection,
        focus_session_id: str,
        focus_turn_id: str | None,
        revision: int,
    ) -> SpatialSemanticNeighborhoodV2Result:
        denied = selection.state == "denied"
        return self._result(
            state="denied" if denied else "unavailable",
            reason_code="provider_admission_denied" if denied else "provider_unavailable",
            reason=(
                "Core did not admit the exact semantic-neighborhood provider."
                if denied
                else "The exact semantic-neighborhood provider is unavailable."
            ),
            focus_session_id=focus_session_id,
            focus_turn_id=focus_turn_id,
            revision=revision,
            provider=selection.provider,
            candidate_snapshot_truncated=False,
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
        provider: SpatialSemanticNeighborhoodProvider | None,
        candidate_snapshot_truncated: bool,
        next_cursor: str | None = None,
        nodes: tuple[SpatialSemanticNeighborhoodNode, ...] = (),
        edges: tuple[SpatialSemanticNeighborhoodEdge, ...] = (),
    ) -> SpatialSemanticNeighborhoodV2Result:
        return SpatialSemanticNeighborhoodV2Result(
            schema_id=SPATIAL_SEMANTIC_NEIGHBORHOOD_V2_PROJECTION_SCHEMA_ID,
            schema_version=SPATIAL_SEMANTIC_NEIGHBORHOOD_V2_PROJECTION_SCHEMA_VERSION,
            state=state,
            reason_code=reason_code,
            reason=reason,
            focus_session_id=focus_session_id,
            focus_turn_id=focus_turn_id,
            conversation_watermark=revision,
            provider=provider
            or SpatialSemanticNeighborhoodProvider(
                provider_id=SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_DEFAULT_PROVIDER_ID,
                provider_plugin_id=None,
                capability_name=SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_CAPABILITY_NAME,
            ),
            candidate_snapshot_truncated=candidate_snapshot_truncated,
            next_cursor=next_cursor,
            nodes=nodes,
            edges=edges,
        )

    def _select_provider(self, command_origin: str) -> _ProviderSelection:
        try:
            supplied_runtime_snapshot = self._current_runtime_snapshot()
            preflight = self._provider_preflight_inspector(
                home=self._app_home,
                caller_plugin_id=SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_CALLER_PLUGIN_ID,
                capability_name=SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_CAPABILITY_NAME,
                command_origin=command_origin,
                provider_id=SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_DEFAULT_PROVIDER_ID,
                plugin_source_roots=self._plugin_source_roots,
                runtime_loading_result=supplied_runtime_snapshot,
            )
        except Exception:
            return _ProviderSelection(state="unavailable")
        if type(preflight) is not CapabilityInvocationPreflightInspectionResult:
            return _ProviderSelection(state="unavailable")
        provider = (
            SpatialSemanticNeighborhoodProvider(
                provider_id=preflight.selected_provider_id,
                provider_plugin_id=preflight.selected_provider_plugin_id,
                capability_name=preflight.selected_capability_name,
            )
            if (
                preflight.selected_provider_id
                == SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_DEFAULT_PROVIDER_ID
                and preflight.selected_provider_plugin_id
                == SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_CALLER_PLUGIN_ID
                and preflight.selected_capability_name
                == SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_CAPABILITY_NAME
            )
            else None
        )
        if (
            preflight.preflight_state == "ready"
            and preflight.command_allowed is True
            and preflight.caller_plugin_id == SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_CALLER_PLUGIN_ID
            and preflight.capability_name == SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_CAPABILITY_NAME
            and preflight.requested_provider_id
            == SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_DEFAULT_PROVIDER_ID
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
                        SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_CONTRACT_STEWARD_PLUGIN_ID
                    ),
                    contract_id=SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_CONTRACT_ID,
                    contract_digest=SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_CONTRACT_DIGEST,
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
            raise SpatialSemanticNeighborhoodUnavailable(
                "exact semantic-neighborhood provider route changed."
            )
        return self._provider_invoker(
            home=self._app_home,
            caller_plugin_id=SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_CALLER_PLUGIN_ID,
            capability_name=SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_CAPABILITY_NAME,
            command_origin=command_origin,
            payload=payload,
            provider_id=SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_DEFAULT_PROVIDER_ID,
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
        except (AgentSessionUnavailable, OSError, ValueError) as exc:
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

    def _request(
        self,
        payload: Mapping[str, Any],
    ) -> SpatialSemanticNeighborhoodRankV2Request:
        try:
            return SpatialSemanticNeighborhoodRankV2Request(payload)
        except SpatialSemanticNeighborhoodRankV2ContractValidationError as exc:
            raise SpatialSemanticNeighborhoodUnavailable(
                "whole-conversation semantic request is unavailable."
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
                    "schema_id": SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_REQUEST_SCHEMA_ID,
                    "schema_version": SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_SCHEMA_VERSION,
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
        except SpatialSemanticNeighborhoodUnavailable:
            return


_SIGNED_64_MAX = (1 << 63) - 1


def _validate_focus_page_cursor(
    cursor: SpatialSemanticFocusPageCursor | None,
    *,
    focus_session_id: str,
    focus_turn_id: str | None,
    corpus_revision: int,
) -> None:
    if cursor is None:
        return
    if type(cursor) is not SpatialSemanticFocusPageCursor or focus_turn_id is not None:
        raise SpatialSemanticFocusPageValidationError("focus page cursor is invalid.")
    cursor._require_binding(
        focus_session_id=focus_session_id,
        focus_turn_id=focus_turn_id,
        corpus_revision=corpus_revision,
    )


def _validate_focus_page(
    page: SpatialSemanticFocusPage | None,
    *,
    requested_focus_session_id: str,
    requested_focus_turn_id: str | None,
    requested_corpus_revision: int,
    requested_cursor: SpatialSemanticFocusPageCursor | None,
) -> None:
    if page is None:
        return
    if (
        type(page) is not SpatialSemanticFocusPage
        or page.focus_session_id != requested_focus_session_id
        or page.focus_turn_id != requested_focus_turn_id
        or page.corpus_revision != requested_corpus_revision
        or type(page.focus_archived) is not bool
        or type(page.records) is not tuple
        or len(page.records) > MAX_SPATIAL_SEMANTIC_FOCUS_PAGE_TURNS
        or len(page.records) * 2 > MAX_SPATIAL_SEMANTIC_FOCUS_PAGE_MESSAGE_ITEMS
    ):
        raise SpatialSemanticFocusPageValidationError("focus page is invalid.")
    try:
        if page.focus_title is not None:
            validate_session_title(page.focus_title)
        if page.focus_archived:
            if page.records or page.next_cursor is not None:
                raise SpatialSemanticFocusPageValidationError("focus page is invalid.")
            return

        coordinates: list[tuple[int, str]] = []
        message_ids: set[str] = set()
        turn_ids: set[str] = set()
        for record in page.records:
            coordinate, record_message_ids = _validate_focus_page_record(
                record,
                requested_focus_session_id=requested_focus_session_id,
                requested_focus_turn_id=requested_focus_turn_id,
            )
            if coordinate[1] in turn_ids or message_ids.intersection(record_message_ids):
                raise SpatialSemanticFocusPageValidationError("focus page is invalid.")
            turn_ids.add(coordinate[1])
            message_ids.update(record_message_ids)
            coordinates.append(coordinate)

        if coordinates != sorted(coordinates, reverse=True):
            raise SpatialSemanticFocusPageValidationError("focus page order is invalid.")
        if requested_focus_turn_id is not None and len(coordinates) > 1:
            raise SpatialSemanticFocusPageValidationError("exact focus page is invalid.")
        if requested_cursor is not None:
            cursor_coordinate = requested_cursor._sql_coordinate()
            if any(coordinate >= cursor_coordinate for coordinate in coordinates):
                raise SpatialSemanticFocusPageValidationError(
                    "focus page does not follow its cursor."
                )

        next_cursor = page.next_cursor
        if next_cursor is None:
            return
        if (
            requested_focus_turn_id is not None
            or len(coordinates) != MAX_SPATIAL_SEMANTIC_FOCUS_PAGE_TURNS
        ):
            raise SpatialSemanticFocusPageValidationError("focus page cursor is invalid.")
        _validate_focus_page_cursor(
            next_cursor,
            focus_session_id=requested_focus_session_id,
            focus_turn_id=requested_focus_turn_id,
            corpus_revision=requested_corpus_revision,
        )
        if next_cursor._sql_coordinate() != coordinates[-1]:
            raise SpatialSemanticFocusPageValidationError("focus page cursor is invalid.")
    except SpatialSemanticFocusPageValidationError:
        raise
    except (
        AgentSessionTurnValidationError,
        ObjectIdValidationError,
        TypeError,
        ValueError,
    ) as exc:
        raise SpatialSemanticFocusPageValidationError("focus page is invalid.") from exc


def _validate_focus_page_record(
    record: object,
    *,
    requested_focus_session_id: str,
    requested_focus_turn_id: str | None,
) -> tuple[tuple[int, str], frozenset[str]]:
    if type(record) is not SpatialSemanticCandidateRecord:
        raise SpatialSemanticFocusPageValidationError("focus page record is invalid.")
    session_id = validate_uuid("session_id", record.session_id)
    turn_id = validate_uuid("turn_id", record.turn_id)
    submitted_message_id = validate_uuid(
        "submitted_message_id",
        record.submitted_message_id,
    )
    output_message_id = validate_uuid("output_message_id", record.output_message_id)
    ObjectId(record.submitted_content_object_id)
    ObjectId(record.output_content_object_id)
    validate_timestamp(record.session_updated_at)
    validate_timestamp(record.submitted_at)
    validate_timestamp(record.output_at)
    if record.session_title is not None:
        validate_session_title(record.session_title)
    if (
        session_id != requested_focus_session_id
        or (requested_focus_turn_id is not None and turn_id != requested_focus_turn_id)
        or submitted_message_id == output_message_id
        or type(record.accepted_event_sequence) is not int
        or not 1 <= record.accepted_event_sequence <= _SIGNED_64_MAX
        or type(record.completed_event_sequence) is not int
        or not record.accepted_event_sequence <= record.completed_event_sequence <= _SIGNED_64_MAX
    ):
        raise SpatialSemanticFocusPageValidationError("focus page record is invalid.")
    return (
        (record.accepted_event_sequence, turn_id),
        frozenset((submitted_message_id, output_message_id)),
    )


def _read_candidate_snapshot(
    *,
    app_home: Path,
    focus_session_id: str,
    focus_turn_id: str | None,
) -> Any:
    try:
        return read_spatial_semantic_candidate_snapshot(
            app_home=app_home,
            focus_session_id=focus_session_id,
            focus_turn_id=focus_turn_id,
        )
    except (SpatialSemanticCandidateStoreError, AgentSessionTurnValidationError) as exc:
        raise SpatialSemanticNeighborhoodUnavailable(
            "semantic candidate facts are unavailable."
        ) from exc


def _materialize_records(
    *,
    app_home: Path,
    records: tuple[SpatialSemanticCandidateRecord, ...],
    is_focus: bool,
    maximum_items: int,
    maximum_text_bytes: int,
) -> tuple[tuple[_MaterializedMessage, ...], bool]:
    objects = LocalObjectStore(root=app_home / "objects")
    items: list[_MaterializedMessage] = []
    aggregate = 0
    excluded = False
    for record in records:
        descriptors = (
            (
                record.submitted_message_id,
                "user",
                record.submitted_content_object_id,
                record.submitted_at,
                record.accepted_event_sequence,
            ),
            (
                record.output_message_id,
                "assistant",
                record.output_content_object_id,
                record.output_at,
                record.completed_event_sequence,
            ),
        )
        for message_id, role, object_id, created_at, event_sequence in descriptors:
            try:
                item = _MaterializedMessage(
                    message_id=message_id,
                    session_id=record.session_id,
                    turn_id=record.turn_id,
                    role=role,
                    text=_read_text(objects, object_id),
                    created_at=created_at,
                    event_sequence=event_sequence,
                    session_title=record.session_title,
                    is_focus=is_focus,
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
                excluded = True
                continue
            item_bytes = len(item.text.encode("utf-8"))
            if len(items) + 1 > maximum_items or aggregate + item_bytes > maximum_text_bytes:
                return tuple(items), True
            items.append(item)
            aggregate += item_bytes
    return tuple(items), excluded


def _focus_batches(
    items: tuple[_MaterializedMessage, ...],
) -> tuple[tuple[_MaterializedMessage, ...], ...]:
    batches: list[tuple[_MaterializedMessage, ...]] = []
    batch: list[_MaterializedMessage] = []
    batch_bytes = 0
    for item in items:
        item_bytes = len(item.text.encode("utf-8"))
        if item_bytes > MAX_SPATIAL_V2_FOCUS_BATCH_TEXT_BYTES:
            raise SpatialSemanticNeighborhoodUnavailable(
                "eligible focus message exceeds its closed content bound."
            )
        if batch and (
            len(batch) == MAX_SPATIAL_V2_FOCUS_BATCH_ITEMS
            or batch_bytes + item_bytes > MAX_SPATIAL_V2_FOCUS_BATCH_TEXT_BYTES
        ):
            batches.append(tuple(batch))
            batch = []
            batch_bytes = 0
        batch.append(item)
        batch_bytes += item_bytes
    if batch:
        batches.append(tuple(batch))
    return tuple(batches)


def _read_text(objects: LocalObjectStore, content_object_id: str) -> str:
    content = objects.get_bounded(
        ObjectId(content_object_id),
        max_bytes=MAX_SPATIAL_V2_CONTENT_OBJECT_BYTES,
    )
    if content is None:
        raise ValueError("message content exceeds the closed object bound.")
    payload = message_content_payload_from_bytes(content)
    return "\n\n".join(block["text"] for block in payload["blocks"])


def _public_node(item: _MaterializedMessage) -> SpatialSemanticNeighborhoodNode:
    title = item.session_title or (
        "Current conversation" if item.is_focus else "Related conversation"
    )
    compact = " ".join(item.text.split())
    if len(compact) > MAX_SPATIAL_PREVIEW_CHARACTERS:
        compact = compact[: MAX_SPATIAL_PREVIEW_CHARACTERS - 1].rstrip() + "…"
    return SpatialSemanticNeighborhoodNode(
        brane_id=item.message_id,
        session_id=item.session_id,
        turn_id=item.turn_id,
        role=item.role,
        title=title,
        summary=compact,
        created_at=item.created_at,
        source_event_sequence=item.event_sequence,
        is_focus=item.is_focus,
    )


def _page_item(
    *,
    source: _MaterializedMessage,
    target: _MaterializedMessage,
    rank: int,
    score_micros: int,
) -> _ValidatedPageItem:
    return _ValidatedPageItem(
        source=_public_node(source),
        target=_public_node(target),
        edge=SpatialSemanticNeighborhoodEdge(
            source_brane_id=source.message_id,
            target_brane_id=target.message_id,
            kind="semantic_similarity",
            score=score_micros / 1_000_000,
            rank=rank,
        ),
    )


def _validate_rank_response_envelope(
    request: SpatialSemanticNeighborhoodRankV2Request,
    response: SpatialSemanticNeighborhoodRankV2Response,
) -> None:
    """Correlate every rank fact that is provable before source re-reading."""

    try:
        if request.operation != "rank" or response.operation != "rank":
            raise SpatialSemanticNeighborhoodRankV2ContractValidationError(
                "rank response operation does not match request."
            )
        if response.payload["snapshot_id"] != request.payload["snapshot_id"]:
            raise SpatialSemanticNeighborhoodRankV2ContractValidationError(
                "rank response snapshot_id does not match request."
            )
        if response.payload["provider_snapshot_id"] != request.payload["provider_snapshot_id"]:
            raise SpatialSemanticNeighborhoodRankV2ContractValidationError(
                "rank response provider_snapshot_id does not match request."
            )
        if response.payload["snapshot_generation"] != request.payload["snapshot_generation"]:
            raise SpatialSemanticNeighborhoodRankV2ContractValidationError(
                "rank response snapshot_generation does not match request."
            )
        if len(response.neighbors) > request.payload["max_results"]:
            raise SpatialSemanticNeighborhoodRankV2ContractValidationError(
                "rank response exceeds the requested result bound."
            )
        candidates = {item["message_id"]: item["session_id"] for item in request.candidate_items}
        for neighbor in response.neighbors:
            target_id = neighbor["target_message_id"]
            if target_id not in candidates:
                raise SpatialSemanticNeighborhoodRankV2ContractValidationError(
                    "rank response target is outside candidate_items."
                )
            if neighbor["target_session_id"] != candidates[target_id]:
                raise SpatialSemanticNeighborhoodRankV2ContractValidationError(
                    "rank response target session does not match candidate_items."
                )
    except SpatialSemanticNeighborhoodRankV2ContractValidationError as exc:
        raise SpatialSemanticNeighborhoodUnavailable(
            "whole-conversation semantic provider response is invalid."
        ) from exc


_PAGE_ITEM_FIELDS = frozenset(("source", "target", "edge"))
_PAGE_NODE_FIELDS = frozenset(
    (
        "brane_id",
        "session_id",
        "turn_id",
        "role",
        "title",
        "summary",
        "created_at",
        "source_event_sequence",
        "is_focus",
    )
)
_PAGE_EDGE_FIELDS = frozenset(("source_brane_id", "target_brane_id", "kind", "score", "rank"))


def _page_item_payload(item: _ValidatedPageItem) -> Mapping[str, object]:
    return {
        "source": _page_node_payload(item.source),
        "target": _page_node_payload(item.target),
        "edge": {
            "source_brane_id": item.edge.source_brane_id,
            "target_brane_id": item.edge.target_brane_id,
            "kind": item.edge.kind,
            "score": item.edge.score,
            "rank": item.edge.rank,
        },
    }


def _page_node_payload(node: SpatialSemanticNeighborhoodNode) -> Mapping[str, object]:
    return {
        "brane_id": node.brane_id,
        "session_id": node.session_id,
        "turn_id": node.turn_id,
        "role": node.role,
        "title": node.title,
        "summary": node.summary,
        "created_at": node.created_at,
        "source_event_sequence": node.source_event_sequence,
        "is_focus": node.is_focus,
    }


def _page_item_from_payload(value: Mapping[str, object]) -> _ValidatedPageItem:
    if not isinstance(value, Mapping) or set(value) != _PAGE_ITEM_FIELDS:
        raise ValueError("semantic page item is invalid.")
    source = _page_node_from_payload(value["source"], expected_focus=True)
    target = _page_node_from_payload(value["target"], expected_focus=False)
    edge_value = value["edge"]
    if not isinstance(edge_value, Mapping) or set(edge_value) != _PAGE_EDGE_FIELDS:
        raise ValueError("semantic page edge is invalid.")
    source_brane_id = _page_text(edge_value["source_brane_id"], "source_brane_id")
    target_brane_id = _page_text(edge_value["target_brane_id"], "target_brane_id")
    kind = _page_text(edge_value["kind"], "kind")
    score = edge_value["score"]
    rank = edge_value["rank"]
    if (
        source_brane_id != source.brane_id
        or target_brane_id != target.brane_id
        or source_brane_id == target_brane_id
        or kind != "semantic_similarity"
        or isinstance(score, bool)
        or not isinstance(score, int | float)
        or not math.isfinite(score)
        or not 0 <= score <= 1
        or type(rank) is not int
        or not 1 <= rank <= MAX_SPATIAL_V2_RESULTS
    ):
        raise ValueError("semantic page edge is invalid.")
    return _ValidatedPageItem(
        source=source,
        target=target,
        edge=SpatialSemanticNeighborhoodEdge(
            source_brane_id=source_brane_id,
            target_brane_id=target_brane_id,
            kind=kind,
            score=float(score),
            rank=rank,
        ),
    )


def _page_node_from_payload(
    value: object,
    *,
    expected_focus: bool,
) -> SpatialSemanticNeighborhoodNode:
    if not isinstance(value, Mapping) or set(value) != _PAGE_NODE_FIELDS:
        raise ValueError("semantic page node is invalid.")
    brane_id = _page_uuid(value["brane_id"], "brane_id")
    session_id = _page_uuid(value["session_id"], "session_id")
    turn_id = _page_uuid(value["turn_id"], "turn_id")
    role = _page_text(value["role"], "role")
    title = _page_text(value["title"], "title", allow_empty=True)
    summary = _page_text(value["summary"], "summary", allow_empty=True)
    created_at = _page_text(value["created_at"], "created_at")
    event_sequence = value["source_event_sequence"]
    is_focus = value["is_focus"]
    if (
        role not in {"user", "assistant"}
        or type(event_sequence) is not int
        or event_sequence < 0
        or type(is_focus) is not bool
        or is_focus is not expected_focus
    ):
        raise ValueError("semantic page node is invalid.")
    return SpatialSemanticNeighborhoodNode(
        brane_id=brane_id,
        session_id=session_id,
        turn_id=turn_id,
        role=role,
        title=title,
        summary=summary,
        created_at=created_at,
        source_event_sequence=event_sequence,
        is_focus=is_focus,
    )


def _page_uuid(value: object, field_name: str) -> str:
    if type(value) is not str:
        raise ValueError(f"{field_name} is invalid.")
    try:
        return validate_uuid(field_name, value)
    except AgentSessionTurnValidationError as exc:
        raise ValueError(f"{field_name} is invalid.") from exc


def _page_text(value: object, field_name: str, *, allow_empty: bool = False) -> str:
    if (
        type(value) is not str
        or (not allow_empty and not value)
        or len(value.encode("utf-8")) > 4_096
    ):
        raise ValueError(f"{field_name} is invalid.")
    return value


def _provider_coordinate(selection: _ProviderSelection) -> SpatialSemanticProviderCoordinate:
    provider = selection.provider
    runtime = selection.runtime_snapshot
    if provider is None or type(provider.provider_plugin_id) is not str or runtime is None:
        raise SpatialSemanticNeighborhoodUnavailable(
            "semantic-neighborhood provider coordinate is unavailable."
        )
    activations = tuple(
        identity
        for identity in runtime.activated_manifest_digests
        if type(identity) is ActivatedPluginManifestDigest
        and identity.plugin_id == provider.provider_plugin_id
    )
    if len(activations) != 1:
        raise SpatialSemanticNeighborhoodUnavailable(
            "semantic-neighborhood provider coordinate is unavailable."
        )
    activation = activations[0]
    if activation.runtime_artifact_revision is None:
        raise SpatialSemanticNeighborhoodUnavailable(
            "semantic-neighborhood provider coordinate is unavailable."
        )
    return SpatialSemanticProviderCoordinate(
        provider_id=provider.provider_id,
        provider_plugin_id=provider.provider_plugin_id,
        plugin_manifest_digest=activation.manifest_digest,
        runtime_artifact_revision=activation.runtime_artifact_revision,
        contract_id=SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_CONTRACT_ID,
        contract_digest=SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_CONTRACT_DIGEST,
    )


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
        raise SpatialSemanticNeighborhoodConflict(f"{field_name} is invalid.") from exc


def _caller_coordinate(value: object) -> str:
    if (
        type(value) is not str
        or not value
        or len(value.encode("utf-8")) > _MAX_CALLER_COORDINATE_BYTES
    ):
        raise SpatialSemanticNeighborhoodConflict("caller_coordinate is invalid.")
    return value


__all__ = (
    "DEFAULT_SPATIAL_V2_QUERY_DEADLINE_SECONDS",
    "SpatialSemanticNeighborhoodV2CursorExpired",
    "SpatialSemanticNeighborhoodV2CursorStale",
    "SpatialSemanticNeighborhoodV2Service",
)
