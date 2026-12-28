from __future__ import annotations

import unittest

from branespace.kernel.domain.agents.runs.capability_invocation_traces import (
    CapabilityInvocationTraceValidationError,
    parse_capability_invocation_trace_payload,
)


class CapabilityInvocationTracePayloadTests(unittest.TestCase):
    def test_parse_trace_payload_rejects_missing_or_non_integer_version(self) -> None:
        for payload in ({}, {"schema_version": True}, {"schema_version": "2"}):
            with (
                self.subTest(payload=payload),
                self.assertRaises(CapabilityInvocationTraceValidationError),
            ):
                parse_capability_invocation_trace_payload(payload)
