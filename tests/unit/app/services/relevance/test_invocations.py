from __future__ import annotations

import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from branespace.app.services.extensions.domain_records.authority import (
    ResolvedDomainRecordAuthority,
)
from branespace.app.services.governance.connection_context import (
    RuntimeConnectionResolutionError,
)
from branespace.app.services.relevance.query import invocations as invocations_module
from branespace.app.services.relevance.query.invocations import (
    RelevanceProviderInvocationLane,
    RelevanceQueryInvocationReason,
    RelevanceQueryInvocationState,
    invoke_relevance_query,
)
from branespace.app.services.relevance.runtime.context import (
    RELEVANCE_QUERY_OPERATION_BINDING_SCHEMA_ID,
    RelevanceQueryLocalExecutionBinding,
    RelevanceQueryOperationBindingContext,
    RelevanceQueryProviderContext,
)
from branespace.app.services.relevance.sources.routes import (
    ActivatedRelevanceSource,
    RelevanceProviderSelection,
    resolve_relevance_route,
)
from branespace.data_layer.sqlite.relevance.projections.provider_database import (
    RelevanceProviderDatabaseUnavailable,
)
from branespace.kernel.domain.extensions.domain_record_authorities import (
    DomainRecordAuthorityDeclaration,
    DomainRecordAuthorityKind,
    DomainRecordAuthorityModeDeclaration,
)
from branespace.kernel.domain.extensions.relevance_declarations import (
    RelevanceQueryMode,
    RelevanceRouteDeclaration,
    RelevanceRouteKind,
    SemanticFacetDeclaration,
    SemanticMaterialKind,
)
from branespace.kernel.domain.relevance.query_v1 import RelevanceQueryRequest
from branespace.kernel.domain.substrate.secrets import SecretValue
from tests.contract.relevance._query_v1_test_support import (
    _authority_query_request,
    _bind_request_authority,
    _host_local_authority_query_request,
    _host_local_vector_request,
    _plugin_local_request,
    _sha,
)
from tests.unit.app.services.relevance._invocation_execution_fixture import (
    local_execution_binding as _local_execution_binding,
)
from tests.unit.app.services.relevance._route_fixtures import (
    mounted_runtime as _mounted_runtime,
)
from tests.unit.app.services.relevance._route_fixtures import (
    runtime_support as _runtime_support,
)

_APP_HOME = Path("/tmp/branespace-relevance-invocation-tests")
_NOW_UNIX_MS = 1_788_489_500_000
_PROVIDER_ID = "ai.branespace.crm.simple.relevance"
_SOURCE_PLUGIN_ID = "ai.branespace.crm.simple"
_SOURCE_MANIFEST_DIGEST = _sha("a")
_SOURCE_RUNTIME_REVISION = _sha("8")
_PROVIDER_ARTIFACT_DIGEST = _sha("d")
_VECTOR_SPACE_DIGEST = _sha("4")


