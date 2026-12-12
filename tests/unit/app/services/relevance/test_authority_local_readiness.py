from __future__ import annotations

import threading
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from branespace.app.services.governance.connection_context import (
    RuntimeConnectionResolutionError,
)
from branespace.app.services.relevance.runtime.authority_local_readiness import (
    RELEVANCE_AUTHORITY_LOCAL_READINESS_OPERATION_BINDING_SCHEMA_ID,
    RELEVANCE_AUTHORITY_LOCAL_READINESS_RESPONSE_SCHEMA_ID,
    RelevanceAuthorityLocalReadinessInvocationReason,
    RelevanceAuthorityLocalReadinessInvocationState,
    RelevanceAuthorityLocalReadinessLane,
    RelevanceAuthorityLocalReadinessOperationBindingContext,
    RelevanceAuthorityLocalReadinessProviderContext,
    invoke_relevance_authority_local_readiness,
)
from branespace.kernel.domain.substrate.secrets import SecretValue
from tests.contract.relevance._query_v1_test_support import _sha
from tests.unit.app.services.relevance.invocation_fixtures import (
    _APP_HOME,
    _NOW_UNIX_MS,
    _SOURCE_PLUGIN_ID,
    SelectedInvocationFixture,
    settle_timed_out_invocation_lane,
)

_READINESS_NONCE = "00000000-0000-4000-8000-000000000777"


