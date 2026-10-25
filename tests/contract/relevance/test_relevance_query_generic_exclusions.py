from __future__ import annotations

import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from branespace.app.services.extensions.runtime import ProviderHandlerReference
from branespace.app.services.governance.capabilities.invocation_preflights import (
    generic_capability_invocation_unsupported_reason,
    inspect_capability_invocation_preflight,
)
from branespace.app.services.governance.capabilities.invocation_traces import (
    commands as trace_commands,
)
from branespace.app.services.governance.capabilities.invocation_traces import (
    invoke_capability_provider_with_trace,
)
from branespace.app.services.governance.capabilities.invocations import (
    PreparedCapabilityProviderInvocation,
    invoke_capability_provider,
    invoke_prepared_capability_provider,
)
from branespace.app.services.governance.capabilities.invocations import (
    membrane as invocation_membrane,
)
from branespace.app.services.governance.capabilities.invocations import (
    queries as invocation_queries,
)
from branespace.app.services.governance.local_access.http_capability_invocations import (
    commands as local_http_commands,
)
from branespace.kernel.domain.capabilities.capability_invocations import (
    CapabilityInvocationRequestEnvelope,
)
from branespace.kernel.domain.governance.commands import (
    LOCAL_CLI_COMMAND_ORIGIN,
    LOCAL_HTTP_COMMAND_ORIGIN,
)
from branespace.kernel.domain.relevance.query_v1 import RELEVANCE_QUERY_CAPABILITY_NAME
from tests.support.substrate.home import sqlite_storage_provider

_CALLER_PLUGIN_ID = "ai.example.relevance_consumer"
_PROVIDER_ID = "ai.example.relevance_provider"
_OTHER_CAPABILITY_NAME = "fixture.echo"
_UNSUPPORTED_REASON = "relevance.query is not available through generic capability invocation."


def _prepared_invocation(
    *,
    preparation_capability_name: str,
    request_capability_name: str,
    selected_capability_name: str,
) -> PreparedCapabilityProviderInvocation:
    request = CapabilityInvocationRequestEnvelope(
        invocation_id="forged-relevance-query-invocation",
        command_name="kernel.capability_invocations.invoke",
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        caller_plugin_id=_CALLER_PLUGIN_ID,
        capability_name=request_capability_name,
        requested_provider_id=_PROVIDER_ID,
        selected_provider_id=_PROVIDER_ID,
        selected_provider_plugin_id=_PROVIDER_ID,
        selected_capability_name=selected_capability_name,
        selected_risk_class="high",
        payload={},
    )
    preparation = SimpleNamespace(
        app_home=Path("/must/not-be-used"),
        command_name="kernel.capability_invocations.invoke",
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        command_allowed=True,
        command_reason="command origin allowed.",
        caller_plugin_id=_CALLER_PLUGIN_ID,
        capability_name=preparation_capability_name,
        requested_provider_id=_PROVIDER_ID,
        preparation_state="ready",
        preparation_reason="ready",
        request_envelope=request,
    )
    return PreparedCapabilityProviderInvocation(
        preparation=preparation,
        request_envelope=request,
        response_envelope=None,
        plugin_source_roots=(),
    )


