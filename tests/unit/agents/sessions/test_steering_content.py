"""Captured steering has a closed shape and portable finite text bounds."""

import unittest
from uuid import uuid4

from branespace.kernel.domain.agents.sessions.pending_inputs import PendingInputConflict
from branespace.kernel.domain.agents.sessions.steering_input_content import SteeringInputCommand
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes


class SteeringContentTests(unittest.TestCase):
    def test_exact_surface_presence_and_unicode_roundtrip(self):
        for command in (
            SteeringInputCommand("  hello\n🧠"),
            SteeringInputCommand("hello", surface_present=True),
            SteeringInputCommand(
                "hello", True, "test:scope", "http://127.0.0.1:5173", str(uuid4())
            ),
        ):
            self.assertEqual(SteeringInputCommand.from_payload(command.payload()), command)
            self.assertEqual(
                SteeringInputCommand.from_bytes(canonical_json_bytes(command.payload())), command
            )

    def test_text_uses_utf8_byte_bound_and_rejects_invalid_unicode(self):
        self.assertEqual(SteeringInputCommand("🧠" * 4096).text, "🧠" * 4096)
        for text in (None, 7, "", " \n", "a\0b", "x" * 16385, "🧠" * 4097, "\ud800"):
            with self.subTest(kind=type(text)), self.assertRaises(PendingInputConflict):
                SteeringInputCommand(text)

    def test_unknown_fields_and_partial_surfaces_are_rejected(self):
        base = {"family": "steer", "submission": {"text": "hello"}}
        for fields in (
            {"extra": 1},
            {"family": "ordinary"},
            {"submission": {"text": "hello", "extra": 1}},
            {"surface": None},
            {"surface": {"authority_scope": "only-one"}},
            {
                "surface": {
                    "authority_scope": None,
                    "shell_origin": None,
                    "presenter_session_id": None,
                }
            },
        ):
            with self.subTest(fields=tuple(fields)), self.assertRaises(PendingInputConflict):
                SteeringInputCommand.from_payload(base | fields)

    def test_invalid_surface_values_and_presence_are_rejected(self):
        for args in (
            ("hello", 1),
            ("hello", False, "test:scope"),
            ("hello", True, "scope", "http://127.0.0.1:5173", "invalid"),
            ("hello", True, "x" * 513, "http://127.0.0.1:5173", str(uuid4())),
            ("hello", True, "scope", "x" * 2049, str(uuid4())),
        ):
            with self.subTest(size=len(args)), self.assertRaises(PendingInputConflict):
                SteeringInputCommand(*args)

    def test_noncanonical_or_malformed_encodings_are_rejected(self):
        command = SteeringInputCommand("hello")
        raw = canonical_json_bytes(command.payload())
        for invalid in (
            raw + b" ",
            raw.replace(b'"text":"hello"', b'"text":"hello","text":"hello"'),
            b'{"family":"steer","submission":{"text":NaN}}',
            b"[]",
            b"not json",
            b"x" * 131073,
        ):
            with self.subTest(size=len(invalid)), self.assertRaises(PendingInputConflict):
                SteeringInputCommand.from_bytes(invalid)