class RelevanceAuthorityLocalReadinessInvocationTests(SelectedInvocationFixture):
    def test_exact_facet_is_invoked_once_between_currentness_fences(self) -> None:
        calls: list[str] = []
        context_box: dict[str, RelevanceAuthorityLocalReadinessProviderContext] = {}

        def handler(request: object, context: object) -> object:
            self.assertIs(type(context), RelevanceAuthorityLocalReadinessProviderContext)
            assert isinstance(context, RelevanceAuthorityLocalReadinessProviderContext)
            self.assertIsInstance(request, dict | object)
            binding = context.operation_binding_context
            self.assertIs(type(binding), RelevanceAuthorityLocalReadinessOperationBindingContext)
            self.assertEqual(
                binding.schema_id,
                RELEVANCE_AUTHORITY_LOCAL_READINESS_OPERATION_BINDING_SCHEMA_ID,
            )
            self.assertFalse(hasattr(context, "invoke_bound_model_inference"))
            self.assertFalse(hasattr(context, "provider_database"))
            context_box["value"] = context
            calls.append("handler")
            return _response(binding)

        mounted, sealed = self.sealed_route(
            handler=lambda _request, _context: {},
            authority_kind="external",
            readiness_handler=handler,
        )
        scope = self.make_request("external").authority_scope

        def currentness(*_args: object) -> bool:
            calls.append("currentness")
            return True

        def grant(*_args: object) -> bool:
            calls.append("grant")
            return True

        def nonce(value: str) -> bool:
            self.assertEqual(value, _READINESS_NONCE)
            calls.append("nonce")
            return True

        result = invoke_relevance_authority_local_readiness(
            app_home=_APP_HOME,
            plugin_source_roots=(),
            mounted_runtime=mounted,
            sealed_route=sealed,
            authority_scope=scope,
            operation_id="00000000-0000-4000-8000-000000000776",
            operation_nonce=_READINESS_NONCE,
            deadline_unix_ms=_NOW_UNIX_MS + 5_000,
            connection_binding_digest=scope.payload["connection"]["binding_digest"],
            consume_operation_nonce=nonce,
            revalidate_grant=grant,
            revalidate_currentness=currentness,
            invocation_lane=RelevanceAuthorityLocalReadinessLane(),
            now_unix_ms=lambda: _NOW_UNIX_MS,
        )

        self.assertIs(result.state, RelevanceAuthorityLocalReadinessInvocationState.OBSERVED)
        self.assertIs(result.reason, RelevanceAuthorityLocalReadinessInvocationReason.OBSERVED)
        assert result.response is not None
        self.assertTrue(result.response.query_ready)
        self.assertEqual(
            calls,
            ["currentness", "grant", "nonce", "handler", "currentness", "grant"],
        )
        with self.assertRaises(RuntimeConnectionResolutionError):
            _ = context_box["value"].operation_binding_context

    def test_invalid_response_and_failed_preconditions_are_explicit(self) -> None:
        handler_calls = 0

        def malformed_handler(_request: object, _context: object) -> object:
            nonlocal handler_calls
            handler_calls += 1
            return {"secret": "not a readiness response"}

        mounted, sealed = self.sealed_route(
            handler=lambda _request, _context: {},
            authority_kind="external",
            readiness_handler=malformed_handler,
        )
        scope = self.make_request("external").authority_scope
        kwargs = {
            "app_home": _APP_HOME,
            "plugin_source_roots": (),
            "mounted_runtime": mounted,
            "sealed_route": sealed,
            "authority_scope": scope,
            "operation_id": "00000000-0000-4000-8000-000000000778",
            "operation_nonce": _READINESS_NONCE,
            "deadline_unix_ms": _NOW_UNIX_MS + 5_000,
            "connection_binding_digest": scope.payload["connection"]["binding_digest"],
            "consume_operation_nonce": lambda _value: True,
            "revalidate_grant": lambda *_args: True,
            "revalidate_currentness": lambda *_args: True,
            "invocation_lane": RelevanceAuthorityLocalReadinessLane(),
            "now_unix_ms": lambda: _NOW_UNIX_MS,
        }
        invalid = invoke_relevance_authority_local_readiness(**kwargs)
        self.assertIs(
            invalid.state,
            RelevanceAuthorityLocalReadinessInvocationState.RESPONSE_INVALID,
        )
        self.assertEqual(handler_calls, 1)

        for field_name, expected_reason in (
            (
                "revalidate_currentness",
                RelevanceAuthorityLocalReadinessInvocationReason.SOURCE_NO_LONGER_CURRENT,
            ),
            (
                "revalidate_grant",
                RelevanceAuthorityLocalReadinessInvocationReason.GRANT_NO_LONGER_CURRENT,
            ),
            (
                "consume_operation_nonce",
                RelevanceAuthorityLocalReadinessInvocationReason.OPERATION_NONCE_UNAVAILABLE,
            ),
        ):
            with self.subTest(field_name=field_name):
                supplied = dict(kwargs)
                supplied[field_name] = lambda *_args: False
                supplied["invocation_lane"] = RelevanceAuthorityLocalReadinessLane()
                denied = invoke_relevance_authority_local_readiness(**supplied)
                self.assertIs(
                    denied.state, RelevanceAuthorityLocalReadinessInvocationState.UNAVAILABLE
                )
                self.assertIs(denied.reason, expected_reason)
        self.assertEqual(handler_calls, 1)

    def test_missing_readiness_facet_and_expired_deadline_do_not_dispatch(self) -> None:
        mounted, sealed = self.sealed_route(
            handler=lambda _request, _context: {},
            authority_kind="external",
        )
        scope = self.make_request("external").authority_scope
        result = invoke_relevance_authority_local_readiness(
            app_home=_APP_HOME,
            plugin_source_roots=(),
            mounted_runtime=mounted,
            sealed_route=sealed,
            authority_scope=scope,
            operation_id="00000000-0000-4000-8000-000000000779",
            operation_nonce=_READINESS_NONCE,
            deadline_unix_ms=_NOW_UNIX_MS - 1,
            connection_binding_digest=scope.payload["connection"]["binding_digest"],
            consume_operation_nonce=lambda _value: True,
            revalidate_grant=lambda *_args: True,
            revalidate_currentness=lambda *_args: True,
            invocation_lane=RelevanceAuthorityLocalReadinessLane(),
            now_unix_ms=lambda: _NOW_UNIX_MS,
        )
        self.assertIs(result.state, RelevanceAuthorityLocalReadinessInvocationState.UNAVAILABLE)
        self.assertIs(
            result.reason,
            RelevanceAuthorityLocalReadinessInvocationReason.ROUTE_NO_LONGER_CURRENT,
        )

    def test_timed_out_readiness_handler_cannot_use_retained_connection_secret(self) -> None:
        started, release, settled = threading.Event(), threading.Event(), threading.Event()
        connection_ready = threading.Event()
        lane = RelevanceAuthorityLocalReadinessLane()
        failures: list[BaseException] = []
        reads: list[object] = []
        current = [_NOW_UNIX_MS]

        def handler(_request: object, context: object) -> object:
            started.set()
            assert isinstance(context, RelevanceAuthorityLocalReadinessProviderContext)
            binding = context.operation_binding_context
            connection = context.require_default_connection("example.database")
            connection_ready.set()
            release.wait(5.0)
            try:
                connection.require_secret("api_key")
            except BaseException as exc:
                failures.append(exc)
            finally:
                settled.set()
            return _response(binding)

        mounted, sealed = self.sealed_route(
            handler=lambda _request, _context: {},
            authority_kind="external",
            readiness_handler=handler,
        )
        scope = self.make_request("external").authority_scope
        deadline = _NOW_UNIX_MS + 250
        connection = self.connection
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
                "resolve_activated_connection_type_in_session",
                return_value=SimpleNamespace(plugin_id=_SOURCE_PLUGIN_ID),
            ),
            patch(
                "branespace.app.services.governance.connection_context.queries."
                "resolve_global_default_connection_in_session",
                return_value=default,
            ),
        ):
            try:
                result = invoke_relevance_authority_local_readiness(
                    app_home=_APP_HOME,
                    plugin_source_roots=(),
                    mounted_runtime=mounted,
                    sealed_route=sealed,
                    authority_scope=scope,
                    operation_id="00000000-0000-4000-8000-000000000780",
                    operation_nonce=_READINESS_NONCE,
                    deadline_unix_ms=deadline,
                    connection_binding_digest=scope.payload["connection"]["binding_digest"],
                    consume_operation_nonce=lambda _value: True,
                    revalidate_grant=lambda *_args: True,
                    revalidate_currentness=lambda *_args: True,
                    invocation_lane=lane,
                    vault=SimpleNamespace(read_secret=read_secret),
                    now_unix_ms=lambda: current[0],
                )
                self.assertTrue(connection_ready.is_set())
                current[0] = deadline
            finally:
                current[0] = deadline
                settle_timed_out_invocation_lane(
                    self, lane=lane, started=started, release=release, settled=settled
                )

        self.assertIs(
            result.state, RelevanceAuthorityLocalReadinessInvocationState.DEADLINE_EXCEEDED
        )
        self.assertEqual(reads, [])
        self.assertEqual(len(failures), 1)
        self.assertIs(type(failures[0]), RuntimeConnectionResolutionError)

    def test_readiness_cannot_release_after_final_grant_crosses_deadline(self) -> None:
        mounted, sealed = self.sealed_route(
            handler=lambda _request, _context: {},
            authority_kind="external",
            readiness_handler=lambda _request, context: _response(
                context.operation_binding_context
            ),
        )
        scope = self.make_request("external").authority_scope
        deadline = _NOW_UNIX_MS + 5_000
        current = [_NOW_UNIX_MS]
        grant_calls = 0

        def grant(*_args: object) -> bool:
            nonlocal grant_calls
            grant_calls += 1
            if grant_calls == 2:
                current[0] = deadline
            return True

        result = invoke_relevance_authority_local_readiness(
            app_home=_APP_HOME,
            plugin_source_roots=(),
            mounted_runtime=mounted,
            sealed_route=sealed,
            authority_scope=scope,
            operation_id="00000000-0000-4000-8000-000000000781",
            operation_nonce=_READINESS_NONCE,
            deadline_unix_ms=deadline,
            connection_binding_digest=scope.payload["connection"]["binding_digest"],
            consume_operation_nonce=lambda _value: True,
            revalidate_grant=grant,
            revalidate_currentness=lambda *_args: True,
            invocation_lane=RelevanceAuthorityLocalReadinessLane(),
            now_unix_ms=lambda: current[0],
        )

        self.assertIs(
            result.state, RelevanceAuthorityLocalReadinessInvocationState.DEADLINE_EXCEEDED
        )
        self.assertEqual(grant_calls, 2)
        self.assertIsNone(result.response)


def _response(
    binding: RelevanceAuthorityLocalReadinessOperationBindingContext,
) -> dict[str, object]:
    return {
        "schema_id": RELEVANCE_AUTHORITY_LOCAL_READINESS_RESPONSE_SCHEMA_ID,
        "schema_version": 1,
        "operation_id": binding.operation_id,
        "operation_route_digest": binding.operation_route_digest,
        "authority_scope_digest": binding.authority_scope_digest,
        "authority_id": binding.authority_id,
        "corpus_id": binding.corpus_id,
        "provider_id": binding.provider_id,
        "provider_runtime_artifact_digest": binding.provider_runtime_artifact_digest,
        "state": "ready",
        "coverage": "complete",
        "freshness": "current",
        "corpus_revision": 9,
        "indexed_through_revision": 9,
        "generation_digest": _sha("c"),
        "ranking": {
            "algorithm_id": "crm.relevance.pgvector.v1",
            "algorithm_digest": _sha("5"),
            "index_generation": 3,
            "ranking_space_id": "crm.relevance.cosine.v1",
            "ranking_space_digest": _sha("6"),
            "rerank_rule_digest": _sha("7"),
        },
    }


if __name__ == "__main__":
    unittest.main()
