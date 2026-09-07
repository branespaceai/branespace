from __future__ import annotations

import unittest
import uuid
from dataclasses import replace

from branespace.kernel.domain.agent_tools.primitives import AgentToolContractValidationError
from branespace.kernel.domain.remote_tools.sources import (
    CUSTOM_REMOTE_SOURCE_SCHEMA_ID,
    REMOTE_SOURCE_CONNECTION_RELATION,
    CustomRemoteSource,
    CustomRemoteSourceContent,
    remote_source_event_payload,
    replay_remote_source_event,
)
from tests.contract.tools.test_remote_facets import DIGEST, source_payload


def custom_content():
    return {key: value for key, value in source_payload().items() if key != "source_id"} | {
        "schema_id": CUSTOM_REMOTE_SOURCE_SCHEMA_ID
    }


def source_record():
    return CustomRemoteSource(
        str(uuid.uuid4()),
        1,
        "active",
        CustomRemoteSourceContent(custom_content()),
        "conn_" + uuid.uuid4().hex,
        str(uuid.uuid4()),
    )


class CustomSourceContractTests(unittest.TestCase):
    def test_closed_content_is_immutable_and_contains_no_instance_or_selection(self):
        value = custom_content()
        content = CustomRemoteSourceContent(value)
        value["public_name"] = "Changed outside"
        self.assertNotEqual(content.payload["public_name"], value["public_name"])
        for name in (
            "source_id",
            "connection_id",
            "endpoint",
            "secret_refs",
            "client_id",
            "validated_registration_id",
        ):
            with self.subTest(name=name), self.assertRaises(AgentToolContractValidationError):
                CustomRemoteSourceContent(custom_content() | {name: "unexpected"})
        for change in (
            {"schema_version": True},
            {"public_name": "é" * 65},
            {"authentication_class": []},
            {"transport_class": "stdio"},
            {"invoke_contract_digest": DIGEST},
        ):
            with self.subTest(change=change), self.assertRaises(AgentToolContractValidationError):
                CustomRemoteSourceContent(custom_content() | change)

    def test_custom_oauth_content_has_only_local_operator_registration_requirement(self):
        value = custom_content() | {
            "authentication_class": "oauth_bearer",
            "authorization_profile_id": "fixture.oauth",
            "authorization_profile_digest": DIGEST,
            "registration_requirement_class": "local_operator",
        }
        content = CustomRemoteSourceContent(value)
        self.assertEqual(content.payload["registration_requirement_class"], "local_operator")
        for change in (
            {"registration_requirement_class": "plugin_declaration"},
            {"client_registration_declaration_id": "fixture.registration"},
            {"client_registration_declaration_digest": DIGEST},
            {"authorization_profile_id": None},
        ):
            with self.subTest(change=change), self.assertRaises(AgentToolContractValidationError):
                CustomRemoteSourceContent(value | change)

    def test_binding_commits_source_revision_and_exact_connection_relation_separately(self):
        source = source_record()
        same_content = replace(source, revision=2)
        changed_connection = replace(
            source,
            connection_id="conn_" + uuid.uuid4().hex,
            connection_created_event_id=str(uuid.uuid4()),
        )
        self.assertEqual(source.relation_id, same_content.relation_id)
        self.assertEqual(source.relation_id, changed_connection.relation_id)
        self.assertEqual(source.relation_digest, same_content.relation_digest)
        self.assertNotEqual(source.relation_digest, changed_connection.relation_digest)
        self.assertNotEqual(source.binding.digest, same_content.binding.digest)
        self.assertEqual(source.binding.payload["source_content_digest"], source.content.digest)
        self.assertEqual(source.binding.payload["origin_class"], "custom_brane")
        self.assertEqual(
            source.relation_id,
            str(uuid.uuid5(uuid.UUID(source.source_brane_id), REMOTE_SOURCE_CONNECTION_RELATION)),
        )
        self.assertEqual(
            [(p.role, p.target_type.value, p.position) for p in source.relation_participants],
            [("source", "brane", 1), ("connection", "event", 2)],
        )

    def test_complete_history_replays_replacement_disable_and_terminal_deletion(self):
        first = source_record()
        second = replace(
            first,
            revision=2,
            content=CustomRemoteSourceContent(custom_content() | {"public_name": "Replacement"}),
        )
        third, fourth = (
            replace(second, revision=3, state="disabled"),
            replace(second, revision=4, state="deleted"),
        )
        current = None
        for expected in (first, second, third, fourth):
            event_type, payload = remote_source_event_payload(current, expected)
            current = replay_remote_source_event(current, event_type, payload)
            self.assertEqual(current, expected)
        for state in ("active", "disabled", "deleted"):
            with self.subTest(state=state), self.assertRaises(AgentToolContractValidationError):
                remote_source_event_payload(fourth, replace(fourth, revision=5, state=state))
        with self.assertRaises(AgentToolContractValidationError):
            remote_source_event_payload(third, replace(third, revision=4, state="active"))

    def test_digest_only_wrong_revision_and_forged_facts_cannot_replay(self):
        source = source_record()
        event_type, payload = remote_source_event_payload(None, source)
        for missing in payload:
            with self.subTest(missing=missing), self.assertRaises(AgentToolContractValidationError):
                replay_remote_source_event(
                    None,
                    event_type,
                    {key: value for key, value in payload.items() if key != missing},
                )
        for change in (
            {"revision": True},
            {"revision": 2},
            {"source_binding_digest": DIGEST},
            {"content_digest": DIGEST},
            {"extra": None},
        ):
            with self.subTest(change=change), self.assertRaises(AgentToolContractValidationError):
                replay_remote_source_event(None, event_type, dict(payload) | change)
        kind, fact = remote_source_event_payload(source, replace(source, revision=2))
        for current, change in (
            (None, {}),
            (source, {"expected_revision": True}),
            (source, {"expected_revision": 2}),
            (source, {"source_brane_id": str(uuid.uuid4())}),
        ):
            with self.subTest(change=change), self.assertRaises(AgentToolContractValidationError):
                replay_remote_source_event(current, kind, dict(fact) | change)

    def test_transition_cannot_hide_content_changes_or_overflow(self):
        source = source_record()
        with self.assertRaises(AgentToolContractValidationError):
            remote_source_event_payload(
                source,
                replace(
                    source, state="disabled", revision=2, connection_id="conn_" + uuid.uuid4().hex
                ),
            )
        last = replace(source, revision=2**63 - 1)
        with self.assertRaises(AgentToolContractValidationError):
            replace(last, revision=last.revision + 1)
        with self.assertRaises(AgentToolContractValidationError):
            remote_source_event_payload(source, replace(source, revision=3))
