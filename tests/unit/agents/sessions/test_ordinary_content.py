"""Ordinary text capture preserves exact optional fields and bounded content."""

import unittest
from dataclasses import replace

from branespace.kernel.domain.agents.inputs.ordinary import OrdinaryCommand
from branespace.kernel.domain.agents.sessions.pending_inputs import PendingInputConflict
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes


class OrdinaryContentTests(unittest.TestCase):
    def command(self):
        return OrdinaryCommand("preset_" + "a" * 32, "rev_" + "b" * 32, ("  hello\n🧠",))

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
