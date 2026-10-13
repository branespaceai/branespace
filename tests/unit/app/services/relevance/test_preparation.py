from __future__ import annotations

import tempfile
import unittest
import uuid
from contextlib import closing
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from branespace.app.runtime.storage.selection import initialize_selected_core
from branespace.app.services.agents.sessions.lifecycle.private_storage import (
    create_private_conversation_in_transaction,
)
from branespace.app.services.relevance.query.coordinator import (
    RelevanceCoordinationContext,
    RelevanceCoordinationLaneState,
    RelevanceLanePreparationState,
    _build_relevance_request,
)
from branespace.app.services.relevance.query.federation import RelevanceFederationState
from branespace.app.services.relevance.query.invocations import RelevanceQueryResponseValidation
from branespace.app.services.relevance.query.preparation import (
    ProductionRelevanceQueryService,
    RelevanceAuthorizationRouteState,
    RelevanceCompletedFocus,
    _DiscoveredRoute,
)
from branespace.app.services.relevance.runtime.authority_local_readiness import (
    RELEVANCE_AUTHORITY_LOCAL_READINESS_RESPONSE_SCHEMA_ID,
    RelevanceAuthorityLocalReadinessInvocationReason,
    RelevanceAuthorityLocalReadinessInvocationResult,
    RelevanceAuthorityLocalReadinessInvocationState,
    RelevanceAuthorityLocalReadinessResponse,
)
from branespace.data_layer.sqlite.database.manager import (
    SQLiteDatabaseSessionFactory,
    connect_existing_database,
    database_path,
)
from branespace.data_layer.sqlite.extensions.domain_records.store import (
    DomainRecordCurrentRow,
    DomainRecordLifecycleState,
    SQLiteDomainRecordProjectionStore,
)
from branespace.data_layer.sqlite.feedback.store import SQLiteFeedbackStore
from branespace.data_layer.sqlite.relevance.projections.message_source import (
    SQLiteMessageRelevanceSource,
)
from branespace.kernel.domain.extensions.domain_record_authorities import (
    DomainRecordAuthorityKind,
)
from branespace.kernel.domain.extensions.relevance_declarations import RelevanceRouteKind
from branespace.kernel.domain.governance.identity import PrincipalScope
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.relevance.query_operations import (
    RelevanceQueryOperationKind,
    RelevanceQueryOperationState,
)
from branespace.kernel.domain.relevance.query_v1 import (
    RELEVANCE_QUERY_RESPONSE_SCHEMA_ID,
    RelevanceQueryRequest,
    RelevanceQueryResponse,
)
from branespace.kernel.services.branes.resource_ownership import record_resource_ownership
from branespace.kernel.services.branes.service import BraneRegistryService
from branespace.kernel.services.permissions.scoped_grants import ScopedPermissionGrantService
from tests.support.substrate.home import sqlite_storage_provider
from tests.unit.app.services.relevance._route_fixtures import (
    activated_record,
    authority_declaration,
    mounted_runtime,
    selected,
    source,
)


def _id(value: int) -> str:
    return str(uuid.UUID(f"00000000-0000-4000-8000-{value:012x}"))


def _sha(character: str) -> str:
    return "sha256:" + character * 64


def _stored_record(
    *,
    record_id: str,
    version_brane_id: str,
    event_sequence: int,
) -> DomainRecordCurrentRow:
    event_id = _id(10_000 + event_sequence)
    return DomainRecordCurrentRow(
        declaring_plugin_id="example.records",
        record_type_id="example.record",
        record_id=record_id,
        declaration_digest=_sha("9"),
        stable_brane_type="example.record",
        version_brane_type="example.record.version",
        revision=1,
        current_version_brane_id=version_brane_id,
        content_object_id="a" * 64,
        lifecycle_state=DomainRecordLifecycleState.ACTIVE,
        label="Record",
        summary="Summary",
        semantic_text="Record summary",
        created_event_id=event_id,
        created_event_sequence=event_sequence,
        created_event_at="2026-09-04T10:00:00.000Z",
        changed_event_id=event_id,
        changed_event_sequence=event_sequence,
        changed_event_at="2026-09-04T10:00:00.000Z",
    )


