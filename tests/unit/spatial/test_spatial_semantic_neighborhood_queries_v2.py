from __future__ import annotations

import unittest
import uuid
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from branespace.app.services.extensions.runtime import PluginRuntimeLoadingResult
from branespace.app.services.extensions.runtime.loading.dtos import ActivatedPluginManifestDigest
from branespace.app.services.relevance.spatial_neighborhoods import queries_v2 as subject
from branespace.app.services.relevance.spatial_neighborhoods.dtos import (
    SpatialSemanticNeighborhoodProvider,
)
from branespace.app.services.relevance.spatial_neighborhoods.dtos_v2 import (
    SpatialSemanticNeighborhoodV2Query,
)
from branespace.app.services.relevance.spatial_neighborhoods.pagination import (
    SpatialSemanticPageCursorStore,
)
from branespace.app.services.relevance.spatial_neighborhoods.queries import (
    SpatialSemanticNeighborhoodConflict,
    SpatialSemanticNeighborhoodUnavailable,
)
from branespace.data_layer.sqlite.relevance.spatial_neighborhoods import (
    SpatialSemanticCandidateRecord,
    SpatialSemanticFocusPage,
    SpatialSemanticFocusPageCursor,
)
from branespace.kernel.domain.spatial.semantic_neighborhood_rank_v2 import (
    SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_DEFAULT_PROVIDER_ID,
    SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_REQUEST_SCHEMA_ID,
    SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_RESPONSE_SCHEMA_ID,
    SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_SCHEMA_VERSION,
    SpatialSemanticNeighborhoodRankV2Request,
    SpatialSemanticNeighborhoodRankV2Response,
)
from tests.support.conversations.fixtures import ProjectionOnlyStorage


