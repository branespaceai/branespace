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
    trace_capability_provider_invocation_result,
)
from branespace.app.services.governance.capabilities.invocations import (
    CapabilityProviderInvocationResult,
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
from branespace.kernel.domain.domain_records.external_authority import (
    DOMAIN_RECORD_EXTERNAL_AUTHORITY_CAPABILITY_NAME,
)
from branespace.kernel.domain.domain_records.plugin_local_authority import (
    DOMAIN_RECORD_PLUGIN_LOCAL_AUTHORITY_CAPABILITY_NAME,
)
from branespace.kernel.domain.governance.commands import (
    LOCAL_CLI_COMMAND_ORIGIN,
    LOCAL_HTTP_COMMAND_ORIGIN,
)
from tests.support.substrate.home import sqlite_storage_provider

_CALLER_PLUGIN_ID = "ai.example.domain_records"
_PROVIDER_ID = "ai.example.domain_records.external"
_PROVIDER_PLUGIN_ID = "ai.example.domain_records"
_OTHER_CAPABILITY_NAME = "fixture.echo"
_UNSUPPORTED_REASON = (
    "domain.records.external_authority is not available through generic capability invocation."
)
_PLUGIN_LOCAL_UNSUPPORTED_REASON = (
    "domain.records.plugin_local_authority is not available through generic capability invocation."
)


def _prepared_invocation(
    *,
    preparation_capability_name: str,
    request_capability_name: str,
    selected_capability_name: str,
) -> PreparedCapabilityProviderInvocation:
    request = CapabilityInvocationRequestEnvelope(
        invocation_id="forged-external-domain-record-invocation",
        command_name="kernel.capability_invocations.invoke",
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        caller_plugin_id=_CALLER_PLUGIN_ID,
        capability_name=request_capability_name,
        requested_provider_id=_PROVIDER_ID,
        selected_provider_id=_PROVIDER_ID,
        selected_provider_plugin_id=_PROVIDER_PLUGIN_ID,
        selected_capability_name=selected_capability_name,
        selected_risk_class="high",
        payload={},
    )
    preparation = SimpleNamespace(
        app_home=Path("/must/not/be/used"),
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


def _forged_result(
    *,
    result_capability_name: str,
    preparation_capability_name: str,
    request_capability_name: str,
    selected_capability_name: str,
) -> CapabilityProviderInvocationResult:
    prepared = _prepared_invocation(
        preparation_capability_name=preparation_capability_name,
        request_capability_name=request_capability_name,
        selected_capability_name=selected_capability_name,
    )
    return CapabilityProviderInvocationResult(
        app_home=Path("/must/not/be/inspected"),
        command_name="kernel.capability_invocations.invoke",
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        command_allowed=True,
        command_reason="command origin allowed.",
        caller_plugin_id=_CALLER_PLUGIN_ID,
        capability_name=result_capability_name,
        requested_provider_id=_PROVIDER_ID,
        invocation_state="succeeded",
        invocation_reason="forged",
        preparation=prepared.preparation,
        request_envelope=prepared.request_envelope,
        response_envelope=None,
        provider_error_type=None,
        provider_error_reason=None,
        response_error=None,
    )


class ExternalDomainRecordAuthorityGenericExclusionTests(unittest.TestCase):
    def test_exact_capability_is_excluded_without_reserving_neighboring_names(self) -> None:
        self.assertEqual(
            generic_capability_invocation_unsupported_reason(
                DOMAIN_RECORD_EXTERNAL_AUTHORITY_CAPABILITY_NAME
            ),
            _UNSUPPORTED_REASON,
        )
        for neighboring_name in (
            "domain.records.external_authority.v2",
            "domain.records.external_authorities",
            "domain.records.external_authority.custom",
        ):
            with self.subTest(neighboring_name=neighboring_name):
                self.assertIsNone(
                    generic_capability_invocation_unsupported_reason(neighboring_name)
                )

    def test_generic_preflight_and_invocation_deny_before_admission_or_runtime(self) -> None:
        for command_origin in (LOCAL_CLI_COMMAND_ORIGIN, LOCAL_HTTP_COMMAND_ORIGIN):
            with (
                self.subTest(command_origin=command_origin),
                patch(
                    "branespace.app.services.governance.capabilities.invocation_preflights.queries."
                    "inspect_capability_admission"
                ) as admission,
            ):
                preflight = inspect_capability_invocation_preflight(
                    home=Path("/must/not/be-resolved"),
                    caller_plugin_id=_CALLER_PLUGIN_ID,
                    capability_name=DOMAIN_RECORD_EXTERNAL_AUTHORITY_CAPABILITY_NAME,
                    command_origin=command_origin,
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
                home=Path("/must/not/be-resolved"),
                caller_plugin_id=_CALLER_PLUGIN_ID,
                capability_name=DOMAIN_RECORD_EXTERNAL_AUTHORITY_CAPABILITY_NAME,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload=object(),
                provider_id=_PROVIDER_ID,
            )

        self.assertEqual(result.invocation_state, "command_denied")
        self.assertEqual(result.invocation_reason, _UNSUPPORTED_REASON)
        self.assertIsNone(result.app_home)
        prepare.assert_not_called()

    def test_prepared_and_handler_sinks_reject_forged_generic_identities(self) -> None:
        identity_cases = (
            (
                DOMAIN_RECORD_EXTERNAL_AUTHORITY_CAPABILITY_NAME,
                _OTHER_CAPABILITY_NAME,
                _OTHER_CAPABILITY_NAME,
            ),
            (
                _OTHER_CAPABILITY_NAME,
                DOMAIN_RECORD_EXTERNAL_AUTHORITY_CAPABILITY_NAME,
                _OTHER_CAPABILITY_NAME,
            ),
            (
                _OTHER_CAPABILITY_NAME,
                _OTHER_CAPABILITY_NAME,
                DOMAIN_RECORD_EXTERNAL_AUTHORITY_CAPABILITY_NAME,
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
            self.assertIsNone(result.app_home)
            raw_invoke.assert_not_called()

        handler_calls = 0

        def handler(_request: object) -> dict[str, bool]:
            nonlocal handler_calls
            handler_calls += 1
            return {"unexpected": True}

        for request_name, selected_name, handler_name in identity_cases:
            prepared = _prepared_invocation(
                preparation_capability_name=_OTHER_CAPABILITY_NAME,
                request_capability_name=request_name,
                selected_capability_name=selected_name,
            )
            handler_ref = ProviderHandlerReference(
                provider_id=_PROVIDER_ID,
                provider_plugin_id=_PROVIDER_PLUGIN_ID,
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
            ):
                result = invocation_queries.invoke_provider_handler(
                    preparation=prepared.preparation,
                    request_envelope=prepared.request_envelope,
                    handler_ref=handler_ref,
                    plugin_source_roots=(),
                    vault=None,
                )

            self.assertEqual(result.invocation_state, "command_denied")
            self.assertEqual(result.invocation_reason, _UNSUPPORTED_REASON)
            vault_registry.assert_not_called()
        self.assertEqual(handler_calls, 0)

    def test_traced_generic_invocation_never_invokes_or_records(self) -> None:
        with (
            patch.object(trace_commands, "invoke_capability_provider") as invoke,
            patch.object(
                trace_commands,
                "trace_capability_provider_invocation_result",
            ) as trace,
        ):
            result = invoke_capability_provider_with_trace(
                storage_provider=sqlite_storage_provider(Path("/must/not/be-resolved")),
                home=Path("/must/not/be-resolved"),
                caller_plugin_id=_CALLER_PLUGIN_ID,
                capability_name=DOMAIN_RECORD_EXTERNAL_AUTHORITY_CAPABILITY_NAME,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload=object(),
                provider_id=_PROVIDER_ID,
            )

        self.assertEqual(result.invocation_result.invocation_state, "command_denied")
        self.assertEqual(result.invocation_result.invocation_reason, _UNSUPPORTED_REASON)
        self.assertEqual(result.trace_state, "skipped")
        invoke.assert_not_called()
        trace.assert_not_called()

    def test_trace_sinks_reject_every_forged_nested_identity(self) -> None:
        identity_cases = (
            (
                DOMAIN_RECORD_EXTERNAL_AUTHORITY_CAPABILITY_NAME,
                _OTHER_CAPABILITY_NAME,
                _OTHER_CAPABILITY_NAME,
                _OTHER_CAPABILITY_NAME,
            ),
            (
                _OTHER_CAPABILITY_NAME,
                DOMAIN_RECORD_EXTERNAL_AUTHORITY_CAPABILITY_NAME,
                _OTHER_CAPABILITY_NAME,
                _OTHER_CAPABILITY_NAME,
            ),
            (
                _OTHER_CAPABILITY_NAME,
                _OTHER_CAPABILITY_NAME,
                DOMAIN_RECORD_EXTERNAL_AUTHORITY_CAPABILITY_NAME,
                _OTHER_CAPABILITY_NAME,
            ),
            (
                _OTHER_CAPABILITY_NAME,
                _OTHER_CAPABILITY_NAME,
                _OTHER_CAPABILITY_NAME,
                DOMAIN_RECORD_EXTERNAL_AUTHORITY_CAPABILITY_NAME,
            ),
        )
        for result_name, preparation_name, request_name, selected_name in identity_cases:
            forged = _forged_result(
                result_capability_name=result_name,
                preparation_capability_name=preparation_name,
                request_capability_name=request_name,
                selected_capability_name=selected_name,
            )
            with (
                self.subTest(
                    result_name=result_name,
                    preparation_name=preparation_name,
                    request_name=request_name,
                    selected_name=selected_name,
                ),
                patch.object(trace_commands, "connection_storage") as connection_storage,
                patch.object(trace_commands, "record_trace_event") as record_trace,
            ):
                traced = trace_capability_provider_invocation_result(forged)

            self.assertEqual(traced.invocation_result.invocation_state, "command_denied")
            self.assertEqual(traced.invocation_result.invocation_reason, _UNSUPPORTED_REASON)
            self.assertEqual(traced.trace_state, "skipped")
            connection_storage.assert_not_called()
            record_trace.assert_not_called()

        forged = _forged_result(
            result_capability_name=DOMAIN_RECORD_EXTERNAL_AUTHORITY_CAPABILITY_NAME,
            preparation_capability_name=_OTHER_CAPABILITY_NAME,
            request_capability_name=_OTHER_CAPABILITY_NAME,
            selected_capability_name=_OTHER_CAPABILITY_NAME,
        )
        with self.assertRaisesRegex(ValueError, "dedicated atomic trace path"):
            trace_commands.record_trace_event(forged)
        with self.assertRaisesRegex(ValueError, "dedicated atomic trace path"):
            trace_commands.trace_payload_from_result(forged)


class PluginLocalDomainRecordAuthorityGenericExclusionTests(unittest.TestCase):
    def test_exact_capability_is_excluded_without_reserving_neighboring_names(self) -> None:
        self.assertEqual(
            generic_capability_invocation_unsupported_reason(
                DOMAIN_RECORD_PLUGIN_LOCAL_AUTHORITY_CAPABILITY_NAME
            ),
            _PLUGIN_LOCAL_UNSUPPORTED_REASON,
        )
        for neighboring_name in (
            "domain.records.plugin_local_authority.v2",
            "domain.records.plugin_local_authorities",
            "domain.records.plugin_local_authority.custom",
        ):
            with self.subTest(neighboring_name=neighboring_name):
                self.assertIsNone(
                    generic_capability_invocation_unsupported_reason(neighboring_name)
                )

    def test_generic_entrypoints_deny_before_admission_runtime_or_trace(self) -> None:
        with patch(
            "branespace.app.services.governance.capabilities.invocation_preflights.queries."
            "inspect_capability_admission"
        ) as admission:
            preflight = inspect_capability_invocation_preflight(
                home=Path("/must/not-be-resolved"),
                caller_plugin_id=_CALLER_PLUGIN_ID,
                capability_name=DOMAIN_RECORD_PLUGIN_LOCAL_AUTHORITY_CAPABILITY_NAME,
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                provider_id=_PROVIDER_ID,
            )

        self.assertEqual(preflight.preflight_state, "command_denied")
        self.assertEqual(preflight.preflight_reason, _PLUGIN_LOCAL_UNSUPPORTED_REASON)
        self.assertIsNone(preflight.app_home)
        admission.assert_not_called()

        with patch.object(
            invocation_queries,
            "prepare_capability_provider_invocation",
        ) as prepare:
            invocation = invoke_capability_provider(
                storage_provider=object(),
                home=Path("/must/not-be-resolved"),
                caller_plugin_id=_CALLER_PLUGIN_ID,
                capability_name=DOMAIN_RECORD_PLUGIN_LOCAL_AUTHORITY_CAPABILITY_NAME,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload=object(),
                provider_id=_PROVIDER_ID,
            )

        self.assertEqual(invocation.invocation_state, "command_denied")
        self.assertEqual(invocation.invocation_reason, _PLUGIN_LOCAL_UNSUPPORTED_REASON)
        self.assertIsNone(invocation.app_home)
        prepare.assert_not_called()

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
                capability_name=DOMAIN_RECORD_PLUGIN_LOCAL_AUTHORITY_CAPABILITY_NAME,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload=object(),
                provider_id=_PROVIDER_ID,
            )

        self.assertEqual(traced.invocation_result.invocation_state, "command_denied")
        self.assertEqual(
            traced.invocation_result.invocation_reason,
            _PLUGIN_LOCAL_UNSUPPORTED_REASON,
        )
        self.assertEqual(traced.trace_state, "skipped")
        invoke.assert_not_called()
        trace.assert_not_called()

        with patch.object(
            local_http_commands,
            "prepare_local_http_capability_provider_invocation",
        ) as prepare_http:
            local_http = local_http_commands.invoke_capability_from_local_http(
                home=Path("/must/not-be-resolved"),
                authority_scope="local-node:test",
                idempotency_key="must-not-be-reserved",
                caller_plugin_id=_CALLER_PLUGIN_ID,
                capability_name=DOMAIN_RECORD_PLUGIN_LOCAL_AUTHORITY_CAPABILITY_NAME,
                payload=object(),
                provider_id=_PROVIDER_ID,
                storage_provider=None,
            )

        self.assertEqual(local_http.result_state, "command_denied")
        self.assertEqual(local_http.result_reason, _PLUGIN_LOCAL_UNSUPPORTED_REASON)
        prepare_http.assert_not_called()

    def test_forged_prepared_and_handler_identities_never_cross_a_callback(self) -> None:
        identity_cases = (
            (
                DOMAIN_RECORD_PLUGIN_LOCAL_AUTHORITY_CAPABILITY_NAME,
                _OTHER_CAPABILITY_NAME,
                _OTHER_CAPABILITY_NAME,
            ),
            (
                _OTHER_CAPABILITY_NAME,
                DOMAIN_RECORD_PLUGIN_LOCAL_AUTHORITY_CAPABILITY_NAME,
                _OTHER_CAPABILITY_NAME,
            ),
            (
                _OTHER_CAPABILITY_NAME,
                _OTHER_CAPABILITY_NAME,
                DOMAIN_RECORD_PLUGIN_LOCAL_AUTHORITY_CAPABILITY_NAME,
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
            self.assertEqual(result.invocation_reason, _PLUGIN_LOCAL_UNSUPPORTED_REASON)
            self.assertIsNone(result.app_home)
            raw_invoke.assert_not_called()

        handler = MagicMock()
        for request_name, selected_name, handler_name in identity_cases:
            prepared = _prepared_invocation(
                preparation_capability_name=_OTHER_CAPABILITY_NAME,
                request_capability_name=request_name,
                selected_capability_name=selected_name,
            )
            handler_ref = ProviderHandlerReference(
                provider_id=_PROVIDER_ID,
                provider_plugin_id=_PROVIDER_PLUGIN_ID,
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
            ):
                result = invocation_queries.invoke_provider_handler(
                    preparation=prepared.preparation,
                    request_envelope=prepared.request_envelope,
                    handler_ref=handler_ref,
                    plugin_source_roots=(),
                    vault=None,
                )

            self.assertEqual(result.invocation_state, "command_denied")
            self.assertEqual(result.invocation_reason, _PLUGIN_LOCAL_UNSUPPORTED_REASON)
            vault_registry.assert_not_called()
        handler.assert_not_called()

    def test_forged_trace_identities_never_touch_database_or_event_sink(self) -> None:
        identity_cases = (
            (
                DOMAIN_RECORD_PLUGIN_LOCAL_AUTHORITY_CAPABILITY_NAME,
                _OTHER_CAPABILITY_NAME,
                _OTHER_CAPABILITY_NAME,
                _OTHER_CAPABILITY_NAME,
            ),
            (
                _OTHER_CAPABILITY_NAME,
                DOMAIN_RECORD_PLUGIN_LOCAL_AUTHORITY_CAPABILITY_NAME,
                _OTHER_CAPABILITY_NAME,
                _OTHER_CAPABILITY_NAME,
            ),
            (
                _OTHER_CAPABILITY_NAME,
                _OTHER_CAPABILITY_NAME,
                DOMAIN_RECORD_PLUGIN_LOCAL_AUTHORITY_CAPABILITY_NAME,
                _OTHER_CAPABILITY_NAME,
            ),
            (
                _OTHER_CAPABILITY_NAME,
                _OTHER_CAPABILITY_NAME,
                _OTHER_CAPABILITY_NAME,
                DOMAIN_RECORD_PLUGIN_LOCAL_AUTHORITY_CAPABILITY_NAME,
            ),
        )
        for result_name, preparation_name, request_name, selected_name in identity_cases:
            forged = _forged_result(
                result_capability_name=result_name,
                preparation_capability_name=preparation_name,
                request_capability_name=request_name,
                selected_capability_name=selected_name,
            )
            with (
                self.subTest(
                    result_name=result_name,
                    preparation_name=preparation_name,
                    request_name=request_name,
                    selected_name=selected_name,
                ),
                patch.object(trace_commands, "connection_storage") as connection_storage,
                patch.object(trace_commands, "record_trace_event") as record_trace,
            ):
                traced = trace_capability_provider_invocation_result(forged)

            self.assertEqual(traced.invocation_result.invocation_state, "command_denied")
            self.assertEqual(
                traced.invocation_result.invocation_reason,
                _PLUGIN_LOCAL_UNSUPPORTED_REASON,
            )
            self.assertEqual(traced.trace_state, "skipped")
            connection_storage.assert_not_called()
            record_trace.assert_not_called()


if __name__ == "__main__":
    unittest.main()
