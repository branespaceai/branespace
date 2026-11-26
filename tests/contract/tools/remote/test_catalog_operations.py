from __future__ import annotations

import unittest
from dataclasses import replace

from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.domain.tools.agent.values.json_values import tool_value_digest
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
    catalog_rejected_fact,
    catalog_reservation_fact,
    replay_catalog_event,
)
from branespace.kernel.domain.tools.remote.selection import catalog_selection_matches
from tests.contract.tools.agent.test_binding_authority import (
    mcp_scope_payload,
    remote_binding_payload,
)
from tests.contract.tools.remote.test_mcp_contracts import definition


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
    def test_selected_inventory_is_complete_canonical_and_description_sensitive(self):
        current = dispatch(reservation())
        original = definition()
        response = McpCatalogReadResponse.from_definitions(
            [{key: value for key, value in original.items() if key != "definition_digest"}]
        )
        fact = catalog_observed_fact(
            current,
            response=response,
            observed_at_epoch_ms=1_000_002,
            response_admission_digest=None,
        )
        observed = replay_catalog_event(current, CATALOG_EVENTS[2], fact)
        selected = ((original["remote_tool_id"], original["definition_digest"]),)
        self.assertTrue(catalog_selection_matches(observed, selected))
        self.assertEqual(fact["schema_version"], 2)
        self.assertNotIn("public_description", repr(fact))
        changed = dict(original)
        changed.pop("definition_digest")
        changed["public_description"] = "A changed permission-relevant description"
        changed_fact = catalog_observed_fact(
            current,
            response=McpCatalogReadResponse.from_definitions([changed]),
            observed_at_epoch_ms=1_000_002,
            response_admission_digest=None,
        )
        self.assertFalse(
            catalog_selection_matches(
                replay_catalog_event(current, CATALOG_EVENTS[2], changed_fact),
                selected,
            )
        )
        for mutation in (
            {"tool_inventory_digest": "sha256:" + "0" * 64},
            {"tool_definition_digests": []},
            {"tool_definition_digests": fact["tool_definition_digests"] * 2, "accepted_count": 2},
            {"tool_definition_digests": ["bad"]},
        ):
            with (
                self.subTest(mutation=mutation),
                self.assertRaises(AgentToolContractValidationError),
            ):
                replay_catalog_event(current, CATALOG_EVENTS[2], fact | mutation)
        legacy = {
            key: value
            for key, value in fact.items()
            if key not in {"tool_definition_digests", "tool_inventory_digest"}
        } | {"schema_version": 1}
        old = replay_catalog_event(current, CATALOG_EVENTS[2], legacy)
        self.assertTrue(catalog_selection_matches(old, selected, legacy["catalog_digest"]))
        self.assertFalse(catalog_selection_matches(old, selected, changed_fact["catalog_digest"]))

    def test_inventory_bound_accepts_maximum_control_escaped_remote_id_set(self):
        current = dispatch(reservation())
        fields = [
            {
                key: value
                for key, value in definition("\u0001" * 252 + f"{i:03}").items()
                if key != "definition_digest"
            }
            for i in range(128)
        ]
        fact = catalog_observed_fact(
            current,
            response=McpCatalogReadResponse.from_definitions(fields),
            observed_at_epoch_ms=1_000_002,
            response_admission_digest=None,
        )
        self.assertLess(len(canonical_json_bytes(fact)), 32_768)
        self.assertNotIn("\\u0001", canonical_json_bytes(fact).decode())
        self.assertEqual(
            replay_catalog_event(current, CATALOG_EVENTS[2], fact).terminal_fact["accepted_count"],
            128,
        )
        items = list(reversed(fact["tool_definition_digests"]))
        unordered = fact | {
            "tool_definition_digests": items,
            "tool_inventory_digest": tool_value_digest(
                "agent.tool.remote_catalog_inventory.v1", items
            ),
        }
        with self.assertRaises(AgentToolContractValidationError):
            replay_catalog_event(current, CATALOG_EVENTS[2], unordered)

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

    def test_one_dispatch_exact_digest_and_no_skip_or_terminal_successor(self):
        reserved = reservation()
        fact = catalog_dispatch_fact(reserved, dispatched_at_epoch_ms=1_000_001)
        for field, value in (
            ("revision", 3),
            ("expected_revision", True),
            ("record_digest", "sha256:" + "0" * 64),
            ("dispatch_fence_digest", "sha256:" + "0" * 64),
            ("operation_id", record_payload()["nonce"]),
            ("extra", None),
        ):
            with self.subTest(field=field), self.assertRaises(AgentToolContractValidationError):
                replay_catalog_event(reserved, CATALOG_EVENTS[1], fact | {field: value})
        for timestamp in (999_999, 1_060_000, True):
            with self.assertRaises(AgentToolContractValidationError):
                catalog_dispatch_fact(reserved, dispatched_at_epoch_ms=timestamp)
        dispatched = dispatch(reserved)
        with self.assertRaises(AgentToolContractValidationError):
            catalog_dispatch_fact(dispatched, dispatched_at_epoch_ms=1_000_002)
        rejected = replay_catalog_event(
            dispatched,
            CATALOG_EVENTS[3],
            catalog_rejected_fact(dispatched, diagnostic_code="catalog_invalid"),
        )
        self.assertTrue(rejected.dispatched)
        with self.assertRaises(AgentToolContractValidationError):
            catalog_rejected_fact(rejected, diagnostic_code="catalog_invalid")
        with self.assertRaises(AgentToolContractValidationError):
            replay_catalog_event(None, CATALOG_EVENTS[1], fact)

    def test_observation_needs_complete_success_dispatch_and_matching_bearer_admission(self):
        success = McpCatalogReadResponse.from_definitions([])
        failed = McpCatalogReadResponse(
            {"schema_version": 1, "status": "failed", "failure_code": "catalog_invalid"}
        )
        for authentication in ("none", "static_bearer", "oauth_bearer"):
            reserved = reservation(authentication)
            current = dispatch(reserved)
            admission = None if authentication == "none" else "sha256:" + "a" * 64
            fact = catalog_observed_fact(
                current,
                response=success,
                observed_at_epoch_ms=1_000_002,
                response_admission_digest=admission,
            )
            observed = replay_catalog_event(current, CATALOG_EVENTS[2], fact)
            self.assertEqual(observed.state, "observed")
            self.assertEqual(observed.terminal_fact["accepted_count"], 0)
            for bad in (None if admission else "sha256:" + "a" * 64, "", True):
                with (
                    self.subTest(authentication=authentication, bad=bad),
                    self.assertRaises(AgentToolContractValidationError),
                ):
                    catalog_observed_fact(
                        current,
                        response=success,
                        observed_at_epoch_ms=1_000_002,
                        response_admission_digest=bad,
                    )
            with self.assertRaises(AgentToolContractValidationError):
                catalog_observed_fact(
                    reserved,
                    response=success,
                    observed_at_epoch_ms=1_000_002,
                    response_admission_digest=admission,
                )
            with self.assertRaises(AgentToolContractValidationError):
                catalog_observed_fact(
                    current,
                    response=failed,
                    observed_at_epoch_ms=1_000_002,
                    response_admission_digest=admission,
                )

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

    def test_rejection_preserves_dispatch_distinction_and_fixed_content_free_diagnostics(self):
        for current in (reservation(), dispatch(reservation())):
            fact = catalog_rejected_fact(current, diagnostic_code="provider_unavailable")
            rejected = replay_catalog_event(current, CATALOG_EVENTS[3], fact)
            self.assertEqual(rejected.dispatched, current.dispatched)
            self.assertEqual(rejected.revision, current.revision + 1)
            self.assertEqual(
                set(fact),
                {
                    "schema_version",
                    "revision",
                    "operation_id",
                    "source_binding_digest",
                    "client_binding_digest",
                    "diagnostic_code",
                },
            )
            for code in ("server said private text", None, []):
                with self.subTest(code=code), self.assertRaises(AgentToolContractValidationError):
                    replay_catalog_event(
                        current,
                        CATALOG_EVENTS[3],
                        to_json_compatible(fact) | {"diagnostic_code": code},
                    )
