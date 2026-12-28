from __future__ import annotations

import threading
import unittest
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import Mock, patch

from branespace.app.services.governance.connection_context import (
    RuntimeConnectionResolutionError,
)
from branespace.app.services.relevance.query import invocations as invocations_module
from branespace.app.services.relevance.query.invocations import (
    RelevanceProviderInvocationLane,
    RelevanceQueryInvocationReason,
    RelevanceQueryInvocationState,
)
from branespace.app.services.relevance.runtime.context import (
    RelevanceQueryProviderContext,
)
from branespace.kernel.domain.substrate.secrets import SecretValue
from branespace.plugin_api.contracts.relevance.projection_storage_v1 import (
    ProjectionStorageUnavailable,
)
from tests.unit.app.services.relevance._invocation_execution_fixture import (
    local_execution_binding as _local_execution_binding,
)
from tests.unit.app.services.relevance.invocation_fixtures import (
    _NOW_UNIX_MS,
    _SOURCE_PLUGIN_ID,
    SelectedInvocationFixture,
    _invoke_ready,
    _response_for,
    settle_timed_out_invocation_lane,
)


@contextmanager
def _default_connection(connection):
    default = SimpleNamespace(
        available=True,
        connection=connection,
        default_connection_id=connection.connection_id,
    )
    with (
        patch(
            "branespace.app.services.governance.connection_context.queries."
            "resolve_activated_connection_type_in_session",
            return_value=SimpleNamespace(plugin_id=_SOURCE_PLUGIN_ID),
        ),
        patch(
            "branespace.app.services.governance.connection_context.queries."
            "resolve_global_default_connection_in_session",
            return_value=default,
        ),
    ):
        yield


