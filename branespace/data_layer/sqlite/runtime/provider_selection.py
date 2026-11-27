"""Canonical provider admission and explicit offline SQLite forward maintenance."""

import hashlib
import json
import os
import stat
from contextlib import closing
from pathlib import Path

from branespace.data_layer.common.transactions.fact_retention import remember_event_prefix
from branespace.data_layer.sqlite.database.manager import (
    applied_migrations,
    connect_existing_database,
    connect_readonly_database,
    load_migrations,
    migration_compatibility_problem,
    prepare_migrations,
    run_migrations,
    validate_applied_migration_matches,
)
from branespace.data_layer.sqlite.runtime.initialization import require_core_store_identity
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore, event_from_row
from branespace.data_layer.sqlite.transactions.snapshots import sqlite_read_snapshot
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.substrate.storage import (
    CORE_ANCHOR_ENROLLED_EVENT,
    CORE_HISTORY_TRANSITION_EVENT,
    CORE_PROVIDER_ADMITTED_EVENT,
    CORE_STORE_EVENT_SOURCE,
    CORE_STORE_INITIALIZED_EVENT,
    CoreStorageRevision,
    CoreStorageUnavailable,
    CoreStoreIdentity,
)
from branespace.kernel.services.runtime.storage_admission import require_provider_admission_chain
from branespace.plugin_api.infrastructure.maintenance_v1 import (
    CoreStorageMaintenanceScope,
    CoreStorageMigration,
    require_maintenance_transition,
)

# Only explicitly reviewed, exact native migration identities belong here.
# An undeclared future migration requires recovery review before a normal update.
APPROVED_NORMAL_UPDATE_MIGRATIONS: tuple[CoreStorageMigration, ...] = ()


def migration_manifest_digest(migrations=None) -> str:
    selected = load_migrations() if migrations is None else migrations
    manifest = [(item.version, item.name, item.checksum) for item in selected]
    return hashlib.sha256(json.dumps(manifest, separators=(",", ":")).encode()).hexdigest()


def _require_forward_history(connection, *, migrations=None) -> int:
    applied = applied_migrations(connection)
    expected = prepare_migrations(load_migrations() if migrations is None else migrations)
    if len(applied) > len(expected):
        raise CoreStorageUnavailable("Core migration history is newer than this artifact.")
    for actual, migration in zip(applied, expected, strict=False):
        if actual.version != migration.version:
            raise CoreStorageUnavailable("Core migration history is not an admitted prefix.")
        validate_applied_migration_matches(actual, migration)
    return len(applied)


def _latest_admission(connection):
    row = connection.execute(
        "SELECT id FROM events WHERE event_type=? ORDER BY sequence DESC LIMIT 1",
        (CORE_PROVIDER_ADMITTED_EVENT,),
    ).fetchone()
    return None if row is None else SQLiteEventStore(connection).get_event(row["id"])


def require_selected_revision(
    connection,
    revision: CoreStorageRevision,
    *,
    migration_digest: str | None = None,
    expected_history=None,
) -> None:
    require_core_store_identity(connection, revision.identity)
    if expected_history is None:
        _require_initial_history(connection)
    else:
        from branespace.data_layer.sqlite.runtime.history import SQLiteHistoryReader

        SQLiteHistoryReader(connection, SQLiteUnitOfWork(connection)).require_current(
            expected_history
        )
    require_admission_chain(connection, revision, migration_digest=migration_digest)


def require_admission_chain(connection, revision, *, migration_digest=None):
    """Check the revision in a snapshot whose identity/history the caller admitted."""
    rows = connection.execute(
        "SELECT * FROM events WHERE event_type IN (?, ?) ORDER BY sequence",
        (CORE_PROVIDER_ADMITTED_EVENT, CORE_HISTORY_TRANSITION_EVENT),
    ).fetchall()
    initialization = connection.execute(
        "SELECT sequence FROM events WHERE event_type=? LIMIT 1", (CORE_STORE_INITIALIZED_EVENT,)
    ).fetchone()
    require_provider_admission_chain(
        tuple(event_from_row(row) for row in rows),
        initialization_sequence=initialization["sequence"],
        revision=revision,
        migration_digest=migration_digest,
    )


