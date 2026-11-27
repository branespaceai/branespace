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
from branespace.data_layer.postgresql.governance.composition.reads import authority_snapshot
from branespace.data_layer.postgresql.substrate.events import PostgreSQLEventStore, _event
from branespace.data_layer.postgresql.tools.catalog_operations import (
    PostgreSQLCatalogOperationStore,
)
from branespace.data_layer.postgresql.tools.direct_invocations import (
    PostgreSQLDirectResourceInvocationReader,
)
from branespace.data_layer.postgresql.tools.invocations import PostgreSQLToolInvocationStore
from branespace.data_layer.postgresql.transactions.unit_of_work import PostgreSQLUnitOfWork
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
    if type(transactions) is not PostgreSQLUnitOfWork or transactions._connection is not database:
        raise OAuthResourceUseUnavailable
    with authority_snapshot(database, transactions):
        yield


def resource_uses(database, transactions, binding_digest):
    """Replay each matching lineage, including terminal facts and malformed duplicates."""
    with _snapshot(database, transactions):
        catalogs = database.execute(
            "SELECT payload_json::jsonb->>'operation_id' AS identity FROM events "
            "WHERE event_type = %s AND "
            "(payload_json::jsonb#>>'{record,authority_scope,authorization_binding_digest}') COLLATE \"C\" = %s "
            "ORDER BY sequence",
            (CATALOG_EVENTS[0], binding_digest),
        ).fetchall()
        catalog_store = PostgreSQLCatalogOperationStore(database, transactions=transactions)
        for offset in range(0, len(catalogs), 64):
            identities = tuple(row["identity"] for row in catalogs[offset : offset + 64])
            for operation in catalog_store.get_many(identities):
                if operation is None:
                    raise OAuthResourceUseUnavailable
                yield "catalog", operation
        tools = database.execute(
            "SELECT payload_json::jsonb->>'invocation_id' AS identity FROM events "
            "WHERE event_type = %s AND "
            "(payload_json::jsonb#>>'{record,approved_record,authorization_binding_digest}') COLLATE \"C\" = %s "
            "ORDER BY sequence",
            (TOOL_INVOCATION_RESERVED_EVENT, binding_digest),
        ).fetchall()
        tool_store = PostgreSQLToolInvocationStore(database, transactions=transactions)
        for row in tools:
            operation = tool_store.get(row["identity"])
            if operation is None:
                raise OAuthResourceUseUnavailable
            yield "tool", operation
        direct = database.execute(
            "SELECT (payload_json::jsonb->>'invocation_id') COLLATE \"C\" AS identity FROM events "
            "WHERE event_type = %s AND "
            "(payload_json::jsonb#>>'{protected_resource_invocation,reservation,"
            'authority_scope,authorization_binding_digest}\') COLLATE "C" = %s '
            "GROUP BY identity ORDER BY min(sequence)",
            (CAPABILITY_INVOCATION_TRACED_EVENT_TYPE, binding_digest),
        ).fetchall()
        direct_store = PostgreSQLDirectResourceInvocationReader(database, transactions=transactions)
        for row in direct:
            operation = direct_store.get(row["identity"])
            if operation is None:
                raise OAuthResourceUseUnavailable
            yield "capability", operation


def require_recipient_current(database, transactions, binding_digest):
    """Read denial rows once per unchanged phase; decide on every call."""
    with _snapshot(database, transactions):

        def read():
            row = database.execute(
                "SELECT binding_digest FROM oauth_recipient_rejections "
                "WHERE binding_digest = %s LIMIT 1",
                (binding_digest,),
            ).fetchone()
            return None if row is None else dict(row)

        rejection = (
            read_phase_authority(
                transactions,
                database,
                ("oauth_recipient_rejection", "postgresql", binding_digest),
                read,
            )
            if type(binding_digest) is str
            else read()
        )
        if rejection is not None:
            raise OAuthResourceUseUnavailable


def _receipts(database, event_type, invocation_id):
    return database.execute(
        "SELECT * FROM events WHERE event_type = %s AND "
        "(payload_json::jsonb->>'invocation_id') COLLATE \"C\" = %s LIMIT 2",
        (event_type, invocation_id),
    ).fetchall()


def inspect_tool_recipient_rejection(database, transactions, invocation_id):
    with _snapshot(database, transactions):
        rows = _receipts(database, RECIPIENT_ACCEPTANCE_EVENTS[1], invocation_id)
        if len(rows) != 1:
            raise OAuthResourceUseUnavailable
        operation = PostgreSQLToolInvocationStore(database, transactions=transactions).get(
            invocation_id
        )
        return require_rejection_receipt(operation, _event(rows[0]))


