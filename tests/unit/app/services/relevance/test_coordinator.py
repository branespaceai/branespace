from __future__ import annotations

import tempfile
import time
import unittest
import uuid
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from threading import Barrier, Lock
from types import SimpleNamespace
from unittest.mock import patch

from branespace.app.runtime.storage.selection import initialize_selected_core, select_core_storage
from branespace.app.services.relevance.query.coordinator import (
    PreparedRelevanceLaneFacts,
    RelevanceCoordinationContext,
    RelevanceCoordinationLaneState,
    RelevanceCoordinationRouteInput,
    RelevanceLanePreparation,
    RelevanceLanePreparationState,
    coordinate_relevance_query,
)
from branespace.app.services.relevance.query.invocations import (
    RelevanceProviderInvocationLane,
    RelevanceQueryInvocationReason,
    RelevanceQueryInvocationResult,
    RelevanceQueryInvocationState,
    RelevanceQueryResponseValidation,
)
from branespace.app.services.relevance.sources.routes import (
    ActivatedRelevanceSource,
    RelevanceRouteResolution,
    SealedRelevanceRoute,
    resolve_relevance_route,
)
from branespace.kernel.domain.extensions.relevance_declarations import (
    RelevanceQueryMode,
    RelevanceRouteKind,
    semantic_facet_declaration_digest,
)
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.governance.scoped_permissions import ScopedPermissionGrant
from branespace.kernel.domain.relevance.query_v1 import (
    RELEVANCE_QUERY_AUTHORITY_SCOPE_SCHEMA_ID,
    RELEVANCE_QUERY_CAPABILITY_NAME,
    RELEVANCE_QUERY_RESPONSE_SCHEMA_ID,
    RelevanceQueryAuthorityScope,
    RelevanceQueryResponse,
    validate_relevance_query_request_for_grant,
    validate_relevance_query_response_for_request,
)
from tests.unit.app.services.relevance._route_fixtures import (
    SOURCE_MANIFEST_DIGEST,
)
from tests.unit.app.services.relevance._route_fixtures import (
    authority_declaration as _authority,
)
from tests.unit.app.services.relevance._route_fixtures import (
    mounted_runtime as _mounted_runtime,
)
from tests.unit.app.services.relevance._route_fixtures import (
    route as _route,
)
from tests.unit.app.services.relevance._route_fixtures import (
    runtime_support as _runtime_support,
)
from tests.unit.app.services.relevance._route_fixtures import (
    selected as _selected,
)
from tests.unit.app.services.relevance._route_fixtures import (
    selection as _selection,
)
from tests.unit.app.services.relevance._route_fixtures import (
    source as _source,
)


def _id(value: int) -> str:
    return str(uuid.UUID(f"00000000-0000-4000-8000-{value:012x}"))


def _sha(character: str) -> str:
    return "sha256:" + character * 64


def _context() -> RelevanceCoordinationContext:
    return RelevanceCoordinationContext(
        caller_plugin_id="ai.branespace.shell.spatial",
        purpose_id="spatial.conversation.relevance.v1",
        focus={
            "authority_id": "ai.branespace.core.conversations/local",
            "conversation_brane_id": _id(1),
            "conversation_version_brane_id": _id(2),
            "completed_content_revision": 12,
            "completed_content_digest": _sha("a"),
        },
    )


def _resolved_external_route(
    *,
    source_plugin_id: str = "example.records",
) -> tuple[ActivatedRelevanceSource, RelevanceRouteResolution]:
    authority = _authority()
    source = _source(authority=authority)
    if source_plugin_id != source.source_plugin_id:
        source = replace(source, source_plugin_id=source_plugin_id)
    mounted = _mounted_runtime(
        provider_plugin_id=source_plugin_id,
        provider_manifest_digest=SOURCE_MANIFEST_DIGEST,
    )
    resolution = resolve_relevance_route(
        source=source,
        selected_authority=_selected(authority, "remote", "settings-9"),
        mounted_runtime=mounted,
        provider_selection=_selection(query_mode=RelevanceQueryMode.AUTHORITY_QUERY),
    )
    return source, resolution


