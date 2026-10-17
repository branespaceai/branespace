"""Ordinary text capture preserves exact optional fields and bounded content."""

import unittest
from dataclasses import replace

from branespace.kernel.domain.agents.inputs.ordinary import OrdinaryCommand, command_kind
from branespace.kernel.domain.agents.sessions.pending_inputs import PendingInputConflict
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes


class OrdinaryContentTests(unittest.TestCase):
    def command(self):
        return OrdinaryCommand("preset_" + "a" * 32, "rev_" + "b" * 32, ("  hello\n🧠",))

    def test_exact_optional_presence_and_unicode_roundtrip(self):
        for command in (
            self.command(),
            replace(self.command(), model_id_present=True, surface_present=True),
            replace(
                self.command(),
                model_id="🧠" * 255,
                model_id_present=True,
                attachments_present=True,
                attachment_egress_confirmed_present=True,
                sequential_preset_id_present=True,
                sequential_preset_revision_present=True,
                run_defaults_present=True,
                surface_present=True,
                authority_scope="test:scope",
            ),
        ):
            self.assertEqual(OrdinaryCommand.from_payload(command.payload()), command)
            self.assertEqual(
                OrdinaryCommand.from_bytes(canonical_json_bytes(command.payload())), command
            )
        self.assertNotEqual(
            self.command().payload(), replace(self.command(), model_id_present=True).payload()
        )

    def test_noncanonical_and_invalid_shapes_are_rejected(self):
        raw = canonical_json_bytes(self.command().payload())
        for invalid in (
            raw + b" ",
            raw.replace(b'"family":"ordinary"', b'"family":"ordinary","family":"ordinary"'),
            b'{"family":"ordinary","submission":{"goal":NaN}}',
            b"[]",
            b"null",
            b"not JSON",
            b"x" * 131073,
        ):
            with self.subTest(size=len(invalid)), self.assertRaises(PendingInputConflict):
                OrdinaryCommand.from_bytes(invalid)
        body = self.command().payload()
        for extra in (
            {"extra": 1},
            {"submission": []},
            {"surface": None},
            {"surface": {"authority_scope": None}},
            {"surface": {"extra": "value"}},
            {"submission": body["submission"] | {"attachments": None}},
            {"submission": body["submission"] | {"attachment_egress_confirmed": 0}},
            {
                "submission": body["submission"]
                | {"goal": [{"type": "text", "text": "hello", "extra": 1}]}
            },
        ):
            with self.subTest(keys=tuple(extra)), self.assertRaises(PendingInputConflict):
                OrdinaryCommand.from_bytes(canonical_json_bytes(body | extra))

    def test_text_and_presence_bounds_are_closed(self):
        for fields in (
            {"text_blocks": ()},
            {"text_blocks": ("x",) * 33},
            {"text_blocks": ("🧠" * 4097,)},
            {"text_blocks": ("x" * 8193, "x" * 8192)},
            {"text_blocks": ("\ud800",)},
            {"model_id_present": 1},
            {"model_id": "override"},
            {"model_id": "x" * 256, "model_id_present": True},
            {"surface_present": False, "authority_scope": "scope"},
            {"surface_present": True, "presenter_session_id": "invalid"},
        ):
            with self.subTest(keys=tuple(fields)), self.assertRaises(ValueError):
                replace(self.command(), **fields)
        self.assertEqual(
            len(replace(self.command(), text_blocks=("🧠" * 4096,)).text_blocks[0]), 4096
        )

    def test_execution_families_remain_distinct(self):
        base = self.command().payload()
        self.assertEqual(command_kind(base), "ordinary_text")
        for family in ("routing", "function_tools"):
            value = base | {"family": family}
            self.assertEqual(command_kind(value), family)
            with self.assertRaises(PendingInputConflict):
                OrdinaryCommand.from_payload(value)
        value = base | {"submission": base["submission"] | {"run_defaults": {"max_steps": 5}}}
        self.assertEqual(command_kind(value), "ordinary")
        with self.assertRaises(ValueError):
            OrdinaryCommand.from_payload(value)

    def test_contextual_fields_require_exact_presence_and_complete_selection(self):
        base = self.command().payload()
        selected = base["submission"] | dict(
            sequential_preset_id="preset_" + "c" * 32,
            sequential_preset_revision="rev_" + "d" * 32,
            run_defaults=dict(
                computer_allowance=3, delegation_lifetime_seconds=600, response_operators=[]
            ),
        )
        raw = canonical_json_bytes(base | {"submission": selected})
        parsed = OrdinaryCommand.from_bytes(raw)
        self.assertEqual(parsed.payload()["submission"], selected)
        for changed in (
            {"sequential_preset_id": None},
            {"sequential_preset_revision": None},
            {"run_defaults": selected["run_defaults"] | {"computer_allowance": True}},
            {"run_defaults": selected["run_defaults"] | {"computer_allowance": 9007199254740992}},
            {
                "run_defaults": selected["run_defaults"]
                | {"response_operators": ["test.response"] * 33}
            },
            {"attachment_egress_confirmed": True},
        ):
            with self.subTest(fields=tuple(changed)), self.assertRaises(PendingInputConflict):
                OrdinaryCommand.from_bytes(
                    canonical_json_bytes(base | {"submission": selected | changed})
                )
        with self.assertRaises(PendingInputConflict):
            replace(parsed, run_defaults_present=False)
