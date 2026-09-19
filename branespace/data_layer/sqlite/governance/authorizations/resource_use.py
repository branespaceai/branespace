"""Credential use and recipient invalidation projected from canonical resource operations.

The existing catalog/tool dispatch markers are the use records. Keeping a
second mutable lease table would permit their lifetimes to diverge.
"""

import time
from collections.abc import Mapping

from branespace.data_layer.sqlite.agents.delegations.tool_invocations import (
    SQLiteToolInvocationStore,
)
from branespace.data_layer.sqlite.governance.authorizations.ceremonies import (
    SQLiteAuthorizationCeremonyStore,
)
from branespace.data_layer.sqlite.governance.authorizations.publications import BINDING_PUBLISHED
from branespace.data_layer.sqlite.governance.connections.oauth_registration_selections import (
    SQLiteAuthorizationRegistrationSelectionStore,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore, event_from_row
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.tools.agent.execution.operations import (
    TOOL_INVOCATION_DISPATCH_EVENT,
    TOOL_INVOCATION_RESERVED_EVENT,
)
from branespace.kernel.domain.tools.agent.values.primitives import tool_timestamp
from branespace.kernel.domain.tools.remote.operations import CATALOG_EVENTS
from branespace.kernel.domain.tools.remote.recipient_acceptance import (
    RECIPIENT_ACCEPTANCE_EVENT_SOURCE,
    RECIPIENT_ACCEPTANCE_EVENTS,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._journals.resource_use import (
    recipient_rejection_receipt,
    resource_commitments,
    resource_use_fences,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._protocol.values import (
    bounded_value,
    value_digest,
)

TOOL_CUSTODY_CLOSURE_SCHEMA_ID = "connection.authorization.oauth.tool_custody_closure.v1"
TOOL_CUSTODY_CLOSED_EVENT = "kernel.agent_tool.invocation.custody_closed"


class OAuthResourceUseUnavailable(ValueError):
    def __init__(self):
        super().__init__("oauth_resource_use_unavailable")


def resource_uses(database, transactions, binding_digest):
    """Inspect canonical lineages, including uncertain settlement; elapsed time releases nothing."""
    # Catalog mutations consult the generation below; defer this journal import
    # so canonical readback can join both histories without import-time recursion.
    from branespace.data_layer.sqlite.governance.connections.remote_catalog import (
        SQLiteCatalogOperationStore,
    )

    catalog_ids = database.execute(
        "SELECT json_extract(payload_json, '$.operation_id') AS identity FROM events "
        "WHERE event_type = ? AND "
        "json_extract(payload_json, '$.record.authority_scope.authorization_binding_digest') = ? "
        "ORDER BY sequence",
        (CATALOG_EVENTS[0], binding_digest),
    ).fetchall()
    catalogs = SQLiteCatalogOperationStore(database, transactions=transactions)
    for offset in range(0, len(catalog_ids), 64):
        identities = tuple(row["identity"] for row in catalog_ids[offset : offset + 64])
        for operation in catalogs.get_many(identities):
            if operation is None:
                raise OAuthResourceUseUnavailable
            yield "catalog", operation
    tool_ids = database.execute(
        "SELECT json_extract(payload_json, '$.invocation_id') AS identity FROM events "
        "WHERE event_type = ? AND "
        "json_extract(payload_json, '$.record.approved_record.authorization_binding_digest') = ? "
        "ORDER BY sequence",
        (TOOL_INVOCATION_RESERVED_EVENT, binding_digest),
    ).fetchall()
    tools = SQLiteToolInvocationStore(database, transactions=transactions)
    for row in tool_ids:
        operation = tools.get(row["identity"])
        if operation is None:
            raise OAuthResourceUseUnavailable
        yield "tool", operation
    from .direct_invocations import SQLiteDirectResourceInvocationStore

    direct_ids = database.execute(
        "SELECT json_extract(payload_json, '$.invocation_id') AS identity FROM events "
        "WHERE event_type = 'kernel.capability.invocation.traced' AND "
        "json_extract(payload_json, '$.schema_version') = 3 AND "
        "json_extract(payload_json, '$.invocation_state') = 'reserved' AND "
        "json_extract(payload_json, '$.protected_resource_invocation.reservation.authority_scope."
        "authorization_binding_digest') = ? "
        "ORDER BY sequence",
        (binding_digest,),
    ).fetchall()
    direct = SQLiteDirectResourceInvocationStore(database, transactions=transactions)
    for row in direct_ids:
        operation = direct.get(row["identity"])
        if operation is None:
            raise OAuthResourceUseUnavailable
        yield "capability", operation


def require_recipient_current(database, transactions, binding_digest):
    rows = database.execute(
        "SELECT * FROM events WHERE event_type = ? AND "
        "json_extract(payload_json, '$.authorization_binding_digest') = ? ORDER BY sequence",
        (RECIPIENT_ACCEPTANCE_EVENTS[1], binding_digest),
    ).fetchall()
    for row in rows:
        _require_rejection_receipt(database, transactions, event_from_row(row))
        raise OAuthResourceUseUnavailable
    for kind, operation in resource_uses(database, transactions, binding_digest):
        fact = operation.terminal_fact if kind == "catalog" else operation.settlement
        if fact is not None and fact.get("diagnostic_code") == "credential_reflection_blocked":
            raise OAuthResourceUseUnavailable


def _require_rejection_receipt(database, transactions, event):
    operation = SQLiteToolInvocationStore(database, transactions=transactions).get(
        event.payload.get("invocation_id")
    )
    if (
        operation is None
        or operation.settlement is not None
        or event.source != RECIPIENT_ACCEPTANCE_EVENT_SOURCE
        or event.actor_id != "local.node.operator"
        or event.payload != recipient_rejection_receipt(operation)
    ):
        raise OAuthResourceUseUnavailable
    return event.payload


def invalidate_tool_recipient(database, transactions, *, scope, expected, require_evidence):
    """Persist only the host guard's exact rejection, leaving uncertain tool state intact."""
    transactions.require_active_for_connection(scope, connection=database)
    current = SQLiteToolInvocationStore(database, transactions=transactions).get(
        expected.reservation.payload["invocation_id"]
    )
    if current != expected or current.dispatch is None or current.settlement is not None:
        raise OAuthResourceUseUnavailable
    payload = recipient_rejection_receipt(current)
    if require_evidence(current) is not None:
        raise OAuthResourceUseUnavailable
    rows = database.execute(
        "SELECT * FROM events WHERE event_type = ? AND json_extract(payload_json, '$.invocation_id') = ? LIMIT 2",
        (RECIPIENT_ACCEPTANCE_EVENTS[1], current.reservation.payload["invocation_id"]),
    ).fetchall()
    if rows:
        if (
            len(rows) != 1
            or _require_rejection_receipt(database, transactions, event_from_row(rows[0]))
            != payload
        ):
            raise OAuthResourceUseUnavailable
        return payload
    event = SQLiteEventStore(database).append(
        event_type=RECIPIENT_ACCEPTANCE_EVENTS[1],
        source=RECIPIENT_ACCEPTANCE_EVENT_SOURCE,
        actor_id="local.node.operator",
        payload=payload,
    )
    return _require_rejection_receipt(database, transactions, event)


def inspect_tool_recipient_rejection(database, transactions, invocation_id):
    """Read back the exact committed host rejection, independently of its writer."""
    rows = database.execute(
        "SELECT * FROM events WHERE event_type = ? AND "
        "json_extract(payload_json, '$.invocation_id') = ? LIMIT 2",
        (RECIPIENT_ACCEPTANCE_EVENTS[1], invocation_id),
    ).fetchall()
    if len(rows) != 1:
        raise OAuthResourceUseUnavailable
    return _require_rejection_receipt(database, transactions, event_from_row(rows[0]))


def _tool_custody_closure_receipt(operation, *, closure_method):
    """Exact ended local MCP custody; never a tool result or external-effect claim."""
    reservation = operation.reservation.payload
    approval = operation.reservation.approval.payload
    fences = reservation["oauth_fences"]
    if (
        type(closure_method) is not str
        or closure_method not in {"provider_call_ended", "owner_reconciled"}
        or approval["source_class"] != "remote_mcp"
        or approval["authentication_class"] != "oauth_bearer"
        or operation.dispatch is None
        or operation.settlement is not None
        or operation.dispatch["credential_use_fence_digest"]
        != fences["credential_use_fence_digest"]
    ):
        raise ValueError("oauth_tool_custody_closure_invalid")
    receipt = bounded_value(
        {
            "schema_id": TOOL_CUSTODY_CLOSURE_SCHEMA_ID,
            "schema_version": 1,
            "invocation_id": reservation["invocation_id"],
            "authorization_binding_digest": approval["authorization_binding_digest"],
            "credential_revision": fences["credential_revision"],
            "credential_use_fence_digest": fences["credential_use_fence_digest"],
            "dispatch_fence_digest": operation.dispatch["dispatch_fence_digest"],
            "closure_method": closure_method,
        },
        maximum_bytes=4096,
    )
    return bounded_value(
        {
            "schema_version": 1,
            "invocation_id": receipt["invocation_id"],
            "authorization_binding_digest": receipt["authorization_binding_digest"],
            "receipt_record": receipt,
            "receipt_digest": value_digest(TOOL_CUSTODY_CLOSURE_SCHEMA_ID, receipt),
        },
        maximum_bytes=8192,
    )


def _require_tool_custody_closure(database, transactions, event):
    operation = SQLiteToolInvocationStore(database, transactions=transactions).get(
        event.payload.get("invocation_id")
    )
    receipt = event.payload.get("receipt_record")
    if (
        operation is None
        or event.source != RECIPIENT_ACCEPTANCE_EVENT_SOURCE
        or event.actor_id != "local.node.operator"
        or not isinstance(receipt, Mapping)
    ):
        raise OAuthResourceUseUnavailable
    try:
        expected = _tool_custody_closure_receipt(
            operation, closure_method=receipt.get("closure_method")
        )
        matches = canonical_json_bytes(event.payload) == canonical_json_bytes(expected)
    except ValueError, KeyError, TypeError:
        raise OAuthResourceUseUnavailable from None
    dispatch = database.execute(
        "SELECT sequence FROM events WHERE id = ?", (operation.dispatch_event_id,)
    ).fetchone()
    if not matches or dispatch is None or event.sequence <= dispatch["sequence"]:
        raise OAuthResourceUseUnavailable
    return event.payload


def inspect_tool_custody_closure(database, transactions, invocation_id, *, required=True):
    """Read the unique closure without granting new invocation or result authority."""
    rows = database.execute(
        "SELECT * FROM events WHERE event_type = ? AND "
        "json_extract(payload_json, '$.invocation_id') = ? LIMIT 2",
        (TOOL_CUSTODY_CLOSED_EVENT, invocation_id),
    ).fetchall()
    if not rows and not required:
        return None
    if len(rows) != 1:
        raise OAuthResourceUseUnavailable
    return _require_tool_custody_closure(database, transactions, event_from_row(rows[0]))


def close_tool_credential_custody(
    database, transactions, *, scope, expected, closure_method, require_evidence
):
    """Append only after exact host proof; a Boolean close flag supplies no proof."""
    transactions.require_active_for_connection(scope, connection=database)
    current = SQLiteToolInvocationStore(database, transactions=transactions).get(
        expected.reservation.payload["invocation_id"]
    )
    if current != expected or not callable(require_evidence):
        raise OAuthResourceUseUnavailable
    try:
        payload = _tool_custody_closure_receipt(current, closure_method=closure_method)
    except ValueError, KeyError, TypeError:
        raise OAuthResourceUseUnavailable from None
    existing = inspect_tool_custody_closure(
        database, transactions, payload["invocation_id"], required=False
    )
    if existing is not None and existing != payload:
        raise OAuthResourceUseUnavailable
    evidence = require_evidence(current)
    transactions.require_active_for_connection(scope, connection=database)
    if (
        evidence is not None
        or SQLiteToolInvocationStore(database, transactions=transactions).get(
            payload["invocation_id"]
        )
        != current
    ):
        raise OAuthResourceUseUnavailable
    if existing is None:
        SQLiteEventStore(database).append(
            event_type=TOOL_CUSTODY_CLOSED_EVENT,
            source=RECIPIENT_ACCEPTANCE_EVENT_SOURCE,
            actor_id="local.node.operator",
            payload=payload,
        )
    return inspect_tool_custody_closure(database, transactions, payload["invocation_id"])


def require_no_active_resource_uses(database, transactions, binding_digest, *, replacement=False):
    """A writer cannot replace credentials behind an active or uncertain resource request."""
    for kind, operation in resource_uses(database, transactions, binding_digest):
        if kind == "catalog":
            # Rejection ends this catalog's local custody, not its network
            # history. Reflection remains fenced until explicit replacement.
            held = operation.dispatched and (
                operation.terminal_fact is None
                or operation.terminal_fact.get("diagnostic_code") == "credential_reflection_blocked"
            )
        elif kind == "capability":
            held = operation.dispatch is not None and (
                operation.settlement is None or operation.settlement["state"] == "outcome_unknown"
            )
        else:
            held = operation.dispatch is not None and operation.settlement is None
            closure = inspect_tool_custody_closure(
                database,
                transactions,
                operation.reservation.payload["invocation_id"],
                required=False,
            )
            if closure is not None:
                held = False
                if database.execute(
                    "SELECT 1 FROM events WHERE event_type = ? AND "
                    "json_extract(payload_json, '$.invocation_id') = ? LIMIT 1",
                    (
                        RECIPIENT_ACCEPTANCE_EVENTS[1],
                        operation.reservation.payload["invocation_id"],
                    ),
                ).fetchone():
                    inspect_tool_recipient_rejection(
                        database, transactions, operation.reservation.payload["invocation_id"]
                    )
                    held = not replacement
        if held and replacement:
            # A consumed, explicit replacement may supersede a completed host
            # rejection. The prior external outcome remains unknown. A live or
            # otherwise unresolved holder never becomes idle merely with time.
            if kind == "catalog":
                held = operation.state != "rejected" or operation.terminal_fact is None
            elif kind == "capability":
                held = (
                    operation.settlement is None
                    or operation.settlement["diagnostic_code"] != "credential_reflection_blocked"
                )
            else:
                inspect_tool_recipient_rejection(
                    database, transactions, operation.reservation.payload["invocation_id"]
                )
                held = False
        if held:
            raise OAuthResourceUseUnavailable


def _require_dispatch_before_disconnect(database, transactions, snapshot, value, kind):
    """Only a canonical dispatch preceding the intent may finish under its existing fence."""
    from branespace.data_layer.sqlite.governance.authorizations.disconnect import REQUESTED

    key = "operation_id" if kind == "catalog" else "invocation_id"
    matched = next(
        (
            operation
            for observed_kind, operation in resource_uses(
                database, transactions, snapshot.pointer["binding_digest"]
            )
            if observed_kind == kind
            and (operation.record if kind == "catalog" else operation.reservation).payload[key]
            == value[key]
        ),
        None,
    )
    if matched is None or not (
        matched.dispatched if kind == "catalog" else matched.dispatch is not None
    ):
        raise OAuthResourceUseUnavailable
    rows = database.execute(
        "SELECT * FROM events WHERE event_type = ? AND json_extract(payload_json, '$.' || ?) = ?"
        + (
            " AND json_extract(payload_json, '$.invocation_state') = 'dispatch_started'"
            if kind == "capability"
            else ""
        ),
        (
            CATALOG_EVENTS[1]
            if kind == "catalog"
            else "kernel.capability.invocation.traced"
            if kind == "capability"
            else TOOL_INVOCATION_DISPATCH_EVENT,
            key,
            value[key],
        ),
    ).fetchall()
    request = snapshot.disconnects[-1].request
    intents = database.execute(
        "SELECT * FROM events WHERE event_type = ? AND json_extract(payload_json, '$.operation_id') = ?",
        (REQUESTED, request["operation_id"]),
    ).fetchall()
    if (
        len(rows) != 1
        or len(intents) != 1
        or rows[0]["sequence"] >= intents[0]["sequence"]
        or event_from_row(intents[0]).payload != request
        or event_from_row(rows[0]).payload
        != (
            matched.dispatch_fact
            if kind == "catalog"
            else matched.events[1].payload
            if kind == "capability"
            else matched.dispatch
        )
    ):
        raise OAuthResourceUseUnavailable


def require_resource_reservation(database, transactions, operation, *, kind):
    """Recheck the pointer inside the same writer transaction as the final resource marker."""
    key = "credential_fences" if kind == "catalog" else "oauth_fences"
    value = operation.payload
    expected, snapshot, metadata = _resource_reservation_state(
        database,
        transactions,
        {name: item for name, item in value.items() if name != key},
        kind=kind,
        allow_dispatched=True,
    )
    if value[key] != expected:
        raise OAuthResourceUseUnavailable
    return snapshot, metadata


def prepare_resource_fences(database, transactions, operation_fields, *, kind):
    return _resource_reservation_state(database, transactions, operation_fields, kind=kind)[0]


def require_resource_observation(database, transactions, operation):
    """A settled catalog belongs to its authorization generation, not an access-token revision."""
    value = operation.payload
    _, snapshot, metadata = _resource_reservation_state(
        database,
        transactions,
        {name: item for name, item in value.items() if name != "credential_fences"},
        kind="catalog",
        metadata_only=True,
    )
    return snapshot, metadata


def _resource_reservation_state(
    database, transactions, value, *, kind, metadata_only=False, allow_dispatched=False
):
    key, authority_key = {
        "catalog": ("credential_fences", "authority_scope"),
        "tool": ("oauth_fences", "approved_record"),
        "capability": ("oauth_fences", "authority_scope"),
    }[kind]
    if key in value:
        raise OAuthResourceUseUnavailable
    authority = value[authority_key]
    binding_digest = authority["authorization_binding_digest"]
    rows = database.execute(
        "SELECT json_extract(payload_json, '$.authorization_id') AS identity FROM events "
        "WHERE event_type = ? AND json_extract(payload_json, '$.binding_digest') = ? LIMIT 2",
        (BINDING_PUBLISHED, binding_digest),
    ).fetchall()
    if len(rows) != 1:
        raise OAuthResourceUseUnavailable

    def unavailable(*_):
        raise OAuthResourceUseUnavailable

    snapshot = SQLiteAuthorizationCeremonyStore(
        database,
        transactions=transactions,
        require_parents_current=unavailable,
        require_presenter_decision=unavailable,
        require_coordinator_start=unavailable,
    ).get_authorization(rows[0]["identity"])
    if (
        snapshot is None
        or snapshot.lifecycle.state
        not in (("ready", "refreshing") if metadata_only else ("ready",))
        or (
            snapshot.lease.operation_id is not None
            and not (
                metadata_only
                and snapshot.lifecycle.state == "refreshing"
                and any(
                    o.record.payload["operation_id"] == snapshot.lease.operation_id
                    and o.state.kind == "refresh"
                    and o.state.stage == "refreshing"
                    for o in snapshot.operations
                )
            )
        )
        or snapshot.lease.unresolved
        or snapshot.pointer is None
        or snapshot.pointer["binding_digest"] != binding_digest
    ):
        raise OAuthResourceUseUnavailable
    if snapshot.disconnect_requested and not metadata_only:
        if not allow_dispatched:
            raise OAuthResourceUseUnavailable
        _require_dispatch_before_disconnect(database, transactions, snapshot, value, kind)
    validation = next(
        v for v in snapshot.validations if v.digest == snapshot.pointer["validation_fact_digest"]
    )
    metadata = validation.payload["candidate_metadata"]
    deadline = (
        value["deadline_epoch_ms"]
        if kind in ("catalog", "capability")
        else int(tool_timestamp(value["deadline"]).timestamp() * 1000)
    )
    if not metadata_only and (
        not metadata["issued_at_epoch_ms"]
        <= time.time_ns() // 1_000_000
        < metadata["expires_at_epoch_ms"]
        or type(deadline) is not int
        or metadata["expires_at_epoch_ms"] <= deadline + 60_000
    ):
        raise OAuthResourceUseUnavailable
    approval = next(
        a for a in snapshot.approvals if a.digest == snapshot.binding["ceremony_approval_digest"]
    )
    selection = SQLiteAuthorizationRegistrationSelectionStore(
        database,
        transactions=transactions,
        require_choice_current=unavailable,
    ).get_selection(approval.payload["parents"]["registration_selection_id"])
    if selection is None:
        raise OAuthResourceUseUnavailable
    commitments = resource_commitments(
        binding=snapshot.binding, approval=approval, selection=selection
    )
    if any(authority[name] != expected for name, expected in commitments.items()):
        raise OAuthResourceUseUnavailable
    fences = resource_use_fences(
        binding=snapshot.binding,
        pointer=snapshot.pointer,
        mutation_revision=snapshot.lease.generation,
        operation=value,
        kind=kind,
    )
    require_recipient_current(database, transactions, binding_digest)
    return fences, snapshot, metadata
