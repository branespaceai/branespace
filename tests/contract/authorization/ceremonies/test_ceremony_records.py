"""Fixed review/operation records and adversarial transition prefixes."""

from __future__ import annotations

import unittest

from branespace.kernel.domain.external_authorizations.approvals import ExternalApprovalState
from branespace.kernel.domain.external_authorizations.operations import (
    ExternalAuthorizationLease,
    ExternalAuthorizationOperationState,
)
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.services.connections.oauth._journals.approval_events import (
    APPROVAL_TRANSITIONED_EVENT,
    approval_event,
    replay_approval_event,
)
from branespace.kernel.services.connections.oauth._protocol.values import (
    value_digest,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1 import (
    OAUTH_AUTHORIZATION_PROFILE_ID,
    OAUTH_METADATA_DISCOVERY_APPROVAL_SCHEMA_ID,
    OAUTH_OPERATION_RECORD_SCHEMA_ID,
    STANDARD_OAUTH_AUTHORIZATION_PROFILE,
    OAuthMetadataDiscoveryApproval,
)
from tests.contract.authorization.runtime.test_metadata_adapters import adapter

DIGEST = "sha256:" + "1" * 64
OTHER = "sha256:" + "2" * 64
EPOCH = 1_900_000_000_000
CONNECTION_ID = "conn_" + "3" * 32


def uid(number):
    return f"00000000-0000-4000-8000-{number:012d}"


def operation_payload():
    return {
        "schema_id": OAUTH_OPERATION_RECORD_SCHEMA_ID,
        "schema_version": 1,
        "operation_id": uid(1),
        "authorization_id": uid(2),
        "connection_id": CONNECTION_ID,
        "connection_binding_digest": DIGEST,
        "authorization_profile_id": OAUTH_AUTHORIZATION_PROFILE_ID,
        "authorization_profile_digest": STANDARD_OAUTH_AUTHORIZATION_PROFILE.digest,
        "operation_kind": "authorize",
        "predecessor_state": "absent",
        "expected_connection_revision": 1,
        "expected_authorization_revision": 0,
        "lease_generation": 1,
        "owner_digest": DIGEST,
        "request_commitment_digest": DIGEST,
        "deadline_epoch_ms": EPOCH + 120_000,
    }


def approval_payload():
    descriptor = adapter()
    choice = {
        "descriptor_record": to_json_compatible(descriptor.payload),
        "descriptor_digest": descriptor.digest,
        "activated_manifest_digest": DIGEST,
        "runtime_artifact_revision": DIGEST,
        "option_id": uid(7),
    }
    return {
        "schema_id": OAUTH_METADATA_DISCOVERY_APPROVAL_SCHEMA_ID,
        "schema_version": 1,
        "approval_id": uid(4),
        "operation_id": uid(1),
        "authorization_id": uid(2),
        "phase": "metadata_discovery",
        "state": "prepared",
        "revision": 1,
        "parents": {
            "connection_id": CONNECTION_ID,
            "connection_revision": 1,
            "connection_binding_digest": DIGEST,
            **{
                field: descriptor.payload[field]
                for field in (
                    "connection_type_id",
                    "connection_type_declaration_digest",
                    "authorization_profile_id",
                    "authorization_profile_digest",
                )
            },
            "registration_selection_id": uid(5),
            "registration_selection_digest": DIGEST,
            "registration_id": uid(6),
            "registration_record_digest": DIGEST,
            "registration_issuer_digest": DIGEST,
            "protected_resource_digest": DIGEST,
            "resource_indicator_digest": DIGEST,
            "resource_endpoint_binding_digest": DIGEST,
            "protected_resource_candidate_digest": DIGEST,
            "authorization_server_candidate_digest": DIGEST,
            "discovery_rules_id": "connection.authorization.oauth.standard_discovery.v1",
            "network_policy_id": "oauth_public_strict.v1",
            "network_policy_digest": DIGEST,
            "maximum_reads": 6,
            "adapter_choice": choice,
            "adapter_selection_digest": value_digest(
                "connection.authorization.oauth.adapter_selection.v1", choice
            ),
        },
        "presenter_origin": "local.cli",
        "presenter_session_id": None,
        "presenter_proof_digest": None,
        "challenge_id": uid(8),
        "trusted_rendering_digest": DIGEST,
        "options_snapshot_id": uid(9),
        "options_snapshot_digest": DIGEST,
        "nonce": "a" * 64,
        "issued_at_epoch_ms": EPOCH,
        "deadline_epoch_ms": EPOCH + 120_000,
    }


class CeremonyRecordTests(unittest.TestCase):
    def test_review_graph_has_no_resurrection_replay_or_phase_skip(self):
        prepared = ExternalApprovalState()
        approved = prepared.transition(expected=prepared, successor="approved")
        consumed = approved.transition(expected=approved, successor="consumed")
        for terminal in (
            consumed,
            prepared.transition(expected=prepared, successor="denied"),
            prepared.transition(expected=prepared, successor="expired"),
            approved.transition(expected=approved, successor="invalidated"),
        ):
            for successor in (
                "prepared",
                "approved",
                "consumed",
                "denied",
                "expired",
                "invalidated",
            ):
                with (
                    self.subTest(state=terminal.state, successor=successor),
                    self.assertRaises(ValueError),
                ):
                    terminal.transition(expected=terminal, successor=successor)
        with self.assertRaises(ValueError):
            prepared.transition(expected=prepared, successor="consumed")
        with self.assertRaises(ValueError):
            approved.transition(expected=prepared, successor="consumed")
        for state, revision in (
            ("prepared", True),
            ("approved", 1),
            ("consumed", 2),
            ("denied", 3),
        ):
            with self.assertRaises(ValueError):
                ExternalApprovalState(state, revision)

    def test_exclusive_writer_preserves_unknown_and_empty_generation(self):
        empty = ExternalAuthorizationLease()
        held = empty.reserve(expected=empty, operation_id=uid(1))
        with self.assertRaises(ValueError):
            held.reserve(expected=held, operation_id=uid(10))
        unknown = held.settle(expected=held, operation_id=uid(1), outcome_unknown=True)
        self.assertEqual(unknown.operation_id, uid(1))
        with self.assertRaises(ValueError):
            unknown.settle(expected=unknown, operation_id=uid(1), outcome_unknown=False)
        vacant = held.settle(expected=held, operation_id=uid(1), outcome_unknown=False)
        with self.assertRaises(ValueError):
            vacant.reserve(expected=empty, operation_id=uid(10))
        self.assertEqual(vacant.reserve(expected=vacant, operation_id=uid(10)).generation, 2)
        for bad in (True, -1, 2**63):
            with self.assertRaises(ValueError):
                ExternalAuthorizationLease(bad)

    def test_explicit_replacement_requires_the_actual_terminal_uncertain_owner(self):
        held = ExternalAuthorizationLease(4, uid(1))
        unknown = held.settle(expected=held, operation_id=uid(1), outcome_unknown=True)
        live = ExternalAuthorizationOperationState("authorize", "exchanging", 6)
        settled = live.settle(expected=live, outcome="outcome_unknown")
        command = dict(
            expected=unknown, operation_id=uid(9), predecessor_id=uid(1), predecessor_state=settled
        )
        self.assertEqual(
            unknown.replace_unresolved(**command), ExternalAuthorizationLease(5, uid(9))
        )
        for change in ({"expected": held}, {"predecessor_id": uid(8)}, {"predecessor_state": live}):
            with self.assertRaises(ValueError):
                unknown.replace_unresolved(**(command | change))
        with self.assertRaises(ValueError):
            held.replace_unresolved(**(command | {"expected": held}))

    def test_review_parent_drift_and_unknown_fields_cannot_cross_a_transition(self):
        prepared = OAuthMetadataDiscoveryApproval(approval_payload())
        approved = prepared.transition(expected=prepared, successor="approved")
        original = approval_event(prepared, approved)
        self.assertEqual(
            replay_approval_event(prepared, APPROVAL_TRANSITIONED_EVENT, original), approved
        )
        changed = to_json_compatible(approved.payload)
        changed["parents"]["registration_selection_digest"] = OTHER
        altered = OAuthMetadataDiscoveryApproval(changed)
        forged = dict(original, approval_record=altered.payload, record_digest=altered.digest)
        with self.assertRaises(ValueError):
            replay_approval_event(prepared, APPROVAL_TRANSITIONED_EVENT, forged)
        for change in (
            {"endpoint": "https://forbidden.example/path"},
            {"presenter_proof_digest": DIGEST},
            {"phase": "browser_ceremony"},
            {"revision": True},
            {"nonce": "a" * 63},
            {"deadline_epoch_ms": EPOCH + 120_001},
        ):
            with self.subTest(fields=tuple(change)), self.assertRaises(ValueError):
                OAuthMetadataDiscoveryApproval(approval_payload() | change)
        with self.assertRaises(TypeError):
            prepared.payload["parents"]["adapter_choice"]["descriptor_record"]["adapter_id"] = (
                "changed"
            )
        for field, replacement in (
            ("maximum_reads", True),
            ("maximum_reads", 8),
            ("adapter_selection_digest", OTHER),
            ("network_policy_id", "unrestricted"),
        ):
            value = approval_payload()
            value["parents"][field] = replacement
            with self.assertRaises(ValueError):
                OAuthMetadataDiscoveryApproval(value)
