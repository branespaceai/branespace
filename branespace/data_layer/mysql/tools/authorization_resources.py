"""Native resource-use histories and exact host custody receipts in one snapshot."""

from contextlib import contextmanager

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
from branespace.data_layer.mysql.database.snapshots import authority_snapshot
from branespace.data_layer.mysql.database.statements import row as native_row
from branespace.data_layer.mysql.database.statements import rows as native_rows
from branespace.data_layer.mysql.substrate.events import MySQLEventStore, _event
from branespace.data_layer.mysql.tools.catalog_operations import MySQLCatalogOperationStore
from branespace.data_layer.mysql.tools.direct_invocations import (
    MySQLDirectResourceInvocationReader,
)
from branespace.data_layer.mysql.tools.invocations import MySQLToolInvocationStore
from branespace.data_layer.mysql.transactions.unit_of_work import MySQLUnitOfWork
from branespace.kernel.domain.agents.runs.capability_invocation_traces import (
    CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
)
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


@contextmanager
def _snapshot(database, transactions):
    if type(transactions) is not MySQLUnitOfWork or transactions._connection is not database:
        raise OAuthResourceUseUnavailable
    with authority_snapshot(database, transactions):
        yield


def resource_uses(database, transactions, binding_digest):
    """Replay each matching lineage, including terminal facts and malformed duplicates."""
    with _snapshot(database, transactions):
        catalogs = native_rows(
            database,
            (
                "SELECT (CASE WHEN CHAR_LENGTH(CASE WHEN "
                "(JSON_TYPE(JSON_EXTRACT(payload_json, '$.operation_id')) COLLATE "
                "utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_json, "
                "'$.operation_id')) COLLATE utf8mb4_0900_bin) END)<=4000 THEN CASE WHEN "
                "(JSON_TYPE(JSON_EXTRACT(payload_json, '$.operation_id')) COLLATE "
                "utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_json, "
                "'$.operation_id')) COLLATE utf8mb4_0900_bin) END END) AS identity FROM "
                "events WHERE event_type = %(1)s AND ((CASE WHEN CHAR_LENGTH(CASE WHEN "
                "(JSON_TYPE(JSON_EXTRACT(payload_json, '$.record.authority_scope.authorizat"
                "ion_binding_digest')) COLLATE utf8mb4_0900_bin)='STRING' THEN "
                "(JSON_UNQUOTE(JSON_EXTRACT(payload_json, "
                "'$.record.authority_scope.authorization_binding_digest')) COLLATE "
                "utf8mb4_0900_bin) END)<=4000 THEN CASE WHEN "
                "(JSON_TYPE(JSON_EXTRACT(payload_json, '$.record.authority_scope.authorizat"
                "ion_binding_digest')) COLLATE utf8mb4_0900_bin)='STRING' THEN "
                "(JSON_UNQUOTE(JSON_EXTRACT(payload_json, "
                "'$.record.authority_scope.authorization_binding_digest')) COLLATE "
                "utf8mb4_0900_bin) END END)) = %(2)s ORDER BY sequence"
            ),
            (CATALOG_EVENTS[0], binding_digest),
        )
        catalog_store = MySQLCatalogOperationStore(database, transactions=transactions)
        for offset in range(0, len(catalogs), 64):
            identities = tuple(row["identity"] for row in catalogs[offset : offset + 64])
            for operation in catalog_store.get_many(identities):
                if operation is None:
                    raise OAuthResourceUseUnavailable
                yield ("catalog", operation)
        tools = native_rows(
            database,
            (
                "SELECT (CASE WHEN CHAR_LENGTH(CASE WHEN "
                "(JSON_TYPE(JSON_EXTRACT(payload_json, '$.invocation_id')) COLLATE "
                "utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_json, "
                "'$.invocation_id')) COLLATE utf8mb4_0900_bin) END)<=4000 THEN CASE WHEN "
                "(JSON_TYPE(JSON_EXTRACT(payload_json, '$.invocation_id')) COLLATE "
                "utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_json, "
                "'$.invocation_id')) COLLATE utf8mb4_0900_bin) END END) AS identity FROM "
                "events WHERE event_type = %(1)s AND ((CASE WHEN CHAR_LENGTH(CASE WHEN "
                "(JSON_TYPE(JSON_EXTRACT(payload_json, '$.record.approved_record.authorizat"
                "ion_binding_digest')) COLLATE utf8mb4_0900_bin)='STRING' THEN "
                "(JSON_UNQUOTE(JSON_EXTRACT(payload_json, "
                "'$.record.approved_record.authorization_binding_digest')) COLLATE "
                "utf8mb4_0900_bin) END)<=4000 THEN CASE WHEN "
                "(JSON_TYPE(JSON_EXTRACT(payload_json, '$.record.approved_record.authorizat"
                "ion_binding_digest')) COLLATE utf8mb4_0900_bin)='STRING' THEN "
                "(JSON_UNQUOTE(JSON_EXTRACT(payload_json, "
                "'$.record.approved_record.authorization_binding_digest')) COLLATE "
                "utf8mb4_0900_bin) END END)) = %(2)s ORDER BY sequence"
            ),
            (TOOL_INVOCATION_RESERVED_EVENT, binding_digest),
        )
        tool_store = MySQLToolInvocationStore(database, transactions=transactions)
        for row in tools:
            operation = tool_store.get(row["identity"])
            if operation is None:
                raise OAuthResourceUseUnavailable
            yield ("tool", operation)
        direct = native_rows(
            database,
            (
                "SELECT ((CASE WHEN CHAR_LENGTH(CASE WHEN "
                "(JSON_TYPE(JSON_EXTRACT(payload_json, '$.invocation_id')) COLLATE "
                "utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_json, "
                "'$.invocation_id')) COLLATE utf8mb4_0900_bin) END)<=4000 THEN CASE WHEN "
                "(JSON_TYPE(JSON_EXTRACT(payload_json, '$.invocation_id')) COLLATE "
                "utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_json, "
                "'$.invocation_id')) COLLATE utf8mb4_0900_bin) END END)) AS identity FROM "
                "events WHERE event_type = %(1)s AND ((CASE WHEN CHAR_LENGTH(CASE WHEN "
                "(JSON_TYPE(JSON_EXTRACT(payload_json, '$.protected_resource_invocation.res"
                "ervation.authority_scope.authorization_binding_digest')) COLLATE "
                "utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_json, "
                "'$.protected_resource_invocation.reservation.authority_scope.authorization"
                "_binding_digest')) COLLATE utf8mb4_0900_bin) END)<=4000 THEN CASE WHEN "
                "(JSON_TYPE(JSON_EXTRACT(payload_json, '$.protected_resource_invocation.res"
                "ervation.authority_scope.authorization_binding_digest')) COLLATE "
                "utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_json, "
                "'$.protected_resource_invocation.reservation.authority_scope.authorization"
                "_binding_digest')) COLLATE utf8mb4_0900_bin) END END)) = %(2)s GROUP BY "
                "((CASE WHEN CHAR_LENGTH(CASE WHEN (JSON_TYPE(JSON_EXTRACT(payload_json, "
                "'$.invocation_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN "
                "(JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.invocation_id')) COLLATE "
                "utf8mb4_0900_bin) END)<=4000 THEN CASE WHEN "
                "(JSON_TYPE(JSON_EXTRACT(payload_json, '$.invocation_id')) COLLATE "
                "utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_json, "
                "'$.invocation_id')) COLLATE utf8mb4_0900_bin) END END)) ORDER BY "
                "min(sequence)"
            ),
            (CAPABILITY_INVOCATION_TRACED_EVENT_TYPE, binding_digest),
        )
        direct_store = MySQLDirectResourceInvocationReader(database, transactions=transactions)
        for row in direct:
            operation = direct_store.get(row["identity"])
            if operation is None:
                raise OAuthResourceUseUnavailable
            yield ("capability", operation)