class SpatialSemanticNeighborhoodV2ServiceTests(unittest.TestCase):
    def test_streams_all_focus_pages_and_preserves_validated_cursor_page(self) -> None:
        focus_session_id = _id(1)
        focus_records = tuple(
            _record(base, session_id=focus_session_id)
            for base in (90, 80, 70, 60, 50, 40, 30, 20, 10)
        )
        candidate_records = (
            _record(200, session_id=_id(3)),
            _record(210, session_id=_id(4)),
        )
        focus_cursor = SpatialSemanticFocusPageCursor(
            _focus_session_id=focus_session_id,
            _focus_turn_id=None,
            _corpus_revision=7,
            _accepted_event_sequence=focus_records[7].accepted_event_sequence,
            _turn_id=focus_records[7].turn_id,
        )
        focus_pages = {
            None: SpatialSemanticFocusPage(
                focus_session_id=focus_session_id,
                focus_turn_id=None,
                corpus_revision=7,
                focus_archived=False,
                focus_title="Focus",
                records=focus_records[:8],
                next_cursor=focus_cursor,
            ),
            focus_cursor: SpatialSemanticFocusPage(
                focus_session_id=focus_session_id,
                focus_turn_id=None,
                corpus_revision=7,
                focus_archived=False,
                focus_title="Focus",
                records=focus_records[8:],
                next_cursor=None,
            ),
        }

        service = _Service(
            focus_page_reader=lambda **kwargs: focus_pages[kwargs["cursor"]],
            corpus_revision_reader=lambda **_kwargs: 7,
            candidate_records=candidate_records,
        )
        query = SpatialSemanticNeighborhoodV2Query(
            focus_session_id=focus_session_id,
            focus_turn_id=None,
            page_size=2,
            cursor=None,
            command_origin="local.http",
            caller_coordinate="http-authority-scope-A",
        )

        candidate_snapshot = SimpleNamespace(
            focus_archived=False,
            candidate_records=candidate_records,
        )
        with (
            patch.object(subject, "_materialize_records", side_effect=_materialize) as materialize,
            patch.object(
                service._storage,
                "read_for_home",
                return_value=candidate_snapshot,
            ),
        ):
            first = service.paged_query(query)

        self.assertEqual(first.state, "ready")
        self.assertTrue(materialize.call_args_list)
        for call in materialize.call_args_list:
            self.assertIs(call.kwargs["access"], service._storage)
        self.assertEqual([edge.rank for edge in first.edges], [1, 2])
        self.assertTrue(first.candidate_snapshot_truncated)
        self.assertIsNotNone(first.next_cursor)
        self.assertEqual(
            [request.operation for request in service.requests],
            ["open", "append_focus", "append_focus", "rank", "close"],
        )

        append_requests = [
            request for request in service.requests if request.operation == "append_focus"
        ]
        self.assertEqual([request.payload["final"] for request in append_requests], [False, True])
        self.assertEqual(
            [item["message_id"] for request in append_requests for item in request.focus_items],
            [
                message_id
                for record in focus_records
                for message_id in (
                    record.submitted_message_id,
                    record.output_message_id,
                )
            ],
        )

        with self.assertRaises(SpatialSemanticNeighborhoodConflict):
            service.paged_query(
                replace(
                    query,
                    page_size=None,
                    cursor=first.next_cursor,
                    caller_coordinate="http-authority-scope-B",
                )
            )

        continuation_query = replace(query, page_size=None, cursor=first.next_cursor)
        second = service.paged_query(continuation_query)
        repeated = service.paged_query(continuation_query)

        self.assertEqual([edge.rank for edge in second.edges], [3, 4])
        self.assertEqual(second, repeated)
        self.assertTrue(second.candidate_snapshot_truncated)
        self.assertIsNone(second.next_cursor)
        self.assertEqual(
            [request.operation for request in service.requests],
            ["open", "append_focus", "append_focus", "rank", "close"],
        )

    def test_deadline_fences_repeated_unsupported_focus_page_reads_and_materialization(
        self,
    ) -> None:
        focus_session_id = _id(1)
        focus_records = tuple(
            _record(base, session_id=focus_session_id)
            for base in (90, 80, 70, 60, 50, 40, 30, 20, 10)
        )
        focus_cursor = SpatialSemanticFocusPageCursor(
            _focus_session_id=focus_session_id,
            _focus_turn_id=None,
            _corpus_revision=7,
            _accepted_event_sequence=focus_records[7].accepted_event_sequence,
            _turn_id=focus_records[7].turn_id,
        )
        focus_pages = {
            None: _focus_page(
                focus_session_id=focus_session_id,
                focus_turn_id=None,
                records=focus_records[:8],
                next_cursor=focus_cursor,
            ),
            focus_cursor: _focus_page(
                focus_session_id=focus_session_id,
                focus_turn_id=None,
                records=focus_records[8:],
            ),
        }

        for timeout_phase in ("read", "materialize"):
            with self.subTest(timeout_phase=timeout_phase):
                timeline = {"now": 0.0}
                cursor_store = _RecordingCursorStore()

                def clock(*, timeline: dict[str, float] = timeline) -> float:
                    return timeline["now"]

                def read_focus(
                    *,
                    timeout_phase: str = timeout_phase,
                    timeline: dict[str, float] = timeline,
                    focus_pages: dict[object, SpatialSemanticFocusPage] = focus_pages,
                    **kwargs: object,
                ) -> SpatialSemanticFocusPage:
                    if timeout_phase == "read":
                        timeline["now"] += 0.6
                    return focus_pages[kwargs["cursor"]]

                def materialize_unsupported(
                    *,
                    timeout_phase: str = timeout_phase,
                    timeline: dict[str, float] = timeline,
                    **_kwargs: object,
                ) -> tuple[tuple[object, ...], bool]:
                    if timeout_phase == "materialize":
                        timeline["now"] += 0.6
                    return (), True

                service = _Service(
                    focus_page_reader=read_focus,
                    corpus_revision_reader=lambda **_kwargs: 7,
                    candidate_records=(),
                    clock=clock,
                    query_deadline_seconds=1.0,
                    page_cursor_store=cursor_store,
                )
                query = SpatialSemanticNeighborhoodV2Query(
                    focus_session_id=focus_session_id,
                    command_origin="local.http",
                    caller_coordinate="http-authority-scope-A",
                )

                with (
                    patch.object(subject, "_materialize_records", materialize_unsupported),
                    self.assertRaisesRegex(
                        SpatialSemanticNeighborhoodUnavailable,
                        "exceeded its bounded deadline",
                    ),
                ):
                    service.paged_query(query)

                self.assertEqual(
                    [request.operation for request in service.requests],
                    ["open"],
                )
                self.assertEqual(cursor_store.retain_calls, 0)

    def test_rank_envelope_rejects_foreign_candidate_before_source_lookup(self) -> None:
        snapshot_id = _id(80)
        provider_snapshot_id = _id(81)
        candidate_id = _id(82)
        request = SpatialSemanticNeighborhoodRankV2Request(
            {
                "schema_id": SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_REQUEST_SCHEMA_ID,
                "schema_version": SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_SCHEMA_VERSION,
                "operation": "rank",
                "snapshot_id": snapshot_id,
                "provider_snapshot_id": provider_snapshot_id,
                "snapshot_generation": 2,
                "max_results": 4,
                "candidate_items": [
                    {
                        "message_id": candidate_id,
                        "session_id": _id(83),
                        "text": "candidate",
                    }
                ],
            }
        )
        response = SpatialSemanticNeighborhoodRankV2Response(
            {
                "schema_id": SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_RESPONSE_SCHEMA_ID,
                "schema_version": SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_SCHEMA_VERSION,
                "operation": "rank",
                "snapshot_id": snapshot_id,
                "provider_snapshot_id": provider_snapshot_id,
                "snapshot_generation": 2,
                "complete": True,
                "neighbors": [
                    {
                        "rank": 1,
                        "source_message_id": _id(84),
                        "target_session_id": _id(85),
                        "target_message_id": _id(86),
                        "score_micros": 500_000,
                    }
                ],
            }
        )

        with self.assertRaises(SpatialSemanticNeighborhoodUnavailable):
            subject._validate_rank_response_envelope(request, response)

    def test_rejects_unbounded_or_empty_caller_coordinate(self) -> None:
        service = _Service(
            focus_page_reader=lambda **_kwargs: None,
            corpus_revision_reader=lambda **_kwargs: 1,
            candidate_records=(),
        )
        for caller_coordinate in ("", "x" * 2_049):
            with (
                self.subTest(caller_coordinate=len(caller_coordinate)),
                self.assertRaises(SpatialSemanticNeighborhoodConflict),
            ):
                service.paged_query(
                    SpatialSemanticNeighborhoodV2Query(
                        focus_session_id=_id(1),
                        command_origin="local.http",
                        caller_coordinate=caller_coordinate,
                    )
                )

    def test_focus_batches_split_on_bytes_without_dropping_messages(self) -> None:
        items = tuple(
            subject._MaterializedMessage(
                message_id=_id(100 + index),
                session_id=_id(1),
                turn_id=_id(110 + index),
                role="user",
                text="x" * (32 * 1024),
                created_at="2026-08-31T00:00:00.000Z",
                event_sequence=index + 1,
                session_title="Focus",
                is_focus=True,
            )
            for index in range(3)
        )

        batches = subject._focus_batches(items)

        self.assertEqual([len(batch) for batch in batches], [2, 1])
        self.assertEqual(tuple(item for batch in batches for item in batch), items)

    def test_rejects_unbound_overbound_or_malformed_focus_pages_before_decoding(self) -> None:
        focus_session_id = _id(1)
        ordered_records = tuple(
            _record(base, session_id=focus_session_id)
            for base in (90, 80, 70, 60, 50, 40, 30, 20, 10)
        )
        exact_turn_id = ordered_records[0].turn_id
        foreign_cursor = SpatialSemanticFocusPageCursor(
            _focus_session_id=_id(999),
            _focus_turn_id=None,
            _corpus_revision=7,
            _accepted_event_sequence=ordered_records[7].accepted_event_sequence,
            _turn_id=ordered_records[7].turn_id,
        )
        cases = (
            (
                "foreign session record",
                _focus_page(
                    focus_session_id=focus_session_id,
                    focus_turn_id=None,
                    records=(_record(100, session_id=_id(2)),),
                ),
                None,
            ),
            (
                "foreign exact turn record",
                _focus_page(
                    focus_session_id=focus_session_id,
                    focus_turn_id=exact_turn_id,
                    records=(ordered_records[1],),
                ),
                exact_turn_id,
            ),
            (
                "overbound page",
                _focus_page(
                    focus_session_id=focus_session_id,
                    focus_turn_id=None,
                    records=ordered_records,
                ),
                None,
            ),
            (
                "foreign next cursor",
                _focus_page(
                    focus_session_id=focus_session_id,
                    focus_turn_id=None,
                    records=ordered_records[:8],
                    next_cursor=foreign_cursor,
                ),
                None,
            ),
            (
                "non-tuple records",
                SpatialSemanticFocusPage(
                    focus_session_id=focus_session_id,
                    focus_turn_id=None,
                    corpus_revision=7,
                    focus_archived=False,
                    focus_title="Focus",
                    records=list(ordered_records[:1]),  # type: ignore[arg-type]
                    next_cursor=None,
                ),
                None,
            ),
            (
                "noncanonical order",
                _focus_page(
                    focus_session_id=focus_session_id,
                    focus_turn_id=None,
                    records=tuple(reversed(ordered_records[:2])),
                ),
                None,
            ),
        )

        for name, page, requested_turn_id in cases:
            with self.subTest(name=name):
                service = _Service(
                    focus_page_reader=lambda page=page, **_kwargs: page,
                    corpus_revision_reader=lambda **_kwargs: 7,
                    candidate_records=(),
                )
                with (
                    patch.object(subject, "_materialize_records") as materialize,
                    self.assertRaises(SpatialSemanticNeighborhoodUnavailable),
                ):
                    service.paged_query(
                        SpatialSemanticNeighborhoodV2Query(
                            focus_session_id=focus_session_id,
                            focus_turn_id=requested_turn_id,
                            page_size=2,
                            cursor=None,
                            command_origin="local.http",
                            caller_coordinate="http-authority-scope-A",
                        )
                    )
                materialize.assert_not_called()
                self.assertEqual(service.requests, [])


