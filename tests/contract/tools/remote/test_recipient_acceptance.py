from __future__ import annotations

import unittest
from uuid import UUID

from branespace.kernel.domain.tools.remote.recipient_acceptance import (
    RECIPIENT_ACCEPTANCE_EVENTS,
    STATIC_MCP_RECIPIENT_SCHEMA_ID,
    StaticMcpRecipientAcceptance,
    recipient_accepted_event,
    replay_recipient_acceptance,
    static_mcp_recipient_acceptance_id,
)

DIGEST = "sha256:" + "1" * 64


def recipient_record(**changes):
    connection = "conn_" + "1" * 32
    source = "ai.branespace.integration.mcp.source.static_bearer"
    return StaticMcpRecipientAcceptance(
        {
            "schema_id": STATIC_MCP_RECIPIENT_SCHEMA_ID,
            "schema_version": 1,
            "acceptance_id": static_mcp_recipient_acceptance_id(
                connection_id=connection, source_id=source
            ),
            "revision": 1,
            "state": "accepted",
            "source_id": source,
            "source_binding_digest": DIGEST,
            "client_binding_digest": DIGEST,
            "connection_id": connection,
            "connection_revision": 1,
            "connection_event_id": str(UUID(int=2)),
            "connection_binding_digest": DIGEST,
            "endpoint_projection_digest": DIGEST,
            "bearer_response_guard_digest": DIGEST,
            "trusted_rendering_digest": DIGEST,
        }
        | changes
    )


def accepted(current, replacement, **changes):
    return recipient_accepted_event(
        current,
        replacement,
        **(
            {
                "presenter_origin": "cli_tty",
                "presenter_decision_proof_digest": DIGEST,
                "catalog_grant_event_id": str(UUID(int=4)),
            }
            | changes
        ),
    )


class StaticMcpRecipientAcceptanceTests(unittest.TestCase):
    def test_event_predecessor_digest_source_proof_and_subject_cannot_be_substituted(self):
        initial = recipient_record()
        event = accepted(None, initial)
        for changes in (
            {"expected_revision": 1},
            {"revision": True},
            {"acceptance_digest": "sha256:" + "2" * 64},
            {"source_binding_digest": "sha256:" + "2" * 64},
            {"acceptance_id": str(UUID(int=9))},
            {"presenter_origin": "model"},
            {"presenter_decision_proof_digest": None},
            {"raw_proof": "private"},
            {"record": dict(initial.payload, state="invalidated")},
        ):
            with self.subTest(fields=list(changes)), self.assertRaises(ValueError):
                replay_recipient_acceptance(None, RECIPIENT_ACCEPTANCE_EVENTS[0], event | changes)
        with self.assertRaises(ValueError):
            replay_recipient_acceptance(None, "unknown.event", event)
        for current in ({}, "private", True):
            with self.assertRaisesRegex(ValueError, "^recipient_acceptance_invalid$"):
                accepted(current, initial)
