"""Contract checks shared by generic capability exclusion tests."""

from collections.abc import Callable
from unittest import TestCase
from unittest.mock import patch

from branespace.app.services.extensions.runtime import ProviderHandlerReference
from branespace.app.services.governance.capabilities.invocation_traces import (
    commands as trace_commands,
)
from branespace.app.services.governance.capabilities.invocation_traces import (
    trace_capability_provider_invocation_result,
)
from branespace.app.services.governance.capabilities.invocations import (
    membrane as invocation_membrane,
)
from branespace.app.services.governance.capabilities.invocations import (
    queries as invocation_queries,
)
from tests.support.capabilities.generic_exclusions import GenericInvocationFixture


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