_RECIPIENT_ROW_READER = native_row


def require_recipient_current(database, transactions, binding_digest):
    """Read denial rows once per unchanged phase; decide on every call."""
    with _snapshot(database, transactions):

        def read():
            row = native_row(
                database,
                "SELECT binding_digest FROM oauth_recipient_rejections "
                "WHERE binding_digest = %(1)s LIMIT 1",
                (binding_digest,),
            )
            return None if row is None else dict(row)

        rejection = (
            read_phase_authority(
                transactions, database, ("oauth_recipient_rejection", "mysql", binding_digest), read
            )
            if type(binding_digest) is str and native_row is _RECIPIENT_ROW_READER
            else read()
        )
        if rejection is not None:
            raise OAuthResourceUseUnavailable


def _receipts(database, event_type, invocation_id):
    return native_rows(
        database,
        (
            "SELECT * FROM events WHERE event_type = %(1)s AND ((CASE WHEN "
            "CHAR_LENGTH(CASE WHEN (JSON_TYPE(JSON_EXTRACT(payload_json, "
            "'$.invocation_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN "
            "(JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.invocation_id')) COLLATE "
            "utf8mb4_0900_bin) END)<=4000 THEN CASE WHEN "
            "(JSON_TYPE(JSON_EXTRACT(payload_json, '$.invocation_id')) COLLATE "
            "utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_json, "
            "'$.invocation_id')) COLLATE utf8mb4_0900_bin) END END)) = %(2)s LIMIT 2"
        ),
        (event_type, invocation_id),
    )


