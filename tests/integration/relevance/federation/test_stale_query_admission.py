"""Real query membrane and SQLite receipts around a changing source snapshot."""

import sqlite3
import unittest
from contextlib import contextmanager
from dataclasses import replace
from threading import Event, current_thread
from types import SimpleNamespace
from unittest.mock import patch

from fastapi.testclient import TestClient

from branespace.app.server.features.relevance_federation import AppRelevanceFederationEndpoint
from branespace.app.server.features.spatial_semantic_neighborhoods.relevance import (
    AppRelevanceMessageNeighborhoodEndpoint,
)
from branespace.app.services.relevance.query import settlement
from branespace.app.services.relevance.query.admission import relevance_lane_is_proved_busy
from branespace.app.services.relevance.query.coordinator import (
    RelevanceCoordinationContext,
    RelevanceCoordinationLaneState,
    RelevanceCoordinationResult,
    RelevanceLanePreparation,
    RelevanceLanePreparationState,
    _build_relevance_request,
    build_relevance_query_authority_scope_for_caller,
)
from branespace.app.services.relevance.query.federation import RelevanceFederationState
from branespace.app.services.relevance.query.invocations import (
    RelevanceQueryInvocationReason,
    RelevanceQueryInvocationResult,
    RelevanceQueryInvocationState,
)
from branespace.app.services.relevance.query.preparation import ProductionRelevanceQueryService
from branespace.app.services.relevance.sources.catalog import _DiscoveredRoute
from branespace.app.services.relevance.sources.routes import resolve_relevance_route
from branespace.data_layer.sqlite.database.manager import (
    database_path,
)
from branespace.data_layer.sqlite.operational_failures.store import SQLiteOperationalFailureStore
from branespace.data_layer.sqlite.relevance.queries.store import SQLiteRelevanceQueryOperationStore
from branespace.kernel.domain.extensions.relevance_declarations import (
    RelevanceQueryMode,
    RelevanceRouteKind,
)
from branespace.kernel.domain.relevance.query_operations import (
    RelevanceQueryOperationKind,
    RelevanceQueryOperationState,
    RelevanceQueryOperationValidationError,
)
from branespace.kernel.domain.relevance.query_v1 import RelevanceQueryRequest
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.ports.substrate.transactions import (
    TransactionCommitOutcomeUnknownError,
    TransactionRollbackOutcomeUnknownError,
)
from branespace.surfaces.http.application.asgi import create_asgi_app
from tests.integration.relevance.context import test_message_workflow as message_fixture
from tests.integration.relevance.federation.test_http import _route_app
from tests.support.substrate.home import sqlite_storage_provider
from tests.unit.app.server.test_relevance_federation_composition import _accepted_result
from tests.unit.app.services.relevance._invocation_execution_fixture import local_execution_binding
from tests.unit.app.services.relevance._route_fixtures import (
    authority_declaration,
    mounted_runtime,
    runtime_support,
    selected,
    selection,
    source,
)
from tests.unit.app.services.relevance.test_coordinator import _facts
from tests.unit.app.services.relevance.test_preparation import _query_response_for


