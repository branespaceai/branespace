"""Exact metadata effect encodings and direct-operator policy boundaries."""

from __future__ import annotations

import unittest

from branespace.kernel.domain.external_authorizations.effects import ExternalEffectState
from branespace.kernel.domain.external_authorizations.operations import (
    ExternalAuthorizationOperationState,
)
from branespace.kernel.domain.governance.scoped_permissions import scoped_authority_scope_digest
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.services.connections.oauth._discovery.metadata_effects import (
    INVOCATION_SCHEMA_ID,
    METADATA_SCOPE_SCHEMA_ID,
    METADATA_SEAL_SCHEMA_ID,
    OAuthMetadataEffect,
    metadata_operation_seal,
    metadata_source_digest,
)
from branespace.kernel.services.connections.oauth._journals.effect_events import (
    EFFECT_TRACED_EVENT,
    OAuthMetadataEffectSnapshot,
    effect_event,
    replay_effect_event,
    trace_record,
)
from branespace.kernel.services.connections.oauth._operation_records.events import (
    OAuthOperationSnapshot,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1 import (
    OAUTH_METADATA_READ,
    OAUTH_STEWARD_PLUGIN_ID,
    OAuthAuthorizationOperation,
    OAuthMetadataDiscoveryApproval,
)

from .test_ceremony_records import (
    DIGEST,
    EPOCH,
    OTHER,
    approval_payload,
    operation_payload,
    uid,
)

SOURCES = {
    "protected_resource": "https://resource.example/.well-known/oauth-protected-resource/workspace",
    "authorization_server": "https://issuer.example/.well-known/oauth-authorization-server",
}


def discovery_review():
    value = approval_payload()
    value["parents"] |= {
        role + "_candidate_digest": metadata_source_digest(role, uri)
        for role, uri in SOURCES.items()
    }
    return value


def consumed_review():
    a = OAuthMetadataDiscoveryApproval(discovery_review())
    a = a.transition(expected=a, successor="approved")
    return a.transition(expected=a, successor="consumed")


def discovering_operation():
    return OAuthOperationSnapshot(
        OAuthAuthorizationOperation(operation_payload()),
        ExternalAuthorizationOperationState("authorize", "discovering", 3),
    )


def effect_payload(*, operation=None, approval=None, read_number=1, candidates=None):
    o, a = (operation or discovering_operation()), (approval or consumed_review())
    role = "protected_resource" if read_number == 1 else "authorization_server"
    scope = {
        **{
            f: o.record.payload[f] for f in ("operation_id", "authorization_id", "lease_generation")
        },
        "approval_id": a.payload["approval_id"],
        "approval_record_digest": a.digest,
        "metadata_role": role,
        "read_number": read_number,
        "source_uri_digest": a.payload["parents"][role + "_candidate_digest"],
        **{
            f: a.payload["parents"][f]
            for f in (
                "network_policy_id",
                "network_policy_digest",
                "discovery_rules_id",
                "maximum_reads",
            )
        },
    }
    if candidates is not None:
        scope |= {
            "authorization_server_candidates_digest": candidates.digest,
            **{
                k: candidates.payload[k]
                for k in ("protected_resource_metadata_digest", "registration_issuer_digest")
            },
        }
    value = {
        "schema_id": INVOCATION_SCHEMA_ID,
        "schema_version": 1,
        "effect_id": uid(20 + read_number),
        **{
            f: o.record.payload[f] for f in ("operation_id", "authorization_id", "lease_generation")
        },
        "operation_revision": o.state.revision,
        "initiator": {
            "schema_id": "connection.authorization.oauth.initiator.v1",
            "actor_id": "local.node.operator",
            "origin": a.payload["presenter_origin"],
        },
        "capability_name": OAUTH_METADATA_READ.capability_name,
        "provider_id": OAUTH_METADATA_READ.provider_id,
        "provider_plugin_id": OAUTH_STEWARD_PLUGIN_ID,
        "activated_manifest_digest": DIGEST,
        "runtime_artifact_revision": DIGEST,
        "contract_steward_plugin_id": OAUTH_STEWARD_PLUGIN_ID,
        "contract_id": OAUTH_METADATA_READ.contract_id,
        "contract_digest": OAUTH_METADATA_READ.contract_digest,
        "risk_class": "high",
        "authority_scope_schema_id": METADATA_SCOPE_SCHEMA_ID,
        "authority_scope": scope,
        "authority_scope_digest": scoped_authority_scope_digest(scope),
        "operation_seal_schema_id": METADATA_SEAL_SCHEMA_ID,
        "deadline_epoch_ms": EPOCH + 60000,
        "nonce": "b" * 64,
    }
    value["operation_seal_digest"] = metadata_operation_seal(value)
    return value


class MetadataEffectRecordTests(unittest.TestCase):
    def test_scope_seal_and_fixed_provider_cannot_be_relabelled(self):
        for field, value in (
            ("risk_class", "low"),
            ("provider_id", "foreign.provider"),
            ("contract_digest", OTHER),
            ("nonce", True),
            ("operation_revision", True),
            ("authority_scope_digest", OTHER),
            ("operation_seal_digest", OTHER),
        ):
            with self.subTest(field=field), self.assertRaises(ValueError):
                OAuthMetadataEffect(effect_payload() | {field: value})
        for field, value in (
            ("read_number", True),
            ("maximum_reads", 3),
            ("metadata_role", "code_exchange"),
            ("operation_id", uid(77)),
            ("lease_generation", True),
        ):
            v = effect_payload()
            v["authority_scope"][field] = value
            v["authority_scope_digest"] = scoped_authority_scope_digest(v["authority_scope"])
            v["operation_seal_digest"] = metadata_operation_seal(v)
            with self.subTest(field=field), self.assertRaises(ValueError):
                OAuthMetadataEffect(v)
        with self.assertRaises(TypeError):
            OAuthMetadataEffect(effect_payload()).payload["nonce"] = "c" * 64

    def test_trace_rejects_payloads_risk_changes_false_dispatch_and_duplicate_fields(self):
        invocation = OAuthMetadataEffect(effect_payload())
        current = OAuthMetadataEffectSnapshot(invocation, ExternalEffectState("dispatched", 2))
        trace = to_json_compatible(trace_record(current, result_commitment_digest=DIGEST))
        for field, value in (
            ("payload_persisted", True),
            ("response_data_persisted", 0),
            ("risk_class", "low"),
            ("lease_generation", True),
            ("dispatch_classification", "not_dispatched"),
            ("raw_response", "not allowed"),
        ):
            with self.subTest(field=field), self.assertRaises(ValueError):
                effect_event(invocation, current, trace=trace | {field: value})
        kind, event = effect_event(invocation, current, trace=trace)
        self.assertEqual(kind, EFFECT_TRACED_EVENT)
        with self.assertRaises(ValueError):
            replay_effect_event(
                current, kind, to_json_compatible(event) | {"trace_record_digest": OTHER}
            )