def inspect_tool_recipient_rejection(database, transactions, invocation_id):
    with _snapshot(database, transactions):
        rows = _receipts(database, RECIPIENT_ACCEPTANCE_EVENTS[1], invocation_id)
        if len(rows) != 1:
            raise OAuthResourceUseUnavailable
        operation = MySQLToolInvocationStore(database, transactions=transactions).get(invocation_id)
        return require_rejection_receipt(operation, _event(rows[0]))


def inspect_tool_custody_closure(database, transactions, invocation_id, *, required=True):
    with _snapshot(database, transactions):
        rows = _receipts(database, TOOL_CUSTODY_CLOSED_EVENT, invocation_id)
        if not rows and (not required):
            return None
        if len(rows) != 1:
            raise OAuthResourceUseUnavailable
        operation = MySQLToolInvocationStore(database, transactions=transactions).get(invocation_id)
        dispatch = (
            native_row(
                database,
                "SELECT sequence FROM events WHERE id = %(1)s",
                (operation.dispatch_event_id,),
            )
            if operation is not None
            else None
        )
        return require_tool_custody_closure(
            operation, _event(rows[0]), None if dispatch is None else dispatch["sequence"]
        )


def invalidate_tool_recipient(database, transactions, *, scope, expected, require_evidence):
    """Retain the exact host rejection without settling the external operation."""
    transactions.require_active_for_connection(scope, connection=database)
    store = MySQLToolInvocationStore(database, transactions=transactions)
    identity = expected.reservation.payload["invocation_id"]
    current = store.get(identity)
    if current != expected or current.dispatch is None or current.settlement is not None:
        raise OAuthResourceUseUnavailable
    payload = recipient_rejection_receipt(current)
    if not callable(require_evidence) or require_evidence(current) is not None:
        raise OAuthResourceUseUnavailable
    transactions.require_active_for_connection(scope, connection=database)
    if store.get(identity) != current:
        raise OAuthResourceUseUnavailable
    if _receipts(database, RECIPIENT_ACCEPTANCE_EVENTS[1], identity):
        if inspect_tool_recipient_rejection(database, transactions, identity) != payload:
            raise OAuthResourceUseUnavailable
        return payload
    MySQLEventStore(database, transactions).append_in_current_transaction(
        scope=scope,
        event_type=RECIPIENT_ACCEPTANCE_EVENTS[1],
        source=RECIPIENT_ACCEPTANCE_EVENT_SOURCE,
        actor_id="local.node.operator",
        payload=payload,
    )
    return inspect_tool_recipient_rejection(database, transactions, identity)


