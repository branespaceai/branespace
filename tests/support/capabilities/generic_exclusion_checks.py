"""Contract checks shared by generic capability exclusion tests."""

from collections.abc import Callable
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

from branespace.app.services.extensions.runtime import ProviderHandlerReference
from branespace.app.services.governance.capabilities.invocation_preflights import (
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
from branespace.kernel.domain.governance.commands import (
    LOCAL_CLI_COMMAND_ORIGIN,
    LOCAL_HTTP_COMMAND_ORIGIN,
)
from tests.support.capabilities.generic_exclusions import GenericInvocationFixture
from tests.support.substrate.home import sqlite_storage_provider


def assert_forged_prepared_denied(
    case: TestCase,
    invocation: GenericInvocationFixture,
    identity_cases: tuple[tuple[str, str, str], ...],
    *,
    other_name: str,
    reason: str,
) -> None:
    for preparation_name, request_name, selected_name in identity_cases:
        prepared = invocation.prepared(
            preparation_capability_name=preparation_name,
            request_capability_name=request_name,
            selected_capability_name=selected_name,
        )
        with (
            case.subTest(
                preparation_name=preparation_name,
                request_name=request_name,
                selected_name=selected_name,
            ),
            patch.object(
                invocation_queries,
                "_invoke_untyped_prepared_capability_provider",
                return_value=invocation.successful_result(other_name),
            ) as raw_invoke,
        ):
            result = invoke_prepared_capability_provider(prepared)
            case.assertEqual(result.invocation_state, "command_denied")
            case.assertEqual(result.invocation_reason, reason)
            case.assertIsNone(result.app_home)
            raw_invoke.assert_not_called()


def assert_forged_handlers_denied(
    case: TestCase,
    invocation: GenericInvocationFixture,
    identity_cases: tuple[tuple[str, str, str], ...],
    *,
    other_name: str,
    handler: Callable[[object], object],
    reason: str,
) -> None:
    for request_name, selected_name, handler_name in identity_cases:
        prepared = invocation.prepared(
            preparation_capability_name=other_name,
            request_capability_name=request_name,
            selected_capability_name=selected_name,
        )
        handler_ref = ProviderHandlerReference(
            provider_id=invocation.provider_id,
            provider_plugin_id=invocation.provider_plugin_id,
            capability_name=handler_name,
            handler=handler,
        )
        with (
            case.subTest(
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

        case.assertEqual(result.invocation_state, "command_denied")
        case.assertEqual(result.invocation_reason, reason)
        vault_registry.assert_not_called()


def assert_forged_traces_denied(
    case: TestCase,
    invocation: GenericInvocationFixture,
    identity_cases: tuple[tuple[str, str, str, str], ...],
    reason: str,
) -> None:
    for result_name, preparation_name, request_name, selected_name in identity_cases:
        forged = invocation.forged_result(
            result_capability_name=result_name,
            preparation_capability_name=preparation_name,
            request_capability_name=request_name,
            selected_capability_name=selected_name,
        )
        with (
            case.subTest(
                result_name=result_name,
                preparation_name=preparation_name,
                request_name=request_name,
                selected_name=selected_name,
            ),
            patch.object(trace_commands, "connection_storage") as connection_storage,
            patch.object(trace_commands, "record_trace_event") as record_trace,
        ):
            traced = trace_capability_provider_invocation_result(forged)

        case.assertEqual(traced.invocation_result.invocation_state, "command_denied")
        case.assertEqual(traced.invocation_result.invocation_reason, reason)
        case.assertEqual(traced.trace_state, "skipped")
        connection_storage.assert_not_called()
        record_trace.assert_not_called()


def assert_http_preflight_and_cli_denied(
    case: TestCase,
    invocation: GenericInvocationFixture,
    capability_name: str,
    reason: str,
) -> None:
    with patch(
        "branespace.app.services.governance.capabilities.invocation_preflights.queries."
        "inspect_capability_admission"
    ) as admission:
        preflight = inspect_capability_invocation_preflight(
            home=Path("/must/not-be-resolved"),
            caller_plugin_id=invocation.caller_plugin_id,
            capability_name=capability_name,
            command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
            provider_id=invocation.provider_id,
        )

    case.assertEqual(preflight.preflight_state, "command_denied")
    case.assertEqual(preflight.preflight_reason, reason)
    case.assertIsNone(preflight.app_home)
    admission.assert_not_called()

    with patch.object(
        invocation_queries,
        "prepare_capability_provider_invocation",
    ) as prepare:
        result = invoke_capability_provider(
            storage_provider=object(),
            home=Path("/must/not-be-resolved"),
            caller_plugin_id=invocation.caller_plugin_id,
            capability_name=capability_name,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            payload=object(),
            provider_id=invocation.provider_id,
        )

    case.assertEqual(result.invocation_state, "command_denied")
    case.assertEqual(result.invocation_reason, reason)
    case.assertIsNone(result.app_home)
    prepare.assert_not_called()


def assert_local_http_denied(
    case: TestCase,
    invocation: GenericInvocationFixture,
    capability_name: str,
    reason: str,
) -> None:
    with patch.object(
        local_http_commands,
        "prepare_local_http_capability_provider_invocation",
    ) as prepare_http:
        local_http = local_http_commands.invoke_capability_from_local_http(
            home=Path("/must/not-be-resolved"),
            authority_scope="local-node:test",
            idempotency_key="must-not-be-reserved",
            caller_plugin_id=invocation.caller_plugin_id,
            capability_name=capability_name,
            payload=object(),
            provider_id=invocation.provider_id,
            storage_provider=None,
        )

    case.assertEqual(local_http.result_state, "command_denied")
    case.assertEqual(local_http.result_reason, reason)
    prepare_http.assert_not_called()


def assert_traced_cli_denied(
    case: TestCase,
    invocation: GenericInvocationFixture,
    capability_name: str,
    reason: str,
    *,
    home: str,
) -> None:
    with (
        patch.object(trace_commands, "invoke_capability_provider") as invoke,
        patch.object(
            trace_commands,
            "trace_capability_provider_invocation_result",
        ) as trace,
    ):
        traced = invoke_capability_provider_with_trace(
            storage_provider=sqlite_storage_provider(Path(home)),
            home=Path(home),
            caller_plugin_id=invocation.caller_plugin_id,
            capability_name=capability_name,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            payload=object(),
            provider_id=invocation.provider_id,
        )

    case.assertEqual(traced.invocation_result.invocation_state, "command_denied")
    case.assertEqual(traced.invocation_result.invocation_reason, reason)
    case.assertEqual(traced.trace_state, "skipped")
    invoke.assert_not_called()
    trace.assert_not_called()
