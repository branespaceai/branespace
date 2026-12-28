"""Early denial checks shared by the agent and response transform contracts."""

from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

from branespace.app.services.governance.capabilities.invocation_envelopes import (
    prepare_capability_invocation_envelope,
    queries,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN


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
