from __future__ import annotations

import threading
import unittest
from dataclasses import replace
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
    RelevanceQueryResponseValidation,
    invoke_relevance_query,
)
from branespace.app.services.relevance.runtime.context import (
    RELEVANCE_QUERY_OPERATION_BINDING_SCHEMA_ID,
    RelevanceQueryOperationBindingContext,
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
    _APP_HOME,
    _NOW_UNIX_MS,
    _SOURCE_PLUGIN_ID,
    SelectedInvocationFixture,
    _invoke_ready,
    _response_for,
    settle_timed_out_invocation_lane,
)


@patch(
    "branespace.app.services.relevance.persistence.provider_query.time",
    new=lambda: _NOW_UNIX_MS / 1000,
)
class RelevanceQueryInvocationTests(SelectedInvocationFixture):
    def test_denial_returned_by_an_invoked_provider_remains_a_provider_failure(self):
        from branespace.kernel.domain.capabilities.provider_failures import (
            CapabilityProviderFailure,
            CapabilityProviderFailureCode,
        )

        request = self.make_request("external")
        denied = CapabilityProviderFailure(CapabilityProviderFailureCode.ACCESS_DENIED)
        handler = Mock(return_value=denied)
        mounted, sealed = self.sealed_route(
            handler=lambda envelope, context: handler(envelope, context),
            authority_kind="external",
        )
        with self.assertLogs("branespace", level="WARNING") as logs:
            result = _invoke_ready(mounted=mounted, sealed=sealed, request=request)
        handler.assert_called_once()
        self.assertIs(result.state, RelevanceQueryInvocationState.PROVIDER_FAILED)
        self.assertIn(
            "phase=provider_result outcome=provider_failed code=access_denied",
            "\n".join(logs.output),
        )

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

    def test_runtime_without_selected_storage_cannot_dispatch_or_consume_nonce(self):
        from tests.unit.app.services.relevance.invocation_fixtures import _sealed_route

        called, nonce = Mock(), Mock(return_value=True)
        mounted, sealed = _sealed_route(
            handler=lambda request, context: called(request, context), authority_kind="core_query"
        )
        result = _invoke_ready(
            mounted=mounted,
            sealed=sealed,
            request=self.make_request("core_query"),
            consume_operation_nonce=nonce,
        )
        self.assertIs(result.reason, RelevanceQueryInvocationReason.ROUTE_NO_LONGER_CURRENT)
        self.assertIs(result.state, RelevanceQueryInvocationState.UNAVAILABLE)
        called.assert_not_called()
        nonce.assert_not_called()

    def test_local_database_setup_failure_does_not_record_provider_dispatch(self) -> None:
        request = self.make_request("core_query")
        handler = Mock(return_value=_response_for(request))
        consume = Mock(return_value=True)
        mounted, sealed = self.sealed_route(
            handler=lambda request, context: handler(request, context), authority_kind="core_query"
        )
        binding = _local_execution_binding(
            self.provider,
            embed_calls=[],
        )
        binding = replace(
            binding,
            open_projection_storage=Mock(side_effect=RuntimeError("database unavailable")),
        )
        result = _invoke_ready(
            mounted=mounted,
            sealed=sealed,
            request=request,
            local_execution_binding=binding,
            consume_operation_nonce=consume,
        )
        self.assertIs(result.state, RelevanceQueryInvocationState.PROVIDER_FAILED)
        handler.assert_not_called()
        consume.assert_not_called()

    def test_host_local_connection_custody_never_proves_completion(self) -> None:
        request = self.make_request("core_query")
        response = _response_for(request)
        calls = []

        def handler(_request, context):
            binding = context.operation_binding_context
            self.assertEqual(binding.route_kind, "host_local_projection")
            self.assertEqual(binding.connection_type_id, "example.database")
            calls.append(binding.operation_id)
            return response

        mounted, sealed = self.sealed_route(handler=handler, authority_kind="core_query")
        operation_binding = invocations_module._operation_binding_context

        def with_connection(**kwargs):
            # Earlier admission currently excludes this combination. The proof
            # fence must independently reject any exact context with opaque
            # connection custody if that admission ever expands.
            return replace(
                operation_binding(**kwargs),
                connection_type_id="example.database",
                connection_binding_digest="sha256:" + "c" * 64,
            )

        local = _local_execution_binding(
            self.provider,
            embed_calls=[],
        )
        for accepted in (True, False):
            with (
                self.subTest(accepted=accepted),
                patch.object(
                    invocations_module,
                    "_operation_binding_context",
                    side_effect=with_connection,
                ),
            ):
                result = _invoke_ready(
                    mounted=mounted,
                    sealed=sealed,
                    request=request,
                    local_execution_binding=local,
                    revalidate_response=lambda *_args, value=accepted: value,
                )
            self.assertIs(result.completion_proven, False)
            self.assertIs(
                result.state,
                RelevanceQueryInvocationState.RESPONSE_ACCEPTED
                if accepted
                else RelevanceQueryInvocationState.UNAVAILABLE,
            )
        self.assertEqual(calls, [request.operation_id, request.operation_id])

    def test_closed_response_diagnosis_preserves_completion_without_releasing_result(self) -> None:
        response_box: dict[str, object] = {}
        mounted, sealed = self.sealed_route(
            handler=lambda _request, _context: response_box["response"],
            authority_kind="core_query",
        )
        validations = (
            (RelevanceQueryResponseValidation.CURRENT, "response_accepted"),
            (RelevanceQueryResponseValidation.LANE_UNAVAILABLE, "response_lane_unavailable"),
            (
                RelevanceQueryResponseValidation.EXECUTION_BINDING_UNAVAILABLE,
                "response_execution_binding_unavailable",
            ),
            (RelevanceQueryResponseValidation.CLAIMS_UNAVAILABLE, "response_claims_unavailable"),
            (
                RelevanceQueryResponseValidation.AUTHORITY_READINESS_UNAVAILABLE,
                "response_authority_readiness_unavailable",
            ),
            (RelevanceQueryResponseValidation.UNAVAILABLE, "response_revalidation_unavailable"),
            (False, "response_revalidation_unavailable"),
            ("current", "response_revalidation_unavailable"),
            (1, "response_revalidation_unavailable"),
        )
        binding = _local_execution_binding(
            self.provider,
            embed_calls=[],
        )
        for index, (validation, reason) in enumerate(validations):
            with self.subTest(validation=validation):
                request = self.make_request("core_query", nonce_suffix=1400 + index)
                response_box["response"] = _response_for(request)
                result = _invoke_ready(
                    mounted=mounted,
                    sealed=sealed,
                    request=request,
                    local_execution_binding=binding,
                    revalidate_response=lambda *_args, value=validation: value,
                )
                self.assertEqual(result.reason.value, reason)
                self.assertTrue(result.completion_proven)
                if validation is RelevanceQueryResponseValidation.CURRENT:
                    self.assertIsNotNone(result.response)
                else:
                    self.assertIsNone(result.response)
        response_box["response"] = {"invalid": True}
        invalid = _invoke_ready(
            mounted=mounted,
            sealed=sealed,
            request=request,
            local_execution_binding=binding,
        )
        self.assertIs(invalid.state, RelevanceQueryInvocationState.RESPONSE_INVALID)
        self.assertFalse(invalid.completion_proven)

    def test_external_response_is_dispatched_once_and_revalidated_before_and_after(self) -> None:
        calls: list[str] = []
        context_box: dict[str, RelevanceQueryProviderContext] = {}
        response_box: dict[str, object] = {}

        def handler(envelope: object, context: object) -> object:
            del envelope
            self.assertIs(type(context), RelevanceQueryProviderContext)
            assert isinstance(context, RelevanceQueryProviderContext)
            binding = context.operation_binding_context
            self.assertIs(type(binding), RelevanceQueryOperationBindingContext)
            self.assertEqual(
                binding.schema_id,
                RELEVANCE_QUERY_OPERATION_BINDING_SCHEMA_ID,
            )
            self.assertEqual(binding.operation_id, request.operation_id)
            self.assertEqual(binding.route_digest, request.payload["route"]["route_digest"])
            self.assertEqual(binding.authority_kind, "external_provider")
            self.assertEqual(binding.connection_type_id, "example.database")
            self.assertFalse(hasattr(context, "invoke_bound_model_inference"))
            self.assertFalse(hasattr(context, "emit_activity"))
            self.assertFalse(hasattr(context, "activity_available"))
            context_box["context"] = context
            calls.append("handler")
            return response_box["response"]

        mounted, sealed = self.sealed_route(handler=handler, authority_kind="external")
        request = self.make_request("external")
        response_box["response"] = _response_for(request)

        def currentness(*_args: object) -> bool:
            calls.append("currentness")
            return True

        def grant(*_args: object) -> bool:
            calls.append("grant")
            return True

        def nonce(value: str) -> bool:
            self.assertEqual(value, request.operation_seal.operation_nonce)
            calls.append("nonce")
            return True

        def response(*_args: object) -> bool:
            calls.append("response")
            return True

        result = invoke_relevance_query(
            app_home=_APP_HOME,
            plugin_source_roots=(),
            mounted_runtime=mounted,
            sealed_route=sealed,
            request=request,
            consume_operation_nonce=nonce,
            revalidate_grant=grant,
            revalidate_currentness=currentness,
            revalidate_response=response,
            invocation_lane=RelevanceProviderInvocationLane(),
            now_unix_ms=lambda: _NOW_UNIX_MS,
        )

        self.assertIs(result.state, RelevanceQueryInvocationState.RESPONSE_ACCEPTED)
        self.assertIs(result.reason, RelevanceQueryInvocationReason.RESPONSE_ACCEPTED)
        self.assertIsNotNone(result.response)
        self.assertFalse(result.completion_proven)
        self.assertEqual(
            calls,
            [
                "currentness",
                "grant",
                "nonce",
                "handler",
                "currentness",
                "grant",
                "response",
                "grant",
            ],
        )
        with self.assertRaises(RuntimeConnectionResolutionError):
            _ = context_box["context"].operation_binding_context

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

        result = _invoke_ready(mounted=mounted, sealed=sealed, request=request)

        self.assertIs(result.state, RelevanceQueryInvocationState.RESPONSE_ACCEPTED)
        self.assertEqual(handler_calls, 1)

    def test_host_local_effects_do_not_repeat_full_source_currentness_resolution(self) -> None:
        response_box: dict[str, object] = {}
        currentness_calls = 0
        grant_calls = 0
        embed_calls: list[tuple[str, ...]] = []

        def handler(_envelope: object, context: object) -> object:
            database = context.projection_storage
            _ = context.vector_space
            self.assertEqual(
                database.with_snapshot(lambda private: private.vector_count()),
                2,
            )
            context.embed_query()
            return response_box["response"]

        def currentness(*_args: object) -> bool:
            nonlocal currentness_calls
            currentness_calls += 1
            return True

        def grant(*_args: object) -> bool:
            nonlocal grant_calls
            grant_calls += 1
            return True

        mounted, sealed = self.sealed_route(handler=handler, authority_kind="core_query")
        request = self.make_request("core_query")
        response_box["response"] = _response_for(request)
        result = _invoke_ready(
            mounted=mounted,
            sealed=sealed,
            request=request,
            revalidate_currentness=currentness,
            revalidate_grant=grant,
            local_execution_binding=_local_execution_binding(
                self.provider,
                embed_calls=embed_calls,
            ),
        )

        self.assertIs(result.state, RelevanceQueryInvocationState.RESPONSE_ACCEPTED)
        self.assertEqual(currentness_calls, 2)
        self.assertGreater(grant_calls, 3)
        self.assertEqual(len(embed_calls), 1)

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
            mounted=mounted,
            sealed=sealed,
            request=request,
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

    def test_missing_callback_and_plugin_local_authority_fail_before_dispatch(self) -> None:
        handler_calls = 0

        def handler(_envelope: object, _context: object) -> object:
            nonlocal handler_calls
            handler_calls += 1
            return {}

        mounted, sealed = self.sealed_route(handler=handler, authority_kind="external")
        request = self.make_request("external")
        callbacks = {
            "consume_operation_nonce": lambda _value: True,
            "revalidate_grant": lambda *_args: True,
            "revalidate_currentness": lambda *_args: True,
            "revalidate_response": lambda *_args: True,
        }
        for missing in callbacks:
            supplied = dict(callbacks)
            supplied[missing] = None
            with self.subTest(missing=missing):
                result = invoke_relevance_query(
                    app_home=_APP_HOME,
                    plugin_source_roots=(),
                    mounted_runtime=mounted,
                    sealed_route=sealed,
                    request=request,
                    invocation_lane=RelevanceProviderInvocationLane(),
                    now_unix_ms=lambda: _NOW_UNIX_MS,
                    **supplied,
                )
                self.assertIs(result.state, RelevanceQueryInvocationState.UNAVAILABLE)
                self.assertIs(
                    result.reason,
                    RelevanceQueryInvocationReason.INVOCATION_AUTHORITY_UNAVAILABLE,
                )

        missing_lane = invoke_relevance_query(
            app_home=_APP_HOME,
            plugin_source_roots=(),
            mounted_runtime=mounted,
            sealed_route=sealed,
            request=request,
            invocation_lane=None,
            now_unix_ms=lambda: _NOW_UNIX_MS,
            **callbacks,
        )
        self.assertIs(missing_lane.state, RelevanceQueryInvocationState.UNAVAILABLE)
        self.assertIs(
            missing_lane.reason,
            RelevanceQueryInvocationReason.INVOCATION_AUTHORITY_UNAVAILABLE,
        )

        local_mounted, local_sealed = self.sealed_route(
            handler=handler,
            authority_kind="plugin_local",
        )
        local_result = _invoke_ready(
            mounted=local_mounted,
            sealed=local_sealed,
            request=self.make_request("plugin_local"),
        )
        self.assertIs(local_result.state, RelevanceQueryInvocationState.REQUEST_INVALID)
        self.assertEqual(handler_calls, 0)

    def test_callback_exceptions_fail_closed_without_fabricating_a_response(self) -> None:
        handler_calls = 0
        response_box: dict[str, object] = {}

        def handler(_envelope: object, _context: object) -> object:
            nonlocal handler_calls
            handler_calls += 1
            return response_box["response"]

        def unavailable(*_args: object) -> bool:
            raise RuntimeError("private callback detail")

        mounted, sealed = self.sealed_route(handler=handler, authority_kind="external")
        response_box["response"] = _response_for(self.make_request("external"))
        for field_name, expected_reason in (
            ("revalidate_currentness", RelevanceQueryInvocationReason.SOURCE_NO_LONGER_CURRENT),
            ("revalidate_grant", RelevanceQueryInvocationReason.GRANT_NO_LONGER_CURRENT),
            ("consume_operation_nonce", RelevanceQueryInvocationReason.OPERATION_NONCE_UNAVAILABLE),
        ):
            with self.subTest(field_name=field_name):
                request = self.make_request("external", nonce_suffix=1_100 + len(field_name))
                response_box["response"] = _response_for(request)
                result = _invoke_ready(
                    mounted=mounted,
                    sealed=sealed,
                    request=request,
                    **{field_name: unavailable},
                )
                self.assertIs(result.state, RelevanceQueryInvocationState.UNAVAILABLE)
                self.assertIs(result.reason, expected_reason)
                self.assertIsNone(result.response)
        self.assertEqual(handler_calls, 0)

        request = self.make_request("external", nonce_suffix=1_200)
        response_box["response"] = _response_for(request)
        result = _invoke_ready(
            mounted=mounted,
            sealed=sealed,
            request=request,
            revalidate_response=unavailable,
        )
        self.assertIs(result.state, RelevanceQueryInvocationState.UNAVAILABLE)
        self.assertIs(
            result.reason,
            RelevanceQueryInvocationReason.RESPONSE_REVALIDATION_UNAVAILABLE,
        )
        self.assertIsNone(result.response)
        self.assertEqual(handler_calls, 1)

    def test_nonce_replay_and_pre_dispatch_callback_failures_never_dispatch(self) -> None:
        handler_calls = 0
        response_box: dict[str, object] = {}

        def handler(_envelope: object, _context: object) -> object:
            nonlocal handler_calls
            handler_calls += 1
            return response_box["response"]

        mounted, sealed = self.sealed_route(handler=handler, authority_kind="external")
        request = self.make_request("external")
        response_box["response"] = _response_for(request)
        consumed: set[str] = set()

        def consume_once(nonce: str) -> bool:
            if nonce in consumed:
                return False
            consumed.add(nonce)
            return True

        first = _invoke_ready(
            mounted=mounted,
            sealed=sealed,
            request=request,
            consume_operation_nonce=consume_once,
        )
        replay = _invoke_ready(
            mounted=mounted,
            sealed=sealed,
            request=request,
            consume_operation_nonce=consume_once,
        )
        self.assertIs(first.state, RelevanceQueryInvocationState.RESPONSE_ACCEPTED)
        self.assertIs(replay.state, RelevanceQueryInvocationState.UNAVAILABLE)
        self.assertIs(
            replay.reason,
            RelevanceQueryInvocationReason.OPERATION_NONCE_UNAVAILABLE,
        )
        self.assertEqual(handler_calls, 1)

        for field_name, expected_reason in (
            ("revalidate_currentness", RelevanceQueryInvocationReason.SOURCE_NO_LONGER_CURRENT),
            ("revalidate_grant", RelevanceQueryInvocationReason.GRANT_NO_LONGER_CURRENT),
        ):
            with self.subTest(field_name=field_name):
                overrides = {field_name: lambda *_args: False}
                failed = _invoke_ready(
                    mounted=mounted,
                    sealed=sealed,
                    request=self.make_request("external", nonce_suffix=901 + len(field_name)),
                    **overrides,
                )
                self.assertIs(failed.state, RelevanceQueryInvocationState.UNAVAILABLE)
                self.assertIs(failed.reason, expected_reason)
                self.assertEqual(
                    failed.source_refresh_required, field_name == "revalidate_currentness"
                )
        self.assertEqual(handler_calls, 1)

    def test_post_dispatch_revocation_and_invalid_response_are_not_exposed(self) -> None:
        response_box: dict[str, object] = {}

        def handler(_envelope: object, _context: object) -> object:
            return response_box["response"]

        mounted, sealed = self.sealed_route(handler=handler, authority_kind="external")
        request = self.make_request("external")
        response_box["response"] = _response_for(request)
        currentness_values = iter((True, False))
        revoked = _invoke_ready(
            mounted=mounted,
            sealed=sealed,
            request=request,
            revalidate_currentness=lambda *_args: next(currentness_values),
        )
        self.assertIs(revoked.state, RelevanceQueryInvocationState.UNAVAILABLE)
        self.assertIs(revoked.reason, RelevanceQueryInvocationReason.SOURCE_NO_LONGER_CURRENT)
        self.assertFalse(revoked.source_refresh_required)
        self.assertIsNone(revoked.response)

        response_box["response"] = {"malformed": True}
        invalid = _invoke_ready(
            mounted=mounted,
            sealed=sealed,
            request=self.make_request("external", nonce_suffix=903),
        )
        self.assertIs(invalid.state, RelevanceQueryInvocationState.RESPONSE_INVALID)
        self.assertIsNone(invalid.response)

    def test_response_revalidation_cannot_race_final_grant_or_handler_release(self) -> None:
        response_box: dict[str, object] = {}

        def handler(_envelope: object, _context: object) -> object:
            return response_box["response"]

        mounted, sealed = self.sealed_route(handler=handler, authority_kind="external")
        request = self.make_request("external")
        response_box["response"] = _response_for(request)
        grant_current = [True]

        def revoke_during_response(*_args: object) -> bool:
            grant_current[0] = False
            return True

        revoked = _invoke_ready(
            mounted=mounted,
            sealed=sealed,
            request=request,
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
                mounted=mounted,
                sealed=sealed,
                request=request,
                revalidate_response=drift_during_response,
            )
        self.assertIs(drifted.state, RelevanceQueryInvocationState.UNAVAILABLE)
        self.assertIs(drifted.reason, RelevanceQueryInvocationReason.ROUTE_NO_LONGER_CURRENT)
        self.assertIsNone(drifted.response)

    def test_response_revalidation_cannot_accept_after_the_deadline(self) -> None:
        response_box: dict[str, object] = {}

        def handler(_envelope: object, _context: object) -> object:
            return response_box["response"]

        mounted, sealed = self.sealed_route(handler=handler, authority_kind="external")
        request = self.make_request("external")
        response_box["response"] = _response_for(request)
        for callback_result in (True, False):
            with self.subTest(callback_result=callback_result):
                now = [_NOW_UNIX_MS]

                def revalidate_response(
                    *_args: object,
                    current: list[int] = now,
                    result: bool = callback_result,
                ) -> bool:
                    current[0] = request.payload["deadline_unix_ms"]
                    return result

                result = _invoke_ready(
                    mounted=mounted,
                    sealed=sealed,
                    request=request,
                    revalidate_response=revalidate_response,
                    now_unix_ms=lambda current=now: current[0],
                )

                self.assertIs(result.state, RelevanceQueryInvocationState.DEADLINE_EXCEEDED)
                self.assertIs(result.reason, RelevanceQueryInvocationReason.DEADLINE_EXCEEDED)
                self.assertIsNone(result.response)

        request = self.make_request("external", nonce_suffix=905)
        response_box["response"] = _response_for(request)
        now = [_NOW_UNIX_MS]
        grant_calls = 0

        def expire_during_final_grant(*_args: object) -> bool:
            nonlocal grant_calls
            grant_calls += 1
            if grant_calls == 3:
                now[0] = request.payload["deadline_unix_ms"]
            return True

        result = _invoke_ready(
            mounted=mounted,
            sealed=sealed,
            request=request,
            revalidate_grant=expire_during_final_grant,
            now_unix_ms=lambda: now[0],
        )
        self.assertIs(result.state, RelevanceQueryInvocationState.DEADLINE_EXCEEDED)
        self.assertEqual(grant_calls, 3)
        self.assertIsNone(result.response)

    def test_valid_partial_response_remains_explicit_instead_of_becoming_no_match(self) -> None:
        response_box: dict[str, object] = {}

        def handler(_envelope: object, _context: object) -> object:
            return response_box["response"]

        mounted, sealed = self.sealed_route(handler=handler, authority_kind="external")
        request = self.make_request("external")
        response_box["response"] = _response_for(
            request,
            state="degraded",
            coverage="partial",
            freshness="indeterminate",
        )

        result = _invoke_ready(mounted=mounted, sealed=sealed, request=request)

        self.assertIs(result.state, RelevanceQueryInvocationState.RESPONSE_ACCEPTED)
        assert result.response is not None
        self.assertEqual(result.response.payload["state"], "degraded")
        self.assertEqual(result.response.payload["coverage"], "partial")
        self.assertFalse(result.response.proves_no_match)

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
                    mounted=mounted,
                    sealed=sealed,
                    request=request,
                    consume_operation_nonce=consume,
                    invocation_lane=lane,
                )
            self.assertEqual(len(captured.records), 1)
            self.assertIn(
                f"operation={request.operation_id} stage=caller_wait wait_budget_seconds=0.15",
                captured.records[0].getMessage(),
            )
            self.assertIsNone(captured.records[0].exc_info)
            busy = _invoke_ready(
                mounted=mounted,
                sealed=sealed,
                request=request,
                consume_operation_nonce=consume,
                invocation_lane=lane,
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

    def test_timed_out_handler_cannot_resolve_a_retained_connection_secret(self) -> None:
        started, release, settled = threading.Event(), threading.Event(), threading.Event()
        connection_ready = threading.Event()
        lane = RelevanceProviderInvocationLane()
        failures: list[BaseException] = []
        current = [_NOW_UNIX_MS]
        reads: list[object] = []
        request = self.make_request("external", deadline_delta_ms=250)
        response = _response_for(request)

        def handler(_envelope: object, context: object) -> object:
            started.set()
            connection = context.require_default_connection("example.database")
            connection_ready.set()
            release.wait(5.0)
            try:
                connection.require_secret("api_key")
            except BaseException as exc:
                failures.append(exc)
            finally:
                settled.set()
            return response

        mounted, sealed = self.sealed_route(handler=handler, authority_kind="external")
        connection = self.connection
        default = SimpleNamespace(
            available=True,
            connection=connection,
            default_connection_id=connection.connection_id,
        )

        def read_secret(secret_ref: object) -> SecretValue:
            reads.append(secret_ref)
            return SecretValue("must-not-be-read")

        try:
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
                result = _invoke_ready(
                    mounted=mounted,
                    sealed=sealed,
                    request=request,
                    invocation_lane=lane,
                    vault=SimpleNamespace(read_secret=read_secret),
                    now_unix_ms=lambda: current[0],
                )
                self.assertTrue(connection_ready.is_set())
                current[0] = request.payload["deadline_unix_ms"]
        finally:
            settle_timed_out_invocation_lane(
                self, lane=lane, started=started, release=release, settled=settled
            )

        self.assertIs(result.state, RelevanceQueryInvocationState.DEADLINE_EXCEEDED)
        self.assertEqual(reads, [])
        self.assertEqual(len(failures), 1)
        self.assertIs(type(failures[0]), RuntimeConnectionResolutionError)

    def test_timed_out_host_handler_cannot_use_retained_database_or_embed(self) -> None:
        started, release, settled = threading.Event(), threading.Event(), threading.Event()
        context_ready = threading.Event()
        lane = RelevanceProviderInvocationLane()
        failures: list[BaseException] = []
        embed_calls: list[tuple[str, ...]] = []
        current = [_NOW_UNIX_MS]
        request = self.make_request("core_query", deadline_delta_ms=250)
        response = _response_for(request)

        def handler(_envelope: object, context: object) -> object:
            started.set()
            database = context.projection_storage
            context_ready.set()
            release.wait(5.0)
            for effect in (
                lambda: database.with_snapshot(lambda private: private.vector_count()),
                context.embed_query,
            ):
                try:
                    effect()
                except BaseException as exc:
                    failures.append(exc)
            settled.set()
            return response

        mounted, sealed = self.sealed_route(handler=handler, authority_kind="core_query")
        local_execution = _local_execution_binding(self.provider, embed_calls=embed_calls)
        try:
            result = _invoke_ready(
                mounted=mounted,
                sealed=sealed,
                request=request,
                invocation_lane=lane,
                local_execution_binding=local_execution,
                now_unix_ms=lambda: current[0],
            )
            self.assertTrue(context_ready.is_set())
            current[0] = request.payload["deadline_unix_ms"]
        finally:
            settle_timed_out_invocation_lane(
                self, lane=lane, started=started, release=release, settled=settled
            )

        self.assertIs(result.state, RelevanceQueryInvocationState.DEADLINE_EXCEEDED)
        self.assertEqual(embed_calls, [])
        self.assertFalse(result.completion_proven)
        self.assertEqual(len(failures), 2)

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
        connection = self.connection
        default = SimpleNamespace(
            available=True,
            connection=connection,
            default_connection_id=connection.connection_id,
        )
        vault = SimpleNamespace(read_secret=lambda _ref: SecretValue(secret_value))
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
            result = _invoke_ready(
                mounted=mounted,
                sealed=sealed,
                request=request,
                vault=vault,
            )
            self.assertIs(result.state, RelevanceQueryInvocationState.RESPONSE_INVALID)
            with self.assertRaises(RuntimeConnectionResolutionError):
                context_box["context"].require_default_connection("example.database")


if __name__ == "__main__":
    unittest.main()