class StaleQueryAdmissionTests(unittest.TestCase):
    setUpClass = classmethod(message_fixture.MessageRelevanceWorkflowTests.setUpClass.__func__)
    tearDownClass = classmethod(
        message_fixture.MessageRelevanceWorkflowTests.tearDownClass.__func__
    )
    event = message_fixture.MessageRelevanceWorkflowTests.event
    message = message_fixture.MessageRelevanceWorkflowTests.message

    def setUp(self):
        message_fixture.MessageRelevanceWorkflowTests.setUp(self)
        self.message(self.focus, "Current focus")
        self.admissions = 0
        self.operations = []
        self.dispatched = []
        self.checked = []
        self.now = 1_800_000_000_000
        self.current = lambda admission, _check: admission > 1
        self.grant_current = True
        authority = authority_declaration()
        self.source = source(authority=authority)

        def handler(envelope, _context):
            request = RelevanceQueryRequest.from_payload(to_json_compatible(envelope.payload))
            self.dispatched.append(request)
            return to_json_compatible(_query_response_for(request).payload)

        mounted = mounted_runtime(
            app_home=self.home,
            storage_provider=sqlite_storage_provider(self.home),
            handler=handler,
            supports=(
                runtime_support(
                    authority_kind="core_local",
                    route_kind=RelevanceRouteKind.HOST_LOCAL_PROJECTION,
                    query_mode=RelevanceQueryMode.AUTHORITY_QUERY,
                ),
            ),
        )
        self.resolution = resolve_relevance_route(
            source=self.source,
            selected_authority=selected(authority, "local", None),
            mounted_runtime=mounted,
            provider_selection=selection(
                query_mode=RelevanceQueryMode.AUTHORITY_QUERY, data_egress_class="local_process"
            ),
        )
        self.service = ProductionRelevanceQueryService(
            app_home=self.home,
            plugin_source_roots=(),
            mounted_runtime=mounted,
            now_unix_ms=lambda: self.now,
        )
        provider = self.resolution.sealed_route.provider
        self.binding = local_execution_binding(
            self.home,
            provider_plugin_id=provider.provider_plugin_id,
            plugin_version=provider.provider_plugin_version,
            manifest_digest=provider.provider_manifest_digest,
            runtime_artifact_revision=provider.provider_runtime_artifact_revision,
            embed_calls=[],
        )
        for name, callback in (
            ("_discover_routes", self.discover),
            ("_prepare_query_lane", self.prepare),
        ):
            replacement = patch.object(self.service, name, side_effect=callback)
            replacement.start()
            self.addCleanup(replacement.stop)
        self.addCleanup(self.service._settlement_recovery.stop)

    def discover(self, **_):
        self.admissions += 1
        return (
            _DiscoveredRoute(source=self.source, resolution=self.resolution, active_grant=object()),
        )

    def prepare(self, _route, *, focus, deadline_ceiling_unix_ms=None):
        operation = self.service._create_operation(
            kind=RelevanceQueryOperationKind.QUERY,
            sealed_route=self.resolution.sealed_route,
            focus_digest=focus.focus_digest,
            focus_session_id=focus.focus_session_id,
        )
        admission = self.admissions
        checks = 0

        def current(*_):
            nonlocal checks
            checks += 1
            self.checked.append((admission, checks))
            return self.current(admission, checks)

        facts = replace(
            _facts(self.source, operation=1),
            connection_binding_digest=None,
            operation_id=operation.operation_id,
            operation_nonce=operation.operation_nonce,
            deadline_unix_ms=self.now + 15_000,
            route_is_current=current,
            response_is_current=lambda *_: True,
            grant_is_current=lambda _: self.grant_current,
            local_execution_binding=self.binding,
        )
        request = _build_relevance_request(
            context=RelevanceCoordinationContext(
                caller_plugin_id="ai.branespace.shell.spatial",
                purpose_id="spatial.conversation.relevance.v1",
                focus=focus.context_focus,
            ),
            sealed_route=self.resolution.sealed_route,
            facts=facts,
            max_results=4,
        )
        operation = self.service._bind_operation_scope(
            operation, authority_scope=request.authority_scope
        )
        self.operations.append(operation)
        facts = replace(
            facts,
            consume_operation_nonce=lambda nonce: self.service._consume_operation_nonce(
                operation, nonce=nonce, authority_scope=request.authority_scope
            ),
        )
        return RelevanceLanePreparation.ready(facts), operation

    def _create(self):
        return self.service._create_operation(
            kind=RelevanceQueryOperationKind.QUERY,
            sealed_route=self.resolution.sealed_route,
            focus_digest="sha256:" + "c" * 64,
            focus_session_id=self.focus,
        )

    def _scope(self):
        facts = _facts(self.source, operation=1)
        return build_relevance_query_authority_scope_for_caller(
            caller_plugin_id="ai.branespace.shell.spatial",
            purpose_id="spatial.conversation.relevance.v1",
            sealed_route=self.resolution.sealed_route,
            query=facts.query,
            authority_binding_digest=facts.authority_binding_digest,
            privacy_scope_digest=facts.privacy_scope_digest,
            tenant_scope_digest=facts.tenant_scope_digest,
            connection_binding_digest=None,
            corpus_id=facts.corpus_id,
        )

    def query(self):
        return self.service.query(
            focus_session_id=self.focus,
            focus_turn_id=None,
            max_results=4,
            caller_coordinate="local-node:test",
        )

    def receipts(self):
        store = SQLiteRelevanceQueryOperationStore(self.connection)
        return [store.get(operation.operation_id) for operation in self.operations]

    def test_database_setup_failure_settles_without_uncertainty_and_next_query_recovers(self):
        self.current = lambda *_: True
        binding = self.binding

        def unavailable(*_):
            raise RuntimeError("local database setup unavailable")

        self.binding = replace(binding, open_provider_database=unavailable)
        result = self.query()
        self.assertEqual(result.lanes[0].reason_code, "relevance.invocation.provider_failed")
        self.assertEqual(self.dispatched, [])
        (receipt,) = self.receipts()
        self.assertEqual(receipt.state, RelevanceQueryOperationState.FAILED)
        self.assertIsNone(receipt.nonce_consumed_at)
        self.assertEqual(SQLiteOperationalFailureStore(self.connection).active_count(), 0)
        self.binding = binding
        self.assertEqual(self.query().federation.state, RelevanceFederationState.COMPLETE)
        self.assertEqual(len(self.dispatched), 1)
        self.assertEqual(self.receipts()[1].state, RelevanceQueryOperationState.SUCCEEDED)
        self.assertEqual(SQLiteOperationalFailureStore(self.connection).active_count(), 0)

    def test_setup_cannot_admit_provider_after_deadline_or_grant_revocation(self):
        self.current = lambda *_: True
        binding = self.binding
        for cutoff in ("deadline", "grant"):
            with self.subTest(cutoff=cutoff):
                self.grant_current = True

                def cutoff_during_setup(*args, cutoff=cutoff):
                    database = binding.open_provider_database(*args)
                    if cutoff == "deadline":
                        self.now += 16_000
                    else:
                        self.grant_current = False
                    return database

                self.binding = replace(binding, open_provider_database=cutoff_during_setup)
                self.query()
                receipt = self.receipts()[-1]
                self.assertEqual(receipt.state, RelevanceQueryOperationState.FAILED)
                self.assertIsNone(receipt.nonce_consumed_at)
                self.assertEqual(self.dispatched, [])
                self.assertEqual(SQLiteOperationalFailureStore(self.connection).active_count(), 0)

    def test_stale_snapshot_is_readmitted_once_after_durable_nondispatch(self):
        result = self.query()
        self.assertEqual(self.admissions, 2)
        self.assertEqual(len(self.dispatched), 1)
        self.assertEqual(result.federation.state, RelevanceFederationState.COMPLETE)
        first, second = self.receipts()
        self.assertEqual(first.state, RelevanceQueryOperationState.FAILED)
        self.assertIsNone(first.nonce_consumed_at)
        self.assertEqual(second.state, RelevanceQueryOperationState.SUCCEEDED)
        self.assertNotEqual(first.operation_nonce, second.operation_nonce)
        self.assertFalse(result.lanes[0].source_refresh_required)

    def test_repeated_drift_is_bounded_and_preserves_failure(self):
        self.current = lambda *_: False
        result = self.query()
        self.assertEqual(self.admissions, 2)
        self.assertEqual(self.dispatched, [])
        self.assertTrue(result.source_refresh_pending)
        self.assertEqual(
            result.lanes[0].reason_code, "relevance.invocation.source_no_longer_current"
        )
        self.assertTrue(
            all(record.state is RelevanceQueryOperationState.FAILED for record in self.receipts())
        )

    def test_postdispatch_same_reason_is_never_readmitted(self):
        self.current = lambda _admission, check: check == 1
        result = self.query()
        self.assertEqual(self.admissions, 1)
        self.assertEqual(len(self.dispatched), 1)
        self.assertFalse(result.lanes[0].source_refresh_required)
        self.assertEqual(self.receipts()[0].state, RelevanceQueryOperationState.RESPONSE_REJECTED)

    def test_failed_settlement_does_not_authorize_another_admission(self):
        with patch.object(self.service, "_settle_query_operation"):
            result = self.query()
        self.assertTrue(result.lanes[0].source_refresh_required)
        self.assertFalse(result.source_refresh_pending)
        self.assertEqual(self.admissions, 1)
        self.assertEqual(self.dispatched, [])
        self.assertEqual(self.receipts()[0].state, RelevanceQueryOperationState.PREPARED)

    def test_deadline_is_not_extended_by_repreparation(self):
        def current(admission, _check):
            if admission == 1:
                self.now += 10_000
                return False
            return True

        self.current = current
        original_deadline = self.now + 15_000
        self.query()
        self.assertEqual(self.dispatched[0].payload["deadline_unix_ms"], original_deadline)
        self.assertEqual(
            self.service._prepare_query_lane.call_args.kwargs["deadline_ceiling_unix_ms"],
            original_deadline,
        )

    def test_expired_admission_is_not_repeated(self):
        def current(*_):
            self.now += 16_000
            return False

        self.current = current
        self.query()
        self.assertEqual(self.admissions, 1)
        self.assertEqual(self.dispatched, [])

    def test_new_admission_rechecks_grants(self):
        def current(admission, _check):
            if admission == 1:
                self.grant_current = False
                return False
            return True

        self.current = current
        result = self.query()
        self.assertEqual(self.admissions, 2)
        self.assertEqual(self.dispatched, [])
        self.assertEqual(
            result.lanes[0].reason_code, "relevance.invocation.grant_no_longer_current"
        )

    def test_mixed_or_uncertain_work_never_invites_readmission(self):
        self.current = lambda *_: False
        stale = self.service._query_once(
            focus_session_id=self.focus,
            focus_turn_id=None,
            max_results=4,
            caller_coordinate="local-node:test",
        )
        lane = stale.lanes[0]
        accepted = replace(
            lane,
            state=RelevanceCoordinationLaneState.RESPONSE_ACCEPTED,
            response=_query_response_for(lane.request),
            reason_code=None,
            source_refresh_required=False,
            completion_proven=True,
        )
        for changed in (
            accepted,
            replace(lane, source_refresh_required=False),
            replace(lane, reason_code="relevance.invocation.provider_failed"),
            replace(lane, completion_proven=True),
            replace(lane, state=RelevanceCoordinationLaneState.PREPARATION_UNAVAILABLE),
            replace(lane, route_kind=RelevanceRouteKind.AUTHORITY_LOCAL_PROVIDER),
        ):
            with (
                self.subTest(lane=changed),
                patch.object(
                    self.service,
                    "_query_once",
                    return_value=RelevanceCoordinationResult(
                        lanes=(lane, changed), federation=stale.federation
                    ),
                ) as once,
            ):
                self.query()
                once.assert_called_once()

    def _mixed_result(self, stale):
        completed = _accepted_result()
        return replace(
            stale,
            lanes=(*completed.lanes, *stale.lanes),
            federation=replace(
                completed.federation,
                state=RelevanceFederationState.PARTIAL,
                failed_routes=stale.federation.failed_routes,
            ),
        )

    def test_mixed_http_marks_proved_source_drift_pending_without_repeating_completed_lane(self):
        self.current = lambda *_: False
        stale = self.service._query_once(
            focus_session_id=self.focus,
            focus_turn_id=None,
            max_results=4,
            caller_coordinate="local-node:test",
        )
        mixed = self._mixed_result(stale)
        original_receipt = self.receipts()[0]
        with patch.object(self.service, "_query_once", return_value=mixed) as once:
            response = self.post()
        self.assertEqual(response.status_code, 200, response.text)
        payload = response.json()
        self.assertEqual(payload["state"], "partial")
        self.assertEqual(
            payload["routes"]["failed"][0]["failure_code"], "relevance.source_refresh_pending"
        )
        self.assertEqual(
            payload["routes"]["participating"],
            [to_json_compatible(route) for route in mixed.federation.participating_routes],
        )
        self.assertEqual(
            payload["results"], [to_json_compatible(item) for item in mixed.federation.results]
        )
        self.assertEqual(self.receipts()[0], original_receipt)
        self.assertEqual(
            original_receipt.failure_code, "relevance.invocation.source_no_longer_current"
        )
        self.assertIsNone(original_receipt.nonce_consumed_at)
        self.assertEqual(self.dispatched, [])
        once.assert_called_once()

    def test_mixed_http_public_reason_without_private_proof_stays_failed(self):
        self.current = lambda *_: False
        stale = self.service._query_once(
            focus_session_id=self.focus,
            focus_turn_id=None,
            max_results=4,
            caller_coordinate="local-node:test",
        )
        unproved = replace(stale, lanes=(replace(stale.lanes[0], source_refresh_required=False),))
        with patch.object(
            self.service, "_query_once", return_value=self._mixed_result(unproved)
        ) as once:
            response = self.post()
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(
            response.json()["routes"]["failed"][0]["failure_code"],
            "relevance.invocation.source_no_longer_current",
        )
        once.assert_called_once()

    def test_mixed_http_lost_settlement_or_postdispatch_drift_never_becomes_pending(self):
        for case in ("lost_settlement", "postdispatch"):
            with self.subTest(case=case):
                self.current = (
                    (lambda *_: False)
                    if case == "lost_settlement"
                    else (lambda _admission, check: check == 1)
                )
                with patch.object(
                    self.service,
                    "_settle_query_operation",
                    wraps=self.service._settle_query_operation if case == "postdispatch" else None,
                ):
                    stale = self.service._query_once(
                        focus_session_id=self.focus,
                        focus_turn_id=None,
                        max_results=4,
                        caller_coordinate="local-node:test",
                    )
                with patch.object(
                    self.service, "_query_once", return_value=self._mixed_result(stale)
                ) as once:
                    response = self.post()
                self.assertEqual(response.status_code, 200, response.text)
                self.assertEqual(
                    response.json()["routes"]["failed"][0]["failure_code"],
                    "relevance.invocation.source_no_longer_current",
                )
                once.assert_called_once()
                # Release the fixture's deliberately unsettled route before
                # creating the independent post-dispatch case.
                if case == "lost_settlement":
                    self.service._settle_query_operation(
                        self.operations[-1],
                        provider_plugin_id=self.resolution.sealed_route.provider.provider_plugin_id,
                        succeeded=False,
                        failure_code="relevance.invocation.source_no_longer_current",
                    )

    def test_proved_drift_and_only_predispatch_waits_return_pending_without_readmission(self):
        self.current = lambda *_: False
        stale = self.service._query_once(
            focus_session_id=self.focus,
            focus_turn_id=None,
            max_results=4,
            caller_coordinate="local-node:test",
        )
        for reason in ("relevance.query_busy", "relevance.indexing_pending"):
            with self.subTest(reason=reason):
                waiting = replace(
                    stale.lanes[0],
                    source_plugin_id="example.waiting",
                    authority_id="example.waiting/local",
                    state=RelevanceCoordinationLaneState.PREPARATION_UNAVAILABLE,
                    reason_code=reason,
                    request=None,
                    source_refresh_required=False,
                )
                combined = replace(stale, lanes=(*stale.lanes, waiting))
                with patch.object(self.service, "_query_once", return_value=combined) as once:
                    response = self.post()
                self.assertEqual(response.status_code, 425, response.text)
                self.assertEqual(response.json(), {"detail": "relevance.source_refresh_pending"})
                once.assert_called_once()
        self.assertEqual(self.dispatched, [])

    def test_proved_drift_never_turns_another_unknown_lane_into_global_pending(self):
        self.current = lambda *_: False
        stale = self.service._query_once(
            focus_session_id=self.focus,
            focus_turn_id=None,
            max_results=4,
            caller_coordinate="local-node:test",
        )
        unknown = replace(
            stale.lanes[0],
            source_plugin_id="example.unknown",
            authority_id="example.unknown/local",
            reason_code="relevance.invocation.provider_failed",
            source_refresh_required=False,
        )
        mixed = replace(stale, lanes=(*stale.lanes, unknown))
        with patch.object(self.service, "_query_once", return_value=mixed) as once:
            response = self.post()
        self.assertEqual(response.status_code, 503, response.text)
        once.assert_called_once()

    def test_proved_drift_cannot_relabel_a_different_public_request_route(self):
        self.current = lambda *_: False
        stale = self.service._query_once(
            focus_session_id=self.focus,
            focus_turn_id=None,
            max_results=4,
            caller_coordinate="local-node:test",
        )
        mixed = self._mixed_result(stale)
        mismatched = replace(
            mixed,
            federation=replace(
                mixed.federation,
                failed_routes=(
                    {
                        **mixed.federation.failed_routes[0],
                        "request_route_digest": "sha256:" + "f" * 64,
                    },
                ),
            ),
        )
        with patch.object(self.service, "_query_once", return_value=mismatched):
            response = self.post()
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(
            response.json()["routes"]["failed"][0]["failure_code"],
            "relevance.invocation.source_no_longer_current",
        )

    def _occupy_invocation_lane(self):
        entered = Event()
        release = Event()
        workers = []

        def blocked():
            workers.append(current_thread())
            entered.set()
            release.wait(10)
            return RelevanceQueryInvocationResult(
                state=RelevanceQueryInvocationState.UNAVAILABLE,
                reason=RelevanceQueryInvocationReason.PROVIDER_INVOCATION_IN_FLIGHT,
            )

        lane = self.service._query_invocation_lane(self.resolution.sealed_route)
        lane.invoke(blocked, deadline_seconds=0.001)
        self.assertTrue(entered.wait(1))

        def cleanup():
            release.set()
            for worker in workers:
                worker.join(1)
                self.assertFalse(worker.is_alive())

        self.addCleanup(cleanup)
        self.current = lambda *_: True

    def test_occupied_invocation_lane_returns_busy_without_retry_or_nonce_dispatch(self):
        self._occupy_invocation_lane()
        response = self.post()
        self.assertEqual(response.status_code, 429, response.text)
        self.assertEqual(response.json(), {"detail": "relevance.query_busy"})
        self.assertEqual(self.admissions, 1)
        self.assertEqual(self.dispatched, [])
        receipt = self.receipts()[0]
        self.assertEqual(receipt.state, RelevanceQueryOperationState.FAILED)
        self.assertIsNone(receipt.nonce_consumed_at)
        self.assertEqual(receipt.failure_code, "relevance.invocation.provider_invocation_in_flight")

    def test_message_http_occupied_lane_has_the_same_proved_busy_contract(self):
        self.source = replace(
            self.source, source_plugin_id=message_fixture.MESSAGE_SOURCE_PLUGIN_ID
        )
        self.resolution = resolve_relevance_route(
            source=self.source,
            selected_authority=selected(self.source.authority, "local", None),
            mounted_runtime=self.service._mounted_runtime,
            provider_selection=selection(
                query_mode=RelevanceQueryMode.AUTHORITY_QUERY, data_egress_class="local_process"
            ),
        )
        self._occupy_invocation_lane()
        response = self.post(message=True)
        self.assertEqual(response.status_code, 429, response.text)
        self.assertEqual(response.json(), {"detail": "relevance.query_busy"})
        self.assertEqual(self.admissions, 1)
        self.assertEqual(self.dispatched, [])
        receipt = self.receipts()[0]
        self.assertEqual(receipt.source_plugin_id, message_fixture.MESSAGE_SOURCE_PLUGIN_ID)
        self.assertEqual(receipt.state, RelevanceQueryOperationState.FAILED)
        self.assertIsNone(receipt.nonce_consumed_at)

    def test_mixed_occupied_lane_is_presented_busy_without_repeating_completed_lane(self):
        self._occupy_invocation_lane()
        busy = self.service._query_once(
            focus_session_id=self.focus,
            focus_turn_id=None,
            max_results=4,
            caller_coordinate="local-node:test",
        )
        original_receipt = self.receipts()[0]
        with patch.object(
            self.service, "_query_once", return_value=self._mixed_result(busy)
        ) as once:
            response = self.post()
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(
            response.json()["routes"]["failed"][0]["failure_code"], "relevance.query_busy"
        )
        once.assert_called_once()
        self.assertEqual(self.receipts()[0], original_receipt)
        self.assertEqual(self.dispatched, [])

    def test_busy_reason_with_different_nonce_or_unknown_receipt_never_defers(self):
        self._occupy_invocation_lane()
        busy = self.service._query_once(
            focus_session_id=self.focus,
            focus_turn_id=None,
            max_results=4,
            caller_coordinate="local-node:test",
        )
        receipt = self.receipts()[0]

        def projection():
            return tuple(
                self.connection.execute(
                    "SELECT * FROM relevance_query_operations WHERE operation_id=?",
                    (receipt.operation_id,),
                ).fetchone()
            )

        for case in ("different_nonce", "outcome_unknown"):
            with self.subTest(case=case):
                self.connection.execute(
                    "UPDATE relevance_query_operations SET operation_nonce = ?, state = ?, "
                    "nonce_consumed_at = ? WHERE operation_id = ?",
                    (
                        "00000000-0000-4000-8000-000000000099"
                        if case == "different_nonce"
                        else receipt.operation_nonce,
                        "outcome_unknown" if case == "outcome_unknown" else "failed",
                        receipt.created_at if case == "outcome_unknown" else None,
                        receipt.operation_id,
                    ),
                )
                before = projection()
                with self.assertRaises(RelevanceQueryOperationValidationError):
                    self.receipts()
                with patch.object(self.service, "_query_once", return_value=busy) as once:
                    response = self.post()
                self.assertEqual(response.status_code, 503, response.text)
                self.assertEqual(projection(), before)
                once.assert_called_once()
                with patch.object(
                    self.service, "_query_once", return_value=self._mixed_result(busy)
                ) as once:
                    response = self.post()
                self.assertEqual(response.status_code, 200, response.text)
                self.assertEqual(
                    response.json()["routes"]["failed"][0]["failure_code"],
                    "relevance.invocation.provider_invocation_in_flight",
                )
                self.assertEqual(projection(), before)
                once.assert_called_once()

    def post(self, *, message=False):
        endpoint = AppRelevanceFederationEndpoint(query_service=self.service)
        services = _route_app(endpoint).state.services
        if message:
            spatial = AppRelevanceMessageNeighborhoodEndpoint(
                app_home=self.home, query_service=self.service
            )
            focus = self.service._read_completed_focus(
                focus_session_id=self.focus, focus_turn_id=None
            )
            # The message adapter's preliminary presentation lookup is not the
            # race under test; its query, receipt, and HTTP handling remain real.
            spatial._coordinates = lambda *_: (focus, None, 1, 1, "fixture")
            services = replace(services, spatial_semantic_neighborhood_endpoint=spatial)
        client = TestClient(create_asgi_app(services=services))
        return client.post(
            "/api/v1/spatial-semantic-neighborhoods/paged-query"
            if message
            else "/api/v1/relevance-federations/query",
            headers={"Authorization": "Bearer relevance-test"},
            json={"focus_session_id": self.focus, "page_size" if message else "max_results": 4},
        )

    def test_http_returns_recovered_result_without_scheduling_another_request(self):
        response = self.post()
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["state"], "complete")
        self.assertEqual(self.admissions, 2)
        self.assertEqual(len(self.dispatched), 1)

    def test_http_exposes_only_proved_nondispatch_as_quiet_pending(self):
        self.current = lambda *_: False
        response = self.post()
        self.assertEqual(response.status_code, 425, response.text)
        self.assertEqual(response.json(), {"detail": "relevance.source_refresh_pending"})
        self.assertEqual(response.headers["retry-after"], "2")
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertEqual(self.admissions, 2)
        self.assertEqual(self.dispatched, [])

    def test_message_http_has_the_same_proved_pending_contract(self):
        self.current = lambda *_: False
        original = self.service.query

        def message_query(**values):
            values.pop("source_plugin_ids", None)
            return original(**values)

        with patch.object(self.service, "query", side_effect=message_query):
            response = self.post(message=True)
        self.assertEqual(response.status_code, 425, response.text)
        self.assertEqual(response.json(), {"detail": "relevance.source_refresh_pending"})
        self.assertEqual(self.admissions, 2)
        self.assertEqual(self.dispatched, [])

    def test_public_reason_without_private_proof_never_returns_pending(self):
        self.current = lambda *_: False
        stale = self.service._query_once(
            focus_session_id=self.focus,
            focus_turn_id=None,
            max_results=4,
            caller_coordinate="local-node:test",
        )
        result = replace(stale, lanes=(replace(stale.lanes[0], source_refresh_required=False),))
        with patch.object(self.service, "_query_once", return_value=result) as once:
            response = self.post()
        self.assertEqual(response.status_code, 503)
        once.assert_called_once()

    def test_lost_settlement_never_returns_pending(self):
        with patch.object(self.service, "_settle_query_operation"):
            response = self.post()
        self.assertEqual(response.status_code, 503)
        self.assertEqual(self.admissions, 1)