class _Service(subject.SpatialSemanticNeighborhoodV2Service):
    def __init__(
        self,
        *,
        focus_page_reader: object,
        corpus_revision_reader: object,
        candidate_records: tuple[SpatialSemanticCandidateRecord, ...],
        clock: object | None = None,
        query_deadline_seconds: float = subject.DEFAULT_SPATIAL_V2_QUERY_DEADLINE_SECONDS,
        page_cursor_store: SpatialSemanticPageCursorStore | None = None,
    ) -> None:
        activation = ActivatedPluginManifestDigest(
            plugin_id="ai.branespace.spatial.local_lexical",
            manifest_digest="sha256:" + "1" * 64,
            runtime_artifact_revision="sha256:" + "2" * 64,
        )
        runtime = replace(
            PluginRuntimeLoadingResult.empty(),
            activated_manifest_digests=(activation,),
        )
        self.selection = subject._ProviderSelection(
            state="ready",
            provider=SpatialSemanticNeighborhoodProvider(
                provider_id=SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_DEFAULT_PROVIDER_ID,
                provider_plugin_id="ai.branespace.spatial.local_lexical",
                capability_name="spatial.semantic_neighborhood.rank",
            ),
            runtime_snapshot=runtime,
            runtime_route=object(),
        )
        self.requests: list[SpatialSemanticNeighborhoodRankV2Request] = []
        self._candidate_records = candidate_records
        super().__init__(
            storage_provider=ProjectionOnlyStorage(
                {_id(1), *(r.session_id for r in candidate_records)}
            ),
            app_home=Path("/tmp/spatial-message-v2-service-test"),
            plugin_source_roots=(),
            runtime_loading_result=runtime,
            page_cursor_store=(
                page_cursor_store
                or SpatialSemanticPageCursorStore(
                    key=b"k" * 32,
                    ttl_seconds=60,
                )
            ),
            clock=(clock or subject.time.monotonic),  # type: ignore[arg-type]
            query_deadline_seconds=query_deadline_seconds,
            focus_page_reader=focus_page_reader,  # type: ignore[arg-type]
            corpus_revision_reader=corpus_revision_reader,  # type: ignore[arg-type]
        )

        self._provider = _Provider(self.selection, self.requests, self._clock)


