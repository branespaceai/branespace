from __future__ import annotations

import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from branespace.app.services.extensions.domain_records import ActivatedDomainRecordType
from branespace.app.services.extensions.domain_records.dtos import (
    DomainRecordSemanticRow,
    DomainRecordSemanticSnapshot,
)
from branespace.app.services.governance.capabilities.invocation_preflights import (
    CapabilityInvocationPreflightInspectionResult,
)
from branespace.app.services.governance.capabilities.invocations.dtos import (
    CapabilityProviderInvocationResult,
)
from branespace.app.services.relevance.record_neighborhoods import (
    SpatialSemanticRecordNeighborhoodConflict,
    SpatialSemanticRecordNeighborhoodUnavailable,
    SpatialSemanticRecordNeighborhoodV2CursorExpired,
    SpatialSemanticRecordNeighborhoodV2CursorStale,
    SpatialSemanticRecordNeighborhoodV2Query,
    SpatialSemanticRecordNeighborhoodV2Service,
)
from branespace.app.services.relevance.record_neighborhoods import queries_v2 as subject
from branespace.app.services.relevance.spatial_neighborhoods.pagination import (
    SpatialSemanticPageCursorStore,
)
from branespace.bootstrap.adapters.object_store.local.store import LocalObjectStore
from branespace.data_layer.sqlite.relevance.spatial_neighborhoods import (
    SpatialSemanticCandidateRecord,
    SpatialSemanticFocusPage,
    SpatialSemanticFocusPageCursor,
)
from branespace.kernel.domain.governance.commands import LOCAL_HTTP_COMMAND_ORIGIN
from branespace.kernel.domain.spatial.semantic_record_neighborhood_rank_v2 import (
    SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_CALLER_PLUGIN_ID,
    SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_CAPABILITY_NAME,
    SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_DEFAULT_PROVIDER_ID,
    SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_RESPONSE_SCHEMA_ID,
)
from branespace.kernel.domain.substrate.message_content import (
    message_content_bytes_from_text,
)
from tests.integration.spatial.record_neighborhood_fixtures import (
    _DECLARING_PLUGIN_ID,
    _RECORD_TYPE_ID,
    _activated_declaration,
    _id,
    _provider_result,
    _provider_runtime,
    _rank_preflight,
    _record_id,
)
from tests.support.conversations.fixtures import ProjectionOnlyStorage

_PROVIDER_PLUGIN_ID = SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_CALLER_PLUGIN_ID
_RECORD_WATERMARK = "sha256:" + "3" * 64
_PROVIDER_IDENTITY, _RUNTIME = _provider_runtime(_PROVIDER_PLUGIN_ID)