def close_tool_credential_custody(
    database, transactions, *, scope, expected, closure_method, require_evidence
):
    """Record only proved local closure, preserving the unknown external result."""
    transactions.require_active_for_connection(scope, connection=database)
    store = MySQLToolInvocationStore(database, transactions=transactions)
    current = store.get(expected.reservation.payload["invocation_id"])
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
    if evidence is not None or store.get(payload["invocation_id"]) != current:
        raise OAuthResourceUseUnavailable
    if existing is None:
        MySQLEventStore(database, transactions).append_in_current_transaction(
            scope=scope,
            event_type=TOOL_CUSTODY_CLOSED_EVENT,
            source=RECIPIENT_ACCEPTANCE_EVENT_SOURCE,
            actor_id="local.node.operator",
            payload=payload,
        )
    return inspect_tool_custody_closure(database, transactions, payload["invocation_id"])


def require_resources_idle(database, transactions, binding_digest, *, replacement=False):
    """Read current custody facts; full resource history remains an explicit audit."""
    from branespace.data_layer.common.authorization_journal.resource.current_query import (
        current_idle_facts,
    )

    with _snapshot(database, transactions):
        current_idle_facts(database, binding_digest, dialect="mysql").require_idle(
            replacement=replacement
        )


def audit_resource_uses_idle(database, transactions, binding_digest, *, replacement=False):
    with _snapshot(database, transactions):
        require_idle_resource_uses(
            resource_uses(database, transactions, binding_digest),
            inspect_closure=lambda identity: inspect_tool_custody_closure(
                database, transactions, identity, required=False
            ),
            inspect_rejection=lambda identity: inspect_tool_recipient_rejection(
                database, transactions, identity
            ),
            rejection_exists=lambda identity: bool(
                _receipts(database, RECIPIENT_ACCEPTANCE_EVENTS[1], identity)
            ),
            replacement=replacement,
        )


def require_catalog_resource(database, transactions, record, *, observation=False):
    """Admit the exact catalog credential fence on this canonical native snapshot."""
    return require_resource_reservation(
        database, transactions, record, kind="catalog", metadata_only=observation
    )


def require_resource_reservation(database, transactions, operation, *, kind, metadata_only=False):
    key = "credential_fences" if kind == "catalog" else "oauth_fences"
    value = operation.payload
    fences, snapshot, metadata = _resource_reservation_state(
        database,
        transactions,
        {name: item for name, item in value.items() if name != key},
        kind=kind,
        metadata_only=metadata_only,
        allow_dispatched=True,
    )
    if not metadata_only and value[key] != fences:
        raise OAuthResourceUseUnavailable
    return (snapshot, metadata)


def prepare_resource_fences(database, transactions, operation_fields, *, kind):
    return _resource_reservation_state(database, transactions, operation_fields, kind=kind)[0]