class _Provider(subject.SpatialMessageRankProvider):
    def __init__(self, selection, requests, clock) -> None:
        self.selection = selection
        self.requests = requests
        self._clock = clock

    def select(self, command_origin: str) -> subject._ProviderSelection:
        del command_origin
        return self.selection

    def is_current(
        self,
        selection: subject._ProviderSelection,
    ) -> bool:
        return selection is self.selection

    def invoke(
        self,
        *,
        selection: subject._ProviderSelection,
        command_origin: str,
        request: SpatialSemanticNeighborhoodRankV2Request,
        deadline: float,
    ) -> SpatialSemanticNeighborhoodRankV2Response:
        del selection, command_origin, deadline
        self.requests.append(request)
        provider_snapshot_id = _id(90)
        common = {
            "schema_id": SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_RESPONSE_SCHEMA_ID,
            "schema_version": SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_SCHEMA_VERSION,
            "operation": request.operation,
            "snapshot_id": request.payload["snapshot_id"],
            "provider_snapshot_id": provider_snapshot_id,
        }
        if request.operation == "open":
            payload = {**common, "snapshot_generation": 0}
        elif request.operation == "append_focus":
            payload = {
                **common,
                "snapshot_generation": request.payload["ordinal"],
                "ordinal": request.payload["ordinal"],
                "batch_digest": request.payload["batch_digest"],
                "final": request.payload["final"],
            }
        elif request.operation == "rank":
            source_id = _id(22)
            payload = {
                **common,
                "snapshot_generation": request.payload["snapshot_generation"],
                "complete": True,
                "neighbors": [
                    {
                        "rank": rank,
                        "source_message_id": source_id,
                        "target_session_id": item["session_id"],
                        "target_message_id": item["message_id"],
                        "score_micros": 900_000 - rank,
                    }
                    for rank, item in enumerate(request.candidate_items, start=1)
                ],
            }
        else:
            payload = {
                **common,
                "snapshot_generation": request.payload["snapshot_generation"],
                "closed": True,
            }
        return SpatialSemanticNeighborhoodRankV2Response(payload)


