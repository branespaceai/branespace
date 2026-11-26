"""Message presentation over the shared provider-neutral relevance pipeline."""

from pathlib import Path

from branespace.app.services.agents.sessions.projections.corpus_revision import (
    agent_session_corpus_revision_details,
)
from branespace.app.services.relevance.persistence.operations import QueryStorage
from branespace.app.services.relevance.query.admission import relevance_lane_is_proved_busy
from branespace.app.services.relevance.query.coordinator import RelevanceCoordinationLaneState
from branespace.app.services.relevance.query.focus import (
    RelevanceCompletedFocusUnavailable,
    read_completed_relevance_focus,
)
from branespace.app.services.relevance.query.preparation import (
    RelevanceIndexingNeedsAttention,
    RelevanceIndexingPending,
    RelevancePreparationUnavailable,
)
from branespace.app.services.relevance.spatial_neighborhoods.pagination import (
    SpatialSemanticPageCursorError,
    SpatialSemanticPageCursorExpired,
    SpatialSemanticPageCursorStale,
    SpatialSemanticPageCursorStore,
    SpatialSemanticPageSnapshot,
    SpatialSemanticProviderCoordinate,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.relevance.message_source import MESSAGE_SOURCE_PLUGIN_ID
from branespace.kernel.domain.substrate.message_content import (
    MESSAGE_CONTENT_SCHEMA_ID,
    message_content_payload_from_bytes,
)
from branespace.kernel.domain.substrate.objects import ObjectId
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
from branespace.kernel.ports.substrate.events import EventReadError
from branespace.kernel.ports.substrate.transactions import TransactionError
from branespace.surfaces.http.features.relevance.spatial_semantic_neighborhoods.contracts import (
    SpatialSemanticNeighborhoodEdgeProjection,
    SpatialSemanticNeighborhoodEndpointBusy,
    SpatialSemanticNeighborhoodEndpointConflict,
    SpatialSemanticNeighborhoodEndpointCursorExpired,
    SpatialSemanticNeighborhoodEndpointCursorStale,
    SpatialSemanticNeighborhoodEndpointDenied,
    SpatialSemanticNeighborhoodEndpointNeedsAttention,
    SpatialSemanticNeighborhoodEndpointPending,
    SpatialSemanticNeighborhoodEndpointSourceRefreshPending,
    SpatialSemanticNeighborhoodEndpointSourceUnavailable,
    SpatialSemanticNeighborhoodEndpointUnavailable,
    SpatialSemanticNeighborhoodNodeProjection,
    SpatialSemanticNeighborhoodPageProjection,
)


class AppRelevanceMessageNeighborhoodEndpoint:
    def __init__(self, *, app_home: Path, query_service) -> None:
        self._home = resolve_home(app_home)
        self._query = query_service
        self._storage = None if query_service is None else query_service._projection_storage
        if self._storage is not None and self._storage._home != self._home:
            raise CoreStorageUnavailable("Message presentation storage binding is unavailable.")
        self._history = None if self._storage is None else self._storage.history
        self._cursors = SpatialSemanticPageCursorStore()

    def query(self, **_kwargs):
        raise SpatialSemanticNeighborhoodEndpointUnavailable("use the paged relevance projection")

    def _coordinates(self, focus_session_id, focus_turn_id):
        if self._query is None:
            raise SpatialSemanticNeighborhoodEndpointUnavailable
        if self._storage.history != self._history or self._storage._home != self._home:
            raise SpatialSemanticNeighborhoodEndpointCursorStale
        with self._storage.read() as observation:
            source = observation.source
            storage = QueryStorage(source, principal=self._storage.principal)
            focus = read_completed_relevance_focus(
                focus_session_id=focus_session_id,
                focus_turn_id=focus_turn_id,
                storage_provider=self._storage.provider,
                expected_history=self._storage.history,
                source_storage=source,
            )
            discovered = self._query.inspect_source(MESSAGE_SOURCE_PLUGIN_ID, storage=storage)
            revision, _ = source.messages.current_revision()
            watermark, _ = agent_session_corpus_revision_details(source.conversations)
            presentation = (
                self._query.presentation_coordinate(
                    MESSAGE_SOURCE_PLUGIN_ID,
                    discovered=discovered,
                    selected_storage=observation,
                )
                if discovered is not None and discovered.active_grant is not None
                else None
            )
        if discovered is None:
            raise SpatialSemanticNeighborhoodEndpointSourceUnavailable
        if discovered.resolution is None or discovered.resolution.sealed_route is None:
            raise SpatialSemanticNeighborhoodEndpointUnavailable
        if discovered.active_grant is None:
            raise SpatialSemanticNeighborhoodEndpointDenied
        sealed = discovered.resolution.sealed_route
        route = sealed.provider
        if presentation is None:
            presentation = self._query.presentation_coordinate(
                MESSAGE_SOURCE_PLUGIN_ID,
                discovered=discovered,
            )
        coordinate = SpatialSemanticProviderCoordinate(
            provider_id=route.provider_id,
            provider_plugin_id=route.provider_plugin_id,
            plugin_manifest_digest=route.provider_manifest_digest,
            runtime_artifact_revision=route.provider_runtime_artifact_revision,
            contract_id=sealed.contract_id,
            contract_digest=sealed.contract_digest,
        )
        return focus, coordinate, revision, watermark, presentation

    def _message_facts(self, source, focus_session_id, claims):
        return self._message_facts_set(source, focus_session_id, claims)

    def _message_facts_set(self, source, focus_session_id, claims):
        from branespace.app.services.relevance.persistence.query_reads import query_message_facts

        ids = tuple(
            identity
            for claim in claims
            for identity in (claim["target"]["brane_id"], claim["context_match"]["brane_id"])
        )
        return query_message_facts(source, focus_conversation_id=focus_session_id, message_ids=ids)

    def paged_query(
        self,
        *,
        focus_session_id,
        focus_turn_id,
        page_size,
        cursor,
        caller_coordinate,
    ) -> SpatialSemanticNeighborhoodPageProjection:
        try:
            focus, provider, revision, watermark, presentation = self._coordinates(
                focus_session_id, focus_turn_id
            )
            candidate_watermark = f"{revision}:{focus.focus_digest}:{presentation}"
            if cursor is not None:
                resolved = self._cursors.resolve(
                    cursor,
                    caller_coordinate=caller_coordinate,
                    lane="relevance_message",
                    app_home=self._home,
                    focus_session_id=focus_session_id,
                    focus_turn_id=focus_turn_id,
                    conversation_watermark=watermark,
                    candidate_watermark=candidate_watermark,
                    provider_coordinate=provider,
                )
                claims = resolved.page
                next_cursor = self._cursors.next_cursor(resolved)
                truncated = resolved.snapshot.candidate_snapshot_truncated
            else:
                if type(page_size) is not int or not 1 <= page_size <= 24:
                    raise SpatialSemanticNeighborhoodEndpointConflict
                result = self._query.query(
                    focus_session_id=focus_session_id,
                    focus_turn_id=focus_turn_id,
                    max_results=256,
                    caller_coordinate=caller_coordinate,
                    source_plugin_ids=(MESSAGE_SOURCE_PLUGIN_ID,),
                )
                if result.source_refresh_pending:
                    raise SpatialSemanticNeighborhoodEndpointSourceRefreshPending
                lane = next(
                    (
                        lane
                        for lane in result.lanes
                        if lane.source_plugin_id == MESSAGE_SOURCE_PLUGIN_ID
                    ),
                    None,
                )
                if (
                    lane is None
                    or lane.state is not RelevanceCoordinationLaneState.RESPONSE_ACCEPTED
                ):
                    if relevance_lane_is_proved_busy(result, lane):
                        raise SpatialSemanticNeighborhoodEndpointBusy
                    if lane is not None and lane.reason_code == "relevance.indexing_pending":
                        raise SpatialSemanticNeighborhoodEndpointPending
                    if (
                        lane is not None
                        and lane.reason_code == "relevance.indexing_needs_attention"
                    ):
                        raise SpatialSemanticNeighborhoodEndpointNeedsAttention
                    raise SpatialSemanticNeighborhoodEndpointUnavailable
                if lane.response is None:
                    raise SpatialSemanticNeighborhoodEndpointUnavailable
                all_claims = tuple(dict(claim) for claim in lane.response.claims)
                truncated = len(all_claims) == 256
                claims = all_claims[:page_size]
                next_cursor = None
                if all_claims:
                    next_cursor = self._cursors.retain(
                        SpatialSemanticPageSnapshot(
                            lane="relevance_message",
                            app_home=self._home,
                            focus_session_id=focus_session_id,
                            focus_turn_id=focus_turn_id,
                            conversation_watermark=watermark,
                            candidate_watermark=candidate_watermark,
                            provider_coordinate=provider,
                            page_size=page_size,
                            candidate_snapshot_truncated=truncated,
                            results=all_claims,
                        ),
                        caller_coordinate=caller_coordinate,
                    )
            nodes = {}
            edges = []
            with self._storage.read() as storage:
                source = storage.source
                facts = self._message_facts(source, focus_session_id, claims)
                messages = (
                    {} if facts is None else {value.message_id: value for value in facts.messages}
                )
                owned = (
                    set() if facts is None else {value.resource_id for value in facts.conversations}
                )
                selected = {}
                for claim in claims:
                    for message_id, is_focus in (
                        (claim["context_match"]["brane_id"], True),
                        (claim["target"]["brane_id"], False),
                    ):
                        message = (
                            source.messages.get(message_id)
                            if facts is None
                            else messages.get(message_id)
                        )
                        if (
                            message is None
                            or not message.eligible
                            or ((message.conversation_id == focus_session_id) != is_focus)
                        ):
                            raise SpatialSemanticNeighborhoodEndpointCursorStale
                        if facts is None:
                            source.require_owned_conversation(message.conversation_id)
                        elif message.conversation_id not in owned:
                            raise SpatialSemanticNeighborhoodEndpointCursorStale
                        selected[message_id] = message, is_focus
                # Authorize the entire exact selector set before probing any
                # body. The existing reader keeps native lifetime, byte limits,
                # scalar overrides and large-body fallback inside this snapshot.
                selectors = tuple(
                    (key, message.content_object_id) for key, (message, _) in selected.items()
                )
                with source.message_content_batch(selectors) as bodies:
                    for message_id, (message, is_focus) in selected.items():
                        event = source.events.get_event_at_sequence(message.source_event_sequence)
                        raw = bodies.read(
                            brane_id=message_id,
                            schema_id=MESSAGE_CONTENT_SCHEMA_ID,
                            object_id=ObjectId(message.content_object_id),
                            max_bytes=1_048_576,
                        )
                        if raw is None or event is None:
                            raise SpatialSemanticNeighborhoodEndpointUnavailable
                        content = message_content_payload_from_bytes(raw)
                        text = "\n\n".join(block["text"] for block in content["blocks"])
                        nodes[message_id] = SpatialSemanticNeighborhoodNodeProjection(
                            brane_id=message_id,
                            session_id=message.conversation_id,
                            turn_id=message.turn_id,
                            role=message.role,
                            title=text.splitlines()[0][:120] if text else "Message",
                            summary=text[:280],
                            created_at=event.created_at,
                            source_event_sequence=message.source_event_sequence,
                            is_focus=is_focus,
                        )
                for claim in claims:
                    target_id = claim["target"]["brane_id"]
                    anchor_id = claim["context_match"]["brane_id"]
                    edges.append(
                        SpatialSemanticNeighborhoodEdgeProjection(
                            source_brane_id=anchor_id,
                            target_brane_id=target_id,
                            kind="semantic_similarity",
                            # Only declared cosine qualifies for bounded geometry.
                            # Opaque or missing scores retain neutral geometry and
                            # their original evidence independently of provider rank.
                            score=(
                                float(claim["score"]["value"])
                                if claim.get("score", {}).get("metric") == "cosine_similarity"
                                else 0.0
                            ),
                            rank=claim["rank"],
                            score_details=dict(claim["score"]) if "score" in claim else None,
                        )
                    )
            if (focus, provider, revision, watermark, presentation) != self._coordinates(
                focus_session_id, focus_turn_id
            ):
                raise SpatialSemanticNeighborhoodEndpointCursorStale
            return SpatialSemanticNeighborhoodPageProjection(
                schema_id="spatial.semantic_neighborhood.v2",
                state="ready" if edges else "empty",
                focus_session_id=focus_session_id,
                focus_turn_id=focus_turn_id,
                conversation_watermark=watermark,
                provider_id=provider.provider_id,
                provider_plugin_id=provider.provider_plugin_id,
                provider_capability_name="relevance.query",
                candidate_snapshot_truncated=truncated,
                next_cursor=next_cursor,
                nodes=tuple(nodes.values()),
                edges=tuple(edges),
                focus_version_id=focus.context_focus["conversation_version_brane_id"],
            )
        except RelevanceIndexingPending:
            raise SpatialSemanticNeighborhoodEndpointPending from None
        except RelevanceIndexingNeedsAttention:
            raise SpatialSemanticNeighborhoodEndpointNeedsAttention from None
        except RelevanceCompletedFocusUnavailable:
            if cursor is not None:
                raise SpatialSemanticNeighborhoodEndpointCursorStale from None
            raise SpatialSemanticNeighborhoodEndpointUnavailable from None
        except RelevancePreparationUnavailable:
            raise SpatialSemanticNeighborhoodEndpointUnavailable from None
        except CoreStorageUnavailable, ConversationStorageError, TransactionError, EventReadError:
            raise SpatialSemanticNeighborhoodEndpointUnavailable from None
        except SpatialSemanticPageCursorExpired:
            raise SpatialSemanticNeighborhoodEndpointCursorExpired from None
        except SpatialSemanticPageCursorStale:
            raise SpatialSemanticNeighborhoodEndpointCursorStale from None
        except SpatialSemanticPageCursorError:
            raise SpatialSemanticNeighborhoodEndpointConflict from None
        except ValueError, KeyError, OSError:
            raise SpatialSemanticNeighborhoodEndpointUnavailable from None