def require_current_session_admission(
    connection,
    *,
    expected_identity=None,
    expected_revision=None,
    expected_history=None,
    transactions=None,
    scope=None,
):
    """Ordinary boundary evidence; full provider-chain audits remain explicit above.

    This performs a fresh bounded query at every boundary. It retains no allowed
    bit or observation across a snapshot, callback, writer or connection lease.
    """
    from branespace.data_layer.sqlite.runtime.history import (
        history_snapshot,
        read_current_admission,
    )

    if scope is not None:
        transactions.require_active_for_connection(scope, connection=connection)
    with history_snapshot(connection, transactions=transactions):
        observation = read_current_admission(
            connection,
            expected_identity=expected_identity,
            expected_revision=expected_revision,
            expected_history=expected_history,
        )
        remember_event_prefix(transactions, observation)
        return observation.history


def require_current_selection(
    path: Path, revision: CoreStorageRevision, *, expected_history=None, connection_owner=None
) -> None:
    from branespace.data_layer.sqlite.transactions.resources import ordinary_connection

    with (
        ordinary_connection(
            path,
            owner=connection_owner,
            readonly=True,
            expected_identity=revision.identity,
            expected_revision=revision,
            expected_history=expected_history,
        ) as connection,
        sqlite_read_snapshot(connection),
    ):
        require_selected_revision(
            connection,
            revision,
            migration_digest=migration_manifest_digest(),
            expected_history=expected_history,
        )


def inspect_personal_maintenance(
    path: Path, before, after, *, expected_history=None
) -> CoreStorageMaintenanceScope:
    require_maintenance_transition(before, after)
    _require_target_file(path)
    _require_maintenance_write_access(path)
    with closing(connect_readonly_database(path)) as connection, sqlite_read_snapshot(connection):
        _require_personal_namespace(connection, expected_history=expected_history)
        require_selected_revision(connection, before, expected_history=expected_history)
        expected = prepare_migrations(load_migrations())
        count = _require_forward_history(connection, migrations=expected)
        return CoreStorageMaintenanceScope(
            before,
            after,
            tuple(
                CoreStorageMigration(item.version, item.name, item.checksum) for item in expected
            ),
            count,
            approved_forward_migrations=APPROVED_NORMAL_UPDATE_MIGRATIONS,
        )


def require_personal_maintenance_target(
    path: Path, identity: CoreStoreIdentity, *, expected_history=None
) -> None:
    _require_target_file(path)
    with closing(connect_readonly_database(path)) as connection, sqlite_read_snapshot(connection):
        require_core_store_identity(connection, identity)
        _require_forward_history(connection)
        _require_personal_namespace(connection, expected_history=expected_history)


def _require_maintenance_write_access(path: Path) -> None:
    # An observation only: actual admission repeats this under exclusive custody.
    # Parent access is needed for the native journal/WAL, even for code-only admission.
    if not os.access(path, os.W_OK) or not os.access(path.parent, os.W_OK | os.X_OK):
        raise CoreStorageUnavailable("SQLite maintenance write access is unavailable.")


def _require_target_file(path: Path) -> None:
    status = path.lstat()
    if not stat.S_ISREG(status.st_mode) or status.st_nlink != 1:
        raise CoreStorageUnavailable("Core maintenance requires a direct single-link store.")


def _require_personal_namespace(connection, *, expected_history=None) -> None:
    if (
        connection.execute(
            "SELECT 1 FROM sqlite_master WHERE name='managed_namespace_history'"
        ).fetchone()
        is not None
    ):
        raise CoreStorageUnavailable(
            "Managed Core maintenance requires its explicit namespace drain and barrier."
        )
    if expected_history is None:
        _require_initial_history(connection)
    else:
        from branespace.data_layer.sqlite.runtime.history import SQLiteHistoryReader

        SQLiteHistoryReader(connection, SQLiteUnitOfWork(connection)).require_current(
            expected_history
        )