class RelevanceQueryGenericExclusionTests(unittest.TestCase):
    def test_exact_capability_is_excluded_without_reserving_neighboring_names(self) -> None:
        self.assertEqual(
            generic_capability_invocation_unsupported_reason(RELEVANCE_QUERY_CAPABILITY_NAME),
            _UNSUPPORTED_REASON,
        )
        for neighboring_name in (
            "relevance.query.v2",
            "relevance.queries",
            "relevance.query.custom",
        ):
            with self.subTest(neighboring_name=neighboring_name):
                self.assertIsNone(
                    generic_capability_invocation_unsupported_reason(neighboring_name)
                )

    def test_generic_preflight_and_invocation_stop_before_admission_or_runtime(self) -> None:
        with patch(
            "branespace.app.services.governance.capabilities.invocation_preflights.queries."
            "inspect_capability_admission"
        ) as admission:
            preflight = inspect_capability_invocation_preflight(
                home=Path("/must/not-be-resolved"),
                caller_plugin_id=_CALLER_PLUGIN_ID,
                capability_name=RELEVANCE_QUERY_CAPABILITY_NAME,
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                provider_id=_PROVIDER_ID,
            )

        self.assertEqual(preflight.preflight_state, "command_denied")
        self.assertEqual(preflight.preflight_reason, _UNSUPPORTED_REASON)
        self.assertIsNone(preflight.app_home)
        admission.assert_not_called()

        with patch.object(
            invocation_queries,
            "prepare_capability_provider_invocation",
        ) as prepare:
            result = invoke_capability_provider(
                storage_provider=object(),
                home=Path("/must/not-be-resolved"),
                caller_plugin_id=_CALLER_PLUGIN_ID,
                capability_name=RELEVANCE_QUERY_CAPABILITY_NAME,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload=object(),
                provider_id=_PROVIDER_ID,
            )

        self.assertEqual(result.invocation_state, "command_denied")
        self.assertEqual(result.invocation_reason, _UNSUPPORTED_REASON)
        self.assertIsNone(result.app_home)
        prepare.assert_not_called()

        with patch.object(
            local_http_commands,
            "prepare_local_http_capability_provider_invocation",
        ) as prepare_http:
            local_http = local_http_commands.invoke_capability_from_local_http(
                home=Path("/must/not-be-resolved"),
                authority_scope="local-node:test",
                idempotency_key="must-not-be-reserved",
                caller_plugin_id=_CALLER_PLUGIN_ID,
                capability_name=RELEVANCE_QUERY_CAPABILITY_NAME,
                payload=object(),
                provider_id=_PROVIDER_ID,
                storage_provider=None,
            )

        self.assertEqual(local_http.result_state, "command_denied")
        self.assertEqual(local_http.result_reason, _UNSUPPORTED_REASON)
        prepare_http.assert_not_called()

        with (
            patch.object(trace_commands, "invoke_capability_provider") as invoke,
            patch.object(
                trace_commands,
                "trace_capability_provider_invocation_result",
            ) as trace,
        ):
            traced = invoke_capability_provider_with_trace(
                storage_provider=sqlite_storage_provider(Path("/must/not-be-resolved")),
                home=Path("/must/not-be-resolved"),
                caller_plugin_id=_CALLER_PLUGIN_ID,
                capability_name=RELEVANCE_QUERY_CAPABILITY_NAME,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload=object(),
                provider_id=_PROVIDER_ID,
            )

        self.assertEqual(traced.invocation_result.invocation_state, "command_denied")
        self.assertEqual(traced.invocation_result.invocation_reason, _UNSUPPORTED_REASON)
        self.assertEqual(traced.trace_state, "skipped")
        invoke.assert_not_called()
        trace.assert_not_called()

    def test_forged_prepared_or_handler_identity_never_reaches_context_or_callback(self) -> None:
        identity_cases = (
            (
                RELEVANCE_QUERY_CAPABILITY_NAME,
                _OTHER_CAPABILITY_NAME,
                _OTHER_CAPABILITY_NAME,
            ),
            (
                _OTHER_CAPABILITY_NAME,
                RELEVANCE_QUERY_CAPABILITY_NAME,
                _OTHER_CAPABILITY_NAME,
            ),
            (
                _OTHER_CAPABILITY_NAME,
                _OTHER_CAPABILITY_NAME,
                RELEVANCE_QUERY_CAPABILITY_NAME,
            ),
        )
        for preparation_name, request_name, selected_name in identity_cases:
            prepared = _prepared_invocation(
                preparation_capability_name=preparation_name,
                request_capability_name=request_name,
                selected_capability_name=selected_name,
            )
            with (
                self.subTest(
                    preparation_name=preparation_name,
                    request_name=request_name,
                    selected_name=selected_name,
                ),
                patch.object(
                    invocation_queries,
                    "_invoke_untyped_prepared_capability_provider",
                ) as raw_invoke,
            ):
                result = invoke_prepared_capability_provider(prepared)

            self.assertEqual(result.invocation_state, "command_denied")
            self.assertEqual(result.invocation_reason, _UNSUPPORTED_REASON)
            raw_invoke.assert_not_called()

        handler = MagicMock()
        for request_name, selected_name, handler_name in identity_cases:
            prepared = _prepared_invocation(
                preparation_capability_name=_OTHER_CAPABILITY_NAME,
                request_capability_name=request_name,
                selected_capability_name=selected_name,
            )
            reference = ProviderHandlerReference(
                provider_id=_PROVIDER_ID,
                provider_plugin_id=_PROVIDER_ID,
                capability_name=handler_name,
                handler=handler,
            )
            with (
                self.subTest(
                    request_name=request_name,
                    selected_name=selected_name,
                    handler_name=handler_name,
                ),
                patch.object(
                    invocation_membrane,
                    "default_secret_vault_registry",
                ) as vault_registry,
                patch.object(
                    invocation_membrane,
                    "ProviderInvocationContext",
                ) as context_constructor,
            ):
                result = invocation_queries.invoke_provider_handler(
                    preparation=prepared.preparation,
                    request_envelope=prepared.request_envelope,
                    handler_ref=reference,
                    plugin_source_roots=(),
                    vault=None,
                )

            self.assertEqual(result.invocation_state, "command_denied")
            self.assertEqual(result.invocation_reason, _UNSUPPORTED_REASON)
            vault_registry.assert_not_called()
            context_constructor.assert_not_called()
        handler.assert_not_called()


if __name__ == "__main__":
    unittest.main()