class RelevanceQueryInvocationTests(unittest.TestCase):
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

        mounted, sealed = _sealed_route(handler=handler, authority_kind="external")
        request = _request("external")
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

        mounted, sealed = _sealed_route(handler=handler, authority_kind="core")
        request = _request("core")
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
            database = context.provider_database
            _ = context.vector_space
            self.assertEqual(
                database.with_transaction(lambda private: private.fetch_one("SELECT 1")),
                (1,),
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

        mounted, sealed = _sealed_route(handler=handler, authority_kind="core_query")
        request = _request("core_query")
        response_box["response"] = _response_for(request)
        with tempfile.TemporaryDirectory() as tmpdir:
            result = _invoke_ready(
                mounted=mounted,
                sealed=sealed,
                request=request,
                revalidate_currentness=currentness,
                revalidate_grant=grant,
                local_execution_binding=_local_execution_binding(
                    Path(tmpdir).resolve(),
                    provider_plugin_id=_SOURCE_PLUGIN_ID,
                    plugin_version="1.2.3",
                    manifest_digest=_SOURCE_MANIFEST_DIGEST,
                    runtime_artifact_revision=_SOURCE_RUNTIME_REVISION,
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
            database = context.provider_database
            grant_current[0] = False

            def database_work(private: object) -> object:
                nonlocal database_work_calls
                database_work_calls += 1
                return private.fetch_one("SELECT 1")

            with self.assertRaises(RelevanceProviderDatabaseUnavailable):
                database.with_transaction(database_work)
            with self.assertRaises(RuntimeConnectionResolutionError):
                context.embed_query()
            return response_box["response"]

        mounted, sealed = _sealed_route(handler=handler, authority_kind="core_query")
        request = _request("core_query")
        response_box["response"] = _response_for(request)
        with tempfile.TemporaryDirectory() as tmpdir:
            result = _invoke_ready(
                mounted=mounted,
                sealed=sealed,
                request=request,
                revalidate_grant=lambda *_args: grant_current[0],
                local_execution_binding=_local_execution_binding(
                    Path(tmpdir).resolve(),
                    provider_plugin_id=_SOURCE_PLUGIN_ID,
                    plugin_version="1.2.3",
                    manifest_digest=_SOURCE_MANIFEST_DIGEST,
                    runtime_artifact_revision=_SOURCE_RUNTIME_REVISION,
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

        mounted, sealed = _sealed_route(handler=handler, authority_kind="external")
        request = _request("external")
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

        local_mounted, local_sealed = _sealed_route(
            handler=handler,
            authority_kind="plugin_local",
        )
        local_result = _invoke_ready(
            mounted=local_mounted,
            sealed=local_sealed,
            request=_request("plugin_local"),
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

        mounted, sealed = _sealed_route(handler=handler, authority_kind="external")
        response_box["response"] = _response_for(_request("external"))
        for field_name, expected_reason in (
            ("revalidate_currentness", RelevanceQueryInvocationReason.SOURCE_NO_LONGER_CURRENT),
            ("revalidate_grant", RelevanceQueryInvocationReason.GRANT_NO_LONGER_CURRENT),
            ("consume_operation_nonce", RelevanceQueryInvocationReason.OPERATION_NONCE_UNAVAILABLE),
        ):
            with self.subTest(field_name=field_name):
                request = _request("external", nonce_suffix=1_100 + len(field_name))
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

        request = _request("external", nonce_suffix=1_200)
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

        mounted, sealed = _sealed_route(handler=handler, authority_kind="external")
        request = _request("external")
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
                    request=_request("external", nonce_suffix=901 + len(field_name)),
                    **overrides,
                )
                self.assertIs(failed.state, RelevanceQueryInvocationState.UNAVAILABLE)
                self.assertIs(failed.reason, expected_reason)
        self.assertEqual(handler_calls, 1)

    def test_post_dispatch_revocation_and_invalid_response_are_not_exposed(self) -> None:
        response_box: dict[str, object] = {}

        def handler(_envelope: object, _context: object) -> object:
            return response_box["response"]

        mounted, sealed = _sealed_route(handler=handler, authority_kind="external")
        request = _request("external")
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
        self.assertIsNone(revoked.response)

        response_box["response"] = {"malformed": True}
        invalid = _invoke_ready(
            mounted=mounted,
            sealed=sealed,
            request=_request("external", nonce_suffix=903),
        )
        self.assertIs(invalid.state, RelevanceQueryInvocationState.RESPONSE_INVALID)
        self.assertIsNone(invalid.response)

    def test_response_revalidation_cannot_race_final_grant_or_handler_release(self) -> None:
        response_box: dict[str, object] = {}

        def handler(_envelope: object, _context: object) -> object:
            return response_box["response"]

        mounted, sealed = _sealed_route(handler=handler, authority_kind="external")
        request = _request("external")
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

        request = _request("external", nonce_suffix=904)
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

        mounted, sealed = _sealed_route(handler=handler, authority_kind="external")
        request = _request("external")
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

        request = _request("external", nonce_suffix=905)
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

        mounted, sealed = _sealed_route(handler=handler, authority_kind="external")
        request = _request("external")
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
        release = threading.Event()
        settled = threading.Event()
        handler_calls = 0
        response_box: dict[str, object] = {}

        def handler(_envelope: object, _context: object) -> object:
            nonlocal handler_calls
            handler_calls += 1
            release.wait(1.0)
            settled.set()
            return response_box["response"]

        mounted, sealed = _sealed_route(handler=handler, authority_kind="external")
        request = _request("external", deadline_delta_ms=30)
        response_box["response"] = _response_for(request)
        lane = RelevanceProviderInvocationLane()
        nonce_calls = 0

        def consume(_nonce: str) -> bool:
            nonlocal nonce_calls
            nonce_calls += 1
            return True

        timed_out = _invoke_ready(
            mounted=mounted,
            sealed=sealed,
            request=request,
            consume_operation_nonce=consume,
            invocation_lane=lane,
        )
        busy = _invoke_ready(
            mounted=mounted,
            sealed=sealed,
            request=request,
            consume_operation_nonce=consume,
            invocation_lane=lane,
        )
        self.assertIs(timed_out.state, RelevanceQueryInvocationState.DEADLINE_EXCEEDED)
        self.assertIs(busy.reason, RelevanceQueryInvocationReason.PROVIDER_INVOCATION_IN_FLIGHT)
        self.assertEqual(handler_calls, 1)
        self.assertEqual(nonce_calls, 1)
        release.set()
        self.assertTrue(settled.wait(1.0))

    def test_timed_out_handler_cannot_resolve_a_retained_connection_secret(self) -> None:
        release = threading.Event()
        connection_ready = threading.Event()
        settled = threading.Event()
        failures: list[BaseException] = []
        current = [_NOW_UNIX_MS]
        reads: list[object] = []
        request = _request("external", deadline_delta_ms=30)
        response = _response_for(request)

        def handler(_envelope: object, context: object) -> object:
            connection = context.require_default_connection("example.database")
            connection_ready.set()
            release.wait(1.0)
            try:
                connection.require_secret("api_key")
            except BaseException as exc:
                failures.append(exc)
            finally:
                settled.set()
            return response

        mounted, sealed = _sealed_route(handler=handler, authority_kind="external")
        connection = SimpleNamespace(
            connection_id="conn_" + "1" * 32,
            connection_type_id="example.database",
            declaring_plugin_id=_SOURCE_PLUGIN_ID,
            settings={},
            secret_refs={"api_key": "test:key"},
        )
        default = SimpleNamespace(
            available=True,
            connection=connection,
            default_connection_id=connection.connection_id,
        )

        def read_secret(secret_ref: object) -> SecretValue:
            reads.append(secret_ref)
            return SecretValue("must-not-be-read")

        with (
            patch(
                "branespace.app.services.governance.connection_context.queries."
                "resolve_activated_connection_type",
                return_value=SimpleNamespace(plugin_id=_SOURCE_PLUGIN_ID),
            ),
            patch(
                "branespace.app.services.governance.connection_context.queries."
                "resolve_global_default_connection",
                return_value=default,
            ),
        ):
            result = _invoke_ready(
                mounted=mounted,
                sealed=sealed,
                request=request,
                vault=SimpleNamespace(read_secret=read_secret),
                now_unix_ms=lambda: current[0],
            )
            self.assertTrue(connection_ready.is_set())
            current[0] = request.payload["deadline_unix_ms"]
            release.set()
            self.assertTrue(settled.wait(1.0))

        self.assertIs(result.state, RelevanceQueryInvocationState.DEADLINE_EXCEEDED)
        self.assertEqual(reads, [])
        self.assertEqual(len(failures), 1)
        self.assertIs(type(failures[0]), RuntimeConnectionResolutionError)

    def test_timed_out_host_handler_cannot_use_retained_database_or_embed(self) -> None:
        release = threading.Event()
        context_ready = threading.Event()
        settled = threading.Event()
        failures: list[BaseException] = []
        embed_calls: list[tuple[str, ...]] = []
        current = [_NOW_UNIX_MS]
        request = _request("core_query", deadline_delta_ms=30)
        response = _response_for(request)

        def handler(_envelope: object, context: object) -> object:
            database = context.provider_database
            context_ready.set()
            release.wait(1.0)
            for effect in (
                lambda: database.with_transaction(lambda private: private.fetch_one("SELECT 1")),
                context.embed_query,
            ):
                try:
                    effect()
                except BaseException as exc:
                    failures.append(exc)
            settled.set()
            return response

        mounted, sealed = _sealed_route(handler=handler, authority_kind="core_query")
        with tempfile.TemporaryDirectory() as tmpdir:
            local_execution = _local_execution_binding(
                Path(tmpdir).resolve(),
                provider_plugin_id=_SOURCE_PLUGIN_ID,
                plugin_version="1.2.3",
                manifest_digest=_SOURCE_MANIFEST_DIGEST,
                runtime_artifact_revision=_SOURCE_RUNTIME_REVISION,
                embed_calls=embed_calls,
            )
            result = _invoke_ready(
                mounted=mounted,
                sealed=sealed,
                request=request,
                local_execution_binding=local_execution,
                now_unix_ms=lambda: current[0],
            )
            self.assertTrue(context_ready.is_set())
            current[0] = request.payload["deadline_unix_ms"]
            release.set()
            self.assertTrue(settled.wait(1.0))

        self.assertIs(result.state, RelevanceQueryInvocationState.DEADLINE_EXCEEDED)
        self.assertEqual(embed_calls, [])
        self.assertEqual(len(failures), 2)

    def test_revealed_connection_secret_in_an_otherwise_valid_response_is_rejected(self) -> None:
        context_box: dict[str, object] = {}
        request = _request("external")
        valid_response = _response_for(request)
        secret_value = valid_response["provider_trace"]["algorithm_id"]  # type: ignore[index]

        def handler(_envelope: object, context: object) -> object:
            context_box["context"] = context
            connection = context.require_default_connection("example.database")
            self.assertEqual(connection.require_secret("api_key").reveal(), secret_value)
            return valid_response

        mounted, sealed = _sealed_route(handler=handler, authority_kind="external")
        connection = SimpleNamespace(
            connection_id="conn_" + "1" * 32,
            connection_type_id="example.database",
            declaring_plugin_id=_SOURCE_PLUGIN_ID,
            settings={},
            secret_refs={"api_key": "test:key"},
        )
        default = SimpleNamespace(
            available=True,
            connection=connection,
            default_connection_id=connection.connection_id,
        )
        vault = SimpleNamespace(read_secret=lambda _ref: SecretValue(secret_value))
        with (
            patch(
                "branespace.app.services.governance.connection_context.queries."
                "resolve_activated_connection_type",
                return_value=SimpleNamespace(plugin_id=_SOURCE_PLUGIN_ID),
            ),
            patch(
                "branespace.app.services.governance.connection_context.queries."
                "resolve_global_default_connection",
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


def _invoke_ready(
    *,
    mounted: object,
    sealed: object,
    request: RelevanceQueryRequest,
    consume_operation_nonce: object = lambda _nonce: True,
    revalidate_grant: object = lambda *_args: True,
    revalidate_currentness: object = lambda *_args: True,
    revalidate_response: object = lambda *_args: True,
    invocation_lane: RelevanceProviderInvocationLane | None = None,
    vault: object | None = None,
    local_execution_binding: RelevanceQueryLocalExecutionBinding | None = None,
    now_unix_ms: object = lambda: _NOW_UNIX_MS,
):
    return invoke_relevance_query(
        app_home=_APP_HOME,
        plugin_source_roots=(),
        mounted_runtime=mounted,
        sealed_route=sealed,
        request=request,
        consume_operation_nonce=consume_operation_nonce,
        revalidate_grant=revalidate_grant,
        revalidate_currentness=revalidate_currentness,
        revalidate_response=revalidate_response,
        vault=vault,
        local_execution_binding=local_execution_binding,
        invocation_lane=invocation_lane or RelevanceProviderInvocationLane(),
        now_unix_ms=now_unix_ms,
    )


def _request(
    authority_kind: str,
    *,
    deadline_delta_ms: int = 5_000,
    nonce_suffix: int | None = None,
) -> RelevanceQueryRequest:
    if authority_kind == "external":
        payload = _authority_query_request()
    elif authority_kind in {"core", "core_query"}:
        payload = (
            _host_local_authority_query_request()
            if authority_kind == "core_query"
            else _host_local_vector_request()
        )
        payload["route"]["source_runtime"] = {  # type: ignore[index]
            "kind": "artifact",
            "artifact_digest": _SOURCE_RUNTIME_REVISION,
        }
    else:
        payload = _plugin_local_request(route_kind="host_local_projection")
    payload["deadline_unix_ms"] = _NOW_UNIX_MS + deadline_delta_ms
    if nonce_suffix is not None:
        payload["operation_seal"]["operation_nonce"] = (  # type: ignore[index]
            f"00000000-0000-4000-8000-{nonce_suffix:012x}"
        )
    _bind_request_authority(payload)
    return RelevanceQueryRequest.from_payload(payload)


def _response_for(
    request: RelevanceQueryRequest,
    *,
    state: str = "ready",
    coverage: str = "complete",
    freshness: str = "current",
) -> dict[str, object]:
    route = request.payload["route"]
    ranking = route["ranking"]
    corpus_revision = route["corpus_revision"]
    return {
        "schema_id": "relevance.query.response.v1",
        "schema_version": 1,
        "operation_id": request.operation_id,
        "route_digest": route["route_digest"],
        "state": state,
        "coverage": coverage,
        "freshness": freshness,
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


def _sealed_route(
    *,
    handler: object,
    authority_kind: str,
    readiness_handler: object | None = None,
    readiness_corpus_id: str = "crm.simple.records.v1",
):
    facet = SemanticFacetDeclaration(
        facet_id="crm.record.semantic_text.v1",
        stable_brane_type="crm.record",
        version_brane_type="crm.record.version",
        has_version_relation_type="crm.record.has_version",
        material_kind=SemanticMaterialKind.TEXT,
        material_selector="/semantic_text",
        representation_recipe_id="crm.record.plain_text.v1",
        presentable_source_relation_type="crm.record.presented_by",
    )
    if authority_kind == "plugin_local":
        authority = DomainRecordAuthorityDeclaration(
            selector_setting="/storage_mode",
            default_mode="plugin_local",
            modes=(
                DomainRecordAuthorityModeDeclaration(
                    id="plugin_local",
                    kind=DomainRecordAuthorityKind.PLUGIN_LOCAL_PROVIDER,
                    provider_id="ai.branespace.crm.simple.records.local",
                ),
            ),
        )
        routes = (
            RelevanceRouteDeclaration(
                authority_mode_id="plugin_local",
                kind=RelevanceRouteKind.HOST_LOCAL_PROJECTION,
            ),
        )
        selected_mode_id = "plugin_local"
        selected_settings_revision = None
        support = _runtime_support(
            provider_id=_PROVIDER_ID,
            authority_kind="plugin_local_provider",
            route_kind=RelevanceRouteKind.HOST_LOCAL_PROJECTION,
            query_mode=RelevanceQueryMode.HOST_VECTOR,
            connection_type_id=None,
            vector_space_digest=_VECTOR_SPACE_DIGEST,
            data_egress_class="local_process",
        )
        selection = RelevanceProviderSelection(
            provider_id=_PROVIDER_ID,
            query_mode=RelevanceQueryMode.HOST_VECTOR,
            destination_id=_PROVIDER_ID,
            data_egress_class="local_process",
            vector_space_digest=_VECTOR_SPACE_DIGEST,
        )
    else:
        authority = DomainRecordAuthorityDeclaration(
            selector_setting="/storage_mode",
            default_mode="core_local",
            modes=(
                DomainRecordAuthorityModeDeclaration(
                    id="core_local",
                    kind=DomainRecordAuthorityKind.CORE_LOCAL,
                ),
                DomainRecordAuthorityModeDeclaration(
                    id="supabase",
                    kind=DomainRecordAuthorityKind.EXTERNAL_PROVIDER,
                    provider_id="ai.branespace.crm.simple.records.external",
                    connection_type_id="example.database",
                ),
            ),
        )
        routes = (
            RelevanceRouteDeclaration(
                authority_mode_id="core_local",
                kind=RelevanceRouteKind.HOST_LOCAL_PROJECTION,
            ),
            RelevanceRouteDeclaration(
                authority_mode_id="supabase",
                kind=RelevanceRouteKind.AUTHORITY_LOCAL_PROVIDER,
                provider_id=_PROVIDER_ID,
                connection_type_id="example.database",
                query_mode=RelevanceQueryMode.AUTHORITY_QUERY,
            ),
        )
        external = authority_kind == "external"
        host_query = authority_kind == "core_query"
        selected_mode_id = "supabase" if external else "core_local"
        selected_settings_revision = "settings-revision-7" if external else None
        support = _runtime_support(
            provider_id=_PROVIDER_ID,
            authority_kind="external_provider" if external else "core_local",
            route_kind=(
                RelevanceRouteKind.AUTHORITY_LOCAL_PROVIDER
                if external
                else RelevanceRouteKind.HOST_LOCAL_PROJECTION
            ),
            query_mode=(
                RelevanceQueryMode.AUTHORITY_QUERY
                if external or host_query
                else RelevanceQueryMode.HOST_VECTOR
            ),
            connection_type_id="example.database" if external else None,
            vector_space_digest=None if external or host_query else _VECTOR_SPACE_DIGEST,
            data_egress_class="user_owned_remote" if external else "local_process",
        )
        selection = RelevanceProviderSelection(
            provider_id=_PROVIDER_ID,
            query_mode=(
                RelevanceQueryMode.AUTHORITY_QUERY
                if external or host_query
                else RelevanceQueryMode.HOST_VECTOR
            ),
            destination_id=_PROVIDER_ID,
            data_egress_class="user_owned_remote" if external else "local_process",
            vector_space_digest=None if external or host_query else _VECTOR_SPACE_DIGEST,
        )
    source = ActivatedRelevanceSource(
        source_plugin_id=_SOURCE_PLUGIN_ID,
        source_plugin_version="1.2.3",
        source_manifest_digest=_SOURCE_MANIFEST_DIGEST,
        source_runtime_artifact_revision=_SOURCE_RUNTIME_REVISION,
        activation_lifecycle_revision=7,
        semantic_facets=(facet,),
        relevance_routes=routes,
        authority=authority,
    )
    mode = authority.mode(selected_mode_id)
    assert mode is not None
    mounted = _mounted_runtime(
        provider_id=_PROVIDER_ID,
        provider_plugin_id=_SOURCE_PLUGIN_ID,
        provider_plugin_version="1.2.3",
        provider_manifest_digest=_SOURCE_MANIFEST_DIGEST,
        provider_runtime_revision=_SOURCE_RUNTIME_REVISION,
        provider_artifact_digest=_PROVIDER_ARTIFACT_DIGEST,
        connection_type_id="example.database",
        supports=(support,),
        handler=handler,
        readiness_handler=readiness_handler,
        readiness_corpus_id=readiness_corpus_id,
        app_home=_APP_HOME,
    )
    resolved = resolve_relevance_route(
        source=source,
        selected_authority=ResolvedDomainRecordAuthority(
            mode=mode,
            settings_revision=selected_settings_revision,
        ),
        mounted_runtime=mounted,
        provider_selection=selection,
    )
    assert resolved.sealed_route is not None
    return mounted, resolved.sealed_route


if __name__ == "__main__":
    unittest.main()
