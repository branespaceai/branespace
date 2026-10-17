"""Captured function-tool requests preserve semantics without granting execution."""

import unittest
from dataclasses import replace
from uuid import uuid4

from branespace.kernel.domain.agents.inputs.tools import CapturedReadRequest, FunctionToolCommand
from branespace.kernel.domain.agents.sessions.pending_inputs import PendingInputConflict
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes


class ToolContentTests(unittest.TestCase):
    def command(self):
        return FunctionToolCommand(
            "preset_" + "a" * 32, "rev_" + "b" * 32, ("  hello\n🧠",), 3, 600
        )

    def test_exact_presence_and_opaque_arguments_roundtrip(self):
        request = CapturedReadRequest(
            str(uuid4()), 2, (canonical_json_bytes({"nested": [True, None, {"x": "🧠"}]}),)
        )
        for value in (
            self.command(),
            replace(
                self.command(),
                response_construction_present=True,
                read_requests_present=True,
                surface_present=True,
            ),
            replace(
                self.command(),
                read_requests=(request, request),
                read_requests_present=True,
                attachments_present=True,
                attachment_egress_confirmed_present=True,
            ),
        ):
            self.assertEqual(
                FunctionToolCommand.from_bytes(canonical_json_bytes(value.payload())), value
            )
        self.assertNotEqual(
            self.command().payload(), replace(self.command(), read_requests_present=True).payload()
        )

    def test_invalid_encoding_and_closed_shapes_fail(self):
        value = self.command().payload()
        raw = canonical_json_bytes(value)
        for invalid in (
            raw + b" ",
            b"null",
            b"[]",
            b"not JSON",
            raw.replace(
                b'"family":"function_tools"', b'"family":"function_tools","family":"function_tools"'
            ),
        ):
            with self.subTest(length=len(invalid)), self.assertRaises(PendingInputConflict):
                FunctionToolCommand.from_bytes(invalid)
        for changes in (
            {"extra": 1},
            {"surface": None},
            {"surface": {"authority_scope": None}},
            {"family": "routing"},
            {"submission": value["submission"] | {"read_requests": None}},
            {"submission": value["submission"] | {"attachment_egress_confirmed": 0}},
            {
                "submission": value["submission"]
                | {"goal": [{"type": "text", "text": "x", "extra": True}]}
            },
            {"submission": value["submission"] | {"response_construction": {}}},
        ):
            with self.subTest(keys=tuple(changes)), self.assertRaises(PendingInputConflict):
                FunctionToolCommand.from_bytes(canonical_json_bytes(value | changes))

    def test_aggregate_request_bounds_and_unrecorded_values_fail(self):
        request = CapturedReadRequest(str(uuid4()), 1, (b"{}",))
        for changes in (
            {"computer_allowance": True},
            {"delegation_lifetime_seconds": 9007199254740992},
            {"read_requests": (request,)},
            {"read_requests_present": 1},
            {
                "read_requests": (replace(request, maximum_call_count=32), request),
                "read_requests_present": True,
            },
            {
                "read_requests": (replace(request, arguments=(b"{}",) * 32), request),
                "read_requests_present": True,
            },
            {
                "read_requests": (
                    replace(request, arguments=(canonical_json_bytes({"x": "a" * 66000}),)),
                )
                * 2,
                "read_requests_present": True,
            },
            {"surface_present": False, "authority_scope": "test:scope"},
        ):
            with self.subTest(keys=tuple(changes)), self.assertRaises(ValueError):
                replace(self.command(), **changes)
        for invalid in (b"[]", b"null", b'{"x":1,"x":2}', b'{"x":NaN}', b"{} "):
            with self.subTest(raw=invalid), self.assertRaises(ValueError):
                replace(request, arguments=(invalid,))
