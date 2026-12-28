from __future__ import annotations

import unittest
import uuid
from dataclasses import replace

from branespace.kernel.domain.tools.agent.values.primitives import AgentToolContractValidationError
from branespace.kernel.domain.tools.remote.sources import (
    CUSTOM_REMOTE_SOURCE_SCHEMA_ID,
    CustomRemoteSource,
    CustomRemoteSourceContent,
    remote_source_event_payload,
    replay_remote_source_event,
)

from .test_remote_facets import DIGEST, source_payload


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