def _facts(
    source: ActivatedRelevanceSource,
    *,
    operation: int,
    grant_available: bool = True,
) -> PreparedRelevanceLaneFacts:
    facet = source.semantic_facets[0]

    def resolve_grant(scope: RelevanceQueryAuthorityScope) -> ScopedPermissionGrant | None:
        if not grant_available:
            return None
        return ScopedPermissionGrant(
            caller_plugin_id="ai.branespace.shell.spatial",
            capability_name=RELEVANCE_QUERY_CAPABILITY_NAME,
            risk_class=RiskClass.HIGH,
            authority_scope_schema_id=RELEVANCE_QUERY_AUTHORITY_SCOPE_SCHEMA_ID,
            authority_scope_digest=scope.digest,
        )

    return PreparedRelevanceLaneFacts(
        query={
            "mode": "authority_query",
            "modality": "text",
            "material_class": "conversation.completed_content",
            "items": [
                {
                    "content_brane_id": _id(3),
                    "content_version_brane_id": _id(4),
                    "text": "Acme renewal risk",
                }
            ],
        },
        target_classes=(
            {
                "source_plugin_id": source.source_plugin_id,
                "brane_type_id": facet.stable_brane_type,
                "version_brane_type_id": facet.version_brane_type,
                "facet_id": facet.facet_id,
                "facet_declaration_digest": semantic_facet_declaration_digest(
                    source.source_plugin_id,
                    facet,
                ),
            },
        ),
        authority_binding_digest=_sha("b"),
        privacy_scope_digest=_sha("c"),
        tenant_scope_digest=_sha("d"),
        connection_binding_digest=_sha("e"),
        corpus_id="example.records.semantic_corpus.v1",
        corpus_revision=9,
        ranking={
            "algorithm_id": "example.relevance.cosine.v1",
            "algorithm_digest": _sha("f"),
            "index_generation": 3,
            "ranking_space_id": "example.relevance.private.v1",
            "ranking_space_digest": _sha("1"),
            "rerank_rule_digest": _sha("2"),
        },
        operation_id=_id(100 + operation),
        operation_nonce=_id(200 + operation),
        deadline_unix_ms=1_800_000_000_000,
        resolve_scoped_grant=resolve_grant,
        grant_is_current=lambda _grant: True,
        route_is_current=lambda _request, _route: True,
        response_is_current=lambda _request, _response, _route: True,
        consume_operation_nonce=lambda _nonce: True,
    )


