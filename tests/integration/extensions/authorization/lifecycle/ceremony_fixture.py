"""Shared ceremony inputs and checks against independently replayed history."""

from branespace.kernel.domain.substrate.connections import (
    CONNECTION_CREATED_EVENT_TYPE,
    CONNECTION_EVENT_SOURCE,
    ConnectionOrigin,
    connection_binding_digest,
    connection_created_payload,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1 import (
    OAuthAuthorizationOperation,
    OAuthMetadataDiscoveryApproval,
)
from tests.contract.authorization.ceremonies.test_ceremony_records import (
    CONNECTION_ID,
    approval_payload,
    operation_payload,
)


def connection_inputs(display_name):
    review = approval_payload()
    fields = {
        "connection_id": CONNECTION_ID,
        "display_name": display_name,
        "connection_type_id": review["parents"]["connection_type_id"],
        "declaring_plugin_id": "ai.branespace.integration.mcp",
        "connection_type_digest": review["parents"]["connection_type_declaration_digest"],
        "settings": {"endpoint": "https://resource.example/workspace"},
        "secret_refs": {},
    }
    return review, fields


def record_connection(connections, events, fields):
    connection = connections.create(**fields)
    event = events.append(
        event_type=CONNECTION_CREATED_EVENT_TYPE,
        source=CONNECTION_EVENT_SOURCE,
        actor_id="local.node.operator",
        payload=connection_created_payload(
            **fields,
            origin=ConnectionOrigin("cli", "trusted_local_command"),
        ),
    )
    return connection, event


def bind_operation(case, review, connection, event):
    case.operation = OAuthAuthorizationOperation(
        operation_payload()
        | {
            "expected_connection_revision": event.sequence,
            "connection_binding_digest": connection_binding_digest(connection),
        }
    )
    review["parents"] |= {
        "connection_revision": event.sequence,
        "connection_binding_digest": connection_binding_digest(connection),
    }
    case.approval = OAuthMetadataDiscoveryApproval(review)


def assert_current_matches_history(self, history, current):
    _assert_head(self, history, current)
    _assert_records(self, current, history)


def assert_durable_current(self, current, *, history=None):
    if history is None:
        history = self.inspect()
    _assert_head(self, current, history)
    _assert_records(self, current, history)


def _assert_head(case, left, right):
    for field in (
        "authorization_id",
        "lifecycle",
        "lease",
        "binding",
        "pointer",
        "binding_revision",
        "pointer_revision",
        "disconnect_requested",
    ):
        case.assertEqual(getattr(left, field), getattr(right, field), field)


def _assert_records(case, current, history):
    for field in (
        "operations",
        "approvals",
        "effects",
        "custody",
        "callbacks",
        "validations",
        "quarantines",
        "disconnects",
    ):
        for item in getattr(current, field):
            case.assertIn(item, getattr(history, field), field)
    case.assertEqual(
        current.initial_operation_id, history.operations[0].record.payload["operation_id"]
    )
    case.assertEqual(
        current.latest_operation_id, history.operations[-1].record.payload["operation_id"]
    )
    case.assertEqual(
        current.maximum_generation,
        max((item.record["generation"] for item in history.custody), default=0),
    )
