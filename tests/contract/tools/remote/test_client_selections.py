from __future__ import annotations

import unittest
from uuid import UUID

from branespace.kernel.domain.agent_tools.declarations.facets import (
    AgentToolRemoteClientBinding,
    AgentToolRemoteSourceBinding,
)
from branespace.kernel.domain.agent_tools.values.primitives import AgentToolContractValidationError
from branespace.kernel.domain.remote_tools.client_selections import (
    REMOTE_CLIENT_SELECTION_SCHEMA_ID,
    SavedRemoteClientSelection,
    remote_client_selection_event,
    remote_client_selection_id,
    replay_remote_client_selection,
)
from branespace.plugin_api.contracts.agent_tools_v1 import (
    AgentToolRemoteClient,
    AgentToolRemoteSource,
)

from .test_remote_facets import DIGEST, client_payload, source_payload


def selection_record():
    source = AgentToolRemoteSourceBinding.from_plugin(
        AgentToolRemoteSource(source_payload()),
        owner_plugin_id="fixture.owner",
        activated_manifest_digest=DIGEST,
        runtime_artifact_revision=DIGEST,
    )
    client = AgentToolRemoteClientBinding.from_client(
        AgentToolRemoteClient(client_payload()),
        provider_plugin_id="fixture.gateway",
        activated_manifest_digest=DIGEST,
        runtime_artifact_revision=DIGEST,
        connection_type_id="fixture.connection",
    )
    connection = "conn_" + UUID(int=1).hex
    return SavedRemoteClientSelection(
        {
            "schema_id": REMOTE_CLIENT_SELECTION_SCHEMA_ID,
            "schema_version": 1,
            "selection_id": remote_client_selection_id(
                connection_id=connection, source_id=source.payload["source_id"]
            ),
            "revision": 1,
            "state": "selected",
            "source_binding": source.payload,
            "client_binding": client.payload,
            "connection_id": connection,
            "connection_revision": 1,
            "connection_event_id": str(UUID(int=2)),
            "connection_binding_digest": DIGEST,
            "endpoint_projection_digest": DIGEST,
            "remote_client_options_snapshot_id": str(UUID(int=3)),
            "option_id": str(UUID(int=4)),
        }
    )


class RemoteClientSelectionContractTests(unittest.TestCase):
    def test_choice_identity_separates_connections_and_normalized_bindings_remain_independent(self):
        record = selection_record()
        identity = remote_client_selection_id(
            connection_id="conn_" + UUID(int=5).hex, source_id="fixture.source"
        )
        self.assertNotEqual(identity, record.payload["selection_id"])
        other = SavedRemoteClientSelection(
            dict(record.payload, selection_id=identity, connection_id="conn_" + UUID(int=5).hex)
        )
        self.assertEqual(other.payload["source_binding"], record.payload["source_binding"])
        self.assertEqual(other.payload["client_binding"], record.payload["client_binding"])
        with self.assertRaises(AgentToolContractValidationError):
            SavedRemoteClientSelection(dict(record.payload, selection_id=identity))

    def test_closed_choice_rejects_authority_credentials_and_forged_revision_values(self):
        value = dict(selection_record().payload)
        for change in (
            {"endpoint": "https://example.invalid/"},
            {"secret_ref": "fixture.secret"},
            {"grant": {}},
            {"schema_version": True},
            {"revision": True},
            {"revision": 0},
            {"revision": 2**63},
            {"connection_revision": False},
            {"state": "active"},
            {"remote_client_options_snapshot_id": "stale"},
        ):
            with self.subTest(change=change), self.assertRaises(AgentToolContractValidationError):
                SavedRemoteClientSelection(value | change)

    def test_replay_requires_exact_predecessors_and_clear_cannot_retarget_a_choice(self):
        selected = selection_record()
        event, payload = remote_client_selection_event(None, selected)
        self.assertEqual(replay_remote_client_selection(None, event, payload), selected)
        cleared = SavedRemoteClientSelection(dict(selected.payload, state="cleared", revision=2))
        event, payload = remote_client_selection_event(selected, cleared)
        self.assertEqual(replay_remote_client_selection(selected, event, payload), cleared)
        for prior in (None, cleared):
            with self.assertRaises(AgentToolContractValidationError):
                replay_remote_client_selection(prior, event, payload)
        altered = SavedRemoteClientSelection(dict(cleared.payload, connection_revision=2))
        with self.assertRaises(AgentToolContractValidationError):
            remote_client_selection_event(selected, altered)
        for change in ({"revision": True}, {"expected_revision": True}, {"ignored": True}):
            with self.assertRaises(AgentToolContractValidationError):
                replay_remote_client_selection(selected, event, dict(payload) | change)
        next_choice = SavedRemoteClientSelection(dict(selected.payload, revision=3))
        event, payload = remote_client_selection_event(cleared, next_choice)
        self.assertEqual(replay_remote_client_selection(cleared, event, payload), next_choice)
