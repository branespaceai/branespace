"""Router capture retains unresolved identity without changing common controls."""

import unittest
from dataclasses import replace

from branespace.kernel.domain.agents.inputs.routing import RoutingCommand
from branespace.kernel.domain.agents.inputs.tools import FunctionToolCommand
from branespace.kernel.domain.agents.sessions.pending_inputs import PendingInputConflict
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes


class RoutingContentTests(unittest.TestCase):
    def command(self):
        return RoutingCommand(
            "preset_" + "a" * 32, "rev_" + "b" * 32, ("Choose an appropriate destination.",), 3, 600
        )

    def test_roundtrip_preserves_router_identity_and_optional_presence(self):
        for command in (
            self.command(),
            replace(
                self.command(),
                read_requests_present=True,
                response_construction_present=True,
                surface_present=True,
            ),
        ):
            value = command.payload()
            self.assertEqual(value["submission"]["router_profile_id"], command.preset_id)
            self.assertNotIn("preset_id", value["submission"])
            self.assertEqual(RoutingCommand.from_bytes(canonical_json_bytes(value)), command)
            with self.assertRaises(PendingInputConflict):
                FunctionToolCommand.from_bytes(canonical_json_bytes(value))

    def test_conflicting_aliases_and_invalid_controls_are_rejected(self):
        value = self.command().payload()
        for changes in (
            {"preset_id": self.command().preset_id},
            {"computer_allowance": True},
            {"read_requests": None},
            {"expected_revision": "bad"},
        ):
            with self.subTest(keys=tuple(changes)), self.assertRaises(PendingInputConflict):
                RoutingCommand.from_bytes(
                    canonical_json_bytes(value | {"submission": value["submission"] | changes})
                )
        value["submission"].pop("router_profile_id")
        with self.assertRaises(PendingInputConflict):
            RoutingCommand.from_bytes(canonical_json_bytes(value))
