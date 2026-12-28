from __future__ import annotations

import unittest
from dataclasses import replace

from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.domain.tools.agent.values.primitives import AgentToolContractValidationError
from branespace.kernel.domain.tools.remote.catalog import (
    McpCatalogReadRequest,
    McpCatalogReadResponse,
)
from branespace.kernel.domain.tools.remote.operations import (
    CATALOG_EVENTS,
    CatalogOperationRecord,
    catalog_dispatch_fact,
    catalog_observed_fact,
    catalog_reservation_fact,
    replay_catalog_event,
)
from tests.contract.tools.agent.test_binding_authority import (
    mcp_scope_payload,
    remote_binding_payload,
)


def record_payload(authentication="none"):
    return {
        "schema_id": "agent.tool.catalog_operation.v1",
        "schema_version": 1,
        "operation_id": "c8ec41ab-320f-4475-bbe1-6f735c122a54",
        "authority_scope": mcp_scope_payload(remote_binding_payload(authentication), invoke=False),
        "risk_class": "high",
        "connection_id": "conn_" + "1" * 32,
        "connection_revision": 1,
        "grant_event_revision": 2,
        "request_commitment_digest": McpCatalogReadRequest({"schema_version": 1}).digest,
        "issued_at_epoch_ms": 1_000_000,
        "deadline_epoch_ms": 1_060_000,
        "nonce": "cf1b3827-d2c9-47f6-a0f7-eaf0fef74c1b",
        "credential_fences": {
            "credential_revision": 1 if authentication == "oauth_bearer" else None,
            "access_token_release_seal_digest": "sha256:" + "a" * 64
            if authentication == "oauth_bearer"
            else None,
            "credential_use_fence_digest": "sha256:" + "b" * 64
            if authentication == "oauth_bearer"
            else None,
        },
    }


def reservation(authentication="none"):
    record = CatalogOperationRecord(record_payload(authentication))
    return replay_catalog_event(None, CATALOG_EVENTS[0], catalog_reservation_fact(record))


def dispatch(current):
    fact = catalog_dispatch_fact(current, dispatched_at_epoch_ms=1_000_001)
    return replay_catalog_event(current, CATALOG_EVENTS[1], fact)


class CatalogOperationContractTests(unittest.TestCase):
    def test_closed_records_snapshot_inputs_and_have_no_effect_or_replay_authority(self):
        value = record_payload()
        record = CatalogOperationRecord(value)
        digest = record.digest
        value["authority_scope"]["remote_source_id"] = "edited"
        self.assertEqual(record.digest, digest)
        self.assertEqual(record.grant.capability_name, "mcp.catalog.read")
        self.assertEqual(
            record.grant.caller_plugin_id, "ai.branespace.core.remote_tool_catalog_caller"
        )
        for name in (
            "handler",
            "context",
            "secret",
            "endpoint",
            "catalog_canonical_json",
            "arguments",
            "grant",
        ):
            with self.subTest(name=name), self.assertRaises(AgentToolContractValidationError):
                CatalogOperationRecord(record_payload() | {name: "forbidden"})
        self.assertNotIn("remote_source_id", repr(record))
        with self.assertRaises(AgentToolContractValidationError):
            replace(reservation(), revision=2)
        current = dispatch(reservation())
        mutable_fact = to_json_compatible(current.dispatch_fact)
        frozen = replace(current, dispatch_fact=mutable_fact)
        mutable_fact["operation_id"] = "changed"
        self.assertEqual(frozen, current)

    def test_time_identity_scope_and_credential_fence_presence_are_exact(self):
        for field, value in (
            ("schema_version", True),
            ("operation_id", "*"),
            ("nonce", "not-uuid"),
            ("connection_id", "default"),
            ("connection_revision", True),
            ("grant_event_revision", 0),
            ("deadline_epoch_ms", 1_060_001),
            ("deadline_epoch_ms", 1_000_000),
            ("issued_at_epoch_ms", -1),
            ("risk_class", "low"),
            ("request_commitment_digest", "sha256:" + "0" * 64),
        ):
            with (
                self.subTest(field=field, value=value),
                self.assertRaises(AgentToolContractValidationError),
            ):
                CatalogOperationRecord(record_payload() | {field: value})
        invoke = mcp_scope_payload(remote_binding_payload(), invoke=True)
        with self.assertRaises(AgentToolContractValidationError):
            CatalogOperationRecord(record_payload() | {"authority_scope": invoke})
        for authentication in ("none", "static_bearer", "oauth_bearer"):
            value = record_payload(authentication)
            CatalogOperationRecord(value)
            value["credential_fences"]["credential_revision"] = (
                None if authentication == "oauth_bearer" else 1
            )
            with (
                self.subTest(authentication=authentication),
                self.assertRaises(AgentToolContractValidationError),
            ):
                CatalogOperationRecord(value)

    def test_observation_bounds_and_metadata_cannot_be_widened_or_coerced(self):
        current = dispatch(reservation())
        fact = catalog_observed_fact(
            current,
            response=McpCatalogReadResponse.from_definitions([]),
            observed_at_epoch_ms=1_000_002,
            response_admission_digest=None,
        )
        for field, value in (
            ("accepted_count", True),
            ("accepted_count", 129),
            ("rejected_count", 1),
            ("rejected_count", False),
            ("expires_at_epoch_ms", 1_300_003),
            ("observed_at_epoch_ms", 1_000_000),
            ("catalog_digest", ""),
            ("catalog_canonical_json", "[]"),
        ):
            with self.subTest(field=field), self.assertRaises(AgentToolContractValidationError):
                replay_catalog_event(current, CATALOG_EVENTS[2], fact | {field: value})