class SpatialSemanticRecordNeighborhoodPageTests(unittest.TestCase):
    def test_streams_all_focus_and_pages_provider_authored_record_rank(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            pages = _focus_pages(home)
            declaration = _activated_declaration()
            record_snapshot = _record_snapshot(declaration, truncated=True)
            observed: list[dict[str, object]] = []
            service = _service(
                home=home,
                pages=pages,
                declaration=declaration,
                record_snapshot_reader=lambda **_: record_snapshot,
                provider_invoker=_provider(observed),
            )

            first = service.paged_query(_query(page_size=2))
            second = service.paged_query(_query(page_size=None, cursor=first.next_cursor))

        self.assertEqual(first.state, "ready")
        self.assertEqual([edge.rank for edge in first.edges], [1, 2])
        self.assertEqual(
            [record.record_id for record in first.records],
            [_record_id(32), _record_id(30)],
        )
        self.assertEqual([edge.score for edge in first.edges], [0.1, 0.9])
        self.assertTrue(first.candidate_snapshot_truncated)
        self.assertIsNotNone(first.next_cursor)
        self.assertEqual([edge.rank for edge in second.edges], [3])
        self.assertEqual(second.records[0].record_id, _record_id(31))
        self.assertTrue(second.candidate_snapshot_truncated)
        self.assertIsNone(second.next_cursor)
        append_payloads = [item for item in observed if item["operation"] == "append_focus"]
        self.assertEqual([len(item["focus_items"]) for item in append_payloads], [16, 2])
        self.assertEqual([item["final"] for item in append_payloads], [False, True])
        self.assertEqual(
            {
                focus["source_message_id"]
                for payload in append_payloads
                for focus in payload["focus_items"]
            },
            {_id(value) for value in range(100, 118)},
        )

    def test_deadline_fences_repeated_unsupported_focus_page_reads_and_materialization(
        self,
    ) -> None:
        for timeout_phase in ("read", "materialize"):
            with (
                self.subTest(timeout_phase=timeout_phase),
                tempfile.TemporaryDirectory() as directory,
            ):
                home = Path(directory)
                pages = _focus_pages(home)
                declaration = _activated_declaration()
                observed: list[dict[str, object]] = []
                timeline = {"now": 0.0}
                cursor_store = _RecordingCursorStore()

                def clock(*, timeline: dict[str, float] = timeline) -> float:
                    return timeline["now"]

                def read_focus(
                    *,
                    timeout_phase: str = timeout_phase,
                    timeline: dict[str, float] = timeline,
                    pages: tuple[SpatialSemanticFocusPage, ...] = pages,
                    **kwargs: object,
                ) -> SpatialSemanticFocusPage:
                    if timeout_phase == "read":
                        timeline["now"] += 0.6
                    return pages[0] if kwargs["cursor"] is None else pages[1]

                def materialize_unsupported(
                    _app_home: Path,
                    _records: tuple[SpatialSemanticCandidateRecord, ...],
                    *,
                    timeout_phase: str = timeout_phase,
                    timeline: dict[str, float] = timeline,
                ) -> tuple[object, ...]:
                    if timeout_phase == "materialize":
                        timeline["now"] += 0.6
                    return ()

                service = _service(
                    home=home,
                    pages=pages,
                    declaration=declaration,
                    record_snapshot_reader=lambda declaration=declaration, **_: _record_snapshot(
                        declaration
                    ),
                    provider_invoker=_provider(observed),
                    page_cursor_store=cursor_store,
                    focus_page_reader=read_focus,
                    clock=clock,
                    query_deadline_seconds=1.0,
                )

                with (
                    patch.object(subject, "_materialize_focus_page", materialize_unsupported),
                    self.assertRaisesRegex(
                        SpatialSemanticRecordNeighborhoodUnavailable,
                        "exceeded its bounded deadline",
                    ),
                ):
                    service.paged_query(_query())

                self.assertEqual([item["operation"] for item in observed], ["open"])
                self.assertEqual(cursor_store.retain_calls, 0)

    def test_cursor_is_bound_to_verified_caller_coordinate(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            declaration = _activated_declaration()
            service = _service(
                home=home,
                pages=_focus_pages(home),
                declaration=declaration,
                record_snapshot_reader=lambda **_: _record_snapshot(declaration),
                provider_invoker=_provider([]),
            )
            first = service.paged_query(_query(page_size=1))

            with self.assertRaises(SpatialSemanticRecordNeighborhoodConflict):
                service.paged_query(
                    _query(
                        caller_coordinate="authority:two", page_size=None, cursor=first.next_cursor
                    )
                )

    def test_record_authority_watermark_change_makes_cursor_stale(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            declaration = _activated_declaration()
            original = _record_snapshot(declaration)
            current = original

            def read_records(**_: object) -> DomainRecordSemanticSnapshot:
                return current

            service = _service(
                home=home,
                pages=_focus_pages(home),
                declaration=declaration,
                record_snapshot_reader=read_records,
                provider_invoker=_provider([]),
            )
            first = service.paged_query(_query(page_size=1))
            current = replace(
                original,
                corpus_watermark="sha256:" + "4" * 64,
            )

            with self.assertRaises(SpatialSemanticRecordNeighborhoodV2CursorStale):
                service.paged_query(_query(page_size=None, cursor=first.next_cursor))

    def test_evicted_process_local_snapshot_reports_expired_cursor(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            declaration = _activated_declaration()
            now = 0.0
            store = SpatialSemanticPageCursorStore(
                key=b"e" * 32,
                ttl_seconds=1,
                clock=lambda: now,
            )
            service = _service(
                home=home,
                pages=_focus_pages(home),
                declaration=declaration,
                record_snapshot_reader=lambda **_: _record_snapshot(declaration),
                provider_invoker=_provider([]),
                page_cursor_store=store,
            )
            first = service.paged_query(_query(page_size=1))
            now = 2.0

            with self.assertRaises(SpatialSemanticRecordNeighborhoodV2CursorExpired):
                service.paged_query(_query(page_size=None, cursor=first.next_cursor))

    def test_provider_source_outside_complete_focus_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            declaration = _activated_declaration()
            service = _service(
                home=home,
                pages=_focus_pages(home),
                declaration=declaration,
                record_snapshot_reader=lambda **_: _record_snapshot(declaration),
                provider_invoker=_provider([], source_message_id=_id(999)),
            )

            with self.assertRaises(SpatialSemanticRecordNeighborhoodUnavailable):
                service.paged_query(_query())

    def test_focus_reader_cannot_inject_foreign_oversized_or_reordered_records(self) -> None:
        for defect in ("foreign_session", "oversized", "reordered", "wrong_exact_turn"):
            with self.subTest(defect=defect), tempfile.TemporaryDirectory() as directory:
                home = Path(directory)
                declaration = _activated_declaration()
                original = _focus_pages(home)
                first = original[0]
                focus_turn_id = None
                if defect == "foreign_session":
                    records = (
                        replace(first.records[0], session_id=_id(2)),
                        *first.records[1:],
                    )
                    first = replace(first, records=records)
                elif defect == "oversized":
                    first = replace(first, records=(*first.records, original[1].records[0]))
                elif defect == "reordered":
                    first = replace(
                        first,
                        records=(first.records[1], first.records[0], *first.records[2:]),
                    )
                else:
                    focus_turn_id = _id(10)
                    first = replace(
                        first,
                        focus_turn_id=focus_turn_id,
                        records=(first.records[1],),
                        next_cursor=None,
                    )
                service = _service(
                    home=home,
                    pages=(first, original[1]),
                    declaration=declaration,
                    record_snapshot_reader=lambda declaration=declaration, **_: _record_snapshot(
                        declaration
                    ),
                    provider_invoker=_provider([]),
                )

                with self.assertRaises(SpatialSemanticRecordNeighborhoodUnavailable):
                    service.paged_query(
                        SpatialSemanticRecordNeighborhoodV2Query(
                            focus_session_id=_id(1),
                            focus_turn_id=focus_turn_id,
                            command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                            caller_coordinate="authority:one",
                        )
                    )

    def test_response_envelope_must_match_exact_provider_and_capability(self) -> None:
        for envelope_overrides in (
            {"envelope_provider_id": "example.wrong.provider"},
            {"envelope_capability_name": "example.wrong.capability"},
        ):
            with (
                self.subTest(**envelope_overrides),
                tempfile.TemporaryDirectory() as directory,
            ):
                home = Path(directory)
                declaration = _activated_declaration()
                service = _service(
                    home=home,
                    pages=_focus_pages(home),
                    declaration=declaration,
                    record_snapshot_reader=lambda declaration=declaration, **_: _record_snapshot(
                        declaration
                    ),
                    provider_invoker=_provider([], **envelope_overrides),
                )

                with self.assertRaises(SpatialSemanticRecordNeighborhoodUnavailable):
                    service.paged_query(_query())


def _query(
    *, caller_coordinate: str = "authority:one", **paging
) -> SpatialSemanticRecordNeighborhoodV2Query:
    return SpatialSemanticRecordNeighborhoodV2Query(
        focus_session_id=_id(1),
        command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
        caller_coordinate=caller_coordinate,
        **paging,
    )


def _service(
    *,
    home: Path,
    pages: tuple[SpatialSemanticFocusPage, SpatialSemanticFocusPage],
    declaration: ActivatedDomainRecordType,
    record_snapshot_reader,
    provider_invoker,
    page_cursor_store: SpatialSemanticPageCursorStore | None = None,
    focus_page_reader: object | None = None,
    clock: object | None = None,
    query_deadline_seconds: float = subject.DEFAULT_SPATIAL_RECORD_V2_QUERY_DEADLINE_SECONDS,
) -> SpatialSemanticRecordNeighborhoodV2Service:
    def read_focus(**kwargs: object) -> SpatialSemanticFocusPage:
        return pages[0] if kwargs["cursor"] is None else pages[1]

    return SpatialSemanticRecordNeighborhoodV2Service(
        storage_provider=ProjectionOnlyStorage(
            (_id(1),),
            home=home,
            records=(*pages[0].records, *pages[1].records),
        ),
        app_home=home,
        plugin_source_roots=(),
        runtime_loading_result=_RUNTIME,
        provider_invoker=provider_invoker,
        provider_preflight_inspector=_preflight,
        provider_runtime_route_sealer=lambda **kwargs: kwargs["runtime_snapshot"],
        provider_runtime_route_revalidator=lambda **_: None,
        provider_durable_lifecycle_inspector=lambda **_: _PROVIDER_IDENTITY,
        page_cursor_store=(page_cursor_store or SpatialSemanticPageCursorStore(key=b"p" * 32)),
        corpus_revision_reader=lambda **_: 500,
        focus_page_reader=(focus_page_reader or read_focus),  # type: ignore[arg-type]
        clock=(clock or subject.time.monotonic),  # type: ignore[arg-type]
        query_deadline_seconds=query_deadline_seconds,
        record_snapshot_reader=record_snapshot_reader,
        activated_record_catalog_reader=lambda **_: (declaration,),
    )


class _RecordingCursorStore(SpatialSemanticPageCursorStore):
    __slots__ = ("retain_calls",)

    def __init__(self) -> None:
        super().__init__(key=b"r" * 32)
        self.retain_calls = 0

    def retain(self, *args: object, **kwargs: object) -> str | None:
        self.retain_calls += 1
        return super().retain(*args, **kwargs)  # type: ignore[arg-type]


def _focus_pages(
    home: Path,
) -> tuple[SpatialSemanticFocusPage, SpatialSemanticFocusPage]:
    (home / "objects").mkdir(mode=0o700)
    objects = LocalObjectStore(root=home / "objects")
    records: list[SpatialSemanticCandidateRecord] = []
    for turn_index in range(9):
        message_index = 100 + turn_index * 2
        submitted = objects.put(message_content_bytes_from_text(f"focus user topic {turn_index}"))
        output = objects.put(message_content_bytes_from_text(f"focus assistant topic {turn_index}"))
        records.append(
            SpatialSemanticCandidateRecord(
                session_id=_id(1),
                session_title="Whole focus",
                session_updated_at="2026-08-31T10:00:00Z",
                turn_id=_id(10 + turn_index),
                submitted_message_id=_id(message_index),
                submitted_content_object_id=submitted.object_id.value,
                output_message_id=_id(message_index + 1),
                output_content_object_id=output.object_id.value,
                submitted_at="2026-08-31T09:59:00Z",
                output_at="2026-08-31T10:00:00Z",
                accepted_event_sequence=100 + turn_index * 2,
                completed_event_sequence=101 + turn_index * 2,
            )
        )
    ordered_records = tuple(reversed(records))
    cursor = SpatialSemanticFocusPageCursor(
        _focus_session_id=_id(1),
        _focus_turn_id=None,
        _corpus_revision=500,
        _accepted_event_sequence=ordered_records[7].accepted_event_sequence,
        _turn_id=ordered_records[7].turn_id,
    )

    def page(records, next_cursor):
        return SpatialSemanticFocusPage(
            focus_session_id=_id(1),
            focus_turn_id=None,
            corpus_revision=500,
            focus_archived=False,
            focus_title="Whole focus",
            records=records,
            next_cursor=next_cursor,
        )

    return page(ordered_records[:8], cursor), page(ordered_records[8:], None)


def _record_snapshot(
    declaration: ActivatedDomainRecordType,
    *,
    truncated: bool = False,
) -> DomainRecordSemanticSnapshot:
    return DomainRecordSemanticSnapshot(
        corpus_revision=7,
        latest_event_sequence=44,
        corpus_watermark=_RECORD_WATERMARK,
        truncated=truncated,
        rows=tuple(
            DomainRecordSemanticRow(
                declaring_plugin_id=_DECLARING_PLUGIN_ID,
                record_type_id=_RECORD_TYPE_ID,
                declaration_digest=declaration.declaration_digest,
                record_id=_record_id(value),
                revision=4,
                current_version_brane_id=_id(1_000 + value),
                content_object_id="a" * 64,
                label=f"Neutral record {value}",
                summary=f"Generic semantic projection {value}",
                semantic_text=f"Neutral record generic semantic projection {value}",
                created_event_sequence=40 + value,
                changed_event_sequence=41 + value,
                changed_at="2026-08-31T09:00:00Z",
            )
            for value in (30, 31, 32)
        ),
    )


def _preflight(**kwargs: object) -> CapabilityInvocationPreflightInspectionResult:
    return _rank_preflight(
        kwargs,
        plugin_id=_PROVIDER_PLUGIN_ID,
        capability_name=SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_CAPABILITY_NAME,
        provider_id=SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_DEFAULT_PROVIDER_ID,
        runtime=_RUNTIME,
    )


def _provider(
    observed: list[dict[str, object]],
    *,
    source_message_id: str | None = None,
    envelope_provider_id: str | None = None,
    envelope_capability_name: str | None = None,
):
    resolved_source_message_id = source_message_id or _id(116)

    def invoke(**kwargs: object) -> CapabilityProviderInvocationResult:
        payload = dict(kwargs["payload"])
        observed.append(payload)
        operation = payload["operation"]
        base = {
            "schema_id": (SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_RESPONSE_SCHEMA_ID),
            "schema_version": 2,
            "operation": operation,
            "snapshot_id": payload["snapshot_id"],
            "provider_snapshot_id": "provider-snapshot",
            "snapshot_generation": 0,
        }
        if operation == "append_focus":
            base.update(
                {
                    "snapshot_generation": payload["ordinal"],
                    "ordinal": payload["ordinal"],
                    "batch_digest": payload["batch_digest"],
                    "final": payload["final"],
                }
            )
        elif operation == "rank":
            base.update(
                {
                    "snapshot_generation": payload["snapshot_generation"],
                    "complete": True,
                    "neighbors": [
                        {
                            "rank": rank,
                            "source_message_id": (
                                resolved_source_message_id if rank == 1 else _id(100 + rank - 2)
                            ),
                            "target_record_type_id": _RECORD_TYPE_ID,
                            "target_record_id": _record_id(record_value),
                            "target_revision": 4,
                            "score_micros": score,
                        }
                        for rank, record_value, score in (
                            (1, 32, 100_000),
                            (2, 30, 900_000),
                            (3, 31, 500_000),
                        )
                    ],
                }
            )
        elif operation == "close":
            base.update(
                {
                    "snapshot_generation": payload["snapshot_generation"],
                    "closed": True,
                }
            )
        return _provider_result(
            kwargs,
            command_name="branespace semantic-record page query",
            response_envelope=SimpleNamespace(
                provider_id=(
                    envelope_provider_id
                    or SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_DEFAULT_PROVIDER_ID
                ),
                provider_plugin_id=_PROVIDER_PLUGIN_ID,
                capability_name=(
                    envelope_capability_name
                    or SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_CAPABILITY_NAME
                ),
                data=base,
            ),
        )

    return invoke


if __name__ == "__main__":
    unittest.main()
