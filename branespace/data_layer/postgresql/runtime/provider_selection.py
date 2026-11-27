"""Selected PostgreSQL admission and native forward maintenance under managed custody."""

from branespace.data_layer.common.transactions.fact_retention import remember_event_prefix
from branespace.data_layer.postgresql.database.connection import allow_migration_statements
from branespace.data_layer.postgresql.database.migrations import (
    load_migrations,
    manifest_digest,
    require_migration_history,
    run_forward_migrations,
)
from branespace.data_layer.postgresql.database.schema import inspect_core_identity
from branespace.data_layer.postgresql.runtime.history import (
    _require_history_admission,
    history_snapshot,
    inspect_current_history,
    read_current_admission,
)
from branespace.data_layer.postgresql.substrate.events import PostgreSQLEventStore
from branespace.data_layer.postgresql.transactions.unit_of_work import PostgreSQLUnitOfWork
from branespace.kernel.domain.substrate.storage import (
    CORE_HISTORY_TRANSITION_EVENT,
    CORE_PROVIDER_ADMITTED_EVENT,
    CORE_STORE_EVENT_SOURCE,
    CORE_STORE_INITIALIZED_EVENT,
    CoreStorageRevision,
    CoreStorageUnavailable,
)
from branespace.kernel.services.runtime.storage_admission import require_provider_admission_chain


def require_selected_revision(
    connection,
    revision: CoreStorageRevision,
    *,
    current_schema=True,
    migrations=None,
    admission_migration_digest=None,
):
    # One fresh package observation for this check. Database evidence is still
    # read below; no resource snapshot or admission result survives the call.
    migrations = load_migrations() if migrations is None else migrations
    identity = inspect_core_identity(
        connection, expected_store_id=revision.identity.store_id, migrations=migrations
    )
    if identity != revision.identity:
        raise CoreStorageUnavailable("PostgreSQL canonical identity differs from its binding.")
    if current_schema:
        require_migration_history(connection, complete=True, migrations=migrations)
    _require_admission_chain(
        connection,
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
    with history_snapshot(connection):
        observation = read_current_admission(
            connection,
            expected_store_id=expected_store_id,
            expected_revision=expected_revision,
            expected_history=expected_history,
        )
        remember_event_prefix(transactions, observation)
        return observation.history


def require_session_admission(
    connection,
    *,
    expected_store_id,
    expected_revision=None,
    expected_history=None,
    admission_migration_digest=None,
):
    """Validate one fresh package and canonical snapshot without retaining either.

    History inspection already validates the complete initialization identity and
    its provenance. Use that observed identity for this same admission's revision
    check instead of reading and decoding the same facts again.
    """
    migrations = load_migrations()
    with history_snapshot(connection):
        current = inspect_current_history(
            connection, expected_store_id=expected_store_id, migrations=migrations
        )
        _require_history_admission(current, expected_history)
        require_migration_history(connection, complete=True, migrations=migrations)
        if expected_revision is not None:
            if current.identity != expected_revision.identity:
                raise CoreStorageUnavailable(
                    "PostgreSQL canonical identity differs from its binding."
                )
            _require_admission_chain(
                connection,
                expected_revision,
                migrations,
                current_schema=True,
                admission_migration_digest=admission_migration_digest,
            )
        return current


def _require_admission_chain(
    connection, revision, migrations, *, current_schema, admission_migration_digest=None
):
    rows = connection.execute(
        "SELECT id FROM events WHERE event_type IN (%s, %s) ORDER BY sequence",
        (CORE_PROVIDER_ADMITTED_EVENT, CORE_HISTORY_TRANSITION_EVENT),
    ).fetchall()
    initialization = connection.execute(
        "SELECT sequence FROM events WHERE event_type=%s LIMIT 1", (CORE_STORE_INITIALIZED_EVENT,)
    ).fetchone()
    events = PostgreSQLEventStore(connection, PostgreSQLUnitOfWork(connection))
    require_provider_admission_chain(
        tuple(events.get_event(row["id"]) for row in rows),
        initialization_sequence=initialization["sequence"],
        revision=revision,
        migration_digest=(
            manifest_digest(migrations)
            if admission_migration_digest is None
            else admission_migration_digest
        )
        if current_schema
        else None,
    )


def maintain_managed_selection(session, *, before, after, migration_digest):
    """Only a live native namespace maintenance context may supply the session."""
    from branespace.data_layer.postgresql.runtime.namespace import PostgreSQLMaintenanceSession

    if type(session) is not PostgreSQLMaintenanceSession:
        raise CoreStorageUnavailable("PostgreSQL maintenance requires live namespace custody.")
    session.require_settled()
    return _maintain_selection(
        session._connection, before=before, after=after, migration_digest=migration_digest
    )


def _maintain_selection(connection, *, before, after, migration_digest):
    """Native receipt mechanics; the entrypoint owns its profile's exclusion."""
    if (
        before.identity != after.identity
        or after.revision != before.revision + 1
        or migration_digest != manifest_digest()
    ):
        raise CoreStorageUnavailable("PostgreSQL maintenance differs from its exact intent.")
    require_migration_history(connection, complete=False)
    transactions = PostgreSQLUnitOfWork(connection)
    events = PostgreSQLEventStore(connection, transactions)
    row = connection.execute(
        "SELECT id FROM events WHERE event_type=%s ORDER BY sequence DESC LIMIT 1",
        (CORE_PROVIDER_ADMITTED_EVENT,),
    ).fetchone()
    latest = None if row is None else events.get_event(row["id"])
    if latest is not None and latest.payload.get("binding_digest") == after.binding_digest:
        require_selected_revision(connection, after)
        if latest.payload["previous_binding_digest"] != before.binding_digest:
            raise CoreStorageUnavailable("PostgreSQL maintenance predecessor differs.")
        return 0
    require_selected_revision(connection, before, current_schema=False)
    allow_migration_statements(connection)
    count = run_forward_migrations(connection)
    with transactions.transaction() as scope:
        require_selected_revision(connection, before, current_schema=False)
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
            dialect="postgresql",
            identity=after.identity,
            source_event_id=event.id,
            transactions=transactions,
            scope=scope,
        )
        require_selected_revision(connection, after)
    return count