def _resource_reservation_state(
    database, transactions, value, *, kind, metadata_only=False, allow_dispatched=False
):
    from .authorization_ceremonies import MySQLAuthorizationCeremonyStore
    from .registration_selections import MySQLAuthorizationRegistrationSelectionStore

    if kind not in {"catalog", "tool", "capability"}:
        raise OAuthResourceUseUnavailable

    def unavailable(*_):
        raise OAuthResourceUseUnavailable

    with _snapshot(database, transactions):
        journal = MySQLAuthorizationCeremonyStore(
            database,
            transactions=transactions,
            require_parents_current=unavailable,
            require_presenter_decision=unavailable,
            require_coordinator_start=unavailable,
        )
        authority = value["approved_record" if kind == "tool" else "authority_scope"]
        snapshot = resource_binding(journal, authority["authorization_binding_digest"])
        selections = MySQLAuthorizationRegistrationSelectionStore(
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


def _require_dispatch_before_disconnect(database, transactions, snapshot, value, kind):
    from branespace.data_layer.common.authorization_journal.ceremony.commands.disconnect import (
        REQUESTED,
    )

    if kind == "catalog":
        key, event_type = ("operation_id", CATALOG_EVENTS[1])
        matched = MySQLCatalogOperationStore(database, transactions=transactions).get(value[key])
        if matched is None or not matched.dispatched:
            raise OAuthResourceUseUnavailable
        authority, dispatch = (matched.record.payload["authority_scope"], matched.dispatch_fact)
    elif kind == "tool":
        key, event_type = ("invocation_id", TOOL_INVOCATION_DISPATCH_EVENT)
        matched = MySQLToolInvocationStore(database, transactions=transactions).get(value[key])
        if matched is None or matched.dispatch is None:
            raise OAuthResourceUseUnavailable
        authority, dispatch = (matched.reservation.approval.payload, matched.dispatch)
    elif kind == "capability":
        key, event_type = ("invocation_id", CAPABILITY_INVOCATION_TRACED_EVENT_TYPE)
        matched = MySQLDirectResourceInvocationReader(database, transactions=transactions).get(
            value[key]
        )
        if matched is None or matched.dispatch is None:
            raise OAuthResourceUseUnavailable
        authority = matched.reservation.payload["authority_scope"]
        dispatch = matched.events[1].payload
    else:
        raise OAuthResourceUseUnavailable
    if authority["authorization_binding_digest"] != snapshot.pointer["binding_digest"]:
        raise OAuthResourceUseUnavailable
    dispatch_predicate = (
        (
            "AND (JSON_TYPE(JSON_EXTRACT(payload_json,'$.invocation_state')) COLLATE ut"
            "f8mb4_0900_bin)='STRING' AND (JSON_UNQUOTE(JSON_EXTRACT(payload_json,'$.in"
            "vocation_state')) COLLATE utf8mb4_0900_bin)='dispatch_started' "
        )
        if kind == "capability"
        else ""
    )
    rows = native_rows(
        database,
        (
            f"SELECT * FROM events WHERE event_type=%(event_type)s AND (CASE WHEN "
            f"CHAR_LENGTH(CASE WHEN (JSON_TYPE(JSON_EXTRACT(payload_json, '$."
            f"{key}"
            f"')) COLLATE utf8mb4_0900_bin)='STRING' THEN "
            f"(JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$."
            f"{key}"
            f"')) COLLATE utf8mb4_0900_bin) END)<=4000 THEN CASE WHEN "
            f"(JSON_TYPE(JSON_EXTRACT(payload_json, '$."
            f"{key}"
            f"')) COLLATE utf8mb4_0900_bin)='STRING' THEN "
            f"(JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$."
            f"{key}"
            f"')) COLLATE utf8mb4_0900_bin) END END)=%(identity)s "
            f"""{dispatch_predicate}"""
            f"LIMIT 2"
        ),
        {"event_type": event_type, "identity": value[key]},
    )
    request = snapshot.disconnects[-1].request
    intents = native_rows(
        database,
        (
            "SELECT * FROM events WHERE event_type = %(1)s AND ((CASE WHEN "
            "CHAR_LENGTH(CASE WHEN (JSON_TYPE(JSON_EXTRACT(payload_json, "
            "'$.operation_id')) COLLATE utf8mb4_0900_bin)='STRING' THEN "
            "(JSON_UNQUOTE(JSON_EXTRACT(payload_json, '$.operation_id')) COLLATE "
            "utf8mb4_0900_bin) END)<=4000 THEN CASE WHEN "
            "(JSON_TYPE(JSON_EXTRACT(payload_json, '$.operation_id')) COLLATE "
            "utf8mb4_0900_bin)='STRING' THEN (JSON_UNQUOTE(JSON_EXTRACT(payload_json, "
            "'$.operation_id')) COLLATE utf8mb4_0900_bin) END END)) = %(2)s LIMIT 2"
        ),
        (REQUESTED, request["operation_id"]),
    )
    if (
        len(rows) != 1
        or len(intents) != 1
        or rows[0]["sequence"] >= intents[0]["sequence"]
        or (_event(intents[0]).payload != request)
        or (_event(rows[0]).payload != dispatch)
    ):
        raise OAuthResourceUseUnavailable


_INVOCATION_COMMAND_IMPLEMENTATIONS = capture_command_implementations(
    globals()
) + capture_command_implementations(require_resource_state.__globals__)