class _RecordingCursorStore(SpatialSemanticPageCursorStore):
    __slots__ = ("retain_calls",)

    def __init__(self) -> None:
        super().__init__(key=b"r" * 32, ttl_seconds=60)
        self.retain_calls = 0

    def retain(self, *args: object, **kwargs: object) -> str | None:
        self.retain_calls += 1
        return super().retain(*args, **kwargs)  # type: ignore[arg-type]


def _materialize(
    *,
    access: object,
    records: tuple[SpatialSemanticCandidateRecord, ...],
    is_focus: bool,
    maximum_items: int,
    maximum_text_bytes: int,
) -> tuple[tuple[subject._MaterializedMessage, ...], bool]:
    del access, maximum_items, maximum_text_bytes
    items = tuple(
        item
        for record in records
        for item in (
            subject._MaterializedMessage(
                message_id=record.submitted_message_id,
                session_id=record.session_id,
                turn_id=record.turn_id,
                role="user",
                text=f"user {record.turn_id}",
                created_at=record.submitted_at,
                event_sequence=record.accepted_event_sequence,
                session_title=record.session_title,
                is_focus=is_focus,
            ),
            subject._MaterializedMessage(
                message_id=record.output_message_id,
                session_id=record.session_id,
                turn_id=record.turn_id,
                role="assistant",
                text=f"assistant {record.turn_id}",
                created_at=record.output_at,
                event_sequence=record.completed_event_sequence,
                session_title=record.session_title,
                is_focus=is_focus,
            ),
        )
    )
    return items, not is_focus


def _record(base: int, *, session_id: str) -> SpatialSemanticCandidateRecord:
    return SpatialSemanticCandidateRecord(
        session_id=session_id,
        session_title=f"Session {base}",
        session_updated_at="2026-08-31T00:00:00.000Z",
        turn_id=_id(base),
        submitted_message_id=_id(base + 1),
        submitted_content_object_id="a" * 64,
        output_message_id=_id(base + 2),
        output_content_object_id="b" * 64,
        submitted_at="2026-08-31T00:00:00.000Z",
        output_at="2026-08-31T00:00:01.000Z",
        accepted_event_sequence=base,
        completed_event_sequence=base + 1,
    )


def _focus_page(
    *,
    focus_session_id: str,
    focus_turn_id: str | None,
    records: tuple[SpatialSemanticCandidateRecord, ...],
    next_cursor: SpatialSemanticFocusPageCursor | None = None,
) -> SpatialSemanticFocusPage:
    return SpatialSemanticFocusPage(
        focus_session_id=focus_session_id,
        focus_turn_id=focus_turn_id,
        corpus_revision=7,
        focus_archived=False,
        focus_title="Focus",
        records=records,
        next_cursor=next_cursor,
    )


def _id(value: int) -> str:
    return str(uuid.UUID(int=value))


if __name__ == "__main__":
    unittest.main()
