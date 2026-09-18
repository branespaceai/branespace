from __future__ import annotations

import unittest
from uuid import UUID

from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.remote_tools.recipient_acceptance import (
    RECIPIENT_ACCEPTANCE_EVENTS,
    STATIC_MCP_RECIPIENT_SCHEMA_ID,
    StaticMcpRecipientAcceptance,
    recipient_accepted_event,
    recipient_invalidated_event,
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
    def test_canonical_acceptance_invalidation_and_fresh_repair_never_revive_the_old_digest(self):
        initial = recipient_record()
        current = replay_recipient_acceptance(
            None, RECIPIENT_ACCEPTANCE_EVENTS[0], accepted(None, initial)
        )
        invalidation = recipient_invalidated_event(current)
        self.assertEqual(invalidation["acceptance_digest"], initial.digest)
        current = replay_recipient_acceptance(current, RECIPIENT_ACCEPTANCE_EVENTS[1], invalidation)
        self.assertEqual(
            (current.payload["state"], current.payload["revision"]), ("invalidated", 2)
        )
        repaired = recipient_record(revision=3)
        self.assertEqual(
            replay_recipient_acceptance(
                current, RECIPIENT_ACCEPTANCE_EVENTS[0], accepted(current, repaired)
            ),
            repaired,
        )
        self.assertNotEqual(initial.digest, repaired.digest)
        self.assertEqual(initial.payload["acceptance_id"], repaired.payload["acceptance_id"])
        self.assertEqual(initial.relation_participants, repaired.relation_participants)
        self.assertEqual(
            initial.relation_participants[1].target_id, initial.payload["connection_event_id"]
        )

    def test_identity_is_exact_for_plugin_or_custom_source_and_connection(self):
        original = recipient_record()
        for source in (str(UUID(int=3)), "ai.branespace.other.source"):
            identity = static_mcp_recipient_acceptance_id(
                connection_id=original.payload["connection_id"], source_id=source
            )
            self.assertNotEqual(identity, original.payload["acceptance_id"])
            self.assertEqual(str(UUID(identity)), identity)
            replacement = recipient_record(source_id=source, acceptance_id=identity)
            with self.assertRaises(ValueError):
                accepted(original, recipient_record(**dict(replacement.payload, revision=2)))
        for source in (None, True, "https://mcp.example/endpoint", "a" * 256):
            with self.subTest(source=source), self.assertRaises(ValueError):
                static_mcp_recipient_acceptance_id(
                    connection_id=original.payload["connection_id"], source_id=source
                )
        self.assertNotEqual(
            original.payload["acceptance_id"],
            static_mcp_recipient_acceptance_id(
                connection_id="conn_" + "2" * 32, source_id=original.payload["source_id"]
            ),
        )

    def test_closed_record_is_immutable_and_rejects_raw_fields_oauth_and_invalid_revisions(self):
        record = recipient_record()
        with self.assertRaises(TypeError):
            record.payload["state"] = "invalidated"
        for changes in (
            {"secret_ref": "os:private"},
            {"credential_revision": 1},
            {"authentication_class": "oauth_bearer"},
            {"revision": True},
            {"revision": 0},
            {"connection_revision": 2**63},
            {"connection_event_id": "not-uuid"},
            {"state": "ready"},
            {"source_binding_digest": "not-digest"},
            {"trusted_rendering_digest": "private rendered text"},
        ):
            with self.subTest(fields=list(changes)), self.assertRaises(ValueError):
                recipient_record(**changes)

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

    def test_invalidation_is_exact_content_free_and_cannot_skip_or_repeat_a_predecessor(self):
        initial = recipient_record()
        event = recipient_invalidated_event(initial)
        invalidated = replay_recipient_acceptance(initial, RECIPIENT_ACCEPTANCE_EVENTS[1], event)
        self.assertEqual(event["diagnostic_code"], "credential_reflection_blocked")
        for current in (None, invalidated, recipient_record(revision=3)):
            with self.assertRaises(ValueError):
                replay_recipient_acceptance(current, RECIPIENT_ACCEPTANCE_EVENTS[1], event)
        for changes in (
            {"diagnostic_code": "provider_failure"},
            {"acceptance_digest": invalidated.digest},
            {"matched_bytes": "private"},
            {"record": initial.payload},
        ):
            with self.assertRaises(ValueError):
                replay_recipient_acceptance(
                    initial, RECIPIENT_ACCEPTANCE_EVENTS[1], event | changes
                )
        with self.assertRaises(ValueError):
            recipient_invalidated_event(invalidated)
        encoded = canonical_json_bytes(event)
        self.assertNotIn(b"endpoint", encoded)
        self.assertNotIn(b"secret_ref", encoded)
        self.assertNotIn(b"bearer_token", encoded)

    def test_proof_is_downstream_of_record_and_fresh_revision_still_needs_an_explicit_acceptance_event(
        self,
    ):
        record = recipient_record()
        first = accepted(None, record)
        other = accepted(
            None,
            record,
            presenter_origin="web_shell",
            presenter_decision_proof_digest="sha256:" + "2" * 64,
        )
        self.assertEqual(first["acceptance_digest"], other["acceptance_digest"])
        self.assertNotEqual(
            first["presenter_decision_proof_digest"], other["presenter_decision_proof_digest"]
        )
        with self.assertRaises(ValueError):
            replay_recipient_acceptance(record, RECIPIENT_ACCEPTANCE_EVENTS[0], first)
        with self.assertRaises(ValueError):
            accepted(None, recipient_record(revision=2))