def inspect_tool_custody_closure(database, transactions, invocation_id, *, required=True):
    with _snapshot(database, transactions):
        rows = _receipts(database, TOOL_CUSTODY_CLOSED_EVENT, invocation_id)
        if not rows and not required:
            return None
        if len(rows) != 1:
            raise OAuthResourceUseUnavailable
        operation = PostgreSQLToolInvocationStore(database, transactions=transactions).get(
            invocation_id
        )
        dispatch = (
            database.execute(
                "SELECT sequence FROM events WHERE id = %s", (operation.dispatch_event_id,)
            ).fetchone()
            if operation is not None
            else None
        )
        return require_tool_custody_closure(
            operation, _event(rows[0]), None if dispatch is None else dispatch["sequence"]
        )


def invalidate_tool_recipient(database, transactions, *, scope, expected, require_evidence):
    """Retain the exact host rejection without settling the external operation."""
    transactions.require_active_for_connection(scope, connection=database)
    store = PostgreSQLToolInvocationStore(database, transactions=transactions)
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
    PostgreSQLEventStore(database, transactions).append_in_current_transaction(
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
    store = PostgreSQLToolInvocationStore(database, transactions=transactions)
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
        PostgreSQLEventStore(database, transactions).append_in_current_transaction(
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
        current_idle_facts(database, binding_digest, dialect="postgresql").require_idle(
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
    return snapshot, metadata


def prepare_resource_fences(database, transactions, operation_fields, *, kind):
    return _resource_reservation_state(database, transactions, operation_fields, kind=kind)[0]


def _resource_reservation_state(
    database, transactions, value, *, kind, metadata_only=False, allow_dispatched=False
):
    from .authorization_ceremonies import PostgreSQLAuthorizationCeremonyStore
    from .registration_selections import PostgreSQLAuthorizationRegistrationSelectionStore

    if kind not in {"catalog", "tool", "capability"}:
        raise OAuthResourceUseUnavailable

    def unavailable(*_):
        raise OAuthResourceUseUnavailable

    with _snapshot(database, transactions):
        journal = PostgreSQLAuthorizationCeremonyStore(
            database,
            transactions=transactions,
            require_parents_current=unavailable,
            require_presenter_decision=unavailable,
            require_coordinator_start=unavailable,
        )
        authority = value["approved_record" if kind == "tool" else "authority_scope"]
        snapshot = resource_binding(journal, authority["authorization_binding_digest"])
        selections = PostgreSQLAuthorizationRegistrationSelectionStore(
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
        key, event_type = "operation_id", CATALOG_EVENTS[1]
        matched = PostgreSQLCatalogOperationStore(database, transactions=transactions).get(
            value[key]
        )
        if matched is None or not matched.dispatched:
            raise OAuthResourceUseUnavailable
        authority, dispatch = matched.record.payload["authority_scope"], matched.dispatch_fact
    elif kind == "tool":
        key, event_type = "invocation_id", TOOL_INVOCATION_DISPATCH_EVENT
        matched = PostgreSQLToolInvocationStore(database, transactions=transactions).get(value[key])
        if matched is None or matched.dispatch is None:
            raise OAuthResourceUseUnavailable
        authority, dispatch = matched.reservation.approval.payload, matched.dispatch
    elif kind == "capability":
        key, event_type = "invocation_id", CAPABILITY_INVOCATION_TRACED_EVENT_TYPE
        matched = PostgreSQLDirectResourceInvocationReader(database, transactions=transactions).get(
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
    rows = database.execute(
        "SELECT * FROM events WHERE event_type = %s AND "
        '(payload_json::jsonb->>%s) COLLATE "C" = %s '
        + (
            "AND payload_json::jsonb->>'invocation_state' = 'dispatch_started' "
            if kind == "capability"
            else ""
        )
        + "LIMIT 2",
        (event_type, key, value[key]),
    ).fetchall()
    request = snapshot.disconnects[-1].request
    intents = database.execute(
        "SELECT * FROM events WHERE event_type = %s AND "
        "(payload_json::jsonb->>'operation_id') COLLATE \"C\" = %s LIMIT 2",
        (REQUESTED, request["operation_id"]),
    ).fetchall()
    if (
        len(rows) != 1
        or len(intents) != 1
        or rows[0]["sequence"] >= intents[0]["sequence"]
        or _event(intents[0]).payload != request
        or _event(rows[0]).payload != dispatch
    ):
        raise OAuthResourceUseUnavailable


_INVOCATION_COMMAND_IMPLEMENTATIONS = capture_command_implementations(
    globals()
) + capture_command_implementations(require_resource_state.__globals__)
