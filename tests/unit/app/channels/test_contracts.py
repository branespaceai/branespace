from __future__ import annotations

import copy
import json
import unittest
from pathlib import Path

from branespace.app.services.governance.capabilities.invocations import invoke_capability_provider
from branespace.app.services.governance.connection_context.queries import (
    ProviderInvocationContext,
    RuntimeConnectionResolutionError,
)
from branespace.app.services.governance.remote_channels.commands import _create_channel_receiver
from branespace.kernel.domain.capabilities.contract_declarations import (
    parse_capability_contract_packages,
)
from branespace.kernel.domain.capabilities.contract_manifests import capability_contract_digest
from branespace.kernel.domain.governance.channel_contracts import (
    CHANNEL_CONTRACT_DIGESTS,
    channel_settings,
    validate_channel_payload,
)
from branespace.kernel.domain.governance.channel_transport import (
    CHANNEL_CONTRACT_STEWARD,
    CHANNEL_INSPECT_CAPABILITY,
    CHANNEL_RECEIVE_CAPABILITY,
    CHANNEL_SEND_CAPABILITY,
)
from branespace.kernel.domain.governance.remote_channels import RemoteRouteBinding


class ChannelContractTests(unittest.TestCase):
    def test_contract_identities_match_inert_steward_manifest(self):
        root = Path(__file__).resolve().parents[4]
        value = json.loads((root / "plugins/core.conversations/plugin.json").read_text())
        self.assertEqual(value["id"], CHANNEL_CONTRACT_STEWARD)
        self.assertEqual(
            {
                item["capability_name"]: capability_contract_digest(
                    steward_plugin_id=CHANNEL_CONTRACT_STEWARD,
                    package=parse_capability_contract_packages([item])[0],
                )
                for item in value["capabilities"]["contracts"]
            },
            dict(CHANNEL_CONTRACT_DIGESTS),
        )

    def test_generic_invocation_rejects_every_channel_before_any_home_or_runtime(self):
        for name in CHANNEL_CONTRACT_DIGESTS:
            for origin in ("local.cli", "local.http", "remote.channel"):
                with self.subTest(name=name, origin=origin):
                    result = invoke_capability_provider(
                        home=Path("/does-not-exist/channel-test"),
                        caller_plugin_id=CHANNEL_CONTRACT_STEWARD,
                        capability_name=name,
                        command_origin=origin,
                        payload={},
                    )
                    self.assertFalse(result.command_allowed)
                    self.assertEqual(result.invocation_state, "command_denied")

    def test_closed_settings_reject_duplicate_noncanonical_nested_and_nonfinite_data(self):
        self.assertEqual(dict(channel_settings('{"path":"/fixture"}')), {"path": "/fixture"})
        for value in ('{"x":1,"x":2}', '{ "x":1}', '{"x":NaN}', '{"x":{}}', "[]"):
            with (
                self.subTest(value=value),
                self.assertRaisesRegex(ValueError, "invalid_channel_settings"),
            ):
                channel_settings(value)

    def test_contracts_bound_payloads_and_do_not_include_rejected_content_in_errors(self):
        route = {
            "account_id": "account",
            "chat_id": "chat",
            "participant_id": "person",
            "direction": "incoming",
            "settings_json": "{}",
        }
        value = {"schema_version": 1, "route": route, "text": "[Branespace] hello"}
        self.assertEqual(validate_channel_payload(CHANNEL_SEND_CAPABILITY, value)["route"], route)
        for text in ("secret no host prefix", "[Branespace] " + "🙂" * 5000):
            with self.assertRaisesRegex(ValueError, "^invalid_channel_contract_payload$"):
                validate_channel_payload(CHANNEL_SEND_CAPABILITY, {**value, "text": text})
        with self.assertRaises(ValueError):
            validate_channel_payload(CHANNEL_RECEIVE_CAPABILITY, {**value, "to": "other"})
        with self.assertRaises(ValueError):
            validate_channel_payload(
                CHANNEL_INSPECT_CAPABILITY,
                {
                    "schema_version": 1,
                    "settings_json": "{}",
                    "direction": "incoming",
                    "text": "secret",
                },
            )

    def test_borrowed_receive_context_is_revoked_after_invocation_scope(self):
        route = RemoteRouteBinding(
            "route",
            1,
            "generation",
            "provider",
            "release",
            "account",
            "chat",
            "person",
            "session",
            "profile",
            "revision",
        )
        receiver = _create_channel_receiver(
            route=route, direction="incoming", require_current=lambda _: True
        )
        context = ProviderInvocationContext(
            app_home=Path("/unused"),
            plugin_source_roots=(),
            selected_provider_plugin_id="ai.example",
            vault=None,
            channel_receive_context=receiver,
            operation_authority_guard=lambda: True,
            enforce_bound_connection_type=True,
        )
        borrowed = context.channel_receive
        self.assertTrue(borrowed.active)
        self.assertFalse(hasattr(borrowed, "take"))
        with self.assertRaises(TypeError):
            copy.copy(borrowed)
        context._invalidate_operation_scope()
        self.assertFalse(borrowed.active)
        with self.assertRaises(RuntimeConnectionResolutionError):
            borrowed.offer(None)


if __name__ == "__main__":
    unittest.main()