def _readiness_response(
    *,
    operation_id: str,
    corpus_revision: int = 9,
    generation_digest: str | None = None,
    ranking_space_digest: str | None = None,
    query_ready: bool = True,
) -> RelevanceAuthorityLocalReadinessResponse:
    return RelevanceAuthorityLocalReadinessResponse.from_payload(
        {
            "schema_id": RELEVANCE_AUTHORITY_LOCAL_READINESS_RESPONSE_SCHEMA_ID,
            "schema_version": 1,
            "operation_id": operation_id,
            "operation_route_digest": _sha("2"),
            "authority_scope_digest": _sha("3"),
            "authority_id": "example.records/remote",
            "corpus_id": "example.records.corpus",
            "provider_id": "example.relevance",
            "provider_runtime_artifact_digest": _sha("4"),
            "state": "ready" if query_ready else "degraded",
            "coverage": "complete" if query_ready else "partial",
            "freshness": "current" if query_ready else "indeterminate",
            "corpus_revision": corpus_revision,
            "indexed_through_revision": (
                corpus_revision if query_ready else max(0, corpus_revision - 1)
            ),
            "generation_digest": generation_digest or _sha("5"),
            "ranking": {
                "algorithm_id": "example.relevance.cosine.v1",
                "algorithm_digest": _sha("6"),
                "index_generation": 3,
                "ranking_space_id": "example.relevance.private.v1",
                "ranking_space_digest": ranking_space_digest or _sha("7"),
                "rerank_rule_digest": _sha("8"),
            },
        }
    )


def _query_response_for(request: RelevanceQueryRequest) -> RelevanceQueryResponse:
    route = request.payload["route"]
    ranking = route["ranking"]
    corpus_revision = route["corpus_revision"]
    return RelevanceQueryResponse.from_payload(
        {
            "schema_id": RELEVANCE_QUERY_RESPONSE_SCHEMA_ID,
            "schema_version": 1,
            "operation_id": request.operation_id,
            "route_digest": route["route_digest"],
            "state": "ready",
            "coverage": "complete",
            "freshness": "current",
            "corpus_revision": corpus_revision,
            "indexed_through_revision": corpus_revision,
            "provider_trace": {
                "authority_id": route["authority_id"],
                "provider_id": route["provider_id"],
                "provider_plugin_id": route["provider_plugin_id"],
                "provider_class": route["provider_class"],
                "provider_runtime_artifact_digest": route["provider_runtime_artifact_digest"],
                "contract_id": route["contract_id"],
                "contract_digest": route["contract_digest"],
                "algorithm_id": ranking["algorithm_id"],
                "algorithm_digest": ranking["algorithm_digest"],
                "corpus_id": route["corpus_id"],
                "index_generation": ranking["index_generation"],
                "ranking_space_id": ranking["ranking_space_id"],
                "ranking_space_digest": ranking["ranking_space_digest"],
                "rerank_rule_digest": ranking["rerank_rule_digest"],
            },
            "claims": [],
        }
    )


