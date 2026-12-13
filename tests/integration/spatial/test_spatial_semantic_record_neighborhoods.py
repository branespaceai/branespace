from __future__ import annotations

import tempfile
import unittest
import uuid
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from branespace.app.services.extensions.domain_records import ActivatedDomainRecordType
from branespace.app.services.extensions.domain_records.dtos import (
    DomainRecordSemanticRow,
    DomainRecordSemanticSnapshot,
)
from branespace.app.services.extensions.runtime import (
    PluginRuntimeLoadingResult,
    mount_plugin_runtime,
)
from branespace.app.services.extensions.runtime.loading.dtos import ActivatedPluginManifestDigest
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
from branespace.kernel.domain.extensions.domain_records import (
    DomainRecordDisplayDeclaration,
    DomainRecordTypeDeclaration,
    domain_record_declaration_digest,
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
from tests.support.conversations.fixtures import ProjectionOnlyStorage

_PLUGIN_ID = "example.neutral_records"
_PROVIDER_PLUGIN_ID = "ai.branespace.spatial.local_lexical"
_RECORD_TYPE_ID = "example.neutral_record.v1"
_CORPUS_WATERMARK = "sha256:" + "3" * 64
_PROVIDER_IDENTITY = ActivatedPluginManifestDigest(
    plugin_id=_PROVIDER_PLUGIN_ID,
    manifest_digest="sha256:" + "1" * 64,
    runtime_artifact_revision="sha256:" + "2" * 64,
)
_RUNTIME = replace(
    PluginRuntimeLoadingResult.empty(),
    activated_manifest_digests=(_PROVIDER_IDENTITY,),
)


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


def _activated_declaration() -> ActivatedDomainRecordType:
    declaration = DomainRecordTypeDeclaration(
        record_type_id=_RECORD_TYPE_ID,
        stable_brane_type="example.neutral_record",
        version_brane_type="example.neutral_record_version",
        has_version_relation_type="example.neutral_record.has_version",
        version_content_relation_type="example.neutral_record.has_content",
        created_event_type="example.neutral_record.created",
        replaced_event_type="example.neutral_record.replaced",
        tombstoned_event_type="example.neutral_record.tombstoned",
        record_schema_id="example.neutral_record.schema.v1",
        record_schema={
            "type": "object",
            "properties": {
                "label": {"type": "string", "minLength": 1, "maxLength": 160},
                "summary": {"type": "string", "maxLength": 512},
            },
            "required": ["label", "summary"],
            "additionalProperties": False,
        },
        display=DomainRecordDisplayDeclaration(
            label_field="/label",
            summary_fields=("/summary",),
        ),
        semantic_fields=("/label", "/summary"),
    )
    return ActivatedDomainRecordType(
        declaring_plugin_id=_PLUGIN_ID,
        declaration_digest=domain_record_declaration_digest(_PLUGIN_ID, declaration),
        declaration=declaration,
        presentations=(),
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
                declaring_plugin_id=_PLUGIN_ID,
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
    return CapabilityInvocationPreflightInspectionResult(
        app_home=Path(str(kwargs["home"])),
        command_name="kernel.capability_invocations.invoke",
        command_origin=str(kwargs["command_origin"]),
        command_allowed=True,
        command_reason="command origin allowed.",
        caller_plugin_id=_PROVIDER_PLUGIN_ID,
        capability_name=SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_CAPABILITY_NAME,
        requested_provider_id=SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_DEFAULT_PROVIDER_ID,
        preflight_state="ready",
        preflight_reason="provider route is ready.",
        admission_state="ready",
        admission_reason="provider route is ready.",
        database_error=None,
        grant_read_error=None,
        runtime_lifecycle_error=None,
        runtime_activation_error=None,
        runtime_failed_import_count=0,
        runtime_failed_entrypoint_count=0,
        runtime_failed_provider_validation_count=0,
        source_error_count=0,
        source_conflict_count=0,
        route_state="routed",
        route_reason="exact provider selected.",
        provider_count=1,
        provider_omitted_count=0,
        selected_provider_id=SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_DEFAULT_PROVIDER_ID,
        selected_provider_plugin_id=_PROVIDER_PLUGIN_ID,
        selected_capability_name=SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_CAPABILITY_NAME,
        selected_risk_class="low",
        permission_allowed=True,
        permission_reason="capability risk does not require a grant.",
        caller_active=True,
        caller_declares_capability=True,
        providers=(),
        provider_handler_count=1,
        selected_provider_handler_registered=True,
        selected_provider_handler_accepts_context=False,
        handler_ready=True,
        runtime_loading_result=_RUNTIME,
    )


def _provider(observed: list[object]):
    def invoke(**kwargs: object) -> CapabilityProviderInvocationResult:
        observed.append(kwargs["payload"])
        return CapabilityProviderInvocationResult(
            app_home=None,
            command_name="branespace spatial semantic-record query",
            command_origin=str(kwargs["command_origin"]),
            command_allowed=True,
            command_reason="command origin allowed.",
            caller_plugin_id=str(kwargs["caller_plugin_id"]),
            capability_name=str(kwargs["capability_name"]),
            requested_provider_id=str(kwargs["provider_id"]),
            invocation_state="succeeded",
            invocation_reason="provider handler returned a JSON object.",
            preparation=None,
            request_envelope=None,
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
            provider_error_type=None,
            provider_error_reason=None,
            response_error=None,
        )

    return invoke


def _id(value: int) -> str:
    return str(uuid.UUID(int=value))


def _record_id(value: int) -> str:
    return f"00000000-0000-4000-8000-{value:012x}"


if __name__ == "__main__":
    unittest.main()
