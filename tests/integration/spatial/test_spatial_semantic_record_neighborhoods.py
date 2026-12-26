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
from branespace.app.services.extensions.runtime import mount_plugin_runtime
from branespace.app.services.governance.capabilities.invocation_preflights import (
    CapabilityInvocationPreflightInspectionResult,
)
from branespace.app.services.governance.capabilities.invocations.dtos import (
    CapabilityProviderInvocationResult,
)
from branespace.app.services.relevance.record_neighborhoods import (
    SpatialSemanticRecordNeighborhoodQuery,
    SpatialSemanticRecordNeighborhoodService,
)
from branespace.bootstrap.adapters.object_store.local.store import LocalObjectStore
from branespace.data_layer.sqlite.relevance.spatial_neighborhoods import (
    SpatialSemanticCandidateRecord,
    SpatialSemanticCandidateSnapshot,
)
from branespace.kernel.domain.governance.commands import LOCAL_HTTP_COMMAND_ORIGIN
from branespace.kernel.domain.spatial.semantic_record_neighborhood_rank import (
    SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_CAPABILITY_NAME,
    SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_DEFAULT_PROVIDER_ID,
    SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_RESPONSE_SCHEMA_ID,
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

_PROVIDER_PLUGIN_ID = "ai.branespace.spatial.local_lexical"
_CORPUS_WATERMARK = "sha256:" + "3" * 64
_PROVIDER_IDENTITY, _RUNTIME = _provider_runtime(_PROVIDER_PLUGIN_ID)


class SpatialSemanticRecordNeighborhoodTests(unittest.TestCase):
    def test_default_reader_uses_the_authority_aware_snapshot_service(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            focus = _focus_snapshot(home)
            declaration = _activated_declaration()
            record_snapshot = _record_snapshot(declaration)
            vault = SimpleNamespace()
            mounted_runtime = mount_plugin_runtime(
                home=home,
                loading_result=_RUNTIME,
                source_roots=(),
            )
            with patch(
                "branespace.app.services.relevance.record_neighborhoods.queries."
                "read_domain_record_semantic_authority_snapshot",
                return_value=record_snapshot,
            ) as reader:
                service = SpatialSemanticRecordNeighborhoodService(
                    storage_provider=ProjectionOnlyStorage(
                        (_id(1),),
                        home=home,
                        records=focus.focus_records,
                    ),
                    app_home=home,
                    plugin_source_roots=(),
                    runtime_loading_result=mounted_runtime,
                    secret_vault=vault,
                    focus_snapshot_reader=lambda **_: focus,
                    activated_record_catalog_reader=lambda **_: (declaration,),
                    provider_preflight_inspector=_preflight,
                    provider_invoker=_provider([]),
                    provider_runtime_route_sealer=lambda **kwargs: kwargs["runtime_snapshot"],
                    provider_runtime_route_revalidator=lambda **_: None,
                    provider_durable_lifecycle_inspector=lambda **_: _PROVIDER_IDENTITY,
                )

                result = service.query(
                    SpatialSemanticRecordNeighborhoodQuery(
                        focus_session_id=_id(1),
                        command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                    )
                )

        self.assertEqual(result.state, "ready")
        self.assertEqual(reader.call_count, 3)
        for call in reader.call_args_list:
            self.assertIs(call.kwargs["mounted_runtime"], mounted_runtime)
            self.assertIs(call.kwargs["vault"], vault)

    def test_returns_only_typed_current_record_projection(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            focus = _focus_snapshot(home)
            declaration = _activated_declaration()
            record_snapshot = _record_snapshot(declaration)
            observed: list[object] = []

            service = _service(
                home=home,
                focus=focus,
                declaration=declaration,
                record_snapshot_reader=lambda **_: record_snapshot,
                provider_invoker=_provider(observed),
            )
            result = service.query(
                SpatialSemanticRecordNeighborhoodQuery(
                    focus_session_id=_id(1),
                    command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                )
            )

        self.assertEqual(result.state, "ready")
        self.assertEqual(result.conversation_watermark, 12)
        self.assertEqual(result.domain_record_corpus_watermark, _CORPUS_WATERMARK)
        self.assertEqual(
            result.records[0].record_type_id,
            _RECORD_TYPE_ID,
        )
        self.assertEqual(result.records[0].record_id, _record_id(30))
        self.assertEqual(result.records[0].revision, 4)
        self.assertEqual(result.records[0].label, "Energy programme")
        self.assertEqual(result.edges[0].source_brane_id, _id(10))
        self.assertEqual(result.edges[0].target_revision, 4)
        payload = observed[0]
        self.assertEqual(
            set(payload),
            {
                "schema_id",
                "schema_version",
                "focus_session_id",
                "max_neighbors",
                "focus_items",
                "record_items",
            },
        )
        self.assertEqual(
            set(payload["record_items"][0]),
            {"record_type_id", "record_id", "revision", "text"},
        )
        self.assertNotIn("declaration_digest", str(payload))
        self.assertNotIn("content_object_id", str(payload))

    def test_record_revision_change_during_ranking_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            focus = _focus_snapshot(home)
            declaration = _activated_declaration()
            original = _record_snapshot(declaration)
            changed = replace(
                original,
                corpus_revision=4,
                rows=(replace(original.rows[0], revision=5),),
            )
            calls = 0

            def read_records(**_: object) -> DomainRecordSemanticSnapshot:
                nonlocal calls
                calls += 1
                return original if calls < 3 else changed

            result = _service(
                home=home,
                focus=focus,
                declaration=declaration,
                record_snapshot_reader=read_records,
                provider_invoker=_provider([]),
            ).query(
                SpatialSemanticRecordNeighborhoodQuery(
                    focus_session_id=_id(1),
                    command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                )
            )

        self.assertEqual(result.state, "unavailable")
        self.assertEqual(result.reason_code, "canonical_input_drifted")
        self.assertEqual(result.records, ())
        self.assertEqual(result.edges, ())

    def test_record_declaration_deactivation_during_ranking_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            focus = _focus_snapshot(home)
            declaration = _activated_declaration()
            record_snapshot = _record_snapshot(declaration)
            catalog_reads = 0

            def read_catalog(**_: object) -> tuple[ActivatedDomainRecordType, ...]:
                nonlocal catalog_reads
                catalog_reads += 1
                return (declaration,) if catalog_reads < 3 else ()

            result = _service(
                home=home,
                focus=focus,
                declaration=declaration,
                record_snapshot_reader=lambda **_: record_snapshot,
                activated_record_catalog_reader=read_catalog,
                provider_invoker=_provider([]),
            ).query(
                SpatialSemanticRecordNeighborhoodQuery(
                    focus_session_id=_id(1),
                    command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                )
            )

        self.assertEqual(result.state, "unavailable")
        self.assertEqual(result.reason_code, "canonical_input_drifted")
        self.assertEqual(result.records, ())
        self.assertEqual(result.edges, ())


def _service(
    *,
    home: Path,
    focus: SpatialSemanticCandidateSnapshot,
    declaration: ActivatedDomainRecordType,
    record_snapshot_reader,
    provider_invoker,
    activated_record_catalog_reader=None,
) -> SpatialSemanticRecordNeighborhoodService:
    return SpatialSemanticRecordNeighborhoodService(
        storage_provider=ProjectionOnlyStorage(
            (_id(1),),
            home=home,
            records=focus.focus_records,
        ),
        app_home=home,
        plugin_source_roots=(),
        runtime_loading_result=_RUNTIME,
        focus_snapshot_reader=lambda **_: focus,
        record_snapshot_reader=record_snapshot_reader,
        activated_record_catalog_reader=(
            activated_record_catalog_reader or (lambda **_: (declaration,))
        ),
        provider_preflight_inspector=_preflight,
        provider_invoker=provider_invoker,
        provider_runtime_route_sealer=lambda **kwargs: kwargs["runtime_snapshot"],
        provider_runtime_route_revalidator=lambda **_: None,
        provider_durable_lifecycle_inspector=lambda **_: _PROVIDER_IDENTITY,
    )


def _focus_snapshot(home: Path) -> SpatialSemanticCandidateSnapshot:
    (home / "objects").mkdir(mode=0o700)
    objects = LocalObjectStore(root=home / "objects")
    submitted = objects.put(message_content_bytes_from_text("energy research"))
    output = objects.put(message_content_bytes_from_text("research summary"))
    return SpatialSemanticCandidateSnapshot(
        focus_archived=False,
        focus_title="Neutral research",
        focus_records=(
            SpatialSemanticCandidateRecord(
                session_id=_id(1),
                session_title="Neutral research",
                session_updated_at="2026-08-29T10:00:00Z",
                turn_id=_id(2),
                submitted_message_id=_id(10),
                submitted_content_object_id=submitted.object_id.value,
                output_message_id=_id(11),
                output_content_object_id=output.object_id.value,
                submitted_at="2026-08-29T09:59:00Z",
                output_at="2026-08-29T10:00:00Z",
                accepted_event_sequence=11,
                completed_event_sequence=12,
            ),
        ),
        candidate_records=(),
    )


def _record_snapshot(
    declaration: ActivatedDomainRecordType,
) -> DomainRecordSemanticSnapshot:
    return DomainRecordSemanticSnapshot(
        corpus_revision=3,
        latest_event_sequence=22,
        corpus_watermark=_CORPUS_WATERMARK,
        rows=(
            DomainRecordSemanticRow(
                declaring_plugin_id=_DECLARING_PLUGIN_ID,
                record_type_id=_RECORD_TYPE_ID,
                declaration_digest=declaration.declaration_digest,
                record_id=_record_id(30),
                revision=4,
                current_version_brane_id=_id(31),
                content_object_id="a" * 64,
                label="Energy programme",
                summary="Renewable energy research",
                semantic_text="Energy programme Renewable energy research",
                created_event_sequence=19,
                changed_event_sequence=22,
                changed_at="2026-08-29T09:00:00Z",
            ),
        ),
    )


def _preflight(**kwargs: object) -> CapabilityInvocationPreflightInspectionResult:
    return _rank_preflight(
        kwargs,
        plugin_id=_PROVIDER_PLUGIN_ID,
        capability_name=SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_CAPABILITY_NAME,
        provider_id=SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_DEFAULT_PROVIDER_ID,
        runtime=_RUNTIME,
    )


def _provider(observed: list[object]):
    def invoke(**kwargs: object) -> CapabilityProviderInvocationResult:
        observed.append(kwargs["payload"])
        return _provider_result(
            kwargs,
            command_name="branespace spatial semantic-record query",
            response_envelope=SimpleNamespace(
                provider_plugin_id=_PROVIDER_PLUGIN_ID,
                data={
                    "schema_id": (SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_RESPONSE_SCHEMA_ID),
                    "schema_version": 1,
                    "neighbors": [
                        {
                            "source_message_id": _id(10),
                            "target_record_type_id": _RECORD_TYPE_ID,
                            "target_record_id": _record_id(30),
                            "target_revision": 4,
                            "score_micros": 750_000,
                        }
                    ],
                },
            ),
        )

    return invoke


if __name__ == "__main__":
    unittest.main()