class QueryWriteCommitTests(unittest.TestCase):
    setUpClass = classmethod(StaleQueryAdmissionTests.setUpClass.__func__)
    tearDownClass = classmethod(StaleQueryAdmissionTests.tearDownClass.__func__)
    setUp = StaleQueryAdmissionTests.setUp
    event = StaleQueryAdmissionTests.event
    message = StaleQueryAdmissionTests.message
    discover = StaleQueryAdmissionTests.discover
    prepare = StaleQueryAdmissionTests.prepare
    query = StaleQueryAdmissionTests.query
    receipts = StaleQueryAdmissionTests.receipts
    _create = StaleQueryAdmissionTests._create
    _scope = StaleQueryAdmissionTests._scope

    @contextmanager
    def _lost_ack(self, *, commit_number=1, rollback=False):
        """Execute real SQLite boundaries, then lose one local acknowledgement."""
        committed = []
        path = database_path(self.home)

        class FaultConnection(sqlite3.Connection):
            committed_changes = 0
            write_transaction = False

            def execute(self, sql, parameters=()):
                result = super().execute(sql, parameters)
                if sql in {"BEGIN", "BEGIN IMMEDIATE"}:
                    self.write_transaction = sql == "BEGIN IMMEDIATE"
                if sql == "COMMIT" and self.total_changes > self.committed_changes:
                    self.committed_changes = self.total_changes
                    committed.append(sql)
                    if len(committed) == commit_number and not rollback:
                        raise OSError("synthetic acknowledgement loss")
                if sql == "ROLLBACK" and rollback and self.write_transaction:
                    raise OSError("synthetic rollback acknowledgement loss")
                return result

        def open_existing(_path, **_options):
            connection = sqlite3.connect(
                f"{path.as_uri()}?mode=rw", uri=True, autocommit=True, factory=FaultConnection
            )
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA foreign_keys = ON")
            return connection

        with patch(
            "branespace.data_layer.sqlite.database.manager.connect_existing_database",
            open_existing,
        ):
            yield committed

    @contextmanager
    def _capture_creation(self):
        operations = []
        original = SQLiteRelevanceQueryOperationStore.create

        def create(store, **kwargs):
            operation = original(store, **kwargs)
            operations.append(operation)
            return operation

        with patch.object(SQLiteRelevanceQueryOperationStore, "create", create):
            yield operations

    def test_create_lost_commit_settles_exact_prepared_receipt_without_dispatch(self):
        with (
            self._capture_creation() as operations,
            self._lost_ack(),
            self.assertRaises(TransactionCommitOutcomeUnknownError),
        ):
            self._create()
        (attempted,) = operations
        receipt = SQLiteRelevanceQueryOperationStore(self.connection).get(attempted.operation_id)
        self.assertEqual(receipt.state, RelevanceQueryOperationState.FAILED)
        self.assertIsNone(receipt.nonce_consumed_at)
        self.assertEqual(receipt.failure_code, "relevance.preparation_unavailable")
        self.assertFalse(self.service._settlement_recovery.has_custody(attempted.operation_id))
        self.assertEqual(self.dispatched, [])
        # A later independent request can acquire this now-terminal route.
        replacement = self._create()
        self.assertNotEqual(replacement.operation_id, attempted.operation_id)

    def test_create_lost_commit_retains_failed_settlement_for_local_recovery(self):
        with (
            self._capture_creation() as operations,
            self._lost_ack(),
            patch.object(settlement, "settle_query_operation", return_value=False),
            self.assertRaises(TransactionCommitOutcomeUnknownError),
        ):
            self._create()
        (attempted,) = operations
        recovery = self.service._settlement_recovery
        self.assertTrue(recovery.has_custody(attempted.operation_id))
        self.assertEqual(recovery.pending, 1)
        self.assertFalse(recovery.reporting_complete)
        self.assertEqual(recovery.retry_pending(), 1)
        receipt = SQLiteRelevanceQueryOperationStore(self.connection).get(attempted.operation_id)
        self.assertEqual(receipt.state, RelevanceQueryOperationState.FAILED)
        self.assertFalse(recovery.has_custody(attempted.operation_id))
        self.assertEqual(self.dispatched, [])

    def test_create_unconfirmed_rollback_with_missing_row_retains_custody(self):
        with (
            self._lost_ack(rollback=True),
            patch.object(
                SQLiteRelevanceQueryOperationStore,
                "create",
                side_effect=OSError("synthetic insert failure"),
            ) as create,
            self.assertLogs(settlement._LOGGER, level="WARNING"),
            self.assertRaises(TransactionRollbackOutcomeUnknownError),
        ):
            self._create()
        operation_id = create.call_args.kwargs["operation_id"]
        recovery = self.service._settlement_recovery
        self.assertIsNone(SQLiteRelevanceQueryOperationStore(self.connection).get(operation_id))
        self.assertTrue(recovery.has_custody(operation_id))
        self.assertEqual(recovery.pending, 1)
        self.assertFalse(recovery.reporting_complete)
        with self.assertLogs(settlement._LOGGER, level="WARNING"):
            self.assertEqual(recovery.retry_pending(), 1)
        self.assertTrue(recovery.has_custody(operation_id))
        self.assertEqual(self.dispatched, [])

    def test_bind_lost_commit_is_settled_by_preparation_owner(self):
        discovered = _DiscoveredRoute(
            source=self.source,
            resolution=self.resolution,
            authority_scope=self._scope(),
            scope_facts=object(),
            active_grant=object(),
        )
        focus = self.service._read_completed_focus(focus_session_id=self.focus, focus_turn_id=None)
        projection = SimpleNamespace(
            source_coordinate=SimpleNamespace(corpus_revision=1),
            ranking={},
            local_execution_binding=self.binding,
        )
        with (
            self._capture_creation() as operations,
            self._lost_ack(commit_number=2) as committed,
            patch.object(self.service, "_resolve_host_local_projection", return_value=projection),
        ):
            prepared, operation = ProductionRelevanceQueryService._prepare_query_lane(
                self.service, discovered, focus=focus
            )
        self.assertEqual(committed, ["COMMIT"] * 3)
        self.assertEqual(prepared.state, RelevanceLanePreparationState.PREPARATION_UNAVAILABLE)
        self.assertIsNone(operation)
        (attempted,) = operations
        receipt = SQLiteRelevanceQueryOperationStore(self.connection).get(attempted.operation_id)
        self.assertEqual(receipt.state, RelevanceQueryOperationState.FAILED)
        self.assertEqual(receipt.authority_scope_digest, discovered.authority_scope.digest)
        self.assertIsNone(receipt.nonce_consumed_at)
        self.assertFalse(self.service._settlement_recovery.has_custody(attempted.operation_id))
        self.assertEqual(self.dispatched, [])

    def test_nonce_lost_commit_never_dispatches_or_becomes_retryable(self):
        self.current = lambda *_: True
        self.service._recover_prior_runtime_once()
        with self._lost_ack(commit_number=3):
            result = self.query()
        self.assertEqual(self.admissions, 1)
        self.assertEqual(self.dispatched, [])
        self.assertFalse(result.source_refresh_pending)
        lane = result.lanes[0]
        self.assertEqual(lane.reason_code, "relevance.invocation.operation_nonce_unavailable")
        self.assertFalse(relevance_lane_is_proved_busy(result, lane))
        (receipt,) = self.receipts()
        self.assertEqual(receipt.state, RelevanceQueryOperationState.OUTCOME_UNKNOWN)
        self.assertIsNotNone(receipt.nonce_consumed_at)
        self.assertFalse(self.service._settlement_recovery.has_custody(receipt.operation_id))
        self.assertEqual(self.service._proved_undispatched_deferrals(result), ())
