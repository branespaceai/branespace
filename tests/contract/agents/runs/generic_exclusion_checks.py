"""Early denial checks shared by the agent and response transform contracts."""

from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

from branespace.app.services.governance.capabilities.invocation_envelopes import (
    prepare_capability_invocation_envelope,
    queries,
)
from branespace.app.services.governance.local_access.http_capability_invocations import (
    commands,
    invoke_capability_from_local_http,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from tests.support.capabilities.generic_exclusions import GenericInvocationFixture
from tests.support.substrate.home import sqlite_storage_provider


def invocation_args(
    invocation: GenericInvocationFixture,
    capability_name: str,
    command_origin: str = LOCAL_CLI_COMMAND_ORIGIN,
):
    return dict(
        home=Path("/must/not/be/resolved"),
        caller_plugin_id=invocation.caller_plugin_id,
        capability_name=capability_name,
        command_origin=command_origin,
        provider_id=invocation.provider_id,
    )


def assert_envelope_denied(case: TestCase, capability_name: str, reason: str) -> None:
    with (
        patch.object(queries, "freeze_invocation_json_object") as freeze_payload,
        patch.object(queries, "inspect_capability_invocation_preflight") as preflight,
    ):
        result = prepare_capability_invocation_envelope(
            home=Path("/must/not/be/resolved"),
            caller_plugin_id=" padded caller remains unvalidated ",
            capability_name=capability_name,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            payload=object(),
            provider_id=" padded provider remains unvalidated ",
        )

    case.assertEqual(result.preparation_state, "command_denied")
    case.assertEqual(result.preparation_reason, reason)
    case.assertIsNone(result.payload_error)
    freeze_payload.assert_not_called()
    preflight.assert_not_called()


def local_http_attempt(invocation: GenericInvocationFixture, capability_name: str):
    with (
        patch.object(commands, "prepare_local_http_capability_provider_invocation") as prepare,
        patch.object(commands, "reserve_command_idempotency") as reserve,
    ):
        result = invoke_capability_from_local_http(
            home=Path("/must/not/be/resolved"),
            authority_scope="must-not-be-processed",
            idempotency_key="must-not-be-reserved",
            caller_plugin_id=invocation.caller_plugin_id,
            capability_name=capability_name,
            payload=object(),
            provider_id=invocation.provider_id,
            storage_provider=sqlite_storage_provider(Path("/must/not/be/resolved")),
        )
    return result, prepare, reserve
