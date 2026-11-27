"""Credential use and recipient invalidation projected from canonical resource operations.

The existing catalog/tool dispatch markers are the use records. Keeping a
second mutable lease table would permit their lifetimes to diverge.
"""

from branespace.data_layer.common.authorization_journal.resource.resource_custody import (
    TOOL_CUSTODY_CLOSED_EVENT,
    OAuthResourceUseUnavailable,
    require_idle_resource_uses,
    require_rejection_receipt,
    require_resource_state,
    require_tool_custody_closure,
    tool_custody_closure_receipt,
)
from branespace.data_layer.common.authorization_journal.source.provenance import resource_binding
from branespace.data_layer.common.transactions.canonical_commands import (
    capture_command_implementations,
    read_phase_authority,
)
from branespace.data_layer.sqlite.agents.delegations.tool_invocations import (
    SQLiteToolInvocationStore,
)
from branespace.data_layer.sqlite.governance.authorizations.ceremonies import (
    SQLiteAuthorizationCeremonyStore,
)
from branespace.data_layer.sqlite.governance.connections.oauth_registration_selections import (
    SQLiteAuthorizationRegistrationSelectionStore,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore, event_from_row
from branespace.kernel.domain.tools.agent.execution.operations import (
    TOOL_INVOCATION_DISPATCH_EVENT,
    TOOL_INVOCATION_RESERVED_EVENT,
)
from branespace.kernel.domain.tools.remote.operations import CATALOG_EVENTS
from branespace.kernel.domain.tools.remote.recipient_acceptance import (
    RECIPIENT_ACCEPTANCE_EVENT_SOURCE,
    RECIPIENT_ACCEPTANCE_EVENTS,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._journals.resource_use import (
    recipient_rejection_receipt,
)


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
        "json_extract(payload_json, '$.protected_resource_invocation.reservation.authority_scope."
        "authorization_binding_digest') = ? "
        "GROUP BY identity ORDER BY min(sequence)",
        (binding_digest,),
    ).fetchall()
    direct = SQLiteDirectResourceInvocationStore(database, transactions=transactions)
    for row in direct_ids:
        operation = direct.get(row["identity"])
        if operation is None:
            raise OAuthResourceUseUnavailable
        yield "capability", operation


def require_recipient_current(database, transactions, binding_digest):
    """Read denial rows once per unchanged phase; decide on every call."""

    def read():
        row = database.execute(
            "SELECT binding_digest FROM oauth_recipient_rejections WHERE binding_digest = ? LIMIT 1",
            (binding_digest,),
        ).fetchone()
        return None if row is None else dict(row)

    rejection = (
        read_phase_authority(
            transactions, database, ("oauth_recipient_rejection", "sqlite", binding_digest), read
        )
        if type(binding_digest) is str
        else read()
    )
    if rejection is not None:
        raise OAuthResourceUseUnavailable


def _require_rejection_receipt(database, transactions, event):
    operation = SQLiteToolInvocationStore(database, transactions=transactions).get(
        event.payload.get("invocation_id")
    )
    return require_rejection_receipt(operation, event)


def invalidate_tool_recipient(database, transactions, *, scope, expected, require_evidence):
    """Persist only the host guard's exact rejection, leaving uncertain tool state intact."""
    transactions.require_active_for_connection(scope, connection=database)
    current = SQLiteToolInvocationStore(database, transactions=transactions).get(
        expected.reservation.payload["invocation_id"]
    )
    if current != expected or current.dispatch is None or current.settlement is not None:
        raise OAuthResourceUseUnavailable
    payload = recipient_rejection_receipt(current)
    if not callable(require_evidence) or require_evidence(current) is not None:
        raise OAuthResourceUseUnavailable
    transactions.require_active_for_connection(scope, connection=database)
    if (
        SQLiteToolInvocationStore(database, transactions=transactions).get(
            current.reservation.payload["invocation_id"]
        )
        != current
    ):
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
    event = SQLiteEventStore(database, transactions=transactions).append_in_current_transaction(
        scope=scope,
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


def _require_tool_custody_closure(database, transactions, event):
    operation = SQLiteToolInvocationStore(database, transactions=transactions).get(
        event.payload.get("invocation_id")
    )
    dispatch = (
        database.execute(
            "SELECT sequence FROM events WHERE id = ?", (operation.dispatch_event_id,)
        ).fetchone()
        if operation is not None
        else None
    )
    return require_tool_custody_closure(
        operation, event, None if dispatch is None else dispatch["sequence"]
    )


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
        payload = tool_custody_closure_receipt(current, closure_method=closure_method)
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
        SQLiteEventStore(database, transactions=transactions).append_in_current_transaction(
            scope=scope,
            event_type=TOOL_CUSTODY_CLOSED_EVENT,
            source=RECIPIENT_ACCEPTANCE_EVENT_SOURCE,
            actor_id="local.node.operator",
            payload=payload,
        )
    return inspect_tool_custody_closure(database, transactions, payload["invocation_id"])


def require_no_active_resource_uses(database, transactions, binding_digest, *, replacement=False):
    """Read current custody facts; full resource history remains an explicit audit."""
    from branespace.data_layer.common.authorization_journal.resource.current_query import (
        current_idle_facts,
    )

    current_idle_facts(database, binding_digest, dialect="sqlite").require_idle(
        replacement=replacement
    )


def audit_resource_uses_idle(database, transactions, binding_digest, *, replacement=False):
    """Read this adapter's canonical resources under the caller's exact scope."""
    require_idle_resource_uses(
        resource_uses(database, transactions, binding_digest),
        inspect_closure=lambda identity: inspect_tool_custody_closure(
            database, transactions, identity, required=False
        ),
        inspect_rejection=lambda identity: inspect_tool_recipient_rejection(
            database, transactions, identity
        ),
        rejection_exists=lambda identity: (
            database.execute(
                "SELECT 1 FROM events WHERE event_type = ? AND "
                "json_extract(payload_json, '$.invocation_id') = ? LIMIT 1",
                (RECIPIENT_ACCEPTANCE_EVENTS[1], identity),
            ).fetchone()
            is not None
        ),
        replacement=replacement,
    )


def _require_dispatch_before_disconnect(database, transactions, snapshot, value, kind):
    """Only a canonical dispatch preceding the intent may finish under its existing fence."""
    from branespace.data_layer.common.authorization_journal.ceremony.commands.disconnect import (
        REQUESTED,
    )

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

    def unavailable(*_):
        raise OAuthResourceUseUnavailable

    journal = SQLiteAuthorizationCeremonyStore(
        database,
        transactions=transactions,
        require_parents_current=unavailable,
        require_presenter_decision=unavailable,
        require_coordinator_start=unavailable,
    )
    snapshot = resource_binding(journal, binding_digest)
    selections = SQLiteAuthorizationRegistrationSelectionStore(
        database, transactions=transactions, require_choice_current=unavailable
    )
    return require_resource_state(
        snapshot=snapshot,
        value=value,
        kind=kind,
        metadata_only=metadata_only,
        allow_dispatched=allow_dispatched,
        read_selection=selections.get_selection,
        read_approved_selection=lambda approval: selections.get_approved_selection(
            journal, approval
        ),
        require_dispatch=lambda snapshot, value, kind: _require_dispatch_before_disconnect(
            database, transactions, snapshot, value, kind
        ),
        require_recipient=lambda binding: require_recipient_current(
            database, transactions, binding
        ),
    )


_INVOCATION_COMMAND_IMPLEMENTATIONS = capture_command_implementations(
    globals()
) + capture_command_implementations(require_resource_state.__globals__)