class ProductionRelevanceQueryServiceTests(unittest.TestCase):
    def setUp(self) -> None:
        self._temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self._temporary.cleanup)
        self._home = Path(self._temporary.name) / ".branespace"
        initialize_selected_core(self._home)
        self._mounted = mounted_runtime(
            storage_provider=sqlite_storage_provider(self._home),
            app_home=self._home,
            readiness_handler=lambda _request, _context: {},
        )
        self._database_sessions = SQLiteDatabaseSessionFactory(database_path(self._home))
        self._service = ProductionRelevanceQueryService(
            app_home=self._home,
            plugin_source_roots=(),
            mounted_runtime=self._mounted,
            runtime_generation=_id(900),
            now_unix_ms=lambda: 1_800_000_000_000,
        )

        with self._service._storage_provider.session() as session, session.transaction() as scope:
            identity = session.local_identity.read()
            self._focus = create_private_conversation_in_transaction(
                session=session,
                transaction_scope=scope,
                principal_scope=PrincipalScope(identity.principal_id, identity.private_space_id),
                clock=lambda: datetime(2026, 9, 4, 12, tzinfo=UTC),
                authority_scope="query-preparation",
                idempotency_key="focus",
            )[0].conversation_id

    def grant(self, authority_scope):
        with self._service._storage_provider.session() as session:
            ScopedPermissionGrantService(
                grants=session.scoped_permissions,
                events=session.events,
                transactions=session.transactions,
            ).grant(
                caller_plugin_id="ai.branespace.shell.spatial",
                capability_name="relevance.query",
                risk_class=RiskClass.HIGH,
                authority_scope_schema_id="relevance.query.authority_scope.v1",
                authority_scope=authority_scope.payload,
                authority_scope_digest=authority_scope.digest,
                actor_id="local.node.operator",
            )

    def test_authorization_inspection_is_pure_and_reads_only_the_exact_grant(self) -> None:
        authority = authority_declaration()
        activated_source = source(authority=authority)
        activated = activated_record(authority=authority)
        selected_authority = selected(authority, "remote", "settings-9")
        counts_before = self._durable_counts()

        with (
            patch(
                "branespace.app.services.relevance.sources.catalog.list_activated_relevance_sources",
                return_value=(activated_source,),
            ),
            patch(
                "branespace.app.services.relevance.sources.catalog.list_activated_domain_record_types",
                return_value=(activated,),
            ),
            patch(
                "branespace.app.services.relevance.sources.catalog.resolve_canonical_source_authority",
                return_value=selected_authority,
            ),
            patch(
                "branespace.app.services.relevance.sources.catalog._selected_connection_binding_digest",
                return_value=_sha("e"),
            ),
        ):
            first = self._service.inspect_authorization(
                focus_session_id=_id(1),
                focus_turn_id=None,
                caller_coordinate="trusted-http-session",
            )
            self.assertEqual(self._durable_counts(), counts_before)
            route = first.routes[0]
            self.assertIs(route.state, RelevanceAuthorizationRouteState.PERMISSION_NEEDED)
            self.assertIsNotNone(route.authority_scope)
            self.assertEqual(
                route.authority_scope.payload["caller"],
                {
                    "plugin_id": "ai.branespace.shell.spatial",
                    "purpose_id": "spatial.conversation.relevance.v1",
                },
            )
            self.assertEqual(route.disclosure_class, "query_content")

            discovered = self._service._discover_routes(resolve_grants=True)[0]
            excluded = replace(
                discovered,
                source=replace(
                    discovered.source, source_plugin_id="ai.branespace.core.conversations"
                ),
            )
            focus = SimpleNamespace(
                context_focus={
                    "authority_id": "ai.branespace.core.conversations/local",
                    "conversation_brane_id": _id(30),
                    "conversation_version_brane_id": _id(31),
                    "completed_content_revision": 1,
                    "completed_content_digest": _sha("a"),
                }
            )
            with (
                patch.object(self._service, "_read_completed_focus", return_value=focus),
                patch.object(
                    self._service, "_discover_routes", return_value=(excluded, discovered)
                ),
                patch.object(
                    self._service, "_prepare_query_lane", wraps=self._service._prepare_query_lane
                ) as prepare,
            ):
                narrowed = self._service.query(
                    focus_session_id=_id(30),
                    focus_turn_id=None,
                    max_results=24,
                    caller_coordinate="trusted-http-session",
                    source_plugin_ids=("example.records",),
                )
            self.assertEqual(prepare.call_count, 1)
            self.assertIs(prepare.call_args.args[0], discovered)
            self.assertEqual(len(narrowed.lanes), 1)
            self.assertEqual(narrowed.lanes[0].source_plugin_id, "example.records")
            self.assertEqual(narrowed.lanes[0].reason_code, "relevance.scoped_grant_unavailable")
            self.assertEqual(self._durable_counts(), counts_before)

            assert route.authority_scope is not None
            self.grant(route.authority_scope)
            counts_after_grant = self._durable_counts()

            second = self._service.inspect_authorization(
                focus_session_id=_id(1),
                focus_turn_id=None,
                caller_coordinate="trusted-http-session",
            )

        self.assertEqual(self._durable_counts(), counts_after_grant)
        self.assertIs(
            second.routes[0].state,
            RelevanceAuthorizationRouteState.AUTHORIZED,
        )
        self.assertIsNotNone(second.routes[0].matching_active_grant)

    def test_retained_focus_seals_membership_without_copying_transcript(self) -> None:
        with (
            patch.object(SQLiteMessageRelevanceSource, "focus_revision", return_value=(300, 501)),
            patch.object(SQLiteFeedbackStore, "context_revision", return_value=502),
        ):
            focus = self._service._read_completed_focus(
                focus_session_id=self._focus, focus_turn_id=None
            )
        self.assertEqual(
            dict(focus.authority_query["snapshot"]),
            {"message_count": 300, "feedback_revision": 502},
        )
        self.assertNotIn("items", focus.authority_query)
        self.assertEqual(focus.context_focus["completed_content_revision"], 501)
        with self.assertRaises(TypeError):
            focus.context_focus["untrusted"] = "mutation"

    def test_unresolved_discovery_is_an_explicit_lane_without_operation_write(self) -> None:
        focus = RelevanceCompletedFocus(
            context_focus={
                "authority_id": "ai.branespace.core.conversations/local",
                "conversation_brane_id": _id(30),
                "conversation_version_brane_id": _id(31),
                "completed_content_revision": 1,
                "completed_content_digest": _sha("a"),
            },
            authority_query={
                "mode": "authority_query",
                "modality": "text",
                "material_class": "conversation.message_references",
                "snapshot": {"message_count": 1, "feedback_revision": 0},
            },
            focus_digest=_sha("b"),
            focus_session_id=_id(30),
            focus_turn_id=None,
        )
        unresolved = _DiscoveredRoute(
            source=source(),
            failure_code="relevance.source_authority_unavailable",
        )

        with (
            patch.object(self._service, "_read_completed_focus", return_value=focus),
            patch.object(self._service, "_discover_routes", return_value=(unresolved,)),
        ):
            result = self._service.query(
                focus_session_id=_id(30),
                focus_turn_id=None,
                max_results=8,
                caller_coordinate="trusted-http-session",
            )

        self.assertEqual(len(result.lanes), 1)
        self.assertIs(
            result.lanes[0].state,
            RelevanceCoordinationLaneState.DISCOVERY_UNAVAILABLE,
        )
        self.assertEqual(
            result.lanes[0].reason_code,
            "relevance.source_authority_unavailable",
        )
        self.assertIs(result.federation.state, RelevanceFederationState.UNAVAILABLE)
        self.assertEqual(result.federation.results, ())
        self.assertEqual(
            tuple(dict(route) for route in result.federation.failed_routes),
            (
                {
                    "source_plugin_id": "example.records",
                    "failure_code": "relevance.source_authority_unavailable",
                },
            ),
        )
        self.assertEqual(self._durable_counts()[2], 0)

    def test_readiness_and_query_have_distinct_durable_success_settlement(self) -> None:
        authority = authority_declaration()
        activated_source = source(authority=authority)
        activated = activated_record(authority=authority)
        selected_authority = selected(authority, "remote", "settings-9")
        focus = RelevanceCompletedFocus(
            context_focus={
                "authority_id": "ai.branespace.core.conversations/local",
                "conversation_brane_id": self._focus,
                "conversation_version_brane_id": _id(41),
                "completed_content_revision": 2,
                "completed_content_digest": _sha("a"),
            },
            authority_query={
                "mode": "authority_query",
                "modality": "text",
                "material_class": "conversation.message_references",
                "snapshot": {"message_count": 1, "feedback_revision": 0},
            },
            focus_digest=_sha("b"),
            focus_session_id=self._focus,
            focus_turn_id=None,
        )

        with (
            patch(
                "branespace.app.services.relevance.sources.catalog.resolve_canonical_source_authority",
                return_value=selected_authority,
            ),
            patch(
                "branespace.app.services.relevance.sources.catalog._selected_connection_binding_digest",
                return_value=_sha("e"),
            ),
        ):
            ungranted = self._service._discover_source_route(
                activated_source,
                records=(activated,),
                resolve_grants=False,
            )
        assert ungranted.authority_scope is not None
        self.grant(ungranted.authority_scope)
        with (
            patch(
                "branespace.app.services.relevance.sources.catalog.resolve_canonical_source_authority",
                return_value=selected_authority,
            ),
            patch(
                "branespace.app.services.relevance.sources.catalog._selected_connection_binding_digest",
                return_value=_sha("e"),
            ),
        ):
            discovered = self._service._discover_source_route(
                activated_source,
                records=(activated,),
                resolve_grants=True,
            )
        assert discovered.resolution is not None
        assert discovered.resolution.sealed_route is not None
        readiness_deadlines = []

        def observe_readiness(**kwargs: object) -> object:
            readiness_deadlines.append(kwargs["deadline_unix_ms"])
            consume = kwargs["consume_operation_nonce"]
            self.assertTrue(consume(kwargs["operation_nonce"]))
            route = discovered.resolution.sealed_route
            response = RelevanceAuthorityLocalReadinessResponse.from_payload(
                {
                    "schema_id": RELEVANCE_AUTHORITY_LOCAL_READINESS_RESPONSE_SCHEMA_ID,
                    "schema_version": 1,
                    "operation_id": kwargs["operation_id"],
                    "operation_route_digest": route.operation_route_digest,
                    "authority_scope_digest": discovered.authority_scope.digest,
                    "authority_id": "example.records/remote",
                    "corpus_id": "example.records.corpus",
                    "provider_id": route.provider.provider_id,
                    "provider_runtime_artifact_digest": (
                        route.provider.provider_runtime_artifact_digest
                    ),
                    "state": "ready",
                    "coverage": "complete",
                    "freshness": "current",
                    "corpus_revision": 9,
                    "indexed_through_revision": 9,
                    "generation_digest": _sha("c"),
                    "ranking": {
                        "algorithm_id": "example.relevance.cosine.v1",
                        "algorithm_digest": _sha("d"),
                        "index_generation": 3,
                        "ranking_space_id": "example.relevance.private.v1",
                        "ranking_space_digest": _sha("f"),
                        "rerank_rule_digest": _sha("1"),
                    },
                }
            )
            return RelevanceAuthorityLocalReadinessInvocationResult(
                state=RelevanceAuthorityLocalReadinessInvocationState.OBSERVED,
                reason=RelevanceAuthorityLocalReadinessInvocationReason.OBSERVED,
                response=response,
            )

        with patch(
            "branespace.app.services.relevance.query.preparation."
            "invoke_relevance_authority_local_readiness",
            side_effect=observe_readiness,
        ):
            preparation, query_operation = self._service._prepare_query_lane(
                discovered,
                focus=focus,
                deadline_ceiling_unix_ms=self._service._clock() + 1_000,
            )

        self.assertEqual(readiness_deadlines, [self._service._clock() + 1_000])
        self.assertIs(preparation.state, RelevanceLanePreparationState.READY)
        assert preparation.facts is not None
        assert query_operation is not None
        self.assertTrue(preparation.facts.consume_operation_nonce(query_operation.operation_nonce))
        request = _build_relevance_request(
            context=RelevanceCoordinationContext(
                caller_plugin_id="ai.branespace.shell.spatial",
                purpose_id="spatial.conversation.relevance.v1",
                focus=focus.context_focus,
            ),
            sealed_route=discovered.resolution.sealed_route,
            facts=preparation.facts,
            max_results=8,
        )
        response = _query_response_for(request)
        with (
            patch(
                "branespace.app.services.relevance.query.preparation."
                "invoke_relevance_authority_local_readiness",
                side_effect=observe_readiness,
            ),
            patch.object(self._service, "_lane_is_current", return_value=True),
        ):
            self.assertTrue(
                preparation.facts.response_is_current(
                    request,
                    response,
                    discovered.resolution.sealed_route,
                )
            )
        self._service._settle_query_operation(
            query_operation,
            succeeded=True,
            failure_code="relevance.query_failed",
        )

        with closing(connect_existing_database(database_path(self._home))) as connection:
            rows = connection.execute(
                "SELECT operation_kind, operation_nonce, route_key_digest, state "
                "FROM relevance_query_operations ORDER BY operation_kind"
            ).fetchall()
        self.assertEqual(len(rows), 3)
        self.assertEqual(
            [row["operation_kind"] for row in rows].count(
                RelevanceQueryOperationKind.READINESS.value
            ),
            2,
        )
        self.assertEqual(
            [row["operation_kind"] for row in rows].count(RelevanceQueryOperationKind.QUERY.value),
            1,
        )
        self.assertEqual(
            {row["state"] for row in rows},
            {RelevanceQueryOperationState.SUCCEEDED.value},
        )
        self.assertEqual(len({row["operation_nonce"] for row in rows}), 3)
        self.assertEqual(len({row["route_key_digest"] for row in rows}), 2)

    def test_authority_local_response_requires_matching_post_query_readiness(self) -> None:
        discovered = _DiscoveredRoute(source=source())
        route = SimpleNamespace(
            provider=SimpleNamespace(
                route_kind=RelevanceRouteKind.AUTHORITY_LOCAL_PROVIDER,
            ),
            dataset=SimpleNamespace(
                authority_mode=SimpleNamespace(
                    kind=DomainRecordAuthorityKind.EXTERNAL_PROVIDER,
                )
            ),
        )
        focus = SimpleNamespace(focus_digest=_sha("a"))
        request = SimpleNamespace(payload={"deadline_unix_ms": 1_800_000_001_000})
        initial = _readiness_response(operation_id=_id(100))
        cases = (
            (
                "unchanged",
                _readiness_response(operation_id=_id(101)),
                9,
                RelevanceQueryResponseValidation.CURRENT,
            ),
            (
                "response corpus mismatched",
                _readiness_response(operation_id=_id(102)),
                8,
                RelevanceQueryResponseValidation.AUTHORITY_READINESS_UNAVAILABLE,
            ),
            (
                "corpus advanced",
                _readiness_response(operation_id=_id(103), corpus_revision=10),
                9,
                RelevanceQueryResponseValidation.AUTHORITY_READINESS_UNAVAILABLE,
            ),
            (
                "generation drifted",
                _readiness_response(operation_id=_id(104), generation_digest=_sha("d")),
                9,
                RelevanceQueryResponseValidation.AUTHORITY_READINESS_UNAVAILABLE,
            ),
            (
                "ranking drifted",
                _readiness_response(operation_id=_id(105), ranking_space_digest=_sha("e")),
                9,
                RelevanceQueryResponseValidation.AUTHORITY_READINESS_UNAVAILABLE,
            ),
            (
                "observed but not query ready",
                _readiness_response(operation_id=_id(106), query_ready=False),
                9,
                RelevanceQueryResponseValidation.AUTHORITY_READINESS_UNAVAILABLE,
            ),
        )
        for label, observed, response_revision, expected in cases:
            with (
                self.subTest(label=label),
                patch.object(self._service, "_lane_is_current", return_value=True),
                patch.object(
                    self._service,
                    "_observe_authority_local_readiness",
                    return_value=observed,
                ) as observe,
            ):
                response = SimpleNamespace(payload={"corpus_revision": response_revision})
                self.assertIs(
                    self._service._response_is_current(
                        discovered,
                        request=request,
                        response=response,
                        route=route,
                        focus=focus,
                        host_projection=None,
                        authority_readiness=initial,
                    ),
                    expected,
                )
                self.assertEqual(
                    observe.call_args.kwargs["deadline_ceiling_unix_ms"],
                    request.payload["deadline_unix_ms"],
                )

        with (
            patch.object(self._service, "_lane_is_current", return_value=True),
            patch.object(
                self._service,
                "_observe_authority_local_readiness",
                side_effect=RuntimeError("unavailable"),
            ),
        ):
            self.assertIs(
                self._service._response_is_current(
                    discovered,
                    request=request,
                    response=SimpleNamespace(payload={"corpus_revision": 9}),
                    route=route,
                    focus=focus,
                    host_projection=None,
                    authority_readiness=initial,
                ),
                RelevanceQueryResponseValidation.AUTHORITY_READINESS_UNAVAILABLE,
            )

    def test_host_projection_currentness_is_core_local_and_reader_backed(self) -> None:
        discovered = _DiscoveredRoute(source=source())
        request = SimpleNamespace(payload={"deadline_unix_ms": 1_800_000_001_000})
        response = SimpleNamespace(payload={"corpus_revision": 9})
        focus = SimpleNamespace(focus_digest=_sha("a"))
        route = SimpleNamespace(
            provider=SimpleNamespace(
                route_kind=RelevanceRouteKind.HOST_LOCAL_PROJECTION,
            ),
            dataset=SimpleNamespace(
                authority_mode=SimpleNamespace(
                    kind=DomainRecordAuthorityKind.CORE_LOCAL,
                )
            ),
        )
        release_revalidation = MagicMock()
        host_projection = SimpleNamespace(
            local_execution_binding=SimpleNamespace(
                _require_current=release_revalidation,
            )
        )
        with (
            patch.object(self._service, "_lane_is_current", return_value=True),
            patch.object(
                self._service,
                "_core_local_claims_are_current",
                return_value=True,
            ) as reread,
            patch.object(self._service, "_observe_authority_local_readiness") as observe,
        ):
            self.assertIs(
                self._service._response_is_current(
                    discovered,
                    request=request,
                    response=response,
                    route=route,
                    focus=focus,
                    host_projection=host_projection,
                    authority_readiness=None,
                ),
                RelevanceQueryResponseValidation.CURRENT,
            )
            release_revalidation.assert_called_once_with()
            reread.assert_called_once()
            observe.assert_not_called()

            route.dataset.authority_mode.kind = DomainRecordAuthorityKind.PLUGIN_LOCAL_PROVIDER
            self.assertIs(
                self._service._response_is_current(
                    discovered,
                    request=request,
                    response=response,
                    route=route,
                    focus=focus,
                    host_projection=host_projection,
                    authority_readiness=None,
                ),
                RelevanceQueryResponseValidation.UNAVAILABLE,
            )

    def test_host_projection_response_fails_closed_when_maintenance_grant_drifts(
        self,
    ) -> None:
        discovered = _DiscoveredRoute(source=source())
        route = SimpleNamespace(
            provider=SimpleNamespace(
                route_kind=RelevanceRouteKind.HOST_LOCAL_PROJECTION,
            ),
            dataset=SimpleNamespace(
                authority_mode=SimpleNamespace(
                    kind=DomainRecordAuthorityKind.CORE_LOCAL,
                )
            ),
        )
        host_projection = SimpleNamespace(
            local_execution_binding=SimpleNamespace(
                _require_current=MagicMock(side_effect=RuntimeError("revoked")),
            )
        )
        with (
            patch.object(self._service, "_lane_is_current", return_value=True),
            patch.object(self._service, "_core_local_claims_are_current") as reread,
        ):
            self.assertIs(
                self._service._response_is_current(
                    discovered,
                    request=SimpleNamespace(),
                    response=SimpleNamespace(),
                    route=route,
                    focus=SimpleNamespace(),
                    host_projection=host_projection,
                    authority_readiness=None,
                ),
                RelevanceQueryResponseValidation.EXECUTION_BINDING_UNAVAILABLE,
            )
        reread.assert_not_called()

    def test_core_local_claims_reject_tombstoned_target_parent_and_lineage(self) -> None:
        activated = activated_record(authority=authority_declaration())
        activated.declaration.stable_brane_type = "example.record"
        request = SimpleNamespace(payload={"focus": {"conversation_brane_id": self._focus}})
        discovered = _DiscoveredRoute(source=source())

        for case_index, tombstoned_role in enumerate(
            ("target", "presentable_parent", "source_lineage"),
            start=1,
        ):
            with self.subTest(tombstoned_role=tombstoned_role):
                references = tuple(
                    {
                        "authority_id": "example.records/local",
                        "brane_id": _id(1_000 + case_index * 10 + offset),
                        "brane_type_id": "example.record",
                        "version_brane_id": _id(2_000 + case_index * 10 + offset),
                        "version_brane_type_id": "example.record.version",
                    }
                    for offset in range(3)
                )
                rows = tuple(
                    _stored_record(
                        record_id=reference["brane_id"],
                        version_brane_id=reference["version_brane_id"],
                        event_sequence=case_index * 10 + offset,
                    )
                    for offset, reference in enumerate(references, start=1)
                )
                with closing(connect_existing_database(database_path(self._home))) as connection:
                    connection.execute("PRAGMA foreign_keys = OFF")
                    store = SQLiteDomainRecordProjectionStore(connection)
                    for row in rows:
                        store.create(row)
                for row in rows:
                    self.own_record(row.record_id)

                claim = {
                    "target": references[0],
                    "presentable_parent": references[1],
                    "source_lineage": ({"source": references[2]},),
                }
                with patch(
                    "branespace.app.services.relevance.sources.canonical."
                    "list_activated_domain_record_types",
                    return_value=(activated,),
                ):
                    self.assertTrue(
                        self._service._core_local_claims_are_current(
                            discovered,
                            request=request,
                            response=SimpleNamespace(claims=(claim,)),
                        )
                    )

                role_index = {
                    "target": 0,
                    "presentable_parent": 1,
                    "source_lineage": 2,
                }[tombstoned_role]
                tombstoned = rows[role_index]
                with closing(connect_existing_database(database_path(self._home))) as connection:
                    connection.execute("PRAGMA foreign_keys = OFF")
                    SQLiteDomainRecordProjectionStore(connection).tombstone(
                        declaring_plugin_id=tombstoned.declaring_plugin_id,
                        record_type_id=tombstoned.record_type_id,
                        record_id=tombstoned.record_id,
                        declaration_digest=tombstoned.declaration_digest,
                        expected_revision=tombstoned.revision,
                        changed_event_id=_id(3_000 + case_index),
                        changed_event_sequence=100 + case_index,
                        changed_event_at="2026-09-04T10:01:00.000Z",
                    )

                with patch(
                    "branespace.app.services.relevance.sources.canonical."
                    "list_activated_domain_record_types",
                    return_value=(activated,),
                ):
                    self.assertFalse(
                        self._service._core_local_claims_are_current(
                            discovered,
                            request=request,
                            response=SimpleNamespace(claims=(claim,)),
                        )
                    )

    def own_record(self, record_id):
        with self._service._storage_provider.session() as session, session.transaction() as scope:
            identity = session.local_identity.read()
            principal = PrincipalScope(identity.principal_id, identity.private_space_id)
            registry = BraneRegistryService(
                branes=session.branes,
                relations=session.relations,
                events=session.events,
                transactions=session.transactions,
            )
            with patch("branespace.kernel.services.branes.service.new_id", return_value=record_id):
                registry.create_brane_in_current_transaction(
                    scope=scope, brane_type="example.record", actor_id=principal.principal_id
                )
            record_resource_ownership(
                registry=registry,
                ownership=session.ownership,
                transaction_scope=scope,
                principal_scope=principal,
                resource_id=record_id,
                actor_id=principal.principal_id,
            )

    def _durable_counts(self) -> tuple[int, int, int]:
        with closing(connect_existing_database(database_path(self._home))) as connection:
            return (
                connection.execute("SELECT count(*) FROM events").fetchone()[0],
                connection.execute("SELECT count(*) FROM scoped_permission_grants").fetchone()[0],
                connection.execute("SELECT count(*) FROM relevance_query_operations").fetchone()[0],
            )


if __name__ == "__main__":
    unittest.main()
