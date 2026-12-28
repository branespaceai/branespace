"""Closed downstream selection values; live admission and currentness are separate."""

from __future__ import annotations

import unittest
from dataclasses import replace
from uuid import uuid4

from branespace.kernel.domain.external_authorizations.registrations import ExternalRegistrationSlot
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.domain.tools.remote.sources import CustomRemoteSourceContent
from branespace.kernel.services.connections.oauth._journals.selection_events import (
    replay_selection_event,
    selection_event,
)
from branespace.kernel.services.connections.oauth._protocol.values import (
    value_digest,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1 import (
    OAUTH_AUTHORIZATION_PROFILE_ID,
    OAUTH_CLIENT_REGISTRATION_SELECTION_SCHEMA_ID,
    STANDARD_OAUTH_AUTHORIZATION_PROFILE,
    OAuthClientRegistrationSelection,
)
from tests.contract.tools.remote.test_custom_sources import custom_content, source_record

DIGEST = "sha256:" + "1" * 64
OTHER = "sha256:" + "2" * 64


def oauth_source():
    return replace(
        source_record(),
        content=CustomRemoteSourceContent(
            custom_content()
            | {
                "authentication_class": "oauth_bearer",
                "authorization_profile_id": OAUTH_AUTHORIZATION_PROFILE_ID,
                "authorization_profile_digest": STANDARD_OAUTH_AUTHORIZATION_PROFILE.digest,
                "registration_requirement_class": "local_operator",
            }
        ),
    )


def selection_payload(*, source=None, typed=False):
    source = oauth_source() if source is None else source
    parent = (
        {
            "capability_name": "fixture.read",
            "provider_id": "ai.fixture.provider.read",
            "provider_plugin_id": "ai.fixture.provider",
            "activated_manifest_digest": DIGEST,
            "runtime_artifact_revision": DIGEST,
            "contract_steward_plugin_id": "ai.fixture.steward",
            "contract_id": "fixture.read.v1",
            "contract_digest": DIGEST,
            "typed_contract_policy_digest": DIGEST,
            "protected_resource_compatibility_facet_digest": DIGEST,
        }
        if typed
        else {
            "remote_source_binding": to_json_compatible(source.binding.payload),
            "remote_source_binding_digest": source.binding.digest,
        }
    )
    consumer = "typed_capability" if typed else "remote_mcp"
    slot = {"consumer_class": consumer, "connection_id": source.connection_id}
    slot |= (
        {"provider_plugin_id": parent["provider_plugin_id"], "provider_id": parent["provider_id"]}
        if typed
        else {"source_id": source.source_brane_id}
    )
    return {
        "schema_id": OAUTH_CLIENT_REGISTRATION_SELECTION_SCHEMA_ID,
        "schema_version": 1,
        "selection_id": str(uuid4()),
        "revision": 1,
        "slot_digest": value_digest(
            "connection.authorization.oauth.client_registration_selection.slot.v1", slot
        ),
        "consumer_class": consumer,
        "consumer_binding": parent,
        "connection_id": source.connection_id,
        "connection_revision": 3,
        "connection_binding_digest": DIGEST,
        "connection_type_id": source.content.payload["connection_type_id"],
        "connection_type_declaration_digest": source.content.payload[
            "connection_type_declaration_digest"
        ],
        "authorization_profile_id": OAUTH_AUTHORIZATION_PROFILE_ID,
        "authorization_profile_digest": STANDARD_OAUTH_AUTHORIZATION_PROFILE.digest,
        "registration_id": str(uuid4()),
        "registration_record_digest": DIGEST,
        "presenter_origin": "local.cli",
        "presenter_session_id": None,
        "options_snapshot_id": str(uuid4()),
        "options_snapshot_digest": DIGEST,
        "option_id": str(uuid4()),
        "option_expires_at_epoch_ms": 1_900_000_000_000,
        "nonce": "a" * 64,
    }


class RegistrationSelectionContractTests(unittest.TestCase):
    def test_selection_events_reject_omitted_records_repeated_coordinate_drift_and_stale_clear(
        self,
    ):
        selected = OAuthClientRegistrationSelection(selection_payload())
        empty = ExternalRegistrationSlot(selected.payload["slot_digest"])
        kind, valid = selection_event(empty, selected)
        invalid = to_json_compatible(valid)
        invalid.pop("selection_record")
        candidates = [invalid]
        candidates += [
            to_json_compatible(valid) | change
            for change in (
                {"record_digest": OTHER},
                {"subject_id": str(uuid4())},
                {"expected_slot_revision": True},
                {
                    "supersedes_selection_id_and_digest": {
                        "selection_id": str(uuid4()),
                        "record_digest": DIGEST,
                    }
                },
            )
        ]
        for payload in candidates:
            with self.subTest(fields=tuple(payload)), self.assertRaises(ValueError):
                replay_selection_event(empty, kind, payload)
        current, _ = replay_selection_event(empty, kind, valid)
        kind, clear = selection_event(current)
        cleared, _ = replay_selection_event(current, kind, clear)
        with self.assertRaises(ValueError):
            replay_selection_event(cleared, kind, clear)