def _require_initial_history(connection) -> None:
    if (
        connection.execute(
            "SELECT 1 FROM events WHERE event_type IN (?, ?) LIMIT 1",
            (CORE_ANCHOR_ENROLLED_EVENT, CORE_HISTORY_TRANSITION_EVENT),
        ).fetchone()
        is not None
    ):
        raise CoreStorageUnavailable(
            "Personal Core restoration requires an explicitly admitted recovery workflow."
        )


def maintain_personal_selection(
    path: Path,
    *,
    before: CoreStorageRevision,
    after: CoreStorageRevision,
    migration_digest: str,
    expected_history=None,
) -> int:
    """Caller retains exclusive personal process custody through binding publication.

    The SQLite exclusive locking mode retains native exclusion across per-script
    commits. Managed namespaces deliberately require their independent drain and
    barrier composition; this personal operation never bypasses it.
    """
    from branespace.data_layer.common.transactions.connections import fence_local_storage_mutation

    with fence_local_storage_mutation(before.identity):
        if (
            before.identity != after.identity
            or after.revision != before.revision + 1
            or migration_digest != migration_manifest_digest()
        ):
            raise CoreStorageUnavailable(
                "Core maintenance target does not match its admitted intent."
            )
        _require_target_file(path)
        _require_maintenance_write_access(path)
        with closing(connect_existing_database(path)) as connection:
            mode = connection.execute("PRAGMA locking_mode=EXCLUSIVE").fetchone()
            if mode is None or mode[0].lower() != "exclusive":
                raise CoreStorageUnavailable("Core maintenance native exclusion is unavailable.")
            connection.execute("BEGIN EXCLUSIVE")
            require_core_store_identity(connection, before.identity)
            _require_personal_namespace(connection, expected_history=expected_history)
            _require_forward_history(connection)
            latest = _latest_admission(connection)
            if latest is not None and latest.payload.get("binding_digest") == after.binding_digest:
                require_selected_revision(
                    connection,
                    after,
                    migration_digest=migration_digest,
                    expected_history=expected_history,
                )
                if latest.payload["previous_binding_digest"] != before.binding_digest:
                    raise CoreStorageUnavailable(
                        "Core maintenance predecessor differs from its intent."
                    )
                if migration_compatibility_problem(
                    applied=applied_migrations(connection), expected=load_migrations()
                ):
                    raise CoreStorageUnavailable(
                        "Core maintenance receipt has incompatible schema."
                    )
                connection.execute("COMMIT")
                return 0
            require_selected_revision(connection, before, expected_history=expected_history)
            connection.execute("COMMIT")
            applied_count = run_migrations(connection, load_migrations())
            transactions = SQLiteUnitOfWork(connection)
            with transactions.transaction() as scope:
                require_selected_revision(connection, before, expected_history=expected_history)
                event = SQLiteEventStore(connection).append(
                    event_type=CORE_PROVIDER_ADMITTED_EVENT,
                    source=CORE_STORE_EVENT_SOURCE,
                    actor_id="local.node.operator",
                    payload={
                        **after.to_payload(),
                        "previous_binding_digest": before.binding_digest,
                        "migration_digest": migration_digest,
                    },
                )
                from branespace.data_layer.common.transactions.schema_current.maintenance import (
                    complete,
                )

                complete(
                    connection,
                    dialect="sqlite",
                    identity=after.identity,
                    source_event_id=event.id,
                    transactions=transactions,
                    scope=scope,
                )
                require_selected_revision(
                    connection,
                    after,
                    migration_digest=migration_digest,
                    expected_history=expected_history,
                )
            return applied_count
