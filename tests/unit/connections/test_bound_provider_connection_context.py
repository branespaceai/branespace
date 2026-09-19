from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from branespace.app.services.extensions.runtime import ProviderHandlerReference
from branespace.app.services.governance.capabilities.invocations.queries import (
    invoke_provider_handler,
)
from branespace.app.services.governance.connection_context import (
    ProviderInvocationContext,
    RuntimeConnectionResolutionError,
)
from branespace.app.services.governance.connection_context import queries as connection_queries
from branespace.kernel.domain.capabilities.capability_invocations import (
    CapabilityInvocationRequestEnvelope,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN

CALLER_PLUGIN_ID = "ai.example.bound_connection_caller"
CAPABILITY_NAME = "example.bound_connection"
PROVIDER_ID = "ai.example.bound_connection_provider"
PROVIDER_PLUGIN_ID = "ai.example.bound_connection_plugin"
BOUND_CONNECTION_TYPE_ID = "ai.example.bound_connection_plugin.primary.v1"
OTHER_CONNECTION_TYPE_ID = "ai.example.bound_connection_plugin.other.v1"


class BoundProviderConnectionContextTests(unittest.TestCase):
    def test_default_context_remains_unrestricted(self) -> None:
        resolved = SimpleNamespace(connection_type_id=OTHER_CONNECTION_TYPE_ID)
        with tempfile.TemporaryDirectory() as tmpdir:
            context = ProviderInvocationContext(
                app_home=Path(tmpdir),
                plugin_source_roots=(),
                selected_provider_plugin_id=PROVIDER_PLUGIN_ID,
                vault=FailOnAccessVault(),
                bound_connection_type_id=BOUND_CONNECTION_TYPE_ID,
            )
            with patch.object(
                connection_queries,
                "_resolve_default_connection",
                return_value=resolved,
            ) as resolve:
                connection = context.require_default_connection(OTHER_CONNECTION_TYPE_ID)

        self.assertIs(connection, resolved)
        self.assertEqual(resolve.call_args.kwargs["connection_type_id"], OTHER_CONNECTION_TYPE_ID)

    def test_enforced_context_allows_only_the_exact_bound_type(self) -> None:
        resolved = SimpleNamespace(connection_type_id=BOUND_CONNECTION_TYPE_ID)
        with tempfile.TemporaryDirectory() as tmpdir:
            context = ProviderInvocationContext(
                app_home=Path(tmpdir),
                plugin_source_roots=(),
                selected_provider_plugin_id=PROVIDER_PLUGIN_ID,
                vault=FailOnAccessVault(),
                enforce_bound_connection_type=True,
                bound_connection_type_id=BOUND_CONNECTION_TYPE_ID,
            )
            with patch.object(
                connection_queries,
                "_resolve_default_connection",
                return_value=resolved,
            ) as resolve:
                connection = context.require_default_connection(BOUND_CONNECTION_TYPE_ID)

        self.assertIs(connection, resolved)
        resolve.assert_called_once()

    def test_enforced_context_denies_a_different_type_before_resolution(self) -> None:
        vault = FailOnAccessVault()
        with tempfile.TemporaryDirectory() as tmpdir:
            context = ProviderInvocationContext(
                app_home=Path(tmpdir),
                plugin_source_roots=(),
                selected_provider_plugin_id=PROVIDER_PLUGIN_ID,
                vault=vault,
                enforce_bound_connection_type=True,
                bound_connection_type_id=BOUND_CONNECTION_TYPE_ID,
            )
            with (
                patch.object(connection_queries, "_resolve_default_connection") as resolve,
                self.assertRaises(RuntimeConnectionResolutionError) as error,
            ):
                context.require_default_connection(OTHER_CONNECTION_TYPE_ID)

        self.assertEqual(str(error.exception), "connection unavailable")
        self.assertIsNone(error.exception.__cause__)
        resolve.assert_not_called()
        self.assertEqual(vault.accesses, [])

    def test_enforced_none_binding_denies_all_connection_access(self) -> None:
        vault = FailOnAccessVault()
        with tempfile.TemporaryDirectory() as tmpdir:
            context = ProviderInvocationContext(
                app_home=Path(tmpdir),
                plugin_source_roots=(),
                selected_provider_plugin_id=PROVIDER_PLUGIN_ID,
                vault=vault,
                enforce_bound_connection_type=True,
                bound_connection_type_id=None,
            )
            with (
                patch.object(connection_queries, "_resolve_default_connection") as resolve,
                self.assertRaises(RuntimeConnectionResolutionError) as error,
            ):
                context.require_default_connection(BOUND_CONNECTION_TYPE_ID)

        self.assertEqual(str(error.exception), "connection unavailable")
        self.assertIsNone(error.exception.__cause__)
        resolve.assert_not_called()
        self.assertEqual(vault.accesses, [])

    def test_provider_handler_host_propagates_exact_connection_constraint(self) -> None:
        vault = FailOnAccessVault()

        def handle(_request, context):
            context.require_default_connection(OTHER_CONNECTION_TYPE_ID)
            return {"state": "must-not-succeed"}

        with tempfile.TemporaryDirectory() as tmpdir:
            preparation, request = invocation_inputs(Path(tmpdir))
            with patch.object(connection_queries, "_resolve_default_connection") as resolve:
                result = invoke_provider_handler(
                    preparation=preparation,
                    request_envelope=request,
                    handler_ref=ProviderHandlerReference(
                        provider_id=PROVIDER_ID,
                        provider_plugin_id=PROVIDER_PLUGIN_ID,
                        capability_name=CAPABILITY_NAME,
                        handler=handle,
                    ),
                    plugin_source_roots=(),
                    vault=vault,
                    enforce_bound_connection_type=True,
                    bound_connection_type_id=BOUND_CONNECTION_TYPE_ID,
                )

        self.assertEqual(result.invocation_state, "provider_failed")
        self.assertEqual(result.invocation_reason, "provider handler raised an exception.")
        self.assertEqual(result.provider_error_type, "ProviderError")
        self.assertNotIn(OTHER_CONNECTION_TYPE_ID, result.invocation_reason)
        resolve.assert_not_called()
        self.assertEqual(vault.accesses, [])

    def test_provider_handler_host_allows_the_exact_bound_connection_type(self) -> None:
        resolved = SimpleNamespace(connection_type_id=BOUND_CONNECTION_TYPE_ID)

        def handle(_request, context):
            connection = context.require_default_connection(BOUND_CONNECTION_TYPE_ID)
            return {"connection_type_id": connection.connection_type_id}

        with tempfile.TemporaryDirectory() as tmpdir:
            preparation, request = invocation_inputs(Path(tmpdir))
            with patch.object(
                connection_queries,
                "_resolve_default_connection",
                return_value=resolved,
            ) as resolve:
                result = invoke_provider_handler(
                    preparation=preparation,
                    request_envelope=request,
                    handler_ref=ProviderHandlerReference(
                        provider_id=PROVIDER_ID,
                        provider_plugin_id=PROVIDER_PLUGIN_ID,
                        capability_name=CAPABILITY_NAME,
                        handler=handle,
                    ),
                    plugin_source_roots=(),
                    vault=FailOnAccessVault(),
                    enforce_bound_connection_type=True,
                    bound_connection_type_id=BOUND_CONNECTION_TYPE_ID,
                )

        self.assertEqual(result.invocation_state, "succeeded")
        self.assertEqual(
            result.response_envelope.data,
            {"connection_type_id": BOUND_CONNECTION_TYPE_ID},
        )
        resolve.assert_called_once()


class FailOnAccessVault:
    def __init__(self) -> None:
        self.accesses: list[str] = []

    def has_secret(self, secret_ref):
        self.accesses.append(f"has:{secret_ref}")
        raise AssertionError("connection denial must precede secret access")

    def read_secret(self, secret_ref):
        self.accesses.append(f"read:{secret_ref}")
        raise AssertionError("connection denial must precede secret access")

    def store_secret(self, secret_ref, secret_value):
        self.accesses.append(f"store:{secret_ref}")
        raise AssertionError("invocation must not store secrets")

    def update_secret(self, secret_ref, secret_value):
        self.accesses.append(f"update:{secret_ref}")
        raise AssertionError("invocation must not update secrets")

    def delete_secret(self, secret_ref):
        self.accesses.append(f"delete:{secret_ref}")
        raise AssertionError("invocation must not delete secrets")


def invocation_inputs(app_home: Path):
    request = CapabilityInvocationRequestEnvelope(
        invocation_id="bound-connection-invocation",
        command_name="test bound provider connection",
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        caller_plugin_id=CALLER_PLUGIN_ID,
        capability_name=CAPABILITY_NAME,
        requested_provider_id=PROVIDER_ID,
        selected_provider_id=PROVIDER_ID,
        selected_provider_plugin_id=PROVIDER_PLUGIN_ID,
        selected_capability_name=CAPABILITY_NAME,
        selected_risk_class="high",
        payload={},
    )
    preparation = SimpleNamespace(
        app_home=app_home,
        command_name=request.command_name,
        command_origin=request.command_origin,
        command_allowed=True,
        command_reason="test command allowed",
        caller_plugin_id=request.caller_plugin_id,
        capability_name=request.capability_name,
        requested_provider_id=request.requested_provider_id,
    )
    return preparation, request


if __name__ == "__main__":
    unittest.main()
