"""Phone-sized approval reviews keep every ADR-159/170 decision fact, exactly escaped."""

import unittest
from types import SimpleNamespace

from branespace.app.services.agents.runs.sequential.callbacks.computer.approval.errors import (
    SequentialComputerOperationApprovalUnavailable,
)
from branespace.app.services.agents.tools.authority.operation_review import _channel_review
from branespace.app.services.governance.remote_channels.computer_presenter import _computer_review
from branespace.kernel.domain.agents.sequential.computer.sequential_computer_operation_approvals import (
    build_sequential_computer_operation_approval_packet,
)
from tests.support.computer.supervision.direct import _request
from tests.unit.agents.run_contracts.test_sequential_computer_operation_approvals import (
    _PRESENTER_NONCE,
    _TOKEN,
    _cli_plan,
    _id,
)

HOSTILE = "\u202eevil\x1b[2J\n<b>&"
MODEL = {"model": {"model_id": "gpt-x"}, "provider": {"provider_plugin_id": "ai.example.llm"}}


def binding(*, effect="side_effecting", auth="none"):
    return SimpleNamespace(
        payload={
            "remote_tool_id": "send_note",
            "capability_name": "crm.simple.contacts.update",
            "effective_policy": {"effect_floor": effect, "data_egress_floor": "external_provider"},
            "authentication_class": auth,
        }
    )


def packet(arguments):
    plan = _cli_plan(request=_request(arguments=arguments))
    return build_sequential_computer_operation_approval_packet(plan, challenge_token=_TOKEN)


class ToolReviewTests(unittest.TestCase):
    def test_each_tool_class_states_its_effect_egress_and_every_argument(self):
        cases = (
            (
                dict(),
                False,
                "Approve this tool call?",
                "crm.simple.contacts.update",
                "may change data or cause other effects",
            ),
            (
                dict(effect="read_only"),
                False,
                "Approve this read?",
                "crm.simple.contacts.update",
                "read-only",
            ),
            (
                dict(effect="read_only"),
                True,
                "Approve this external tool call?",
                "send_note",
                "unclassified external effects",
            ),
        )
        for options, mcp, title, tool, effect in cases:
            with self.subTest(title=title, mcp=mcp):
                text = _channel_review(
                    binding(**options),
                    "https://crm.example/api",
                    {"id": 7, "name": "Ivan"},
                    MODEL,
                    mcp=mcp,
                )
                self.assertEqual(
                    text.splitlines(),
                    [
                        title,
                        f'Tool: "{tool}"',
                        'Destination: "https://crm.example/api"',
                        "Effect: " + effect,
                        'Data egress: "external_provider"',
                        'Result goes to model "gpt-x" via "ai.example.llm".',
                        'Arguments: {"id":7,"name":"Ivan"}',
                    ],
                )

    def test_bearer_credentials_are_disclosed(self):
        for auth in ("static_bearer", "oauth_bearer"):
            with self.subTest(auth=auth):
                text = _channel_review(binding(auth=auth), "https://x.example", {}, MODEL, mcp=True)
                self.assertIn(
                    "Credential: this destination receives your connection's bearer credential.",
                    text.splitlines(),
                )

    def test_arguments_and_destination_are_quoted_literally_and_never_truncated(self):
        long = "x" * 5_000
        text = _channel_review(
            binding(), HOSTILE, {"body": HOSTILE, "long": long}, MODEL, mcp=False
        )
        self.assertTrue(text.isascii())
        self.assertNotIn("\u202e", text)
        self.assertNotIn("\x1b", text)
        self.assertNotIn("<b>", text)
        self.assertEqual(len(text.splitlines()), 7)
        self.assertIn(long, text)
        self.assertIn("\\u202eevil\\u001b[2J\\n\\u003cb\\u003e\\u0026", text)


class ComputerReviewTests(unittest.TestCase):
    def test_the_exact_request_and_trusted_host_warning_only(self):
        self.assertEqual(
            _computer_review(packet(["%s", "hello"])).splitlines(),
            [
                "Approve this command?",
                "It runs as you on this computer without a sandbox. It can read, change or delete "
                "files and use the network, and its effects may not stop. Its output goes to the "
                "Agent's model.",
                'Command: "/bin/printf"',
                'Arguments: ["%s", "hello"]',
                'Folder: "/tmp"',
            ],
        )
        self.assertIn("Arguments: []", _computer_review(packet([])))

    def test_hostile_arguments_are_ascii_escaped_one_per_quoted_item(self):
        text = _computer_review(packet([HOSTILE, 'a", "b']))
        self.assertTrue(all(c == "\n" or " " <= c <= "~" for c in text))
        self.assertIn(
            'Arguments: ["\\u202Eevil\\u001B[2J\\u000A<b>&", "a\\", \\"b"]', text.splitlines()
        )

    def test_internal_identities_never_reach_the_phone(self):
        exact = packet(["%s", "hello"])
        text = _computer_review(exact)
        for value in (
            _id(12),
            _id(10),
            _id(20),
            _id(21),
            _PRESENTER_NONCE,
            exact.fingerprint,
            exact.approval_plan_commitment,
        ):
            self.assertNotIn(value, text)

    def test_a_forged_packet_is_refused(self):
        exact = packet(["%s", "hello"])
        forged = SimpleNamespace(payload=exact.payload, plan=exact.plan)
        with self.assertRaises(SequentialComputerOperationApprovalUnavailable):
            _computer_review(forged)


if __name__ == "__main__":
    unittest.main()