@patch(
    "branespace.app.services.relevance.persistence.provider_query.time",
    new=lambda: _NOW_UNIX_MS / 1000,
)
class RelevanceQueryInvocationTests(SelectedInvocationFixture):
    def test_grouped_authority_failure_cannot_be_retried_or_released(self):
        from branespace.app.services.relevance.query.response_validation import (
            RelevanceQueryOperationAuthority,
        )

        for failure in (False, RuntimeError("observation failed")):
            with self.subTest(failure=type(failure).__name__):
                current = Mock(side_effect=[failure, True])
                guard = RelevanceQueryOperationAuthority(current, lambda: True)
                if isinstance(failure, Exception):
                    with self.assertRaises(RuntimeError):
                        guard()
                else:
                    self.assertFalse(guard())
                self.assertFalse(guard.in_snapshot(object()))
                self.assertFalse(guard.local())
                self.assertEqual(current.call_count, 1)
        guard = RelevanceQueryOperationAuthority(lambda *args: True, lambda: True)
        results = []
        worker = threading.Thread(target=lambda: results.append(guard.in_snapshot(object())))
        worker.start()
        worker.join()
        self.assertEqual(results, [False])
        self.assertFalse(guard.local())

    def test_host_local_vector_route_uses_the_same_specialized_membrane(self) -> None:
        response_box: dict[str, object] = {}
        handler_calls = 0

        def handler(envelope: object, context: object) -> object:
            nonlocal handler_calls
            del envelope
            self.assertIs(type(context), RelevanceQueryProviderContext)
            assert isinstance(context, RelevanceQueryProviderContext)
            self.assertEqual(
                context.operation_binding_context.authority_kind,
                "core_local",
            )
            self.assertIsNone(context.operation_binding_context.connection_type_id)
            with self.assertRaises(RuntimeConnectionResolutionError):
                context.require_default_connection("example.database")
            handler_calls += 1
            return response_box["response"]

        mounted, sealed = self.sealed_route(handler=handler, authority_kind="core")
        request = self.make_request("core")
        response_box["response"] = _response_for(request)

        result = _invoke_ready(mounted, sealed, request)

        self.assertIs(result.state, RelevanceQueryInvocationState.RESPONSE_ACCEPTED)
        self.assertEqual(handler_calls, 1)

    def test_host_local_effects_stop_immediately_when_query_grant_is_revoked(self) -> None:
        response_box: dict[str, object] = {}
        grant_current = [True]
        database_work_calls = 0
        embed_calls: list[tuple[str, ...]] = []

        def handler(_envelope: object, context: object) -> object:
            nonlocal database_work_calls
            database = context.projection_storage
            grant_current[0] = False

            def database_work(private: object) -> object:
                nonlocal database_work_calls
                database_work_calls += 1
                return private.vector_count()

            with self.assertRaises(ProjectionStorageUnavailable):
                database.with_snapshot(database_work)
            with self.assertRaises(RuntimeConnectionResolutionError):
                context.embed_query()
            return response_box["response"]

        mounted, sealed = self.sealed_route(handler=handler, authority_kind="core_query")
        request = self.make_request("core_query")
        response_box["response"] = _response_for(request)
        result = _invoke_ready(
            mounted,
            sealed,
            request,
            revalidate_grant=lambda *_args: grant_current[0],
            local_execution_binding=_local_execution_binding(
                self.provider,
                embed_calls=embed_calls,
            ),
        )

        self.assertIs(result.state, RelevanceQueryInvocationState.UNAVAILABLE)
        self.assertIs(result.reason, RelevanceQueryInvocationReason.GRANT_NO_LONGER_CURRENT)
        self.assertEqual(database_work_calls, 0)
        self.assertEqual(embed_calls, [])

    def external_response_route(self):
        response_box: dict[str, object] = {}

        def handler(_envelope: object, _context: object) -> object:
            return response_box["response"]

        mounted, sealed = self.sealed_route(handler=handler, authority_kind="external")
        request = self.make_request("external")
        return mounted, sealed, request, response_box

    def test_response_revalidation_cannot_race_final_grant_or_handler_release(self) -> None:
        mounted, sealed, request, response_box = self.external_response_route()
        response_box["response"] = _response_for(request)
        grant_current = [True]

        def revoke_during_response(*_args: object) -> bool:
            grant_current[0] = False
            return True

        revoked = _invoke_ready(
            mounted,
            sealed,
            request,
            revalidate_grant=lambda *_args: grant_current[0],
            revalidate_response=revoke_during_response,
        )
        self.assertIs(revoked.state, RelevanceQueryInvocationState.UNAVAILABLE)
        self.assertIs(revoked.reason, RelevanceQueryInvocationReason.GRANT_NO_LONGER_CURRENT)
        self.assertIsNone(revoked.response)

        request = self.make_request("external", nonce_suffix=904)
        response_box["response"] = _response_for(request)
        route_current = [True]
        resolve_handler = invocations_module._relevance_provider_handler_for_invocation

        def resolve_current_handler(*args: object, **kwargs: object):
            if not route_current[0]:
                raise RuntimeError("route changed after response validation")
            return resolve_handler(*args, **kwargs)

        def drift_during_response(*_args: object) -> bool:
            route_current[0] = False
            return True

        with patch.object(
            invocations_module,
            "_relevance_provider_handler_for_invocation",
            side_effect=resolve_current_handler,
        ):
            drifted = _invoke_ready(
                mounted, sealed, request, revalidate_response=drift_during_response
            )
        self.assertIs(drifted.state, RelevanceQueryInvocationState.UNAVAILABLE)
        self.assertIs(drifted.reason, RelevanceQueryInvocationReason.ROUTE_NO_LONGER_CURRENT)
        self.assertIsNone(drifted.response)

    def test_deadline_timeout_leaves_lane_busy_until_the_single_dispatch_settles(self) -> None:
        started, release, settled = threading.Event(), threading.Event(), threading.Event()
        handler_calls = 0
        response_box: dict[str, object] = {}

        def handler(_envelope: object, _context: object) -> object:
            nonlocal handler_calls
            started.set()
            handler_calls += 1
            release.wait(5.0)
            settled.set()
            return response_box["response"]

        mounted, sealed = self.sealed_route(handler=handler, authority_kind="external")
        request = self.make_request("external", deadline_delta_ms=150)
        response_box["response"] = _response_for(request)
        lane = RelevanceProviderInvocationLane()
        nonce_calls = 0

        def consume(_nonce: str) -> bool:
            nonlocal nonce_calls
            nonce_calls += 1
            return True

        try:
            with self.assertLogs(
                "branespace.app.services.relevance.query.diagnostics", level="WARNING"
            ) as captured:
                timed_out = _invoke_ready(
                    mounted, sealed, request, consume_operation_nonce=consume, invocation_lane=lane
                )
            self.assertEqual(len(captured.records), 1)
            self.assertIn(
                f"operation={request.operation_id} stage=caller_wait wait_budget_seconds=0.15",
                captured.records[0].getMessage(),
            )
            self.assertIsNone(captured.records[0].exc_info)
            busy = _invoke_ready(
                mounted, sealed, request, consume_operation_nonce=consume, invocation_lane=lane
            )
            self.assertIs(timed_out.state, RelevanceQueryInvocationState.DEADLINE_EXCEEDED)
            self.assertFalse(timed_out.completion_proven)
            self.assertIs(busy.reason, RelevanceQueryInvocationReason.PROVIDER_INVOCATION_IN_FLIGHT)
            self.assertEqual(handler_calls, 1)
            self.assertEqual(nonce_calls, 1)
        finally:
            settle_timed_out_invocation_lane(
                self, lane=lane, started=started, release=release, settled=settled
            )

    def test_revealed_connection_secret_in_an_otherwise_valid_response_is_rejected(self) -> None:
        context_box: dict[str, object] = {}
        request = self.make_request("external")
        valid_response = _response_for(request)
        secret_value = valid_response["provider_trace"]["algorithm_id"]  # type: ignore[index]

        def handler(_envelope: object, context: object) -> object:
            context_box["context"] = context
            connection = context.require_default_connection("example.database")
            self.assertEqual(connection.require_secret("api_key").reveal(), secret_value)
            return valid_response

        mounted, sealed = self.sealed_route(handler=handler, authority_kind="external")
        vault = SimpleNamespace(read_secret=lambda _ref: SecretValue(secret_value))
        with _default_connection(self.connection):
            result = _invoke_ready(mounted, sealed, request, vault=vault)
            self.assertIs(result.state, RelevanceQueryInvocationState.RESPONSE_INVALID)
            with self.assertRaises(RuntimeConnectionResolutionError):
                context_box["context"].require_default_connection("example.database")


if __name__ == "__main__":
    unittest.main()
