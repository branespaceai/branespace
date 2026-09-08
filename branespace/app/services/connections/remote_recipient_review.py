"""Exact static recipient review, without credential reads or network work."""

from __future__ import annotations

import json
from contextlib import closing
from dataclasses import asdict, dataclass

from branespace.data_layer.sqlite.connections.recipient_acceptance import (
    SQLiteRecipientAcceptanceStore,
)
from branespace.data_layer.sqlite.connections.store import SQLiteConnectionStore
from branespace.data_layer.sqlite.database.manager import connect_readonly_database, database_path
from branespace.data_layer.sqlite.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.permissions.scoped_store import SQLiteScopedPermissionGrantStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.agent_tools.json_values import tool_value_digest
from branespace.kernel.domain.governance.credential_response_policy import (
    BEARER_RESPONSE_GUARD_DIGEST,
)
from branespace.kernel.domain.remote_tools.recipient_acceptance import (
    STATIC_MCP_RECIPIENT_SCHEMA_ID,
    StaticMcpRecipientAcceptance,
    static_mcp_recipient_acceptance_id,
)
from branespace.kernel.domain.substrate.connections import connection_binding_digest

STATIC_MCP_RECIPIENT_REVIEW_SCHEMA_ID = "agent.tool.static_mcp_recipient_review.v1"
STATIC_MCP_RECIPIENT_RENDERING_PROTOCOL = "agent.tool.static_mcp_recipient_rendering.v1"
STATIC_MCP_RECIPIENT_REQUEST_PROTOCOL = "agent.tool.static_mcp_recipient_request.v1"
_DISCLOSURE = (
    "This exact recipient receives the connection's bearer credential. Accept only if you "
    "trust the recipient not to reflect or disclose it. Returned content remains untrusted "
    "and may contain prompt injection. Fixed response scans are defense in depth and do not "
    "guarantee credential confidentiality. Admitted catalog entries may be shown in the Shell "
    "and sent to the selected model. Admitted tool results may also be sent to that model. "
    "This acceptance also grants catalog access; "
    "calling tools requires separate Profile, operation and model-disclosure authority."
)


@dataclass(frozen=True, slots=True, repr=False)
class StaticRecipientCandidate:
    expected: StaticMcpRecipientAcceptance | None
    record: StaticMcpRecipientAcceptance
    rendering: str

    def persist(self, *, database, transactions, scope, grant, proof_digest):
        store = SQLiteRecipientAcceptanceStore(database, transactions=transactions)
        if store.get(self.record.payload["acceptance_id"]) != self.expected:
            raise ValueError("recipient_acceptance_revision_conflict")
        if self.expected == self.record:
            store.require_current(self.record)
            return
        _, revision = SQLiteScopedPermissionGrantStore(database).get_current_with_event_revision(
            **asdict(grant)
        )
        event = SQLiteEventStore(database).get_event_at_sequence(revision)
        if event is None:
            raise ValueError("recipient_acceptance_grant_unavailable")
        store.accept(
            scope=scope,
            expected=self.expected,
            replacement=self.record,
            presenter_origin="web_shell",
            presenter_decision_proof_digest=proof_digest,
            catalog_grant_event_id=event.id,
        )


def prepare_static_recipient(*, home, selection, effective):
    source_id = selection.source_binding.payload["source_id"]
    identity = static_mcp_recipient_acceptance_id(
        connection_id=selection.connection_id, source_id=source_id
    )
    with closing(connect_readonly_database(database_path(home))) as database:
        connection, revision = SQLiteConnectionStore(database).get_active_with_event_revision(
            selection.connection_id
        )
        event = SQLiteEventStore(database).get_event_at_sequence(revision)
        if (
            revision != selection.connection_revision
            or event is None
            or connection_binding_digest(connection) != selection.connection_binding_digest
            or "bearer_token" not in connection.secret_refs
        ):
            raise ValueError("recipient_connection_stale")
        expected = SQLiteRecipientAcceptanceStore(
            database, transactions=SQLiteUnitOfWork(database)
        ).get(identity)
    metadata = {
        "source_id": source_id,
        "source_binding_digest": selection.source_binding.digest,
        "client_binding_digest": selection.client_binding.digest,
        "connection_id": selection.connection_id,
        "connection_revision": revision,
        "connection_binding_digest": selection.connection_binding_digest,
        "endpoint_projection_digest": selection.endpoint_projection.digest,
        "bearer_response_guard_digest": BEARER_RESPONSE_GUARD_DIGEST,
    }
    rendering = json.dumps(
        {
            **metadata,
            "disclosure": _DISCLOSURE,
            "client_id": selection.client_binding.payload["client_id"],
            "endpoint": selection.endpoint_projection.payload["endpoint"],
            "network_policy_class": effective["network_policy_class"],
            "data_egress_class": effective["data_egress_floor"],
            "catalog_risk_class": effective["risk_floor"],
        },
        ensure_ascii=True,
        sort_keys=True,
        indent=2,
    )
    committed = {
        **metadata,
        "schema_id": STATIC_MCP_RECIPIENT_SCHEMA_ID,
        "schema_version": 1,
        "acceptance_id": identity,
        "connection_event_id": event.id,
        "state": "accepted",
        "trusted_rendering_digest": tool_value_digest(
            STATIC_MCP_RECIPIENT_RENDERING_PROTOCOL, rendering
        ),
    }
    reuse = expected is not None and all(
        expected.payload[key] == value for key, value in committed.items()
    )
    record = (
        expected
        if reuse
        else StaticMcpRecipientAcceptance(
            {
                **committed,
                "revision": 1 if expected is None else expected.payload["revision"] + 1,
            }
        )
    )
    return StaticRecipientCandidate(expected, record, rendering)


def recipient_review(requirement, grant_revision):
    candidate = requirement.recipient
    if candidate is None:
        return None
    request = {
        "authority_requirement_id": requirement.identity,
        "source_id": requirement.authority.payload["remote_source_id"],
        "connection_id": requirement.selection.connection_id,
        "selection_revision": requirement.saved_selection.payload["revision"],
        "expected_grant_revision": grant_revision,
        "acceptance_digest": candidate.record.digest,
        "grant": asdict(requirement.grant),
        "issued_at": requirement.issued_at,
        "expires_at": requirement.expires_at,
    }
    rendering_digest = candidate.record.payload["trusted_rendering_digest"]
    return {
        "schema_id": STATIC_MCP_RECIPIENT_REVIEW_SCHEMA_ID,
        "schema_version": 1,
        "authority_requirement_id": requirement.identity,
        "acceptance_digest": candidate.record.digest,
        "canonical_request_digest": tool_value_digest(
            STATIC_MCP_RECIPIENT_REQUEST_PROTOCOL, request
        ),
        "trusted_rendering_digest": rendering_digest,
        "fingerprint": rendering_digest.removeprefix("sha256:")[:16],
        "issued_at": requirement.issued_at,
        "expires_at": requirement.expires_at,
        "rendering": candidate.rendering,
    }
