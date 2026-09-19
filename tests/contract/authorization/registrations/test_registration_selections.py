"""Closed downstream selection values; live admission and currentness are separate."""

from __future__ import annotations

import copy
import unittest
from dataclasses import replace
from uuid import uuid4

from branespace.kernel.domain.external_authorizations.registrations import ExternalRegistrationSlot
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.domain.tools.remote.sources import CustomRemoteSourceContent
from branespace.plugin_api.contracts.connection_authorization_oauth_v1 import (
    OAUTH_AUTHORIZATION_PROFILE_ID,
    OAUTH_CLIENT_REGISTRATION_SELECTION_SCHEMA_ID,
    STANDARD_OAUTH_AUTHORIZATION_PROFILE,
    OAuthClientRegistrationSelection,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._journals.selection_events import (
    replay_selection_event,
    selection_event,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._protocol.values import (
    value_digest,
)
from tests.contract.authorization.protocol.test_oauth_contracts import frozen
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
    def test_one_publication_replaces_exact_predecessor_and_clear_retains_slot_revision(self):
        first = OAuthClientRegistrationSelection(selection_payload())
        empty = ExternalRegistrationSlot(first.payload["slot_digest"])
        kind, event = selection_event(empty, first)
        one, retained = replay_selection_event(empty, kind, event)
        self.assertEqual(retained, first)
        second = OAuthClientRegistrationSelection(
            to_json_compatible(first.payload) | {"selection_id": str(uuid4()), "revision": 2}
        )
        kind, event = selection_event(one, second)
        self.assertEqual(
            event["supersedes_selection_id_and_digest"]["selection_id"],
            first.payload["selection_id"],
        )
        two, _ = replay_selection_event(one, kind, event)
        self.assertEqual(two.current.registration_id, second.payload["selection_id"])
        kind, event = selection_event(two)
        cleared, _ = replay_selection_event(two, kind, event)
        self.assertEqual(cleared.revision, 3)
        self.assertIsNone(cleared.current)
        with self.assertRaises(ValueError):
            replay_selection_event(cleared, *selection_event(empty, first))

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

    def test_exact_remote_and_typed_fields_match_the_companion(self):
        expected = frozen("Frozen registration selections")
        for typed in (False, True):
            value = selection_payload(typed=typed)
            selected = OAuthClientRegistrationSelection(value)
            self.assertEqual(set(selected.payload), set(expected["record_fields"]))
            parent = selected.payload["consumer_binding"]
            self.assertEqual(
                set(parent),
                set(expected["typed_parent_fields"])
                if typed
                else {"remote_source_binding", "remote_source_binding_digest"},
            )

    def test_complete_payload_and_both_parent_branches_are_immutable_and_hashed(self):
        for typed in (False, True):
            value = selection_payload(typed=typed)
            selected = OAuthClientRegistrationSelection(value)
            original = selected.digest
            value["registration_id"] = str(uuid4())
            self.assertEqual(selected.digest, original)
            self.assertNotEqual(OAuthClientRegistrationSelection(value).digest, original)
            with self.assertRaises(TypeError):
                selected.payload["revision"] = 2
            with self.assertRaises(TypeError):
                selected.payload["consumer_binding"]["extra"] = True

    def test_mixed_parents_missing_fields_and_private_authority_fields_reject(self):
        for typed in (False, True):
            value = selection_payload(typed=typed)
            for field in ("token", "secret_ref", "approved", "authority_scope", "callback_uri"):
                with self.subTest(typed=typed, field=field), self.assertRaises(ValueError):
                    OAuthClientRegistrationSelection(value | {field: "unexpected"})
            mixed = copy.deepcopy(value)
            mixed["consumer_binding"].update(selection_payload(typed=not typed)["consumer_binding"])
            with self.assertRaises(ValueError):
                OAuthClientRegistrationSelection(mixed)
            incomplete = copy.deepcopy(value)
            incomplete["consumer_binding"].pop(next(iter(incomplete["consumer_binding"])))
            with self.assertRaises(ValueError):
                OAuthClientRegistrationSelection(incomplete)

    def test_remote_digest_profile_and_type_must_join_the_outer_record(self):
        value = selection_payload()
        for changes in (
            {"authorization_profile_digest": OTHER},
            {"connection_type_declaration_digest": OTHER},
            {
                "consumer_binding": value["consumer_binding"]
                | {"remote_source_binding_digest": OTHER}
            },
        ):
            with self.subTest(fields=tuple(changes)), self.assertRaises(ValueError):
                OAuthClientRegistrationSelection(value | changes)

    def test_slot_identity_excludes_revisions_registrations_and_artifacts(self):
        source = oauth_source()
        first = OAuthClientRegistrationSelection(selection_payload(source=source))
        second = OAuthClientRegistrationSelection(
            selection_payload(source=replace(source, revision=2)) | {"revision": 2}
        )
        self.assertEqual(first.payload["slot_digest"], second.payload["slot_digest"])
        self.assertNotEqual(first.digest, second.digest)
        value = selection_payload(typed=True)
        first = OAuthClientRegistrationSelection(value)
        value = value | {
            "revision": 2,
            "selection_id": str(uuid4()),
            "consumer_binding": value["consumer_binding"] | {"runtime_artifact_revision": OTHER},
        }
        second = OAuthClientRegistrationSelection(value)
        self.assertEqual(first.payload["slot_digest"], second.payload["slot_digest"])
        self.assertNotEqual(first.digest, second.digest)
        with self.assertRaises(ValueError):
            OAuthClientRegistrationSelection(value | {"connection_id": "conn_" + uuid4().hex})

    def test_presenter_branches_nonce_and_positive_revisions_do_not_coerce(self):
        value = selection_payload()
        for changes in (
            {"presenter_origin": "local.http"},
            {"presenter_session_id": str(uuid4())},
            {"presenter_origin": "plugin"},
            {"nonce": "A" * 64},
            {"nonce": "a" * 65},
            {"revision": True},
            {"connection_revision": 0},
            {"option_expires_at_epoch_ms": 2**63},
            {"options_snapshot_id": "invalid"},
            {"registration_record_digest": "invalid"},
        ):
            with self.subTest(fields=tuple(changes)), self.assertRaises(ValueError):
                OAuthClientRegistrationSelection(value | changes)
        self.assertEqual(
            OAuthClientRegistrationSelection(
                value | {"presenter_origin": "local.http", "presenter_session_id": str(uuid4())}
            ).payload["presenter_origin"],
            "local.http",
        )
        # Historical decoding is independent of the clock; live snapshot admission is mandatory.
        self.assertEqual(
            OAuthClientRegistrationSelection(value | {"option_expires_at_epoch_ms": 1}).payload[
                "option_expires_at_epoch_ms"
            ],
            1,
        )
