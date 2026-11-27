"""Exact Oracle provider, schema and history admission in one owned snapshot."""

from branespace.data_layer.common.transactions.fact_retention import remember_event_prefix
from branespace.data_layer.oracle.database.connection import allow_migration_statements
from branespace.data_layer.oracle.database.migrations import (
    load_migrations,
    manifest_digest,
    require_migration_history,
    run_forward_migrations,
)
from branespace.data_layer.oracle.database.statements import row, rows
from branespace.data_layer.oracle.runtime.history import (
    _require_history_admission,
    inspect_current_history,
    read_current_admission,
)
from branespace.data_layer.oracle.runtime.identity import inspect_core_identity
from branespace.data_layer.oracle.substrate.events import OracleEventStore
from branespace.data_layer.oracle.transactions.unit_of_work import OracleUnitOfWork
from branespace.kernel.domain.substrate.storage import (
    CORE_HISTORY_TRANSITION_EVENT,
    CORE_PROVIDER_ADMITTED_EVENT,
    CORE_STORE_EVENT_SOURCE,
    CORE_STORE_INITIALIZED_EVENT,
    CoreStorageUnavailable,
)
from branespace.kernel.services.runtime.storage_admission import require_provider_admission_chain


def _require_admission_chain(
    connection,
    transactions,
    revision,
    migrations,
    *,
    current_schema,
    admission_migration_digest=None,
):
    records = rows(
        connection,
        "SELECT id FROM events WHERE event_type IN (:kind, :restored) ORDER BY sequence",
        {"kind": CORE_PROVIDER_ADMITTED_EVENT, "restored": CORE_HISTORY_TRANSITION_EVENT},
    )
    initialization = row(
        connection,
        "SELECT sequence FROM events WHERE event_type=:kind FETCH FIRST 1 ROW ONLY",
        {"kind": CORE_STORE_INITIALIZED_EVENT},
    )
    if initialization is None:
        raise CoreStorageUnavailable("Oracle initialization provenance is unavailable.")
    events = OracleEventStore(connection, transactions)
    require_provider_admission_chain(
        tuple(events.get_event(record["id"]) for record in records),
        initialization_sequence=initialization["sequence"],
        revision=revision,
        migration_digest=(admission_migration_digest or manifest_digest(migrations))
        if current_schema
        else None,
    )


def require_selected_revision(
    connection,
    revision,
    *,
    transactions=None,
    current_schema=True,
    migrations=None,
    admission_migration_digest=None,
):
    owner = transactions if transactions is not None else OracleUnitOfWork(connection)
    with owner.coherent_read():
        owner.require_readable(connection)
        migrations = load_migrations() if migrations is None else migrations
        actual = inspect_core_identity(
            connection, owner, expected_store_id=revision.identity.store_id
        )
        if actual != revision.identity:
            raise CoreStorageUnavailable("Oracle canonical identity differs from its binding.")
        if current_schema:
            require_migration_history(connection, complete=True, migrations=migrations)
        _require_admission_chain(
            connection,
            owner,
            revision,
            migrations,
            current_schema=current_schema,
            admission_migration_digest=admission_migration_digest,
        )


def require_current_session_admission(
    connection,
    *,
    expected_store_id,
    expected_revision=None,
    expected_history=None,
    transactions=None,
):
    """Check ordinary current pins and schema witnesses; full audits remain separate."""
    owner = transactions if transactions is not None else OracleUnitOfWork(connection)
    with owner.coherent_read():
        observation = read_current_admission(
            connection,
            owner,
            expected_store_id=expected_store_id,
            expected_revision=expected_revision,
            expected_history=expected_history,
        )
        remember_event_prefix(owner, observation)
        return observation.history


def require_session_admission(
    connection,
    *,
    expected_store_id,
    expected_revision=None,
    expected_history=None,
    transactions=None,
    admission_migration_digest=None,
):
    owner = transactions if transactions is not None else OracleUnitOfWork(connection)
    with owner.coherent_read():
        owner.require_readable(connection)
        migrations = load_migrations()
        current = inspect_current_history(connection, owner, expected_store_id=expected_store_id)
        _require_history_admission(current, expected_history)
        require_migration_history(connection, complete=True, migrations=migrations)
        if expected_revision is not None:
            if current.identity != expected_revision.identity:
                raise CoreStorageUnavailable("Oracle canonical identity differs from its binding.")
            _require_admission_chain(
                connection,
                owner,
                expected_revision,
                migrations,
                current_schema=True,
                admission_migration_digest=admission_migration_digest,
            )
        return current


def maintain_managed_selection(session, *, before, after, migration_digest):
    from branespace.data_layer.oracle.runtime.namespace import OracleMaintenanceSession

    if type(session) is not OracleMaintenanceSession:
        raise CoreStorageUnavailable("Oracle maintenance requires live namespace custody.")
    session.require_settled()
    return _maintain_selection(
        session._connection,
        before=before,
        after=after,
        migration_digest=migration_digest,
        require_custody=lambda: session._require_open(idle=False),
    )


def _maintain_selection(
    connection, *, before, after, migration_digest, require_custody, upgrade_message_spaces=None
):
    require_custody()
    if (
        before.identity != after.identity
        or after.revision != before.revision + 1
        or migration_digest != manifest_digest()
    ):
        raise CoreStorageUnavailable("Oracle maintenance differs from its exact intent.")
    require_migration_history(connection, complete=False)
    transactions = OracleUnitOfWork(connection)
    events = OracleEventStore(connection, transactions)
    with transactions.read_snapshot():
        record = row(
            connection,
            "SELECT id FROM events WHERE event_type=:kind "
            "ORDER BY sequence DESC FETCH FIRST 1 ROW ONLY",
            {"kind": CORE_PROVIDER_ADMITTED_EVENT},
        )
        latest = None if record is None else events.get_event(record["id"])
        if latest is not None and latest.payload.get("binding_digest") == after.binding_digest:
            require_selected_revision(connection, after, transactions=transactions)
            if latest.payload["previous_binding_digest"] != before.binding_digest:
                raise CoreStorageUnavailable("Oracle maintenance predecessor differs.")
            return 0
        require_selected_revision(
            connection, before, transactions=transactions, current_schema=False
        )
    allow_migration_statements(connection)
    applied = run_forward_migrations(connection, require_custody=require_custody)
    if upgrade_message_spaces is not None:
        upgrade_message_spaces()
    with transactions.transaction() as scope:
        require_custody()
        require_selected_revision(
            connection, before, transactions=transactions, current_schema=False
        )
        event = events.append(
            event_type=CORE_PROVIDER_ADMITTED_EVENT,
            source=CORE_STORE_EVENT_SOURCE,
            actor_id="local.node.operator",
            payload={
                **after.to_payload(),
                "previous_binding_digest": before.binding_digest,
                "migration_digest": migration_digest,
            },
        )
        from branespace.data_layer.common.transactions.schema_current.maintenance import complete

        complete(
            connection,
            dialect="oracle",
            identity=after.identity,
            source_event_id=event.id,
            transactions=transactions,
            scope=scope,
        )
        require_selected_revision(connection, after, transactions=transactions)
    return applied