def _accepted_response(request: object) -> RelevanceQueryResponse:
    route = request.payload["route"]
    ranking = route["ranking"]
    response = RelevanceQueryResponse.from_payload(
        {
            "schema_id": RELEVANCE_QUERY_RESPONSE_SCHEMA_ID,
            "schema_version": 1,
            "operation_id": request.operation_id,
            "route_digest": route["route_digest"],
            "state": "ready",
            "coverage": "complete",
            "freshness": "current",
            "corpus_revision": route["corpus_revision"],
            "indexed_through_revision": route["corpus_revision"],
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
    validate_relevance_query_response_for_request(request, response)
    return response


def _accepted_invocation(**kwargs: object) -> RelevanceQueryInvocationResult:
    request = kwargs["request"]
    sealed_route = kwargs["sealed_route"]
    grant_check = kwargs["revalidate_grant"]
    currentness_check = kwargs["revalidate_currentness"]
    response_check = kwargs["revalidate_response"]
    nonce_consumer = kwargs["consume_operation_nonce"]
    response = _accepted_response(request)
    assert grant_check(request, sealed_route) is True
    assert currentness_check(request, sealed_route) is True
    assert nonce_consumer(request.operation_seal.operation_nonce) is True
    assert response_check(request, response, sealed_route) is True
    return RelevanceQueryInvocationResult(
        state=RelevanceQueryInvocationState.RESPONSE_ACCEPTED,
        reason=RelevanceQueryInvocationReason.RESPONSE_ACCEPTED,
        response=response,
    )


def _lane_resolver() -> Callable[[SealedRelevanceRoute], RelevanceProviderInvocationLane]:
    lanes: dict[str, RelevanceProviderInvocationLane] = {}
    lock = Lock()

    def resolve(sealed_route: SealedRelevanceRoute) -> RelevanceProviderInvocationLane:
        coordinate = sealed_route.operation_route_digest
        with lock:
            return lanes.setdefault(coordinate, RelevanceProviderInvocationLane())

    return resolve


class RelevanceCoordinatorTests(unittest.TestCase):
    def test_completion_and_closed_response_diagnosis_survive_coordination(self) -> None:
        source = _source()
        mounted = _mounted_runtime(
            supports=(
                _runtime_support(
                    authority_kind="core_local",
                    route_kind=RelevanceRouteKind.HOST_LOCAL_PROJECTION,
                    query_mode=RelevanceQueryMode.AUTHORITY_QUERY,
                    data_egress_class="local_process",
                ),
            )
        )
        resolution = resolve_relevance_route(
            source=source,
            selected_authority=_selected(source.authority, "local", "settings-9"),
            mounted_runtime=mounted,
            provider_selection=_selection(
                query_mode=RelevanceQueryMode.AUTHORITY_QUERY,
                data_egress_class="local_process",
            ),
        )
        validation = RelevanceQueryResponseValidation.CLAIMS_UNAVAILABLE
        facts = replace(
            _facts(source, operation=1),
            connection_binding_digest=None,
            response_is_current=lambda *_args: validation,
        )
        for accepted in (True, False):
            with self.subTest(accepted=accepted):

                def invoke(*, accepted=accepted, **kwargs):
                    response = _accepted_response(kwargs["request"])
                    self.assertIs(
                        kwargs["revalidate_response"](
                            kwargs["request"],
                            response,
                            kwargs["sealed_route"],
                        ),
                        validation,
                    )
                    return RelevanceQueryInvocationResult(
                        state=(
                            RelevanceQueryInvocationState.RESPONSE_ACCEPTED
                            if accepted
                            else RelevanceQueryInvocationState.UNAVAILABLE
                        ),
                        reason=(
                            RelevanceQueryInvocationReason.RESPONSE_ACCEPTED
                            if accepted
                            else RelevanceQueryInvocationReason.RESPONSE_CLAIMS_UNAVAILABLE
                        ),
                        response=response if accepted else None,
                        completion_proven=True,
                    )

                with patch(
                    "branespace.app.services.relevance.query.coordinator.invoke_relevance_query",
                    side_effect=invoke,
                ):
                    result = coordinate_relevance_query(
                        app_home=unittest.mock.ANY,
                        plugin_source_roots=(),
                        mounted_runtime=mounted,
                        context=_context(),
                        routes=(
                            RelevanceCoordinationRouteInput(
                                source_plugin_id=source.source_plugin_id,
                                resolution=resolution,
                                resolve_facts=lambda _route: RelevanceLanePreparation.ready(facts),
                            ),
                        ),
                        max_results=8,
                        resolve_invocation_lane=_lane_resolver(),
                    )
                lane = result.lanes[0]
                self.assertTrue(lane.completion_proven)
                if accepted:
                    self.assertIsNotNone(lane.response)
                    self.assertEqual(result.federation.state, "complete")
                else:
                    self.assertIsNone(lane.response)
                    self.assertEqual(result.federation.state, "unavailable")
                    self.assertEqual(
                        lane.reason_code, "relevance.invocation.response_claims_unavailable"
                    )

    def test_slow_readiness_cannot_expire_a_healthy_query_before_dispatch(self):
        from branespace.app.services.relevance.query.preparation import (
            ProductionRelevanceQueryService,
            RelevanceCompletedFocus,
            _DiscoveredRoute,
        )

        clock = [1_800_000_000_000]
        source, resolution = _resolved_external_route()
        discovered = [_DiscoveredRoute(source=source, resolution=resolution)]
        for index in range(4):
            slow_source, slow_resolution = _resolved_external_route(
                source_plugin_id=f"example.slow{index}"
            )
            discovered.append(_DiscoveredRoute(source=slow_source, resolution=slow_resolution))
        context = _context()
        focus = RelevanceCompletedFocus(
            context_focus=context.focus,
            authority_query=_facts(source, operation=1).query,
            focus_digest=_sha("a"),
            focus_session_id=_id(1),
            focus_turn_id=None,
        )
        home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        initialize_selected_core(home)
        selected_storage = select_core_storage(home)
        self.addCleanup(selected_storage.close)
        service = ProductionRelevanceQueryService(
            app_home=home,
            plugin_source_roots=(),
            mounted_runtime=_mounted_runtime(
                provider_manifest_digest=SOURCE_MANIFEST_DIGEST,
                app_home=home,
                storage_provider=selected_storage.conversation_storage(),
            ),
            now_unix_ms=lambda: clock[0],
        )
        operation = SimpleNamespace(operation_id=_id(101))

        def prepare(route, *, focus, deadline_ceiling_unix_ms=None):
            if route.source.source_plugin_id == source.source_plugin_id:
                return RelevanceLanePreparation.ready(
                    replace(
                        _facts(source, operation=1),
                        deadline_unix_ms=clock[0] + 15_000,
                    )
                ), operation
            clock[0] += 5_000
            return RelevanceLanePreparation.unavailable(
                RelevanceLanePreparationState.RANKING_UNAVAILABLE
            ), None

        with (
            patch.object(service, "_recover_prior_runtime_once"),
            patch.object(service, "_read_completed_focus", return_value=focus),
            patch.object(service, "_discover_routes", return_value=tuple(discovered)),
            patch.object(service, "_prepare_query_lane", side_effect=prepare),
            patch.object(service, "_settle_query_operation") as settle,
            patch(
                "branespace.app.services.relevance.query.preparation.capture_query_failure",
                return_value=None,
            ),
            patch(
                "branespace.app.services.relevance.query.invocations._invoke_in_mounted_scope",
                side_effect=_accepted_invocation,
            ) as provider,
        ):
            result = service.query(
                focus_session_id=_id(1),
                focus_turn_id=None,
                max_results=8,
                caller_coordinate="trusted-http-session",
            )
        self.assertEqual(provider.call_count, 1)
        healthy = next(
            lane for lane in result.lanes if lane.source_plugin_id == source.source_plugin_id
        )
        self.assertIs(healthy.state, RelevanceCoordinationLaneState.RESPONSE_ACCEPTED)
        self.assertEqual(healthy.request.payload["deadline_unix_ms"], clock[0] + 15_000)
        self.assertEqual(len(result.federation.failed_routes), 4)
        settle.assert_called_once()
        self.assertEqual(settle.call_args.args, (operation,))
        self.assertTrue(settle.call_args.kwargs["succeeded"])
        self.assertIs(settle.call_args.kwargs["response"], healthy.response)

    def test_builds_exact_scope_seal_request_and_federates_accepted_response(self) -> None:
        source, resolution = _resolved_external_route()
        preparation = RelevanceLanePreparation.ready(_facts(source, operation=1))

        with patch(
            "branespace.app.services.relevance.query.coordinator.invoke_relevance_query",
            side_effect=_accepted_invocation,
        ) as invoke:
            result = coordinate_relevance_query(
                app_home=unittest.mock.ANY,
                plugin_source_roots=(),
                mounted_runtime=unittest.mock.ANY,
                context=_context(),
                routes=(
                    RelevanceCoordinationRouteInput(
                        source_plugin_id=source.source_plugin_id,
                        resolution=resolution,
                        resolve_facts=lambda _route: preparation,
                    ),
                ),
                max_results=8,
                resolve_invocation_lane=_lane_resolver(),
            )

        self.assertEqual(invoke.call_count, 1)
        lane = result.lanes[0]
        self.assertIs(lane.state, RelevanceCoordinationLaneState.RESPONSE_ACCEPTED)
        assert lane.request is not None
        route = lane.request.payload["route"]
        self.assertEqual(route["settings"], {"kind": "revision", "revision": "settings-9"})
        self.assertEqual(route["connection"]["binding_digest"], _sha("e"))
        self.assertEqual(route["authority_binding_digest"], _sha("b"))
        self.assertEqual(route["privacy_scope_digest"], _sha("c"))
        self.assertEqual(route["tenant_scope_digest"], _sha("d"))
        self.assertEqual(
            lane.request.authority_scope.payload["disclosure"],
            {
                "class": "query_content",
                "modality": "text",
                "material_class": "conversation.completed_content",
            },
        )
        self.assertNotIn("Acme renewal risk", repr(lane.request.authority_scope.payload))
        self.assertEqual(
            lane.request.operation_seal.payload["route_digest"],
            route["route_digest"],
        )
        validate_relevance_query_request_for_grant(
            lane.request,
            _facts(source, operation=1).resolve_scoped_grant(lane.request.authority_scope),
        )
        self.assertEqual(result.federation.state, "complete")
        self.assertEqual(len(result.federation.participating_routes), 1)

    def test_missing_preparation_and_grant_are_explicit_failed_routes(self) -> None:
        source, resolution = _resolved_external_route()
        unavailable = RelevanceLanePreparation.unavailable(
            RelevanceLanePreparationState.PRIVACY_SCOPE_UNAVAILABLE
        )
        grant_missing = RelevanceLanePreparation.ready(
            _facts(source, operation=2, grant_available=False)
        )

        for preparation, expected_reason, has_request_digest in (
            (unavailable, "relevance.privacy_scope_unavailable", False),
            (grant_missing, "relevance.scoped_grant_unavailable", True),
        ):
            with (
                self.subTest(reason=expected_reason),
                patch(
                    "branespace.app.services.relevance.query.coordinator.invoke_relevance_query"
                ) as invoke,
            ):
                result = coordinate_relevance_query(
                    app_home=unittest.mock.ANY,
                    plugin_source_roots=(),
                    mounted_runtime=unittest.mock.ANY,
                    context=_context(),
                    routes=(
                        RelevanceCoordinationRouteInput(
                            source_plugin_id=source.source_plugin_id,
                            resolution=resolution,
                            resolve_facts=lambda _route, value=preparation: value,
                        ),
                    ),
                    max_results=8,
                    resolve_invocation_lane=None,
                )

            invoke.assert_not_called()
            self.assertEqual(result.federation.state, "unavailable")
            failed = result.federation.failed_routes[0]
            self.assertEqual(failed["failure_code"], expected_reason)
            self.assertEqual("request_route_digest" in failed, has_request_digest)
            self.assertEqual(
                failed["route_coordinate_digest"],
                resolution.sealed_route.operation_route_digest,
            )

    def test_not_declared_and_nonparticipating_routes_are_preserved(self) -> None:
        not_declared_source = _source(semantic_facets=(), routes=(), authority=None)
        not_declared = resolve_relevance_route(
            source=not_declared_source,
            selected_authority=None,
        )
        authority = _authority()
        nonparticipating_source = _source(
            authority=authority,
            routes=(
                _route("local", RelevanceRouteKind.HOST_LOCAL_PROJECTION),
                _route("remote", RelevanceRouteKind.NOT_PARTICIPATING),
            ),
        )
        nonparticipating = resolve_relevance_route(
            source=nonparticipating_source,
            selected_authority=_selected(authority, "remote", "settings-10"),
        )

        result = coordinate_relevance_query(
            app_home=unittest.mock.ANY,
            plugin_source_roots=(),
            mounted_runtime=unittest.mock.ANY,
            context=_context(),
            routes=(
                RelevanceCoordinationRouteInput(
                    source_plugin_id="other.records",
                    resolution=replace(
                        not_declared,
                    ),
                ),
                RelevanceCoordinationRouteInput(
                    source_plugin_id=nonparticipating_source.source_plugin_id,
                    resolution=nonparticipating,
                ),
            ),
            max_results=8,
            resolve_invocation_lane=None,
        )

        self.assertEqual(
            {lane.state for lane in result.lanes},
            {
                RelevanceCoordinationLaneState.NOT_DECLARED,
                RelevanceCoordinationLaneState.NOT_PARTICIPATING,
            },
        )
        self.assertEqual(len(result.federation.nonparticipating_routes), 1)
        self.assertEqual(result.federation.state, "unavailable")

    def test_missing_persistent_invocation_lane_fails_before_dispatch(self) -> None:
        source, resolution = _resolved_external_route()

        with patch(
            "branespace.app.services.relevance.query.coordinator.invoke_relevance_query"
        ) as invoke:
            result = coordinate_relevance_query(
                app_home=unittest.mock.ANY,
                plugin_source_roots=(),
                mounted_runtime=unittest.mock.ANY,
                context=_context(),
                routes=(
                    RelevanceCoordinationRouteInput(
                        source_plugin_id=source.source_plugin_id,
                        resolution=resolution,
                        resolve_facts=lambda _route: RelevanceLanePreparation.ready(
                            _facts(source, operation=7)
                        ),
                    ),
                ),
                max_results=8,
                resolve_invocation_lane=None,
            )

        invoke.assert_not_called()
        self.assertIs(
            result.lanes[0].state,
            RelevanceCoordinationLaneState.PREPARATION_UNAVAILABLE,
        )
        self.assertEqual(
            result.federation.failed_routes[0]["failure_code"],
            "relevance.invocation_lane_unavailable",
        )

    def test_invocations_fan_out_concurrently_with_distinct_resolved_lanes(self) -> None:
        first_source, first_resolution = _resolved_external_route(
            source_plugin_id="example.alpha_records"
        )
        second_source, second_resolution = _resolved_external_route(
            source_plugin_id="example.beta_records"
        )
        rendezvous = Barrier(2, timeout=1.0)
        lane_ids: set[int] = set()
        lane_ids_lock = Lock()

        def concurrent_invocation(**kwargs: object) -> RelevanceQueryInvocationResult:
            with lane_ids_lock:
                lane_ids.add(id(kwargs["invocation_lane"]))
            rendezvous.wait()
            time.sleep(0.05)
            return _accepted_invocation(**kwargs)

        started = time.monotonic()
        with patch(
            "branespace.app.services.relevance.query.coordinator.invoke_relevance_query",
            side_effect=concurrent_invocation,
        ):
            result = coordinate_relevance_query(
                app_home=unittest.mock.ANY,
                plugin_source_roots=(),
                mounted_runtime=unittest.mock.ANY,
                context=_context(),
                routes=(
                    RelevanceCoordinationRouteInput(
                        source_plugin_id=first_source.source_plugin_id,
                        resolution=first_resolution,
                        resolve_facts=lambda _route: RelevanceLanePreparation.ready(
                            _facts(first_source, operation=3)
                        ),
                    ),
                    RelevanceCoordinationRouteInput(
                        source_plugin_id=second_source.source_plugin_id,
                        resolution=second_resolution,
                        resolve_facts=lambda _route: RelevanceLanePreparation.ready(
                            _facts(second_source, operation=4)
                        ),
                    ),
                ),
                max_results=8,
                resolve_invocation_lane=_lane_resolver(),
                max_concurrency=2,
            )
        elapsed = time.monotonic() - started

        self.assertLess(elapsed, 0.5)
        self.assertEqual(len(lane_ids), 2)
        self.assertEqual(
            [lane.source_plugin_id for lane in result.lanes],
            ["example.alpha_records", "example.beta_records"],
        )
        self.assertTrue(
            all(
                lane.state is RelevanceCoordinationLaneState.RESPONSE_ACCEPTED
                for lane in result.lanes
            )
        )

    def test_reused_operation_coordinates_fence_every_affected_lane(self) -> None:
        first_source, first_resolution = _resolved_external_route(
            source_plugin_id="example.alpha_records"
        )
        second_source, second_resolution = _resolved_external_route(
            source_plugin_id="example.beta_records"
        )

        with patch(
            "branespace.app.services.relevance.query.coordinator.invoke_relevance_query"
        ) as invoke:
            result = coordinate_relevance_query(
                app_home=unittest.mock.ANY,
                plugin_source_roots=(),
                mounted_runtime=unittest.mock.ANY,
                context=_context(),
                routes=(
                    RelevanceCoordinationRouteInput(
                        source_plugin_id=first_source.source_plugin_id,
                        resolution=first_resolution,
                        resolve_facts=lambda _route: RelevanceLanePreparation.ready(
                            _facts(first_source, operation=8)
                        ),
                    ),
                    RelevanceCoordinationRouteInput(
                        source_plugin_id=second_source.source_plugin_id,
                        resolution=second_resolution,
                        resolve_facts=lambda _route: RelevanceLanePreparation.ready(
                            _facts(second_source, operation=8)
                        ),
                    ),
                ),
                max_results=8,
                resolve_invocation_lane=_lane_resolver(),
                max_concurrency=2,
            )

        invoke.assert_not_called()
        self.assertEqual(len(result.federation.failed_routes), 2)
        self.assertEqual(
            {item["failure_code"] for item in result.federation.failed_routes},
            {"relevance.operation_coordinates_reused"},
        )

    def test_one_lane_timeout_yields_partial_federation_without_losing_success(self) -> None:
        first_source, first_resolution = _resolved_external_route(
            source_plugin_id="example.alpha_records"
        )
        second_source, second_resolution = _resolved_external_route(
            source_plugin_id="example.beta_records"
        )

        def mixed_invocation(**kwargs: object) -> RelevanceQueryInvocationResult:
            request = kwargs["request"]
            if request.payload["route"]["source_plugin_id"] == "example.beta_records":
                time.sleep(0.05)
                return RelevanceQueryInvocationResult(
                    state=RelevanceQueryInvocationState.DEADLINE_EXCEEDED,
                    reason=RelevanceQueryInvocationReason.DEADLINE_EXCEEDED,
                )
            return _accepted_invocation(**kwargs)

        with patch(
            "branespace.app.services.relevance.query.coordinator.invoke_relevance_query",
            side_effect=mixed_invocation,
        ):
            result = coordinate_relevance_query(
                app_home=unittest.mock.ANY,
                plugin_source_roots=(),
                mounted_runtime=unittest.mock.ANY,
                context=_context(),
                routes=(
                    RelevanceCoordinationRouteInput(
                        source_plugin_id=first_source.source_plugin_id,
                        resolution=first_resolution,
                        resolve_facts=lambda _route: RelevanceLanePreparation.ready(
                            _facts(first_source, operation=5)
                        ),
                    ),
                    RelevanceCoordinationRouteInput(
                        source_plugin_id=second_source.source_plugin_id,
                        resolution=second_resolution,
                        resolve_facts=lambda _route: RelevanceLanePreparation.ready(
                            _facts(second_source, operation=6)
                        ),
                    ),
                ),
                max_results=8,
                resolve_invocation_lane=_lane_resolver(),
                max_concurrency=2,
            )

        self.assertEqual(result.federation.state, "partial")
        self.assertEqual(len(result.federation.participating_routes), 1)
        self.assertEqual(len(result.federation.failed_routes), 1)
        self.assertEqual(
            result.federation.failed_routes[0]["failure_code"],
            "relevance.invocation.deadline_exceeded",
        )


if __name__ == "__main__":
    unittest.main()
